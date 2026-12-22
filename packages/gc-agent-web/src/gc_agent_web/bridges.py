"""The page's connection to each setup's pi-bridge.

One `BridgeClient` per setup, kept open from the backend's start to its
stop, connecting again after 1, 2, 5, then every 10 s. Each link keeps what
a tab needs to draw the setup now (its snapshot): whether it is connected,
the bridge's state and campaign, pi's session, the open questions, the tool
calls running and the message being written. Every record from the bridge
is published to the tabs as it comes; nothing here waits for a tab.

A lost bridge is "no connection" on the page, never "stopped".
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from pi_bridge.client import BridgeClient
from pi_bridge.dialogs import DIALOG_METHODS, ask_operator_call

logger = logging.getLogger("gc_agent_web.bridges")

RECONNECT = (1.0, 2.0, 5.0, 10.0)
REQUEST_TIMEOUT_S = 30.0


class NoConnection(Exception):
    """The setup's bridge can't be reached now."""


EMPTY_QUEUE = {"steering": [], "followUp": []}


def queue_of(record) -> dict:
    """pi's queue (a queue_update, or hello's `queue`): only its texts."""
    record = record if isinstance(record, dict) else {}
    return {key: [x for x in record.get(key) or [] if isinstance(x, str)] for key in ("steering", "followUp")}


class SetupLink:
    def __init__(self, name: str, socket: Path, publish: Callable[[str, dict], None],
                 connect: Callable[[Path], Awaitable] = BridgeClient.connect,
                 reconnect: tuple[float, ...] = RECONNECT):
        self.name = name
        self.socket = socket
        self.publish = publish            # (setup, message) -> None, never waits
        self.connect = connect
        self.reconnect = reconnect
        self.listeners: list[Callable[["SetupLink", dict, dict | None], None]] = []
        self.client = None
        self.connected = False
        self.bridge: dict = {}            # hello's bridge: state, campaign, working, compacting
        self.in_run = False               # between agent_start and agent_settled
        self.session: dict | None = None
        self.dialogs: dict[str, dict] = {}   # id -> {"request", "tool"}, in the order asked
        self.tools: dict[str, dict] = {}     # toolCallId -> its tool_execution_start
        self.turn: list[dict] = []           # the events since the last message_end
        self.queue: dict = EMPTY_QUEUE       # pi's messages not read yet: {"steering": [...], "followUp": [...]}
        self.task: asyncio.Task | None = None

    # ---- what a tab gets first ----------------------------------------------------------

    def snapshot(self) -> dict:
        return {"type": "bridge_snapshot", "setup": self.name, "connected": self.connected,
                "bridge": self.bridge, "session": self.session,
                "dialogs": list(self.dialogs.values()), "tools": list(self.tools.values()),
                "turn": list(self.turn), "queue": self.queue}

    @property
    def campaign(self) -> str | None:
        return self.bridge.get("campaign") if self.connected else None

    @property
    def working(self) -> bool:
        return bool(self.bridge.get("working"))

    def quiet_problem(self) -> str | None:
        """Why the setup is not quiet, as far as the bridge goes (the plan is
        the caller's); None if it is."""
        if not self.connected:
            return "no connection to the setup's agent"
        if self.dialogs:
            return "a question is open"
        if self.working:
            return "the agent is working"
        return None

    # ---- keeping connected --------------------------------------------------------------

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.client is not None:
            await self.client.close()

    async def run(self) -> None:
        attempt = 0
        while True:
            try:
                self.client = await self.connect(self.socket)
            except (OSError, ConnectionError, TimeoutError, ValueError) as e:
                delay = self.reconnect[min(attempt, len(self.reconnect) - 1)]
                attempt += 1
                logger.info("%s: no connection to the bridge (%s); again in %g s", self.name, e, delay)
                await asyncio.sleep(delay)
                continue
            attempt = 0
            self._hello(self.client.hello)
            try:
                while True:
                    record = await self.client.next_event()
                    self._event(record)
            except ConnectionError:
                pass
            self._lost()

    def _hello(self, hello: dict) -> None:
        self.connected = True
        self.bridge = dict(hello.get("bridge") or {})
        self.bridge.setdefault("compacting", False)
        # the hello says working, not why: in a run unless it is only compacting
        self.in_run = bool(self.bridge.get("working")) and not self.bridge["compacting"]
        self.session = hello.get("session")
        self.dialogs = {d["request"]["id"]: d for d in hello.get("dialogs", [])
                        if isinstance(d.get("request"), dict) and "id" in d["request"]}
        self.tools = {t.get("toolCallId"): t for t in hello.get("tools", [])}
        self.turn = list(hello.get("turn", []))
        self.queue = queue_of(hello.get("queue"))
        self.publish(self.name, self.snapshot())
        for listener in self.listeners:
            listener(self, hello, None)

    def _lost(self) -> None:
        self.connected = False
        self.client = None
        self.dialogs.clear()
        self.tools.clear()
        self.turn.clear()
        self.queue = EMPTY_QUEUE
        self.publish(self.name, {"type": "connection", "connected": False})

    # ---- each record from the bridge ----------------------------------------------------

    def _event(self, record: dict) -> None:
        kind = record.get("type")
        closed = None
        if kind == "extension_ui_request":
            if record.get("method") in DIALOG_METHODS and isinstance(record.get("id"), str):
                call = ask_operator_call(record)
                self.dialogs[record["id"]] = {"request": record,
                                              "tool": self.tools.get(call) if call else None}
        elif kind == "dialog_closed":
            closed = self.dialogs.pop(record.get("id"), None)
        elif kind == "tool_execution_start":
            self.tools[record.get("toolCallId")] = record
        elif kind == "tool_execution_end":
            self.tools.pop(record.get("toolCallId"), None)
        elif kind == "bridge_state":
            self.bridge["state"] = record.get("state")
            if record.get("state") != "running":
                self.in_run = False
                self.bridge["working"] = self.bridge["compacting"] = False
                self.queue = EMPTY_QUEUE         # pi's queue went with it
                self.tools.clear()
                self.turn.clear()
        elif kind == "queue_update":
            self.queue = queue_of(record)
        elif kind == "campaign_changed":
            self.bridge["campaign"] = record.get("campaign")
            self.session = None
        elif kind == "session_changed":
            self.session = record.get("session")
            self.turn.clear()
        elif kind in ("agent_start", "agent_settled"):
            self.in_run = kind == "agent_start"
            self.bridge["working"] = self.in_run or bool(self.bridge.get("compacting"))
        elif kind in ("compaction_start", "compaction_end"):
            # as the bridge has it: working while in a run or compacting (pi
            # compacts in a run when the context overflows)
            self.bridge["compacting"] = kind == "compaction_start"
            self.bridge["working"] = self.in_run or self.bridge["compacting"]
        if kind == "message_end":
            self.turn.clear()
        elif kind == "tool_execution_update":
            # only a tool's newest: each carries its whole progress so far
            # (pi-bridge's _latest_update says what keeping them all did)
            self.turn = [r for r in self.turn
                         if not (r.get("type") == kind and r.get("toolCallId") == record.get("toolCallId"))]
            self.turn.append(record)
        elif kind in ("message_start", "message_update", "tool_execution_start", "tool_execution_end"):
            self.turn.append(record)
        self.publish(self.name, {"type": "event", "event": record})
        for listener in self.listeners:
            listener(self, record, closed)

    # ---- asking the bridge --------------------------------------------------------------

    async def request(self, record: dict, timeout: float = REQUEST_TIMEOUT_S) -> dict:
        if self.client is None or not self.connected:
            raise NoConnection(f"no connection to {self.name}'s agent")
        try:
            return await self.client.request(record, timeout=timeout)
        except ConnectionError as e:
            raise NoConnection(str(e)) from None

    async def answer(self, dialog_id: str, **fields) -> dict:
        if self.client is None or not self.connected:
            raise NoConnection(f"no connection to {self.name}'s agent")
        try:
            return await self.client.answer(dialog_id, **fields)
        except ConnectionError as e:
            raise NoConnection(str(e)) from None
