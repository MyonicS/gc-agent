"""`gc-agent backup` (lab_agent_gate/backup.py).
The refusals first, with nothing stopped; then what the file holds, who may
read it, and that a running setup comes back as it was. No Docker: test_deploy's
fake `docker`."""

import hashlib
import io
import json
import subprocess
import tarfile

import pytest
import zstandard

from lab_agent_gate import backup, deploy, gc_agent
from lab_agent_gate.backup import BackupError

from test_deploy import checkout, docker, git, hold_a_running_plan, lab  # noqa: F401 -- fixtures


def contents(path) -> dict[str, bytes]:
    """Every file in a .tar.zst: its name and bytes."""
    raw = zstandard.ZstdDecompressor().stream_reader(open(path, "rb")).read()
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def lived_in(here):
    data = here.data("sim-gc")
    for rel, text in {"tiled/server.env": "TILED_ADMIN_PASSWORD=x\n",
                      "state/journal/c.jsonl": "{}\n",
                      "scratch/campaigns/c/report.md": "the front\n"}.items():
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text(text)


@pytest.fixture
def running(lab, docker):
    deploy.up("sim-gc", dev=False)
    lived_in(lab)
    return lab


def quiet(*a, **k):
    pass


def compose_verbs(calls, n=0):
    """Each compose call since the ``n``-th: (project, the verb and its flags)."""
    out = []
    for c in calls()[n:]:
        if c[0] == "compose":
            project = c[c.index("--project-name") + 1]
            rest = c[c.index("--env-file") + 2:] if "--env-file" in c else c[c.index("--file") + 2:]
            out.append((project, rest))
    return out


# ---- refused, with nothing stopped (safety code) ----------------------------------------------

def test_a_running_plan_is_refused(running, docker):
    _, calls = docker
    n = len(calls())
    lock = hold_a_running_plan(running, "sim-gc")
    try:
        with pytest.raises(BackupError, match="a plan is running"):
            backup.backup("sim-gc", say=quiet)
    finally:
        lock.release()
    assert len(calls()) == n and not running.backups_dir.exists()


def test_a_setup_without_data_is_refused(lab, docker):
    with pytest.raises(BackupError, match="nothing to back up"):
        backup.backup("sim-gc", say=quiet)


def test_a_to_folder_that_isnt_there_is_refused_before_stopping(running, docker, tmp_path):
    _, calls = docker
    n = len(calls())
    with pytest.raises(BackupError, match="not a folder"):
        backup.backup("sim-gc", to=tmp_path / "usb", say=quiet)
    assert len(calls()) == n


# ---- the backup -----------------------------------------------------------------------------

def test_a_running_setup_is_stopped_packed_and_started_again_as_before(running, docker):
    _, calls = docker
    record = deploy.deployed(running, "sim-gc")
    n = len(calls())
    out = backup.backup("sim-gc", say=quiet)
    assert compose_verbs(calls, n) == [
        ("gc-agent-lab", ["down"]),                    # the page lets go (the only setup)
        ("gc-agent-sim-gc", ["down"]),               # never -v
        ("gc-agent-sim-gc", ["up", "-d"]),           # the same project as before
        ("gc-agent-lab", ["up", "-d", "--remove-orphans"])]
    assert deploy.deployed(running, "sim-gc") == record
    assert out[-1] == "sim-gc: started again, as before"


def test_the_file_holds_the_data_the_settings_and_what_is_inside(running, docker, tmp_path):
    backup.backup("sim-gc", say=quiet)
    [archive] = running.backups_dir.glob("sim-gc-*.tar.zst")
    files = contents(archive)
    assert files["data/sim-gc/scratch/campaigns/c/report.md"] == b"the front\n"
    assert files["data/sim-gc/tiled/server.env"] == b"TILED_ADMIN_PASSWORD=x\n"
    assert not any(name.startswith("secrets/") for name in files)
    about = json.loads(files["BACKUP.json"])
    assert about["setup"] == "sim-gc" and about["running"] is True and about["with_secrets"] is False
    assert about["settings"] == git(running.settings_repo, "rev-parse", "HEAD")
    assert about["code"] == deploy.deployed(running, "sim-gc")["code"]
    assert about["in_effect"]["settings"] == deploy.deployed(running, "sim-gc")["in_effect"]
    # the settings bundle clones into the lab's history
    bundle = tmp_path / "settings.bundle"
    bundle.write_bytes(files["settings.bundle"])
    subprocess.run(["git", "clone", "-q", str(bundle), str(tmp_path / "back")], check=True)
    assert git(tmp_path / "back", "rev-parse", "HEAD") == about["settings"]
    assert (tmp_path / "back" / "setups" / "sim-gc" / "setup.yaml").is_file()


