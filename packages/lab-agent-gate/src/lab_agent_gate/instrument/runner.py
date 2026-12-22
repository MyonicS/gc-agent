"""Running a plan: the agent's one way to spend instrument time.

The agent names a plan its setup offers (``plans/``) and a config file. The
plan is plain Bluesky code that says what the experiment is; the code here
does everything around it. Three parts share the work, and talk only
through files in the setup's state directory (``runs.py``):

- **the API** (``server.py``, ``start_plan``) does steps 1 to 5, writes the
  request and waits for the run's answer. It holds no device;
- **the runner** (``runner_loop.py``, one per setup, always on) starts each
  request as a fresh process and closes the gas when a run cannot;
- **the run** (``run.py``, that process, ``execute``) does steps 6 to 10.

The steps (ADR-0013):

1. the guard (the kill switch) allows the run; the campaign is not another
   setup's;
2. the config was validated against the plan's ``Config`` (the route);
3. the setup offers the plan;
4. the plan's own checks, from the config;
5. a runner is up (``runner.lock``); one run at a time (``plan.json``), its
   tag, its request (``plan_request.json``: the checked config, not its
   path), the audit;
6. the run reads its request again with the same strict model; the rig is
   built: the GC and its clients, the setup's other devices;
7. the GC server has every method the run names, each passes the setup's
   checks (``checks.py``, e.g. ``molsieve_window``), and its vials; the
   plan checks the rig (e.g. a flow outside a device's limits). Only then
   is ``plan.json`` ``running``, and the API answers "started";
8. the RunEngine runs the plan, with the Tiled writer and the
   ``KillWatcher``, which aborts at once on the kill switch, a SIGTERM or
   SIGINT to the run, or its runner gone. Before each injection,
   ``ctx.inject`` calls the ``InjectionCheck``: a stop the agent asked for
   (``plan stop``), the kill switch, the audit; then the setup's checks on
   the method as the GC device read it for that injection;
9. always, after the RunEngine: every device the run set goes back to its
   safe value (the manifest's ``safe_state``), then ``gas_safe_at``. If the
   plan was aborted during an injection, the GC finishes its method and the
   run waits for that injection's raw rows (``gc_finishing``);
10. the sidecar and the result, the audit, the lock released.

Nothing reaches hardware before step 8; a refusal in steps 1-7 has sent
nothing. Setpoint limits are the devices' own, mirroring the hardware's;
method limits are the GC server's ``limits.json``, applied when a method is
created, and the setup's checks, which read the same file. Nothing here has
a fallback that proceeds.
"""

from __future__ import annotations

import functools
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ophyd.utils.errors import LimitError

from .._files import now_ts, read_json
from ..settings import stamps
from ..safety.guard import Action, Refused
from .eta import EndEstimate
from .plan_configs import PlanError
from .runs import (RunRecord, RunStatus, close_run_log, error_code, open_run_log,
                   record_failure, run_paths, runs_dir, write_sidecar)

logger = logging.getLogger("lab_agent_gate.runner")

clock = time.monotonic   # how long an injection took; tests replace it

# How long the API waits for the run's answer before it says "still
# starting". The agent's CLI gives `plan <name>` 120 s.
START_WAIT_S = 100.0
START_POLL_S = 0.2

KILL_POLL_S = 1.0   # how often a running plan looks at the kill switch; tests shorten it

# After an abort during an injection, the run waits for the GC as long as the
# GC device itself would (twice the GC server's run timeout plus this), then ends.
GC_WAIT_EXTRA_S = 60.0
GC_WAIT_DEFAULT_S = 1800.0   # a GC client that does not report its timeout


# ---- the rig ------------------------------------------------------------------


@dataclass
class Rig:
    """The devices and clients a run uses, built from the setup and the instance.

    The agent names none of this: the device files are the setup's, the Tiled
    URI the instance's, so a config cannot point the
    gateway at another instrument.
    """

    gc: Any = None
    tiled_client: Any = None
    methods: Any = None                           # the GC server's method library
    als_vials: list[int] | None = None            # the GC server's autosampler vials
    devices: dict[str, Any] = field(default_factory=dict)   # the setup's other devices, by name


