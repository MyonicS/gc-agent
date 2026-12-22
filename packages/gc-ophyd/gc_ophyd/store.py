"""Door 2 -- device-side managed Zarr stores (raw chromatogram traces).

Two storage layouts, chosen per campaign by which store class the device is
constructed with (ADR-0004). The campaign container is stamped with a
``layout`` metadata tag, and consumers read through ``reading.py`` instead of
assuming a shape.

**Stacked** (``StackedChromatogramStore``) -- for fixed-method campaigns,
where every injection has the same length. The original ADR-0002 layout,
unchanged; every pre-existing campaign in Tiled is this layout:

    <root>/gc_raw/<campaign_key>/<channel>/
        signal          (n_injections, n_points)   dims=[injection, retention_time]
        retention_time  (n_points,)                fixed coordinate
        injection_time  (n_injections,)            grows in lockstep (epoch ns)
        row_key         (n_injections,)            grows in lockstep (== seq_num)

**Per-injection** (``PerInjectionChromatogramStore``) -- for method-
optimization campaigns, where the method (and so the trace length) changes
every cycle. One immutable 1-D array per injection, fully self-describing:

    <root>/gc_raw/<campaign_key>/<channel>/
        inj_00001       (n_points_1,)   dims=[retention_time]
        inj_00002       (n_points_2,)
        ...

    node metadata: units, channel, instrument, run_uid (invariant fields)
    plus row_key, n_points, sampling_rate_per_min, t0, injection_time,
    method_id, and (once set_method() has fetched them at least once)
    method_parameters -- a JSON string, not a nested dict, so it stays
    HDF5-exportable (per-injection facts). No stored retention axis -- it is
    reconstructed as ``t0 + arange(n_points)/rate`` (``reading.get_trace``).

Both stores expose the same interface used by ``GCDetector``:
``open_campaign(campaign_key, metadata) -> path``,
``append(channels, row_key) -> path``, and ``.path``.
"""

from __future__ import annotations

import math

import dask.array as da
import numpy as np
import pandas as pd

from .parsing import ChannelData

CAMPAIGN_KEY = "gc_raw"

LAYOUT_STACKED = "stacked"
LAYOUT_PER_INJECTION = "per_injection"


def _get_or_create_container(parent, key, metadata=None):
    try:
        return parent[key]
    except KeyError:
        return parent.create_container(key, metadata=metadata)


def _epoch_ns(injection_time) -> int:
    return int(pd.Timestamp(injection_time).value)


class _CampaignStore:
    """Shared campaign lifecycle for both layouts."""

    layout: str  # set by subclasses

    def __init__(self, client, minutes_per_chunk: float = 1.0):
        self.client = client
        self.minutes_per_chunk = minutes_per_chunk

        self._campaign_key: str | None = None
        self._container = None

    @property
    def path(self) -> str:
        """Catalog path of the open campaign, e.g. ``gc_raw/<run_uid>``."""
        assert self._campaign_key is not None, "open_campaign() first"
        return f"{CAMPAIGN_KEY}/{self._campaign_key}"

    def open_campaign(self, campaign_key: str, metadata: dict | None = None) -> str:
        """Create/open ``gc_raw/<campaign_key>`` and return its path.

        The container is stamped with this store's ``layout`` tag; reopening a
        campaign written in the *other* layout is refused (a stacked campaign
        must never grow per-injection nodes, and vice versa). A container with
        no tag is a pre-ADR-0004 campaign, which is always stacked.
        """
        campaign = _get_or_create_container(self.client, CAMPAIGN_KEY)
        container = _get_or_create_container(
            campaign, campaign_key, {"layout": self.layout, **(metadata or {})}
        )
        existing = container.metadata.get("layout", LAYOUT_STACKED)
        if existing != self.layout:
            raise ValueError(
                f"campaign {campaign_key!r} has layout {existing!r}; "
                f"this store writes {self.layout!r}"
            )
        self._container = container
        self._campaign_key = campaign_key
        self._reset()
        return self.path

    def _reset(self) -> None:  # per-layout append state
        pass

    def append(self, channels: dict[str, ChannelData], row_key: int) -> str:
        """Append one injection (all channels), stamped with ``row_key``."""
        assert self._container is not None, "open_campaign() before append()"
        for channel, cd in channels.items():
            self._append_channel(channel, cd, row_key)
        return self.path

    def _append_channel(self, channel: str, cd: ChannelData, row_key: int) -> None:
        raise NotImplementedError


