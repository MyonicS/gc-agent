"""Editing the settings in the page, a prototype (gc_agent_web/settings_edit.py):
checked by the loaders before it is saved, refused when the
file changed since it was opened, only for an admin, only when lab.yaml
turns it on, only existing text files, never through a link."""

from pathlib import Path
import os
import shutil

import pytest


from gc_agent_web import settings_view

from page_fakes import Page
from test_settings_view import LAB_YAML, MODELS_TOML, SETUP

TEST_SETUPS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"

SETUP_YAML = f"setups/{SETUP}/setup.yaml"
LIMITS = f"setups/{SETUP}/limits.json"


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "settings"
    shutil.copytree(TEST_SETUPS / SETUP, root / "setups" / SETUP)
    (root / "lab.yaml").write_text(LAB_YAML)
    (root / "models.toml").write_text(MODELS_TOML)
    return root


@pytest.fixture
def page(tmp_path, folder):
    return Page(tmp_path / "data", settings_dir=folder, edit_settings=True)


def base(folder, path) -> str:
    return settings_view.content_hash((folder / path).read_bytes())


def save(c, folder, path, text, setup=SETUP, start=None):
    return c.post("/api/settings/save", json={"setup": setup, "path": path, "text": text,
                                              "base": start if start is not None else base(folder, path)})


# ---- the check, as you type -----------------------------------------------------------------

def test_a_good_edit_loads_and_nothing_is_written(page, folder):
    before = (folder / SETUP_YAML).read_text()
    edited = before.replace("expected_injection_s: 540", "expected_injection_s: 600")
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": SETUP, "path": SETUP_YAML, "text": edited})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert (folder / SETUP_YAML).read_text() == before


def test_a_broken_edit_names_the_real_file_and_its_line(page, folder):
    broken = LAB_YAML.replace("rates: {", "rates: {{")
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": None, "path": "lab.yaml", "text": broken}).json()
    assert r["ok"] is False and r["here"] is True and r["line"] in (3, 4)      # 4: the end, where YAML noticed
    assert str(folder / "lab.yaml") in r["problem"] and "settings-check-" not in r["problem"]


def test_a_loader_refusal_without_a_line_is_still_the_verdict(page, folder):
    text = (folder / SETUP_YAML).read_text().replace("plans: [injections]", "plans: [no_such_plan]")
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": SETUP, "path": SETUP_YAML, "text": text}).json()
    assert r["ok"] is False and "no_such_plan" in r["problem"]


def test_a_lab_wide_edit_is_checked_against_every_setup(page, folder):
    (folder / SETUP_YAML).write_text("schema: 3\n")             # the setup is already broken
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": None, "path": "lab.yaml", "text": LAB_YAML}).json()
    assert r["ok"] is False and r["here"] is False and SETUP_YAML in r["problem"]


# ---- saving ----------------------------------------------------------------------------------

def test_a_save_writes_the_file_with_its_mode_and_marks_it_changed(page, folder):
    os.chmod(folder / LIMITS, 0o640)
    text = (folder / LIMITS).read_text().replace("{", "{ ", 1)
    with page.client() as c:
        r = save(c, folder, LIMITS, text)
        assert r.status_code == 200, r.text
        assert r.json() == {"saved": True, "hash": settings_view.content_hash(text.encode())}
        view = c.get(f"/api/setups/{SETUP}/settings").json()
    assert (folder / LIMITS).read_text() == text
    assert oct((folder / LIMITS).stat().st_mode & 0o777) == oct(0o640)
    assert not [p for p in (folder / "setups" / SETUP).iterdir() if p.name.startswith(".")]
    assert view["editable"] is True
    assert {f["path"]: f["hash"] for f in view["files"]}[LIMITS] == r.json()["hash"]


def test_a_save_that_does_not_load_is_refused_and_nothing_is_written(page, folder):
    before = (folder / LIMITS).read_text()
    with page.client() as c:
        r = save(c, folder, LIMITS, "{ not json")
    assert r.status_code == 422 and r.json()["here"] is True
    assert (folder / LIMITS).read_text() == before


def test_a_file_saved_elsewhere_since_it_was_opened_is_not_overwritten(page, folder):
    opened = base(folder, "lab.yaml")
    theirs = LAB_YAML.replace("questions_per_hour: 10", "questions_per_hour: 12")
    (folder / "lab.yaml").write_text(theirs)                    # VS Code saved meanwhile
    with page.client() as c:
        r = save(c, folder, "lab.yaml", LAB_YAML.replace("alerts_per_hour: 30", "alerts_per_hour: 20"),
                 setup=None, start=opened)
    assert r.status_code == 409
    assert r.json()["text"] == theirs and r.json()["hash"] == base(folder, "lab.yaml")
    assert (folder / "lab.yaml").read_text() == theirs


