"""Each setup's files, watched.

`watchfiles` (inotify) on the setup's state folder (`plan.json`,
`gas.json`, `KILL`, `watchdog.json`, `audit.jsonl`), its `active/`, `journal/` and
`llm-proxy/` folders, the scratch folder and its `campaigns/`, and the
active campaign's folder and its `plots/` in
`/scratch`. A change is read once and pushed; changes are merged to at
most one push per half second per setup (inotify's events, merged by
`watchfiles`' debounce). There are no timers here: nothing is read again
unless it changed.

The writers are in other containers (the runner writes `plan.json` and
`gas.json`); they share the box's kernel and the same bind-mounted folders,
so their changes wake the watcher here. Files are written whole by a
rename, so folders are watched, not files.

The state the page draws from these files (`SetupFiles.read`):
- `plan`: `plan.json` as it is (the run card);
- `gas`: `gas.json` as it is (the MFC panel and the red band's flows);
- `kill`: `{"engaged", "since", "by"}` from `KILL` alone;
- `active`: the active campaign (`campaigns.active`);
- `llm_down`: the backends that are down, from llm-proxy's flag, each with
  since when, how many failures in a row and the last one's reason; null
  when none is;
- `idle`: the watchdog's "the agent is idle" from its last sweep
  (`watchdog.json`), with since when;
- `journal`: the active campaign's last entries;
- `cost`: what the active campaign's model calls cost, from llm-proxy's log
  (`CostLog`); null without an active campaign.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from watchfiles import awatch

from lab_agent_gate import campaigns
from lab_agent_gate.journal import Journal

from .settings import Setup

logger = logging.getLogger("gc_agent_web.watch")

DEBOUNCE_MS = 500     # at most one push per setup this often
STEP_MS = 200         # changes this close together are one push
JOURNAL_TAIL = 50
MAX_JSON = 1024 * 1024


def read_json(path: Path) -> dict | None:
    """A small JSON file the trusted side wrote; None if it isn't there or isn't JSON."""
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_JSON + 1))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def mtime_iso(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(os.stat(path).st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return None


# a line of llm-proxy's flag (llm_proxy.FailureCounter): one per backend that is down
DOWN_LINE = re.compile(r"(?P<since>\S+) (?P<backend>[^\s:]+): (?P<failures>\d+) consecutive failures: (?P<reason>.*)")


def down_backends(text: str) -> list[dict]:
    """The flag's lines as `{backend, since, failures, reason}`. A line in
    another shape is kept, its text as the reason and no backend: an outage
    the page can't place is shown everywhere, never dropped."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = DOWN_LINE.fullmatch(line)
        if m:
            out.append({"backend": m["backend"], "since": m["since"], "failures": int(m["failures"]),
                        "reason": m["reason"][:300]})
        else:
            out.append({"backend": None, "since": None, "failures": None, "reason": line[:300]})
    return out


def _number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


class CostLog:
    """What each campaign's model calls cost, from llm-proxy's log:
    each line's `cost` counts to its
    `campaign`, and `cost_unknown` is a reply the proxy couldn't price. The log
    is read as it grows, from where it stopped, and from its start again if it
    got shorter; a last line without its end waits for it."""

    def __init__(self, path: Path):
        self.path = path
        self._start_again()

    def _start_again(self) -> None:
        self.offset = 0
        self.totals: dict[str, dict] = {}   # campaign -> {"usd", "unknown", "since"}

    def campaign(self, name: str) -> dict:
        self._read()
        return dict(self.totals.get(name) or {"usd": 0.0, "unknown": 0, "since": None})

    def _read(self) -> None:
        try:
            size = os.stat(self.path).st_size
        except OSError:
            self._start_again()
            return
        if size < self.offset:
            self._start_again()
        if size == self.offset:
            return
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read(size - self.offset)
        except OSError:
            return
        end = data.rfind(b"\n") + 1
        self.offset += end
        for line in data[:end].splitlines():
            self._add(line)

    def _add(self, line: bytes) -> None:
        try:
            entry = json.loads(line)
        except ValueError:
            return
        if not isinstance(entry, dict) or not isinstance(entry.get("campaign"), str):
            return
        total = self.totals.setdefault(entry["campaign"], {"usd": 0.0, "unknown": 0, "since": None})
        if _number(entry.get("cost")):
            total["usd"] += entry["cost"]
            total["since"] = total["since"] or entry.get("ts")
        if entry.get("cost_unknown") is True:
            total["unknown"] += 1


