"""`gc-agent up`, `down`, `status`, `logs`, `compose` and `chat`
(lab_agent_gate/deploy.py). Safety code:
`up`'s refusals come first. No Docker: a fake `docker` records each call
and says every image exists unless told otherwise."""

import json
import subprocess
import sys

import pytest

from lab_agent_gate import deploy, gc_agent, images
from lab_agent_gate.deploy import DeployError
from lab_agent_gate.images import Code

from fakes import pin, repo_lab

def git(repo, *args) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org",
                           *args], check=True, capture_output=True, text=True).stdout.strip()


FAKE_DOCKER = r"""
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
labels_file = os.environ["FAKE_DOCKER_LOG"] + ".labels"     # each image's dev label, as built
labels = json.load(open(labels_file)) if os.path.exists(labels_file) else {}
if args[0] == "build" and "--label" in args:
    labels[args[args.index("--tag") + 1]] = args[args.index("--label") + 1].split("=", 1)[1]
    json.dump(labels, open(labels_file, "w"))
if args[:2] == ["image", "inspect"]:
    image = args[-1]
    if image in os.environ.get("FAKE_DOCKER_NO_IMAGE", "").split(","):
        sys.exit(1)
    if "--format" in args:
        print(labels.get(image, "<no value>"))
    sys.exit(0)
if "ps" in args:
    print(json.dumps({"Service": "runner", "State": "running", "Health": "healthy"}))
sys.exit(1 if os.environ.get("FAKE_DOCKER_FAIL") and os.environ["FAKE_DOCKER_FAIL"] in args else 0)
"""


@pytest.fixture(scope="module")
def checkout(tmp_path_factory):
    """A clone of this checkout whose HEAD is its working tree as it is now:
    `up` takes a setup's compose files from a commit, and these tests must
    see work not committed yet as committed."""
    import tarfile
    import tempfile

    root = tmp_path_factory.mktemp("checkout") / "repo"
    subprocess.run(["git", "clone", "-q", "--shared", str(images.REPO), str(root)], check=True)
    git(root, "rm", "-rq", ".")
    with tempfile.TemporaryFile() as tar:
        images.write_context(Code(None), tar, images.REPO)
        tar.seek(0)
        with tarfile.open(fileobj=tar) as t:
            t.extractall(root, filter="data")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the working tree", "--allow-empty")
    git(root, "commit", "-qm", "one more, for a pin to the one before", "--allow-empty")
    return root


def head() -> str:
    """The checkout's HEAD, as `up` sees it."""
    return git(images.REPO, "rev-parse", "HEAD")


@pytest.fixture
def lab(tmp_path, monkeypatch, checkout):
    """A lab folder, its settings in git with sim-gc and bran, everything committed; the
    code from the clone above."""
    monkeypatch.setattr(images, "REPO", checkout)
    here = repo_lab(tmp_path / "lab", "sim-gc", "bran")
    git(here.settings_repo, "init", "-q")
    git(here.settings_repo, "add", ".")
    git(here.settings_repo, "commit", "-qm", "the settings")
    monkeypatch.setenv("GC_AGENT_LAB", str(here.root))
    monkeypatch.delenv("GC_AGENT_IMAGE_CODE", raising=False)
    return here


@pytest.fixture
def docker(tmp_path, monkeypatch):
    """The fake docker's command line, and its calls so far."""
    script = tmp_path / "docker.py"
    script.write_text(FAKE_DOCKER)
    log = tmp_path / "docker.jsonl"
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    command = [sys.executable, str(script)]
    monkeypatch.setattr(images, "docker_command", lambda: command)

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return command, calls


def compose_calls(calls, *verb):
    """Each compose call ending in ``verb``, as (project, its args after the project's own)."""
    out = []
    for c in calls():
        if c[0] == "compose" and c[-len(verb):] == list(verb):
            out.append(c[c.index("--project-name") + 1])
    return out


