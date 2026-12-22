"""Per-campaign append-only journal: the agent's notes outside its context."""

from __future__ import annotations

from pathlib import Path

from ._files import append_jsonl, locked, now_iso, read_jsonl

MAX_TEXT = 8000
MAX_TAIL = 200
AUTHORS = ("agent", "human")
MAX_NAME = 40


def short_name(by: object) -> bool:
    """Who wrote or answered: letters, digits and `.-_ `, at most 40 (as
    pi-bridge checks an answer's `by`)."""
    return (isinstance(by, str) and 1 <= len(by) <= MAX_NAME
            and all(c.isalnum() or c in "._- " for c in by))


class JournalError(Exception):
    pass


class Journal:
    def __init__(self, directory: Path):
        self.directory = directory

    def _path(self, campaign: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in campaign)
        return self.directory / f"{safe}.jsonl"

    def append(self, campaign: str, author: str, text: str, by: str | None = None) -> dict:
        """One entry. `by` names the person behind a human entry (the page's
        login); the agent's entries have none."""
        if author not in AUTHORS:
            raise JournalError(f"author must be one of {AUTHORS}")
        if by is not None and not short_name(by):
            raise JournalError(f"by must be a short name: letters, digits, '.-_ ', at most {MAX_NAME}")
        if not text.strip():
            raise JournalError("empty entry")
        if len(text) > MAX_TEXT:
            raise JournalError(f"entry longer than {MAX_TEXT} chars")
        path = self._path(campaign)
        with locked(path):
            seq = len(read_jsonl(path)) + 1
            entry = {"seq": seq, "ts": now_iso(), "author": author, "text": text}
            if by is not None:
                entry["by"] = by
            append_jsonl(path, entry, lock=False)
        return entry

    def tail(self, campaign: str, n: int = 30) -> list[dict]:
        n = max(1, min(int(n), MAX_TAIL))
        return read_jsonl(self._path(campaign))[-n:]
