"""The trial against the real pi.

The bridge, this PC's pi (the version the agent's image locks), our
ask_operator extension, and a scripted model: an OpenAI-compatible server in
this file that answers each request by a rule on its last message. No real
model is called. Driven through pi_bridge.client, as the lab page is.

`slow`: run with `uv run pytest -m slow`. Skipped where pi isn't installed
(set PI_PACKAGE to its package folder) or isn't the image's version.
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from lab_agent_gate import pi_config
from lab_agent_gate.llm_proxy import only_pis
from pi_bridge.client import BridgeClient
from pi_bridge.pi import Command
from pi_bridge.server import Bridge

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parents[3]
ASK_EXTENSION = REPO / "packages/lab-agent-gate/pi-extensions/lab-agent-ask/index.ts"
LOCK = REPO / "deployment/pi/package-lock.json"
# A timed question's wait in this trial (the extension's LAB_AGENT_ASK_TEST_WAIT_MS).
TEST_WAIT_MS = 1500
START_TIMEOUT = 60.0


def pi_package() -> Path | None:
    root = os.environ.get("PI_PACKAGE")
    if not root:
        try:
            npm = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        root = f"{npm.stdout.strip()}/@earendil-works/pi-coding-agent"
    path = Path(root)
    return path if (path / "package.json").is_file() else None


def image_version() -> str:
    lock = json.loads(LOCK.read_text())
    return lock["packages"]["node_modules/@earendil-works/pi-coding-agent"]["version"]


@pytest.fixture(scope="module")
def pi_cli() -> Path:
    package = pi_package()
    if package is None:
        pytest.skip("pi is not installed here (set PI_PACKAGE to its package folder)")
    version = json.loads((package / "package.json").read_text())["version"]
    if version != image_version():
        pytest.skip(f"pi here is {version}, the agent's image has {image_version()}")
    return package / "dist/bundle/cli.js"


# --- the scripted model --------------------------------------------------------------------

QUESTION = {"header": "Next", "question": "Go on to phase 2?",
            "options": [{"label": "Go on"}, {"label": "Stop"}]}


# The "slow" reply, in the pieces it is streamed in.
SLOW = ["Hel", "lo, ", "slow", "ly"]


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


class ScriptedModel:
    """An OpenAI chat-completions server that streams one reply per request:
    a tool call to ask_operator for "ask blocking" or "ask timed", "Got: ..."
    after a tool's result, "Hello, slowly" in pieces 0.4 s apart for "slow",
    "Hello" for anything else."""

    def __init__(self):
        self.requests: list[dict] = []
        self.calls = 0
        self.server: asyncio.Server | None = None

    async def start(self) -> str:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        port = self.server.sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}/v1"

    async def stop(self) -> None:
        self.server.close()
        await self.server.wait_closed()

    def reply(self, messages: list[dict]) -> dict:
        last = messages[-1]
        if last.get("role") == "tool":
            return {"content": f"Got: {text_of(last)[:300]}"}
        said = text_of(last).strip()
        if said in ("ask blocking", "ask timed"):
            self.calls += 1
            args = {**QUESTION, "mode": said.split()[1]}
            if args["mode"] == "timed":
                args["recommended"] = 1
            return {"tool_calls": [{"index": 0, "id": f"call_{self.calls}", "type": "function",
                                    "function": {"name": "ask_operator", "arguments": json.dumps(args)}}]}
        if said == "slow":
            return {"content": SLOW}
        return {"content": "Hello"}

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            request_line, *headers = head.decode().split("\r\n")
            length = next((int(h.split(":", 1)[1]) for h in headers if h.lower().startswith("content-length:")), 0)
            body = json.loads(await reader.readexactly(length)) if length else {}
            if not request_line.split()[1].endswith("/chat/completions"):
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            self.requests.append(body)
            reply = self.reply(body["messages"])
            finish = "tool_calls" if "tool_calls" in reply else "stop"
            pieces = reply["content"] if isinstance(reply.get("content"), list) else [reply]
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                         b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
            for i, piece in enumerate(pieces):
                if i:
                    await asyncio.sleep(0.4)
                delta = {"role": "assistant", **({"content": piece} if isinstance(piece, str) else piece)}
                self._chunk(writer, body, {"index": 0, "delta": delta, "finish_reason": None})
                await writer.drain()
            self._chunk(writer, body, {"index": 0, "delta": {}, "finish_reason": finish},
                        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
            writer.write(b"data: [DONE]\n\n")
            await writer.drain()
        except ConnectionError:
            pass         # pi hung up: an abort, or the trial ending mid-reply
        finally:
            writer.close()

    @staticmethod
    def _chunk(writer: asyncio.StreamWriter, body: dict, choice: dict, **extra) -> None:
        chunk = {"id": "r", "object": "chat.completion.chunk", "model": body.get("model"),
                 "choices": [choice], **extra}
        writer.write(f"data: {json.dumps(chunk)}\n\n".encode())

    def tool_results(self) -> list[str]:
        """What the model read back from each tool call, in order."""
        return [text_of(m) for r in self.requests for m in r["messages"][-1:] if m.get("role") == "tool"]


# --- the bridge with the real pi -------------------------------------------------------------

class Trial:
    def __init__(self, root: Path, bridge: Bridge, model: ScriptedModel):
        self.root = root
        self.bridge = bridge
        self.model = model
        self.clients: list[BridgeClient] = []

    async def client(self) -> BridgeClient:
        c = await BridgeClient.connect(self.bridge.socket_path)
        self.clients.append(c)
        return c

    async def ask(self, client: BridgeClient, mode: str) -> dict:
        """Prompt the agent to ask; the question's dialog when it opens."""
        await client.request({"type": "prompt", "message": f"ask {mode}"})
        return await client.wait_for(lambda e: e["type"] == "extension_ui_request" and e["method"] == "select",
                                     timeout=START_TIMEOUT)

    async def say(self, client: BridgeClient, message: str) -> None:
        """A message, and its turn to the end."""
        await client.request({"type": "prompt", "message": message})
        await client.wait_for(lambda e: e["type"] == "agent_settled", timeout=START_TIMEOUT)