def hold_a_running_plan(here, setup):
    from lab_agent_gate._files import write_json
    from lab_agent_gate.instrument.runner_loop import RunnerLock

    cfg = gc_agent.config_for(setup)
    lock = RunnerLock(cfg.runner_lock_file)
    lock.acquire()
    write_json(cfg.plan_status_file, {"running": True, "phase": "running", "tag": "c_007"})
    return lock


# ---- up's refusals (safety code) ------------------------------------------------------------

def test_uncommitted_settings_are_refused_naming_the_file(lab, docker):
    _, calls = docker
    path = lab.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(path.read_text() + "# an edit\n")
    with pytest.raises(DeployError, match=r"sim-gc: settings not committed: setups/sim-gc/setup.yaml"):
        deploy.up("sim-gc", dev=False)
    assert calls() == []                              # nothing built, nothing started


@pytest.mark.parametrize("change", ["lab.yaml", "models.toml", "setups/sim-gc/new.md"])
def test_every_settings_file_counts_new_ones_too(lab, docker, change):
    target = lab.settings_repo / change
    target.write_text(target.read_text() + "\n" if target.exists() else "new\n")
    with pytest.raises(DeployError, match=f"not committed: {change}"):
        deploy.up("sim-gc", dev=False)


def test_another_setups_edit_does_not_stop_this_one(lab, docker):
    path = lab.setup_dir("bran") / "setup.yaml"
    path.write_text(path.read_text() + "# an edit\n")
    assert deploy.refusals("sim-gc", dev=False) == []
    assert deploy.refusals("bran", dev=False)


def test_a_lab_folder_without_git_is_refused(tmp_path, monkeypatch, docker):
    here = repo_lab(tmp_path / "nogit", "sim-gc")
    monkeypatch.setenv("GC_AGENT_LAB", str(here.root))
    with pytest.raises(DeployError, match="not a git repository with a commit"):
        deploy.up("sim-gc", dev=False)


def test_with_dev_uncommitted_settings_start_and_are_recorded(lab, docker):
    path = lab.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(path.read_text() + "# an edit\n")
    deploy.up("sim-gc", dev=True)
    record = deploy.deployed(lab, "sim-gc")
    assert record["dev"] is True and record["code"] == "dev"
    assert record["uncommitted"] == ["setups/sim-gc/setup.yaml"]


def test_a_running_plan_is_refused(lab, docker):
    _, calls = docker
    lock = hold_a_running_plan(lab, "sim-gc")
    try:
        with pytest.raises(DeployError, match=r"a plan is running \(c_007\).*aborts the run"):
            deploy.up("sim-gc", dev=False)
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.up("sim-gc", dev=True)           # --dev doesn't lift it
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.up(None, dev=False)                # nor does starting every setup
        assert calls() == []
    finally:
        lock.release()


def test_a_plan_that_starts_during_the_build_is_still_refused(lab, docker, monkeypatch):
    _, calls = docker
    held = []
    real_build = images.build
    monkeypatch.setenv("FAKE_DOCKER_NO_IMAGE", f"gc-agent:{head()[:12]},gc-sim:{head()[:12]}")

    def build_then_a_plan_starts(*args, **kwargs):
        held.append(hold_a_running_plan(lab, "sim-gc"))
        return real_build(*args, **kwargs)
    monkeypatch.setattr(images, "build", build_then_a_plan_starts)
    try:
        with pytest.raises(DeployError, match="a plan is running"):
            deploy.up("sim-gc", dev=False)
        assert compose_calls(calls, "up", "-d", "--remove-orphans") == []
    finally:
        held[0].release()


