"""The walk-through in a browser.

One campaign, start to end, through the page as the operator sees it: Home,
"+ New campaign" with a first message and a dropped file, the reply as it
streams and `spec.md` in Documents, a question answered, a second chat and
back, a plan whose run card counts up, "Stop the run", the emergency stop and
its band, and clearing it with the setup's name. No tests for single buttons:
those are the backend's and the logic's tests.

On this PC, no Docker:
- the real bridge, with the real pi and our ask_operator extension, on a
  scripted model (an OpenAI-compatible server answering by rule; no real
  model is called; pi-bridge's test_real_pi.py);
- the real runner and run code, each its own process, with the tests'
  replayed GC writing to an in-process Tiled and soft MFCs
  (lab-agent-gate's test_run_process.py); the plan is asked for through the
  gateway's API, as the agent's tool does;
- `gc-agent-web` on a local port, behind a stand-in for Caddy that sets
  `Remote-User` (and drops any the browser sent), serving the built page.

`browser`: run with `uv run pytest -m browser`. Needs Playwright's Chromium
(`uv run playwright install chromium-headless-shell`) and its libraries,
pi as the agent's image has it, and the frontend's node_modules.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
FRONTEND = REPO / "packages/gc-agent-web/frontend"
LAB_TESTS = REPO / "packages/lab-agent-gate/tests"
PI_TESTS = REPO / "packages/pi-bridge/tests"
for path in (LAB_TESTS, PI_TESTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_real_pi import ASK_EXTENSION, QUESTION, ScriptedModel, image_version, pi_package  # noqa: E402

pytestmark = pytest.mark.browser

USER = "walker"
SETUP = "testrig"
START_TIMEOUT = 60.0
STEP = 30_000          # ms: the longest a step of the walk may take in the browser
GC_RUN_S = 3.0         # each injection on the replayed GC: long enough to see "Stop" asked
FIRST_MESSAGE = ("Separate CO, CO2 and CH4 on this setup in the shortest run. The mixture is in the "
                 "file I attached; the deadline is Friday.")
SPEC = "# Spec: walk\n\n## The problem\n\n> " + FIRST_MESSAGE + "\n"


class WalkModel(ScriptedModel):
    """The scripted model of test_real_pi, with one more rule: the first
    message of a campaign writes `spec.md` (pi's own write tool) and says so
    in pieces, so the page has a reply to stream and a document to show."""

    def reply(self, messages: list[dict]) -> dict:
        last = messages[-1]
        if last.get("role") == "tool" and "wrote" in str(last.get("content")):
            return {"content": ["I wrote ", "spec.md ", "from your message."]}
        if FIRST_MESSAGE in str(last.get("content")):
            return {"tool_calls": [{"index": 0, "id": "call_spec", "type": "function", "function": {
                "name": "write", "arguments": json.dumps({"path": "spec.md", "content": SPEC})}}]}
        return super().reply(messages)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AsCaddy:
    """Caddy's part, as ASGI: any `Remote-User` the browser sent is dropped and
    the fixed user's set (deployment/caddy/Caddyfile)."""

    def __init__(self, app, user: str):
        self.app, self.user = app, user.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"remote-user"]
            scope = {**scope, "headers": [*headers, (b"remote-user", self.user)]}
        await self.app(scope, receive, send)


@pytest.fixture(scope="module")
def pi_cli() -> Path:
    package = pi_package()
    if package is None:
        pytest.skip("pi is not installed here (set PI_PACKAGE to its package folder)")
    version = json.loads((package / "package.json").read_text())["version"]
    if version != image_version():
        pytest.skip(f"pi here is {version}, the agent's image has {image_version()}")
    return package / "dist/bundle/cli.js"


@pytest.fixture(scope="module")
def built_page() -> Path:
    """The frontend, built now: the walk is of the page as it is."""
    if not (FRONTEND / "node_modules").is_dir():
        pytest.skip("the frontend's node_modules are missing (npm ci in packages/gc-agent-web/frontend)")
    subprocess.run(["npm", "run", "build"], cwd=FRONTEND, check=True, capture_output=True, timeout=300)
    return FRONTEND / "dist"


@pytest.fixture
def tiled():
    """An in-process Tiled for the runs' rows (the key is process-wide in
    Tiled 0.2.14: lab-agent-gate's conftest says why)."""
    import secrets

    from tiled.client import from_uri
    from tiled.server import SimpleTiledServer

    server = SimpleTiledServer(api_key=os.environ.setdefault("GC_AGENT_TEST_TILED_KEY", secrets.token_hex(16)))
    yield from_uri(server.uri)
    server.close()