@asynccontextmanager
async def trial(pi_cli: Path):
    root = Path(tempfile.mkdtemp(prefix="pit-", dir="/tmp"))   # short: a socket path is at most 108 bytes
    model = ScriptedModel()
    base_url = await model.start()
    agent_dir, sessions, work = root / "agent", root / "sessions", root / "work"
    for d in (sessions, work, root / "home"):
        d.mkdir()
    view = {"start": "m", "roles": {},
            "models": {"m": {"context": 100_000, "max_tokens": 1000, "images": False, "thinking": None}}}
    pi_config.write(agent_dir, view, base_url)
    node = shutil.which("node")
    env = {"PATH": f"{Path(node).parent}:/usr/bin:/bin", "HOME": str(root / "home"),
           "PI_CODING_AGENT_DIR": str(agent_dir), "PI_OFFLINE": "1", "PI_TELEMETRY": "0",
           "LAB_AGENT_ASK_TEST_WAIT_MS": str(TEST_WAIT_MS)}
    argv = [node, str(pi_cli), "--mode", "rpc", "--session-dir", str(sessions), "-c", "--no-skills",
            "--no-extensions", "--no-context-files", "--extension", str(ASK_EXTENSION)]

    async def start(campaign: str) -> Command:
        return Command(argv=argv, env=env, cwd=str(work))

    async def kill_agent() -> None:
        pass     # never kill -1 as this user

    (root / "sock").mkdir(mode=0o700)
    active = root / "active" / "campaign.json"
    active.parent.mkdir()
    active.write_text(json.dumps({"campaign": "trial", "since": "2026-11-16T14:03:00+00:00", "by": "test"}))
    bridge = Bridge(start=start, socket_path=root / "sock" / "bridge.sock", active_file=active,
                    sessions_dir=lambda campaign: sessions, kill_agent=kill_agent, backoff=(0.5, 1.0))
    task = asyncio.create_task(bridge.serve())
    t = Trial(root, bridge, model)
    try:
        await asyncio.wait_for(bridge.running.wait(), START_TIMEOUT)
        yield t
    finally:
        for c in t.clients:
            await c.close()
        bridge.stop()
        await asyncio.wait_for(task, 30)
        await model.stop()
        shutil.rmtree(root, ignore_errors=True)