def writer_tiled_client(gcfg):
    """TiledWriter's client: the instance's Tiled and writer key (bluesky-writer).

    Refuses when either is missing: without a key the Tiled client would try
    an interactive login inside the run.
    """
    from tiled.client import from_uri

    from ..tiled_ro import read_tiled_key

    key_file = gcfg.tiled_writer_key_file
    if not gcfg.tiled_uri or key_file is None or not Path(key_file).is_file():
        raise PlanError("not_configured",
                        "the instance needs LAB_AGENT_GATE_TILED_URI and an existing "
                        "LAB_AGENT_GATE_TILED_WRITER_KEY_FILE (the bluesky-writer key)")
    return from_uri(gcfg.tiled_uri, api_key=read_tiled_key(Path(key_file)))


def build_rig(plan, cfg, svc) -> Rig:
    """The real rig: the GC and its clients, the setup's other devices."""
    from .devices import load_devices
    from .gc import load_gc, server_vials
    from .methods import gc_device_config, method_client

    gcfg = svc.cfg
    rig = Rig(tiled_client=writer_tiled_client(gcfg),
              gc=load_gc(gcfg, cfg.campaign),
              methods=method_client(gcfg),
              als_vials=server_vials(gc_device_config(gcfg)["base_url"]),
              devices=load_devices(gcfg.setup))
    return rig


class InjectionCheck:
    """Before every injection: ``ctx.inject`` calls it.

    Refuses (``Refused``, audited) when the agent asked to stop (``plan
    stop``) or the kill switch is engaged; otherwise the guard audits the
    injection as allowed. Each injection's duration is measured from here,
    and the estimate of the run's end (``eta.py``) takes its start from here.
    """

    def __init__(self, name, cfg, svc, status: RunStatus, estimate: EndEstimate):
        self.name, self.cfg, self.svc, self.status = name, cfg, svc, status
        self.estimate = estimate
        self.count = 0
        self.started_at: float | None = None

    def __call__(self, method: str | None = None) -> None:
        i = self.count
        self.count += 1
        now = now_ts()
        self.estimate.started(i, now)
        self.status.iteration(i, method, self.estimate.fields(now))
        try:
            self.refuse_if_stopped(i)
            self.svc.guard.check(self._action(i))   # the kill switch; audited either way
        except Refused as refusal:
            logger.warning("injection %d refused: %s", i + 1, refusal)
            raise
        self.started_at = clock()

    def refuse_if_stopped(self, i: int | None = None) -> None:
        """Refuses when a stop was asked for. The plan's waits before an
        injection ask too (``RunContext.wait``), so a stop ends them at once."""
        stop = self.status.stop_requested()
        if stop:
            raise self.svc.guard.refuse(self._action(self.count if i is None else i), "stopped",
                                        f"stop requested by {stop['by']} at {stop['at']}")

    def _action(self, i: int) -> Action:
        return Action(campaign=self.cfg.campaign, name="injection",
                      args={"plan": self.name, "tag": self.cfg.tag, "i": i})


# ---- why a run stops at once --------------------------------------------------------


class AbortReasons:
    """Why the run must stop now, if it must; ``None`` while it may go on.

    Three reasons, all handled as the kill switch is: the kill switch; the
    terminate flag (a SIGTERM or SIGINT to the run, ``run.py``); the
    runner gone (``parent_alive()`` false: the run's parent is no longer the
    runner that started it).
    """

    def __init__(self, kill, terminate: threading.Event, parent_alive=None):
        self.kill, self.terminate, self.parent_alive = kill, terminate, parent_alive

    def __call__(self) -> Refused | None:
        if self.kill.is_engaged():
            return Refused("kill_switch", "run aborted: the kill switch was engaged")
        if self.terminate.is_set():
            return Refused("terminated", "run aborted: the run was told to stop "
                                         "(SIGTERM or SIGINT)")
        if self.parent_alive is not None and not self.parent_alive():
            return Refused("runner_gone", "run aborted: the runner that started it is gone")
        return None

    def refuse_if_any(self) -> None:
        reason = self()
        if reason is not None:
            raise reason