class Lab:
    """Everything behind the page, started in a thread of its own (an asyncio
    loop: the model, the bridge, the backend) and the runner's process."""

    def __init__(self, root: Path, short: Path, pi_cli: Path, static: Path, tiled):
        from fakes import gateway_config, make_setups
        from lab_agent_gate import pi_config
        from lab_agent_gate.server import build_services

        self.root = root
        self.setups = make_setups(root)
        self.cfg = gateway_config(self.setups, SETUP)
        self.svc = build_services(self.cfg)
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.model = WalkModel()
        self.key_file = root / "tiled_key"
        self.key_file.write_text(f"TILED_API_KEY={tiled.context.api_key}\n")
        self.tiled_uri = str(tiled.context.api_uri).removesuffix("/")
        self.pi_cli, self.static = pi_cli, static
        self.agent_dir = root / "pi-agent"
        self.bridge_socket = short / "sock" / "bridge.sock"
        self.pi_config = pi_config
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="walk-lab", daemon=True)
        self.runner: subprocess.Popen | None = None
        self.bridge = self.server = self.bridge_task = self.server_task = None

    # ---- the setup's folders, as the page sees them

    @property
    def scratch(self) -> Path:
        return self.cfg.scratch_dir

    def page_settings(self):
        from gc_agent_web.settings import Models, Settings, Setup

        setup = Setup(name=SETUP, state_dir=self.cfg.state_dir, scratch_dir=self.scratch,
                      exchange_dir=self.cfg.exchange_dir, bridge_socket=self.bridge_socket,
                      tiled_uri=self.tiled_uri, tiled_ro_key_file=self.key_file)
        return Settings(page_url=self.url, user=USER, setups={SETUP: setup},
                        models=Models(start="m", thinking={"m": None, "m2": None}))

    # ---- starting and ending

    def start(self) -> None:
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(START_TIMEOUT)
        self._start_runner()

    async def _start(self) -> None:
        import uvicorn

        from gc_agent_web.app import create_app
        from pi_bridge.pi import Command
        from pi_bridge.server import Bridge

        base_url = await self.model.start()
        view = {"start": "m", "roles": {},
                "models": {"m": {"context": 100_000, "max_tokens": 1000, "images": False, "thinking": None},
                           "m2": {"context": 50_000, "max_tokens": 1000, "images": False, "thinking": None}}}
        self.pi_config.write(self.agent_dir, view, base_url)
        node = shutil.which("node")
        home = self.root / "home"
        home.mkdir()
        env = {"PATH": f"{Path(node).parent}:/usr/bin:/bin", "HOME": str(home),
               "PI_CODING_AGENT_DIR": str(self.agent_dir), "PI_OFFLINE": "1", "PI_TELEMETRY": "0"}

        def sessions_dir(campaign: str) -> Path:
            return self.scratch / "sessions" / campaign

        async def start(campaign: str) -> Command:
            """As pi_bridge.pi.pi_argv, without the image's skills: the
            campaign's sessions, in the campaign's folder."""
            folder = self.scratch / "campaigns" / campaign
            folder.mkdir(parents=True, exist_ok=True)
            sessions_dir(campaign).mkdir(parents=True, exist_ok=True)
            argv = [node, str(self.pi_cli), "--mode", "rpc", "--session-dir", str(sessions_dir(campaign)),
                    "-c", "--no-skills", "--no-extensions", "--no-context-files",
                    "--extension", str(ASK_EXTENSION)]
            return Command(argv=argv, env={**env, "LAB_AGENT_GATE_CAMPAIGN": campaign}, cwd=str(folder))

        async def kill_agent() -> None:
            pass     # never kill -1 as this user

        self.bridge_socket.parent.mkdir(mode=0o700)
        self.bridge = Bridge(start=start, socket_path=self.bridge_socket,
                             active_file=self.cfg.state_dir / "active" / "campaign.json",
                             sessions_dir=sessions_dir, kill_agent=kill_agent, backoff=(0.5, 1.0))
        self.bridge_task = asyncio.create_task(self.bridge.serve())
        app = create_app(self.page_settings(), static_dir=self.static, reconnect=(0.2, 0.5),
                         gc_health=lambda setup: {"busy": False, "status": "idle"})
        self.server = uvicorn.Server(uvicorn.Config(AsCaddy(app, USER), host="127.0.0.1", port=self.port,
                                                    log_level="warning", lifespan="on"))
        self.server_task = asyncio.create_task(self.server.serve())
        deadline = time.monotonic() + START_TIMEOUT
        while not self.server.started:
            assert time.monotonic() < deadline, "the page's backend did not start"
            await asyncio.sleep(0.05)

    def _start_runner(self) -> None:
        from lab_agent_gate.instrument.runner_loop import runner_is_up

        args = [str(self.setups.root), SETUP, str(self.root / "setpoints.txt"),
                self.tiled_uri, str(self.key_file), str(GC_RUN_S)]
        self.runner = subprocess.Popen([sys.executable, str(LAB_TESTS / "children" / "runner_child.py"), *args])
        deadline = time.monotonic() + 30
        while not runner_is_up(self.cfg.runner_lock_file):
            assert self.runner.poll() is None, "the runner ended at its start"
            assert time.monotonic() < deadline, "the runner did not start"
            time.sleep(0.1)

    def stop(self) -> None:
        from lab_agent_gate.instrument.runs import RunStatus

        if self.runner is not None and self.runner.poll() is None:
            self.runner.kill()
            self.runner.wait()
        run_pid = RunStatus(self.cfg.plan_status_file).read().get("pid")
        if run_pid:
            try:
                os.kill(run_pid, 9)
            except ProcessLookupError:
                pass
        if self.thread.is_alive():
            asyncio.run_coroutine_threadsafe(self._stop(), self.loop).result(START_TIMEOUT)
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
        if not self.thread.is_alive():
            self.loop.close()

    async def _stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
            await asyncio.wait_for(self.server_task, 20)
        if self.bridge is not None:
            self.bridge.stop()
            await asyncio.wait_for(self.bridge_task, 30)
        await self.model.stop()

    # ---- what the agent's tools would do

    def request_plan(self, campaign: str, injections: int) -> None:
        """A plan of `injections` injections, asked for through the gateway's
        API as `lab-agent-gate plan injections --config ...` does."""
        from starlette.testclient import TestClient

        from lab_agent_gate.client import GatewayClient
        from lab_agent_gate.server import build_app

        body = {"campaign": campaign, "label": "walk",
                "injections": [{"method": ("M_A", "M_B")[i % 2]} for i in range(injections)]}
        (self.scratch / "walk-plan.json").write_text(json.dumps(body))
        client = GatewayClient.from_http_client(TestClient(build_app(self.svc), base_url="http://gateway"))
        answer = client.plan_run("injections", "walk-plan.json")
        assert answer["started"] is True, answer

    def plan(self) -> dict:
        from lab_agent_gate.instrument.runs import RunStatus

        return RunStatus(self.cfg.plan_status_file).read()