def test_a_commit_during_the_build_changes_nothing_up_starts(lab, docker, monkeypatch):
    # HEAD moves during the build: `up` must not ask compose for images never built
    _, calls = docker
    before = head()
    real_build = images.build
    monkeypatch.setenv("FAKE_DOCKER_NO_IMAGE", f"gc-agent:{before[:12]},gc-sim:{before[:12]}")

    def build_then_a_commit(*args, **kwargs):
        git(images.REPO, "commit", "-qm", "committed during the build", "--allow-empty")
        return real_build(*args, **kwargs)
    monkeypatch.setattr(images, "build", build_then_a_commit)
    try:
        out = deploy.up("sim-gc", dev=False)
        assert head() != before
        env = (lab.data("sim-gc") / "compose" / "env").read_text()
        assert f"GC_AGENT_IMAGE=gc-agent:{before[:12]}" in env and f"GC_AGENT_CODE={before}" in env
        assert deploy.deployed(lab, "sim-gc")["code"] == before
        assert out[0].startswith(f"sim-gc: started, code {before[:12]}")
        page = (deploy.project_dir(lab, deploy.LAB) / "compose.yaml").read_text()
        assert f"image: gc-agent:{before[:12]}" in page
        assert [c[c.index("--tag") + 1] for c in calls() if c[0] == "build"] == [
            f"gc-agent:{before[:12]}", f"gc-sim:{before[:12]}"]
    finally:
        git(images.REPO, "reset", "-q", "--soft", before)


def test_a_stale_plan_json_without_a_runner_is_no_run(lab, docker):
    from lab_agent_gate._files import write_json
    write_json(gc_agent.config_for("sim-gc").plan_status_file, {"running": True, "tag": "c_001"})
    assert deploy.running_plan("sim-gc") is None


def test_a_file_the_loaders_refuse_stops_up_before_anything(lab, docker):
    _, calls = docker
    gc_file = lab.setup_dir("sim-gc") / "devices" / "gc.yaml"
    gc_file.write_text(gc_file.read_text().replace("type: GCDetector", "type: ophyd.sim.SynAxis"))
    git(lab.settings_repo, "commit", "-qam", "a bad device")
    with pytest.raises(SystemExit, match="is not an allowed device class"):
        gc_agent.main(["up", "sim-gc"])
    assert calls() == []


def test_one_refused_setup_stops_every_setup(lab, docker):
    _, calls = docker
    path = lab.setup_dir("bran") / "setup.yaml"
    path.write_text(path.read_text() + "# an edit\n")
    with pytest.raises(DeployError, match="bran: settings not committed"):
        deploy.up(None, dev=False)
    assert calls() == []


def test_a_dev_build_of_a_pinned_setup_is_refused(lab, docker):
    pin(lab, "sim-gc", head()[:12])
    git(lab.settings_repo, "commit", "-qam", "pinned")
    with pytest.raises(SystemExit, match="pinned to .* a dev build is refused"):
        deploy.up("sim-gc", dev=True)


# ---- what up does ---------------------------------------------------------------------------

def test_up_starts_the_setup_then_the_page_and_records_both_commits(lab, docker):
    _, calls = docker
    out = deploy.up("sim-gc", dev=False)
    assert compose_calls(calls, "up", "-d", "--remove-orphans") == ["gc-agent-sim-gc", "gc-agent-lab"]
    record = deploy.deployed(lab, "sim-gc")
    assert record["code"] == head() and record["settings"] == git(lab.settings_repo, "rev-parse", "HEAD")
    assert record["dev"] is False and record["uncommitted"] == []
    assert out[0].startswith(f"sim-gc: started, code {head()[:12]}")
    assert out[-2] == "the web interface: sim-gc"
    assert out[-1].startswith("open http://localhost:8420 through the SSH tunnel: ssh -N -L 8420:")


def test_every_up_is_kept_in_deploys_jsonl(lab, docker):
    deploy.up("sim-gc", dev=False)
    deploy.up("sim-gc", dev=True)
    lines = [json.loads(x) for x in deploy.deploys_file(lab, "sim-gc").read_text().splitlines()]
    assert [(x["setup"], x["dev"]) for x in lines] == [("sim-gc", False), ("sim-gc", True)]
    assert lines[0]["code"] == head()
    assert lines[1] == {"setup": "sim-gc", **deploy.deployed(lab, "sim-gc")}


