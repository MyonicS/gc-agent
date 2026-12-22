"""A bridge in this process, with the fake pi (fake_pi.py) as its pi."""

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from pi_bridge.client import BridgeClient
from pi_bridge.pi import Command
from pi_bridge.server import Bridge

FAKE_PI = Path(__file__).with_name("fake_pi.py")


def write_active(path: Path, campaign: str, by: str = "test") -> None:
    """The active campaign's file, as the page writes it (lab_agent_gate.campaigns)."""
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"campaign": campaign, "since": "2026-11-16T14:03:00+00:00", "by": by}))
    tmp.replace(path)


class Running:
    """A bridge being served, its fake pi's log, the active campaign's file,
    and the campaigns' session folders (`sessions` is c1's)."""

    def __init__(self, root: Path, campaign: str | None = "c1", **options):
        self.root = root
        self.campaign = campaign
        self.log = root / "pi.log"
        self.active = root / "active" / "campaign.json"
        if campaign is not None:
            write_active(self.active, campaign)
        self.sessions = root / "sessions" / "c1"
        self.sessions.mkdir(parents=True)
        self.socket = root / "sock" / "bridge.sock"
        (root / "sock").mkdir(mode=0o700)
        signal_as = options.pop("signal_as", [])
        self.kills = 0      # how often every process of the agent's user was killed

        async def start(campaign: str) -> Command:
            argv = [sys.executable, "-I", str(FAKE_PI), str(self.log),
                    "--session-dir", str(root / "sessions" / campaign), "-c"]
            return Command(argv=argv, env={"PATH": "/usr/bin:/bin", "LAB_AGENT_GATE_CAMPAIGN": campaign},
                           cwd=str(root), signal_as=signal_as)

        async def kill_agent() -> None:
            # never the real kill -1 here: it would be this user's every process
            self.kills += 1

        options.setdefault("backoff", (0.05, 0.2))
        self.bridge = Bridge(start=start, socket_path=self.socket, active_file=self.active,
                             sessions_dir=lambda c: root / "sessions" / c, kill_agent=kill_agent,
                             **options)
        self.task: asyncio.Task | None = None
        self.clients: list[BridgeClient] = []

    async def __aenter__(self):
        self.task = asyncio.create_task(self.bridge.serve())
        if self.campaign is None:
            await asyncio.wait_for(self._state("no_campaign"), 10)
        else:
            await asyncio.wait_for(self.bridge.running.wait(), 10)
        return self

    async def _state(self, state: str) -> None:
        while self.bridge.state != state:
            await asyncio.sleep(0.01)

    async def __aexit__(self, *exc):
        for c in self.clients:
            await c.close()
        self.bridge.stop()
        await asyncio.wait_for(self.task, 20)

    async def client(self) -> BridgeClient:
        c = await BridgeClient.connect(self.socket)
        self.clients.append(c)
        return c

    def got(self) -> list[dict]:
        """Every record that reached pi, in order."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [json.loads(r["got"]) for r in map(json.loads, lines) if "got" in r]

    def starts(self) -> list[list[str]]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [r["started"] for r in map(json.loads, lines) if "started" in r]

    def campaigns(self) -> list[str]:
        """The campaign in pi's environment, at each start."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [r["campaign"] for r in map(json.loads, lines) if "started" in r]

    def set_active(self, campaign: str) -> None:
        """The page makes another campaign active (the bridge reads it at switch_campaign)."""
        write_active(self.active, campaign)

    def children(self) -> list[int]:
        """The pids of what the fake pi left running in its group (`child`)."""
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [r["child"] for r in map(json.loads, lines) if "child" in r]


@pytest.fixture
def root():
    # short: a unix socket's path is at most 108 bytes, and pytest's tmp_path can be longer
    path = Path(tempfile.mkdtemp(prefix="pib-", dir="/tmp"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def bridge(root):
    """`async with bridge() as b:` serves a bridge with the fake pi."""
    return lambda **options: Running(root, **options)
