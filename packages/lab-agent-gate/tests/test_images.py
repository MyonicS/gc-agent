"""The images a setup runs and how they are built (lab_agent_gate/images.py).
No Docker: a fake `docker` records what it
was given."""

import json
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace

import pytest

from lab_agent_gate import images
from lab_agent_gate.images import Code, ImageError


def git(repo, *args) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """Two commits, the first tagged v1; a .gitignore."""
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@example.org")
    git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("*.log\n")
    (r / "a.txt").write_text("1\n")
    (r / "gone.txt").write_text("x\n")
    git(r, "add", ".")
    git(r, "commit", "-qm", "one")
    git(r, "tag", "v1")
    (r / "a.txt").write_text("2\n")
    git(r, "commit", "-qam", "two")
    return r


def setup(code=None, gc_server="external"):
    return SimpleNamespace(name="sim-gc", code=code, gc_server=gc_server)


def tar_files(data: bytes) -> dict[str, bytes]:
    import io
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def context(code, repo) -> dict[str, bytes]:
    with tempfile.TemporaryFile() as out:        # a real file, as images.build gives it
        images.write_context(code, out, repo)
        out.seek(0)
        return tar_files(out.read())


# ---- which code -----------------------------------------------------------------------------

def test_an_unpinned_setup_runs_head_and_a_pinned_one_its_commit(repo):
    head, v1 = git(repo, "rev-parse", "HEAD"), git(repo, "rev-parse", "v1^{commit}")
    assert images.code_for(setup(), dev=False, repo=repo) == Code(head)
    assert images.code_for(setup("v1"), dev=False, repo=repo) == Code(v1)
    assert images.code_for(setup(v1[:8]), dev=False, repo=repo) == Code(v1)
    with pytest.raises(ImageError, match="code 'v9' is not a commit"):
        images.code_for(setup("v9"), dev=False, repo=repo)


def test_a_dev_build_is_the_working_tree_and_refused_on_a_pinned_setup(repo):
    code = images.code_for(setup(), dev=True, repo=repo)
    assert code == Code(None, images.dev_context(repo)) and code.dev
    with pytest.raises(ImageError, match="pinned to v1 .* a dev build is refused"):
        images.code_for(setup("v1"), dev=True, repo=repo)


def test_the_images_are_named_by_the_commit_and_record_all_of_it():
    code = Code("0123456789abcdef" * 2 + "01234567")
    assert code.image("gc-agent") == "gc-agent:0123456789ab"
    assert code.recorded == code.commit and str(code) == "0123456789ab" and not code.dev
    dev = Code(None)
    assert (dev.image("gc-sim"), dev.recorded, str(dev), dev.dev) == ("gc-sim:dev", "dev", "dev build", True)


def test_gc_sims_image_only_for_the_simulated_gc():
    assert images.targets(setup(gc_server="gc-sim")) == ["gc-agent", "gc-sim"]
    assert images.targets(setup(gc_server="external")) == ["gc-agent"]


# ---- the build context ------------------------------------------------------------------------

