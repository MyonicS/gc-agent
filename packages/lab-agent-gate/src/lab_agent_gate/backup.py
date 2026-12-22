"""`gc-agent backup <setup> [--with-secrets] [--to <folder>]`: one setup's data
and the lab's settings in one file.

**What it does.** Refused while a plan runs. A running setup is stopped
whole (the gateway, the runner and the agent write ``data/<setup>/`` too,
so stopping only Tiled would not give a consistent copy), packed, and
started again from the same project `up` wrote, so it runs the same code
and settings as before, and pi comes back on the same chat. It is started
again even when packing fails. A setup that wasn't running stays stopped.

**The file**, ``backups/<setup>-<date>-<time>.tar.zst`` (owner-only: it
holds Tiled's server secrets and the campaigns), with
``<the same name>.sha256`` beside it in ``sha256sum``'s format:
  data/<setup>/      the setup's whole data folder: Tiled's storage, state, scratch, ...
  settings.bundle    a git bundle of the settings' repository (settings/) (every commit;
                     uncommitted settings are named in BACKUP.json, not packed)
  secrets/           with --with-secrets only
  BACKUP.json        what is inside, when, by whom, the settings commit, the code

``--to <folder>`` copies both files there and checks the checksum there.
Not in it: the GC's methods.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from . import deploy, gc_agent, images, settings
from ._files import write_json
from .lab import Lab

LEVEL = 10      # zstd: a good deal smaller than the default 3, still quick on a few GB


class BackupError(Exception):
    pass


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def refusals(here: Lab, setup: str, to: Path | None) -> list[str]:
    """Why the backup must not start now; empty if it may. Asked before
    anything is stopped."""
    out = []
    if not here.data(setup).is_dir():
        out.append(f"{setup} has no data folder ({here.data(setup)}): nothing to back up")
    elif deploy.running_plan(setup):
        out.append(f"{setup}: a plan is running: the backup stops the setup, which aborts the "
                   f"run; wait for it to end")
    if to is not None and not to.is_dir():
        out.append(f"--to {to}: not a folder (is the stick mounted?)")
    return out


def _owner_only(path: Path) -> None:
    path.chmod(0o600)


def pack(here: Lab, setup: str, target: Path, about: dict, with_secrets: bool) -> None:
    """The archive, written to ``<target>.partial`` and renamed when whole."""
    import zstandard

    partial = target.with_name(target.name + ".partial")
    bundle = target.with_name(target.name + ".bundle")
    try:
        r = subprocess.run(["git", "-C", str(here.settings_repo), "bundle", "create", "--quiet",
                            str(bundle), "--all"], capture_output=True, text=True)
        if r.returncode != 0:
            raise BackupError(f"git bundle of {here.settings_repo} failed: {r.stderr.strip()}")
        about_file = target.with_name(target.name + ".about")
        about_file.write_text(json.dumps(about, indent=2) + "\n")
        partial.touch(mode=0o600)
        with open(partial, "wb") as f, \
                zstandard.ZstdCompressor(level=LEVEL, threads=-1).stream_writer(f) as z, \
                tarfile.open(fileobj=z, mode="w|") as tar:
            tar.add(about_file, arcname="BACKUP.json")
            tar.add(bundle, arcname="settings.bundle")
            tar.add(here.data(setup), arcname=f"data/{setup}")
            if with_secrets:
                tar.add(here.secrets_dir, arcname="secrets")
        partial.rename(target)
    finally:
        for leftover in (partial, bundle, target.with_name(target.name + ".about")):
            leftover.unlink(missing_ok=True)


def restart(here: Lab, setup: str, record: dict, docker: list[str]) -> None:
    """The setup again, from the project `up` wrote: the same code, the same
    settings; then the page takes it back."""
    deploy._compose(here, setup, docker, "up", "-d")
    write_json(deploy.deployed_file(here, setup), record)
    deploy.update_lab(here, images.checkout_code(dev=deploy._page_is_dev(here)), docker)


def copy_to(files: list[Path], folder: Path) -> list[Path]:
    """Both files into ``folder``, owner-only; the checksum checked there."""
    copies = []
    for f in files:
        copy = folder / f.name
        shutil.copyfile(f, copy)
        _owner_only(copy)
        copies.append(copy)
    want = files[1].read_text().split()[0]
    if sha256_of(copies[0]) != want:
        raise BackupError(f"the copy in {folder} doesn't match its checksum: copy it again")
    return copies


def backup(setup: str, with_secrets: bool = False, to: Path | None = None,
           docker: list[str] | None = None, say: Callable[[str], None] = print) -> list[str]:
    here = gc_agent.lab()
    problems = refusals(here, setup, to)
    if problems:
        raise BackupError("\n".join(problems))
    commit = deploy.settings_commit(here)
    record = deploy.deployed(here, setup)
    now = datetime.now()
    about = {"setup": setup, "at": now.astimezone().isoformat(timespec="seconds"),
             "by": getpass.getuser(), "settings": commit,
             "uncommitted_settings": deploy.uncommitted_settings(here, setup),
             "code": record.get("code") if record else None,
             "in_effect": settings.read_in_effect(here, setup),     # the copy the containers read
             "dev": record.get("dev") if record else None,
             "running": record is not None, "with_secrets": with_secrets}
    here.backups_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    here.backups_dir.chmod(0o700)
    target = here.backups_dir / f"{setup}-{now:%Y-%m-%d-%H%M%S}.tar.zst"
    if target.exists():
        raise BackupError(f"{target} exists already")

    docker = docker or images.docker_command()
    try:
        if record:
            say(f"{setup}: stopping it for a consistent copy")
            deploy.down(setup, docker)
        say(f"{setup}: packing {here.data(setup)}")
        pack(here, setup, target, about, with_secrets)
    finally:
        if record:
            say(f"{setup}: starting it again")
            restart(here, setup, record, docker)
    checksum = target.with_name(target.name + ".sha256")
    checksum.write_text(f"{sha256_of(target)}  {target.name}\n")
    _owner_only(checksum)

    size = target.stat().st_size / 1e6
    out = [f"{target} ({size:.1f} MB), {checksum.name} beside it; owner-only"
           + (", secrets included" if with_secrets else "")]
    if about["uncommitted_settings"]:
        out.append(f"not in the settings bundle (uncommitted): "
                   f"{', '.join(about['uncommitted_settings'])}")
    if to is not None:
        copies = copy_to([target, checksum], to)
        out.append(f"copied to {copies[0].parent}; its checksum matches")
    if record:
        out.append(f"{setup}: started again, as before")
    return out
