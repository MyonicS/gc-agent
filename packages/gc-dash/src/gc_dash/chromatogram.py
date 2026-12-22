"""The last chromatogram of a setup, from Tiled, read only.

With the setup's ``agent-ro`` key, as the gateway's ``inspect`` reads. The
latest run is the one the setup started last (``start.setup``, newest
``start.time`` first), so a run in progress counts; its last injection, every
channel, through ``gc_ophyd.reading`` (the single read path, ADR-0004).
Nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd
from gc_ophyd.reading import get_trace, get_trace_metadata
from lab_agent_gate.instrument.inspect import RAW_ROOT, Inspector
from lab_agent_gate.tiled_ro import read_tiled_key
from tiled.queries import Key

# A run that has just started has no injection yet: look this far back for one.
RUNS_TO_TRY = 3
# A terminal shows a few hundred points across; the traces have tens of thousands.
POINTS = 2000


@dataclass(frozen=True)
class Chromatogram:
    run_uid: str
    tag: str | None
    row_key: int
    method: str | None
    injected: datetime | None
    traces: dict[str, tuple[np.ndarray, np.ndarray]]   # channel -> (minutes, signal), shortened
    units: dict[str, str | None]


def shorten(t: np.ndarray, signal: np.ndarray, points: int = POINTS) -> tuple[np.ndarray, np.ndarray]:
    """At most ``points`` points: the highest of each bin, so no narrow peak is lost.
    The bins cover the whole trace (some are one point longer), so the end is kept."""
    if signal.size <= points:
        return t, signal
    starts = np.linspace(0, signal.size, points, endpoint=False).astype(int)
    return t[starts], np.maximum.reduceat(signal, starts)


def channel_order(channels) -> list[str]:
    """TCD channels on top, then the others (as in the mockup)."""
    return sorted(channels, key=lambda c: (not c.startswith("TCD"), c))


class ChromatogramReader:
    def __init__(self, setup: str, tiled_uri: str | None, key_file, client=None):
        self.setup = setup
        self.tiled_uri = tiled_uri
        self.key_file = key_file
        self._client = client
        self._last: Chromatogram | None = None

    def client(self):
        if self._client is None:
            if not self.tiled_uri:
                raise RuntimeError(f"no LAB_AGENT_GATE_TILED_URI for {self.setup}")
            from tiled.client import from_uri

            self._client = from_uri(self.tiled_uri, api_key=read_tiled_key(self.key_file))
        return self._client

    def latest(self) -> Chromatogram | None:
        """The last injection of the setup's latest run with one; None if there is none.
        The traces are read again only when there is a newer injection."""
        client = self.client()
        runs = client.search(Key("start.setup") == self.setup).sort(("start.time", -1))
        for uid in runs.keys().head(RUNS_TO_TRY):
            try:
                node = client[RAW_ROOT][uid]
            except KeyError:
                continue          # no injection recorded yet
            channels = channel_order(node.keys())
            if not channels:
                continue
            rows = Inspector(client, None, self.setup).row_keys(node, channels[0])
            if not rows:
                continue
            if self._last and (self._last.run_uid, self._last.row_key) == (uid, rows[-1]):
                return self._last
            self._last = self._read(client, node, uid, channels, rows[-1])
            return self._last
        return None

    def injection(self, uid: str, row_key: int | None = None) -> Chromatogram | None:
        """One injection of one of this setup's runs (the last if ``row_key``
        is None), every channel; None if the run or the row isn't there or the
        run isn't this setup's."""
        client = self.client()
        try:
            if (client[uid].metadata.get("start") or {}).get("setup") != self.setup:
                return None
            node = client[RAW_ROOT][uid]
        except KeyError:
            return None
        channels = channel_order(node.keys())
        if not channels:
            return None
        rows = Inspector(client, None, self.setup).row_keys(node, channels[0])
        row = rows[-1] if row_key is None and rows else row_key
        if row not in rows:
            return None
        return self._read(client, node, uid, channels, row)

    def _read(self, client, node, uid: str, channels: list[str], row_key: int) -> Chromatogram:
        traces, units, meta = {}, {}, {}
        for channel in channels:
            t, signal = get_trace(node, channel, row_key)
            traces[channel] = shorten(np.asarray(t), np.asarray(signal))
            meta = get_trace_metadata(node, channel, row_key)
            units[channel] = meta.get("signal_unit")
        # The GC's own wall clock, stored without a zone (ns): shown as it is.
        injected = meta.get("injection_time")
        tag = (client[uid].metadata.get("start") or {}).get("tag")
        return Chromatogram(run_uid=uid, tag=tag, row_key=row_key, method=meta.get("method_id"),
                            injected=pd.Timestamp(injected).to_pydatetime() if injected else None,
                            traces=traces, units=units)
