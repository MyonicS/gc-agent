"""The settings on the page, read only (gc_agent_web/settings_view.py):
each file against the copy in effect, the
loaders' verdict, the diff, the routes and the live push."""

from pathlib import Path
import asyncio
import json
import os
import shutil

import pytest


from gc_agent_web import settings_view
from gc_agent_web.watch import SettingsWatcher

from page_fakes import Page, wait

TEST_SETUPS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"

SETUP = "sim-gc"
COMMIT = "5e77" * 10
LAB_YAML = ("page: {url: 'http://localhost:8420', user: Anna}\n"
            "notifier: {kind: none}\n"
            "rates: {questions_per_hour: 10, alerts_per_hour: 30}\n")
MODELS_TOML = ('start = "m"\n[backends.b]\nurl = "https://llm.example/v1"\n'
               '[models.m]\nbackend = "b"\nid = "vendor/m-1"\ncontext = 1000\n')


@pytest.fixture
def folder(tmp_path):
    """settings/ as people edit it: lab.yaml, models.toml and sim-gc."""
    root = tmp_path / "settings"
    shutil.copytree(TEST_SETUPS / SETUP, root / "setups" / SETUP)
    (root / "lab.yaml").write_text(LAB_YAML)
    (root / "models.toml").write_text(MODELS_TOML)
    (root / ".git").mkdir()                       # covered in the container; never shown here
    return root


@pytest.fixture
def page(tmp_path, folder):
    return Page(tmp_path / "data", settings_dir=folder)


def take_effect(page, folder, name=COMMIT, setup=SETUP):
    """What `up` leaves: a copy of the settings folder and `current` pointing at it."""
    copies = page.setup(setup).settings_copies
    if not (copies / name).exists():
        shutil.copytree(folder, copies / name, ignore=shutil.ignore_patterns(".git"))
    new = copies / ".current.new"
    new.unlink(missing_ok=True)
    os.symlink(name, new)
    os.replace(new, copies / "current")
    (copies / "in_effect.json").write_text(json.dumps(
        {"settings": name, "code": "c0de" * 10, "dev_context": None, "at": "2026-11-18T14:02:00+00:00",
         "by": "Anna", "uncommitted": [], "commit": name, "setup": setup}))


def by_path(view) -> dict:
    return {f["path"]: f for f in view["files"]}


LIMITS = f"setups/{SETUP}/limits.json"


# ---- each file against the copy in effect --------------------------------------------------

def test_before_any_up_nothing_is_marked_and_the_files_are_shown(page, folder):
    view = settings_view.setup_view(page.settings, page.setup())
    files = by_path(view)
    assert files["lab.yaml"]["text"] == LAB_YAML and files["lab.yaml"]["status"] is None
    assert f"setups/{SETUP}/setup.yaml" in files and files[LIMITS]["kind"] == "text"
    assert not any(".git" in p for p in files)
    assert view["in_effect"] is None and settings_view.changed(page.settings, page.setup()) == []


def test_unchanged_changed_new_and_deleted(page, folder):
    take_effect(page, folder)
    assert settings_view.changed(page.settings, page.setup()) == []
    (folder / LIMITS).write_text((folder / LIMITS).read_text() + "\n")
    (folder / "setups" / SETUP / "notes.md").write_text("# new\n")
    (folder / "setups" / SETUP / "gc" / "SKILL.md").unlink()
    files = by_path(settings_view.setup_view(page.settings, page.setup()))
    assert files[LIMITS]["status"] == "changed"
    assert files[f"setups/{SETUP}/notes.md"]["status"] == "new"
    deleted = files[f"setups/{SETUP}/gc/SKILL.md"]
    assert deleted["status"] == "deleted" and deleted["text"]          # the copy's text
    assert files[f"setups/{SETUP}/setup.yaml"]["status"] == "unchanged"
    assert settings_view.changed(page.settings, page.setup()) == sorted(
        [LIMITS, f"setups/{SETUP}/notes.md", f"setups/{SETUP}/gc/SKILL.md"])


def test_the_lab_wide_files_are_compared_with_every_setups_copy(tmp_path, folder):
    page = Page(tmp_path / "data", names=(SETUP, "sim-gc-b"), settings_dir=folder)
    take_effect(page, folder)
    take_effect(page, folder, setup="sim-gc-b")
    (folder / "lab.yaml").write_text(LAB_YAML.replace("10", "12"))
    take_effect(page, folder, name="a" * 40, setup="sim-gc-b")         # sim-gc-b's up since
    view = settings_view.lab_view(page.settings)
    (lab_yaml, models) = view["files"]
    assert lab_yaml["status"] == {SETUP: "changed", "sim-gc-b": "unchanged"}
    assert models["status"] == {SETUP: "unchanged", "sim-gc-b": "unchanged"}
    assert "lab.yaml" in settings_view.changed(page.settings, page.setup())


