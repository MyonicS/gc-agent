"""The lab's settings, as the page shows them.

The page reads two things, both bound read only (lab_agent_gate.gc_agent.compose_lab):

- **the settings folder** (``settings/``: ``lab.yaml``, ``models.toml``,
  ``setups/``), the files as people edit them, its ``.git`` covered;
- **each setup's copies** (``data/<setup>/settings/``): ``current``, the
  link to the copy in effect, and ``in_effect.json`` (lab_agent_gate.settings).

From them, for each file: its text (or, for an image, that it is one), and
whether it is **changed since `up`**: ``unchanged``, ``changed``, ``new``
(only in the settings folder) or ``deleted`` (only in the copy in effect).
``lab.yaml`` and ``models.toml`` are compared with every setup's copy.

**The verdict** runs the same strict loaders as `up` on the settings
folder's files (lab.py, llm_config.py, manifest.py), all but the check that
each backend has its key file: the page has no keys, and `gc-agent doctor`
checks them.

Every file is opened through files.py, one component at a time and never
through a link, as the agent's files are.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
from pathlib import Path

from lab_agent_gate import llm_config
from lab_agent_gate.lab import load_lab_settings
from lab_agent_gate.manifest import load_setup

from . import files
from .files import FileRefused
from .settings import Settings, Setup
from .watch import read_json

LAB_FILES = ("lab.yaml", "models.toml")
UNCHANGED, CHANGED, NEW, DELETED = "unchanged", "changed", "new", "deleted"
# A copy's name, as lab_agent_gate.settings makes it: a commit, or dev- and a hash.
COPY_NAME = re.compile(r"[0-9a-f]{40}|dev-[0-9a-f]{16}")
NOT_CHECKED = "each backend's key file: gc-agent doctor checks it"


def copy_in_effect(setup: Setup) -> Path | None:
    """The copy ``current`` points at, or None before the first `up` (or a
    link that isn't a copy's name)."""
    if setup.settings_copies is None:
        return None
    try:
        name = os.readlink(setup.settings_copies / "current")
    except OSError:
        return None
    return setup.settings_copies / name if COPY_NAME.fullmatch(name) else None


def in_effect(setup: Setup) -> dict | None:
    """``in_effect.json``: which copy, the code, who and when."""
    if setup.settings_copies is None:
        return None
    return read_json(setup.settings_copies / "in_effect.json")


def fresh_start(setup: Setup) -> dict | None:
    """The period's record (``state/ABOUT.json``), or None."""
    return read_json(setup.state_dir / "ABOUT.json")


def read(root: Path | None, path: str) -> bytes | None:
    """A file's bytes, or None where it isn't (``root`` None: no copy yet)."""
    if root is None:
        return None
    try:
        return files.read_file(root, files.parts_of(path))
    except FileRefused as e:
        if e.reason == files.NOT_FOUND:
            return None
        raise


def status_of(now: bytes | None, effect: bytes | None) -> str:
    if now is None:
        return DELETED
    if effect is None:
        return NEW
    return UNCHANGED if now == effect else CHANGED


def _files_under(root: Path | None, folder: str) -> dict[str, str]:
    """Every file under ``folder`` (relative to ``root``), with its kind; a
    link is listed as one, never followed."""
    if root is None:
        return {}
    try:
        entries = files.listing(root, files.parts_of(folder))
    except FileRefused:
        return {}
    return {f"{folder}/{e.path}": e.kind for e in entries if e.kind != "folder"}


def setup_paths(settings: Settings, setup: Setup) -> list[str]:
    """The setup's files, in the settings folder or in the copy in effect."""
    folder = f"setups/{setup.name}"
    return sorted(set(_files_under(settings.settings_dir, folder))
                  | set(_files_under(copy_in_effect(setup), folder)))


def entry(settings: Settings, setup: Setup | None, path: str) -> dict:
    """One file: its kind, its status against ``setup``'s copy in effect, and
    its text where it is text (the copy's, for a file deleted since)."""
    kind = files.kind_of(path)
    out = {"path": path, "kind": kind, "status": None, "text": None, "refused": None, "hash": None}
    try:
        now = read(settings.settings_dir, path)
        effect = read(copy_in_effect(setup), path) if setup is not None else None
    except FileRefused as e:
        out["refused"] = e.reason
        return out
    if setup is not None and copy_in_effect(setup) is not None:
        out["status"] = status_of(now, effect)
    shown = now if now is not None else effect
    if now is not None:
        out["hash"] = content_hash(now)     # what a save must start from (settings_edit.py)
    if kind == "text" and shown is not None:
        out["text"] = shown.decode("utf-8", errors="replace")
    return out


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verdict(settings: Settings, setup: Setup | None = None) -> dict:
    """The loaders on the settings folder's files: ``lab.yaml``,
    ``models.toml`` and, with ``setup``, its folder. The first refusal is the
    problem, naming the file; ``not_checked`` says what is left to `doctor`."""
    if settings.settings_dir is None:
        return {"ok": False, "problem": "the page wasn't given the settings folder", "not_checked": NOT_CHECKED}
    return verdict_at(settings.settings_dir, [setup.name] if setup is not None else [])


