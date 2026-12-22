"""Try the settings editor (a prototype) in a browser, without Docker.

What it makes:
- a throwaway lab folder, as `gc-agent init` makes one: sim-gc, its settings
  in git with one commit (by your git identity);
- sim-gc's settings put into effect once, as `gc-agent up` does to them
  (the copy and `current`; no containers);
- the page's backend serving the built page on 127.0.0.1:<port>, behind a
  stand-in for Caddy that names you lab.yaml's page.user (the admin), with
  editing on (lab.yaml's page.edit_settings, as the page would be given it).

No bridge, no runner, no agent: the chat parts of the page say there is no
connection. Nothing reaches an instrument, Docker or the real lab folder.

    (cd packages/gc-agent-web/frontend && npm run build)
    uv run python packages/gc-agent-web/scripts/try_settings_editing.py [--port 5173] [--lab DIR]

Open http://localhost:5173 (the address must be localhost, the page's own
host). The Settings page is the form (lab.yaml, models.toml, sim-gc's
setup.yaml as fields); "Files and what changed" is the list as before, and
sim-gc's page has each file in the text editor.
Then, in this terminal:

    up        put the committed settings into effect, as `gc-agent up` would
              (refused while something isn't committed, as `up` is)
    status    git status of the settings folder
    quit

Edit the lab folder's settings/ in VS Code meanwhile to see two writers meet.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATIC = HERE.parent / "frontend" / "dist"
SETUP = "sim-gc"


class AsCaddy:
    """Caddy's part: any `Remote-User` the browser sent is dropped and the
    page's user set (deployment/caddy/Caddyfile)."""

    def __init__(self, app, user: str):
        self.app, self.user = app, user.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"remote-user"]
            scope = {**scope, "headers": [*headers, (b"remote-user", self.user)]}
        await self.app(scope, receive, send)


def make_lab(root: Path):
    from lab_agent_gate.lab import Lab, init_lab

    for line in init_lab(root):
        print(f"  {line}")
    return Lab(root)


def take_effect() -> None:
    from lab_agent_gate import deploy
    from lab_agent_gate.images import Code

    try:
        done = deploy.take_effect(SETUP, dev=False, code=Code("c0de" * 10), by=os.environ.get("USER", "you"))
    except deploy.DeployError as e:
        print(f"refused, as `gc-agent up` would be:\n{e}")
        return
    print(f"in effect: settings {done['settings'][:12]}; changed: {done.get('changed') or 'nothing'}")


def page_settings(lab, port: int):
    from lab_agent_gate.lab import load_lab_settings

    from gc_agent_web.settings import Settings, Setup

    data = lab.data(SETUP)
    for sub in ("state", "scratch", "exchange"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    setup = Setup(name=SETUP, state_dir=data / "state", scratch_dir=data / "scratch",
                  exchange_dir=data / "exchange", bridge_socket=data / "no-bridge.sock",
                  settings_copies=lab.settings_copies(SETUP))
    user = load_lab_settings(lab.lab_file).page_user
    return Settings(page_url=f"http://localhost:{port}", user=user, setups={SETUP: setup},
                    settings_dir=lab.settings_repo, edit_settings=True)


def serve(settings, port: int) -> None:
    import uvicorn

    from gc_agent_web.app import create_app

    app = create_app(settings, static_dir=STATIC, reconnect=(5.0, 30.0))
    server = uvicorn.Server(uvicorn.Config(AsCaddy(app, settings.user), host="127.0.0.1", port=port,
                                           log_level="warning"))
    asyncio.run(server.serve())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--lab", type=Path, default=None, help="an empty or new folder (default: a new one in /tmp)")
    args = parser.parse_args()
    if not (STATIC / "index.html").is_file():
        raise SystemExit(f"no built page in {STATIC}: run `npm run build` in {STATIC.parent}")
    root = args.lab or Path(tempfile.mkdtemp(prefix="b13-lab-"))
    os.environ["GC_AGENT_LAB"] = str(root)
    print(f"the lab folder: {root}")
    lab = make_lab(root)
    take_effect()
    settings = page_settings(lab, args.port)
    threading.Thread(target=serve, args=(settings, args.port), daemon=True).start()
    print(f"\nopen http://localhost:{args.port} (you are {settings.user}, an admin)")
    print(f"edit in VS Code too: {lab.settings_repo}")
    print("type: up, status, quit")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line == "up":
            take_effect()
        elif line == "status":
            subprocess.run(["git", "-C", str(lab.settings_repo), "status", "--short"])
        elif line in ("quit", "exit", "q"):
            break
        elif line:
            print("type: up, status, quit")
    print(f"stopped; the lab folder stays at {root}")


if __name__ == "__main__":
    main()
