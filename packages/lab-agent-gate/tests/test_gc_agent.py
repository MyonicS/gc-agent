"""`gc-agent`, the operator's command for every setup."""

import json
import subprocess
from pathlib import Path

import pytest

from lab_agent_gate import campaigns, gc_agent
from lab_agent_gate.instrument import devices
from lab_agent_gate.journal import Journal
from lab_agent_gate.safety.killswitch import KillSwitch

from fakes import MODELS_TOML, FakeMFC, pin, repo_lab
from fakes import TEST_SETUPS


@pytest.fixture
def instance(tmp_path, monkeypatch):
    """A lab folder with the repo's bran and liquid-gc; MFCs are fakes. (lab, mfcs)"""
    lab = repo_lab(tmp_path / "lab", "bran", "liquid-gc")
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    mfcs: dict[str, FakeMFC] = {}

    def load(path):
        mfcs[path.stem] = FakeMFC(name=path.stem, value=10.0)
        return mfcs[path.stem]

    monkeypatch.setattr(devices, "load_device", load)
    return lab, mfcs


def run(*argv, capsys):
    code = gc_agent.main(list(argv))
    out = capsys.readouterr().out
    return code, out


def test_kill_all_engages_every_setup_and_sets_brans_mfcs_safe(instance, capsys):
    _, mfcs = instance
    code, out = run("kill", "all", "--engage", "--by", "tester", capsys=capsys)
    result = json.loads(out)
    assert code == 0 and set(result) == {"bran", "liquid-gc"}
    for setup in ("bran", "liquid-gc"):
        assert KillSwitch(gc_agent.config_for(setup).kill_file).status()["engaged"]
    assert result["bran"]["safe_state"]["set"] == ["CH4_mfc", "CO2_mfc", "N2_mfc", "calib_mfc"]
    assert all(m.setpoints == [0.0] for m in mfcs.values()) and len(mfcs) == 4


def test_kill_all_goes_on_past_a_broken_setup(instance, capsys):
    lab, _ = instance
    lab.setup_dir("broken").mkdir()                     # no setup.yaml in it
    code, out = run("kill", "all", "--engage", capsys=capsys)
    result = json.loads(out)
    assert code == 1 and "no setup.yaml" in result["broken"]["error"]
    assert KillSwitch(gc_agent.config_for("liquid-gc").kill_file).status()["engaged"]


def test_a_device_not_confirmed_safe_exits_4(instance, capsys, monkeypatch):
    def broken(path):
        raise OSError("OPC gateway unreachable")

    monkeypatch.setattr(devices, "load_device", broken)
    code, out = run("kill", "bran", "--engage", capsys=capsys)
    assert code == 4 and json.loads(out)["engaged"] is True
    code, _ = run("kill", "all", "--engage", capsys=capsys)
    assert code == 4


def test_there_is_no_kill_all_clear(instance):
    with pytest.raises(SystemExit, match="only engages"):
        gc_agent.main(["kill", "all", "--clear"])


def test_kill_one_setup_leaves_the_other(instance, capsys):
    run("kill", "liquid-gc", "--engage", capsys=capsys)
    assert KillSwitch(gc_agent.config_for("liquid-gc").kill_file).status()["engaged"]
    assert not KillSwitch(gc_agent.config_for("bran").kill_file).status()["engaged"]
    code, out = run("kill", "bran", capsys=capsys)
    assert json.loads(out)["engaged"] is False
    run("kill", "liquid-gc", "--clear", capsys=capsys)
    assert not KillSwitch(gc_agent.config_for("liquid-gc").kill_file).status()["engaged"]


def test_all_is_not_a_setup_for_other_commands(instance):
    with pytest.raises(SystemExit, match="'all' is not a setup"):
        gc_agent.main(["notify-test", "all"])


