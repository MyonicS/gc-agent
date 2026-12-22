"""`pi-bridge serve`: the agent container's main process. `pi-bridge ping`:
its health check (the bridge answers and pi is running). `pi-bridge chat`:
a chat in the terminal, attached to the bridge."""

import argparse
import asyncio
import os
import signal
import sys
from collections.abc import Mapping

from .active import DEFAULT_ACTIVE
from .chat import DEFAULT_PI, run_chat
from .client import DEFAULT_SOCKET, BridgeClient
from .pi import container_command, kill_agent_processes, sessions_dir
from .server import Bridge, BridgeError

# What `pi-bridge ping` counts as healthy: pi runs, or no campaign is active
# yet and the bridge waits for the page to make one.
HEALTHY = {"running", "no_campaign"}


def client_gid(env: Mapping[str, str]) -> int | None:
    """The clients' group (the page's backend) from PI_BRIDGE_CLIENT_GID;
    None without it: the socket is root's alone."""
    value = env.get("PI_BRIDGE_CLIENT_GID", "")
    if not value:
        return None
    if not value.isdigit() or int(value) == 0:
        raise ValueError(f"PI_BRIDGE_CLIENT_GID must be a group number above 0, not {value!r}")
    return int(value)


async def serve(socket_path: str) -> None:
    instrument = os.environ.get("LAB_AGENT_GATE_INSTRUMENT", "")
    gid = client_gid(os.environ)
    # nothing the agent can write is read by root: not its working folder
    os.chdir("/")

    async def start(campaign: str):
        return await container_command(campaign, instrument, os.environ)

    bridge = Bridge(start=start, socket_path=socket_path, active_file=DEFAULT_ACTIVE,
                    sessions_dir=sessions_dir, kill_agent=kill_agent_processes, client_gid=gid,
                    setup=instrument)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, bridge.stop)
    await bridge.serve()      # its first log line says the setup, the socket and the campaign


async def ping(socket_path: str) -> int:
    client = await BridgeClient.connect(socket_path, timeout=5)
    try:
        state = (await client.request({"type": "ping"}, timeout=5))["state"]
    finally:
        await client.close()
    print(state)
    return 0 if state in HEALTHY else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="pi-bridge", description=__doc__)
    parser.add_argument("--socket", default=str(DEFAULT_SOCKET))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="start pi and serve its clients (as root, in the agent container)")
    sub.add_parser("ping", help="exit 0 if the bridge answers and pi is running")
    chat = sub.add_parser("chat", help="a chat in the terminal; /quit leaves pi running")
    chat.add_argument("--by", default="operator", help="who answers the agent's questions (default: operator)")
    chat.add_argument("--pi", default=DEFAULT_PI, help="pi's package folder (@earendil-works/pi-coding-agent)")
    args = parser.parse_args()
    try:
        if args.cmd == "serve":
            asyncio.run(serve(args.socket))
            return 0
        if args.cmd == "chat":
            return run_chat(args.socket, args.by, args.pi)
        return asyncio.run(ping(args.socket))
    except (BridgeError, ValueError, OSError) as e:
        print(f"pi-bridge: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