class KillWatcher:
    """Aborts the running plan at once, for any of the ``AbortReasons``.

    The check before each injection sees the kill switch only there, so a
    plan in a long settle would run on after a kill (seen in
    ``bo_009``). This thread looks every ``KILL_POLL_S`` while the RunEngine
    runs and calls ``RE.abort()``, which bluesky allows from any thread: a
    ``bps.sleep`` or a wait on the GC ends at once, the RunEngine calls
    ``stop()`` on the devices it set (not the GC, which it only triggered),
    and ``_execute`` then sets them to their safe values as after any run.
    It is what enforces the kill switch on a running plan, whatever the
    plan's code does. A blocking call inside the plan (a hung OPC read)
    delays the abort until it returns. A GC injection in progress is not
    stopped: it finishes on the GC and the run waits for its raw rows.
    """

    def __init__(self, RE, reasons: AbortReasons):
        self.RE, self.reasons = RE, reasons
        self.aborted: Refused | None = None   # why the run was aborted, once it was
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="kill-watcher", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._done.set()
        self._thread.join()

    def _watch(self) -> None:
        from bluesky.run_engine import TransitionError

        while not self._done.is_set():
            try:
                reason = self.reasons()
            except OSError as e:
                # not an answer: look again. The runner watches the same file.
                logger.error("the kill switch could not be read: %s", e)
                reason = None
            if reason is not None:
                self.aborted = reason   # before abort(): the run's thread may see the abort first
                try:
                    self.RE.abort(reason.detail)
                    logger.warning("%s", reason.detail)
                    return
                except TransitionError:
                    # The RunEngine is idle: not started yet, or already done.
                    # Look again; stop() ends the watch once the run is over.
                    self.aborted = None
            self._done.wait(KILL_POLL_S)


# ---- the API's part: steps 1 to 5, then the run's answer -------------------------------------


def request_plan(name: str, cfg, svc) -> None:
    """Steps 1 to 5: check the run and ask the runner for it.

    Writes ``plan_request.json`` and ``plan.json`` (``requested``), and
    gives ``cfg`` its tag. Refuses (``PlanError``, ``Refused``) before
    anything is written. Every refusal is audited: the guard's by the
    guard, the others here as ``plan.refused``.
    """
    if svc.cfg.setup is None:
        raise PlanError("not_configured", "this gateway serves no setup; start it with "
                                          "`gc-agent serve <setup>`")
    # 1. the run itself must be allowed
    svc.guard.check(Action(campaign=cfg.campaign, name=f"plan.{name}", args={"label": cfg.label}))
    try:
        _request_after_the_guard(name, cfg, svc)
    except PlanError as e:
        svc.audit.append("plan.refused", role="agent", campaign=cfg.campaign,
                         args={"plan": name, "label": cfg.label},
                         result={"code": e.code, "detail": e.detail})
        raise


def _request_after_the_guard(name: str, cfg, svc) -> None:
    """Steps 1 (the campaign's setup) to 5 of ``request_plan``."""
    from ..plans import plan_class
    from .runner_loop import runner_is_up

    gcfg = svc.cfg

    # 1. the campaign belongs to this setup
    others = gcfg.setups_with_campaign(cfg.campaign)
    if others:
        raise PlanError("campaign_of_other_setup",
                        f"campaign {cfg.campaign!r} has runs on {others}; a campaign belongs "
                        "to one setup, so choose another name")

    # 3. the setup offers the plan
    plan = plan_class(name)()
    if name not in gcfg.setup.plans:
        raise PlanError("no_such_plan", f"{gcfg.setup.name} offers {list(gcfg.setup.plans)}")

    # 4. the plan's own checks, before anything is built
    plan.check(cfg, svc)

    # 5. a runner to start it; one run at a time; the run gets its tag here
    if not runner_is_up(gcfg.runner_lock_file):
        raise PlanError("runner_not_running",
                        f"no runner is up for {gcfg.setup.name}, so no plan can start; the "
                        f"operator starts it with `gc-agent runner {gcfg.setup.name}`")
    RunStatus(gcfg.plan_status_file).request(name, cfg, runs_dir(svc, cfg),
                                             gcfg.plan_request_file)
    svc.audit.append("plan.start", role="agent", campaign=cfg.campaign,
                     args={"plan": name, "tag": cfg.tag})