@pytest.mark.parametrize("cmd", ["serve", "runner"])
def test_a_setup_that_does_not_load_is_one_line_not_a_traceback(instance, tmp_path, monkeypatch,
                                                                  cmd):
    import shutil

    lab, _ = instance
    shutil.copytree(TEST_SETUPS / "sim-gc", lab.setup_dir("sim-gc"))
    gc_file = lab.setup_dir("sim-gc") / "devices" / "gc.yaml"
    gc_file.write_text(gc_file.read_text().replace("type: GCDetector", "type: ophyd.sim.SynAxis"))
    with pytest.raises(SystemExit) as e:
        gc_agent.main([cmd, "sim-gc"])
    message = str(e.value.code)
    assert message.startswith(f"gc-agent {cmd}: ") and "\n" not in message
    assert "'ophyd.sim.SynAxis' is not an allowed device class" in message
    assert "['GCDetector', 'MassFlowController']" in message


def test_a_setup_not_in_the_lab_folder_is_one_line(instance):
    with pytest.raises(SystemExit) as e:
        gc_agent.main(["serve", "sim-gc"])       # not copied into this lab folder
    assert str(e.value.code).startswith("gc-agent serve: no setup.yaml in ")


def test_a_bad_lab_yaml_is_one_line(instance):
    lab, _ = instance
    lab.lab_file.write_text(lab.lab_file.read_text() + "GC_AGENT_PAGE_USER: anna\n")
    with pytest.raises(SystemExit) as e:
        gc_agent.main(["serve", "bran"])
    assert str(e.value.code) == f"gc-agent serve: {lab.lab_file}: GC_AGENT_PAGE_USER is page.user now; remove it"


def env_lines(text):
    return dict(line.split("=", 1) for line in text.splitlines())


def test_compose_env_differs_per_setup_and_makes_the_mounted_dirs(instance, capsys):
    bran = env_lines(run("compose-env", "bran", capsys=capsys)[1])
    liquid = env_lines(run("compose-env", "liquid-gc", capsys=capsys)[1])
    assert bran["LAB_AGENT_GATE_INSTRUMENT"] == "bran"
    assert liquid["LAB_AGENT_GATE_INSTRUMENT"] == "liquid-gc"
    assert "LAB_AGENT_GATE_CAMPAIGN" not in bran     # the active campaign is the page's
    for key in ("LAB_AGENT_GATE_STATE_DIR", "LAB_AGENT_GATE_SCRATCH_DIR",
                "LAB_AGENT_GATE_EXCHANGE_DIR"):
        assert bran[key] != liquid[key]
        assert Path(bran[key]).is_dir() and Path(liquid[key]).is_dir()
    assert bran["LAB_AGENT_GATE_SECRETS_DIR"] == liquid["LAB_AGENT_GATE_SECRETS_DIR"]
    state = Path(bran["LAB_AGENT_GATE_STATE_DIR"])
    # compose.yaml mounts these two from the state dir
    assert (state / "llm-proxy").is_dir()
    assert (state / "agent-socket").stat().st_mode & 0o777 == 0o700
    # the agent's container binds the active campaign's folder; root there reads it
    assert (state / "active").stat().st_mode & 0o777 == 0o755


