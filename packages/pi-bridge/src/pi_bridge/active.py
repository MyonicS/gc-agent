"""The active campaign: which campaign the bridge runs pi for.

The page writes it (lab_agent_gate.campaigns.set_active), into the setup's
`state/active/campaign.json`; the agent container mounts that folder read
only at /run/gc-agent-active/. A folder of its own, because a bind of one
file doesn't follow the atomic rename the page writes it with.

`{"campaign": "<slug>", "since": "<ISO time>", "by": "<who>"}`. Anything that
isn't such a file, with a campaign that is one folder name, is no campaign:
the bridge then starts no pi.
"""

import json
import os
import stat
from pathlib import Path

from .pi import CAMPAIGN_NAME

DEFAULT_ACTIVE = Path("/run/gc-agent-active/campaign.json")
MAX_SIZE = 64 * 1024


def read_active(path: Path) -> tuple[str | None, str]:
    """The active campaign, or None with why there is none."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None, f"no active campaign: {path} is not there"
    except OSError as e:
        return None, f"no active campaign: {path} can't be read ({e.strerror})"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"no active campaign: {path} is not a file"
        if st.st_size > MAX_SIZE:
            return None, f"no active campaign: {path} is larger than {MAX_SIZE} bytes"
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(MAX_SIZE + 1)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw)
    except ValueError:
        return None, f"no active campaign: {path} is not JSON"
    campaign = data.get("campaign") if isinstance(data, dict) else None
    if not isinstance(campaign, str) or not CAMPAIGN_NAME.fullmatch(campaign):
        return None, f"no active campaign: {path} names no campaign that is a folder name"
    return campaign, ""
