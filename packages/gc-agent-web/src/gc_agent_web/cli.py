"""`gc-agent-web serve`: the lab page's backend on a unix socket only Caddy
reaches (the volume `web_app`); never a port."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .settings import Settings, SettingsError

DEFAULT_SOCKET = Path("/run/gc-agent-web/app.sock")
DEFAULT_STATIC = Path("/opt/gc-agent-web/static")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gc-agent-web", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="serve the page on a unix socket")
    serve.add_argument("--socket", type=Path, default=DEFAULT_SOCKET)
    serve.add_argument("--static", type=Path, default=DEFAULT_STATIC, help="the built page")
    serve.add_argument("--settings", type=Path, default=None,
                       help="a JSON file of the page's settings (default: $GC_AGENT_WEB_CONFIG, JSON)")
    sub.add_parser("ping", help="exit 0 if the backend answers its health check on its socket")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        text = (args.settings.read_text() if getattr(args, "settings", None)
                else os.environ.get("GC_AGENT_WEB_CONFIG", ""))
        settings = Settings.from_json(text)
    except (SettingsError, OSError) as e:
        print(f"gc-agent-web: {e}", file=sys.stderr)
        return 1
    if args.cmd == "ping":
        return ping(DEFAULT_SOCKET, settings.host)
    import uvicorn

    from .app import create_app

    app = create_app(settings, static_dir=args.static)
    args.socket.parent.mkdir(parents=True, exist_ok=True)
    if args.socket.exists():
        args.socket.unlink()
    # 0660 through the umask: Caddy is the same user, nobody else is in the volume
    os.umask(0o007)
    uvicorn.run(app, uds=str(args.socket), proxy_headers=False, server_header=False,
                date_header=False, log_level="info")
    return 0


def ping(socket: Path, host: str) -> int:
    """The health check: `GET /health` on the backend's socket, with the
    page's own Host (the guard refuses any other), answers 200 "ok". No user
    header: the route needs none."""
    import http.client
    import socket as sock

    class UnixConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock = sock.socket(sock.AF_UNIX, sock.SOCK_STREAM)
            self.sock.settimeout(5)
            self.sock.connect(str(socket))

    try:
        conn = UnixConnection("localhost")
        conn.request("GET", "/health", headers={"Host": host})
        reply = conn.getresponse()
        status, body = reply.status, reply.read(100)
    except OSError as e:
        print(f"gc-agent-web: no answer on {socket}: {e}", file=sys.stderr)
        return 1
    print(status, body.decode(errors="replace"))
    return 0 if status == 200 and body == b"ok" else 1


if __name__ == "__main__":
    sys.exit(main())