def start_plan(name: str, cfg, svc) -> dict:
    """The API's route: steps 1 to 5, then wait for the run's answer.

    Returns ``started: true`` once the run reports ``running`` (steps 6 and
    7 passed), or raises the run's refusal (``PlanError`` with its code).
    After ``START_WAIT_S`` it returns ``started: false, starting: true``:
    ``plan status`` then tells how it went. The tag is in the answer either way.
    """
    request_plan(name, cfg, svc)
    log_path, sidecar_path = run_paths(svc, cfg)
    answer = {"plan": name, "campaign": cfg.campaign, "tag": cfg.tag,
              "log_path": str(log_path), "sidecar_path": str(sidecar_path)}
    status = RunStatus(svc.cfg.plan_status_file)
    deadline = time.monotonic() + START_WAIT_S
    while True:
        state = status.read()
        ours = state.get("tag") == cfg.tag   # another run's plan.json tells nothing of ours
        if ours and "running_since" in state:     # it ran, even if it has ended by now
            return {"started": True, **answer}
        if ours and not state.get("running"):
            code = state.get("error_code") or "run_failed"
            detail = (state.get("error") or "the run ended before it started")
            raise PlanError(code, detail.removeprefix(f"{code}: "))
        if not ours or time.monotonic() > deadline:
            return {"started": False, "starting": True, **answer,
                    "detail": "the run is still starting; `plan status` tells when it runs, "
                              "or why it was refused"}
        time.sleep(START_POLL_S)


# ---- the run's part: steps 6 to 10 ----------------------------------------------------------


def read_request(gcfg) -> tuple[str, Any]:
    """The plan and config of the run ``plan.json`` is waiting to start.

    The request is validated again with the plan's strict model, and its tag
    is the one ``plan.json`` names. Refuses (``bad_request``) otherwise.
    """
    from pydantic import ValidationError

    from ..plans import config_model

    state = read_json(gcfg.plan_status_file, {"running": False})
    if not state.get("running") or state.get("phase") not in ("requested", "starting"):
        raise PlanError("bad_request", "no run is waiting to start in plan.json")
    try:
        request = read_json(gcfg.plan_request_file, None)
    except ValueError as e:
        raise PlanError("bad_request", f"plan_request.json is not JSON: {e}") from None
    if not isinstance(request, dict) or not isinstance(request.get("config"), dict):
        raise PlanError("bad_request", "plan_request.json holds no request")
    if (request.get("tag"), request.get("plan")) != (state.get("tag"), state.get("plan")):
        raise PlanError("bad_request", f"plan_request.json is for {request.get('tag')}, "
                                       f"plan.json for {state.get('tag')}")
    model = config_model(request["plan"], gcfg)
    try:
        cfg = model.model_validate(request["config"])
    except ValidationError as e:
        raise PlanError("bad_request", e.json(include_url=False, include_input=False)) from None
    cfg.assign_tag(request["tag"])
    return request["plan"], cfg


def execute(svc, *, rig_factory=build_rig, terminate: threading.Event | None = None,
            parent_alive=None) -> dict:
    """The run: steps 6 to 10 for the request ``plan.json`` names.

    ``terminate`` is set by the run's signal handler (``run.py``);
    ``parent_alive()`` says whether the runner that started the run is
    still its parent. Returns the result; raises what ended the run, after
    it was recorded in ``plan.json``, the log and the sidecar.
    """
    from ..plans import RunContext, plan_class
    from .devices import DeviceError
    from .gc import check_gc, check_method, run_seconds

    terminate = terminate or threading.Event()
    gcfg = svc.cfg
    status = RunStatus(gcfg.plan_status_file)
    reasons = AbortReasons(svc.kill, terminate, parent_alive)
    try:
        name, cfg = read_request(gcfg)
    except PlanError as e:
        logger.error("refused: %s", e)
        svc.audit.append("plan.refused", role="agent", result={"code": e.code, "detail": e.detail})
        # Nothing was built. Only a run waiting to start is ended: never another's.
        status.end(e.code, e.detail, phases=("requested", "starting"))
        raise

    plan = plan_class(name)()
    log_path, sidecar_path = run_paths(svc, cfg)
    run = RunRecord()
    handler = open_run_log(log_path)
    logger.info("plan %s, setup %s, campaign %s, tag %s", name, gcfg.setup.name,
                cfg.campaign, cfg.tag)
    logger.info("config: %s", cfg.model_dump_json())
    try:
        reasons.refuse_if_any()
        try:
            rig = rig_factory(plan, cfg, svc)                    # 6.
        except DeviceError as e:
            raise PlanError("device_unloadable", str(e)) from None
        run.gc_name = rig.gc.name
        read_backs = check_gc(plan, cfg, rig, gcfg.setup)        # 7.
        try:
            plan.check_rig(rig, cfg)
        except LimitError as e:           # a device's check_value: outside its limits
            raise PlanError("limit", str(e)) from None
        reasons.refuse_if_any()           # a kill or a SIGTERM during 6 and 7
    except BaseException as e:
        error = record_failure(e, name, cfg, svc, run, sidecar_path)
        close_run_log(handler)
        status.gas_safe()                 # nothing has moved yet
        status.finish(None, error, code=error_code(e))
        raise
    methods = plan.methods(cfg)
    estimate = EndEstimate([run_seconds(read_backs[m]) for m in methods], plan.settles(cfg),
                           gcfg.expected_injection_s)
    status.running(injections_planned=len(methods), ends=estimate.fields(now_ts()))

    check = InjectionCheck(name, cfg, svc, status, estimate)
    ctx = RunContext(rig=rig, run=run, expected_injection_s=gcfg.expected_injection_s,
                     md={"gc_agent_gate_campaign": cfg.campaign, "tag": cfg.tag},
                     safe_state=gcfg.setup.safe_state, before_injection=check,
                     refuse_if_stopped=check.refuse_if_stopped,
                     check_method=functools.partial(check_method, gcfg.setup),
                     gc_wait_s=_gc_wait_s(rig.gc))
    result: dict | None = None
    error: str | None = None
    code: str | None = None
    try:
        result = _execute(name, plan, ctx, cfg, svc, check, reasons, terminate, status,
                          log_path, sidecar_path)
        return result
    except BaseException as e:
        error = record_failure(e, name, cfg, svc, run, sidecar_path,
                               extra={**plan.summary(ctx, cfg), **plan.record(ctx, cfg)})
        code = error_code(e)
        raise
    finally:
        close_run_log(handler)
        status.finish(result, error, code)   # the lock is released however the run ended