def test_images_are_built_only_when_missing(lab, docker, monkeypatch):
    _, calls = docker
    deploy.up("sim-gc", dev=False)
    assert not [c for c in calls() if c[0] == "build"]
    monkeypatch.setenv("FAKE_DOCKER_NO_IMAGE", f"gc-sim:{head()[:12]}")
    deploy.up("sim-gc", dev=False)
    builds = [c for c in calls() if c[0] == "build"]
    assert [c[c.index("--tag") + 1] for c in builds] == [f"gc-agent:{head()[:12]}", f"gc-sim:{head()[:12]}"]


def test_a_dev_build_is_built_once_for_the_setup_and_the_page(lab, docker):
    _, calls = docker
    deploy.up("bran", dev=True)
    tags = [c[c.index("--tag") + 1] for c in calls() if c[0] == "build"]
    assert tags == ["gc-agent:dev"]                   # once: the setup's, which the page runs too


def test_the_project_is_the_compose_files_of_the_same_code_and_the_env(lab, docker):
    command, _ = docker
    deploy.up("sim-gc", dev=False)
    folder = lab.data("sim-gc") / "compose"
    for name in deploy.PROJECT_FILES + deploy.OWN_TILED_FILES + ["packages/gc-sim/compose.yaml"]:
        want = subprocess.run(["git", "-C", str(images.REPO), "show", f"{head()}:{name}"],
                              capture_output=True, check=True).stdout
        assert (folder / name).read_bytes() == want, name
    env = dict(line.split("=", 1) for line in (folder / "env").read_text().splitlines())
    assert env["GC_AGENT_CODE"] == head() and env["GC_AGENT_IMAGE"] == f"gc-agent:{head()[:12]}"
    assert (folder / "env").stat().st_mode & 0o077 == 0
    argv = deploy.compose_command(lab, "sim-gc", command)
    files = [argv[i + 1] for i, a in enumerate(argv) if a == "--file"]
    assert files == [str(folder / "deployment/compose.yaml"), str(folder / "deployment/tiled/compose.yaml"),
                     str(folder / "packages/gc-sim/compose.yaml")]
    assert argv[argv.index("--env-file") + 1] == str(folder / "env")


def test_a_pinned_setup_runs_its_commit_and_the_page_the_checkouts(lab, docker):
    _, calls = docker
    older = git(images.REPO, "rev-parse", "HEAD~1")
    pin(lab, "sim-gc", older[:12])
    git(lab.settings_repo, "commit", "-qam", "pinned")
    deploy.up("sim-gc", dev=False)
    env = (lab.data("sim-gc") / "compose" / "env").read_text()
    assert f"GC_AGENT_IMAGE=gc-agent:{older[:12]}" in env
    page = (lab.data_dir / "lab" / "compose.yaml").read_text()
    assert f"image: gc-agent:{head()[:12]}" in page


def test_up_without_a_setup_starts_every_setup_then_the_page_once(lab, docker):
    _, calls = docker
    deploy.up(None, dev=False)
    assert compose_calls(calls, "up", "-d", "--remove-orphans") == \
        ["gc-agent-bran", "gc-agent-sim-gc", "gc-agent-lab"]


def test_the_page_lists_only_the_started_setups(lab, docker):
    deploy.up("sim-gc", dev=False)
    page = (lab.data_dir / "lab" / "compose.yaml").read_text()
    assert "gc-agent-sim-gc_lab_net" in page and "gc-agent-bran_lab_net" not in page


def test_a_failed_compose_up_is_an_error_and_records_nothing(lab, docker, monkeypatch):
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "--remove-orphans")
    with pytest.raises(DeployError, match="docker compose up -d --remove-orphans for sim-gc failed"):
        deploy.up("sim-gc", dev=False)
    assert deploy.deployed(lab, "sim-gc") is None


