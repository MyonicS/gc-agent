"""pi-bridge: one pi in RPC mode, and any number of clients on a unix socket.

The bridge runs as root in the agent container and starts pi as the agent
(pi.py). It holds pi's input and output, so the agent can't write into its
own pi; the clients (`pi-bridge chat`, the tests, the lab page) reach pi
only through the bridge's socket, in a folder only root can open. What a
client may send and gets back is in `packages/pi-bridge/protocol.md`; the
reasons are in ADR-0020.

pi doesn't care whether anyone is watching: a client that connects late gets
the open questions, the tool calls running and the events of the message in
progress (`hello`), then every event live; one that leaves changes nothing.

pi runs for the active campaign (active.py), which the page sets; with none,
no pi runs. `switch_campaign` starts pi on another, only when the setup is
quiet. The page reaches the socket through a
group pi never has (`client_gid`).
"""

import asyncio
import itertools
import json
import os
import stat
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, UTC
from pathlib import Path

from .active import read_active
from .dialogs import DIALOG_METHODS, Dialog, Dialogs
from .pi import Command, Lines, PiProcess, encode

PROTOCOL = 1

# What a client may send to pi. Not passed,
# among others: `bash` and `abort_bash` (the operator has a terminal, and the
# output would go into the agent's context), `export_html` (writes a file
# where it is told), `fork` and `clone`. Adding one is a line here and a test.
ALLOWED = frozenset({
    "prompt", "steer", "follow_up", "abort", "new_session", "switch_session", "get_state",
    "get_entries", "get_messages", "get_session_stats", "get_available_models", "set_model",
    "set_thinking_level", "compact", "set_session_name", "clear_queue"})
SESSION_COMMANDS = {"new_session", "switch_session"}
# What a client may send while no campaign is active; everything else is refused.
WITHOUT_CAMPAIGN = {"ping", "get_state", "sessions", "switch_campaign"}

# pi is started again after 2 s, 10 s, 30 s, then every 2 min, never giving
# up; after it has run for the longest wait, the next exit starts from 2 s.
BACKOFF = (2.0, 10.0, 30.0, 120.0)
# What a client may fall behind by, in records, before it is dropped: pi
# blocks when its output isn't read, so a slow client must never hold it up
# (khangkontum/pi-web's supervisor.go).
QUEUE_LIMIT = 10_000
# How long pi has to shut down after its input is closed, before its group is killed.
STOP_WAIT_S = 10.0

# Who answered a question: what a client puts as `by` in an ask_operator answer.
MAX_NAME = 40


class BridgeError(Exception):
    """The bridge can't start."""


def log(text: str) -> None:
    print(f"pi-bridge: {text}", file=sys.stderr, flush=True)


def short_name(by: object) -> bool:
    """Letters, digits and `.-_ `, at most 40 (lab-agent-ask checks the same)."""
    return (isinstance(by, str) and 1 <= len(by) <= MAX_NAME
            and all(c.isalnum() or c in "._- " for c in by))


def by_problem(value: str) -> str | None:
    """Why an ask_operator answer's `by` is refused, or None."""
    try:
        data = json.loads(value)
    except ValueError:
        return None      # a plain label: no `by`
    if isinstance(data, dict) and "by" in data and not short_name(data["by"]):
        return f"by must be a short name: letters, digits, '.-_ ', at most {MAX_NAME}"
    return None


def answer_problem(fields: dict) -> str | None:
    """An answer is exactly one of a value, a confirmation or a cancel."""
    if fields.keys() == {"value"} and isinstance(fields["value"], str):
        return None
    if fields.keys() == {"confirmed"} and isinstance(fields["confirmed"], bool):
        return None
    if fields == {"cancelled": True}:
        return None
    return "an answer is one of: value (a string), confirmed (true or false), cancelled: true"