def test_compose_env_names_the_lab_folder_and_derives_what_the_instance_files_held(instance, capsys):
    lab, _ = instance
    shutil_copy_sim_gc(lab)
    bran = env_lines(run("compose-env", "bran", capsys=capsys)[1])
    sim = env_lines(run("compose-env", "sim-gc", capsys=capsys)[1])
    assert bran["GC_AGENT_LAB"] == str(lab.root)
    assert bran["GC_AGENT_SETTINGS"] == str(lab.data("bran") / "settings" / "current")
    assert bran["GC_AGENT_SETTINGS_DIR"] == str(lab.data("bran") / "settings")
    assert "GC_AGENT_SETUP_COPY" not in bran                 # only `up` knows the copy
    assert bran["GC_AGENT_SETUP_ROOT"] == str(lab.root / "data" / "bran")
    assert bran["LAB_AGENT_GATE_STATE_DIR"] == str(lab.root / "data" / "bran" / "state")
    assert bran["LAB_AGENT_GATE_SECRETS_DIR"] == str(lab.root / "secrets")
    # the GC server's compose file: gc-sim's for sim-gc, ours for bran,
    # with the server's variables derived from setup.yaml's block
    assert sim["GC_AGENT_GC_SERVER_COMPOSE"] == "packages/gc-sim/compose.yaml"
    assert bran["GC_AGENT_GC_SERVER_COMPOSE"] == "packages/gc-automation/compose.yaml"
    assert not any(k.startswith("GC_SERVER_") for k in sim)
    assert bran["GC_SERVER_PATH_MAP"] == ("C:\\cs_data\\1\\Data\\Automation=/mnt/bran-gc/data;"
                                          "C:\\cs_data\\1\\Methods\\Automation=/mnt/bran-gc/methods")
    assert (bran["GC_SERVER_COMM_DIR"], bran["GC_SERVER_METHOD_DIR"], bran["GC_SERVER_START_TIMEOUT"],
            bran["GC_SERVER_ALS_VIALS"]) == ("/mnt/bran-gc/comm", "C:\\cs_data\\1\\Methods\\Automation",
                                             "900", "")
    assert (lab.root / "data" / "sim-gc" / "gc-sim").is_dir()
    assert not (lab.root / "data" / "bran" / "gc-sim").exists()
    # the hosts the sandbox check must find unreachable, derived
    assert sim["SANDBOX_FORBIDDEN_HOSTS"] == "tiled:8000,gc-sim:8031,172.17.0.1:22,172.17.0.1:8000"
    assert {"192.0.2.10:7766", "192.0.2.11:445"} <= set(bran["SANDBOX_FORBIDDEN_HOSTS"].split(","))
    # nothing of the home folder
    assert not {"GC_AGENT_HOME", "GC_AGENT_CONFIG_DIR"} & set(bran)
    for folder in ("secrets", "secrets/tiled", "secrets/tiled/bran", "secrets/tiled/bran/writer",
                   "secrets/tiled/bran/ro"):
        assert (lab.root / folder).stat().st_mode & 0o777 == 0o700, folder


def shutil_copy_sim_gc(lab):
    import shutil

    shutil.copytree(TEST_SETUPS / "sim-gc", lab.setup_dir("sim-gc"))


def test_compose_env_passes_the_models_to_the_proxy_and_the_agent(instance, capsys):
    """Multi-model plan §2: the agent's view holds no url, model id or routing."""
    values = env_lines(run("compose-env", "bran", capsys=capsys)[1])
    proxy = json.loads(values["LLM_PROXY_MODELS"])
    agent = json.loads(values["LAB_AGENT_GATE_MODELS"])
    assert proxy["models"]["m"] == {"backend": "b", "id": "vendor/m-1", "routing": None}
    assert proxy["backends"]["b"]["url"] == "https://llm.example/v1"
    assert agent == {"start": "m", "roles": {}, "test": None,
                     "models": {"m": {"context": 1000, "images": False, "max_tokens": 65536,
                                      "thinking": None, "cache": None}}}
    assert "llm.example" not in values["LAB_AGENT_GATE_MODELS"]
    assert "vendor/m-1" not in values["LAB_AGENT_GATE_MODELS"]


def test_compose_env_refuses_a_bad_or_missing_models_file(instance):
    lab = instance[0]
    lab.models_file.write_text(MODELS_TOML.replace("context = 1000", "context = 0"))
    with pytest.raises(SystemExit, match=r"models.toml: models.m: context must be a positive"):
        gc_agent.main(["compose-env", "bran"])
    (lab.secrets_dir / "llm" / "b").unlink()
    lab.models_file.write_text(MODELS_TOML)
    with pytest.raises(SystemExit, match=r"backends.b: no key file"):
        gc_agent.main(["compose-env", "bran"])
    lab.models_file.unlink()
    with pytest.raises(SystemExit, match=r"no .*models.toml"):
        gc_agent.main(["compose-env", "bran"])