def test_the_pages_caddyfile_is_the_commits_and_a_new_one_recreates_caddy(lab, docker, tmp_path):
    import yaml

    committed = (images.REPO / "deployment" / "caddy" / "Caddyfile").read_text()

    def caddy():
        return yaml.safe_load((lab.data_dir / "lab" / "compose.yaml").read_text())["services"]["caddy"]

    source = images.REPO / "deployment" / "caddy" / "Caddyfile"
    try:
        source.write_text(committed + "# not committed\n")
        deploy.up("sim-gc", dev=False)
        first = caddy()
        [bound] = [v["source"] for v in first["volumes"] if v["target"] == "/etc/caddy/Caddyfile"]
        assert bound == str(lab.data_dir / "lab" / "Caddyfile")
        assert (lab.data_dir / "lab" / "Caddyfile").read_text() == committed
        deploy.up("sim-gc", dev=False)
        assert caddy() == first                       # the same file: compose leaves Caddy running
        deploy.up("sim-gc", dev=True)
        assert (lab.data_dir / "lab" / "Caddyfile").read_text().endswith("# not committed\n")
        assert caddy()["labels"] != first["labels"]   # compose recreates what changed
    finally:
        source.write_text(committed)


# ---- down -----------------------------------------------------------------------------------

def test_down_lets_the_page_go_first_and_never_removes_volumes(lab, docker):
    _, calls = docker
    deploy.up(None, dev=False)
    before = len(calls())
    deploy.down("sim-gc")
    after = calls()[before:]
    projects = [c[c.index("--project-name") + 1] for c in after if c[0] == "compose"]
    assert projects == ["gc-agent-lab", "gc-agent-sim-gc"]             # the page first
    assert after[-1][-1] == "down" and not any("-v" in c or "--volumes" in c for c in after)
    assert deploy.deployed(lab, "sim-gc") is None and deploy.deployed(lab, "bran")
    assert "gc-agent-sim-gc_lab_net" not in (lab.data_dir / "lab" / "compose.yaml").read_text()


def test_down_stops_a_setup_though_anothers_files_are_broken(lab, docker):
    _, calls = docker
    deploy.up(None, dev=False)
    before = len(calls())
    (lab.setup_dir("bran") / "setup.yaml").write_text("no: setup\n")
    with pytest.raises(DeployError, match=r"sim-gc: stopped\nthe web interface .*bran"):
        deploy.down("sim-gc")
    assert [c[c.index("--project-name") + 1] for c in calls()[before:] if c[-1] == "down"] == ["gc-agent-sim-gc"]
    assert deploy.deployed(lab, "sim-gc") is None and deploy.deployed(lab, "bran")


def test_a_setup_that_did_not_stop_still_counts_as_started_and_the_others_stop(lab, docker, monkeypatch):
    _, calls = docker
    deploy.up(None, dev=False)
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "gc-agent-bran")
    with pytest.raises(DeployError, match="docker compose down for bran failed"):
        deploy.down(None)
    assert deploy.deployed_setups(lab) == ["bran"]
    assert "gc-agent-sim-gc" in compose_calls(calls, "down")


def test_down_without_a_setup_stops_the_page_then_every_setup(lab, docker):
    _, calls = docker
    deploy.up(None, dev=False)
    before = len(calls())
    deploy.down(None)
    downs = [c[c.index("--project-name") + 1] for c in calls()[before:] if c[-1] == "down"]
    assert downs == ["gc-agent-lab", "gc-agent-bran", "gc-agent-sim-gc"]
    assert deploy.deployed_setups(lab) == []


def test_a_setup_never_started_has_no_project(lab, docker):
    with pytest.raises(DeployError, match="sim-gc was never started: gc-agent up sim-gc"):
        deploy.compose_command(lab, "sim-gc", ["docker"])


# ---- status, logs, chat, compose -------------------------------------------------------------

