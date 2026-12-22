"""Editing the settings in the page (a prototype).

The page saves a settings file. People still commit, and `gc-agent up`,
typed on the lab PC, puts the commit into effect (ADR-0022, ADR-0023). So a
save changes nothing that runs: the gateway, the runner and the agent read
the copy in effect, never the settings folder. Only when lab.yaml's
``page.edit_settings`` is true (the settings folder's bind is then writable),
and only for an admin.

- **Which files:** lab.yaml, models.toml and a text file that already exists
  in a setup's folder. Never a new file, a link, or anything else (secrets/
  isn't in the settings folder).
- **Checked first,** by the same loaders as `up` (settings_view.verdict_at),
  on a copy of the settings folder with the edit in place: a save that
  doesn't load is refused. The editor checks as you type, the same way.
- **Refused if the file changed since it was opened** (saved in VS Code, or
  in another tab): the editor sends the hash of the text it started from.
- **Written as an editor saves:** a new file beside it, renamed over the old
  one, with the old one's mode; its folder opened one component at a time,
  never through a link (files.py).
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
from pathlib import Path

from . import files, settings_view
from .files import FileRefused
from .settings import Settings, Setup

logger = logging.getLogger(__name__)

# The loaders' messages name a line as YAML ("line 3, column 5"), JSON ("line 3
# column 5") and TOML ("at line 3, column 5") do.
LINE = re.compile(r"\bline (\d+)")
_save_lock = threading.Lock()


class EditRefused(Exception):
    """An edit the page won't check or save: the HTTP status and why."""

    def __init__(self, status: int, problem: str, **extra):
        super().__init__(problem)
        self.status, self.problem, self.extra = status, problem, extra

    def body(self) -> dict:
        return {"problem": self.problem, **self.extra}


def target(settings: Settings, setup: Setup | None, path: str) -> tuple[list[str], list[str]]:
    """The file's path components, and the setups its check loads: every
    setup for a lab-wide file, else the one whose folder it is in."""
    if settings.settings_dir is None:
        raise EditRefused(503, "the page wasn't given the settings folder")
    try:
        parts = files.parts_of(path)
    except FileRefused:
        raise EditRefused(404, "not a settings file") from None
    if path in settings_view.LAB_FILES:
        return parts, sorted(settings.setups)
    if setup is None or not settings_view.allowed(setup, path):
        raise EditRefused(404, "not a settings file of this setup")
    return parts, [setup.name]


def current(settings: Settings, parts: list[str]) -> bytes:
    """The file as it is in the settings folder: only an existing text file."""
    if files.kind_of(parts[-1]) != "text":
        raise EditRefused(422, "only text files are edited here")
    try:
        data = files.read_file(settings.settings_dir, parts)
    except FileRefused as e:
        raise EditRefused(404 if e.reason == files.NOT_FOUND else 422, f"{'/'.join(parts)}: {e.reason}") from None
    return data


def check(settings: Settings, setup: Setup | None, path: str, text: str) -> dict:
    """The loaders' verdict on the settings with ``text`` as ``path``, unsaved.
    ``line``: the line the problem names, if it is in this file."""
    parts, setups = target(settings, setup, path)
    current(settings, parts)
    data = text.encode("utf-8")
    if len(data) > files.CAPS["text"]:
        raise EditRefused(422, "too large")
    root = settings.settings_dir
    syntax = syntax_problem(path, text)
    if syntax is not None:
        problem, line = syntax
        return {"ok": False, "problem": f"{root / path}: {problem}", "not_checked": settings_view.NOT_CHECKED,
                "here": True, "line": line}
    with tempfile.TemporaryDirectory(prefix="settings-check-") as tmp:
        copy = Path(tmp) / "settings"
        # The whole folder, links as links, so a relative link resolves as in
        # the real one; not its .git (covered in the page's container anyway).
        shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        (copy / path).write_bytes(data)
        out = settings_view.verdict_at(copy, setups)
        if out["problem"]:
            out["problem"] = out["problem"].replace(str(copy), str(root))
    out["here"], out["line"] = where_in(out["problem"], root / path)
    if out["here"] and out["line"] is None:
        out["line"] = key_line(out["problem"], text, language_of(path))
    return out