def run_plan(name: str, cfg, svc, *, rig_factory=build_rig,
             terminate: threading.Event | None = None, parent_alive=None) -> dict:
    """Steps 1 to 10 in this process: the request, then the run.

    What the API, the runner and the run do in three processes, in one: for
    the tests, which give it fake devices (``rig_factory``).
    """
    request_plan(name, cfg, svc)
    return execute(svc, rig_factory=rig_factory, terminate=terminate, parent_alive=parent_alive)


def _execute(name, plan, ctx, cfg, svc, check: InjectionCheck, reasons: AbortReasons,
             terminate: threading.Event, status: RunStatus,
             log_path: Path, sidecar_path: Path) -> dict:
    """Steps 8-10, once the checks have passed."""
    from bluesky import RunEngine
    from bluesky.callbacks.tiled_writer import TiledWriter
    from bluesky.utils import RunEngineInterrupted

    rig, run = ctx.rig, ctx.run

    def record_duration(row: dict) -> None:
        started = check.started_at
        row["duration_s"] = round(clock() - started, 1) if started is not None else None
        logger.info("injection took %s s", row["duration_s"])
        now = now_ts()
        check.estimate.done(check.count - 1, now)
        status.ends(check.estimate.fields(now))

    run.on_injection = record_duration

    # No SIGINT handler of Bluesky's (context_managers=[]): its Ctrl+C pauses
    # the run and waits for a person. The run's own handler (run.py) sets the
    # terminate flag instead, and the KillWatcher aborts. A run is also
    # stopped with `plan stop` (before the next injection: InjectionCheck).
    # RE.md goes into every run's start document (Bluesky "Recording Metadata"):
    # each run records its setup, and the code and settings it ran on
    # (settings.stamps: gc_agent_code, gc_agent_settings, gc_agent_dev).
    RE = RunEngine({"setup": svc.cfg.setup.name, **stamps(svc.cfg.settings_copy)}, context_managers=[])
    RE.subscribe(TiledWriter(rig.tiled_client))
    RE.subscribe(run.document)
    watcher = KillWatcher(RE, reasons)
    watcher.start()
    ended: BaseException | None = None
    try:
        RE(plan.run(ctx, cfg))                                    # 8.
    except RunEngineInterrupted as e:
        ended = watcher.aborted or e
    except BaseException as e:  # noqa: BLE001 -- raised again below, after the safe values
        ended = e
    watcher.stop()                                  # before the devices are set again
    not_safe = _back_to_safe_state(rig, cfg, svc)                 # 9.
    if not_safe is None:
        status.gas_safe()
    run.raw_rows_missing = _wait_for_gc(rig.gc, run, status, terminate)
    if ended is not None:
        raise ended
    if not_safe:
        raise PlanError("device_not_safe", not_safe)
    if run.raw_rows_missing:
        raise PlanError("raw_rows_missing", run.raw_rows_missing)

    result = {"uid": run.uid, "n_injections": len(run.injections),            # 10.
              "sidecar_path": str(sidecar_path), "log_path": str(log_path),
              **plan.summary(ctx, cfg)}
    write_sidecar(name, cfg, svc, run, sidecar_path,
                  extra={**plan.summary(ctx, cfg), **plan.record(ctx, cfg)})
    logger.info("done: %d injection(s), uid %s", len(run.injections), run.uid)
    svc.audit.append("plan.done", role="agent", campaign=cfg.campaign,
                     args={"plan": name, "tag": cfg.tag},
                     result={"uid": run.uid, "n_injections": len(run.injections)})
    return result


