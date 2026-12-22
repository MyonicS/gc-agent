"""`lab-agent-gate pi-config`: pi's models.json and settings.json from the
agent's view of models.toml."""

import json

import pytest

from lab_agent_gate import cli
from lab_agent_gate.pi_config import models_json, parse_agent_view, settings_json

VIEW = {"start": "glm", "roles": {"analyst": "glm"},
        "models": {"glm": {"context": 250000, "images": True, "max_tokens": 65536, "thinking": None},
                   "sol": {"context": 272000, "images": True, "max_tokens": 65536,
                           "thinking": "high"}}}


def test_models_json_has_one_provider_and_a_model_per_name():
    assert models_json(VIEW) == {"providers": {"lab": {
        "baseUrl": "http://llm-proxy:8080/v1", "api": "openai-completions", "apiKey": "dummy",
        "compat": {"supportsDeveloperRole": False, "supportsReasoningEffort": False,
                   "thinkingFormat": "openrouter", "supportsLongCacheRetention": False},
        "models": [
            {"id": "glm", "contextWindow": 250000, "maxTokens": 65536, "input": ["text", "image"]},
            {"id": "sol", "contextWindow": 272000, "maxTokens": 65536, "input": ["text", "image"],
             "reasoning": True}]}}}


def test_a_model_without_images_takes_text_only_and_the_base_url_can_change():
    view = json.loads(json.dumps(VIEW))
    view["models"]["glm"]["images"] = False
    provider = models_json(view, base_url="http://127.0.0.1:8080/v1")["providers"]["lab"]
    assert provider["baseUrl"] == "http://127.0.0.1:8080/v1"
    assert provider["models"][0]["input"] == ["text"]


@pytest.mark.parametrize("cache, long", [("5m", False), ("1h", True)])
def test_a_model_with_a_cache_lifetime_gets_claudes_cache_marks(cache, long):
    view = json.loads(json.dumps(VIEW))
    view["models"]["sol"]["cache"] = cache
    glm, sol = models_json(view)["providers"]["lab"]["models"]
    assert sol["compat"] == {"cacheControlFormat": "anthropic", "supportsLongCacheRetention": long}
    assert "compat" not in glm


def test_settings_json_starts_on_the_start_model_and_cycles_through_all():
    assert settings_json(VIEW) == {
        "defaultProjectTrust": "never", "collapseChangelog": True, "tuiMode": "regular",
        "theme": "dark",
        "extensions": ["-builtin:mcp", "-builtin:codemode", "-builtin:tool-search",
                       "-builtin:llama.cpp"],
        "cacheWarming": "off",
        "defaultProvider": "lab", "defaultModel": "glm",
        "enabledModels": ["lab/glm", "lab/sol"],
        "modelThinkingLevels": {"lab/sol": "high"}}


def test_pi_never_calls_a_model_on_its_own_to_keep_a_cache_warm():
    # pi 1.5.1's default, "idle", refreshes caches between turns, at a cost,
    # with nobody acting; off, whatever a model's cache lifetimes say
    assert settings_json(VIEW)["cacheWarming"] == "off"


@pytest.mark.parametrize("text, message", [
    ("", "LAB_AGENT_GATE_MODELS must be set"),
    ("{not json", "not JSON"),
    ('{"start": "x", "roles": {}, "models": {}}', "no models"),
    (json.dumps(VIEW | {"start": "gpt"}), "start 'gpt' is not a model"),
    (json.dumps(VIEW | {"roles": {"analyst": "gpt"}}), "roles.analyst: 'gpt' is not a model"),
    (json.dumps({**VIEW, "models": {"glm": {**VIEW["models"]["glm"], "context": 0}}}),
     "models.glm: context"),
    (json.dumps({**VIEW, "models": {"glm": {**VIEW["models"]["glm"], "thinking": "lots"}}}),
     "models.glm: thinking"),
    (json.dumps({**VIEW, "models": {"glm": {**VIEW["models"]["glm"], "images": "yes"}}}),
     "models.glm: images"),
    (json.dumps({**VIEW, "models": {"glm": {**VIEW["models"]["glm"], "cache": "2h"}}}),
     "models.glm: cache"),
])
def test_a_bad_view_is_refused(text, message):
    with pytest.raises(ValueError, match=message):
        parse_agent_view(text)


def test_the_command_writes_both_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LAB_AGENT_GATE_MODELS", json.dumps(VIEW))
    assert cli.main(["pi-config", str(tmp_path)]) == 0
    assert json.loads((tmp_path / "models.json").read_text()) == models_json(VIEW)
    assert json.loads((tmp_path / "settings.json").read_text()) == settings_json(VIEW)
    out = json.loads(capsys.readouterr().out)
    out.pop("now_utc")   # every lab-agent-gate output has it
    assert out == {"start": "lab/glm", "models": ["lab/glm", "lab/sol"],
                   "roles": {"analyst": "lab/glm"}}


def test_the_command_refuses_without_the_view(tmp_path, monkeypatch):
    monkeypatch.delenv("LAB_AGENT_GATE_MODELS", raising=False)
    with pytest.raises(SystemExit, match="LAB_AGENT_GATE_MODELS must be set"):
        cli.main(["pi-config", str(tmp_path)])
    assert not (tmp_path / "models.json").exists()


def test_every_call_names_the_campaign_so_the_proxy_logs_its_cost():
    provider = models_json(VIEW, campaign="CO2-hydrogenation_2026.v2")["providers"]["lab"]
    assert provider["headers"] == {"x-lab-campaign": "CO2-hydrogenation_2026.v2"}
    assert "headers" not in models_json(VIEW)["providers"]["lab"]   # no campaign: no header


@pytest.mark.parametrize("name", ["$HOME", "!echo x", "a/b", "a b", "-x", "", "x" * 129])
def test_a_campaign_that_isnt_a_folder_name_is_refused(name):
    # pi reads $NAME and a leading ! in a header's value
    with pytest.raises(ValueError, match="the campaign must be a folder name"):
        models_json(VIEW, campaign=name)


def test_the_command_writes_the_campaign_and_refuses_a_bad_one(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_AGENT_GATE_MODELS", json.dumps(VIEW))
    assert cli.main(["pi-config", str(tmp_path), "--campaign", "c1"]) == 0
    models = json.loads((tmp_path / "models.json").read_text())
    assert models == models_json(VIEW, campaign="c1")
    with pytest.raises(SystemExit, match="the campaign must be a folder name"):
        cli.main(["pi-config", str(tmp_path / "other"), "--campaign", "$X"])
    assert not (tmp_path / "other").exists()