def test_a_commits_context_is_that_commit_and_nothing_uncommitted(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("new\n")
    files = context(Code(git(repo, "rev-parse", "v1^{commit}")), repo)
    assert files == {".gitignore": b"*.log\n", "a.txt": b"1\n", "gone.txt": b"x\n"}


def test_a_dev_context_is_the_working_tree_without_what_git_ignores(repo):
    (repo / "a.txt").write_text("edited\n")
    (repo / "new.txt").write_text("new\n")
    (repo / "run.log").write_text("ignored\n")
    (repo / "gone.txt").unlink()                      # tracked, deleted: left out
    files = context(Code(None), repo)
    assert files == {".gitignore": b"*.log\n", "a.txt": b"edited\n", "new.txt": b"new\n"}


def test_a_dev_context_keeps_a_scripts_mode(repo):
    script = repo / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    with tempfile.TemporaryFile() as out:
        images.write_context(Code(None), out, repo)
        out.seek(0)
        with tarfile.open(fileobj=out) as tar:
            assert tar.getmember("run.sh").mode & 0o111


def first_entry_is_whole(head: bytes) -> bool:
    """`docker build -` takes its input for a Dockerfile unless the first
    1024 bytes hold one whole tar entry (a dev
    build was refused with "ambiguous Dockerfile source"). A per-file pax or
    GNU header ('x', 'L', 'K') puts the entry itself past them; a global pax
    header ('g'), as git archive starts with, is an entry of its own."""
    kind = head[156:157]
    size = int(head[124:136].strip(b"\0 ") or b"0", 8)
    return kind in (b"0", b"\0", b"5", b"g") and 512 + -(-size // 512) * 512 <= 1024


@pytest.mark.parametrize("dev", [False, True])
def test_docker_takes_either_context_for_a_tar(repo, dev):
    code = Code(None) if dev else Code(git(repo, "rev-parse", "HEAD"))
    with tempfile.TemporaryFile() as out:
        images.write_context(code, out, repo)
        out.seek(0)
        assert first_entry_is_whole(out.read(1024))


# ---- docker ---------------------------------------------------------------------------------

FAKE_DOCKER = r"""
import io, json, os, sys, tarfile
args = sys.argv[1:]
record = {"args": args}
if args[0] == "build":
    with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read())) as tar:
        record["context"] = sorted(m.name for m in tar.getmembers())
with open(os.environ["FAKE_DOCKER_LOG"], "a") as f:
    f.write(json.dumps(record) + "\n")
fail = os.environ.get("FAKE_DOCKER_FAIL", "")
sys.exit(1 if fail and fail in args else 0)
"""


@pytest.fixture
def docker(tmp_path, monkeypatch):
    script = tmp_path / "docker.py"
    script.write_text(FAKE_DOCKER)
    log = tmp_path / "docker.jsonl"
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))
    calls = lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []  # noqa: E731
    return [sys.executable, str(script)], calls


def test_each_image_is_built_from_the_same_context_with_its_code_recorded(repo, docker):
    command, calls = docker
    code = Code(git(repo, "rev-parse", "HEAD"))
    built = images.build(code, ["gc-agent", "gc-sim"], repo=repo, docker=command)
    tag = code.commit[:12]
    assert built == [f"gc-agent:{tag}", f"gc-sim:{tag}"]
    assert [c["args"] for c in calls()] == [
        ["build", "--file", "deployment/Dockerfile", "--target", target,
         "--build-arg", f"GC_AGENT_CODE={code.commit}", "--tag", f"{target}:{tag}", "-"]
        for target in ("gc-agent", "gc-sim")]
    assert all(c["context"] == [".gitignore", "a.txt", "gone.txt"] for c in calls())


def test_a_failed_build_stops_the_rest(repo, docker, monkeypatch):
    command, calls = docker
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "gc-agent:dev")
    with pytest.raises(ImageError, match="building gc-agent:dev failed"):
        images.build(Code(None), ["gc-agent", "gc-sim"], repo=repo, docker=command)
    assert len(calls()) == 1


def test_missing_images_are_those_docker_cannot_inspect(docker, monkeypatch):
    command, calls = docker
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "gc-sim:dev")
    assert images.missing(["gc-agent:dev", "gc-sim:dev"], docker=command) == ["gc-sim:dev"]
    assert [c["args"][:2] for c in calls()] == [["image", "inspect"]] * 2


@pytest.mark.parametrize("groups, expected", [([4, 990], ["docker"]), ([4], ["sudo", "docker"])])
def test_docker_through_sudo_unless_in_the_docker_group(monkeypatch, groups, expected):
    monkeypatch.setattr(images.grp, "getgrnam", lambda name: SimpleNamespace(gr_gid=990))
    monkeypatch.setattr(images.os, "getgroups", lambda: groups)
    assert images.docker_command() == expected


def test_no_docker_group_means_sudo(monkeypatch):
    def none(name):
        raise KeyError(name)
    monkeypatch.setattr(images.grp, "getgrnam", none)
    assert images.docker_command() == ["sudo", "docker"]


def test_a_dev_builds_context_hash_changes_with_its_files_and_only_then(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "a.py").write_text("x = 1\n")
    first = images.dev_context(repo)
    assert images.dev_context(repo) == first
    (repo / "a.py").touch()                                  # a new time, the same content
    assert images.dev_context(repo) == first
    (repo / "a.py").write_text("x = 2\n")
    assert images.dev_context(repo) != first


def test_a_dev_build_carries_its_context_hash_as_a_label():
    argv = images.build_command(["docker"], Code(None, "abc123"), "gc-agent")
    assert argv[argv.index("--label") + 1] == f"{images.DEV_LABEL}=abc123"
    assert "--label" not in images.build_command(["docker"], Code("0" * 40), "gc-agent")
