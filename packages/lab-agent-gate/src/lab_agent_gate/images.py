"""The images a setup runs, and how they are built (deployment/Dockerfile).

**Which code.** A setup runs one commit: its ``code:`` in setup.yaml (a tag
or commit), or else the checkout's HEAD when it is started. The build
context is ``git archive`` of that commit, so nothing uncommitted gets in
and no second checkout is needed to run a pinned setup. A **dev build**
(``--dev``) is the working tree as it is instead: the tracked files with
their edits, plus new files git doesn't ignore. It is refused on a pinned
setup, and marked "dev" everywhere.

**The images.** ``gc-agent:<commit's first 12>`` for every service, and
``gc-sim:<the same>`` (the same plus gc-sim) for a setup whose GC server is
the simulator; ``:dev`` for a dev build. Each records its full commit, or
"dev" (``GC_AGENT_IMAGE_CODE``). A dev image also carries a label with a
hash of the files it was built from (``DEV_LABEL``), so `up --dev` builds it
again only when they changed.

Docker is called as ``docker`` by a member of the docker group, otherwise as
``sudo docker``; nothing else runs as root.
"""

from __future__ import annotations

import grp
import hashlib
import os
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .manifest import Setup

REPO = Path(__file__).resolve().parents[4]    # the checkout this code runs from (read at each call)
DOCKERFILE = "deployment/Dockerfile"          # its path inside the build context
SHORT = 12                                    # the commit's first characters, in a tag
DEV = "dev"
DEV_LABEL = "gc-agent.dev-context"           # a dev image's label: the hash of its files (dev_context)


class ImageError(Exception):
    pass


@dataclass(frozen=True)
class Code:
    """The code a setup runs: one commit (its full hash), or None for a dev
    build, with ``context``, the hash of the working tree's files it takes."""
    commit: str | None
    context: str | None = None

    @property
    def dev(self) -> bool:
        return self.commit is None

    @property
    def recorded(self) -> str:
        """What the image records, and what `up` starts the setup for."""
        return self.commit or DEV

    @property
    def tag(self) -> str:
        return self.commit[:SHORT] if self.commit else DEV

    def image(self, target: str) -> str:
        return f"{target}:{self.tag}"

    def __str__(self) -> str:
        return "dev build" if self.dev else self.commit[:SHORT]


def _git(repo: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def code_for(setup: Setup, *, dev: bool, repo: Path | None = None) -> Code:
    """The code ``setup`` runs: its ``code:``, else HEAD; with ``dev``, the working tree."""
    repo = repo or REPO
    if dev:
        if setup.code:
            raise ImageError(f"{setup.name} is pinned to {setup.code} (code: in setup.yaml), "
                             f"so a dev build is refused: remove code: to run the working tree")
        return Code(None, dev_context(repo))
    ref = setup.code or "HEAD"
    commit = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if commit is None:
        raise ImageError(f"{setup.name}: code {ref!r} is not a commit in {repo}")
    return Code(commit)


def checkout_code(dev: bool, repo: Path | None = None) -> Code:
    """The checkout's own code: HEAD, or the working tree. The lab page runs it."""
    repo = repo or REPO
    if dev:
        return Code(None, dev_context(repo))
    commit = _git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if commit is None:
        raise ImageError(f"{repo} has no commit")
    return Code(commit)


def file_of(code: Code, name: str) -> bytes:
    """A file of the checkout as ``code`` has it: in its commit, or in the working tree."""
    if code.dev:
        return (REPO / name).read_bytes()
    r = subprocess.run(["git", "-C", str(REPO), "show", f"{code.commit}:{name}"], capture_output=True)
    if r.returncode != 0:
        raise ImageError(f"{name} of {code} could not be read: {r.stderr.decode().strip()}")
    return r.stdout


def targets(setup: Setup) -> list[str]:
    """The images ``setup`` needs: gc-sim's only for the simulated GC."""
    return ["gc-agent", "gc-sim"] if setup.gc_server == "gc-sim" else ["gc-agent"]


def docker_command() -> list[str]:
    """``docker`` for a member of the docker group, ``sudo docker`` otherwise."""
    try:
        docker_gid = grp.getgrnam("docker").gr_gid
    except KeyError:
        return ["sudo", "docker"]
    return ["docker"] if docker_gid in os.getgroups() else ["sudo", "docker"]


def dev_files(repo: Path | None = None) -> list[str]:
    """A dev build's files: tracked ones (as they are now) and new ones git doesn't
    ignore; a tracked file deleted in the working tree is left out."""
    repo = repo or REPO
    out = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others",
                          "--exclude-standard"], capture_output=True, check=True).stdout
    names = sorted(set(out.decode().split("\0")) - {""})
    return [n for n in names if (repo / n).is_file() or (repo / n).is_symlink()]


def dev_context(repo: Path | None = None) -> str:
    """A hash of a dev build's files, their names and contents (a link's
    target): the same while nothing in the working tree changed."""
    repo = repo or REPO
    digest = hashlib.sha256()
    for name in dev_files(repo):
        path = repo / name
        content = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        digest.update(name.encode() + b"\0" + content + b"\0")
    return digest.hexdigest()[:16]


def write_context(code: Code, out: BinaryIO, repo: Path | None = None) -> None:
    """The build context, as a tar: ``git archive`` of the commit, or the dev files."""
    repo = repo or REPO
    if code.commit:
        subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", code.commit],
                       stdout=out, check=True)
        return
    # A global pax header first, as git archive's: `docker build -` reads its
    # input as a Dockerfile unless the first 1024 bytes hold a whole tar entry,
    # and a file's own pax header (its sub-second time) would put the entry past them.
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT,
                      pax_headers={"comment": "gc-agent dev build"}) as tar:
        for name in dev_files(repo):
            tar.add(repo / name, arcname=name, recursive=False)


def build_command(docker: list[str], code: Code, target: str) -> list[str]:
    label = ["--label", f"{DEV_LABEL}={code.context}"] if code.context else []
    return [*docker, "build", "--file", DOCKERFILE, "--target", target,
            "--build-arg", f"GC_AGENT_CODE={code.recorded}", *label, "--tag", code.image(target), "-"]


def build(code: Code, names: list[str], *, repo: Path | None = None,
          docker: list[str] | None = None) -> list[str]:
    """Build each of ``names`` (targets) from ``code``; the images built.
    Docker's output goes to the terminal. A failed build stops the rest."""
    docker = docker or docker_command()
    with tempfile.TemporaryFile() as context:
        write_context(code, context, repo)
        built = []
        for target in names:
            context.seek(0)
            if subprocess.run(build_command(docker, code, target), stdin=context).returncode != 0:
                raise ImageError(f"building {code.image(target)} failed (Docker's output above)")
            built.append(code.image(target))
    return built


def missing(images: list[str], *, docker: list[str] | None = None) -> list[str]:
    """Those of ``images`` Docker doesn't have."""
    docker = docker or docker_command()
    return [image for image in images
            if subprocess.run([*docker, "image", "inspect", image], capture_output=True).returncode != 0]


def image_context(image: str, *, docker: list[str] | None = None) -> str | None:
    """A dev image's ``DEV_LABEL``; None if Docker hasn't the image or it has no label."""
    docker = docker or docker_command()
    r = subprocess.run([*docker, "image", "inspect", "--format",
                        f'{{{{ index .Config.Labels "{DEV_LABEL}" }}}}', image],
                       capture_output=True, text=True)
    value = r.stdout.strip()
    return value if r.returncode == 0 and value and value != "<no value>" else None
