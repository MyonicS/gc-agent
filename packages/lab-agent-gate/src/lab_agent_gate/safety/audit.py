"""Append-only, hash-chained audit log (safety doc §9).

One JSON line per event. Each line carries the hash of the previous line, so
a removed or edited line breaks the chain and ``verify()`` reports where.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .._files import locked, now_iso, read_jsonl

REDACT_MARKERS = ("secret", "token", "key", "password")
MAX_STR = 500
GENESIS = "0" * 64


def redact(value: Any) -> Any:
    """Replace secret-looking keys, truncate long strings, recursively."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if any(m in str(k).lower() for m in REDACT_MARKERS):
                out[k] = "<redacted>"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str) and len(value) > MAX_STR:
        return value[:MAX_STR] + "...<truncated>"
    return value


def _hash(prev: str, body: dict) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev + canonical).encode()).hexdigest()


class AuditLog:
    def __init__(self, path: Path):
        self.path = path

    def _last(self) -> tuple[int, str]:
        lines = read_jsonl(self.path)
        if not lines:
            return 0, GENESIS
        last = lines[-1]
        return int(last["seq"]), str(last["hash"])

    def append(
        self,
        event: str,
        *,
        role: str,
        args: Any = None,
        result: Any = None,
        campaign: str | None = None,
    ) -> dict:
        with locked(self.path):
            seq, prev = self._last()
            body = {
                "seq": seq + 1,
                "ts": now_iso(),
                "role": role,
                "event": event,
                "campaign": campaign,
                "args": redact(args),
                "result": redact(result),
                "prev": prev,
            }
            line = {**body, "hash": _hash(prev, body)}
            with open(self.path, "a") as fh:
                fh.write(json.dumps(line, sort_keys=True, default=str) + "\n")
        return line

    def tail(self, n: int = 50) -> list[dict]:
        return read_jsonl(self.path)[-n:]

    def verify(self) -> int | None:
        """Return the seq of the first broken line, or None if the chain holds."""
        prev = GENESIS
        expected_seq = 1
        for line in read_jsonl(self.path):
            body = {k: v for k, v in line.items() if k != "hash"}
            if line.get("seq") != expected_seq or line.get("prev") != prev:
                return int(line.get("seq", expected_seq))
            if _hash(prev, body) != line.get("hash"):
                return int(line["seq"])
            prev = line["hash"]
            expected_seq += 1
        return None