def give_group(path: Path, gid: int | None, mode: int) -> None:
    """`path` gets `mode`, and the clients' group if there is one; refuse
    if either doesn't hold afterwards."""
    if gid is not None:
        try:
            os.chown(path, -1, gid, follow_symlinks=False)
        except PermissionError:
            raise BridgeError(f"{path} can't be given the group {gid}: the bridge is not in it") from None
    os.chmod(path, mode)
    st = os.lstat(path)
    if stat.S_IMODE(st.st_mode) != mode or (gid is not None and st.st_gid != gid):
        raise BridgeError(f"{path} could not be made {mode:o}" + (f" with the group {gid}" if gid else ""))


def prepare_socket_folder(socket_path: Path, gid: int | None = None) -> None:
    """The socket's folder: ours, never a link; 0700, or 0750 with the
    clients' group (the page's backend) when there is one. Refuse otherwise."""
    folder = socket_path.parent
    try:
        st = os.lstat(folder)
    except FileNotFoundError:
        os.mkdir(folder, 0o700)
        st = os.lstat(folder)
    if not stat.S_ISDIR(st.st_mode):
        raise BridgeError(f"{folder} is not a folder")
    if st.st_uid != os.geteuid():
        raise BridgeError(f"{folder} belongs to uid {st.st_uid}, not to the bridge's {os.geteuid()}")
    give_group(folder, gid, 0o750 if gid is not None else 0o700)
    if os.path.lexists(socket_path):
        os.unlink(socket_path)


def answer_of(fields: dict) -> dict | None:
    """What every client is told was answered (dialog_closed's `answer`), or
    None for a hold, which doesn't close the card (protocol.md)."""
    if "cancelled" in fields:
        return {"dismissed": True}
    if "confirmed" in fields:
        return {"confirmed": fields["confirmed"]}
    value = fields["value"]
    try:
        data = json.loads(value)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {"label": value}     # a plain option label
    if data.get("hold") is True:
        return None
    answer = {k: data[k] for k in ("chose", "wrote", "dismissed", "by") if k in data}
    return answer or {"label": value}


def first_user_text(path: Path, max_lines: int = 200) -> str | None:
    """The first thing the operator wrote in a session file, shortened: the
    chat's name in a list of chats."""
    try:
        with path.open(encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(max_lines), f):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                message = entry.get("message") if isinstance(entry, dict) else None
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                content = message.get("content")
                if isinstance(content, list):
                    content = " ".join(b.get("text", "") for b in content
                                       if isinstance(b, dict) and b.get("type") == "text")
                if isinstance(content, str) and content.strip():
                    text = " ".join(content.split())
                    return text if len(text) <= 80 else text[:79] + "…"
    except OSError:
        return None
    return None


def session_files(folder: Path) -> list[tuple[float, Path]]:
    """The campaign's session files with their times, newest first."""
    found = []
    for path in folder.glob("*.jsonl"):
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            found.append((st.st_mtime, path))
    found.sort(reverse=True)
    return found


def list_sessions(folder: Path) -> list[dict]:
    """The campaign's session files, newest first."""
    found = session_files(folder)
    return [{"path": str(path),
             "modified": datetime.fromtimestamp(mtime, UTC).isoformat(timespec="seconds"),
             "first_message": first_user_text(path)}
            for mtime, path in found]


def empty_queue() -> dict:
    """pi's queue with nothing in it: the steers and follow-ups not yet read."""
    return {"steering": [], "followUp": []}


def strings(value) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


class Client:
    """One connected client: what it is sent waits in a bounded queue, and a
    task writes it out. A client whose queue is full is dropped."""

    def __init__(self, writer: asyncio.StreamWriter, limit: int):
        self.writer = writer
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(limit)
        self.pump_task = asyncio.create_task(self._pump())

    def send(self, data: bytes) -> bool:
        try:
            self.queue.put_nowait(data)
            return True
        except asyncio.QueueFull:
            return False

    async def _pump(self) -> None:
        try:
            while True:
                self.writer.write(await self.queue.get())
                await self.writer.drain()
        except (ConnectionError, OSError):
            self.writer.close()

    def close(self) -> None:
        self.pump_task.cancel()
        self.writer.close()


