from pathlib import Path

import pytest

from lab_agent_gate.config import GatewayConfig, load_env_file
from lab_agent_gate.lab import Lab, LabError
from lab_agent_gate.llm_proxy import ProxyConfig
from lab_agent_gate.manifest import ManifestError

MODELS = ('{"backends":{"b":{"url":"https://x/v1","tls_name":""}},'
          '"models":{"m":{"backend":"b","id":"vendor/m-1","routing":null}}}')


def test_env_file_merges_under_real_environment(tmp_path):
    f = tmp_path / "env"
    f.write_text("# comment\n\nLLM_PROXY_FAIL_N=5\n"
                 "LAB_AGENT_GATE_SECRETS_DIR='/home/u/secrets'\n"
                 "LAB_AGENT_GATE_SOCK=/from/file\nBROKEN LINE\n")
    merged = load_env_file(f, {"LAB_AGENT_GATE_SOCK": "/from/env"})
    assert merged["LLM_PROXY_FAIL_N"] == "5"
    assert merged["LAB_AGENT_GATE_SECRETS_DIR"] == "/home/u/secrets"
    assert merged["LAB_AGENT_GATE_SOCK"] == "/from/env"  # real environment wins


def test_env_file_path_from_variable_and_missing_file(tmp_path):
    f = tmp_path / "custom"
    f.write_text("LAB_AGENT_GATE_STATE_DIR=/tmp/state\n")
    merged = load_env_file(None, {"LAB_AGENT_GATE_ENV_FILE": str(f)})
    assert merged["LAB_AGENT_GATE_STATE_DIR"] == "/tmp/state"
    assert "X" not in load_env_file(tmp_path / "nope", {"A": "b"})


def test_configs_read_the_env_file(tmp_path, monkeypatch):
    # Real env vars override the file by design, so a developer's exported
    # LAB_AGENT_GATE_* / LLM_PROXY_* would otherwise decide this test.
    import os
    for name in list(os.environ):
        if name.startswith(("LAB_AGENT_GATE_", "LLM_PROXY_")):
            monkeypatch.delenv(name)
    f = tmp_path / "env"
    f.write_text(f"LLM_PROXY_MODELS={MODELS}\nLLM_PROXY_KEY_DIR={tmp_path}\n"
                 f"LAB_AGENT_GATE_SECRETS_DIR={tmp_path}\nLAB_AGENT_GATE_STATE_DIR={tmp_path}/state\n")
    monkeypatch.setenv("LAB_AGENT_GATE_ENV_FILE", str(f))
    assert GatewayConfig.from_env().secrets_dir == tmp_path
    p = ProxyConfig.from_env()
    assert p.models["m"].id == "vendor/m-1" and p.key_dir == tmp_path


def test_proxy_and_watchdog_agree_on_the_llm_flag():
    # The proxy runs in its own container; it writes the flag to a directory
    # of its own and the gateway's watchdog must read the same file.
    default = {"LAB_AGENT_GATE_STATE_DIR": "/s", "LAB_AGENT_GATE_SECRETS_DIR": "/k",
               "LLM_PROXY_MODELS": MODELS}
    moved = default | {"LLM_PROXY_FLAG": "/s/llm-proxy/LLM_DOWN"}
    for env in (default, moved):
        assert GatewayConfig.from_env(env).llm_flag_file == ProxyConfig.from_env(env).flag_path
    assert GatewayConfig.from_env(moved).llm_flag_file.as_posix() == "/s/llm-proxy/LLM_DOWN"


# ---- for_setup: the setup's manifest + lab.yaml, in the lab folder ----

LAB_YAML = ("page: {url: 'http://lab-pc:8420/', user: anna}\n"
            "notifier: {kind: mattermost, url: 'https://mm.example:8065'}\n"
            "rates: {questions_per_hour: 5, alerts_per_hour: 20}\n")


