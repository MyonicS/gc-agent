"""The settings in a browser: a setup's
settings shown read only; a file saved in the settings folder marked changed
within seconds, with the right diff; a broken file's verdict; putting the
settings into effect (as `up` does, without Docker: `deploy.take_effect`)
clears the mark and moves "in effect since"; the commands and their copy;
the Settings page; the subagents' line in the model picker.

The page's backend on a local port, behind the stand-in for Caddy, serving
the built page, over a lab folder in git (lab-agent-gate's fakes.repo_lab).
No bridge, no runner: nothing here needs the agent.

`browser`: run with `uv run pytest -m browser` (test_walkthrough.py says what it needs).
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

from test_walkthrough import STEP, USER, AsCaddy, built_page, free_port  # noqa: F401 -- built_page: a fixture

pytestmark = pytest.mark.browser

SETUP = "sim-gc"
LIMITS = f"setups/{SETUP}/limits.json"


def git(repo: Path, *args) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def save(path: Path, text: str) -> None:
    """As an editor saves: a new file renamed over the old one."""
    new = path.with_name(f".{path.name}.new")
    new.write_text(text)
    new.replace(path)


class Page:
    """gc-agent-web in a thread of its own, over the lab folder."""

    def __init__(self, here, static: Path, short: Path):
        from gc_agent_web.settings import Models, Settings, Setup

        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        data = here.data(SETUP)
        for sub in ("state", "scratch", "exchange", "settings"):     # settings: made by `up`, before the page
            (data / sub).mkdir(parents=True, exist_ok=True)
        setup = Setup(name=SETUP, state_dir=data / "state", scratch_dir=data / "scratch",
                      exchange_dir=data / "exchange", bridge_socket=short / "bridge.sock",
                      settings_copies=here.settings_copies(SETUP))
        self.settings = Settings(page_url=self.url, user=USER, setups={SETUP: setup},
                                 models=Models(start="opus", test="glm", thinking={"glm": None, "opus": "high"},
                                               roles={"analyst": "glm", "reviewer": "opus"}),
                                 settings_dir=here.settings_repo)
        self.static = static
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="walk-settings", daemon=True)
        self.server = self.task = None

    def start(self) -> None:
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(60)

    async def _start(self) -> None:
        import uvicorn

        from gc_agent_web.app import create_app

        app = create_app(self.settings, static_dir=self.static, reconnect=(0.2, 0.5),
                         gc_health=lambda setup: {"busy": False, "status": "idle"})
        self.server = uvicorn.Server(uvicorn.Config(AsCaddy(app, USER), host="127.0.0.1", port=self.port,
                                                    log_level="warning", lifespan="on"))
        self.task = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.05)

    def stop(self) -> None:
        async def _stop():
            self.server.should_exit = True
            await asyncio.wait_for(self.task, 20)
        if self.server is not None:
            asyncio.run_coroutine_threadsafe(_stop(), self.loop).result(30)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)


@pytest.fixture
def here(tmp_path, monkeypatch):
    """A lab folder whose settings are in git, sim-gc's committed."""
    from fakes import repo_lab

    lab = repo_lab(tmp_path / "lab", SETUP)
    git(lab.settings_repo, "init", "-q")
    git(lab.settings_repo, "add", ".")
    git(lab.settings_repo, "commit", "-qm", "the settings")
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    return lab


@pytest.fixture
def page(here, built_page):  # noqa: F811
    short = Path(tempfile.mkdtemp(prefix="walk-", dir="/tmp"))
    page = Page(here, built_page, short)
    try:
        page.start()
        yield page
    finally:
        page.stop()
        shutil.rmtree(short, ignore_errors=True)


def take_effect() -> str:
    """What `gc-agent up` does to the settings, without Docker; the copy's name."""
    from lab_agent_gate import deploy
    from lab_agent_gate.images import Code

    return deploy.take_effect(SETUP, dev=False, code=Code("c0de" * 10), by="walker")["settings"]