async def chat(client: BridgeClient) -> list[tuple[str, str]]:
    """The chat so far as the history gives it, without pi's system message."""
    messages = (await client.request({"type": "get_messages"}))["data"]["messages"]
    return [(m["role"], text_of(m)) for m in messages if m["role"] != "system"]


def answer(**fields) -> str:
    return json.dumps({**fields, "by": "test"})


def ended(event: dict, call: str) -> bool:
    return event["type"] == "tool_execution_end" and event["toolCallId"] == call


def result_text(event: dict) -> str:
    return " ".join(b.get("text", "") for b in event["result"]["content"])


# --- 1. a question reaches a client, and the answer the model ----------------------------------

async def test_a_question_reaches_a_client_and_the_answer_reaches_the_model(pi_cli):
    async with trial(pi_cli) as t:
        c = await t.client()
        await c.request({"type": "prompt", "message": "ask blocking"})
        start = await c.wait_for(lambda e: e["type"] == "tool_execution_start", timeout=START_TIMEOUT)
        assert start["toolName"] == "ask_operator" and start["args"]["question"] == "Go on to phase 2?"
        request = await c.wait_for(lambda e: e["type"] == "extension_ui_request" and e["method"] == "select")
        assert json.loads(request["title"]) == {"ask_operator": start["toolCallId"], "deadline": None}
        assert request["options"] == ["Go on", "Stop", "Type something."]
        closed = await c.answer(request["id"], value=answer(chose=1))
        assert closed["reason"] == "answered"
        await c.wait_for(lambda e: e["type"] == "agent_settled", timeout=START_TIMEOUT)
        [read] = t.model.tool_results()
        assert read.startswith("The operator (test) chose: 1. Go on"), read
        # what the LLM proxy lets through is what this pi sends
        assert [only_pis(r)[1] for r in t.model.requests] == [[]] * len(t.model.requests)


# --- 2. a late client sees the question; every client sees it close ----------------------------

async def test_a_late_client_sees_the_question_and_both_see_it_close(pi_cli):
    async with trial(pi_cli) as t:
        early = await t.client()
        request = await t.ask(early, "blocking")
        late = await t.client()
        [dialog] = late.hello["dialogs"]
        assert dialog["request"] == request
        assert dialog["tool"]["toolName"] == "ask_operator"
        closed = await late.answer(request["id"], value=answer(chose=2))
        assert closed["reason"] == "answered"
        seen = await early.wait_for(lambda e: e["type"] == "dialog_closed")
        assert seen["id"] == request["id"] and seen["reason"] == "answered"
        again = await early.answer(request["id"], value=answer(chose=1))
        assert again["type"] == "refused"
        await early.wait_for(lambda e: e["type"] == "agent_settled", timeout=START_TIMEOUT)
        assert t.model.tool_results()[0].startswith("The operator (test) chose: 2. Stop")


# --- 3. a timed question: the clock, and hold -------------------------------------------------

async def test_a_timed_question_with_no_answer_ends_as_a_timeout(pi_cli):
    async with trial(pi_cli) as t:
        c = await t.client()
        request = await t.ask(c, "timed")
        title = json.loads(request["title"])
        assert title["deadline"] is not None
        end = await c.wait_for(lambda e: ended(e, title["ask_operator"]), timeout=TEST_WAIT_MS / 1000 + 10)
        assert result_text(end).startswith("No answer within"), result_text(end)
        closed = await c.wait_for(lambda e: e["type"] == "dialog_closed")
        assert closed["reason"] == "tool_ended"


async def test_hold_stops_the_clock_for_good(pi_cli):
    async with trial(pi_cli) as t:
        c = await t.client()
        request = await t.ask(c, "timed")
        call = json.loads(request["title"])["ask_operator"]
        await c.answer(request["id"], value=answer(hold=True))
        reopened = await c.wait_for(lambda e: e["type"] == "extension_ui_request" and e["method"] == "select")
        assert json.loads(reopened["title"]) == {"ask_operator": call, "deadline": None}
        await asyncio.sleep(TEST_WAIT_MS / 1000 * 2)       # well past the deadline
        assert not any(ended(e, call) for e in c.pending_events())
        assert [d["request"]["id"] for d in t.bridge.hello()["dialogs"]] == [reopened["id"]]
        await c.answer(reopened["id"], value=answer(chose=2))
        end = await c.wait_for(lambda e: ended(e, call), timeout=START_TIMEOUT)
        assert result_text(end).startswith("The operator (test) chose: 2. Stop"), result_text(end)


