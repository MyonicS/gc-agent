"""A setup's campaigns: one record each, and which one is active.

A campaign starts on the page with its name (2026-11-16; once its first
message). Its **slug** is fixed then: the
date and the words of the name (`2026-11-16-separate-the-c4-isomers`); it
names the campaign's folders, its journal and its runs, and never changes.
Its **record** is `state/campaigns/<slug>.json`: the title (the name, which
can change later), who started it and
when, each chat (session file) with the model it ran on and the name it was
given, if any, and the files the
operator gave it. The agent can't reach the state folder.

The **active campaign** is `state/active/campaign.json`, `{"campaign",
"since", "by"}`: the one the setup's bridge runs pi for. It is in a folder
of its own, which the agent's container mounts read only: a bind of one
file would not follow the rename it is written with. Only this module writes
it; the bridge reads it at its start and at `switch_campaign`
(pi_bridge.active, which checks it the same way).

Every write is whole or not at all (a temporary file, then a rename), under
one lock per setup.
"""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ._files import locked, now_iso, write_json
from .journal import short_name

# One folder name: what pi-bridge accepts as a campaign (pi_bridge.pi.CAMPAIGN_NAME).
CAMPAIGN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
SLUG_MAX = 48          # the date and the words, before a "-2" for a slug taken
TITLE_MAX = 120
MAX_ACTIVE_SIZE = 64 * 1024


class CampaignError(Exception):
    pass


def records_dir(state_dir: Path) -> Path:
    return state_dir / "campaigns"


def active_file(state_dir: Path) -> Path:
    return state_dir / "active" / "campaign.json"


def record_file(state_dir: Path, slug: str) -> Path:
    if not isinstance(slug, str) or not CAMPAIGN_NAME.fullmatch(slug):
        raise CampaignError(f"{slug!r} is not a campaign's name")
    return records_dir(state_dir) / f"{slug}.json"


def _lock(state_dir: Path):
    return locked(state_dir / "campaigns")      # state/campaigns.lock


# ---- the slug and the title -------------------------------------------------------------

def slug_words(text: str) -> list[str]:
    """The words of a text in ASCII letters and digits, lowercased; accents
    dropped (Ölen: olen), anything else a separator."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", plain)


def make_slug(name: str, now: datetime, taken: Callable[[str], bool]) -> str:
    """`YYYY-MM-DD-` and the first words, at most SLUG_MAX characters, cut at
    a word (a first word too long for it is cut itself); with no usable
    words, the date and the time. `-2`, `-3` added while `taken`."""
    date = now.strftime("%Y-%m-%d")
    base = date
    for word in slug_words(name):
        longer = f"{base}-{word}"
        if len(longer) > SLUG_MAX:
            if base == date:
                base = longer[:SLUG_MAX]
            break
        base = longer
    if base == date:
        base = f"{date}-{now:%H%M}"
    slug, n = base, 2
    while taken(slug):
        slug, n = f"{base}-{n}", n + 1
    return slug


def title_problem(title: object) -> str | None:
    if not isinstance(title, str) or not title.strip():
        return "a title is some text"
    if len(title) > TITLE_MAX:
        return f"a title is at most {TITLE_MAX} characters"
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in title):
        return "a title has no control characters"
    return None


# ---- the records --------------------------------------------------------------------------

def _write(path: Path, record: dict) -> None:
    write_json(path, record, sort_keys=False)


def read(state_dir: Path, slug: str) -> dict | None:
    path = record_file(state_dir, slug)
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def all_records(state_dir: Path) -> list[dict]:
    """Every campaign's record, the newest first."""
    found = []
    for path in records_dir(state_dir).glob("*.json"):
        if not CAMPAIGN_NAME.fullmatch(path.stem):
            continue
        try:
            found.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return sorted(found, key=lambda r: r.get("created", ""), reverse=True)


def create(state_dir: Path, name: str, by: str, *, now: datetime | None = None,
           also_taken: Callable[[str], bool] = lambda slug: False) -> dict:
    """A new campaign's record: its title is the name the operator gave it
    (it can change later: `rename`), its slug the date and the name's words
    (fixed: folders and Tiled use it). `also_taken` says whether a slug is in
    use elsewhere (a folder in /scratch, runs)."""
    if not short_name(by):
        raise CampaignError(f"{by!r} is not a short name")
    if problem := title_problem(name):
        raise CampaignError(problem)
    now = now or datetime.now().astimezone()
    with _lock(state_dir):
        slug = make_slug(name, now,
                         lambda s: record_file(state_dir, s).exists() or also_taken(s))
        record = {"title": " ".join(name.split()), "slug": slug,
                  "created": now.isoformat(timespec="seconds"), "created_by": by,
                  "sessions": [], "uploads": []}
        _write(record_file(state_dir, slug), record)
    return record