def kill_state(path: Path) -> dict:
    """From the `KILL` file alone: engaged whenever it exists, whatever is in it."""
    if not os.path.lexists(path):
        return {"engaged": False, "since": None, "by": None}
    data = read_json(path) or {}
    return {"engaged": True, "since": data.get("ts") or mtime_iso(path), "by": data.get("by")}


def idle_finding(path: Path) -> dict | None:
    """The watchdog's "the agent is idle" from its last sweep, or None."""
    findings = (read_json(path) or {}).get("findings")
    for f in findings if isinstance(findings, list) else []:
        if isinstance(f, dict) and f.get("kind") == "agent_idle":
            return {"detail": f.get("detail"), "since": f.get("since")}
    return None


class SetupFiles:
    def __init__(self, setup: Setup):
        self.setup = setup
        self.cost_log = CostLog(setup.state_dir / "llm-proxy" / "llm_proxy.jsonl")

    @property
    def state_dir(self) -> Path:
        return self.setup.state_dir

    def active(self) -> str | None:
        return campaigns.active_campaign(self.state_dir)

    def read(self) -> dict:
        state = self.state_dir
        active = campaigns.active(state)
        flag = state / "llm-proxy" / "LLM_DOWN"
        llm_down = None
        if flag.exists():
            try:
                down = down_backends(flag.read_text()[:4000])
            except OSError:
                down = []
            # a flag with nothing to read is still an outage, of a backend not named
            since = mtime_iso(flag)
            llm_down = [{**d, "since": d["since"] or since} for d in down] or [
                {"backend": None, "since": since, "failures": None, "reason": ""}]
        journal = (Journal(state / "journal").tail(active["campaign"], JOURNAL_TAIL)
                   if active else [])
        return {"type": "files", "plan": read_json(state / "plan.json"),
                "gas": read_json(state / "gas.json"), "kill": kill_state(state / "KILL"),
                "active": active, "llm_down": llm_down, "idle": idle_finding(state / "watchdog.json"),
                "journal": journal,
                "cost": self.cost_log.campaign(active["campaign"]) if active else None}

    def paths(self) -> list[Path]:
        """What is watched now: the state's folders, the scratch folder and
        its `campaigns/` (so a campaign's folder made later is seen), and the
        active campaign's folder, its plots/ and the folder of its proposed
        hints (`hints/proposed/<campaign>/`, with the two above it) where they
        exist (never recursively: the agent's folders can be deep, and a link
        in them is not followed)."""
        state = self.state_dir
        found = [state, state / "active", state / "journal", state / "llm-proxy",
                 self.setup.scratch_dir, self.setup.scratch_dir / "campaigns"]
        slug = self.active()
        if slug:
            folder = self.setup.scratch_dir / "campaigns" / slug
            hints = self.setup.scratch_dir / "hints"
            found += [folder, folder / "plots", hints, hints / "proposed", hints / "proposed" / slug]
        return [p for p in found if p.is_dir() and not p.is_symlink()]

    def in_scratch(self, path: str) -> bool:
        return Path(path).is_relative_to(self.setup.scratch_dir)


