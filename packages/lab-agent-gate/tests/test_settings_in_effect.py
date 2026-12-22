"""Settings take effect only at `up` (lab_agent_gate/settings.py,
deploy.take_effect). Safety code, tests
first: the containers read a copy `up` saved, never the lab folder's files.

"In a container" below is ``GC_AGENT_SETTINGS`` set, as compose sets it for
the gateway, the runner and the watchdog. No Docker: the fake `docker` of
test_deploy.py records each call.
"""

import json
import os
import subprocess
import threading

import pytest

from lab_agent_gate import deploy, gc_agent, images, settings
from lab_agent_gate.config import GatewayConfig
from lab_agent_gate.deploy import DeployError
from lab_agent_gate.images import Code
from lab_agent_gate.instrument.checks import LIMITS_FILE
from lab_agent_gate.lab import Lab

from test_deploy import checkout, compose_calls, docker, git, head, hold_a_running_plan, lab  # noqa: F401

SETUP = "sim-gc"
CODE = Code("c0de" * 10)


def in_a_container(monkeypatch, here):
    """``Lab.here()`` as the setup's services see it."""
    monkeypatch.setenv("GC_AGENT_SETTINGS", str(here.in_effect(SETUP)))


def edit(here, name: str, text: str, commit: str | None = None) -> None:
    (here.settings_repo / name).write_text(text)
    if commit:
        git(here.settings_repo, "commit", "-qam", commit)


def limits(here) -> str:
    return f"setups/{SETUP}/limits.json"


def new_limits(here, oven_max: int, commit: str | None = None) -> None:
    """limits.json with another oven maximum: a valid edit."""
    data = json.loads((here.settings_repo / limits(here)).read_text())
    data["oven_temp_max"] = oven_max
    edit(here, limits(here), json.dumps(data, indent=2) + "\n", commit=commit)


def oven_max(cfg) -> int:
    """The oven maximum the method check reads (checks.method_problems: the setup's root)."""
    return json.loads((cfg.setup.root / LIMITS_FILE).read_text())["oven_temp_max"]


# ---- the copy and the swap -------------------------------------------------------------------

def test_the_copy_is_the_commits_settings_readable_by_all_and_says_what_it_is(lab):
    record = deploy.take_effect(SETUP, dev=False, code=CODE)
    commit = git(lab.settings_repo, "rev-parse", "HEAD")
    assert record["settings"] == commit and record["changed"] is True
    copy = lab.settings_copies(SETUP) / commit
    assert os.readlink(lab.in_effect(SETUP)) == commit             # relative: resolves in a container
    for name in ("lab.yaml", "models.toml", f"setups/{SETUP}/setup.yaml", limits(lab)):
        committed = subprocess.run(["git", "-C", str(lab.settings_repo), "show", f"HEAD:{name}"],
                                   capture_output=True, check=True).stdout
        assert (copy / name).read_bytes() == committed, name
    assert not (copy / "setups" / "bran").exists()                   # only this setup's folder
    assert json.loads((copy / "copy.json").read_text()) == {
        "settings": commit, "commit": commit, "uncommitted": []}
    for path in [copy, *copy.rglob("*")]:
        assert path.stat().st_mode & 0o777 == (0o755 if path.is_dir() else 0o644), path


def test_in_effect_json_says_which_copy_the_code_who_and_when(lab):
    deploy.take_effect(SETUP, dev=False, code=CODE, by="Anna")
    record = settings.read_in_effect(lab, SETUP)
    assert record["settings"] == git(lab.settings_repo, "rev-parse", "HEAD")
    assert record["code"] == CODE.recorded and record["by"] == "Anna" and record["at"]
    assert record["uncommitted"] == [] and record["dev_context"] is None


def test_an_edit_saved_in_the_lab_folder_is_not_seen_until_it_takes_effect(lab, monkeypatch):
    deploy.take_effect(SETUP, dev=False, code=CODE)
    in_a_container(monkeypatch, lab)
    new_limits(lab, 150)
    assert oven_max(gc_agent.config_for(SETUP)) == 200               # the copy in effect
    git(lab.settings_repo, "commit", "-qam", "a lower oven maximum")
    assert oven_max(gc_agent.config_for(SETUP)) == 200               # committed is not in effect
    deploy.take_effect(SETUP, dev=False, code=CODE)
    assert oven_max(gc_agent.config_for(SETUP)) == 150               # now it is


