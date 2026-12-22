"""Fake bridges for the page's backend: a `BridgeClient` stand-in per setup,
fed by the test."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

from starlette.testclient import TestClient

from gc_agent_web.app import create_app
from gc_agent_web.settings import Models, Settings, Setup

PAGE = "http://localhost:8420"
USER = "Anna"


class FakeClient:
    """What SetupLink uses of BridgeClient: hello, next_event, request, answer, close."""

    def __init__(self, bridge: "FakeBridge"):
        self.bridge = bridge
        self.hello = json.loads(json.dumps(bridge.hello()))
        self.events: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def next_event(self, timeout=None):
        record = await self.events.get()
        if record is None:
            raise ConnectionError("the bridge closed the connection")
        return record

    async def request(self, record, timeout=30.0):
        return await self.bridge.handle(record)

    async def answer(self, dialog_id, timeout=10.0, **fields):
        self.bridge.sent.append({"type": "extension_ui_response", "id": dialog_id, **fields})
        dialog = self.bridge.dialogs.pop(dialog_id, None)
        if dialog is None:
            return {"type": "refused", "id": dialog_id, "reason": "already answered"}
        value = json.loads(fields.get("value", "{}"))
        closed = {"type": "dialog_closed", "id": dialog_id, "reason": "answered",
                  "toolCallId": dialog["tool"]["toolCallId"]}
        if not value.get("hold"):
            closed["answer"] = value
        self.bridge.emit(closed)
        return closed

    async def close(self):
        self.closed = True


class FakeBridge:
    """One setup's bridge: what the page sent it (`sent`), and events it emits."""

    def __init__(self, campaign: str | None = "c1"):
        self.campaign = campaign
        self.working = False
        self.dialogs: dict[str, dict] = {}
        self.sent: list[dict] = []
        self.clients: list[FakeClient] = []
        self.up = True
        self.loop: asyncio.AbstractEventLoop | None = None
        self.refuse: dict[str, str] = {}      # command -> reason it is refused
        self.model = "glm"
        self.thinking = "off"
        self.start = "glm"                    # pi's start model: a new session starts on it, as pi's does
        self.queued: list[str] = []           # steers pi holds until the current tool calls are done

    def hello(self) -> dict:
        return {"type": "hello",
                "bridge": {"state": "running" if self.campaign else "no_campaign",
                           "campaign": self.campaign, "protocol": 1, "working": self.working},
                "session": {"sessionFile": f"/scratch/sessions/{self.campaign}/one.jsonl"} if self.campaign else None,
                "dialogs": list(self.dialogs.values()), "tools": [], "turn": []}

    async def connect(self, path):
        self.loop = asyncio.get_running_loop()
        if not self.up:
            raise ConnectionRefusedError("the bridge is down")
        client = FakeClient(self)
        self.clients.append(client)
        return client

    def emit(self, record: dict) -> None:
        """An event from the bridge to every connected client (from any thread)."""
        def put():
            for c in self.clients:
                c.events.put_nowait(record)
        if self.loop is None:
            raise RuntimeError("nobody connected yet")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            put()
        else:
            self.loop.call_soon_threadsafe(put)

    def drop(self) -> None:
        """The bridge goes away: every connection ends; connecting fails until up again."""
        self.up = False
        clients, self.clients = self.clients, []
        def put():
            for c in clients:
                c.events.put_nowait(None)
        self.loop.call_soon_threadsafe(put)

    def ask(self, call: str = "t1", dialog: str = "d1", header: str = "Next", timed: bool = False) -> dict:
        """The agent asks a question: its tool call and its dialog."""
        tool = {"type": "tool_execution_start", "toolCallId": call, "toolName": "ask_operator",
                "args": {"mode": "timed" if timed else "blocking", "header": header, "question": "Which?",
                         "options": [{"label": "A"}, {"label": "B"}], "recommended": 1}}
        request = {"type": "extension_ui_request", "id": dialog, "method": "select",
                   "title": json.dumps({"ask_operator": call, "deadline": None}),
                   "options": ["A", "B", "Type something."]}
        self.dialogs[dialog] = {"request": request, "tool": tool}
        self.emit(tool)
        self.emit(request)
        return request

    async def handle(self, record: dict) -> dict:
        self.sent.append(record)
        kind = record["type"]
        if kind in self.refuse:
            return {"type": "refused", "id": record.get("id"), "command": kind, "reason": self.refuse[kind]}
        reply = {"type": "response", "command": kind, "success": True}
        if kind == "get_state":
            reply["data"] = {"sessionFile": f"/scratch/sessions/{self.campaign}/one.jsonl",
                             "model": {"id": self.model, "provider": "lab"}, "thinkingLevel": self.thinking,
                             "messageCount": 0}
        elif kind == "set_model":
            self.model = record["modelId"]
        elif kind == "set_thinking_level":
            self.thinking = record["level"]
        elif kind == "new_session":
            self.model, self.thinking = self.start, "off"
        elif kind == "switch_campaign":
            # the bridge reads the active file the page wrote
            active = json.loads((self.active_file).read_text())["campaign"]
            reply["data"] = {"campaign": active}
            if active != self.campaign:
                self.campaign = active
                self.emit({"type": "campaign_changed", "campaign": active})
                self.emit({"type": "bridge_state", "state": "running"})
                self.emit({"type": "session_changed",
                           "session": {"sessionFile": f"/scratch/sessions/{active}/new.jsonl"}})
        elif kind == "steer":
            self.queued.append(record["message"])
        elif kind == "clear_queue":
            reply["data"] = {"steering": self.queued, "followUp": []}
            self.queued = []
        elif kind == "prompt" and self.working:
            reply = {"type": "response", "command": kind, "success": False, "error": "streaming"}
        return reply

    def sent_types(self) -> list[str]:
        return [r["type"] for r in self.sent]


