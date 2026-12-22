"""Small shared helpers: locked JSONL append/read and timestamps.

Locking uses a separate ``<file>.lock`` so a writer holding the lock can
still read the data file (flock is per open file description, so locking
the data file itself and then re-opening it deadlocks a single process).
Readers take no lock: writers append whole lines in one write, and a
partial trailing line is skipped.
"""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the exclusive lock that guards *path* for the block."""
    lp = lock_path(path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    with open(lp, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def append_jsonl(path: Path, obj: dict, *, lock: bool = True) -> None:
    """Append one line. Pass ``lock=False`` only when already inside ``locked(path)``."""
    line = json.dumps(obj, sort_keys=True, default=str) + "\n"

    def _write():
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as fh:
            fh.write(line)
            fh.flush()

    if lock:
        with locked(path):
            _write()
    else:
        _write()


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out: list[dict] = []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a partial trailing line from a concurrent writer
    return out


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text())


def write_json(path: Path, obj: Any, *, sort_keys: bool = True) -> None:
    """Write ``obj`` as JSON, whole or not at all (a temporary file, then a
    rename). The file is on the disk before it takes the old one's place, or
    a power cut could leave an empty one. ``sort_keys=False`` keeps the order
    of the keys, where it matters."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w") as fh:
        fh.write(json.dumps(obj, indent=2, sort_keys=sort_keys, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
