"""The page's Export: one campaign in one zip, the same one `gc-agent export`
makes (lab_agent_gate.export.build).

- **Built in a thread**, one per campaign at a time: asked again while one
  goes on, it starts nothing. The page reads Tiled with the read-only key,
  as the chromatogram viewer does.
- **Kept in `state/exports/<campaign>.zip`**, written beside it and renamed
  when whole, so the last zip stays downloadable while "Export again"
  builds the next; a refused build leaves it as it was. What a build of the
  page's own left behind (`*.partial`) is removed when the page starts.
- **What a build is doing, or why it was refused, is in memory**: after a
  restart the page knows the zip on disk (ready) and nothing else.
- **Past 2 GB to pack it asks first** (the operator, 2026-12-04): the
  state is "large", naming the biggest files, until someone asks again with
  `large`.
"""

from __future__ import annotations

import logging
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

import httpx

from lab_agent_gate._files import now_iso
from lab_agent_gate.export import ExportError, Folders, TooLarge, build

from .settings import Setup

logger = logging.getLogger("gc_agent_web")


def open_tiled(setup: Setup):
    """The setup's Tiled with the read-only key (the page's spelling of it)."""
    from tiled.client import from_uri

    from lab_agent_gate.tiled_ro import read_tiled_key

    return from_uri(setup.tiled_uri, api_key=read_tiled_key(setup.tiled_ro_key_file))


class Exports:
    """Every setup's exports. ``tiled(setup)`` gives a Tiled client (the
    tests give an in-process one)."""

    def __init__(self, tiled=open_tiled):
        self.tiled = tiled
        self.lock = threading.Lock()
        # (setup, campaign) -> a build going on, or the last one refused:
        # {"state": "preparing" | "refused" | "large", "since", "by", "reason", ...}
        self.builds: dict[tuple[str, str], dict] = {}

    @staticmethod
    def folder(setup: Setup) -> Path:
        return setup.state_dir / "exports"

    def zip_of(self, setup: Setup, campaign: str) -> Path:
        return self.folder(setup) / f"{campaign}.zip"

    def clean(self, setup: Setup) -> None:
        """What a build the page didn't finish left behind, at the start. The
        gateway's `export-here` folders (``<campaign>/``) are left alone."""
        folder = self.folder(setup)
        for path in folder.glob("*.partial") if folder.is_dir() else []:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)

    def state(self, setup: Setup, campaign: str) -> dict:
        """``{"state", "since", "by", "size", "made", "reason"}``: "none",
        "preparing", "ready", "refused" or "large" (with "total" and
        "biggest"). ``size`` and ``made`` are the kept zip's, whatever the
        state, so the last one can still be downloaded."""
        with self.lock:
            build_state = dict(self.builds.get((setup.name, campaign)) or {})
        out = {"state": "none", "since": None, "by": None, "size": None, "made": None, "reason": None}
        kept = self.zip_of(setup, campaign)
        try:
            st = kept.stat()
            out |= {"state": "ready", "size": st.st_size,
                    "made": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds")}
        except FileNotFoundError:
            pass
        return out | build_state

    def claim(self, setup: Setup, campaign: str, by: str) -> bool:
        """True if no build of the campaign is going on: it is now "preparing"."""
        key = (setup.name, campaign)
        with self.lock:
            if (self.builds.get(key) or {}).get("state") == "preparing":
                return False
            self.builds[key] = {"state": "preparing", "since": now_iso(), "by": by}
            return True

    def start(self, setup: Setup, campaign: str, by: str, large: bool = False) -> None:
        """The claimed build, in its own thread."""
        threading.Thread(target=self.run, args=(setup, campaign, by, large), daemon=True,
                         name=f"export-{setup.name}-{campaign}").start()

    def run(self, setup: Setup, campaign: str, by: str, large: bool) -> None:
        outcome = None
        try:
            self.make(setup, campaign, by, large)
        except TooLarge as e:
            outcome = {"state": "large", "reason": str(e), "total": e.total,
                       "biggest": [{"path": name, "size": size} for name, size in e.biggest]}
        except ExportError as e:
            outcome = {"state": "refused", "reason": str(e)}
        except Exception as e:  # noqa: BLE001 -- whatever stops a build, the tab says it
            logger.exception("%s: the export of %s failed", setup.name, campaign)
            outcome = {"state": "refused", "reason": f"{type(e).__name__}: {e}"}
        with self.lock:
            key = (setup.name, campaign)
            if outcome is None:
                self.builds.pop(key, None)
            else:
                self.builds[key] = {**self.builds[key], **outcome}

    def make(self, setup: Setup, campaign: str, by: str, large: bool) -> None:
        if not (setup.tiled_uri and setup.tiled_ro_key_file):
            raise ExportError("the page reaches no Tiled for this setup")
        if not setup.tiled_setup_uri:
            raise ExportError(f"the page's settings don't say how {setup.name} names its Tiled, "
                              f"which data.h5 records: gc-agent up {setup.name}")
        try:
            client = self.tiled(setup)
        except (httpx.HTTPError, OSError) as e:
            raise ExportError(f"Tiled doesn't answer: {type(e).__name__}: {e}") from None
        folders = Folders(setup.state_dir, setup.scratch_dir, setup.exchange_dir, setup.settings_copies)
        try:
            build(folders, setup.name, campaign, client, self.zip_of(setup, campaign),
                  tiled_uri=setup.tiled_setup_uri, tiled_node=setup.tiled_node,
                  by=f"the web interface, for {by}", large=large)
        except httpx.HTTPError as e:
            raise ExportError(f"Tiled doesn't answer: {type(e).__name__}: {e}") from None