class StackedChromatogramStore(_CampaignStore):
    """Append rows to per-channel stacked arrays (fixed-method campaigns).

    Every injection must have the same trace length and sampling rate per
    channel; a mismatch is refused loudly -- that campaign needs
    :class:`PerInjectionChromatogramStore` instead.
    """

    layout = LAYOUT_STACKED

    def _reset(self) -> None:
        # channel -> {"signal", "injection_time", "row_key", "rows",
        #             "n_points", "rate"}
        self._nodes: dict[str, dict] = {}

    def _col_chunk(self, cd: ChannelData) -> int:
        """Retention-axis chunk: ~`minutes_per_chunk` of points, snapped to a
        divisor of ``n_points``.

        Two constraints from ADR-0002 + a Tiled quirk:
        - never one chunk for the whole axis (else a 2-min query reads the whole
          trace), and
        - the chunk must **divide n_points evenly**. A partial final chunk is
          rounded up to a full chunk by ``patch(extend=True)``, which would
          silently pad the retention axis with zeros on every append.
        """
        n = int(cd.signal.size)
        target = max(1, int(round(cd.sampling_rate_per_min * self.minutes_per_chunk)))
        if target >= n:
            return n
        # divisor of n closest to the target window
        best = n
        i = 1
        while i * i <= n:
            if n % i == 0:
                for d in (i, n // i):
                    if abs(d - target) < abs(best - target):
                        best = d
            i += 1
        return best

    def _append_channel(self, channel: str, cd: ChannelData, row_key: int):
        epoch_ns = _epoch_ns(cd.per_injection_meta["injection_time"])

        if channel not in self._nodes:
            self._create_channel(channel, cd, row_key, epoch_ns)
            return

        node = self._nodes[channel]
        # The stacked layout cannot hold varying traces: rows share one width
        # and one retention axis. A different method (length/rate) means this
        # is a method-optimization campaign -> wrong store.
        #
        # sampling_rate_per_min is derived from the instrument's own recorded
        # per-point timestamps (parsing._sampling_rate_per_min), which carry
        # sub-microsecond acquisition jitter -- two real injections of the
        # *same* method never come back bit-identical, so this must be a
        # tolerant comparison, not `!=`. n_points is an exact point count and
        # stays an exact check.
        if int(cd.signal.size) != node["n_points"] or not math.isclose(
            cd.sampling_rate_per_min, node["rate"], rel_tol=1e-6
        ):
            raise ValueError(
                f"{channel}: injection row_key={row_key} has "
                f"{cd.signal.size} pts @ {cd.sampling_rate_per_min}/min, but this "
                f"stacked campaign holds {node['n_points']} pts @ {node['rate']}/min. "
                "Varying trace lengths need PerInjectionChromatogramStore."
            )
        row = node["rows"]
        node["signal"].patch(
            cd.signal.reshape(1, -1).astype("float64"),
            offset=(row, 0),
            extend=True,
        )
        node["injection_time"].patch(
            np.array([epoch_ns], dtype="int64"), offset=(row,), extend=True
        )
        node["row_key"].patch(
            np.array([row_key], dtype="int64"), offset=(row,), extend=True
        )
        node["rows"] = row + 1

    def _create_channel(self, channel: str, cd: ChannelData, row_key: int, epoch_ns: int):
        container = self._container.create_container(channel)
        col_chunk = self._col_chunk(cd)

        # signal: first row as a dask array chunked on BOTH axes (ADR-0002).
        first_row = cd.signal.reshape(1, -1).astype("float64")
        signal = container.write_array(
            da.from_array(first_row, chunks=(1, col_chunk)),
            key="signal",
            dims=["injection", "retention_time"],
            metadata=self._node_metadata(cd),
        )
        # fixed retention-time coordinate (stored once), matched chunking.
        container.write_array(
            da.from_array(cd.retention_time.astype("float64"), chunks=(col_chunk,)),
            key="retention_time",
            dims=["retention_time"],
            metadata={"units": cd.invariant_meta["time_unit"]},
        )
        # growing per-injection coordinates (drift protection, ADR-0002).
        injection_time = container.write_array(
            np.array([epoch_ns], dtype="int64"),
            key="injection_time",
            dims=["injection"],
            # the GC PC's wall clock, which has no zone; labelled "(UTC)" until 2026-12-22
            metadata={"units": "nanoseconds since 1970-01-01 00:00, in the GC's local time"},
        )
        row_key_arr = container.write_array(
            np.array([row_key], dtype="int64"),
            key="row_key",
            dims=["injection"],
            metadata={"note": "matches primary-stream event seq_num"},
        )
        self._nodes[channel] = {
            "signal": signal,
            "injection_time": injection_time,
            "row_key": row_key_arr,
            "rows": 1,
            "n_points": int(cd.signal.size),
            "rate": cd.sampling_rate_per_min,
        }

    def _node_metadata(self, cd: ChannelData) -> dict:
        """Invariant fields -> searchable JSON node metadata (ADR-0002)."""
        meta = dict(cd.invariant_meta)
        meta["run_uid"] = self._campaign_key
        return meta


class PerInjectionChromatogramStore(_CampaignStore):
    """One immutable 1-D array per injection (method-optimization campaigns).

    Trace lengths may differ every cycle; each node is self-describing, and
    the retention axis is reconstructed from metadata (``t0`` + rate) rather
    than stored.
    """

    layout = LAYOUT_PER_INJECTION

    @staticmethod
    def node_key(row_key: int) -> str:
        return f"inj_{row_key:05d}"

    def _append_channel(self, channel: str, cd: ChannelData, row_key: int):
        container = _get_or_create_container(self._container, channel)
        key = self.node_key(row_key)
        try:
            container[key]
        except KeyError:
            pass
        else:
            raise ValueError(
                f"{channel}/{key} already exists; injections are write-once"
            )

        n = int(cd.signal.size)
        target = max(1, int(round(cd.sampling_rate_per_min * self.minutes_per_chunk)))
        # write-once array: a partial last chunk is fine (no extend/re-pad).
        chunk = min(n, target)

        metadata = dict(cd.invariant_meta)
        metadata.update(
            run_uid=self._campaign_key,
            row_key=int(row_key),
            n_points=n,
            sampling_rate_per_min=cd.sampling_rate_per_min,
            t0=float(cd.retention_time[0]),
            injection_time=_epoch_ns(cd.per_injection_meta["injection_time"]),
            method_id=cd.per_injection_meta.get("method_id")
            or cd.invariant_meta.get("method_id"),
        )
        # Omitted (not set to None) when absent: a None-valued node metadata
        # attribute breaks Tiled's HDF5 export (h5py can't store it) -- see
        # the 2026-08 instrument-field incident. Only present once set_method()
        # has actually fetched parameters at least once.
        method_parameters = cd.per_injection_meta.get("method_parameters")
        if method_parameters is not None:
            metadata["method_parameters"] = method_parameters
        container.write_array(
            da.from_array(cd.signal.astype("float64"), chunks=(chunk,)),
            key=key,
            dims=["retention_time"],
            metadata=metadata,
        )


# Backwards-compatible name: existing imports and campaigns predate ADR-0004
# and are all the stacked layout.
ChromatogramStore = StackedChromatogramStore

# Canonical layout-name -> store-class map, shared by GCDetector.set_storage()
# and config.py's load_device() so both pick a store the same way.
STORE_CLASSES: dict[str, type[_CampaignStore]] = {
    LAYOUT_STACKED: StackedChromatogramStore,
    LAYOUT_PER_INJECTION: PerInjectionChromatogramStore,
}