def test_lab_yaml_is_read_from_the_copy_too(lab, monkeypatch):
    deploy.take_effect(SETUP, dev=False, code=CODE)
    in_a_container(monkeypatch, lab)
    text = (lab.settings_repo / "lab.yaml").read_text()
    edit(lab, "lab.yaml", text.replace("questions_per_hour: 10", "questions_per_hour: 99"))
    assert "questions_per_hour: 99" in (lab.settings_repo / "lab.yaml").read_text()
    assert gc_agent.config_for(SETUP).question_rate_per_hour != 99


def test_a_loaded_config_keeps_its_copy_after_a_swap(lab, monkeypatch):
    first = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    in_a_container(monkeypatch, lab)
    cfg = gc_agent.config_for(SETUP)
    new_limits(lab, 150, commit="lower")
    second = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    assert cfg.settings_copy == lab.settings_copies(SETUP) / first
    assert cfg.setup.root == lab.settings_copies(SETUP) / first / "setups" / SETUP
    assert oven_max(cfg) == 200                                       # a run keeps its copy
    assert gc_agent.config_for(SETUP).settings_copy == lab.settings_copies(SETUP) / second


def test_the_gateway_and_a_run_process_read_the_same_copy(lab, monkeypatch):
    deploy.take_effect(SETUP, dev=False, code=CODE)
    in_a_container(monkeypatch, lab)
    argv = gc_agent.run_command(SETUP)
    assert argv[argv.index("--settings") + 1] == str(lab.in_effect(SETUP))
    run_lab = Lab(lab.root, settings=lab.in_effect(SETUP))           # as run.py builds it
    gateway = gc_agent.config_for(SETUP)
    assert GatewayConfig.for_setup(SETUP, run_lab).settings_copy == gateway.settings_copy


def test_on_the_host_the_lab_folders_own_files_are_read(lab):
    deploy.take_effect(SETUP, dev=False, code=CODE)
    assert gc_agent.lab().settings is None
    assert gc_agent.config_for(SETUP).setup.root == lab.setup_dir(SETUP).resolve()
    assert "--settings" not in gc_agent.run_command(SETUP)


def test_in_a_container_before_any_copy_the_setup_does_not_load(lab, monkeypatch):
    in_a_container(monkeypatch, lab)                                  # no `current` yet: refused
    with pytest.raises(Exception, match="setup.yaml"):
        gc_agent.config_for(SETUP)


def test_the_swap_never_leaves_current_missing(lab):
    a = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    edit(lab, limits(lab), (lab.settings_repo / limits(lab)).read_text() + "\n", commit="another")
    b = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    current = lab.in_effect(SETUP)
    stop, missed = threading.Event(), []

    def read():
        while not stop.is_set():
            try:
                (current / "lab.yaml").read_bytes()
            except FileNotFoundError:
                missed.append(1)
    reader = threading.Thread(target=read)
    reader.start()
    try:
        for i in range(300):
            settings.swap(lab, SETUP, a if i % 2 else b)
    finally:
        stop.set()
        reader.join()
    assert missed == []


def test_a_copy_is_made_once_and_never_changed(lab):
    name = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    copy = lab.settings_copies(SETUP) / name
    before = {p: p.stat().st_mtime_ns for p in copy.rglob("*")}
    again = deploy.take_effect(SETUP, dev=False, code=CODE)
    assert again["settings"] == name and again["changed"] is False
    assert {p: p.stat().st_mtime_ns for p in copy.rglob("*")} == before


# ---- refusals, as up's (safety code) ---------------------------------------------------------

def test_take_effect_refuses_uncommitted_settings_without_dev(lab):
    new_limits(lab, 150)
    with pytest.raises(DeployError, match="settings not committed: setups/sim-gc/limits.json"):
        deploy.take_effect(SETUP, dev=False, code=CODE)
    assert settings.in_effect_name(lab, SETUP) is None


def test_take_effect_refuses_while_a_plan_runs(lab):
    first = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    new_limits(lab, 150, commit="new limits")
    lock = hold_a_running_plan(lab, SETUP)
    try:
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.take_effect(SETUP, dev=False, code=CODE)
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.take_effect(SETUP, dev=True, code=CODE)
    finally:
        lock.release()
    assert settings.in_effect_name(lab, SETUP) == first


# ---- dev settings ------------------------------------------------------------------------------

