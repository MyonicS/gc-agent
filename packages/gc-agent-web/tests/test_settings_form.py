"""The settings form, a prototype (gc_agent_web/settings_form.py):
a file as fields with their values here and in effect; a change made
to the text keeping its comments and layout, checked by the loaders, saved
the way an edit in the text editor is."""

from pathlib import Path
import shutil

import pytest
import yaml


from gc_agent_web import settings_form, settings_view

from page_fakes import Page
from test_settings_view import LAB_YAML, MODELS_TOML, SETUP, take_effect

TEST_SETUPS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"

SETUP_YAML = f"setups/{SETUP}/setup.yaml"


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


def fields(view) -> dict[str, dict]:
    return {".".join(f["key"]): f for f in view["fields"]}


def form(c, path, setup=SETUP):
    r = c.get("/api/settings/form", params={"path": path, **({"setup": setup} if setup else {})})
    assert r.status_code == 200, r.text
    return r.json()


def apply(c, folder, path, changes, setup=SETUP, base=None):
    base = base or settings_view.content_hash((folder / path).read_bytes())
    return c.post("/api/settings/form/apply", json={"setup": setup, "path": path, "base": base,
                                                    "changes": changes})


# ---- the fields ----------------------------------------------------------------------------

def test_a_setup_yaml_as_fields_with_its_choices(page, folder):
    with page.client() as c:
        view = form(c, SETUP_YAML)
    f = fields(view)
    assert view["editable"] is True and view["in_effect_of"] is None       # never started
    assert f["gc.expected_injection_s"]["value"] == 540 and f["gc.expected_injection_s"]["kind"] == "number"
    assert f["name"]["kind"] == "fixed" and f["devices"]["kind"] == "block"
    assert f["gc.device"]["choices"] == ["gc"]
    assert f["plans"]["kind"] == "choices" and "injections" in f["plans"]["choices"]
    assert set(f["strategies"]["choices"]) >= {"standard", "valves"}
    assert f["checks"]["value"] == ["molsieve_window"]
    assert f["code"]["set"] is False and f["code"]["optional"] is True
    assert "gc_server.chemstation.pc" not in f            # sim-gc's gc_server is a name, not a block


def test_a_block_where_a_value_was_expected_is_shown_as_text(page, folder, tmp_path):
    shutil.copytree(TEST_SETUPS / "bran", folder / "setups" / "bran")
    page = Page(tmp_path / "data2", names=("sim-gc", "bran"), settings_dir=folder, edit_settings=True)
    with page.client() as c:
        f = fields(form(c, "setups/bran/setup.yaml", setup="bran"))
    assert f["gc_server"]["kind"] == "block" and "chemstation" in f["gc_server"]["text"]
    assert f["gc_server.chemstation.pc"]["kind"] == "text"
    assert f["gc_server.chemstation.folders"]["kind"] == "block"
    assert {k for k in f if k.startswith("safe_state.")} == {f"safe_state.{n}" for n in
                                                            yaml.safe_load((folder / "setups/bran/setup.yaml").read_text())["safe_state"]}


def test_models_toml_has_a_field_per_model_and_backend(page, folder):
    with page.client() as c:
        f = fields(form(c, "models.toml", setup=None))
    assert f["start"]["value"] == "m" and f["start"]["choices"] == ["m"]
    assert f["models.m.context"]["value"] == 1000 and f["models.m.backend"]["choices"] == ["b"]
    assert f["backends.b.url"]["value"] == "https://llm.example/v1"
    assert f["models.m.thinking"]["set"] is False


def test_changed_since_up_is_marked_per_field(page, folder):
    take_effect(page, folder)
    text = (folder / SETUP_YAML).read_text().replace("expected_injection_s: 540", "expected_injection_s: 600")
    (folder / SETUP_YAML).write_text(text)
    with page.client() as c:
        f = fields(form(c, SETUP_YAML))
    assert f["gc.expected_injection_s"]["changed"] is True and f["gc.expected_injection_s"]["in_effect"] == 540
    assert f["description"]["changed"] is False and f["code"]["changed"] is False


def test_no_form_for_other_files(page):
    with page.client() as c:
        r = c.get("/api/settings/form", params={"path": f"setups/{SETUP}/limits.json", "setup": SETUP})
    assert r.status_code == 404


# ---- changing --------------------------------------------------------------------------------

def test_a_change_keeps_every_other_line_then_saves_as_an_edit(page, folder):
    before = (folder / SETUP_YAML).read_text()
    with page.client() as c:
        r = apply(c, folder, SETUP_YAML, [{"key": ["gc", "expected_injection_s"], "value": 600},
                                          {"key": ["strategies"], "value": ["standard"]}])
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["check"]["ok"] is True
        assert (folder / SETUP_YAML).read_text() == before                   # nothing saved yet
        saved = c.post("/api/settings/save", json={"setup": SETUP, "path": SETUP_YAML, "text": out["text"],
                                                   "base": settings_view.content_hash(before.encode())})
        assert saved.status_code == 200
    after = (folder / SETUP_YAML).read_text()
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(before.splitlines()) == len(after.splitlines())
    assert changed == [("  expected_injection_s: 540", "  expected_injection_s: 600"),
                       ("strategies: [standard, valves]      # as on Bran",
                        "strategies: [standard]              # as on Bran")]


