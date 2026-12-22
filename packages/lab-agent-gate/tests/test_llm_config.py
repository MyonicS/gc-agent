"""models.toml: the backends and models the agent may use."""

import json

import pytest

from lab_agent_gate.llm_config import ConfigError, agent_view, load, proxy_view

EXAMPLE = """
start = "glm"

[roles]
analyst = "glm"

[backends.institute]
url = "https://tunnel.local/tenant/v1"
tls_name = "real.example.org"

[backends.openrouter]
url = "https://openrouter.ai/api/v1"

[models.glm]
backend = "institute"
id = "zai-org/GLM-5.3-Flash"
context = 250000
images = true

[models.sol]
backend = "openrouter"
id = "openai/gpt-6.1-sol"
context = 272000
images = true
thinking = "high"
routing = { order = ["azure/eu"], allow_fallbacks = false, zdr = true }
"""


@pytest.fixture
def host(tmp_path):
    """models.toml, a fake key per backend, and the roles' instruction files."""
    keys, roles = tmp_path / "secrets" / "llm", tmp_path / "roles"
    keys.mkdir(parents=True)
    roles.mkdir()
    for backend in ("institute", "openrouter"):
        (keys / backend).write_text("fake-key\n")
    (roles / "analyst.md").write_text("You are an analyst.\n")
    path = tmp_path / "models.toml"
    path.write_text(EXAMPLE)
    return path, keys, roles


def load_text(host, text):
    path, keys, roles = host
    path.write_text(text)
    return load(path, keys, roles)


def test_the_example_loads(host):
    cfg = load(*host)
    assert cfg.start == "glm" and cfg.roles == {"analyst": "glm"}
    assert cfg.backends["institute"].tls_name == "real.example.org"
    assert cfg.backends["openrouter"].tls_name == ""
    glm, sol = cfg.models["glm"], cfg.models["sol"]
    assert (glm.max_tokens, glm.thinking, glm.routing) == (65536, None, None)
    assert sol.routing == {"order": ["azure/eu"], "allow_fallbacks": False, "zdr": True}


def test_the_proxys_view(host):
    assert proxy_view(load(*host)) == {
        "backends": {"institute": {"url": "https://tunnel.local/tenant/v1", "tls_name": "real.example.org"},
                     "openrouter": {"url": "https://openrouter.ai/api/v1", "tls_name": ""}},
        "models": {"glm": {"backend": "institute", "id": "zai-org/GLM-5.3-Flash", "routing": None},
                   "sol": {"backend": "openrouter", "id": "openai/gpt-6.1-sol",
                           "routing": {"order": ["azure/eu"], "allow_fallbacks": False,
                                       "zdr": True}}}}


def test_the_agents_view_holds_no_url_id_or_routing(host):
    view = agent_view(load(*host))
    assert view == {
        "start": "glm", "roles": {"analyst": "glm"}, "test": None,
        "models": {"glm": {"context": 250000, "images": True, "max_tokens": 65536, "thinking": None,
                           "cache": None},
                   "sol": {"context": 272000, "images": True, "max_tokens": 65536,
                           "thinking": "high", "cache": None}}}
    text = json.dumps(view)
    for secret_ish in ("https://", "zai-org/GLM-5.3-Flash", "openai/gpt-6.1-sol", "azure", "institute"):
        assert secret_ish not in text


def test_the_model_for_checks_is_named_at_the_top_level(host):
    # e2e.sh and the end checks run on it, never on the start model by default
    assert load(*host).test is None
    cfg = load_text(host, EXAMPLE.replace('start = "glm"', 'start = "sol"\ntest = "glm"', 1))
    assert cfg.start == "sol" and cfg.test == "glm"
    assert agent_view(cfg)["test"] == "glm"


def test_no_roles_table_offers_no_subagent(host):
    cfg = load_text(host, EXAMPLE.replace('[roles]\nanalyst = "glm"\n', ""))
    assert cfg.roles == {}


def test_the_key_files_are_checked_by_existence_and_size_only(host):
    path, keys, roles = host
    for key in keys.iterdir():   # unreadable: a loader that read one would fail
        key.chmod(0)
    load(path, keys, roles)

    (keys / "openrouter").chmod(0o600)
    (keys / "openrouter").write_text("")
    with pytest.raises(ConfigError, match=r"backends\.openrouter: the key file .*openrouter is empty"):
        load(path, keys, roles)
    (keys / "openrouter").unlink()
    with pytest.raises(ConfigError, match=r"backends\.openrouter: no key file .*openrouter"):
        load(path, keys, roles)


def test_a_missing_file_or_bad_toml_names_the_file(host):
    path, keys, roles = host
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_text(host, "start = \n")
    path.unlink()
    with pytest.raises(ConfigError, match=f"no {path}"):
        load(path, keys, roles)