def test_journal_and_watchdog_default_to_the_active_campaign(instance, capsys):
    cfg = gc_agent.config_for("bran")
    campaigns.create(cfg.state_dir, "bran c1", "Anna")
    slug = campaigns.all_records(cfg.state_dir)[0]["slug"]
    campaigns.set_active(cfg.state_dir, slug, "Anna")
    run("journal", "bran", "hello", "--by", "Anna", capsys=capsys)
    [entry] = Journal(cfg.journal_dir).tail(slug)
    assert entry["text"] == "hello" and entry["by"] == "Anna" and entry["author"] == "human"
    # no active campaign: a note is refused, the watchdog still looks at the model
    with pytest.raises(SystemExit, match="no active campaign"):
        gc_agent.main(["journal", "liquid-gc", "hello"])
    assert run("watchdog", "liquid-gc", capsys=capsys)[1]


# ---- pinned code --------------------------------------------


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@example.org")
    git(r, "config", "user.name", "t")
    (r / "a.txt").write_text("1\n")
    git(r, "add", "a.txt")
    git(r, "commit", "-qm", "one")
    git(r, "tag", "v1")
    (r / "a.txt").write_text("2\n")
    git(r, "commit", "-qam", "two")
    return r


def test_the_pinned_ref_must_be_the_checkout(repo):
    assert "pinned to v1" in gc_agent.code_ref_problem(repo, "v1")      # HEAD is one ahead
    git(repo, "checkout", "-q", "v1")
    assert gc_agent.code_ref_problem(repo, "v1") is None


def test_uncommitted_changes_are_not_the_ref(repo):
    git(repo, "checkout", "-q", "v1")
    (repo / "a.txt").write_text("edited\n")
    assert "uncommitted changes" in gc_agent.code_ref_problem(repo, "v1")


@pytest.mark.parametrize("ref, message", [("nope", "is not a commit"),
                                          ("a/b", "must be a tag or commit")])
def test_bad_refs(repo, ref, message):
    assert message in gc_agent.code_ref_problem(repo, ref)