@pytest.fixture
def lab(tmp_path) -> Lab:
    """A lab folder with the repo's bran and liquid-gc, copied in."""
    import shutil

    from fakes import TEST_SETUPS

    lab = Lab(tmp_path / "lab")
    for name in ("bran", "liquid-gc"):
        shutil.copytree(TEST_SETUPS / name, lab.setup_dir(name))
    lab.lab_file.write_text(LAB_YAML)
    return lab


def test_two_setups_share_no_state_socket_scratch_or_exchange(lab):
    bran, liquid = GatewayConfig.for_setup("bran", lab), GatewayConfig.for_setup("liquid-gc", lab)
    for field in ("state_dir", "agent_sock", "scratch_dir", "exchange_dir", "llm_flag_file"):
        assert getattr(bran, field).is_relative_to(lab.root / "data" / "bran")
        assert getattr(liquid, field).is_relative_to(lab.root / "data" / "liquid-gc")
    assert bran.kill_file != liquid.kill_file and bran.audit_file != liquid.audit_file
    assert bran.secrets_dir == liquid.secrets_dir == lab.root / "secrets"   # shared


def test_paths_are_derived_from_the_setup_name(lab):
    cfg = GatewayConfig.for_setup("bran", lab)
    root = lab.root / "data" / "bran"
    assert cfg.state_dir == root / "state"
    assert cfg.agent_sock == root / "state" / "agent-socket" / "agent.sock"
    assert cfg.scratch_dir == root / "scratch" and cfg.exchange_dir == root / "exchange"
    assert cfg.state_root == lab.root / "data"


def test_the_manifest_supplies_the_gc_operator_and_injection_time(lab):
    bran, liquid = GatewayConfig.for_setup("bran", lab), GatewayConfig.for_setup("liquid-gc", lab)
    assert bran.gc_device_file == (lab.setup_dir("bran") / "devices" / "gc.yaml").resolve()
    assert bran.mattermost_user == "anna" and bran.expected_injection_s == 540
    assert liquid.expected_injection_s == 2700


def test_lab_yaml_supplies_the_page_the_notifier_and_the_rates(lab):
    cfg = GatewayConfig.for_setup("bran", lab)
    assert (cfg.page_url, cfg.notifier, cfg.mattermost_url) == (
        "http://lab-pc:8420", "mattermost", "https://mm.example:8065")
    assert (cfg.question_rate_per_hour, cfg.alert_rate_per_hour) == (5, 20)


def test_the_own_tiled_and_its_two_keys_at_fixed_places(lab):
    cfg = GatewayConfig.for_setup("liquid-gc", lab)
    keys = lab.root / "secrets" / "tiled" / "liquid-gc"
    assert cfg.tiled_uri == "http://tiled:8000"
    assert cfg.tiled_ro_key_file == keys / "ro" / "key"
    assert cfg.tiled_writer_key_file == keys / "writer" / "key"


def test_an_external_tiled_is_its_node_with_the_keys_at_the_same_places(lab):
    path = lab.setup_dir("bran") / "setup.yaml"
    path.write_text(path.read_text().replace(
        "tiled: own", "tiled: {external: {url: 'https://tiled.example:8443', node: gc-agent/bran}}"))
    cfg = GatewayConfig.for_setup("bran", lab)
    keys = lab.root / "secrets" / "tiled" / "bran"
    assert cfg.tiled_uri == "https://tiled.example:8443/api/v1/metadata/gc-agent/bran"
    assert cfg.tiled_ro_key_file == keys / "ro" / "key"
    assert cfg.tiled_writer_key_file == keys / "writer" / "key"


def test_tiled_server_is_the_root_of_an_address():
    from lab_agent_gate.tiled_ro import tiled_server
    assert tiled_server("https://t.example:8443/api/v1/metadata/gc-agent/bran") == "https://t.example:8443"
    assert tiled_server("http://tiled:8000") == "http://tiled:8000"


def test_the_process_environment_is_not_read(lab, monkeypatch):
    monkeypatch.setenv("LAB_AGENT_GATE_TILED_URI", "http://elsewhere")
    monkeypatch.setenv("LAB_AGENT_GATE_STATE_DIR", "/elsewhere")
    monkeypatch.setenv("LAB_AGENT_GATE_NOTIFIER", "null")
    cfg = GatewayConfig.for_setup("bran", lab)
    assert cfg.tiled_uri == "http://tiled:8000" and cfg.state_dir == lab.root / "data" / "bran" / "state"
    assert cfg.notifier == "mattermost"