def test_dev_settings_get_a_copy_of_their_own_naming_the_uncommitted_files(lab):
    edit(lab, limits(lab), (lab.settings_repo / limits(lab)).read_text() + "\n")
    record = deploy.take_effect(SETUP, dev=True, code=Code(None, "ctx"))
    name = record["settings"]
    assert name.startswith("dev-") and record["dev_context"] == "ctx"
    copy = lab.settings_copies(SETUP) / name
    assert (copy / limits(lab)).read_bytes() == (lab.settings_repo / limits(lab)).read_bytes()
    assert json.loads((copy / "copy.json").read_text())["uncommitted"] == [limits(lab)]
    # the same files: the same copy; another edit: another
    assert deploy.take_effect(SETUP, dev=True, code=Code(None, "ctx"))["settings"] == name
    edit(lab, limits(lab), (lab.settings_repo / limits(lab)).read_text() + "\n")
    assert deploy.take_effect(SETUP, dev=True, code=Code(None, "ctx"))["settings"] != name


def test_dev_with_everything_committed_is_the_commits_copy(lab):
    record = deploy.take_effect(SETUP, dev=True, code=Code(None, "ctx"))
    assert record["settings"] == git(lab.settings_repo, "rev-parse", "HEAD")


# ---- the stamps --------------------------------------------------------------------------------

def test_the_stamps_name_the_code_and_the_copy(lab, monkeypatch):
    deploy.take_effect(SETUP, dev=False, code=CODE)
    in_a_container(monkeypatch, lab)
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", CODE.recorded)
    stamps = settings.stamps(gc_agent.config_for(SETUP).settings_copy)
    assert stamps == {"gc_agent_code": CODE.recorded,
                      "gc_agent_settings": git(lab.settings_repo, "rev-parse", "HEAD")}


def test_the_stamps_of_a_dev_build_name_the_uncommitted_settings(lab, monkeypatch):
    edit(lab, limits(lab), (lab.settings_repo / limits(lab)).read_text() + "\n")
    deploy.take_effect(SETUP, dev=True, code=Code(None, "ctx"))
    in_a_container(monkeypatch, lab)
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", "dev")
    stamps = settings.stamps(gc_agent.config_for(SETUP).settings_copy)
    assert stamps["gc_agent_code"] == "dev" and stamps["gc_agent_settings"].startswith("dev-")
    assert stamps["gc_agent_dev"] == {"code": True, "uncommitted_settings": [limits(lab)]}


def test_the_stamps_outside_a_container_are_none(monkeypatch):
    monkeypatch.delenv("GC_AGENT_IMAGE_CODE", raising=False)
    assert settings.stamps(None) == {"gc_agent_code": None, "gc_agent_settings": None}


# ---- the kill switch on the host ---------------------------------------------------------------

def test_the_kill_switch_on_the_host_makes_safe_from_the_copy_in_effect(lab, monkeypatch):
    from lab_agent_gate import operator_actions

    seen = []
    monkeypatch.setattr(operator_actions, "make_safe",
                        lambda setup_dir, state_dir, by: seen.append(setup_dir) or
                        {"safe_state": {"set": [], "failed": {}}})
    monkeypatch.setattr(operator_actions, "alert_kill", lambda *a: None)
    gc_agent.engage_one(SETUP, "Anna")                       # never started: the lab folder's
    name = deploy.take_effect(SETUP, dev=False, code=CODE)["settings"]
    gc_agent.engage_one(SETUP, "Anna")
    assert seen == [lab.setup_dir(SETUP), lab.in_effect(SETUP) / "setups" / SETUP]
    assert seen[1].resolve() == lab.settings_copies(SETUP) / name / "setups" / SETUP


# ---- up ------------------------------------------------------------------------------------------

def env_of(here, setup=SETUP) -> dict:
    return dict(line.split("=", 1) for line in (here.data(setup) / "compose" / "env").read_text().splitlines())


def test_up_puts_the_settings_into_effect_and_the_agent_binds_its_copy(lab, docker):
    deploy.up(SETUP, dev=False)
    commit = git(lab.settings_repo, "rev-parse", "HEAD")
    assert settings.in_effect_name(lab, SETUP) == commit
    env = env_of(lab)
    assert env["GC_AGENT_SETTINGS"] == str(lab.in_effect(SETUP))
    assert env["GC_AGENT_SETTINGS_DIR"] == str(lab.settings_copies(SETUP))
    assert env["GC_AGENT_SETUP_COPY"] == str(lab.settings_copies(SETUP) / commit / "setups" / SETUP)
    assert "GC_AGENT_SETUP_DIR" not in env                   # nothing binds the lab folder's setup
    assert deploy.deployed(lab, SETUP)["in_effect"] == commit


def test_the_first_up_stops_nothing(lab, docker):
    _, calls = docker
    deploy.up(SETUP, dev=False)
    assert compose_calls(calls, "stop", "gateway", "runner") == []


