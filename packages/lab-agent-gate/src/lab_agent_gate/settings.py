"""The settings in effect: what a setup's containers read (ADR-0023).

The containers never read the lab folder's own settings files: an edit saved
there waits for ``gc-agent up``. ``up`` puts the settings into effect
(``deploy.take_effect``, which checks ``up``'s refusals first, then calls this
module), in three steps:

1. **The copy**, ``data/<setup>/settings/<name>/``: ``lab.yaml``,
   ``models.toml`` and ``setups/<setup>/`` as the settings commit has them
   (taken from git, not the working folder), and ``copy.json``, what the copy
   is. ``<name>`` is the commit. With ``--dev`` and settings not committed,
   the working folder's files as they are, in ``dev-<hash>/``. Made once,
   never changed afterwards; folders 0755, files 0644 (the settings hold no
   secrets).
2. **``in_effect.json``** beside it: the copy, the code, dev or not, who and when.
3. **The swap**: ``current``, a relative link to the copy, replaced by a new
   link with one rename, so a reader never finds it missing.

Every reader opens ``…/settings/current/…`` (``Lab.in_effect``,
``$GC_AGENT_SETTINGS``) and keeps the copy it found for as long as it runs: a
loaded setup's paths are resolved (manifest.py), so a run uses one copy from
its start to its end. The gateway and the runner, which load at their start,
are restarted by ``up`` when the copy changed; the agent's container binds its
copy's setup folder by name and is recreated.

None of this needs Docker, so a later "apply" in the page can call the same
function.

The stamps: each run records the code and the copy it ran on (``stamps``).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from ._files import write_json
from .lab import Lab

COPY_FILE = "copy.json"          # in each copy: what it is
IN_EFFECT_FILE = "in_effect.json"
DEV_PREFIX = "dev-"


class SettingsError(Exception):
    pass


def settings_paths(setup: str) -> list[str]:
    """A setup's settings, relative to ``settings/`` (``Lab.settings_repo``)."""
    return ["lab.yaml", "models.toml", f"setups/{setup}/"]


def _git(repo: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=text)


def working_files(here: Lab, setup: str) -> list[str]:
    """The setup's settings files in the working folder, as a dev copy takes
    them: tracked ones as they are now and new ones git doesn't ignore; a
    tracked file deleted is left out."""
    out = _git(here.settings_repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
               *settings_paths(setup), text=False)
    if out.returncode != 0:
        raise SettingsError(f"git ls-files in {here.settings_repo} failed: {out.stderr.decode().strip()}")
    names = sorted(set(out.stdout.decode().split("\0")) - {""})
    return [n for n in names if (here.settings_repo / n).is_file()]


def copy_name(here: Lab, setup: str, commit: str, uncommitted: list[str]) -> str:
    """The copy's name: the settings commit, or for uncommitted settings
    (``--dev``) ``dev-`` and a hash of the commit and the files as they are."""
    if not uncommitted:
        return commit
    digest = hashlib.sha256(commit.encode() + b"\0")
    for name in working_files(here, setup):
        digest.update(name.encode() + b"\0" + (here.settings_repo / name).read_bytes() + b"\0")
    return DEV_PREFIX + digest.hexdigest()[:16]


def _readable_by_all(folder: Path) -> None:
    for path in [folder, *folder.rglob("*")]:
        if path.is_symlink():
            continue
        path.chmod(0o755 if path.is_dir() else 0o644)