def _back_to_safe_state(rig, cfg, svc) -> str | None:
    """Every device this run set goes back to its safe value; a device it
    never set is not touched. Never raises: a device that does not confirm
    is logged, audited and alerted, and the error returned."""
    from .devices import make_safe

    moved = {name: device for name, device in rig.devices.items() if device.target is not None}
    if not moved:
        return None
    failed = make_safe(moved, svc.cfg.setup.safe_state)
    if failed:
        # The instruction first: an alert is cut to notify.MAX_REASON characters.
        detail = (f"check the gas flows: {sorted(failed)} not back at their safe values after "
                  f"{cfg.tag}: " + "; ".join(f"{n}: {e}" for n, e in failed.items()))
        logger.error("DEVICES NOT AT THEIR SAFE VALUES -- CHECK BY HAND: %s", detail)
        svc.audit.append("plan.not_safe", role="agent", campaign=cfg.campaign,
                         result={"failed": failed})
        svc.notifier.alert("device_not_safe", detail, campaign=cfg.campaign)
        return detail
    logger.info("back at their safe values: %s", ", ".join(sorted(moved)))
    svc.audit.append("plan.safe_state", role="agent", campaign=cfg.campaign,
                     args={"devices": sorted(moved)})
    return None


def _wait_for_gc(gc, run: RunRecord, status: RunStatus, terminate: threading.Event) -> str | None:
    """Wait until the GC's last injection is done, so its raw rows reach Tiled.

    After an abort the GC finishes its method (it is never stopped), and
    its device's worker thread writes the raw rows when it ends; that thread
    dies with this process. So the run waits for the trigger's ``Status``,
    in ``gc_finishing``, as long as the device itself would. A run told to
    stop (``terminate``) does not wait. Returns why an injection's raw rows
    are missing, or None. Never raises.
    """
    if run.last_trigger is None:
        return None
    n, trigger = run.last_trigger
    if not trigger.done:
        status.gc_finishing()
        limit = _gc_wait_s(gc)
        logger.warning("injection %d: the GC finishes its method; waiting up to %.0f s for "
                       "its raw rows", n, limit)
        deadline = time.monotonic() + limit
        while not trigger.done:
            if terminate.is_set():
                # The device's worker may still write the rows in the moment
                # before this process ends, so they are not said to be absent.
                return (f"injection {n}: not waited for; the run was told to stop while the GC "
                        "finished its method. Its raw rows may still reach Tiled; they do "
                        "not count")
            if time.monotonic() > deadline:
                return f"injection {n}: the GC did not finish within {limit:.0f} s"
            try:
                trigger.wait(timeout=0.2)
            except Exception:  # noqa: BLE001 -- a timeout, or the worker's error, read below
                pass
    if trigger.success:
        return None
    exc = trigger.exception()
    return f"injection {n}: {type(exc).__name__}: {exc}"


def _gc_wait_s(gc) -> float:
    """Twice the GC server's run timeout plus ``GC_WAIT_EXTRA_S``, as the
    device's own backstop: once until the run starts, once for the run."""
    try:
        timeout = gc.read_configuration()[f"{gc.name}_timeout_s"]["value"]
        return 2 * (float(timeout) + GC_WAIT_EXTRA_S)
    except Exception:  # noqa: BLE001 -- a GC client that does not report its timeout
        logger.warning("the GC reports no run timeout; waiting up to %.0f s", GC_WAIT_DEFAULT_S)
        return GC_WAIT_DEFAULT_S
