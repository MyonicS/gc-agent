"""Are the GC PC's folders mounted? For a server off the GC PC (GC_PATH_MAP).

Such a server reaches ChemStation's folders through SMB mounts. A share that
didn't mount leaves an empty local folder (fstab's ``nofail``), and a server
on it writes its commands to the local disk: ChemStation never sees them, and
every run fails only after ``GC_START_TIMEOUT``. So the server's container
refuses to start unless each folder is an SMB mount (GC-agent's
``packages/gc-automation/compose.yaml``). ``gc-agent doctor`` asks the same on the host.

Standard library only: GC-agent's doctor imports it.
"""

from __future__ import annotations

import os
from pathlib import Path

SMB_TYPES = {"cifs", "smb3"}
MOUNTS = Path("/proc/self/mounts")


def _unescape(field: str) -> str:
    """A path as /proc/self/mounts writes it: a space is ``\\040``, a tab ``\\011``..."""
    out, i = [], 0
    while i < len(field):
        if field[i] == "\\" and i + 3 < len(field) and field[i + 1:i + 4].isdigit():
            out.append(chr(int(field[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def smb_mount_points(text: str) -> set[str]:
    """The mount points of every SMB mount in ``text`` (the format of /proc/self/mounts)."""
    points = set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] in SMB_TYPES:
            points.add(_unescape(fields[1]))
    return points


def not_mounted(folders: list[str], mounts: Path | None = None) -> list[str]:
    """The folders of ``folders`` that are not an SMB mount, in their order.

    Each folder is listed first: with systemd's automount (``x-systemd.automount``)
    the share is mounted only when the folder is opened. A folder that can't
    be listed is not mounted."""
    for folder in folders:
        try:
            os.listdir(folder)
        except OSError:
            pass
    points = smb_mount_points((mounts or MOUNTS).read_text())
    return [f for f in folders if os.path.normpath(f) not in points]