def test_status_on_the_host_says_what_runs_and_what_changed_since(lab, docker):
    deploy.up("sim-gc", dev=False)
    st = deploy.status("sim-gc")
    assert st["deployed"]["code"] == head() and st["code_changed"] is False
    assert st["containers"] == [{"service": "runner", "state": "running", "health": "healthy"}]
    assert st["settings_changed"] == []
    limits = lab.setup_dir("sim-gc") / "limits.json"
    limits.write_text(limits.read_text() + "\n")
    assert deploy.status("sim-gc")["settings_changed"] == ["setups/sim-gc/limits.json"]
    git(lab.settings_repo, "commit", "-qam", "limits")
    assert deploy.status("sim-gc")["settings_changed"] == ["setups/sim-gc/limits.json"]


def test_status_of_a_setup_whose_files_no_longer_load(lab, docker):
    deploy.up("sim-gc", dev=False)
    (lab.setup_dir("sim-gc") / "setup.yaml").write_text("name: [sim-gc\n")
    st = deploy.status("sim-gc")
    assert st["containers"] and st["code_changed"] is True


def test_status_shows_the_fresh_starts_check(lab, docker):
    lab.about_file("sim-gc").parent.mkdir(parents=True, exist_ok=True)
    lab.about_file("sim-gc").write_text(json.dumps({"check": {"ok": False, "failed": ["x"]}}))
    assert deploy.status("sim-gc")["fresh_start"] == {"ok": False, "failed": ["x"]}


def test_status_in_a_container_asks_neither_docker_nor_git(lab, docker, monkeypatch, capsys):
    _, calls = docker
    deploy.up("sim-gc", dev=False)
    before = len(calls())
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", head())
    monkeypatch.setattr(deploy, "_git", lambda *a: pytest.fail("git was asked"))
    assert gc_agent.main(["status", "sim-gc"]) == 1                  # no runner holds the lock
    assert "deployed" not in json.loads(capsys.readouterr().out)
    assert len(calls()) == before


def test_logs_chat_and_compose_replace_this_process_with_docker_compose(lab, docker, monkeypatch):
    command, _ = docker
    deploy.up("sim-gc", dev=False)
    execs = []
    monkeypatch.setattr(deploy.os, "execvp", lambda file, argv: execs.append(argv))
    for argv in (["logs", "sim-gc", "runner", "-f"], ["chat", "sim-gc", "--by", "Anna"],
                 ["compose", "lab", "ps"]):
        with pytest.raises(SystemExit):      # execvp is faked, so the command goes on and stops
            gc_agent.deployment(gc_agent.build_parser().parse_args(argv))
    base = deploy.compose_command(lab, "sim-gc", command)
    assert execs[0] == [*base, "logs", "--tail", "200", "--follow", "runner"]
    assert execs[1] == [*base, "exec", "agent", "pi-bridge", "chat", "--by", "Anna"]
    assert execs[2] == [*deploy.compose_command(lab, "lab", command), "ps"]


def test_two_setups_are_two_projects_with_their_own_folders(lab, docker):
    command, _ = docker
    deploy.up(None, dev=False)
    envs = {}
    for setup in ("sim-gc", "bran"):
        argv = deploy.compose_command(lab, setup, command)
        assert argv[argv.index("--project-name") + 1] == f"gc-agent-{setup}"
        envs[setup] = dict(line.split("=", 1) for line in
                           (lab.data(setup) / "compose" / "env").read_text().splitlines())
    for key in ("LAB_AGENT_GATE_STATE_DIR", "LAB_AGENT_GATE_SCRATCH_DIR",
                "LAB_AGENT_GATE_EXCHANGE_DIR", "LAB_AGENT_GATE_INSTRUMENT"):
        assert envs["sim-gc"][key] != envs["bran"][key]
    # the same models for every setup, as JSON that survives the env file
    assert envs["sim-gc"]["LAB_AGENT_GATE_MODELS"] == envs["bran"]["LAB_AGENT_GATE_MODELS"]
    assert json.loads(envs["bran"]["LLM_PROXY_MODELS"])["models"]["m"]["id"] == "vendor/m-1"
