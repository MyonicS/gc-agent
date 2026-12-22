"""File-presence kill switch (safety doc §7).

Engaged when the file exists, whoever created it: the operator route, or a
human with a shell running ``touch``. The gateway only ever reads it before
an instrument action; nothing on the agent socket can clear it.
"""

from __future__ import annotations

import json
from pathlib import Path

from .._files import now_iso


class KillSwitch:
    def __init__(self, path: Path):
        self.path = path

    def is_engaged(self) -> bool:
        return self.path.exists()

    def engage(self, by: str) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"by": by, "ts": now_iso()}) + "\n")

    def clear(self, by: str) -> None:  # noqa: ARG002 - recorded by the caller's audit line
        if self.path.exists():
            self.path.unlink()

    def since(self) -> str | None:
        """When it was engaged, if the file carries that information."""
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text()).get("ts")
        except (ValueError, AttributeError):
            return None  # a bare `touch` -- engaged, origin unknown

    def status(self) -> dict:
        return {"engaged": self.is_engaged(), "since": self.since()}