def test_the_file_and_its_checksum_are_owner_only_and_the_checksum_is_sha256sums(running, docker):
    backup.backup("sim-gc", say=quiet)
    [archive] = running.backups_dir.glob("*.tar.zst")
    checksum = archive.with_name(archive.name + ".sha256")
    assert oct(running.backups_dir.stat().st_mode & 0o777) == "0o700"
    assert oct(archive.stat().st_mode & 0o777) == "0o600"
    assert oct(checksum.stat().st_mode & 0o777) == "0o600"
    assert checksum.read_text() == f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n"
    r = subprocess.run(["sha256sum", "--check", checksum.name], cwd=running.backups_dir,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(p.name for p in running.backups_dir.iterdir()) == [archive.name, checksum.name]


def test_with_secrets_adds_the_secrets(running, docker):
    backup.backup("sim-gc", with_secrets=True, say=quiet)
    [archive] = running.backups_dir.glob("*.tar.zst")
    files = contents(archive)
    assert files["secrets/llm/b"] == b"fake-key\n"
    assert json.loads(files["BACKUP.json"])["with_secrets"] is True


def test_to_copies_both_files_and_checks_the_copy(running, docker, tmp_path):
    usb = tmp_path / "usb"
    usb.mkdir()
    out = backup.backup("sim-gc", to=usb, say=quiet)
    [archive] = running.backups_dir.glob("*.tar.zst")
    assert (usb / archive.name).read_bytes() == archive.read_bytes()
    assert (usb / f"{archive.name}.sha256").is_file()
    assert oct((usb / archive.name).stat().st_mode & 0o777) == "0o600"
    assert f"copied to {usb}; its checksum matches" in out


def test_a_copy_that_doesnt_match_is_an_error(running, docker, tmp_path, monkeypatch):
    usb = tmp_path / "usb"
    usb.mkdir()
    real = backup.sha256_of
    monkeypatch.setattr(backup, "sha256_of", lambda p: "0" * 64 if p.parent == usb else real(p))
    with pytest.raises(BackupError, match="doesn't match its checksum"):
        backup.backup("sim-gc", to=usb, say=quiet)


def test_a_failed_pack_still_starts_the_setup_again(running, docker, monkeypatch):
    _, calls = docker
    record = deploy.deployed(running, "sim-gc")

    def broken(*a, **k):
        raise OSError("No space left on device")
    monkeypatch.setattr(backup, "pack", broken)
    n = len(calls())
    with pytest.raises(OSError, match="No space"):
        backup.backup("sim-gc", say=quiet)
    assert ("gc-agent-sim-gc", ["up", "-d"]) in compose_verbs(calls, n)
    assert deploy.deployed(running, "sim-gc") == record
    assert list(running.backups_dir.iterdir()) == []          # no half file left


def test_a_failed_stop_still_starts_the_setup_again(running, docker, monkeypatch):
    """`down` takes deployed.json away first: without the restart the setup
    would run on, unknown to the page and to export."""
    record = deploy.deployed(running, "sim-gc")
    down = deploy.down

    def half(setup, docker):
        deploy.deployed_file(running, setup).unlink()
        raise deploy.DeployError("another setup's file is broken")
    monkeypatch.setattr(deploy, "down", half)
    with pytest.raises(deploy.DeployError, match="another setup"):
        backup.backup("sim-gc", say=quiet)
    monkeypatch.setattr(deploy, "down", down)
    assert deploy.deployed(running, "sim-gc") == record


def test_a_stopped_setup_is_packed_and_stays_stopped(lab, docker):
    _, calls = docker
    lived_in(lab)
    out = backup.backup("sim-gc", say=quiet)
    assert calls() == [] and len(out) == 1
    [archive] = lab.backups_dir.glob("*.tar.zst")
    assert json.loads(contents(archive)["BACKUP.json"])["running"] is False


def test_uncommitted_settings_are_named(running, docker):
    path = running.setup_dir("sim-gc") / "limits.json"
    path.write_text(path.read_text() + "\n")
    out = backup.backup("sim-gc", say=quiet)
    assert "not in the settings bundle (uncommitted): setups/sim-gc/limits.json" in out


def test_the_command(running, docker, capsys):
    assert gc_agent.main(["backup", "sim-gc"]) == 0
    assert "owner-only" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="gc-agent backup: --to /nonexistent-usb: not a folder"):
        gc_agent.main(["backup", "sim-gc", "--to", "/nonexistent-usb"])