def test_compose_env_names_the_images_of_the_code_the_setup_runs(instance, capsys, monkeypatch):
    head = subprocess.run(["git", "-C", str(gc_agent.REPO), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    env = env_lines(run("compose-env", "bran", capsys=capsys)[1])
    assert env["GC_AGENT_IMAGE"] == f"gc-agent:{head[:12]}" and env["GC_AGENT_CODE"] == head
    env = env_lines(run("compose-env", "bran", "--dev", capsys=capsys)[1])
    assert (env["GC_AGENT_IMAGE"], env["GC_SIM_IMAGE"], env["GC_AGENT_CODE"]) == \
        ("gc-agent:dev", "gc-sim:dev", "dev")
    pin(instance[0], "bran", "v7")
    with pytest.raises(SystemExit, match="code 'v7' is not a commit"):
        gc_agent.main(["compose-env", "bran"])
    with pytest.raises(SystemExit, match="pinned to v7 .* a dev build is refused"):
        gc_agent.main(["compose-env", "bran", "--dev"])
    pin(instance[0], "bran", head[:9])
    assert env_lines(run("compose-env", "bran", capsys=capsys)[1])["GC_AGENT_CODE"] == head


# ---- the code in a container ----------------------------------------------


def test_in_an_image_the_image_must_be_the_code_the_setup_was_started_for(instance, monkeypatch):
    """The image has no git: it records its commit (GC_AGENT_IMAGE_CODE,
    deployment/Dockerfile) and `up` gives the services the code it started
    them for (GC_AGENT_CODE); a pinned setup is not asked with git."""
    pin(instance[0], "bran", "v7")
    monkeypatch.setattr(gc_agent, "_git", lambda *args: pytest.fail("git was asked"))
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", "a" * 40)
    monkeypatch.setenv("GC_AGENT_CODE", "a" * 40)
    gc_agent.pinned_code("bran")
    for other in ("b" * 40, "dev"):
        monkeypatch.setenv("GC_AGENT_CODE", other)
        with pytest.raises(SystemExit, match=f"this image is a{{40}}, the setup was started for {other}"):
            gc_agent.pinned_code("bran")
    monkeypatch.delenv("GC_AGENT_CODE")
    with pytest.raises(SystemExit, match="started for no code"):   # refused, never assumed
        gc_agent.pinned_code("bran")
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", "dev")
    monkeypatch.setenv("GC_AGENT_CODE", "dev")
    gc_agent.pinned_code("bran")


def test_on_the_host_a_pinned_setups_checkout_is_asked_with_git(instance, monkeypatch):
    pin(instance[0], "bran", "v7")
    monkeypatch.delenv("GC_AGENT_IMAGE_CODE", raising=False)
    asked = []
    monkeypatch.setattr(gc_agent, "code_ref_problem",
                        lambda repo, ref: asked.append(ref) or "not v7")
    with pytest.raises(SystemExit, match="not v7"):
        gc_agent.pinned_code("bran")
    assert asked == ["v7"]
    pin(instance[0], "bran", None)
    gc_agent.pinned_code("bran")                     # unpinned: any checkout
    assert asked == ["v7"]


# ---- `gc-agent status` ---------------------------------------------


def test_status_says_whether_a_runner_holds_the_lock_and_shows_plan_json(instance, capsys, monkeypatch):
    # as the runner's health check runs it, in its container (the host adds Docker's view: test_deploy.py)
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", "dev")
    from lab_agent_gate._files import write_json
    from lab_agent_gate.instrument.runner_loop import RunnerLock
    from lab_agent_gate.instrument.runs import RunStatus

    cfg = gc_agent.config_for("bran")
    code, out = run("status", "bran", capsys=capsys)
    assert code == 1
    assert json.loads(out) == {"setup": "bran", "runner": "down", "plan": {"running": False}}
    lock = RunnerLock(cfg.runner_lock_file)
    lock.acquire()
    try:
        write_json(cfg.plan_status_file, {"running": True, "phase": "running", "tag": "c_001"})
        code, out = run("status", "bran", capsys=capsys)
        assert code == 0
        result = json.loads(out)
        assert result["runner"] == "up"
        assert result["plan"] == RunStatus(cfg.plan_status_file).read()   # as `plan status`
    finally:
        lock.release()
    assert run("status", "bran", capsys=capsys)[0] == 1


def test_status_needs_only_the_setups_name(instance, capsys):
    # a setup that does not load still says whether its runner is up
    code, out = run("status", "no-such-setup", capsys=capsys)
    assert code == 1 and json.loads(out)["runner"] == "down"


def test_compose_env_gives_the_agent_no_more_cpus_than_the_pc_has(instance, capsys, monkeypatch):
    # Docker refuses to make a container with more
    for has, given in ((4, "4"), (32, "8")):
        monkeypatch.setattr(gc_agent.os, "cpu_count", lambda has=has: has)
        assert env_lines(run("compose-env", "bran", capsys=capsys)[1])["GC_AGENT_CPUS"] == given


def test_a_journal_note_it_refuses_is_a_reason_not_a_traceback(instance, monkeypatch):
    from lab_agent_gate.journal import JournalError

    def refuse(args):
        raise JournalError("the note is empty")
    monkeypatch.setattr(gc_agent, "run", refuse)
    with pytest.raises(SystemExit, match="gc-agent status: the note is empty"):
        gc_agent.main(["status", "bran"])
