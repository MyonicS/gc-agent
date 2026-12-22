"""GC ChemStation acquisition-status values and parsing.

ChemStation reports its state via the ``AcqStatus$`` register. The exact set of
strings a **GC** emits has NOT yet been confirmed on the instrument (open
question in AGENTS.md §5.4) — the values below are carried over from
pychemstation's HPLC controller as a starting point. Capture real
``AcqStatus$`` values during a GC run and correct these enums then.

Three categories:
- ``RunningStatus``  — data is being written; do not read it back yet.
- ``AvailStatus``    — idle/ready; safe to retrieve the finished run.
- ``ErrorStatus``    — error / no usable response from the bridge.
"""

from __future__ import annotations

from enum import Enum
from typing import Union


class _LookupEnum(Enum):
    @classmethod
    def has(cls, key: str) -> bool:
        return key in cls.__members__


class RunningStatus(_LookupEnum):
    """States in which ChemStation is actively acquiring (PROVISIONAL, see module docstring)."""

    INJECTING = "INJECTING"
    PREPARING = "PREPARING"
    RUN = "RUN"
    NOTREADY = "NOTREADY"
    POSTRUN = "POSTRUN"
    RAWDATA = "RAWDATA"
    INITIALIZING = "INITIALIZING"
    NOMODULE = "NOMODULE"


class AvailStatus(_LookupEnum):
    """Idle/ready states — safe to read back data (PROVISIONAL, see module docstring)."""

    PRERUN = "PRERUN"
    OFFLINE = "OFFLINE"
    STANDBY = "STANDBY"


class ErrorStatus(_LookupEnum):
    """Error or no-response states."""

    ERROR = "ERROR"
    BREAK = "BREAK"
    # The GC is switched off, or ChemStation lost its connection to it: no run
    # can start (seen on Bran, 2026-11-18).
    POWEROFF = "POWEROFF"
    NORESPONSE = "NORESPONSE"
    MALFORMED = "MALFORMED"


Status = Union[RunningStatus, AvailStatus, ErrorStatus]


def str_to_status(status: str) -> Status:
    """Map a raw ``AcqStatus$`` string to a Status enum.

    Unknown strings raise ``KeyError`` — surface them so the provisional enum
    sets above can be extended once real GC values are observed.
    """
    key = status.strip().upper()
    if ErrorStatus.has(key):
        return ErrorStatus[key]
    if RunningStatus.has(key):
        return RunningStatus[key]
    if AvailStatus.has(key):
        return AvailStatus[key]
    raise KeyError(status)