def test_a_settings_only_up_builds_nothing_and_restarts_the_gateway_and_the_runner(lab, docker):
    _, calls = docker
    deploy.up(SETUP, dev=False)
    edit(lab, limits(lab), (lab.settings_repo / limits(lab)).read_text() + "\n", commit="limits")
    before = len(calls())
    out = deploy.up(SETUP, dev=False)
    after = calls()[before:]
    assert not [c for c in after if c[0] == "build"]
    verbs = [c[c.index("--env-file") + 2:] for c in after
             if c[0] == "compose" and f"gc-agent-{SETUP}" in c]
    assert verbs == [["stop", "gateway", "runner"], ["up", "-d", "--remove-orphans"]]
    commit = git(lab.settings_repo, "rev-parse", "HEAD")
    assert settings.in_effect_name(lab, SETUP) == commit
    assert env_of(lab)["GC_AGENT_SETUP_COPY"].startswith(str(lab.settings_copies(SETUP) / commit))
    assert "new settings in effect" in out[0]


def test_a_failed_start_after_the_stop_says_the_gateway_and_the_runner_may_be_stopped(lab, docker, monkeypatch):
    deploy.up(SETUP, dev=False)
    new_limits(lab, 150, commit="new limits")
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "--remove-orphans")
    with pytest.raises(DeployError, match=f"its gateway and runner may be stopped; fix that, then gc-agent up {SETUP}"):
        deploy.up(SETUP, dev=False)


def test_an_up_with_nothing_changed_stops_nothing(lab, docker):
    _, calls = docker
    deploy.up(SETUP, dev=False)
    deploy.up(SETUP, dev=False)
    assert compose_calls(calls, "stop", "gateway", "runner") == []


def test_up_refuses_a_running_plan_before_it_stops_anything(lab, docker):
    _, calls = docker
    deploy.up(SETUP, dev=False)
    new_limits(lab, 150, commit="new limits")
    lock = hold_a_running_plan(lab, SETUP)
    try:
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.up(SETUP, dev=False)
    finally:
        lock.release()
    assert compose_calls(calls, "stop", "gateway", "runner") == []


def test_a_dev_image_is_reused_while_its_code_is_unchanged_and_built_again_when_it_changes(lab, docker):
    _, calls = docker

    def builds():
        return [c[c.index("--tag") + 1] for c in calls() if c[0] == "build"]
    deploy.up("bran", dev=True)
    assert builds() == ["gc-agent:dev"]
    deploy.up("bran", dev=True)
    assert builds() == ["gc-agent:dev"]                       # the same files: reused
    new = images.REPO / "a-new-file.txt"
    new.write_text("an edit to the code\n")
    try:
        deploy.up("bran", dev=True)
    finally:
        new.unlink()
    assert builds() == ["gc-agent:dev", "gc-agent:dev"]       # changed: built again
    build = [c for c in calls() if c[0] == "build"][-1]
    assert build[build.index("--label") + 1].startswith(f"{images.DEV_LABEL}=")
    assert deploy.deployed(lab, "bran")["dev_context"] == build[build.index("--label") + 1].split("=")[1]


@pytest.mark.parametrize("absolute", [False, True])
def test_a_copy_that_does_not_load_never_takes_effect(lab, docker, absolute):
    """`gc/` a link to another setup's: it loads in the settings folder, but
    the copy holds this setup's files alone. Refused before anything stops."""
    import shutil

    _, calls = docker
    deploy.up(SETUP, dev=False)
    was, before = settings.in_effect_name(lab, SETUP), len(calls())
    folder = lab.setup_dir(SETUP)
    shutil.copytree(folder / "gc", lab.setups_dir / "bran" / "gc", dirs_exist_ok=True)
    shutil.rmtree(folder / "gc")
    (folder / "gc").symlink_to(lab.setups_dir / "bran" / "gc" if absolute else "../bran/gc")
    git(lab.settings_repo, "add", ".")
    git(lab.settings_repo, "commit", "-qm", "gc is a link")
    gc_agent.config_for(SETUP)                        # the settings folder itself loads
    for start in (lambda: deploy.up(SETUP, dev=False), lambda: deploy.up(SETUP, dev=True),
                  lambda: deploy.take_effect(SETUP, dev=False, code=CODE)):
        with pytest.raises(DeployError, match=f"{SETUP}: .*settings.*gc"):
            start()
    assert settings.in_effect_name(lab, SETUP) == was
    assert calls()[before:] == []