def make_setup(root: Path, name: str) -> Setup:
    base = root / name
    for sub in ("state", "scratch", "exchange", "settings"):
        (base / sub).mkdir(parents=True)
    return Setup(name=name, state_dir=base / "state", scratch_dir=base / "scratch",
                 exchange_dir=base / "exchange", bridge_socket=base / "bridge.sock",
                 settings_copies=base / "settings")


class Page:
    """The backend, its fake bridges and its folders; `http` is a test client as Caddy's."""

    def __init__(self, root: Path, names=("sim-gc",), settings_dir: Path | None = None,
                 edit_settings: bool = False, with_tiled: bool = False, **app_options):
        self.setups = {n: make_setup(root, n) for n in names}
        if with_tiled:
            # a Tiled for each setup, as `up` names it; the test gives the client (`tiled=`)
            (root / "tiled-key").write_text("TILED_API_KEY=not-read\n")
            self.setups = {n: replace(s, tiled_uri=f"http://gc-agent-{n}-tiled-1:8000",
                                      tiled_ro_key_file=root / "tiled-key", tiled_setup_uri="http://tiled:8000")
                           for n, s in self.setups.items()}
        self.bridges = {n: FakeBridge() for n in names}
        for name, bridge in self.bridges.items():
            bridge.active_file = self.setups[name].state_dir / "active" / "campaign.json"
        self.settings = Settings(page_url=PAGE, user=USER, setups=self.setups,
                                 roles={"Vic": "viewer", "Otto": "operator"},
                                 models=Models(start="glm", thinking={"glm": None, "opus": "high"}, test="glm",
                                               backends={"glm": "institute", "opus": "anthropic"},
                                               roles={"analyst": "glm", "reviewer": "opus"},
                                               labels={"opus": "Opus 5.5"}),
                                 settings_dir=settings_dir, edit_settings=edit_settings)

        async def connect(path):
            name = Path(path).parent.name
            return await self.bridges[name].connect(path)

        self.app = create_app(self.settings, connect=connect, reconnect=(0.05, 0.1), **app_options)

    def client(self, user: str | None = USER, origin: str | None = PAGE, host: str = "localhost:8420") -> TestClient:
        headers = {"host": host}
        if user is not None:
            headers["remote-user"] = user
        if origin is not None:
            headers["origin"] = origin
        return TestClient(self.app, base_url=f"http://{host}", headers=headers)

    def setup(self, name="sim-gc") -> Setup:
        return self.setups[name]

    def bridge(self, name="sim-gc") -> FakeBridge:
        return self.bridges[name]

    @property
    def lab(self):
        return self.app.app.state.lab


def wait(predicate, timeout=15.0):
    """Until predicate() is true; the app runs in the test client's thread."""
    import time
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting")
        time.sleep(0.01)
