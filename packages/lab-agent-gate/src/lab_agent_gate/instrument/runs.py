"""A run's records: its tag, ``plan.json``, its request, its log and its sidecar.

The bookkeeping of ``runner.py`` (the steps of a run). Each run leaves two
files in the exchange directory, which the agent can read and only
GC-agent writes: ``runs/<campaign>/<tag>.log`` (progress, as it happens) and
``runs/<campaign>/<tag>.json`` (the sidecar: config, uid, one row per
injection, error). ``plan.json`` in the state directory says which run is
going on; the watchdog, ``plan status``, the runner and the operator read it.

``plan.json`` as a run goes (``running: true`` is the one-run lock):

=================  ==============  =============================================
``phase``          written by      means
=================  ==============  =============================================
``requested``      the API         waiting for the runner (``plan_request.json``)
``starting``       the runner      the run's process is started: ``pid``, ``pid_start``
``running``        the run         steps 6 and 7 passed; the plan is running
``gc_finishing``   the run         aborted, ``gas_safe_at`` set, the GC finishing
(none)             the run, or     ended: ``running: false``, ``error``,
                   the runner      ``error_code``, ``result``
=================  ==============  =============================================

``gas_safe_at`` is written once every device the run set has confirmed its
safe value, or at once when the run set none. ``ends_at`` and ``ends_rough``
are when the run should end (``eta.py``), written when it starts, when an
injection starts and when an injection's data is out.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .._files import locked, now_iso, now_ts, read_json, write_json
from ..settings import stamps
from ..safety.guard import Refused
from .plan_configs import PlanError

# The runner's logger: these lines belong in the run's log too.
logger = logging.getLogger("lab_agent_gate.runner")

# Copied into each run's log file: our runner and plans, and gc_ophyd (the
# GC device's lines). Named loggers only, so library
# chatter -- and anything credential-like it might print -- stays out.
RUN_LOGGERS = ("lab_agent_gate.runner", "lab_agent_gate.plans", "gc_ophyd")

LOG_FORMAT = "%(asctime)s  %(levelname)-7s  %(name)s  %(message)s"


# ---- run status (what the watchdog and the operator read) ---------------------


def next_tag(runs_dir: Path, label: str) -> str:
    """``<label>_<NNN>``: one more than the highest run number in ``runs_dir``.

    Runs are numbered per campaign, across labels, so the number also says
    "the n-th run of this campaign". A run that failed before injecting keeps
    its number and its records. ``_``, not ``-``: the tag becomes part of
    method names on the GC PC, and ChemStation strips dashes from names.
    """
    numbers = []
    for path in runs_dir.glob("*_*.*"):
        end = path.stem.rsplit("_", 1)[1]
        if end.isdigit():
            numbers.append(int(end))
    return f"{label}_{max(numbers, default=0) + 1:03d}"


class RunStatus:
    def __init__(self, path: Path):
        self.path = path

    def read(self) -> dict:
        """The state; ``ValueError`` if the file is not a JSON object (damaged)."""
        state = read_json(self.path, {"running": False})
        if not isinstance(state, dict):
            raise ValueError(f"not a JSON object but {type(state).__name__}")
        return state

    def request(self, plan: str, cfg, runs_dir: Path, request_file: Path) -> None:
        """Take the one-run lock, give the run its tag (``cfg.tag``) and write
        its request (``plan_request.json``) for the runner and the run.

        The request holds the checked config itself, not its path, so the
        agent cannot change it afterwards.
        """
        with locked(self.path):
            current = self.read()
            if current.get("running"):
                raise PlanError(
                    "plan_running",
                    f"{current.get('plan')} {current.get('tag')} of campaign "
                    f"{current.get('campaign')} is still running; one run at a time",
                )
            # under the lock, so no two runs can get the same number
            cfg.assign_tag(next_tag(runs_dir, cfg.label))
            # Unsorted: the config keeps the agent's order (flows are set in it).
            write_json(request_file, {"plan": plan, "tag": cfg.tag, "requested": now_iso(),
                                      "config": cfg.model_dump(mode="json")}, sort_keys=False)
            write_json(self.path, {"running": True, "phase": "requested", "plan": plan,
                                   "campaign": cfg.campaign, "tag": cfg.tag,
                                   "started": now_iso(), "iteration": None,
                                   "log_path": str(runs_dir / f"{cfg.tag}.log")})
            # the campaign's instrument time counts from its first plan (usage())
            campaign_file = runs_dir / "campaign.json"
            if not campaign_file.exists():
                runs_dir.mkdir(parents=True, exist_ok=True)
                write_json(campaign_file, {"first_plan_at": now_iso(), "first_plan_ts": now_ts()})

    def request_stop(self, by: str) -> dict:
        """Ask the running plan to stop before its next injection."""
        with locked(self.path):
            state = self.read()
            if not state.get("running"):
                raise PlanError("no_plan_running", "there is no running plan to stop")
            state["stop_requested"] = {"by": by, "at": now_iso()}
            write_json(self.path, state)
        return state

    def stop_requested(self) -> dict | None:
        return self.read().get("stop_requested")

    def iteration(self, i: int, method: str | None = None, ends: dict | None = None) -> None:
        """The injection about to start (0-based) and its method (the page's
        run card); ``ends``: when the run should end (``eta.EndEstimate.fields``)."""
        with locked(self.path):
            state = self.read()
            state["iteration"] = i
            state["iteration_at"] = now_iso()
            state["method_id"] = method
            state.update(ends or {})
            write_json(self.path, state)

    def ends(self, ends: dict) -> None:
        """When the run should end, again: an injection's data is out."""
        self._update(**ends)

    def _update(self, **changes) -> dict:
        with locked(self.path):
            state = self.read()
            state.update(changes)
            write_json(self.path, state)
        return state

    def starting(self, tag: str, pid: int, pid_start: int | None) -> None:
        """The runner has started the run's process. ``phase`` moves on only
        from ``requested``: a run that is quick to start may be ahead of it."""
        with locked(self.path):
            state = self.read()
            if not state.get("running") or state.get("tag") != tag:
                return
            state.update(pid=pid, pid_start=pid_start)
            if state.get("phase") == "requested":
                state["phase"] = "starting"
            write_json(self.path, state)

    def running(self, injections_planned: int | None = None, ends: dict | None = None) -> None:
        """Steps 6 and 7 passed; the plan is running, with this many
        injections planned (the page's run card: "7 of 20") and, in ``ends``,
        when it should end."""
        self._update(phase="running", running_since=now_iso(), injections_planned=injections_planned,
                     **(ends or {}))

    def gas_safe(self) -> None:
        """Every device the run set has confirmed its safe value (or it set none)."""
        self._update(gas_safe_at=now_iso())

    def gc_finishing(self) -> None:
        """Aborted, gas safe; the run waits for the GC's last raw rows."""
        self._update(phase="gc_finishing")

    def finish(self, result: dict | None, error: str | None, code: str | None = None) -> None:
        """The run ended: the lock is released. ``code`` is the error's code."""
        with locked(self.path):
            state = self.read()
            state.pop("phase", None)
            state.update(running=False, finished=now_iso(), error=error, error_code=code,
                         result=result)
            write_json(self.path, state)

    def end(self, code: str, detail: str, *, phases: tuple[str, ...]) -> dict | None:
        """End a run still marked running in one of ``phases`` (the runner's
        part); returns it, or None if there was none."""
        with locked(self.path):
            state = self.read()
            if not state.get("running") or state.get("phase") not in phases:
                return None
            state.pop("phase", None)
            state.update(running=False, finished=now_iso(), error=f"{code}: {detail}",
                         error_code=code, result=None)
            write_json(self.path, state)
        return state

    def replace_damaged(self, detail: str) -> str | None:
        """Put an ended, interrupted run in place of a file that cannot be read,
        and keep the damaged one beside it; returns its name (None: it can be
        read after all, and nothing is changed)."""
        with locked(self.path):
            try:
                self.read()
                return None
            except ValueError:
                pass
            kept = self.path.with_name(f"{self.path.name}.damaged-{int(now_ts())}")
            self.path.replace(kept)
            write_json(self.path, {"running": False, "finished": now_iso(), "result": None,
                                   "error": f"interrupted: {detail}", "error_code": "interrupted"})
        return kept.name