class Watcher:
    """One task per setup; `publish(setup, message)` never waits."""

    def __init__(self, setups: list[Setup], publish: Callable[[str, dict], None],
                 debounce_ms: int = DEBOUNCE_MS):
        self.files = {s.name: SetupFiles(s) for s in setups}
        self.publish = publish
        self.debounce_ms = debounce_ms
        self.latest: dict[str, dict] = {name: f.read() for name, f in self.files.items()}
        self.stop_event = asyncio.Event()
        self.tasks: list[asyncio.Task] = []

    def snapshot(self, name: str) -> dict:
        return {**self.latest[name], "setup": name}

    def start(self) -> None:
        self.latest = {name: f.read() for name, f in self.files.items()}
        self.tasks = [asyncio.create_task(self.watch(name)) for name in self.files]

    async def stop(self) -> None:
        self.stop_event.set()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    def changed(self, name: str, changes: set) -> None:
        """Read what changed once and push it."""
        files = self.files[name]
        self.latest[name] = files.read()
        self.publish(name, self.latest[name])
        scratch = sorted({p for _, p in changes if files.in_scratch(p)})
        if scratch:
            self.publish(name, {"type": "files_changed", "campaign": files.active()})

    async def watch(self, name: str) -> None:
        files = self.files[name]
        before: list[Path] | None = None
        while not self.stop_event.is_set():
            paths = files.paths()
            if not paths:
                await asyncio.sleep(1.0)      # the state folder isn't there yet
                continue
            if before is not None and paths != before and files.active():
                # A folder joined (a new campaign's, its plots/): what was
                # written in it before this watch began is read now.
                self.publish(name, {"type": "files_changed", "campaign": files.active()})
            before = paths
            try:
                async for changes in awatch(*paths, watch_filter=None, debounce=self.debounce_ms,
                                            step=min(STEP_MS, self.debounce_ms), recursive=False,
                                            stop_event=self.stop_event, ignore_permission_denied=True):
                    self.changed(name, changes)
                    if files.paths() != paths:     # another campaign, or a folder made
                        break
                    # what changes meanwhile is gathered by the watcher and pushed next, merged
                    await asyncio.sleep(self.debounce_ms / 1000)
            except (OSError, RuntimeError) as e:     # a watched folder went away
                logger.info("%s: watching again (%s)", name, e)
                await asyncio.sleep(0.5)


class SettingsWatcher:
    """The settings folder (recursively: people edit it, and editors save
    by rename, so folders are watched) and each setup's copies (``current``
    swapped by `up`): on a change, each setup's changed files are read again
    and pushed when they differ."""

    def __init__(self, settings, publish: Callable[[str, dict], None], debounce_ms: int = DEBOUNCE_MS):
        self.settings = settings
        self.publish = publish
        self.debounce_ms = debounce_ms
        self.latest: dict[str, dict] = {}
        self.stop_event = asyncio.Event()
        self.task: asyncio.Task | None = None

    def read(self, name: str) -> dict:
        from . import settings_view

        setup = self.settings.setups[name]
        effect = settings_view.in_effect(setup)
        return {"type": "settings", "changed": settings_view.changed(self.settings, setup),
                # any save changes it, so the page reads the files again (the verdict, a diff)
                "fingerprint": settings_view.fingerprint(self.settings, setup),
                "in_effect": {k: effect.get(k) for k in ("settings", "code", "dev_context", "at", "by")}
                if effect else None}

    def refresh(self) -> None:
        for name in self.settings.setups:
            try:
                now = self.read(name)
            except Exception as e:  # noqa: BLE001 -- a file that can't be read is shown, not fatal
                logger.info("%s: the settings could not be read: %s", name, e)
                continue
            if now != self.latest.get(name):
                self.latest[name] = now
                self.publish(name, now)

    def snapshot(self, name: str) -> dict | None:
        return {**self.latest[name], "setup": name} if name in self.latest else None

    def paths(self) -> list[Path]:
        found = [self.settings.settings_dir] + [s.settings_copies for s in self.settings.setups.values()]
        return [p for p in found if p is not None and p.is_dir()]

    def start(self) -> None:
        self.refresh()
        self.task = asyncio.create_task(self.watch())

    async def stop(self) -> None:
        self.stop_event.set()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def watch(self) -> None:
        def wanted(change, path: str) -> bool:
            return ".git" not in Path(path).parts     # the repository's own files (covered in the container)

        while not self.stop_event.is_set():
            paths = self.paths()
            if not paths:
                await asyncio.sleep(1.0)
                continue
            try:
                async for _ in awatch(*paths, watch_filter=wanted, debounce=self.debounce_ms,
                                      step=min(STEP_MS, self.debounce_ms), recursive=True,
                                      stop_event=self.stop_event, ignore_permission_denied=True):
                    self.refresh()
            except (OSError, RuntimeError) as e:
                logger.info("the settings: watching again (%s)", e)
                await asyncio.sleep(0.5)