# --- 4. abort during a question -----------------------------------------------------------------

async def test_abort_ends_the_question_and_closes_it_for_clients(pi_cli):
    async with trial(pi_cli) as t:
        c, other = await t.client(), await t.client()
        request = await t.ask(c, "blocking")
        call = json.loads(request["title"])["ask_operator"]
        reply = await c.request({"type": "abort"}, timeout=START_TIMEOUT)
        assert reply["success"], reply
        for client in (c, other):
            closed = await client.wait_for(lambda e: e["type"] == "dialog_closed" and e["id"] == request["id"])
            assert closed["reason"] == "tool_ended"
        assert t.bridge.hello()["dialogs"] == []


# --- 5. switching chats with a question open ------------------------------------------------------

async def test_switching_chats_ends_the_question_and_pi_is_on_the_other_session(pi_cli):
    async with trial(pi_cli) as t:
        c = await t.client()
        await t.say(c, "hello")
        first = (await c.request({"type": "get_state"}))["data"]["sessionFile"]
        assert (await c.request({"type": "new_session"}))["success"]
        await c.wait_for(lambda e: e["type"] == "session_changed")
        request = await t.ask(c, "blocking")
        refused = await c.request({"type": "switch_session", "sessionPath": first})
        assert refused["type"] == "refused" and "question is open" in refused["reason"]
        reply = await c.request({"type": "switch_session", "sessionPath": first, "end_open_questions": True},
                                timeout=START_TIMEOUT)
        assert reply["success"] and not reply["data"]["cancelled"], reply
        closed = await c.wait_for(lambda e: e["type"] == "dialog_closed" and e["id"] == request["id"])
        assert closed["reason"] == "cancelled"
        changed = await c.wait_for(lambda e: e["type"] == "session_changed")
        assert changed["session"]["sessionFile"] == first
        assert (await c.request({"type": "get_state"}))["data"]["sessionFile"] == first


# --- 6. pi killed ------------------------------------------------------------------------------

async def test_pi_killed_is_started_again_on_the_same_session(pi_cli):
    async with trial(pi_cli) as t:
        c = await t.client()
        await t.say(c, "hello")
        before = (await c.request({"type": "get_state"}))["data"]["sessionFile"]
        os.killpg(t.bridge.pi.proc.pid, signal.SIGKILL)
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "restarting"
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state", timeout=START_TIMEOUT))["state"] == "running"
        state = (await c.request({"type": "get_state"}))["data"]
        assert state["sessionFile"] == before
        messages = (await c.request({"type": "get_messages"}))["data"]["messages"]
        assert [text_of(m) for m in messages if m["role"] == "user"] == ["hello"]


# --- 7. a client that connects mid-sentence ------------------------------------------------------

async def test_a_client_that_connects_mid_sentence_gets_it_from_the_turn_not_the_history(pi_cli):
    # pi-bridge chat draws the history (get_messages), then hello's turn: the
    # message being written must be in the turn and not yet in the history
    async with trial(pi_cli) as t:
        early = await t.client()
        await early.request({"type": "prompt", "message": "slow"})
        # its first text, not its first update: that one is text_start, with no text yet
        await early.wait_for(lambda e: e["type"] == "message_update"
                             and e["assistantMessageEvent"]["type"] == "text_delta", timeout=START_TIMEOUT)
        late = await t.client()
        deltas = [e["assistantMessageEvent"].get("delta") for e in late.hello["turn"]
                  if e["type"] == "message_update" and e["assistantMessageEvent"]["type"] == "text_delta"]
        assert deltas and "".join(deltas) != "".join(SLOW), deltas     # mid-sentence
        assert await chat(late) == [("user", "slow")]
        await late.wait_for(lambda e: e["type"] == "agent_settled", timeout=START_TIMEOUT)
        assert await chat(late) == [("user", "slow"), ("assistant", "".join(SLOW))]