def language_of(path: str) -> str:
    return {".yaml": "yaml", ".yml": "yaml", ".json": "json", ".toml": "toml"}.get(Path(path).suffix.lower(), "text")


def syntax_problem(path: str, text: str) -> tuple[str, int | None] | None:
    """The edit's own syntax, before the loaders: they are given files, and
    some report a parse error without naming the file or its line."""
    import json
    import tomllib

    import yaml

    language = language_of(path)
    try:
        if language == "yaml":
            yaml.safe_load(text)
        elif language == "json":
            json.loads(text)
        elif language == "toml":
            tomllib.loads(text)
    except yaml.MarkedYAMLError as e:
        mark = e.problem_mark or e.context_mark
        return f"not YAML: {e.problem or e}", (mark.line + 1) if mark else None
    except json.JSONDecodeError as e:
        return f"not JSON: {e.msg}", e.lineno
    except (yaml.YAMLError, tomllib.TOMLDecodeError) as e:
        found = LINE.search(str(e))
        return f"not {language.upper()}: {e}", int(found.group(1)) if found else None
    return None


# A refusal that names a key ("gc.expected_injection_s: must be ..."): the key's last part.
KEY = re.compile(r":\s+([A-Za-z_][\w.\-]*?)(?:\[\d+\])?:\s")
UNKNOWN_KEY = re.compile(r"unknown key '([\w.\-]+)'")


def key_line(problem: str, text: str, language: str) -> int | None:
    """The first line that sets the key a refusal names, as a best guess for
    where to mark it; None when there is none to find."""
    found = KEY.search(problem) or UNKNOWN_KEY.search(problem)
    if not found or language == "text":
        return None
    key = re.escape(found.group(1).rsplit(".", 1)[-1])
    pattern = {"yaml": rf"^\s*-?\s*{key}\s*:", "json": rf'"{key}"\s*:', "toml": rf"^\s*{key}\s*="}[language]
    for n, line in enumerate(text.splitlines(), 1):
        if re.search(pattern, line):
            return n
    return None


def where_in(problem: str | None, file: Path) -> tuple[bool, int | None]:
    """Whether a loader's problem is in ``file``, and the line it names there.
    A loader names the file by its path, or by its name inside another's
    message (setup.yaml's "checks: limits.json does not load: ... line 1")."""
    if not problem:
        return False, None
    at = max(problem.rfind(str(file)), problem.rfind(file.name))
    if at < 0:
        return False, None
    found = LINE.search(problem, at)
    return True, int(found.group(1)) if found else None


def save(settings: Settings, setup: Setup | None, path: str, text: str, base: str, who: str) -> dict:
    """Save ``text`` as ``path``, if the file is still the one the editor
    opened (``base``, its hash) and the settings load with it."""
    if not settings.edit_settings:
        raise EditRefused(403, "editing the settings in the page is off (lab.yaml: page.edit_settings)")
    parts, _ = target(settings, setup, path)
    data = text.encode("utf-8")
    with _save_lock:
        now = current(settings, parts)
        if settings_view.content_hash(now) != base:
            raise EditRefused(409, "changed since you opened it (saved elsewhere): yours isn't saved",
                              text=now.decode("utf-8", errors="replace"), hash=settings_view.content_hash(now))
        if data == now:
            return {"saved": False, "hash": base}
        verdict = check(settings, setup, path, text)
        if not verdict["ok"]:
            raise EditRefused(422, verdict["problem"], line=verdict["line"], here=verdict["here"])
        write_file(settings.settings_dir, parts, data)
    logger.info("settings: %s saved %s in the page", who, path)
    return {"saved": True, "hash": settings_view.content_hash(data)}


def write_file(root: Path, parts: list[str], data: bytes) -> None:
    """Replace an existing regular file, as an editor does: a new file in the
    same folder, renamed over it, with its mode. Never through a link."""
    dir_fd = files.open_dir(root, parts[:-1])
    try:
        name = parts[-1]
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode):
            raise EditRefused(422, f"{'/'.join(parts)}: {files.NOT_A_FILE}")
        new = f".{name}.page-{secrets.token_hex(4)}"
        fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
                os.fsync(f.fileno())
            os.replace(new, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            try:
                os.unlink(new, dir_fd=dir_fd)
            except OSError:
                pass
            raise
    finally:
        os.close(dir_fd)