def test_the_diff_is_old_in_effect_and_new_in_the_folder(page, folder):
    take_effect(page, folder)
    text = (folder / LIMITS).read_text()
    (folder / LIMITS).write_text(text.replace('"oven_temp_max": 200', '"oven_temp_max": 150'))
    diff = settings_view.diff(page.settings, page.setup(), LIMITS)
    assert diff["status"] == "changed"
    assert f"--- in effect: {LIMITS}" in diff["lines"][0]
    assert '-  "oven_temp_max": 200,' in diff["lines"] and '+  "oven_temp_max": 150,' in diff["lines"]


def test_a_link_in_the_settings_is_named_never_followed(page, folder, tmp_path):
    (tmp_path / "outside.txt").write_text("secret\n")
    os.symlink(tmp_path / "outside.txt", folder / "setups" / SETUP / "gc" / "link.md")
    files = by_path(settings_view.setup_view(page.settings, page.setup()))
    entry = files[f"setups/{SETUP}/gc/link.md"]
    assert entry["refused"] == "not shown: a link" and entry["text"] is None


# ---- the verdict -----------------------------------------------------------------------------

def test_the_verdict_of_good_files_leaves_the_keys_to_doctor(page):
    verdict = settings_view.setup_view(page.settings, page.setup())["verdict"]
    assert verdict["ok"] is True and verdict["problem"] is None and "doctor" in verdict["not_checked"]


@pytest.mark.parametrize("path, text, says", [
    ("lab.yaml", "page: {}\n", "lab.yaml: notifier"),
    ("models.toml", "start = \n", "models.toml"),
    (f"setups/{SETUP}/setup.yaml", "name: sim-gc\n", "setup.yaml"),
])
def test_a_broken_file_is_named_by_the_verdict(page, folder, path, text, says):
    (folder / path).write_text(text)
    verdict = settings_view.setup_view(page.settings, page.setup())["verdict"]
    assert verdict["ok"] is False and says in verdict["problem"]


# ---- the routes --------------------------------------------------------------------------

def test_the_routes(page, folder):
    take_effect(page, folder)
    (folder / LIMITS).write_text("{}\n")
    with page.client() as http:
        view = http.get(f"/api/setups/{SETUP}/settings").json()
        assert view["in_effect"]["by"] == "Anna" and view["verdict"]["ok"] is False   # limits refused
        assert by_path(view)[LIMITS]["status"] == "changed"
        diff = http.get(f"/api/setups/{SETUP}/settings/diff", params={"path": LIMITS}).json()
        assert diff["lines"][-1] == "+{}"
        lab = http.get("/api/settings").json()
        assert [f["path"] for f in lab["files"]] == ["lab.yaml", "models.toml"]
        assert http.get("/api/settings/diff", params={"path": "lab.yaml", "setup": SETUP}).json()["lines"] == []


@pytest.mark.parametrize("path", ["../secrets/llm/b", "/etc/passwd", "setups/bran/setup.yaml",
                                  ".git/config", "setups/sim-gc/../../.git/config", "secrets/x", "setups"])
def test_no_route_reaches_outside_the_setups_settings(page, folder, path):
    with page.client() as http:
        for route in ("diff", "file"):
            r = http.get(f"/api/setups/{SETUP}/settings/{route}", params={"path": path})
            assert r.status_code == 404, (route, path, r.text)
        assert http.get("/api/settings/diff", params={"path": path, "setup": SETUP}).status_code == 404


def test_an_image_is_served_as_one(page, folder):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    (folder / "setups" / SETUP / "gc" / "column.png").write_bytes(png)
    with page.client() as http:
        r = http.get(f"/api/setups/{SETUP}/settings/file", params={"path": f"setups/{SETUP}/gc/column.png"})
    assert r.status_code == 200 and r.content == png and r.headers["content-type"] == "image/png"
    assert "sandbox" in r.headers["content-security-policy"]


def test_the_fresh_starts_record_is_read_from_state(page):
    (page.setup().state_dir / "ABOUT.json").write_text(json.dumps({"name": "pub-1", "check": {"ok": True}}))
    with page.client() as http:
        assert http.get(f"/api/setups/{SETUP}/settings").json()["fresh_start"]["name"] == "pub-1"


# ---- live ---------------------------------------------------------------------------------