@pytest.fixture
def lab(tmp_path, pi_cli, built_page, tiled):
    short = Path(tempfile.mkdtemp(prefix="walk-", dir="/tmp"))   # a socket path is at most 108 bytes
    lab = Lab(tmp_path, short, pi_cli, built_page, tiled)
    try:
        lab.start()
        yield lab
    finally:
        lab.stop()
        shutil.rmtree(short, ignore_errors=True)


def wait_for(test, timeout=START_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not test():
        assert time.monotonic() < deadline, "not reached in time"
        time.sleep(0.1)


def drop_file(pg, target: str, name: str, text: str) -> None:
    """A file dropped onto `target`, as from the desktop."""
    data = pg.evaluate_handle(
        "([name, text]) => { const dt = new DataTransfer(); "
        "dt.items.add(new File([text], name, {type: 'text/csv'})); return dt; }", [name, text])
    pg.dispatch_event(target, "drop", {"dataTransfer": data})


def test_one_campaign_through_the_page(lab, browser):
    from playwright.sync_api import expect

    expect.set_options(timeout=STEP)
    pg = browser.new_page()
    pg.set_default_timeout(STEP)
    try:
        # Home: the setup, with no campaign yet
        pg.goto(lab.url)
        expect(pg.locator(".card", has_text=SETUP)).to_contain_text("no campaign")

        # + New campaign: its name (the folder name shown as it will be made), then its chat
        pg.locator(".card a", has_text=SETUP).click()
        pg.get_by_role("link", name="+ New campaign").first.click()
        pg.get_by_label("Name").fill("CO, CO2 and CH4")
        preview = pg.locator(".new-campaign .mono").inner_text()
        assert preview.endswith("-co-co2-and-ch4"), preview
        pg.get_by_role("button", name="Create the campaign").click()
        expect(pg).to_have_url(re.compile(r"/setups/testrig/campaigns/"))
        slug = pg.url.split("/campaigns/")[1].split("?")[0].split("#")[0]
        assert slug == preview
        expect(pg.locator(".chat-head")).to_contain_text("CO, CO2 and CH4")

        # the first message in the chat, with a file dropped on the message box
        drop_file(pg, ".composer", "mixture.csv", "compound,percent\nCO,1\nCO2,2\nCH4,5\n")
        expect(pg.get_by_text("Files with this message: mixture.csv")).to_be_visible()
        pg.locator(".composer textarea").fill(FIRST_MESSAGE)
        pg.locator(".composer button.primary").click()

        # the reply streams in, spec.md is in Documents
        expect(pg.locator(".chat .rows")).to_contain_text("I wrote spec.md from your message.")
        expect(pg.locator(".panel")).to_contain_text("spec.md")
        uploaded = lab.cfg.exchange_dir / "uploads" / slug / "mixture.csv"
        assert uploaded.read_text().startswith("compound,percent")
        assert str(uploaded) in (lab.model.requests[0]["messages"][-1]["content"]
                                 if isinstance(lab.model.requests[0]["messages"][-1]["content"], str)
                                 else json.dumps(lab.model.requests[0]["messages"][-1]["content"]))

        # a question, answered from the page; the journal has it with the name
        pg.locator(".composer textarea").fill("ask blocking")
        pg.locator(".composer button.primary").click()
        # (the chat only says "Answer it below": the card is in the message box's place)
        card = pg.locator(".question:not(.done):not(.asked-below)")
        expect(card).to_contain_text(QUESTION["question"])
        card.get_by_label("Go on").check()
        card.get_by_role("button", name="Answer").click()
        expect(pg.locator(".question.done")).to_contain_text("Go on")
        expect(pg.locator(".chat .rows")).to_contain_text("Got: The operator (walker) chose: 1. Go on")
        journal = (lab.cfg.state_dir / "journal" / f"{slug}.jsonl").read_text()
        assert '"by": "walker"' in journal or '"by":"walker"' in journal

        # a slash command: "/" offers the commands; /model, once the agent waits, is a divider with the name
        expect(pg.get_by_text("The agent is waiting.")).to_be_visible()
        box = pg.locator(".composer textarea")
        box.fill("/")
        expect(pg.locator(".composer .suggest")).to_contain_text("/model <name> [thinking level]")
        status = pg.locator(".status")
        expect(status).to_contain_text("of 100k")              # m's window (the scripted chat is ~15 tokens: "0k")
        box.fill("/model m2")
        box.press("Enter")
        expect(pg.locator(".chat .rows")).to_contain_text("walker: the model m2, no thinking")
        expect(box).to_have_value("")
        # the context line follows the switch at once: m2's window, the same chat's tokens
        expect(status).to_contain_text("of 50k")

        # a second chat, made only by its first message (two clicks make nothing), then back to the first
        from lab_agent_gate import campaigns

        def sessions() -> list:
            return (campaigns.read(lab.cfg.state_dir, slug) or {}).get("sessions", [])

        before = len(sessions())
        chats = pg.locator(".sidebar .chats")                     # the open campaign's chats, in the sidebar
        chats.get_by_role("link", name="+ New chat").click()
        expect(chats).to_contain_text("a new chat")              # "+ New chat" gives way to it
        box.fill("/new")                                          # a second try: the same empty chat
        box.press("Enter")
        expect(pg.locator(".chat-head .chat-name")).to_contain_text("a new chat")
        expect(pg.locator(".chat .rows")).not_to_contain_text("I wrote spec.md")
        assert len(sessions()) == before
        pg.locator(".composer textarea").fill("hello")
        pg.locator(".composer button.primary").click()
        expect(pg.locator(".chat .rows")).to_contain_text("Hello")
        wait_for(lambda: len(sessions()) == before + 1)
        chats.get_by_role("link", name=re.compile("Separate CO")).click()      # one click to an earlier chat
        expect(pg.get_by_text("An earlier chat, read only.")).to_be_visible()
        expect(pg.locator(".chat .rows")).to_contain_text("I wrote spec.md from your message.")
        pg.get_by_role("button", name="Resume this chat").click()
        expect(pg.get_by_text("An earlier chat, read only.")).to_be_hidden()
        expect(pg.locator(".composer")).to_be_visible()

        # a plan: the run card counts up; "Stop the run" ends it before its next injection
        lab.request_plan(slug, injections=20)
        runcard = pg.locator(".runcard")
        expect(runcard).to_contain_text(re.compile(r"[2-9] of 20"))
        runcard.get_by_role("button", name="Stop before the next injection").click()
        expect(runcard).to_contain_text("asked by walker")
        expect(runcard).to_be_hidden()
        stopped = lab.plan()
        assert stopped["running"] is False and stopped["error_code"] == "stopped", stopped
        assert stopped["stop_requested"]["by"] == "walker" and stopped["iteration"] < 19, stopped

        # Runs: an injection's chromatogram, drawn by Plotly under the page's own script policy
        refused = []
        pg.on("console", lambda m: refused.append(m.text) if "Content Security Policy" in m.text else None)
        pg.locator(".tabs button", has_text="Runs").click()
        pg.locator(".panel details").first.evaluate("d => { d.open = true; }")     # one run: already open
        pg.locator(".panel .injections button").first.click()
        expect(pg.locator(".panel .trace .js-plotly-plot svg.main-svg").first).to_be_visible()
        assert not refused, refused
        pg.locator(".tabs button", has_text="Documents").click()

        # a new plan, then the emergency stop: the band, with the name and the flows as read
        lab.request_plan(slug, injections=20)
        expect(runcard).to_contain_text(re.compile(r"\d+ of 20"))
        pg.get_by_role("button", name=f"Emergency stop, {SETUP}").click()
        pg.get_by_role("button", name="Gas off and abort now?").click()
        band = pg.locator(".band")
        expect(band).to_contain_text("Emergency stop engaged at")
        expect(band).to_contain_text("by walker")
        expect(band).to_contain_text("Flows, as read:")
        expect(band).to_contain_text("GC: ")
        wait_for(lambda: lab.plan().get("running") is False)
        assert lab.plan()["error_code"] in ("aborted", "kill_switch", "terminated"), lab.plan()

        # clearing it: a wrong name is refused, the setup's name clears it
        band.get_by_role("button", name="Clear the emergency stop").click()
        band.locator("input").fill("sim-gc")
        band.get_by_role("button", name="Clear", exact=True).click()
        expect(band).to_contain_text(f"type the setup's name, {SETUP}")
        assert (lab.cfg.state_dir / "KILL").exists()
        band.locator("input").fill(SETUP)
        band.get_by_role("button", name="Clear", exact=True).click()
        expect(band).to_be_hidden()
        assert not (lab.cfg.state_dir / "KILL").exists()
    finally:
        pg.close()


def test_a_timed_question_keeps_what_was_picked_and_typed(lab, browser):
    """The first click into a timed card stops its clock; the bridge then
    closes the dialog and opens it again under a new id. What was picked or
    typed must survive that, and the answer sent is what was touched last."""
    from playwright.sync_api import expect

    expect.set_options(timeout=STEP)
    pg = browser.new_page()
    pg.set_default_timeout(STEP)
    card = pg.locator(".question:not(.done):not(.asked-below)")
    own = card.get_by_placeholder("Or type an answer")
    rows = pg.locator(".chat .rows")

    def ask() -> None:
        pg.locator(".composer textarea").fill("ask timed")
        pg.locator(".composer button.primary").click()
        expect(card).to_contain_text("Click into the card to stop the clock")
        expect(card.get_by_label("Go on")).to_be_checked()             # the recommended one

    def clock_stopped() -> None:
        expect(card).to_contain_text("blocking")
        expect(card).not_to_contain_text("to stop the clock")

    try:
        pg.goto(f"{lab.url}/setups/{SETUP}")
        pg.get_by_role("link", name="+ New campaign").first.click()
        pg.get_by_label("Name").fill("questions")
        pg.get_by_role("button", name="Create the campaign").click()

        # an option picked by the click that stops the clock stays picked
        ask()
        card.get_by_label("Stop").click()
        clock_stopped()
        expect(card.get_by_label("Stop")).to_be_checked()
        # typing an answer takes the option off; picking one again makes it the answer
        own.fill("first run the blank")
        expect(card.locator("input[type=radio]:checked")).to_have_count(0)
        card.get_by_label("Stop").click()
        expect(own).to_have_value("first run the blank")
        card.get_by_role("button", name="Answer").click()
        expect(rows).to_contain_text("Got: The operator (walker) chose: 2. Stop")

        # typed from the first moment: the text stays, and so does the cursor
        ask()
        own.click()
        pg.keyboard.type("first run ", delay=20)
        clock_stopped()
        pg.keyboard.type("the blank")
        expect(own).to_have_value("first run the blank")
        card.get_by_role("button", name="Answer").click()
        expect(rows).to_contain_text(re.compile(r"Got: The operator \(walker\) .*first run the blank"))

        # "Answer" as the very first click: it stops the clock and answers
        ask()
        card.get_by_role("button", name="Answer").click()
        expect(rows).to_contain_text("Got: The operator (walker) chose: 1. Go on")
        expect(card).to_be_hidden()
    finally:
        pg.close()
