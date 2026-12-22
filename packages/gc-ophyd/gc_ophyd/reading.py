"""The single read path for raw chromatograms (ADR-0004).

Campaigns come in two layouts (see ``store.py``): *stacked* (fixed-method,
one 2-D array per channel) and *per-injection* (method-optimization, one 1-D
array per injection). The campaign container's ``layout`` metadata tag says
which; a container with no tag predates ADR-0004 and is stacked.

**Consumers never assume a layout** -- the calculator, notebooks, and the
recommendation stage all read through these helpers.
"""

from __future__ import annotations

import numpy as np

from .store import LAYOUT_PER_INJECTION, LAYOUT_STACKED, PerInjectionChromatogramStore


def get_layout(campaign_node) -> str:
    """The campaign's storage layout (``"stacked"`` or ``"per_injection"``)."""
    return campaign_node.metadata.get("layout", LAYOUT_STACKED)


def _stacked_row_index(channel_node, row_key: int) -> int:
    """Dereference by explicit row_key, never 'latest row' (drift-proof)."""
    row_keys = channel_node["row_key"].read()
    matches = np.flatnonzero(row_keys == row_key)
    if matches.size != 1:
        raise LookupError(f"row_key {row_key} found {matches.size} times")
    return int(matches[0])


def get_trace(campaign_node, channel: str, row_key: int) -> tuple[np.ndarray, np.ndarray]:
    """One injection's full chromatogram as ``(retention_time, signal)``.

    Exactly the acquired trace in both layouts -- no padding, no trimming
    needed by the caller.
    """
    channel_node = campaign_node[channel]
    if get_layout(campaign_node) == LAYOUT_STACKED:
        idx = _stacked_row_index(channel_node, row_key)
        # One-row rectangle: a server-side range slice, only this row
        # crosses the wire.
        signal = channel_node["signal"][idx : idx + 1, :][0]
        retention_time = channel_node["retention_time"].read()
        return retention_time, signal
    node = channel_node[PerInjectionChromatogramStore.node_key(row_key)]
    signal = node.read()
    meta = node.metadata
    retention_time = float(meta["t0"]) + np.arange(int(meta["n_points"])) / float(
        meta["sampling_rate_per_min"]
    )
    return retention_time, signal


def get_trace_metadata(campaign_node, channel: str, row_key: int) -> dict:
    """The metadata describing one injection's trace (units, method_id, ...).

    Stacked: the channel's ``signal`` node metadata (campaign-invariant).
    Per-injection: that injection's own node metadata.
    """
    channel_node = campaign_node[channel]
    if get_layout(campaign_node) == LAYOUT_STACKED:
        return dict(channel_node["signal"].metadata)
    key = PerInjectionChromatogramStore.node_key(row_key)
    return dict(channel_node[key].metadata)


def get_window(
    campaign_node,
    channel: str,
    t_start: float,
    t_stop: float,
    row_keys: list[int],
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Retention-time window ``[t_start, t_stop]`` for several injections.

    Returns ``{row_key: (retention_time, signal)}``. An injection that ended
    before ``t_start`` contributes empty arrays.
    """
    out: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    channel_node = campaign_node[channel]
    if get_layout(campaign_node) == LAYOUT_STACKED:
        retention_time = channel_node["retention_time"].read()
        i0, i1 = np.searchsorted(retention_time, [t_start, t_stop])
        for row_key in row_keys:
            idx = _stacked_row_index(channel_node, row_key)
            signal = channel_node["signal"][idx : idx + 1, i0:i1][0]
            out[row_key] = (retention_time[i0:i1], signal)
        return out
    for row_key in row_keys:
        node = channel_node[PerInjectionChromatogramStore.node_key(row_key)]
        meta = node.metadata
        t0, rate = float(meta["t0"]), float(meta["sampling_rate_per_min"])
        n = int(meta["n_points"])
        i0 = int(np.clip(np.ceil((t_start - t0) * rate), 0, n))
        i1 = int(np.clip(np.ceil((t_stop - t0) * rate), 0, n))
        signal = node[i0:i1] if i1 > i0 else np.empty(0)
        out[row_key] = (t0 + np.arange(i0, i1) / rate, signal)
    return out