def usage(runs_dir: Path) -> dict:
    """What the campaign has used so far, for the agent's own budgeting.

    ``elapsed_h``: wall-clock time since the campaign's first plan started
    (user decision, 2026-09-22), not a sum of injection times.
    ``instrument_h``: from the first injection to the last on the GC's own
    clock (each injection's time as the GC stamped it). On the simulated GC
    (gc-sim, ADR-0015) runs are instant but its clock runs as Bran's would,
    so this is the time that counts there. Nothing here is enforced.
    """
    first = read_json(runs_dir / "campaign.json", None)
    sidecars = [read_json(p, {}) for p in sorted(runs_dir.glob("*_*.json"))]
    stamps = [datetime.fromisoformat(i["injection_time"])
              for sc in sidecars for i in sc.get("injections", []) if i.get("injection_time")]
    return {
        "first_plan_at": first["first_plan_at"] if first else None,
        "elapsed_h": round((now_ts() - first["first_plan_ts"]) / 3600, 2) if first else 0.0,
        "instrument_h": round((max(stamps) - min(stamps)).total_seconds() / 3600, 2) if stamps else 0.0,
        "runs": len(sidecars),
        "injections": sum(len(sc.get("injections", [])) for sc in sidecars),
    }



# ---- what a run collects ------------------------------------------------------