async def test_a_rename_save_is_pushed_and_an_up_clears_it(page, folder):
    take_effect(page, folder)
    pushed = []
    watcher = SettingsWatcher(page.settings, lambda name, m: pushed.append((name, m)), debounce_ms=200)
    watcher.start()

    async def until(predicate):
        for _ in range(100):
            if predicate():
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"timed out; pushed: {pushed}")
    try:
        assert watcher.snapshot(SETUP)["changed"] == []
        await asyncio.sleep(0.3)                          # the watch is set up
        new = folder / "setups" / SETUP / ".limits.json.swp"
        new.write_text("{}\n")
        new.rename(folder / LIMITS)                        # as an editor saves
        await until(lambda: pushed and pushed[-1][1]["changed"] == [LIMITS])
        take_effect(page, folder, name="b" * 40)           # `up`: a new copy, current swapped
        await until(lambda: pushed[-1][1]["changed"] == [])
    finally:
        await watcher.stop()
    assert pushed[-1][1]["fingerprint"] == settings_view.fingerprint(page.settings, page.setup())
    assert pushed[-1] == (SETUP, {"type": "settings", "changed": [], "fingerprint": pushed[-1][1]["fingerprint"], "in_effect": {
        "settings": "b" * 40, "code": "c0de" * 10, "dev_context": None,
        "at": "2026-11-18T14:02:00+00:00", "by": "Anna"}})


def test_the_tab_gets_the_settings_snapshot(page, folder):
    take_effect(page, folder)
    (folder / LIMITS).write_text("{}\n")
    with page.client() as http, http.websocket_connect("/ws") as ws:
        seen = []
        wait(lambda: seen.append(ws.receive_json()) or any(m.get("type") == "settings" for m in seen))
    (shown,) = [m for m in seen if m.get("type") == "settings"]
    assert shown["setup"] == SETUP and shown["changed"] == [LIMITS]


# ---- the subagents' roles -----------------------------------------------------------

def test_the_page_refuses_a_role_naming_no_model():
    from gc_agent_web.settings import Settings, SettingsError

    base = {"page_url": "http://localhost:8420", "user": "Anna", "setups": [],
            "models": {"start": "glm", "test": None, "thinking": {"glm": None}, "roles": {"analyst": "glm"}}}
    assert Settings.from_json(json.dumps(base)).models.roles == {"analyst": "glm"}
    base["models"]["roles"] = {"analyst": "sol"}
    with pytest.raises(SettingsError, match="roles"):
        Settings.from_json(json.dumps(base))


def test_the_page_refuses_a_label_for_no_model():
    from gc_agent_web.settings import Settings, SettingsError

    base = {"page_url": "http://localhost:8420", "user": "Anna", "setups": [],
            "models": {"start": "glm", "test": None, "thinking": {"glm": None}, "labels": {"glm": "GLM-5.3-flash"}}}
    assert Settings.from_json(json.dumps(base)).models.labels == {"glm": "GLM-5.3-flash"}
    base["models"]["labels"] = {"sol": "Sol"}
    with pytest.raises(SettingsError, match="labels"):
        Settings.from_json(json.dumps(base))


async def test_a_second_save_of_a_changed_file_is_pushed_too(page, folder):
    """The changed files stay the same, the contents don't: the page must
    read them again (found by the browser walk-through)."""
    take_effect(page, folder)
    pushed = []
    watcher = SettingsWatcher(page.settings, lambda name, m: pushed.append(m), debounce_ms=200)
    watcher.start()
    try:
        await asyncio.sleep(0.3)
        for text in ("{}\n", '{"a": 1}\n'):
            (folder / LIMITS).write_text(text)
            for _ in range(60):
                if pushed and pushed[-1]["fingerprint"] == settings_view.fingerprint(page.settings, page.setup()):
                    break
                await asyncio.sleep(0.05)
    finally:
        await watcher.stop()
    assert [m["changed"] for m in pushed] == [[], [LIMITS], [LIMITS]]
    assert len({m["fingerprint"] for m in pushed}) == 3


def test_a_save_during_a_read_leaves_the_read_without_a_fingerprint(page, folder, monkeypatch):
    """A broken file put right after the verdict was read: that verdict must not
    carry the new files' fingerprint, or the page would keep showing it."""
    limits = folder / LIMITS
    good, real = limits.read_text(), settings_view.verdict
    limits.write_text("{")

    def put_right_after(*args):
        found = real(*args)
        limits.write_text(good)
        return found

    monkeypatch.setattr(settings_view, "verdict", put_right_after)
    during = settings_view.setup_view(page.settings, page.setup())
    assert not during["verdict"]["ok"] and during["fingerprint"] is None
    after = settings_view.setup_view(page.settings, page.setup())
    assert after["verdict"]["ok"]
    assert after["fingerprint"] == settings_view.fingerprint(page.settings, page.setup())