def verdict_at(root: Path, setups: list[str]) -> dict:
    """The same loaders on the settings under ``root`` (the settings folder,
    or a copy with an unsaved edit: settings_edit.py), for ``setups``."""
    from lab_agent_gate.plans import registry

    out = {"ok": True, "problem": None, "not_checked": NOT_CHECKED}
    steps = [lambda: load_lab_settings(root / "lab.yaml"),
             lambda: llm_config.load(root / "models.toml", None, llm_config.ROLES_DIR)]
    for name in setups:
        steps.append(lambda name=name: load_setup(root / "setups" / name, registry()))
    for step in steps:
        try:
            step()
        except Exception as e:  # noqa: BLE001 -- any refusal is the verdict, never a 500
            return {**out, "ok": False, "problem": str(e) or type(e).__name__}
    return out


def lab_view(settings: Settings) -> dict:
    """The lab-wide files, each with its status against every setup's copy."""
    shown = []
    for path in LAB_FILES:
        item = entry(settings, None, path)
        item["status"] = {name: entry(settings, s, path)["status"] for name, s in settings.setups.items()}
        shown.append(item)
    return {"files": shown, "verdict": verdict(settings)}


def setup_view(settings: Settings, setup: Setup) -> dict:
    """The setup's files and the lab-wide ones, each against its copy in
    effect; the verdict; ``in_effect.json``; the fresh start's record.

    ``fingerprint`` is None if a file changed during the read: the parts may
    not belong together, and the page reads again."""
    before = fingerprint(settings, setup)
    paths = [*LAB_FILES, *setup_paths(settings, setup)]
    view = {"files": [entry(settings, setup, p) for p in paths], "verdict": verdict(settings, setup),
            "in_effect": in_effect(setup), "fresh_start": fresh_start(setup),
            "settings_dir": str(settings.settings_dir) if settings.settings_dir else None}
    return {**view, "fingerprint": before if fingerprint(settings, setup) == before else None}


def changed(settings: Settings, setup: Setup) -> list[str]:
    """The files changed since the setup's `up` (any status but unchanged);
    empty before its first `up`, when nothing is in effect to differ from."""
    if copy_in_effect(setup) is None:
        return []
    paths = [*LAB_FILES, *setup_paths(settings, setup)]
    return [p for p in paths if entry(settings, setup, p)["status"] not in (UNCHANGED, None)]


def fingerprint(settings: Settings, setup: Setup) -> str:
    """A hash of the setup's settings files as they are, and of the copy in
    effect: any save changes it, even one that leaves the changed files the
    same (a second edit to a changed file, a file broken and put back)."""
    digest = hashlib.sha256(str(copy_in_effect(setup)).encode())
    for path in [*LAB_FILES, *setup_paths(settings, setup)]:
        try:
            data = read(settings.settings_dir, path)
        except FileRefused as e:
            data = e.reason.encode()
        digest.update(path.encode() + b"\0" + (data if data is not None else b"\1absent") + b"\0")
    return digest.hexdigest()[:16]


def allowed(setup: Setup, path: str) -> bool:
    """Only the lab-wide files and the setup's own folder."""
    parts = files.parts_of(path)
    return path in LAB_FILES or (len(parts) > 2 and parts[:2] == ["setups", setup.name])


def diff(settings: Settings, setup: Setup, path: str) -> dict:
    """A file's lines, old (in effect) and new (the settings folder), as unified diff lines."""
    old = read(copy_in_effect(setup), path)
    new = read(settings.settings_dir, path)
    status = status_of(new, old) if copy_in_effect(setup) is not None else None
    if files.kind_of(path) != "text":
        return {"path": path, "status": status, "lines": None}
    text = [(b or b"").decode("utf-8", errors="replace").splitlines() for b in (old, new)]
    lines = list(difflib.unified_diff(*text, fromfile=f"in effect: {path}",
                                      tofile=f"the settings folder: {path}", lineterm=""))
    return {"path": path, "status": status, "lines": lines}