@dataclass
class RunRecord:
    """Filled while the plan runs; becomes the summary and the sidecar."""

    gc_name: str = "gc"
    uid: str | None = None
    injections: list[dict] = field(default_factory=list)
    on_injection: Any = None                              # called with each new row
    # (injection number, the Status the GC's trigger returned), for the last injection
    last_trigger: tuple[int, Any] | None = None
    raw_rows_missing: str | None = None                   # which injection's, and why
    _primary: set = field(default_factory=set)

    def document(self, name: str, doc: dict) -> None:
        """RunEngine subscriber: one row per ``primary`` event = per injection."""
        if name == "start":
            self.uid = doc["uid"]
        elif name == "descriptor" and doc.get("name") == "primary":
            self._primary.add(doc["uid"])
        elif name == "event" and doc["descriptor"] in self._primary:
            data = doc["data"]
            row = {key: data.get(f"{self.gc_name}_{key}")
                   for key in ("method_id", "row_key", "run_id", "injection_time")}
            self.injections.append(row)
            if self.on_injection is not None:
                self.on_injection(row)



def runs_dir(svc, cfg) -> Path:
    """The campaign's run records, in the agent-readable exchange directory."""
    return svc.cfg.exchange_dir / "runs" / cfg.campaign


def run_paths(svc, cfg) -> tuple[Path, Path]:
    """This run's log and sidecar (once it has a tag)."""
    return (runs_dir(svc, cfg) / f"{cfg.tag}.log",
            runs_dir(svc, cfg) / f"{cfg.tag}.json")


def open_run_log(path: Path) -> logging.Handler:
    """Copy the run loggers into ``path`` until ``close_run_log``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    for name in RUN_LOGGERS:
        lg = logging.getLogger(name)
        lg.setLevel(logging.INFO)
        lg.addHandler(handler)
    return handler


def close_run_log(handler: logging.Handler) -> None:
    for name in RUN_LOGGERS:
        logging.getLogger(name).removeHandler(handler)
    handler.close()



def error_code(e: BaseException) -> str:
    """The code ``plan.json`` records for a run that ended in ``e``; the API
    answers the agent with it."""
    import httpx

    if isinstance(e, (Refused, PlanError)):
        return e.code
    if isinstance(e, httpx.HTTPStatusError):
        return "upstream_error"
    if isinstance(e, httpx.HTTPError):
        return "upstream_unreachable"
    return "run_failed"


def record_failure(e: BaseException, name, cfg, svc, run: RunRecord, sidecar_path: Path,
                   extra: dict | None = None) -> str:
    """Log, audit and write the sidecar for a run that ended in an exception."""
    if isinstance(e, Refused):
        error = f"{e.code}: {e.detail}"   # the guard audited the refusal itself
        logger.warning("refused: %s", error)
        svc.audit.append("plan.refused", role="agent", campaign=cfg.campaign,
                         args={"plan": name, "tag": cfg.tag},
                         result={"code": e.code, "detail": e.detail})
    else:
        error = f"{e.code}: {e.detail}" if isinstance(e, PlanError) else _describe(e)
        logger.exception("run failed")
        svc.audit.append("plan.failed", role="agent", campaign=cfg.campaign,
                         args={"plan": name, "tag": cfg.tag}, result={"error": error})
    if run.raw_rows_missing and run.raw_rows_missing not in error:
        error += f"; raw rows missing: {run.raw_rows_missing}"
    write_sidecar(name, cfg, svc, run, sidecar_path, error=error, extra=extra)
    return error


def _describe(e: BaseException) -> str:
    """``Type: message``, and its cause: Bluesky's ``FailedStatus`` names only
    the status, while the cause says why (e.g. the HTE refused a setpoint)."""
    text = f"{type(e).__name__}: {e}"
    if e.__cause__ is not None:
        text += f" (because {type(e.__cause__).__name__}: {e.__cause__})"
    return text


def write_sidecar(name: str, cfg, svc, run: RunRecord, path: Path,
                  error: str | None = None, extra: dict | None = None) -> None:
    write_json(path, {
        "plan": name, "setup": svc.cfg.setup.name if svc.cfg.setup else None,
        "campaign": cfg.campaign, "tag": cfg.tag, "uid": run.uid,
        "written": now_iso(), "error": error, "config": cfg.model_dump(mode="json"),
        "expected_injection_s": svc.cfg.expected_injection_s,
        "injections": run.injections, "raw_rows_missing": run.raw_rows_missing,
        **stamps(svc.cfg.settings_copy),       # the code and settings it ran on
        **(extra or {}),
    })