def test_saving_the_same_text_writes_nothing(page, folder):
    mtime = (folder / "lab.yaml").stat().st_mtime_ns
    with page.client() as c:
        r = save(c, folder, "lab.yaml", LAB_YAML, setup=None)
    assert r.json()["saved"] is False and (folder / "lab.yaml").stat().st_mtime_ns == mtime


# ---- who, what, and when it is off -----------------------------------------------------------

def test_only_an_admin_may_check_or_save(page, folder):
    with page.client(user="Otto") as c:                         # an operator
        assert save(c, folder, "lab.yaml", LAB_YAML, setup=None).status_code == 403
        assert c.post("/api/settings/check", json={"setup": None, "path": "lab.yaml",
                                                    "text": LAB_YAML}).status_code == 403


def test_off_unless_lab_yaml_turns_it_on(tmp_path, folder):
    page = Page(tmp_path / "data", settings_dir=folder)
    with page.client() as c:
        r = save(c, folder, "lab.yaml", LAB_YAML + "\n", setup=None)
        assert c.get(f"/api/setups/{SETUP}/settings").json()["editable"] is False
    assert r.status_code == 403 and "page.edit_settings" in r.json()["problem"]
    assert (folder / "lab.yaml").read_text() == LAB_YAML


@pytest.mark.parametrize("setup, path, status", [
    (SETUP, "setups/other/setup.yaml", 404),                    # another setup's folder
    (None, SETUP_YAML, 404),                                    # a setup's file from the lab-wide page
    (SETUP, "../lab.yaml", 404), (SETUP, "/etc/passwd", 404),
    (SETUP, f"setups/{SETUP}/new.md", 404),                     # only files that exist
    (SETUP, f"setups/{SETUP}/linked.md", 422),                  # never through a link
    (SETUP, f"setups/{SETUP}/picture.png", 422),                # only text
])
def test_only_existing_text_files_of_the_setup_or_the_lab(page, folder, tmp_path, setup, path, status):
    outside = tmp_path / "outside.md"
    outside.write_text("not a setting")
    (folder / "setups" / SETUP / "linked.md").symlink_to(outside)
    (folder / "setups" / SETUP / "picture.png").write_bytes(b"\x89PNG")
    with page.client() as c:
        r = c.post("/api/settings/save", json={"setup": setup, "path": path, "text": "x", "base": "0"})
    assert r.status_code == status, r.text
    assert outside.read_text() == "not a setting"


def test_the_switch_in_lab_yaml(tmp_path):
    from lab_agent_gate.lab import LabError, load_lab_settings

    path = tmp_path / "lab.yaml"
    path.write_text(LAB_YAML)
    assert load_lab_settings(path).edit_settings is False
    path.write_text(LAB_YAML.replace("user: Anna}", "user: Anna, edit_settings: true}"))
    assert load_lab_settings(path).edit_settings is True
    path.write_text(LAB_YAML.replace("user: Anna}", "user: Anna, edit_settings: yes please}"))
    with pytest.raises(LabError, match="edit_settings"):
        load_lab_settings(path)


def test_the_views_say_whether_this_person_may_edit(page):
    for user, may in [("Anna", True), ("Otto", False), ("Vic", False)]:
        with page.client(user=user) as c:
            assert c.get(f"/api/setups/{SETUP}/settings").json()["editable"] is may, user
            assert c.get("/api/settings").json()["editable"] is may, user


def test_a_syntax_error_is_marked_on_its_line_in_any_file(page, folder):
    # the manifest's loader reports a YAML error without the file's name
    text = (folder / SETUP_YAML).read_text().replace("gc:\n", "gc:\n  bad: [\n", 1)
    line = text.splitlines().index("  bad: [") + 1
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": SETUP, "path": SETUP_YAML, "text": text}).json()
        toml = c.post("/api/settings/check", json={"setup": None, "path": "models.toml",
                                                    "text": MODELS_TOML + "[models.m\n"}).json()
    assert r["ok"] is False and r["here"] is True and r["problem"].startswith(f"{folder / SETUP_YAML}: not YAML")
    assert line <= r["line"] <= line + 2
    assert toml["here"] is True and toml["line"] == len(MODELS_TOML.splitlines()) + 1


@pytest.mark.parametrize("old, new, key", [
    ("expected_injection_s: 540", "expected_injection_s: -5", "  expected_injection_s: -5"),
    ("plans: [injections]", "plans: [injections]\nnot_a_key: 1", "not_a_key: 1"),
])
def test_a_refusal_naming_a_key_is_marked_on_that_keys_line(page, folder, old, new, key):
    text = (folder / SETUP_YAML).read_text().replace(old, new)
    with page.client() as c:
        r = c.post("/api/settings/check", json={"setup": SETUP, "path": SETUP_YAML, "text": text}).json()
    assert r["ok"] is False and r["here"] is True, r
    assert text.splitlines()[r["line"] - 1] == key