def _change(state_dir: Path, slug: str, change: Callable[[dict], None]) -> dict:
    with _lock(state_dir):
        record = read(state_dir, slug)
        if record is None:
            raise CampaignError(f"no campaign {slug}")
        change(record)
        _write(record_file(state_dir, slug), record)
    return record


def rename(state_dir: Path, slug: str, title: str) -> dict:
    if problem := title_problem(title):
        raise CampaignError(problem)
    return _change(state_dir, slug, lambda r: r.update(title=" ".join(title.split())))


def add_upload(state_dir: Path, slug: str, upload: dict) -> dict:
    """A file the operator gave: `{"name", "path", "size", "sha256", "at", "by"}`."""
    return _change(state_dir, slug, lambda r: r.setdefault("uploads", []).append(upload))


def note_session(state_dir: Path, slug: str, session_file: str, model: str | None) -> dict:
    """A chat of the campaign and the model it runs on (from pi's get_state);
    the latest model seen for that chat is kept."""
    def change(record):
        sessions = record.setdefault("sessions", [])
        for entry in sessions:
            if entry.get("file") == session_file:
                if model:
                    entry["model"] = model
                return
        sessions.append({"file": session_file, "model": model, "since": now_iso()})
    record = read(state_dir, slug)
    if record is not None and any(s.get("file") == session_file and (not model or s.get("model") == model)
                                  for s in record.get("sessions", [])):
        return record        # nothing new: no write
    return _change(state_dir, slug, change)


def name_chat(state_dir: Path, slug: str, session_file: str, name: str) -> dict:
    """A chat's name, as the page shows it; an empty name takes it away
    (the page then names the chat by its first message). Kept in the record,
    so any chat can be named, not only the one pi runs, and nothing is
    written into /scratch."""
    name = " ".join(name.split()) if isinstance(name, str) else name
    if name and (problem := title_problem(name)):
        raise CampaignError(problem.replace("a title", "a chat's name"))
    def change(record):
        sessions = record.setdefault("sessions", [])
        entry = next((s for s in sessions if s.get("file") == session_file), None)
        if entry is None:
            entry = {"file": session_file, "model": None, "since": now_iso()}
            sessions.append(entry)
        if name:
            entry["name"] = name
        else:
            entry.pop("name", None)
    return _change(state_dir, slug, change)


# ---- the active campaign ------------------------------------------------------------------

def active(state_dir: Path) -> dict | None:
    """`{"campaign", "since", "by"}`, or None when there is no active campaign
    (no file, or one that isn't such a file; checked as the bridge checks it)."""
    path = active_file(state_dir)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_ACTIVE_SIZE:
            return None
        raw = os.read(fd, MAX_ACTIVE_SIZE + 1)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("campaign"), str) \
            or not CAMPAIGN_NAME.fullmatch(data["campaign"]):
        return None
    return data


def active_campaign(state_dir: Path) -> str | None:
    entry = active(state_dir)
    return entry["campaign"] if entry else None


def restore_active(state_dir: Path, previous: dict | None) -> None:
    """Put back what `active` gave before a switch that didn't happen
    (the bridge refused it): that entry, or no file."""
    with _lock(state_dir):
        if previous is None:
            active_file(state_dir).unlink(missing_ok=True)
        else:
            write_json(active_file(state_dir), previous, sort_keys=False)
            active_file(state_dir).chmod(0o644)


def set_active(state_dir: Path, slug: str, by: str) -> dict:
    """Make a campaign that has a record the active one. The bridge picks it up
    at its next `switch_campaign`, or at its next start."""
    if not short_name(by):
        raise CampaignError(f"{by!r} is not a short name")
    with _lock(state_dir):
        if read(state_dir, slug) is None:
            raise CampaignError(f"no campaign {slug}")
        entry = {"campaign": slug, "since": now_iso(), "by": by}
        folder = active_file(state_dir).parent
        folder.mkdir(parents=True, exist_ok=True)
        # root in the agent's container reads it without CAP_DAC_OVERRIDE
        folder.chmod(0o755)
        write_json(active_file(state_dir), entry, sort_keys=False)
        active_file(state_dir).chmod(0o644)
    return entry