@pytest.mark.parametrize("old, new, message", [
    # top level
    ('start = "glm"', 'start = "glm"\nmodel = "x"', "unknown key 'model'"),
    ('start = "glm"\n', "", "start: missing"),
    ('start = "glm"', 'start = "nope"', "start: 'nope' is not a model in the file"),
    ('start = "glm"', 'start = "glm"\ntest = "nope"', "test: 'nope' is not a model in the file"),
    ('start = "glm"', 'start = "glm"\ntest = 3', "test: 3 is not a model in the file"),
    # names
    ("[models.sol]", "[models.Sol]", "models.Sol: a name is lowercase letters, digits and '-'"),
    ("[backends.openrouter]", "[backends.open_router]",
     "backends.open_router: a name is lowercase letters, digits and '-'"),
    # backends
    ('url = "https://openrouter.ai/api/v1"', 'url = "https://openrouter.ai/api"',
     "backends.openrouter: url must end in /v1"),
    ('url = "https://openrouter.ai/api/v1"', 'url = "https://openrouter.ai/api/v1"\nkey = "k"',
     "backends.openrouter: unknown key 'key'"),
    ('tls_name = "real.example.org"', "tls_name = 3", "backends.institute: tls_name must be a string"),
    # models
    ('backend = "openrouter"', 'backend = "azure"', "models.sol: backend 'azure' is not in the file"),
    ('id = "openai/gpt-6.1-sol"\n', "", "models.sol: id: missing"),
    ('id = "openai/gpt-6.1-sol"', 'id = ""', "models.sol: id must be a non-empty string"),
    ("context = 272000\n", "", "models.sol: context: missing"),
    ("context = 272000", "context = 0", "models.sol: context must be a positive whole number"),
    ("context = 272000", 'context = "272k"', "models.sol: context must be a positive whole number"),
    ("context = 272000", "context = true", "models.sol: context must be a positive whole number"),
    ("context = 272000", "context = 272000\nmax_tokens = -1",
     "models.sol: max_tokens must be a positive whole number"),
    ('thinking = "high"', 'thinking = "extreme"', "models.sol: thinking must be one of off minimal"),
    ('thinking = "high"', 'thinking = "high"\ntemperature = 0.2', "models.sol: unknown key 'temperature'"),
    ("images = true\nthinking", 'images = "yes"\nthinking', "models.sol: images must be true or false"),
    ('routing = { order = ["azure/eu"], allow_fallbacks = false, zdr = true }',
     'routing = ["azure/eu"]', "models.sol: routing must be a table"),
    ('thinking = "high"', 'thinking = "high"\ncache = "5m"',
     r"models.sol: cache is for a Claude model \(id anthropic/...\) only"),
    ('id = "openai/gpt-6.1-sol"', 'id = "anthropic/claude-opus-5.5"\ncache = "2h"',
     "models.sol: cache must be one of 5m 1h"),
    ('thinking = "high"', 'thinking = "high"\nlabel = ""', "models.sol: label must be a short name"),
    ('thinking = "high"', 'thinking = "high"\nlabel = 5', "models.sol: label must be a short name"),
    ('thinking = "high"', f'thinking = "high"\nlabel = "{"x" * 41}"', "models.sol: label must be a short name"),
    # roles
    ('analyst = "glm"', 'analyst = "gpt"', "roles.analyst: 'gpt' is not a model in the file"),
    ('analyst = "glm"', 'analyst = "glm"\nreviewr = "glm"',
     "roles.reviewr: no instructions file .*roles/reviewr.md"),
])
def test_each_rule_is_refused_with_the_file_and_the_entry(host, old, new, message):
    path = host[0]
    assert old in EXAMPLE
    with pytest.raises(ConfigError, match=message) as e:
        load_text(host, EXAMPLE.replace(old, new, 1))
    assert str(e.value).startswith(f"{path}: ")


def test_tables_must_be_tables(host):
    with pytest.raises(ConfigError, match="models: must be a table"):
        load_text(host, 'start = "glm"\nmodels = 3\n[backends.institute]\nurl = "https://x/v1"\n')
    with pytest.raises(ConfigError, match="models.glm: must be a table"):
        load_text(host, 'start = "glm"\n[backends.institute]\nurl = "https://x/v1"\n[models]\nglm = 1\n')


def test_there_must_be_a_model(host):
    with pytest.raises(ConfigError, match="models: missing"):
        load_text(host, 'start = "glm"\n[backends.institute]\nurl = "https://x/v1"\n')


def test_a_claude_model_takes_a_cache_lifetime(host):
    text = EXAMPLE.replace('id = "openai/gpt-6.1-sol"', 'id = "anthropic/claude-opus-5.5"\ncache = "1h"')
    cfg = load_text(host, text)
    assert (cfg.models["sol"].cache, cfg.models["glm"].cache) == ("1h", None)
    assert agent_view(cfg)["models"]["sol"]["cache"] == "1h"
    assert "cache" not in proxy_view(cfg)["models"]["sol"]


def test_a_model_may_have_a_label_for_the_page(host):
    cfg = load_text(host, EXAMPLE.replace('images = true\nthinking', 'images = true\nlabel = " GPT-6.1 Sol "\nthinking'))
    assert (cfg.models["sol"].label, cfg.models["glm"].label) == ("GPT-6.1 Sol", None)
    assert "label" not in agent_view(cfg)["models"]["sol"] and "label" not in proxy_view(cfg)["models"]["sol"]
