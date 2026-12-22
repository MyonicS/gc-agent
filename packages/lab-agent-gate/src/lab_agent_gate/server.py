"""The gateway HTTP app (docs/agent/gateway.md).

``build_app(services)`` returns the FastAPI app served on the agent socket,
the only socket there is. The operator's commands (kill switch, watchdog,
notifier test, journal notes as ``human``) are not routes: the host CLI runs
them directly on the state directory (``operator_actions.py``), which the
agent container cannot reach. Until 2026-09-22 they were routes on a second,
operator-only socket.

The gateway holds no run and no device: a plan runs in a process of its own,
which the setup's runner starts (``instrument/runner.py``). So the gateway
can be stopped or restarted during a run without touching it, and it does
nothing about a run when it starts or stops.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from . import __version__
from ._files import now_iso, now_ts
from .config import GatewayConfig
from .instrument.inspect import InspectError, Inspector
from .tiled_ro import read_tiled_key
from .journal import Journal, JournalError
from .liveness import Watchdog
from .notify import Notifier, build_notifier
from .safety.audit import AuditLog
from .safety.guard import Guard
from .safety.killswitch import KillSwitch

ROLE = "agent"   # every request comes from the agent; audited as such


@dataclass
class Services:
    cfg: GatewayConfig
    audit: AuditLog
    kill: KillSwitch
    journal: Journal
    notifier: Notifier
    guard: Guard
    watchdog: Watchdog
    inspector: Inspector | None = None   # None until Tiled is configured

    def inspect(self) -> Inspector:
        if self.inspector is None:
            # inspect only reads, so it reads with the agent-ro key: even a bug
            # here cannot write to or delete from Tiled.
            if not self.cfg.tiled_uri or not self.cfg.tiled_ro_key_file.is_file():
                raise _err(503, "tiled_not_configured",
                           "set LAB_AGENT_GATE_TILED_URI and the tiled_ro_key secret")
            from tiled.client import from_uri
            client = from_uri(self.cfg.tiled_uri, api_key=read_tiled_key(self.cfg.tiled_ro_key_file))
            self.inspector = Inspector(client, self.cfg.exchange_dir,
                                       setup=self.cfg.setup.name if self.cfg.setup else None)
        return self.inspector


def build_services(cfg: GatewayConfig) -> Services:
    cfg.ensure_dirs()
    audit = AuditLog(cfg.audit_file)
    kill = KillSwitch(cfg.kill_file)
    journal = Journal(cfg.journal_dir)
    notifier = build_notifier(cfg)
    guard = Guard(kill, audit)
    watchdog = Watchdog(notifier, audit, llm_flag=cfg.llm_flag_file,
                        state_file=cfg.state_dir / "watchdog.json")
    return Services(cfg, audit, kill, journal, notifier, guard, watchdog)


# ---- request bodies ---------------------------------------------------------

class JournalBody(BaseModel):
    campaign: str
    author: str | None = None   # only "agent" is accepted on this socket
    text: str


class OptionBody(BaseModel):
    label: str
    description: str | None = None


class QuestionNoticeBody(BaseModel):
    campaign: str
    mode: str
    header: str
    question: str
    options: list[OptionBody]
    recommended: int | None = None
    tool_call_id: str | None = None    # pi's, for the message's link to the card


class TraceBody(BaseModel):
    run_uid: str
    channel: str
    row_key: int | None = None


class ConfigBody(BaseModel):
    config_path: str


# A refusal is not a server fault: the config is fine, the state says no.
# The codes a run reports in plan.json come back to the agent the same way.
PLAN_STATUS = {"no_such_plan": 404, "not_configured": 503, "plan_running": 409,
               "limit": 409, "no_such_device": 409, "no_such_method": 409,
               "method_unreadable": 409, "method_check": 409, "no_plan_running": 409,
               "device_not_safe": 500,
               "runner_not_running": 503, "device_unloadable": 409, "setup_unloadable": 503,
               "bad_request": 500, "run_failed": 500, "raw_rows_missing": 500,
               "upstream_error": 502, "upstream_unreachable": 503}
# A run refused or aborted (``Refused``): the state says no.
REFUSED = {"kill_switch", "stopped", "terminated", "runner_gone", "runner_restarted",
           "run_not_started"}


def plan_status_code(code: str) -> int:
    return 409 if code in REFUSED else PLAN_STATUS.get(code, 422)


def _err(status: int, code: str, detail: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "detail": detail})


# The agent's requests are small (run configs are sent by path, journal
# entries are 8000 characters at most). A huge body would be read into memory
# and could take the gateway down during a run.
MAX_BODY_BYTES = 1_000_000


class BodyLimit:
    """Refuse a request body over ``max_bytes`` while it arrives, chunked or not."""

    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _err(413, "body_too_large",
                               f"request body over {self.max_bytes} bytes")
            return message

        await self.app(scope, limited_receive, send)


def _upstream_err(e: httpx.HTTPError) -> HTTPException:
    """A failed call to the GC server (or Tiled), named, instead of a bare 500."""
    try:
        where = f"{e.request.method} {e.request.url}"
    except RuntimeError:   # httpx raises this when the error carries no request
        where = "request"
    if isinstance(e, httpx.HTTPStatusError):
        return _err(502, "upstream_error",
                    f"{where} -> {e.response.status_code}: {e.response.text[:300]}")
    return _err(503, "upstream_unreachable", f"{where}: {type(e).__name__}: {e}")


def build_app(svc: Services) -> FastAPI:
    role = ROLE
    app = FastAPI(title="lab-agent-gate gateway", version=__version__)
    app.add_middleware(BodyLimit, max_bytes=MAX_BODY_BYTES)
    started = now_iso()   # /health: shows whether the gateway was restarted after a change

    # ---- routes -------------------------------------------------------------

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__, "started": started, "role": role,
                "kill_switch": svc.kill.is_engaged()}

    @app.get("/kill")
    def kill_status():
        return svc.kill.status()

    @app.post("/journal")
    def journal_append(body: JournalBody):
        # everything on this socket is the agent: it cannot sign as a human
        author = body.author or "agent"
        if author != "agent":
            raise _err(422, "bad_entry", "entries from the agent socket are by the agent")
        try:
            entry = svc.journal.append(body.campaign, author, body.text)
        except JournalError as e:
            raise _err(422, "bad_entry", str(e))
        svc.audit.append("journal.append", role=role, campaign=body.campaign,
                         args={"seq": entry["seq"], "author": author})
        return {"seq": entry["seq"]}

    @app.get("/journal")
    def journal_tail(campaign: str, tail: int = Query(30, ge=1, le=200)):
        return svc.journal.tail(campaign, tail)

    @app.get("/status")
    def status(campaign: str):
        from .instrument.plan_configs import plain_name
        from .instrument.runs import RunStatus, usage

        try:
            plain_name(campaign)   # it becomes part of a path below
        except ValueError as e:
            raise _err(422, "bad_campaign", str(e))
        return {
            "kill_switch": svc.kill.status(),
            "plan": RunStatus(svc.cfg.plan_status_file).read(),
            "usage": usage(svc.cfg.exchange_dir / "runs" / campaign),
            "journal_tail": svc.journal.tail(campaign, 10),
        }

    @app.post("/notify/question")
    def notify_question(body: QuestionNoticeBody):
        """The agent asks its operator in pi (ask_operator): tell the operator.

        The gateway's line (campaign, mode, due time computed here) and the
        agent's question, refused if it breaks a limit (safety doc §4
        "Notifier"); rate-limited like every notification. The answer says
        whether it was sent and, if not, why (so ask_operator can tell the
        agent), never where.
        """
        from .instrument.plan_configs import plain_name
        from .notify import QUESTION_MODES, TIMED_WAIT_S, Option, Question

        try:
            plain_name(body.campaign)
        except ValueError as e:
            raise _err(422, "bad_campaign", str(e))
        if body.mode not in QUESTION_MODES:
            raise _err(422, "bad_mode", f"mode must be one of {QUESTION_MODES}")
        q = Question(body.mode, body.header, body.question,
                     tuple(Option(o.label, o.description) for o in body.options),
                     body.recommended)
        if problem := q.problem():
            raise _err(422, "bad_question", problem)
        due_ts = now_ts() + TIMED_WAIT_S if q.mode == "timed" else None
        problem = svc.notifier.question(body.campaign, q, due_ts, body.tool_call_id)
        answer = {"sent": problem is None} | ({"reason": problem} if problem else {})
        svc.audit.append("notify.question", role=role, campaign=body.campaign,
                         args={"mode": q.mode, "question_chars": len(q.question),
                               "options": len(q.options)},
                         result=answer)
        return answer

    @app.get("/audit")
    def audit_tail(tail: int = Query(50, ge=1, le=200)):
        return svc.audit.tail(tail)

    # ---- inspect (read-only Tiled views; files land in the exchange dir) ----

    def _inspect(fn, event, args):
        try:
            result = fn()
        except InspectError as e:
            svc.audit.append(event, role=role, args=args, result={"error": e.code})
            raise _err(404, e.code, e.detail)
        except httpx.HTTPError as e:           # Tiled can't be reached
            svc.audit.append(event, role=role, args=args, result={"error": type(e).__name__})
            raise _upstream_err(e)
        svc.audit.append(event, role=role, args=args,
                         result={k: result[k] for k in ("path",) if k in result})
        return result

    @app.get("/inspect/runs")
    def inspect_runs(limit: int = Query(20, ge=1, le=200)):
        return _inspect(lambda: svc.inspect().runs(limit), "inspect.runs", {"limit": limit})

    @app.post("/inspect/trace")
    def inspect_trace(body: TraceBody):
        return _inspect(lambda: svc.inspect().trace(body.run_uid, body.channel, body.row_key),
                        "inspect.trace", body.model_dump())

    # ---- the setup's devices ---------------------------------------------------

    @app.get("/devices")
    def devices():
        """The setup's devices: type, limits (mirroring the hardware's) and safe value."""
        setup = svc.cfg.setup
        if setup is None:
            return {}
        return {name: {"type": device.type, "limits": device.limits,
                       "safe": setup.safe_state.get(name)}
                for name, device in setup.devices.items()}

    # ---- plans (the only way instrument time is spent) ---------------------

    @app.get("/plans")
    def plans_list():
        """The plans this setup offers, each with its one-line summary."""
        from .plans import registry

        offered = svc.cfg.setup.plans if svc.cfg.setup else ()
        return [{"name": name, "summary": registry()[name].__doc__.strip().splitlines()[0]}
                for name in offered]

    @app.get("/plans/{name}")
    def plans_describe(name: str):
        """One plan on this setup: what it does, its config's JSON schema, examples."""
        import inspect as _inspect

        from .instrument.plan_configs import PlanError
        from .plans import config_model, registry

        try:
            model = config_model(name, svc.cfg)
        except PlanError as e:
            raise _err(plan_status_code(e.code), e.code, e.detail)
        plan = registry()[name]
        return {"name": name, "doc": _inspect.cleandoc(plan.__doc__),
                "schema": model.model_json_schema(), "examples": plan.examples}

    # Before /plan/{name}, or "stop" would be taken for a plan name.
    @app.post("/plan/stop")
    def plan_stop():
        """Stop the running plan before its next injection (never inside one)."""
        from .instrument.plan_configs import PlanError
        from .instrument.runs import RunStatus

        try:
            state = RunStatus(svc.cfg.plan_status_file).request_stop(by=role)
        except PlanError as e:
            raise _err(plan_status_code(e.code), e.code, e.detail)
        svc.audit.append("plan.stop_requested", role=role, campaign=state.get("campaign"),
                         args={"tag": state.get("tag")})
        return {"stop_requested": True, "tag": state.get("tag"),
                "detail": "the run ends before its next injection; plan wait tells when"}

    @app.post("/plan/{name}")
    def plan_run(name: str, body: ConfigBody):
        """Checks the run, asks the runner for it, and returns once it has started.

        Steps 1-5 here; the run's own process does the rest
        (``instrument/runner.py``). Every refusal (guard, no runner, a run in
        progress, a missing method, a flow outside a device's limits) comes
        back here; past ``START_WAIT_S`` the answer is "still starting".
        ``GET /plan/status`` follows the run. Declared ``def``, so FastAPI
        runs it in the threadpool and the event loop stays free.
        """
        from .safety.guard import Refused
        from .instrument import runner
        from .instrument.plan_configs import PlanError, load_config, resolve_config_path
        from .plans import config_model

        try:
            model = config_model(name, svc.cfg)
            path = resolve_config_path(body.config_path, svc.cfg)
            cfg = load_config(path, model)
            return runner.start_plan(name, cfg, svc)
        except PlanError as e:
            raise _err(plan_status_code(e.code), e.code, e.detail)
        except Refused as e:
            raise _err(409, e.code, e.detail)
        except httpx.HTTPError as e:
            raise _upstream_err(e)

    @app.get("/plan/status")
    def plan_status():
        from .instrument.runs import RunStatus

        return RunStatus(svc.cfg.plan_status_file).read()

    # ---- methods (the agent's method skill) ----------------------------------

    def _methods(fn):
        from .safety.guard import Refused
        from .instrument.plan_configs import PlanError

        try:
            return fn()
        except PlanError as e:
            raise _err(plan_status_code(e.code), e.code, e.detail)
        except Refused as e:
            raise _err(409, e.code, e.detail)
        except httpx.HTTPError as e:
            raise _upstream_err(e)

    @app.get("/methods")
    def methods_list():
        from .instrument import methods

        return _methods(lambda: methods.list_methods(svc.cfg))

    @app.get("/limits")
    def methods_limits():
        from .instrument import methods

        return _methods(lambda: methods.method_limits(svc.cfg))

    @app.get("/methods/{name}")
    def methods_show(name: str):
        from .instrument import methods

        return _methods(lambda: methods.show_method(methods.method_client(svc.cfg), name))

    @app.post("/methods")
    def methods_create(body: ConfigBody):
        from .instrument import methods
        from .instrument.plan_configs import load_config, resolve_config_path

        def create():
            cfg = load_config(resolve_config_path(body.config_path, svc.cfg),
                              methods.MethodCreateConfig)
            return methods.create_methods(cfg, methods.method_client(svc.cfg), svc)

        return _methods(create)

    return app
