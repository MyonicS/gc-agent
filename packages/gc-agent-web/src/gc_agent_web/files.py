"""The agent's files, read safely.

Everything under `/scratch` is the agent's: it can put a link, a FIFO or a
huge file anywhere. So:

- **Every path is opened one component at a time** from the setup's
  scratch folder, which is ours (a bind), with `O_NOFOLLOW` (`os.open` with
  `dir_fd`): a symlink anywhere on the way is refused, the campaign's own
  folder included, and only a regular file is read. Anything else is "not
  shown: a link" or "not a file".
- **A size cap per kind**: text 5 MB, images 20 MB, a session file 200 MB
  (read in chunks), anything else 50 MB; larger is "too large".
- **Names are shown with control characters removed**; listings skip what
  isn't a regular file or a folder.
- The same reader serves the side panel, `@`'s listing and the analysts'
  sessions; the export (exports.py) reads the agent's folder the same way
  (lab_agent_gate.export). The page never writes into `/scratch`: it is
  mounted read only.
"""

from __future__ import annotations

import errno
import os
import stat
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MB = 1024 * 1024
CAPS = {"text": 5 * MB, "image": 20 * MB, "session": 200 * MB, "other": 50 * MB}
TEXT = {".md", ".txt", ".csv", ".tsv", ".json", ".py", ".log", ".yaml", ".yml", ".toml", ".ini", ".cfg"}
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
# What a listing walks at most: deep enough for a campaign's folders, no further.
MAX_DEPTH = 6
MAX_ENTRIES = 5000
CHUNK = 1 << 20


class FileRefused(Exception):
    """A path the page won't show, with the reason shown in its place."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


LINK = "not shown: a link"
NOT_A_FILE = "not a file"
TOO_LARGE = "too large"
NOT_FOUND = "not found"


def kind_of(name: str) -> str:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix == ".jsonl":
        return "session"
    if suffix in IMAGES:
        return "image"
    if suffix in TEXT:
        return "text"
    return "other"


def shown_name(name: str) -> str:
    """A name with its control and format characters removed (they could
    reorder or hide text where it is shown)."""
    return "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf"))


def parts_of(relative: str) -> list[str]:
    """A relative path's components; absolute paths, `..`, `.` and empty
    components are refused."""
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise FileRefused(NOT_FOUND)
    path = PurePosixPath(relative)
    if path.is_absolute():
        raise FileRefused(NOT_FOUND)
    parts = list(path.parts)
    if any(p in ("", ".", "..") for p in parts) or relative.split("/") != parts:
        raise FileRefused(NOT_FOUND)
    return parts


def _refusal(dir_fd: int, name: str, error: OSError) -> FileRefused:
    """Why opening `name` in `dir_fd` failed, in the page's words."""
    if error.errno == errno.ENOENT:
        return FileRefused(NOT_FOUND)
    try:
        st = os.lstat(name, dir_fd=dir_fd)
    except OSError:
        return FileRefused(NOT_FOUND)
    if stat.S_ISLNK(st.st_mode):
        return FileRefused(LINK)
    return FileRefused(NOT_A_FILE)


def open_dir(root: Path, parts: list[str]) -> int:
    """A folder's fd, opened from `root` (ours) one component at a time,
    never through a link. The caller closes it."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in parts:
            try:
                nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as e:
                raise _refusal(fd, name, e) from None
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_file(root: Path, parts: list[str]) -> tuple[int, os.stat_result]:
    """A regular file's fd and stat, opened from `root` one component at a
    time, never through a link, never a FIFO or device. The caller closes it."""
    if not parts:
        raise FileRefused(NOT_A_FILE)
    dir_fd = open_dir(root, parts[:-1])
    try:
        try:
            # O_NONBLOCK: opening a FIFO doesn't wait for a writer
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        except OSError as e:
            raise _refusal(dir_fd, parts[-1], e) from None
    finally:
        os.close(dir_fd)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise FileRefused(NOT_A_FILE)
    return fd, st


def read_file(root: Path, parts: list[str], cap: int | None = None) -> bytes:
    """A whole regular file, at most its kind's cap."""
    cap = CAPS[kind_of(parts[-1] if parts else "")] if cap is None else cap
    fd, st = open_file(root, parts)
    try:
        if st.st_size > cap:
            raise FileRefused(TOO_LARGE)
        chunks, total = [], 0
        while chunk := os.read(fd, CHUNK):
            total += len(chunk)
            if total > cap:          # it grew while being read
                raise FileRefused(TOO_LARGE)
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_lines(root: Path, parts: list[str], cap: int = CAPS["session"]) -> Iterator[bytes]:
    """A file's lines, read in chunks (a session file can be large)."""
    fd, st = open_file(root, parts)
    try:
        if st.st_size > cap:
            raise FileRefused(TOO_LARGE)
        rest, total = b"", 0
        while chunk := os.read(fd, CHUNK):
            total += len(chunk)
            if total > cap:
                raise FileRefused(TOO_LARGE)
            lines = (rest + chunk).split(b"\n")
            rest = lines.pop()
            yield from lines
        if rest:
            yield rest
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Entry:
    path: str           # relative, as it is on disk: what the page asks for again
    name: str           # shown: without control characters
    kind: str           # "folder", or kind_of(name)
    size: int
    modified: float

    @property
    def too_large(self) -> bool:
        """Over its kind's cap: read_file refuses it, so the panel says so at once."""
        return self.kind in CAPS and self.size > CAPS[self.kind]

    def as_dict(self) -> dict:
        return {"path": self.path, "name": self.name, "kind": self.kind, "size": self.size,
                "modified": self.modified, "too_large": self.too_large}


def listing(root: Path, parts: list[str], depth: int = MAX_DEPTH) -> list[Entry]:
    """Every regular file and folder under a folder, to `depth` levels and
    MAX_ENTRIES at most, each name shown cleaned. A link is listed as kind
    "link" (the panel shows "not shown: a link") and never followed; FIFOs,
    sockets and devices are skipped."""
    found: list[Entry] = []

    def walk(fd: int, prefix: list[str], level: int) -> None:
        with os.scandir(fd) as entries:
            items = sorted(entries, key=lambda e: e.name)
        for e in items:
            if len(found) >= MAX_ENTRIES:
                return
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            rel = [*prefix, e.name]
            if stat.S_ISLNK(st.st_mode):
                # listed, so the panel can say why it isn't shown; never opened
                found.append(Entry("/".join(rel), shown_name("/".join(rel)), "link", 0, st.st_mtime))
            elif stat.S_ISREG(st.st_mode):
                found.append(Entry("/".join(rel), shown_name("/".join(rel)), kind_of(e.name),
                                   st.st_size, st.st_mtime))
            elif stat.S_ISDIR(st.st_mode):
                found.append(Entry("/".join(rel), shown_name("/".join(rel)), "folder", 0, st.st_mtime))
                if level < depth:
                    try:
                        sub = os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    except OSError:
                        continue
                    try:
                        walk(sub, rel, level + 1)
                    finally:
                        os.close(sub)

    fd = open_dir(root, parts)
    try:
        walk(fd, [], 1)
    finally:
        os.close(fd)
    return found