def make_copy(here: Lab, setup: str, name: str, commit: str, uncommitted: list[str]) -> Path:
    """``data/<setup>/settings/<name>/``, unless it is there already: from git
    for a commit, from the working folder for a dev copy. Made in a folder of
    its own and renamed into place, so a copy is whole or absent."""
    copies = here.settings_copies(setup)
    folder = copies / name
    if folder.is_dir():
        return folder
    copies.mkdir(parents=True, exist_ok=True)
    copies.chmod(0o755)
    new = Path(tempfile.mkdtemp(dir=copies, prefix=f".{name}."))
    try:
        if name.startswith(DEV_PREFIX):
            for file in working_files(here, setup):
                (new / file).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(here.settings_repo / file, new / file)
        else:
            with tempfile.TemporaryFile() as archive:
                r = subprocess.run(["git", "-C", str(here.settings_repo), "archive", "--format=tar", commit,
                                    "--", *settings_paths(setup)],
                                   stdout=archive, stderr=subprocess.PIPE)
                if r.returncode != 0:
                    raise SettingsError(f"{setup}: the settings of commit {commit[:12]} could not be "
                                        f"read: {r.stderr.decode().strip()}")
                archive.seek(0)
                try:
                    with tarfile.open(fileobj=archive) as tar:
                        tar.extractall(new, filter="data")
                except tarfile.TarError as e:       # a link out of the copy, say
                    raise SettingsError(f"{setup}: the settings of commit {commit[:12]} "
                                        f"can't be copied: {e}") from None
        if not (new / "setups" / setup / "setup.yaml").is_file():
            raise SettingsError(f"{setup}: commit {commit[:12]} has no setups/{setup}/setup.yaml")
        write_json(new / COPY_FILE, {"settings": name, "commit": commit, "uncommitted": uncommitted})
        _readable_by_all(new)
        new.rename(folder)
    except BaseException:
        shutil.rmtree(new, ignore_errors=True)
        raise
    return folder


def swap(here: Lab, setup: str, name: str) -> None:
    """Point ``current`` at the copy ``name``: a new link renamed over the old
    one (rename is atomic), so ``current`` is never missing."""
    current = here.in_effect(setup)
    new = current.with_name(".current.new")
    new.unlink(missing_ok=True)
    os.symlink(name, new)               # relative: it resolves inside the containers too
    os.replace(new, current)


def in_effect_name(here: Lab, setup: str) -> str | None:
    """The copy ``current`` points at, or None before the first ``up``."""
    try:
        return os.readlink(here.in_effect(setup))
    except FileNotFoundError:
        return None


def read_in_effect(here: Lab, setup: str) -> dict | None:
    """``in_effect.json``, or None before the first ``up``."""
    try:
        return json.loads((here.settings_copies(setup) / IN_EFFECT_FILE).read_text())
    except FileNotFoundError:
        return None


def put_into_effect(here: Lab, setup: str, *, commit: str, uncommitted: list[str],
                    code: str, dev_context: str | None, by: str | None = None) -> dict:
    """The copy, ``in_effect.json``, the swap. The caller has checked the
    refusals and that the copy loads (``deploy.take_effect``). Returns ``in_effect.json`` and whether
    the copy in effect changed (``changed``)."""
    name = copy_name(here, setup, commit, uncommitted)
    make_copy(here, setup, name, commit, uncommitted)
    before = in_effect_name(here, setup)
    record = {"setup": setup, "settings": name, "commit": commit, "uncommitted": uncommitted,
              "code": code, "dev_context": dev_context,
              "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "by": by or getpass.getuser()}
    write_json(here.settings_copies(setup) / IN_EFFECT_FILE, record)
    swap(here, setup, name)
    return {**record, "changed": before != name}


def stamps(copy: Path | None) -> dict:
    """What a run records of the code and the settings it ran on: the image's
    code (``GC_AGENT_IMAGE_CODE``: a commit, or "dev"), the copy it loaded,
    and for a dev build or dev settings, the settings files not committed.
    None where there is none (outside the containers)."""
    code = os.environ.get("GC_AGENT_IMAGE_CODE")
    about: dict = {}
    if copy is not None:
        try:
            about = json.loads((copy / COPY_FILE).read_text())
        except (OSError, ValueError):
            about = {"settings": f"unknown ({copy.name}: no readable {COPY_FILE})"}
    out = {"gc_agent_code": code, "gc_agent_settings": about.get("settings")}
    if code == "dev" or about.get("uncommitted"):
        out["gc_agent_dev"] = {"code": code == "dev", "uncommitted_settings": about.get("uncommitted", [])}
    return out