def test_a_change_that_does_not_load_comes_back_with_the_loaders_problem(page, folder):
    with page.client() as c:
        out = apply(c, folder, SETUP_YAML, [{"key": ["gc", "expected_injection_s"], "value": -1}]).json()
    assert out["check"]["ok"] is False and "expected_injection_s" in out["check"]["problem"]


def test_an_optional_key_is_added_and_taken_out(page, folder):
    with page.client() as c:
        added = apply(c, folder, "lab.yaml", [{"key": ["page", "edit_settings"], "value": True}], setup=None).json()
        assert yaml.safe_load(added["text"])["page"]["edit_settings"] is True and added["check"]["ok"]
        (folder / SETUP_YAML).write_text((folder / SETUP_YAML).read_text() + "code: v1\n")
        out = apply(c, folder, SETUP_YAML, [{"key": ["code"], "unset": True}]).json()
    assert "code" not in yaml.safe_load(out["text"])
    refused = None
    with page.client() as c:
        refused = apply(c, folder, SETUP_YAML, [{"key": ["description"], "unset": True}])
    assert refused.status_code == 400 and "can't be left out" in refused.json()["problem"]


def test_a_toml_change_keeps_its_comments(page, folder):
    text = MODELS_TOML.replace("context = 1000\n", "context = 1000   # tokens\n")
    (folder / "models.toml").write_text(text)
    with page.client() as c:
        out = apply(c, folder, "models.toml", [{"key": ["models", "m", "context"], "value": 2000},
                                               {"key": ["models", "m", "thinking"], "value": "high"}],
                    setup=None).json()
    assert "context = 2000   # tokens" in out["text"] and 'thinking = "high"' in out["text"]
    assert out["check"]["ok"] is True


@pytest.mark.parametrize("change, why", [
    ({"key": ["name"], "value": "other"}, "edited as text"),                  # fixed
    ({"key": ["devices"], "value": {}}, "edited as text"),                    # a block
    ({"key": ["gc", "expected_injection_s"], "value": "600"}, "not a value"), # a string for a number
    ({"key": ["checks"], "value": "molsieve_window"}, "not a value"),         # not a list
    ({"key": ["no", "such"], "value": 1}, "not a field"),
    ({"key": "gc.device", "value": "gc"}, "list of names"),
])
def test_a_change_the_form_does_not_offer_is_refused(page, folder, change, why):
    with page.client() as c:
        r = apply(c, folder, SETUP_YAML, [change])
    assert r.status_code == 400 and why in r.json()["problem"]


def test_a_form_made_from_an_older_file_is_refused(page, folder):
    with page.client() as c:
        r = apply(c, folder, SETUP_YAML, [{"key": ["gc", "expected_injection_s"], "value": 600}], base="0" * 64)
    assert r.status_code == 409


def test_anyone_may_read_the_form_only_an_admin_may_apply(page, folder):
    with page.client() as c:
        assert form(c, SETUP_YAML)["settings_dir"] == str(folder)     # for the git lines to copy
    with page.client(user="Vic") as c:
        view = form(c, SETUP_YAML)
        assert view["editable"] is False and view["settings_dir"] is None
        assert apply(c, folder, SETUP_YAML, [{"key": ["code"], "value": "v1"}]).status_code == 403
    with page.client(user="Otto") as c:
        assert apply(c, folder, SETUP_YAML, [{"key": ["code"], "value": "v1"}]).status_code == 403


# ---- the layout kept ---------------------------------------------------------------------------

@pytest.mark.parametrize("setup", ["sim-gc", "bran", "liquid-gc"])
def test_a_change_to_one_key_changes_only_its_lines(setup):
    text = (TEST_SETUPS / setup / "setup.yaml").read_text()
    data = yaml.safe_load(text)
    same = settings_form.changed_yaml(text, [(("description",), data["description"])])
    assert same == text
    new = settings_form.changed_yaml(text, [(("gc", "expected_injection_s"), 1234)])
    diff = [(a, b) for a, b in zip(text.splitlines(), new.splitlines()) if a != b]
    assert len(diff) == 1 and diff[0][1].strip().startswith("expected_injection_s: 1234")


def test_a_null_is_written_as_null():
    text = (TEST_SETUPS / "liquid-gc" / "setup.yaml").read_text()
    new = settings_form.changed_yaml(text, [(("gc_server", "chemstation", "vials"), None)])
    assert yaml.safe_load(new)["gc_server"]["chemstation"]["vials"] is None
    assert any(line.strip().startswith("vials: null") for line in new.splitlines())