def test_the_lab_folder_comes_from_gc_agent_lab(lab, monkeypatch):
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    assert GatewayConfig.for_setup("bran").state_dir == lab.root / "data" / "bran" / "state"


def test_a_setup_named_lab_is_refused_with_the_reason(lab):
    """`gc-agent compose lab` is the lab project (the page and Caddy), so
    a setup named lab could never be started."""
    import shutil

    shutil.copytree(lab.setup_dir("bran"), lab.setup_dir("lab"))
    path = lab.setup_dir("lab") / "setup.yaml"
    path.write_text(path.read_text().replace("name: bran", "name: lab"))
    with pytest.raises(ManifestError, match="no setup can be named 'lab': lab is the lab project's name"):
        GatewayConfig.for_setup("lab", lab)


def test_a_missing_lab_yaml_refuses(lab):
    lab.lab_file.unlink()
    with pytest.raises(LabError, match="no .*lab.yaml"):
        GatewayConfig.for_setup("bran", lab)


def test_an_unknown_setup_refuses(lab):
    with pytest.raises(ManifestError, match="no setup.yaml"):
        GatewayConfig.for_setup("nope", lab)


@pytest.mark.parametrize("name", ["../bran", "Bran", "a b"])
def test_a_name_that_is_not_a_setup_is_refused_before_any_path(lab, name):
    with pytest.raises(LabError, match="not a setup name"):
        GatewayConfig.for_setup(name, lab)


def test_no_instance_file_is_read(lab, tmp_path, monkeypatch):
    """An old ~/.config/gc-agent is not read at all."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    old = tmp_path / "home" / ".config" / "gc-agent"
    (old / "setups").mkdir(parents=True)
    (old / "common.env").write_text("LAB_AGENT_GATE_NOTIFIER=null\nGC_AGENT_PAGE_URL=http://old:1\n")
    (old / "setups" / "bran.env").write_text("CODE_REF=v0\n")
    cfg = GatewayConfig.for_setup("bran", lab)
    assert cfg.notifier == "mattermost" and cfg.page_url == "http://lab-pc:8420"


def test_an_inline_comment_after_an_unquoted_value_is_dropped(tmp_path):
    from lab_agent_gate.config import read_env_file

    f = tmp_path / "env"
    f.write_text("A=/path/.env   # the key\nB='x # y'\nC=a#b\n")
    assert read_env_file(f) == {"A": "/path/.env", "B": "x # y", "C": "a#b"}


# ---- no default file, no default folders ----


def test_no_env_file_is_read_without_the_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    old = tmp_path / ".config" / "gc-agent-gate" / "env"
    old.parent.mkdir(parents=True)
    old.write_text("LAB_AGENT_GATE_STATE_DIR=/from/the/old/file\n")
    assert load_env_file(None, {"A": "b"}) == {"A": "b"}


@pytest.mark.parametrize("missing", ["LAB_AGENT_GATE_STATE_DIR", "LAB_AGENT_GATE_SECRETS_DIR"])
def test_the_single_setup_layout_has_no_default_folders(missing):
    env = {"LAB_AGENT_GATE_STATE_DIR": "/s", "LAB_AGENT_GATE_SECRETS_DIR": "/k"}
    del env[missing]
    with pytest.raises(LabError, match=missing):
        GatewayConfig.from_env(env)


def test_the_proxies_have_no_default_folders():
    from lab_agent_gate.tiled_ro import TiledRoConfig

    with pytest.raises(ValueError, match="LAB_AGENT_GATE_STATE_DIR"):
        ProxyConfig.from_env({"LLM_PROXY_MODELS": MODELS})
    with pytest.raises(ValueError, match="TILED_RO_KEY_FILE"):
        TiledRoConfig.from_env({"TILED_RO_UPSTREAM": "http://h:8000"})
