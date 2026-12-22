"""The lab folder (lab_agent_gate/lab.py):
its paths, lab.yaml's strict loader, `gc-agent init`, `gc-agent secret set`,
and the hosts a setup's agent must not reach, derived from the setup."""

import io
import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from lab_agent_gate import lab as labmod
from lab_agent_gate.lab import (Lab, LabError, forbidden_hosts, init_lab, load_lab_settings,
                                read_secret_value, secret_names, set_secret)
from lab_agent_gate.manifest import load_setup
from lab_agent_gate.plans import registry

TEST_SETUPS = Path(__file__).resolve().parent / "setups"

GOOD = {
    "page": {"url": "http://localhost:8420", "user": "anna"},
    "notifier": {"kind": "mattermost", "url": "https://chat.example:443"},
    "rates": {"questions_per_hour": 10, "alerts_per_hour": 30},
}


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def write_lab_yaml(tmp_path, raw) -> Path:
    path = tmp_path / "lab.yaml"
    path.write_text(raw if isinstance(raw, str) else yaml.safe_dump(raw))
    return path


def git_env(monkeypatch):
    """A git identity for init's commit, whatever this PC's git config says."""
    for key, value in {"GIT_AUTHOR_NAME": "Anna", "GIT_AUTHOR_EMAIL": "anna@example.org",
                       "GIT_COMMITTER_NAME": "Anna", "GIT_COMMITTER_EMAIL": "anna@example.org",
                       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def made(tmp_path, monkeypatch) -> Lab:
    """A lab folder as `gc-agent init` makes it."""
    git_env(monkeypatch)
    init_lab(tmp_path / "lab")
    return Lab(tmp_path / "lab")


# ---- where ---------------------------------------------------------------------------

def test_the_lab_folder_is_srv_or_gc_agent_lab(monkeypatch, tmp_path):
    monkeypatch.delenv("GC_AGENT_LAB", raising=False)
    assert Lab.here().root == Path("/srv/gc-agent")
    monkeypatch.setenv("GC_AGENT_LAB", str(tmp_path))
    here = Lab.here()
    assert here.root == tmp_path
    assert here.data("sim-gc") == tmp_path / "data" / "sim-gc"
    settings = tmp_path / "settings"
    assert here.settings_repo == settings and here.setup_dir("sim-gc") == settings / "setups" / "sim-gc"
    assert (here.lab_file, here.models_file) == (settings / "lab.yaml", settings / "models.toml")


def test_in_a_setups_containers_the_settings_are_the_copy_in_effect(monkeypatch, tmp_path):
    # GC_AGENT_SETTINGS, set by compose
    monkeypatch.setenv("GC_AGENT_LAB", str(tmp_path))
    current = tmp_path / "data" / "sim-gc" / "settings" / "current"
    monkeypatch.setenv("GC_AGENT_SETTINGS", str(current))
    here = Lab.here()
    assert here.root == tmp_path and here.data("sim-gc") == tmp_path / "data" / "sim-gc"
    assert here.setup_dir("sim-gc") == current / "setups" / "sim-gc"
    assert (here.lab_file, here.models_file) == (current / "lab.yaml", current / "models.toml")
    assert here.secrets_dir == tmp_path / "secrets"
    assert here.in_effect("sim-gc") == current


def test_the_setups_folder_in_effect_is_the_copys_once_there_is_one(tmp_path):
    here = Lab(tmp_path)
    assert here.setup_dir_in_effect("sim-gc") == tmp_path / "settings" / "setups" / "sim-gc"
    (here.settings_copies("sim-gc") / "abc").mkdir(parents=True)
    here.in_effect("sim-gc").symlink_to("abc")
    assert here.setup_dir_in_effect("sim-gc") == here.in_effect("sim-gc") / "setups" / "sim-gc"


@pytest.mark.parametrize("name", ["../x", "a/b", "", "Bran", "x y"])
def test_a_setup_name_never_leaves_its_folder(name, tmp_path):
    with pytest.raises(LabError, match="not a setup name"):
        Lab(tmp_path).data(name)


def test_the_setups_are_the_folders_under_setups(tmp_path):
    setups = tmp_path / "settings" / "setups"
    for name in ("sim-gc", "bran"):
        (setups / name).mkdir(parents=True)
    (setups / "README.md").write_text("")
    (setups / "Not_A_Setup").mkdir()
    assert Lab(tmp_path).setups() == ["bran", "sim-gc"]
    assert Lab(tmp_path / "none").setups() == []


# ---- lab.yaml ----------------------------------------------------------------------------

def test_lab_yaml_loads(tmp_path):
    s = load_lab_settings(write_lab_yaml(tmp_path, GOOD))
    assert (s.page_url, s.page_user, s.notifier, s.mattermost_url) == (
        "http://localhost:8420", "anna", "mattermost", "https://chat.example:443")
    assert (s.question_rate_per_hour, s.alert_rate_per_hour) == (10, 30)


def test_the_notifier_none(tmp_path):
    raw = {**GOOD, "notifier": {"kind": "none"}}
    s = load_lab_settings(write_lab_yaml(tmp_path, raw))
    assert (s.notifier, s.mattermost_url) == ("null", None)


def test_the_local_port_is_off_unless_set(tmp_path):
    assert load_lab_settings(write_lab_yaml(tmp_path, GOOD)).local_port is None
    raw = {**GOOD, "page": {**GOOD["page"], "local_port": 8420}}
    assert load_lab_settings(write_lab_yaml(tmp_path, raw)).local_port == 8420


def bad(**changes):
    raw = {k: dict(v) for k, v in GOOD.items()}
    for path, value in changes.items():
        section, _, key = path.partition("__")
        if not key:
            raw[section] = value
        elif value is ...:
            del raw[section][key]
        else:
            raw[section][key] = value
    return raw


@pytest.mark.parametrize("raw, message", [
    (bad(extra={"x": 1}), "unknown key 'extra'"),
    (bad(page__colour="red"), "page: unknown key 'colour'"),
    (bad(page__url="ftp://h"), "page.url: 'ftp://h' must be http"),
    (bad(page__url="http://h/path"), "page.url: .* must be http"),
    (bad(page__user="a b"), "page.user"),
    (bad(page__local_port=80), "page.local_port: must be a port number"),
    (bad(page__local_port="8420"), "page.local_port: must be a port number"),
    (bad(page__local_port=True), "page.local_port: must be a port number"),
    (bad(page__local_port=9000), "page.url: with page.local_port 9000 it must be http://localhost:9000"),
    (bad(page__url="http://lab-pc:8420", page__local_port=8420), "page.url: with page.local_port"),
    (bad(notifier__kind="slack"), "notifier.kind: must be one of"),
    (bad(notifier__kind=None), "notifier.kind: YAML reads null as nothing; write none"),
    (bad(notifier__url=...), "notifier.url: Mattermost needs"),
    (bad(notifier={"kind": "none", "url": "https://chat"}), "notifier.url: only for kind mattermost"),
    (bad(rates__alerts_per_hour=0), "rates.alerts_per_hour: must be a whole number"),
    (bad(rates__questions_per_hour="10"), "rates.questions_per_hour: must be a whole number"),
    (bad(rates__alerts_per_hour=...), "rates.alerts_per_hour: missing"),
    (bad(rates=[1]), "rates: must be a section"),
    ({**GOOD, "GC_AGENT_PAGE_URL": "http://h"}, "GC_AGENT_PAGE_URL is page.url now; remove it"),
    ({**GOOD, "SANDBOX_FORBIDDEN_HOSTS": "x:1"}, "derived from the setup, not typed"),
    ({**GOOD, "CODE_REF": "v1"}, "setup.yaml's code:"),
    ("[1, 2]", "must be sections"),
    ("page: [", "not YAML"),
])
def test_lab_yaml_is_strict_and_names_the_file_and_key(tmp_path, raw, message):
    path = write_lab_yaml(tmp_path, raw)
    with pytest.raises(LabError, match=message) as e:
        load_lab_settings(path)
    assert str(path) in str(e.value)


def test_no_lab_yaml(tmp_path):
    with pytest.raises(LabError, match="gc-agent init makes one"):
        load_lab_settings(tmp_path / "lab.yaml")


# ---- gc-agent init ---------------------------------------------------------------------

def test_init_makes_the_folder_from_the_templates_and_the_example(made):
    root = made.root
    assert sorted(p.name for p in root.iterdir()) == [
        "archive", "backups", "data", "secrets", "settings", "web", "web-app"]
    assert sorted(p.name for p in made.settings_repo.iterdir()) == [".git", "lab.yaml", "models.toml", "setups"]
    for private in ("secrets", "backups", "web", "web-app"):
        assert mode(root / private) == 0o700, private
    assert mode(root / "secrets" / "mattermost_bot_token") == 0o600
    assert (root / "secrets" / "mattermost_bot_token").read_text() == ""
    # the templates load, or say only what a person must fill in
    settings = load_lab_settings(made.lab_file)
    assert settings.notifier == "null" and settings.page_url == "http://localhost:8420"
    assert "[backends." in made.models_file.read_text()
    # the example
    gc = made.setup_dir("sim-gc") / "gc"
    assert gc.is_dir() and not gc.is_symlink() and (gc / "SKILL.md").is_file()
    assert (gc / "SKILL.md").read_text() == (labmod.REPO_SETUPS / "sim-gc" / "gc" / "SKILL.md").read_text()
    setup = load_setup(made.setup_dir("sim-gc"), registry())
    assert setup.gc_server == "gc-sim" and setup.tiled.url is None


def test_init_commits_the_settings_and_nothing_else(made):
    root = made.root
    tracked = subprocess.run(["git", "-C", str(made.settings_repo), "ls-files"], capture_output=True,
                             text=True, check=True).stdout.split()
    assert {"lab.yaml", "models.toml"} <= set(tracked)
    assert all(p in ("lab.yaml", "models.toml") or p.startswith("setups/sim-gc/") for p in tracked), tracked
    log = subprocess.run(["git", "-C", str(made.settings_repo), "log", "--format=%an %s"],
                         capture_output=True, text=True, check=True).stdout.splitlines()
    assert log == ["Anna The lab's settings, from gc-agent init"]
    # what the lab produces is outside the settings' repository, wherever it lands
    assert not (root / ".git").exists()
    for path in ("secrets/llm/main", "data/sim-gc/state/KILL", "backups/x.tar.zst", "archive/a", "notes.txt"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("x")
    status = subprocess.run(["git", "-C", str(made.settings_repo), "status", "--porcelain"],
                            capture_output=True, text=True, check=True).stdout
    assert status == ""


def test_a_lab_folder_with_its_settings_at_the_top_is_told_how_to_move_them(tmp_path):
    (tmp_path / "lab.yaml").write_text("page: {}\n")
    with pytest.raises(LabError, match=r"(?s)live in .*/settings now.*mkdir settings && mv .git lab.yaml"):
        load_lab_settings(Lab(tmp_path).lab_file)


def test_init_refuses_a_folder_that_isnt_empty(tmp_path, monkeypatch):
    git_env(monkeypatch)
    (tmp_path / "lab").mkdir()
    (tmp_path / "lab" / "lab.yaml").write_text("mine")
    with pytest.raises(LabError, match="isn't empty"):
        init_lab(tmp_path / "lab")
    assert (tmp_path / "lab" / "lab.yaml").read_text() == "mine"


def test_init_refuses_before_writing_when_git_cant_commit(tmp_path, monkeypatch):
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
                "EMAIL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    with pytest.raises(LabError, match="git config --global user.email"):
        init_lab(tmp_path / "lab")
    assert list((tmp_path / "lab").iterdir()) == []       # so a second init isn't refused


def test_init_asks_git_in_the_lab_folder_not_where_it_is_run(tmp_path, monkeypatch):
    # a name set only in the checkout doesn't count for the settings' commit
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    checkout = tmp_path / "checkout"
    for args in (["init", "-q", str(checkout)], ["-C", str(checkout), "config", "user.name", "Anna"],
                 ["-C", str(checkout), "config", "user.email", "anna@example.org"]):
        subprocess.run(["git", *args], check=True)
    monkeypatch.chdir(checkout)
    with pytest.raises(LabError, match="who commits"):
        init_lab(tmp_path / "lab")
    assert list((tmp_path / "lab").iterdir()) == []


def test_init_local_page_sets_the_local_port(tmp_path, monkeypatch):
    git_env(monkeypatch)
    init_lab(tmp_path / "lab", local_page=True)
    s = load_lab_settings(Lab(tmp_path / "lab").lab_file)
    assert (s.local_port, s.page_url) == (8420, "http://localhost:8420")


def test_init_without_local_page_leaves_only_the_tunnel(made):
    assert load_lab_settings(made.lab_file).local_port is None


def test_the_models_template_is_openrouter_and_loads(made):
    from lab_agent_gate import llm_config
    from lab_agent_gate.gc_agent import ROLES

    (made.secrets_dir / "llm").mkdir()
    (made.secrets_dir / "llm" / "openrouter").write_text("fake-key")
    loaded = llm_config.load(made.models_file, made.secrets_dir / "llm", ROLES)
    assert {b.url for b in loaded.backends.values()} == {"https://openrouter.ai/api/v1"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can make any folder")
def test_init_says_how_to_make_a_folder_it_cant(tmp_path):
    parent = tmp_path / "srv"
    parent.mkdir(mode=0o555)
    try:
        with pytest.raises(LabError, match=r"sudo install -d -o \S+ .*srv/gc-agent"):
            init_lab(parent / "gc-agent")
    finally:
        parent.chmod(0o755)


def test_gc_agent_init_through_the_command(tmp_path, monkeypatch, capsys):
    from lab_agent_gate import gc_agent

    git_env(monkeypatch)
    monkeypatch.setenv("GC_AGENT_LAB", str(tmp_path / "lab"))
    assert gc_agent.main(["init"]) == 0
    assert "in git with one commit" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="isn't empty"):           # a second time: refused
        gc_agent.main(["init"])


# ---- gc-agent secret set ------------------------------------------------------------------

def test_the_secrets_a_lab_folder_can_hold(made):
    made.models_file.write_text('start = "a"\n[backends.institute]\nurl = "x"\n[backends.openrouter]\nurl = "y"\n')
    assert secret_names(made) == ["mattermost_bot_token", "llm/institute", "llm/openrouter",
                                  "tiled/sim-gc/writer", "tiled/sim-gc/ro"]


@pytest.mark.parametrize("name", ["llm/nope", "../lab.yaml", "tiled/other/ro", "tiled/sim-gc/admin",
                                  "secrets/x", "mattermost_bot_token/../../lab.yaml"])
def test_an_unknown_secret_is_refused(made, name):
    with pytest.raises(LabError, match="no secret"):
        set_secret(made, name, "value")


def test_a_secret_is_written_0600_in_folders_0700(made):
    made.models_file.write_text('start = "a"\n[backends.institute]\nurl = "x"\n')
    path = set_secret(made, "llm/institute", "sk-one")
    assert path == made.secrets_dir / "llm" / "institute"
    assert path.read_text() == "sk-one\n"
    assert mode(path) == 0o600 and mode(path.parent) == 0o700 and mode(made.secrets_dir) == 0o700
    key = set_secret(made, "tiled/sim-gc/ro", "ro-key")
    assert key == made.secrets_dir / "tiled" / "sim-gc" / "ro" / "key"
    for folder in (key.parent, key.parent.parent, key.parent.parent.parent):
        assert mode(folder) == 0o700, folder
    # replaced whole, and nothing left beside it
    set_secret(made, "llm/institute", "sk-two")
    assert path.read_text() == "sk-two\n"
    assert sorted(p.name for p in path.parent.iterdir()) == ["institute"]


def test_a_secret_in_place_of_a_link_replaces_the_link_not_its_target(made, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    token = made.secrets_dir / "mattermost_bot_token"
    token.unlink()
    token.symlink_to(target)
    set_secret(made, "mattermost_bot_token", "tok")
    assert target.read_text() == "keep"
    assert not token.is_symlink() and token.read_text() == "tok\n"


def test_a_secret_is_not_written_through_a_linked_folder(made, tmp_path):
    (tmp_path / "out").mkdir()
    (made.secrets_dir / "tiled").symlink_to(tmp_path / "out")
    with pytest.raises(LabError, match="is a link"):
        set_secret(made, "tiled/sim-gc/writer", "w")
    assert list((tmp_path / "out").iterdir()) == []


def test_the_value_from_stdin_trimmed_never_empty_or_two_lines():
    assert read_secret_value(io.StringIO("  sk-123 \n")) == "sk-123"
    with pytest.raises(LabError, match="empty"):
        read_secret_value(io.StringIO("\n"))
    with pytest.raises(LabError, match="more than one line"):
        read_secret_value(io.StringIO("a\nb\n"))


def test_secret_set_refuses_an_unknown_name_before_asking_for_the_value(made, monkeypatch):
    from lab_agent_gate import gc_agent

    monkeypatch.setenv("GC_AGENT_LAB", str(made.root))
    monkeypatch.setattr(labmod, "read_secret_value", lambda *a: pytest.fail("the value was asked for"))
    monkeypatch.setattr(gc_agent, "read_secret_value", lambda *a: pytest.fail("the value was asked for"))
    with pytest.raises(SystemExit, match="no secret 'llm/nope'"):
        gc_agent.main(["secret", "set", "llm/nope"])


def test_secret_set_never_prints_the_value(made, monkeypatch, capsys):
    from lab_agent_gate import gc_agent

    monkeypatch.setenv("GC_AGENT_LAB", str(made.root))
    monkeypatch.setattr("sys.stdin", io.StringIO("very-secret-token\n"))
    assert gc_agent.main(["secret", "set", "mattermost_bot_token"]) == 0
    out = capsys.readouterr()
    assert "very-secret-token" not in out.out + out.err
    assert "mattermost_bot_token written" in out.out


# ---- the hosts a setup's agent must not reach ----------------------------------------------

def setup_dir(tmp_path, name, *, tiled="own", gc_server="external", gc_url="http://192.0.2.11:8000",
              mfcs=()) -> Path:
    root = tmp_path / name
    (root / "devices").mkdir(parents=True)
    (root / "gc").mkdir()
    (root / "gc" / "SKILL.md").write_text("# skill\n")
    (root / "devices" / "gc.yaml").write_text(f"type: GCDetector\nbase_url: {gc_url}\n")
    devices = {"gc": "devices/gc.yaml"}
    for mfc, host in mfcs:
        (root / "devices" / f"{mfc}.yaml").write_text(
            f"type: MassFlowController\nlimits: [0, 100]\ngateway_host: {host}\ngateway_port: 7766\n")
        devices[mfc] = f"devices/{mfc}.yaml"
    (root / "setup.yaml").write_text(yaml.safe_dump({
        "schema": 3, "name": name, "description": "t", "operator": "anna",
        "gc": {"device": "gc", "skill": "gc/", "expected_injection_s": 540},
        "gc_server": gc_server, "tiled": tiled, "devices": devices,
        "safe_state": {m: 0 for m, _ in mfcs}, "checks": [], "plans": ["injections"],
        "strategies": ["standard"]}))
    return root


def test_forbidden_own_tiled_and_gc_sim(tmp_path):
    setup = load_setup(setup_dir(tmp_path, "sim", gc_server="gc-sim", gc_url="http://gc-sim:8031"),
                       registry())
    assert forbidden_hosts(setup) == ["tiled:8000", "gc-sim:8031", "172.17.0.1:22", "172.17.0.1:8000"]


def test_forbidden_external_tiled(tmp_path):
    tiled = {"external": {"url": "https://tiled.example", "node": "gc-agent/bran"}}
    setup = load_setup(setup_dir(tmp_path, "ext", tiled=tiled, gc_url="http://gc-pc:8000"), registry())
    assert forbidden_hosts(setup) == ["tiled.example:443", "gc-pc:8000", "172.17.0.1:22", "172.17.0.1:8000"]


def test_forbidden_external_gc_server_and_its_opc_gateway(tmp_path):
    setup = load_setup(setup_dir(tmp_path, "rig", gc_url="http://192.0.2.11:8000",
                                 mfcs=[("N2_mfc", "192.0.2.10"), ("CH4_mfc", "192.0.2.10")]), registry())
    assert sorted(forbidden_hosts(setup)) == sorted(["tiled:8000", "192.0.2.11:8000", "192.0.2.10:7766",
                                                     "172.17.0.1:22", "172.17.0.1:8000"])    # each once


def test_forbidden_the_repos_setups():
    """Every example setup gives its Tiled, its GC server and the Docker host."""
    for name in ("sim-gc", "bran", "liquid-gc"):
        hosts = forbidden_hosts(load_setup(TEST_SETUPS / name, registry()))
        assert hosts[0] == "tiled:8000" and hosts[-2:] == ["172.17.0.1:22", "172.17.0.1:8000"]
        assert len(hosts) >= 4, (name, hosts)


def test_forbidden_our_chemstation_servers_gc_pc_and_its_shares():
    """The server in the setup's project, and the GC PC's SMB port."""
    hosts = forbidden_hosts(load_setup(TEST_SETUPS / "liquid-gc", registry()))
    assert hosts == ["tiled:8000", "gc-server:8000", "192.0.2.12:445", "172.17.0.1:22", "172.17.0.1:8000"]


@pytest.mark.parametrize("given, sent", [
    ("https://Lab-PC.example.org:443", "https://lab-pc.example.org"),
    ("HTTP://LAB:80/", "http://lab"),
    ("http://lab:443", "http://lab:443"),             # not http's own port
    ("https://lab:8443", "https://lab:8443"),
    ("http://[::1]:8420", "http://[::1]:8420"),
])
def test_the_pages_address_is_kept_as_a_browser_sends_it(tmp_path, given, sent):
    f = tmp_path / "lab.yaml"
    f.write_text(yaml.safe_dump({"page": {"url": given, "user": "Anna"}, "notifier": {"kind": "none"},
                                 "rates": {"questions_per_hour": 10, "alerts_per_hour": 30}}))
    assert load_lab_settings(f).page_url == sent