class Bridge:
    def __init__(self, start: Callable[[str], Awaitable[Command]], socket_path: Path, active_file: Path,
                 sessions_dir: Callable[[str], Path], kill_agent: Callable[[], Awaitable[None]], *,
                 client_gid: int | None = None, backoff: tuple[float, ...] = BACKOFF,
                 queue_limit: int = QUEUE_LIMIT, stop_wait: float = STOP_WAIT_S, setup: str = ""):
        self.setup = setup                  # the setup's name, for the log
        self.start = start                  # prepares pi for a campaign and gives its command line, each start
        self.socket_path = Path(socket_path)
        self.active_file = Path(active_file)
        self.sessions_dir = sessions_dir    # a campaign's session folder
        self.kill_agent = kill_agent        # kills every process of the agent's user, at a switch
        self.client_gid = client_gid        # the clients' group (the page), or None: root only
        self.backoff = backoff
        self.queue_limit = queue_limit
        self.stop_wait = stop_wait

        self.campaign: str | None = None    # read from the active file at the start and at a switch
        # "starting", then "running"; "restarting" while pi is down; "no_campaign"
        self.state = "starting"
        self.running = asyncio.Event()      # set while pi runs and has answered
        self.stopping = asyncio.Event()
        self.wake = asyncio.Event()         # a switch asked for while pi is down
        # the switch asked for and not yet made: (the campaign, the client, its id)
        self.switch: tuple[str, Client, object] | None = None
        self.in_run = False                 # between pi's agent_start and agent_settled
        self.compacting = False             # between compaction_start and compaction_end
        self.queue = empty_queue()          # pi's last queue_update: the messages it hasn't read yet
        self.tasks: set[asyncio.Task] = set()
        self.clients: set[Client] = set()
        self.pi: PiProcess | None = None
        self.session: dict | None = None    # from pi's get_state
        self.dialogs = Dialogs()
        self.timeouts: dict[str, asyncio.TimerHandle] = {}
        self.tools: dict[str, dict] = {}    # tool_execution_start of each tool call running
        # the events since the last message_end; of a tool's updates, only its latest
        self.turn: list[dict] = []
        # the bridge's id of each command sent to pi -> (the client, its own id, the command);
        # the client is None for the bridge's own get_state
        self.pending: dict[str, tuple[Client | None, object, str]] = {}
        self.ids = itertools.count(1)

    # ---- running ---------------------------------------------------------------------------

    async def serve(self) -> None:
        """Serve until stop(): the socket, and pi, started again whenever it exits."""
        prepare_socket_folder(self.socket_path, self.client_gid)
        self.campaign, why = read_active(self.active_file)
        # the three lines the container's log always has: this start, each pi
        # start and each pi exit
        log(f"started: setup {self.setup or '?'}, socket {self.socket_path}, clients' group "
            f"{self.client_gid if self.client_gid is not None else 'none (root only)'}, "
            f"active campaign {self.campaign or 'none'}")
        if self.campaign is None:
            log(why)
        server = await asyncio.start_unix_server(self._serve_client, path=str(self.socket_path))
        try:
            give_group(self.socket_path, self.client_gid, 0o660 if self.client_gid is not None else 0o600)
        except BridgeError:
            server.close()
            raise
        keeper = asyncio.create_task(self._keep_pi())
        try:
            await self.stopping.wait()
        finally:
            server.close()
            if self.pi is not None:
                self.pi.close_input()
            try:
                await asyncio.wait_for(asyncio.shield(keeper), self.stop_wait)
            except TimeoutError:
                log(f"pi did not stop within {self.stop_wait:g} s; killing its group")
                if self.pi is not None:
                    await self.pi.kill()
                keeper.cancel()
                await asyncio.gather(keeper, return_exceptions=True)
            for task in list(self.tasks):
                task.cancel()
            for client in list(self.clients):
                client.close()
            if os.path.lexists(self.socket_path):
                os.unlink(self.socket_path)

    def _chat_to_continue(self) -> str:
        """The chat pi continues (-c: the campaign's latest session), or a new one."""
        try:
            found = session_files(self.sessions_dir(self.campaign))
        except OSError:
            found = []
        return f"{found[0][1].name} (its latest)" if found else "a new one"

    def stop(self) -> None:
        """SIGTERM: pi's input is closed (its orderly shutdown), its group
        killed if it hasn't exited after stop_wait."""
        self.stopping.set()

    async def _keep_pi(self) -> None:
        loop = asyncio.get_running_loop()
        attempt = 0
        while not self.stopping.is_set():
            if self.switch is not None:
                await self._make_switch()
                attempt = 0
            if self.campaign is None:
                self._set_state("no_campaign")
                await self._sleep(None)       # until a switch, or the stop
                continue
            started = loop.time()
            log(f"starting pi: campaign {self.campaign}, chat {self._chat_to_continue()}")
            try:
                self.pi = await PiProcess.start(await self.start(self.campaign))
            except Exception as e:      # noqa: BLE001 -- any failure to start is retried
                reason = f"pi could not start: {e}"
            else:
                if self.switch is not None:   # asked for while pi was being prepared
                    self._stop_for_switch(self.pi)
                self._ask_pi_state()
                await self._read_pi(self.pi)
                reason = await self.pi.ended()     # and what it left in its group killed
            log(reason)
            self.pi = None
            self._pi_gone(reason)
            if self.stopping.is_set():
                break
            if self.switch is not None:
                continue                      # pi was stopped for a switch: no wait
            if loop.time() - started >= self.backoff[-1]:
                attempt = 0
            delay = self.backoff[min(attempt, len(self.backoff) - 1)]
            attempt += 1
            self._set_state("restarting", retry_in_s=delay)
            await self._sleep(delay)

    async def _sleep(self, delay: float | None) -> None:
        """Wait `delay` seconds (for ever if None), or less if a switch or the stop comes."""
        stop, wake = asyncio.ensure_future(self.stopping.wait()), asyncio.ensure_future(self.wake.wait())
        try:
            await asyncio.wait({stop, wake}, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stop.cancel()
            wake.cancel()
            self.wake.clear()

    # ---- switching campaigns ---------------------------------------------------------------

    def _not_quiet(self) -> str | None:
        """Why the setup is not quiet, or None: a switch never cuts a run or a question off."""
        if self.dialogs.open:
            return "the setup is not quiet: a question is open"
        if self.in_run:
            return "the setup is not quiet: the agent is working"
        if self.compacting:
            return "the setup is not quiet: pi is compacting its context"
        return None

    def _switch_campaign(self, client: Client, record_id) -> None:
        """Read the active campaign again and start pi on it, when the setup is quiet."""
        campaign, why = read_active(self.active_file)
        if campaign is None:
            return self._refuse(client, record_id, "switch_campaign", why)
        if self.switch is not None:
            return self._refuse(client, record_id, "switch_campaign", "a switch is already under way")
        if campaign == self.campaign:
            return self._send(client, {"type": "response", "id": record_id, "command": "switch_campaign",
                                       "success": True, "data": {"campaign": campaign}})
        if problem := self._not_quiet():
            return self._refuse(client, record_id, "switch_campaign", problem)
        log(f"switching from campaign {self.campaign} to {campaign}")
        self.switch = (campaign, client, record_id)
        if self.pi is not None:
            self._stop_for_switch(self.pi)
        self.wake.set()

    def _stop_for_switch(self, pi: PiProcess) -> None:
        """pi stopped as at SIGTERM: its input closed, its group killed if it
        hasn't exited after stop_wait."""
        pi.close_input()
        task = asyncio.create_task(self._kill_if_still_running(pi))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _kill_if_still_running(self, pi: PiProcess) -> None:
        await asyncio.sleep(self.stop_wait)
        if self.pi is pi:
            log(f"pi did not stop within {self.stop_wait:g} s for the switch; killing its group")
            await pi.kill()

    async def _make_switch(self) -> None:
        """pi is down: every process of the agent's user is killed (what the
        agent left running belongs to the old campaign), then the new
        campaign is pi's, and every client is told."""
        campaign, client, record_id = self.switch
        self.switch = None
        await self.kill_agent()
        self.campaign = campaign
        self.session = None
        self._set_state("starting")
        self._broadcast(encode({"type": "campaign_changed", "campaign": campaign}))
        self._send(client, {"type": "response", "id": record_id, "command": "switch_campaign",
                            "success": True, "data": {"campaign": campaign}})

    def _set_state(self, state: str, **extra) -> None:
        self.state = state
        self._broadcast(encode({"type": "bridge_state", "state": state, **extra}))

    def hello(self) -> dict:
        """What a client gets first: everything it needs to draw the chat as
        it is now. The history before the message in progress comes from
        get_entries."""
        return {"type": "hello",
                "bridge": {"state": self.state, "campaign": self.campaign, "protocol": PROTOCOL,
                           "working": self.in_run or self.compacting, "compacting": self.compacting},
                "session": self.session,
                "queue": self.queue,
                "dialogs": self.dialogs.snapshot(),
                "tools": list(self.tools.values()),
                "turn": list(self.turn)}

    # ---- from pi ---------------------------------------------------------------------------

    async def _read_pi(self, pi: PiProcess) -> None:
        while (line := await pi.lines.next()) is not None:
            try:
                self._from_pi(line)
            except Exception as e:      # noqa: BLE001 -- one odd record must not end the watch over pi
                log(f"a record from pi that could not be used, dropped: {type(e).__name__}: {e}")

    def _from_pi(self, line: bytes) -> None:
        """One record from pi: kept where a later client needs it, and passed on."""
        try:
            record = json.loads(line)
        except ValueError:
            log("a line from pi that is not JSON, dropped")
            return
        if not isinstance(record, dict):
            return
        kind = record.get("type")
        if kind == "response":
            self._from_pi_response(record)
            return
        if kind == "extension_ui_request":
            if record.get("method") in DIALOG_METHODS and isinstance(record.get("id"), str):
                self._dialog_opened(self.dialogs.add(record, self.tools))
        elif kind == "tool_execution_start":
            self.tools[record.get("toolCallId")] = record
        elif kind == "tool_execution_end":
            self.tools.pop(record.get("toolCallId"), None)
        elif kind in ("agent_start", "agent_settled"):
            # agent_end alone is not the end: pi may retry, recover or go on
            # with a queued message; agent_settled says it won't (pi's docs/json.md)
            self.in_run = kind == "agent_start"
        elif kind in ("compaction_start", "compaction_end"):
            self.compacting = kind == "compaction_start"
        elif kind == "queue_update":
            self.queue = {"steering": strings(record.get("steering")), "followUp": strings(record.get("followUp"))}
        if kind == "message_end":
            self.turn.clear()
        elif kind == "tool_execution_update":
            self._latest_update(record)
        elif kind not in ("extension_ui_request", "queue_update"):     # the queue is in hello's own field
            self.turn.append(record)
        self._broadcast(line + b"\n")
        if kind == "tool_execution_end":
            # pi closed its dialog (an abort, or the extension's clock) and says nothing
            for dialog in self.dialogs.of_tool(record.get("toolCallId")):
                self._dialog_closed(dialog, "tool_ended")

    def _latest_update(self, record: dict) -> None:
        """Keep a tool's latest update in the turn, in place of its earlier
        ones: each carries the tool's whole progress so far (pi's partialResult).
        A turn lasts as long as its tool calls; kept, the updates of two
        analysts filled the agent's 16 GB in under three minutes."""
        call = record.get("toolCallId")
        self.turn = [r for r in self.turn
                     if not (r.get("type") == "tool_execution_update" and r.get("toolCallId") == call)]
        self.turn.append(record)

    def _from_pi_response(self, record: dict) -> None:
        bridge_id = record.get("id")
        entry = self.pending.pop(bridge_id, None) if isinstance(bridge_id, str) else None
        if entry is None:
            log(f"a response nobody waits for: {record.get('command')}")
            return
        client, client_id, command = entry
        if client is None:
            if record.get("success"):
                self._session_state(record.get("data") or {})
            return
        data = record.get("data")
        if (command in SESSION_COMMANDS and record.get("success")
                and not (isinstance(data, dict) and data.get("cancelled"))):
            self.turn.clear()
            self.tools.clear()
            self._ask_pi_state()
        reply = {k: v for k, v in record.items() if k != "id"}
        if client_id is not None:
            reply["id"] = client_id
        self._send(client, reply)

    def _ask_pi_state(self) -> None:
        """The bridge's own get_state, after pi starts and after each switch."""
        if self.pi is None:
            return
        bridge_id = f"bridge-{next(self.ids)}"
        self.pending[bridge_id] = (None, None, "get_state")
        self.pi.writer.write(encode({"type": "get_state", "id": bridge_id}))

    def _session_state(self, data: dict) -> None:
        session = {k: data[k] for k in ("sessionFile", "sessionId", "sessionName") if k in data}
        changed = session.get("sessionFile") != (self.session or {}).get("sessionFile")
        self.session = session
        if changed:
            self._broadcast(encode({"type": "session_changed", "session": session}))
        if self.state != "running":
            self._set_state("running")
            self.running.set()

    def _pi_gone(self, reason: str) -> None:
        """pi exited: every command waiting is answered with why, and every
        question is closed (it belonged to the pi that died)."""
        self.running.clear()
        for client, client_id, command in self.pending.values():
            if client is not None:
                reply = {"type": "response", "command": command, "success": False, "error": reason}
                if client_id is not None:
                    reply["id"] = client_id
                self._send(client, reply)
        self.pending.clear()
        for dialog in self.dialogs.all():
            self._dialog_closed(dialog, "pi_exited")
        self.tools.clear()
        self.turn.clear()
        self.in_run = self.compacting = False
        self.queue = empty_queue()

    # ---- the open questions ----------------------------------------------------------------

    def _dialog_opened(self, dialog: Dialog) -> None:
        timeout = dialog.request.get("timeout")
        if isinstance(timeout, (int, float)) and timeout > 0:
            self.timeouts[dialog.id] = asyncio.get_running_loop().call_later(
                timeout / 1000, self._dialog_expired, dialog.id)

    def _dialog_expired(self, dialog_id: str) -> None:
        self.timeouts.pop(dialog_id, None)
        dialog = self.dialogs.remove(dialog_id)
        if dialog is not None:
            self._dialog_closed(dialog, "timeout")

    def _dialog_closed(self, dialog: Dialog, reason: str, answer: dict | None = None) -> None:
        handle = self.timeouts.pop(dialog.id, None)
        if handle is not None:
            handle.cancel()
        self._broadcast(encode(dialog.closed(reason, answer)))

    # ---- the clients -----------------------------------------------------------------------

    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = Client(writer, self.queue_limit)
        # the snapshot and joining in one step, with no await between: no live
        # event can come before the snapshot or fall between the two
        client.send(encode(self.hello()))
        self.clients.add(client)
        lines = Lines(reader)
        try:
            while (line := await lines.next()) is not None:
                await self._from_client(client, line)
        except (ConnectionError, OSError):
            pass
        finally:
            self.clients.discard(client)
            client.close()

    def _send(self, client: Client, record: dict) -> None:
        if not client.send(encode(record)):
            self._drop(client)

    def _broadcast(self, data: bytes) -> None:
        for client in list(self.clients):
            if not client.send(data):
                self._drop(client)

    def _drop(self, client: Client) -> None:
        if client in self.clients:
            log(f"a client fell {self.queue_limit} records behind; dropped")
            self.clients.discard(client)
        client.close()

    def _refuse(self, client: Client, record_id, command, reason: str) -> None:
        self._send(client, {"type": "refused", "id": record_id, "command": command, "reason": reason})

    async def _from_client(self, client: Client, line: bytes) -> None:
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if not isinstance(record, dict) or not isinstance(record.get("type"), str):
            return self._refuse(client, None, None, "a record is a JSON object with a type")
        kind, record_id = record["type"], record.get("id")
        if kind == "ping":
            self._send(client, {"type": "pong", "id": record_id, "state": self.state})
        elif kind == "sessions":
            sessions = [] if self.campaign is None else list_sessions(self.sessions_dir(self.campaign))
            self._send(client, {"type": "sessions", "id": record_id, "sessions": sessions})
        elif kind == "switch_campaign":
            self._switch_campaign(client, record_id)
        elif self.campaign is None and kind not in WITHOUT_CAMPAIGN:
            self._refuse(client, record_id, kind, "no active campaign")
        elif kind == "extension_ui_response":
            await self._answer(client, record)
        elif kind in ALLOWED:
            await self._forward(client, record)
        else:
            self._refuse(client, record_id, kind, f"{kind} is not passed to pi by the bridge")

    def _session_path_problem(self, path) -> str | None:
        """switch_session goes only to one of the campaign's own session files."""
        if not isinstance(path, str):
            return "sessionPath must be a path"
        p = Path(path)
        folder = self.sessions_dir(self.campaign)
        if not p.is_absolute() or p.parent != folder or p.suffix != ".jsonl":
            return f"{path} is not one of the campaign's sessions in {folder}"
        try:
            st = os.lstat(p)
        except OSError:
            return f"{path} does not exist"
        if not stat.S_ISREG(st.st_mode):
            return f"{path} is not a session file"
        return None

    async def _forward(self, client: Client, record: dict) -> None:
        kind, record_id = record["type"], record.get("id")
        if self.pi is None or self.state != "running":
            reply = {"type": "response", "command": kind, "success": False,
                     "error": f"pi is not running ({self.state})"}
            if record_id is not None:
                reply["id"] = record_id
            return self._send(client, reply)
        if kind in SESSION_COMMANDS:
            if kind == "switch_session" and (problem := self._session_path_problem(record.get("sessionPath"))):
                return self._refuse(client, record_id, kind, problem)
            if "parentSession" in record:
                return self._refuse(client, record_id, kind, "parentSession is not passed to pi")
            end = record.pop("end_open_questions", False)
            if self.dialogs.open:
                if end is not True:
                    return self._refuse(client, record_id, kind,
                                        "a question is open, and switching chats ends it; "
                                        "send end_open_questions: true to end it")
                # ended explicitly, rather than relying on what pi does with them
                for dialog in self.dialogs.all():
                    self.pi.writer.write(encode({"type": "extension_ui_response", "id": dialog.id,
                                                 "cancelled": True}))
                    self._dialog_closed(dialog, "cancelled")
        bridge_id = f"b{next(self.ids)}"
        self.pending[bridge_id] = (client, record_id, kind)
        await self.pi.write(encode({**record, "id": bridge_id}))

    async def _answer(self, client: Client, record: dict) -> None:
        """An answer to an open question: the first one is passed to pi, and
        every client is told the question is closed."""
        dialog_id = record.get("id")
        dialog = self.dialogs.get(dialog_id)
        if dialog is None:
            return self._refuse(client, dialog_id, "extension_ui_response",
                                "already answered, or not an open question")
        fields = {k: v for k, v in record.items() if k not in ("type", "id")}
        problem = answer_problem(fields)
        if problem is None and "value" in fields and dialog.tool_call_id is not None:
            problem = by_problem(fields["value"])
        if problem is None and self.pi is None:
            problem = "pi is not running"
        if problem:
            return self._refuse(client, dialog_id, "extension_ui_response", problem)
        self.dialogs.remove(dialog.id)
        self._dialog_closed(dialog, "answered", answer_of(fields))
        await self.pi.write(encode({"type": "extension_ui_response", "id": dialog.id, **fields}))
