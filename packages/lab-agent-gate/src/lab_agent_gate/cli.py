"""`lab-agent-gate` -- the command the agent runs.

Its subcommands are requests to the gateway on the agent socket, besides
the services the containers run (``llm-proxy``, ``tiled-ro``), ``serve``
for development without a setup, ``setup-docs`` and ``pi-config``. The operator's own
commands (the kill switch, the watchdog, notes in the journal) are
``gc-agent``'s, on the host.

argparse only, no command-line library. JSON in, JSON out. Output is capped so a tool
result never floods the agent's context; ``--full`` writes the untruncated
result to a file and prints the path.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from ._files import now_iso
from .client import GatewayClient, GatewayError

MAX_STR = 500
MAX_ITEMS = 200



def cap(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: cap(v) for k, v in value.items()}
    if isinstance(value, list):
        items = value[:MAX_ITEMS]
        out = [cap(v) for v in items]
        if len(value) > MAX_ITEMS:
            out.append(f"...<{len(value) - MAX_ITEMS} more items truncated; use --full>")
        return out
    if isinstance(value, str) and len(value) > MAX_STR:
        return value[:MAX_STR] + "...<truncated; use --full>"
    return value


def stamped(value: Any) -> Any:
    """An object result or error, with the time it was produced. The agent
    has no clock it can trust across a long wait or a compaction, so every
    answer it reads carries one (review A3). Lists stay as they are."""
    return {**value, "now_utc": now_iso()} if isinstance(value, dict) else value


def emit(result: Any, full: str | None) -> None:
    if full:
        Path(full).write_text(json.dumps(result, indent=2, default=str) + "\n")
        print(json.dumps(stamped({"written": full})))
        return
    print(json.dumps(cap(stamped(result)), indent=2, default=str))


def scratch_relative(raw: str) -> str:
    """A config path as the gateway wants it: relative to the scratch dir.

    The agent sees its scratch dir at /scratch; the gateway, on the host, sees
    the same directory at another path. So the path is resolved the way any
    command-line path is (against the current directory) and sent relative to
    the scratch dir. The gateway confines it again on its side.
    """
    scratch = Path(os.environ.get("LAB_AGENT_GATE_SCRATCH", "/scratch")).resolve()
    path = Path(raw).resolve()
    if not path.is_relative_to(scratch):
        raise GatewayError(400, "outside_scratch", f"configs must live under {scratch}")
    return str(path.relative_to(scratch))


def build_parser() -> argparse.ArgumentParser:
    from .config import load_env_file

    env = load_env_file()
    p = argparse.ArgumentParser(prog="lab-agent-gate", description="agentic GC tool gateway CLI")
    p.add_argument("--sock", default=env.get("LAB_AGENT_GATE_SOCK", "/run/lab-agent-gate/agent.sock"),
                   help="gateway unix socket (env LAB_AGENT_GATE_SOCK, or the file $LAB_AGENT_GATE_ENV_FILE)")
    # --full works before or after the subcommand: every subcommand shares it.
    # SUPPRESS keeps a subcommand from resetting a --full given before it.
    full = argparse.ArgumentParser(add_help=False)
    full.add_argument("--full", metavar="PATH", default=argparse.SUPPRESS,
                      help="write the untruncated result to PATH")
    p.add_argument("--full", metavar="PATH", default=None,
                   help="write the untruncated result to PATH")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", parents=[full])
    sub.add_parser("kill", parents=[full],
                   help="show the kill switch (the operator engages it with gc-agent)")

    j = sub.add_parser("journal", parents=[full])
    js = j.add_subparsers(dest="jcmd", required=True)
    ja = js.add_parser("append", parents=[full])
    ja.add_argument("--campaign", required=True)
    ja.add_argument("--text", required=True)
    jt = js.add_parser("tail", parents=[full])
    jt.add_argument("--campaign", required=True)
    jt.add_argument("-n", type=int, default=30)

    s = sub.add_parser("status", parents=[full],
                       help="kill switch, the running plan, the campaign's usage, journal tail")
    s.add_argument("--campaign", required=True)

    sub.add_parser("devices", parents=[full],
                   help="the setup's devices: type, limits and safe value (gas flows go by these names)")

    au = sub.add_parser("audit", parents=[full])
    au.add_argument("-n", type=int, default=50)

    ins = sub.add_parser("inspect", parents=[full],
                         help="read-only views of Tiled; big data goes to the exchange dir")
    iss = ins.add_subparsers(dest="icmd", required=True)
    ir = iss.add_parser("runs", help="list campaigns with raw traces, newest first", parents=[full])
    ir.add_argument("--limit", type=int, default=20)
    it = iss.add_parser("trace", help="one injection's chromatogram -> .npz in the exchange dir", parents=[full])
    it.add_argument("--run", required=True, dest="run_uid")
    it.add_argument("--channel", required=True)
    it.add_argument("--row", type=int, default=None, dest="row_key", help="row_key; default: last")

    pl = sub.add_parser("plan", help="run a plan on the instrument, or see the running one", parents=[full])
    pls = pl.add_subparsers(dest="pcmd", required=True)
    from .plans import registry

    for name, plan in registry().items():
        p_ = pls.add_parser(name, help=plan.__doc__.splitlines()[0], parents=[full])
        p_.add_argument("--config", required=True, dest="config_path",
                        help="JSON config in your scratch dir")
    pls.add_parser("list", help="the plans this setup offers", parents=[full])
    pd = pls.add_parser("describe", help="one plan: what it does, its config's schema, examples",
                        parents=[full])
    pd.add_argument("name")
    pls.add_parser("status", help="idle / running, current injection, log path", parents=[full])
    pls.add_parser("stop", parents=[full],
                   help="stop the running plan before its next injection (never inside one)")
    pw = pls.add_parser("wait", help="wait until the running plan ends, or --timeout-s passes", parents=[full])
    pw.add_argument("--timeout-s", type=float, default=600,
                    help="stop waiting after N seconds (default 600); the plan keeps "
                         "running either way, so call wait again")

    me = sub.add_parser("method", help="GC methods: list, show, create from a template", parents=[full])
    mes = me.add_subparsers(dest="mcmd", required=True)
    mes.add_parser("list", help="method names in the GC server's library", parents=[full])
    mes.add_parser("limits", help="the GC server's method limits: what `method create` refuses",
                   parents=[full])
    msh = mes.add_parser("show", help="one method's parameters (oven, inlets, valves)", parents=[full])
    msh.add_argument("name", nargs="?", help="the method name")
    msh.add_argument("--name", dest="name_opt", help="the same, as an option")
    mcr = mes.add_parser("create", help="create methods from a template (JSON config)", parents=[full])
    mcr.add_argument("--config", required=True, dest="config_path")

    sd = sub.add_parser("setup-docs", help="a setup's instrument skill and the docs of its device "
                                           "types (prepare_pi.sh copies them for the agent)")
    sd.add_argument("setup")
    sd.add_argument("--setups-dir", type=Path, help="where the setup is (default: the lab "
                                                    "folder's setups/; the agent's container: /setups)")

    pc = sub.add_parser("pi-config", help="write pi's models.json and settings.json from "
                                          "LAB_AGENT_GATE_MODELS (prepare_pi.sh)")
    pc.add_argument("dir", type=Path, help="pi's config dir")
    pc.add_argument("--base-url", default=None, help="the LLM proxy (default: the container's)")
    pc.add_argument("--campaign", default=None,
                    help="sent on every call, so the proxy logs the campaign's cost")

    nt = sub.add_parser("notify", parents=[full],
                        help="tell the operator (used by the ask_operator tool)")
    nts = nt.add_subparsers(dest="ncmd", required=True)
    nq = nts.add_parser("question", parents=[full], help="the agent asks in pi and waits")
    nq.add_argument("--campaign", required=True)
    nq.add_argument("--mode", required=True, choices=["blocking", "timed"])
    nq.add_argument("--json", required=True, dest="question", type=json.loads,
                    help='{"header", "question", "options": [{"label", "description"}], "recommended"}')
    nq.add_argument("--tool-call", default=None, dest="tool_call",
                    help="the tool call's id: the message links to its card in the web interface")

    sv = sub.add_parser("serve", help="development: a gateway without a setup, from the env "
                                      "file (no plans); a setup's is `gc-agent serve`")
    sv.add_argument("--uds", help="socket path (default: LAB_AGENT_GATE_AGENT_SOCK)")

    lp = sub.add_parser("llm-proxy", help="run the LLM reverse proxy (env LLM_PROXY_MODELS)")
    lp.add_argument("--host", default="127.0.0.1")
    lp.add_argument("--port", type=int, default=8080)

    tp = sub.add_parser("tiled-ro", help="run the read-only Tiled proxy (env TILED_RO_UPSTREAM)")
    tp.add_argument("--host", default="127.0.0.1")
    tp.add_argument("--port", type=int, default=8080)
    return p


# The agent's instructions for each device type: agent-instructions/devices/<doc>
DEVICE_DOCS = {"GCDetector": "gc.md", "MassFlowController": "mfc.md"}


def setup_docs(setup: str, setups_dir: Path | None = None) -> dict:
    """What the agent of ``setup`` reads besides the generic tools: the GC's
    skill, one doc per type of device the setup has, and the skill of
    each strategy the manifest names. The setup from ``setups_dir`` (the lab
    folder's by default; in the agent's container /setups, where only its own
    setup is bound), the docs from the code this runs from."""
    from .lab import Lab
    from .manifest import load_setup
    from .plans import registry

    s = load_setup((setups_dir or Lab.here().setups_dir) / setup, registry())
    instructions = Path(__file__).resolve().parent / "agent-instructions"   # package data
    docs = instructions / "devices"
    types = dict.fromkeys(device.type for device in s.devices.values())   # in manifest order
    strategies = [instructions / "skills" / f"strategy-{name}" for name in s.strategies]
    missing = [str(path) for path in strategies if not (path / "SKILL.md").is_file()]
    if missing:
        raise SystemExit(f"setup {setup}: no SKILL.md for its strategies: {missing}")
    return {"skill": str(s.gc.skill),
            "docs": [str(docs / DEVICE_DOCS[t]) for t in types if t in DEVICE_DOCS],
            "strategies": [str(path) for path in strategies]}


def pi_config(directory: Path, base_url: str | None, campaign: str | None) -> dict:
    from . import pi_config as pc

    try:
        view = pc.parse_agent_view(os.environ.get("LAB_AGENT_GATE_MODELS"))
        return pc.write(directory, view, base_url or pc.PROXY_URL, campaign)
    except ValueError as e:
        raise SystemExit(str(e)) from None


def run(args: argparse.Namespace) -> Any:
    if args.cmd == "setup-docs":
        return setup_docs(args.setup, args.setups_dir)
    if args.cmd == "pi-config":
        return pi_config(args.dir, args.base_url, args.campaign)
    if args.cmd == "serve":
        return serve(args)
    if args.cmd == "llm-proxy":
        return serve_llm_proxy(args)
    if args.cmd == "tiled-ro":
        return serve_tiled_ro(args)
    # Starting a plan builds the rig and checks its methods on the GC server;
    # method creation takes a while per method; everything else answers
    # immediately.
    if args.cmd == "plan":
        timeout_s = 120.0
    elif args.cmd == "method":
        timeout_s = 600.0
    else:
        timeout_s = 30.0
    c = GatewayClient(args.sock, timeout_s=timeout_s)
    try:
        if args.cmd == "health":
            return c.health()
        if args.cmd == "kill":
            return c.kill_status()
        if args.cmd == "journal":
            if args.jcmd == "append":
                return c.journal_append(args.campaign, "agent", args.text)
            return c.journal_tail(args.campaign, args.n)
        if args.cmd == "status":
            return c.status(args.campaign)
        if args.cmd == "devices":
            return c.devices()
        if args.cmd == "notify":
            return c.notify_question(args.campaign, args.mode, args.question, args.tool_call)
        if args.cmd == "audit":
            return c.audit(args.n)
        if args.cmd == "inspect":
            if args.icmd == "runs":
                return c.inspect_runs(args.limit)
            return c.inspect_trace(args.run_uid, args.channel, args.row_key)
        if args.cmd == "plan":
            if args.pcmd == "list":
                return c.plan_list()
            if args.pcmd == "describe":
                return c.plan_describe(args.name)
            if args.pcmd == "status":
                return c.plan_status()
            if args.pcmd == "stop":
                return c.plan_stop()
            if args.pcmd == "wait":
                return wait_for_plan(c, args.timeout_s)
            return c.plan_run(args.pcmd, scratch_relative(args.config_path))
        if args.cmd == "method":
            if args.mcmd == "list":
                return c.method_list()
            if args.mcmd == "limits":
                return c.method_limits()
            if args.mcmd == "show":
                name = args.name or args.name_opt
                if not name:
                    raise GatewayError(400, "invalid_args", "method show NAME")
                return c.method_show(name)
            return c.method_create(scratch_relative(args.config_path))
        raise SystemExit(f"unknown command {args.cmd}")
    finally:
        c.close()


def wait_for_plan(c: GatewayClient, timeout_s: float, *, poll_s: float = 10.0,
                  clock=time.monotonic, sleep=time.sleep) -> dict:
    """Poll ``plan status`` until no plan is running or ``timeout_s`` passes.

    Returns the last status; ``running: true`` means the wait timed out and
    the plan is still going.
    """
    deadline = clock() + timeout_s
    while True:
        state = c.plan_status()
        if not state.get("running") or clock() >= deadline:
            return state
        sleep(min(poll_s, max(0.0, deadline - clock())))


def serve(args: argparse.Namespace) -> None:
    from .config import GatewayConfig

    serve_gateway(GatewayConfig.from_env(), uds=args.uds)


def serve_gateway(cfg, uds: str | None = None) -> None:
    """The gateway on the agent socket, in the foreground (``gc-agent serve`` too)."""
    import uvicorn

    from .server import build_app, build_services

    uds = uds or str(cfg.agent_sock)
    # Our own loggers (runner, plans, methods) and gc_ophyd to stderr, so the
    # service log (journald) has every run; each run also gets its own file.
    import logging

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s"))
    for name in ("lab_agent_gate", "gc_ophyd"):
        logging.getLogger(name).setLevel(logging.INFO)
        logging.getLogger(name).addHandler(handler)
    # uvicorn makes the socket itself 0666, so the directory is the lock:
    # only the owner (you on the host, uid 1000 in the agent container) gets in.
    Path(uds).parent.mkdir(parents=True, exist_ok=True)
    Path(uds).parent.chmod(0o700)
    svc = build_services(cfg)
    # No run lives here (the setup's runner starts each one), so stopping the
    # gateway, however it is stopped, leaves a run alone.
    uvicorn.Server(uvicorn.Config(build_app(svc), uds=uds, log_level="info")).run()


def serve_llm_proxy(args: argparse.Namespace) -> None:
    import uvicorn

    from .llm_proxy import ProxyConfig, build_proxy

    cfg = ProxyConfig.from_env()
    uvicorn.run(build_proxy(cfg), host=args.host, port=args.port, log_level="info")


def serve_tiled_ro(args: argparse.Namespace) -> None:
    import uvicorn

    from .tiled_ro import TiledRoConfig, build_tiled_ro

    cfg = TiledRoConfig.from_env()
    uvicorn.run(build_tiled_ro(cfg), host=args.host, port=args.port, log_level="info")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run(args)
    except GatewayError as e:
        print(json.dumps(stamped({"error": e.code, "detail": e.detail, "status": e.status})),
              file=sys.stderr)
        return 2
    except (OSError, httpx.TransportError) as e:
        print(json.dumps(stamped({"error": "gateway_unreachable", "detail": str(e)})), file=sys.stderr)
        return 3
    if args.cmd == "plan" and args.pcmd == "describe" and not args.full:
        # bounded (our own docstring and schema) and only useful whole
        print(json.dumps(stamped(result), indent=2, default=str))
    elif args.cmd not in ("serve", "llm-proxy", "tiled-ro"):
        emit(result, args.full)
    return 0


if __name__ == "__main__":
    sys.exit(main())