def test_the_settings_through_the_page(here, page, browser):
    from playwright.sync_api import expect

    expect.set_options(timeout=STEP)
    first = take_effect()
    context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    pg = context.new_page()
    pg.set_default_timeout(STEP)
    try:
        # the setup page: every file loads, in effect since now, the commands
        pg.goto(f"{page.url}/setups/{SETUP}")
        expect(pg.locator(".verdict")).to_contain_text("Every file loads")
        commands = pg.locator(".commands")
        expect(commands).to_contain_text(f"({first[:12]}, by walker)")
        expect(commands.locator("code")).to_have_text([
            f"gc-agent up {SETUP}", f"gc-agent backup {SETUP}", f"gc-agent fresh-start {SETUP} <name>",
            f"gc-agent chat {SETUP}"])
        expect(pg.locator(".command.highlight")).to_have_count(0)
        commands.locator(".command", has_text=f"gc-agent up {SETUP}").get_by_role("button", name="copy").click()
        expect(commands.get_by_role("button", name="copied")).to_be_visible()
        assert pg.evaluate("navigator.clipboard.readText()") == f"gc-agent up {SETUP}"

        # a save in the settings folder: marked within seconds, the diff right, `up` highlighted
        limits = here.settings_repo / LIMITS
        text = limits.read_text()
        assert '"oven_temp_max": 200' in text
        save(limits, text.replace('"oven_temp_max": 200', '"oven_temp_max": 150'))
        files = pg.locator(".settings-list")
        expect(files.locator("li", has_text="limits.json").locator(".dot-mark")).to_be_visible(timeout=10_000)
        expect(pg.locator(".command.highlight")).to_contain_text(f"gc-agent up {SETUP}")
        files.get_by_role("button", name="limits.json").click()
        view = pg.locator(".file-view")
        expect(view).to_contain_text("changed since up, not in effect yet")
        expect(view.locator(".diff-del")).to_contain_text('"oven_temp_max": 200')
        expect(view.locator(".diff-add")).to_contain_text('"oven_temp_max": 150')

        # Home marks the setup
        pg.goto(page.url)
        expect(pg.locator(".card", has_text=SETUP)).to_contain_text("Settings changed since up: 1 file")

        # a broken setup.yaml: the verdict names it; put back, it loads again
        setup_yaml = here.settings_repo / "setups" / SETUP / "setup.yaml"
        good = setup_yaml.read_text()
        pg.goto(f"{page.url}/setups/{SETUP}")
        save(setup_yaml, re.sub(r"(?m)^checks:.*$", "checks: molsieve_window", good))
        expect(pg.locator(".verdict")).to_contain_text("A file doesn't load")
        expect(pg.locator(".verdict")).to_contain_text("setup.yaml")
        save(setup_yaml, good)
        expect(pg.locator(".verdict")).to_contain_text("Every file loads")

        # committed and put into effect, as `up` does: the mark gone, "in effect since" the new copy
        git(here.settings_repo, "commit", "-qam", "a lower oven maximum")
        second = take_effect()
        assert second != first
        expect(commands).to_contain_text(f"({second[:12]}, by walker)")
        expect(files.locator(".dot-mark")).to_have_count(0)
        expect(pg.locator(".command.highlight")).to_have_count(0)

        # the Settings page: lab.yaml and models.toml, in effect for the setup
        pg.get_by_role("link", name="Settings", exact=True).click()
        expect(pg).to_have_url(f"{page.url}/settings")
        expect(pg.locator(".card", has_text="lab.yaml")).to_contain_text(f"{SETUP}: in effect")
        expect(pg.locator(".card", has_text="models.toml")).to_contain_text("[backends.b]")
        hint = pg.locator(".page", has_text="Each setup's own files are on its page")
        expect(hint.get_by_role("link", name=SETUP, exact=True)).to_be_visible()

        # the setup's other files, under its form, found by the search: limits.json opens on the setup's page
        pg.get_by_role("button", name="Settings", exact=True).click()
        other = pg.locator(".other-settings")
        expect(other).to_contain_text(f"Other {SETUP} settings")
        expect(other.get_by_role("link", name="setup.yaml")).to_have_count(0)     # it has the form above
        pg.get_by_role("searchbox").fill("limits")
        expect(other.get_by_role("link")).to_have_count(1)
        other.get_by_role("link", name="limits.json").click()
        expect(pg).to_have_url(f"{page.url}/setups/{SETUP}#{LIMITS}")
        expect(pg.locator(".file-view")).to_contain_text(LIMITS)
        expect(pg.locator(".settings-list button.on")).to_have_text("limits.json")

        # the subagents' models in the picker: on the start model, then on the test model
        pg.goto(f"{page.url}/setups/{SETUP}/new")
        picker = pg.locator(".model-button")
        picker.click()
        expect(pg.locator(".model-roles")).to_contain_text("Subagents: analyst glm, reviewer opus")
        pg.get_by_role("menuitemradio", name=re.compile("^glm")).click()
        picker.click()
        expect(pg.locator(".model-roles")).to_contain_text(
            "Subagents: analyst glm, reviewer glm (this chat is on glm, the test model)")
    finally:
        context.close()
