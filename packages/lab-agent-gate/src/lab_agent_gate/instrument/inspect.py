"""`inspect`: read-only views of Tiled for the agent (docs/agent/gateway.md).

Runs gateway-side because the gateway holds the Tiled key. Anything larger
than a summary is written as a file into the exchange directory (mounted
read-only into the agent container) and only the path plus a short summary
crosses the socket. Uses the single read path (``gc_ophyd.reading``,
ADR-0004); never assumes a storage layout.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from gc_ophyd.reading import get_layout, get_trace, get_trace_metadata
from gc_ophyd.store import LAYOUT_STACKED

from .._files import now_iso

RAW_ROOT = "gc_raw"
_INJ = re.compile(r"^inj_(\d+)$")


class InspectError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in s)


def primary_table(run_node):
    """A Bluesky run's ``primary`` stream as a DataFrame, one row per event
    (``seq_num``, ``time``, the data keys). KeyError if the run has none."""
    return stream_table(run_node, "primary")


def stream_table(run_node, name: str):
    """One event stream of a Bluesky run as a DataFrame, one row per event.
    KeyError if the run has no such stream, or it has no table."""
    stream = run_node[name]
    try:
        table = stream.base["internal"]      # TiledWriter composite layout
    except AttributeError:
        table = stream["internal"]           # plain container (tests)
    return table.read()


def row_keys(campaign_node, channel: str) -> list[int]:
    """The row keys of a run's injections on one channel, oldest first, in either layout."""
    try:
        ch = campaign_node[channel]
    except KeyError:
        raise InspectError("no_such_channel", f"channel {channel!r} not in run") from None
    if get_layout(campaign_node) == LAYOUT_STACKED:
        return [int(x) for x in ch["row_key"].read()]
    keys = []
    for k in ch.keys():
        m = _INJ.match(k)
        if m:
            keys.append(int(m.group(1)))
    return sorted(keys)


class Inspector:
    """``setup``: the setup whose runs this inspector shows. Every setup
    writes into the same Tiled catalog, so the gateway passes its own; a run
    another setup recorded is then not listed and not read. ``None`` shows
    every run (development, and the agent's own Python)."""

    def __init__(self, client, exchange_dir: Path, setup: str | None = None):
        self.client = client
        self.exchange_dir = exchange_dir
        self.setup = setup

    # ---- discovery ---------------------------------------------------------

    def _raw(self):
        try:
            return self.client[RAW_ROOT]
        except KeyError:
            raise InspectError("no_raw_store", f"no '{RAW_ROOT}' container in Tiled") from None

    def _campaign(self, run_uid: str):
        try:
            return self._raw()[run_uid]
        except KeyError:
            raise InspectError("no_such_run", f"run {run_uid!r} has no raw traces") from None

    def row_keys(self, campaign_node, channel: str) -> list[int]:
        return row_keys(campaign_node, channel)

    def _start(self, run_uid: str) -> dict:
        """The run's Bluesky start document if it is in the catalog; else {}."""
        try:
            return self.client[run_uid].metadata.get("start", {}) or {}
        except Exception:  # not a Bluesky run, or catalog lookup unsupported
            return {}

    def _start_metadata(self, run_uid: str) -> dict:
        md = self._start(run_uid)
        keep = ("plan_name", "tag", "channel", "time", "max_injections")
        return {k: md[k] for k in keep if k in md}

    def _is_ours(self, run_uid: str) -> bool:
        return self.setup is None or self._start(run_uid).get("setup") == self.setup

    def _check_ours(self, run_uid: str) -> None:
        if not self._is_ours(run_uid):
            raise InspectError("other_setup",
                               f"run {run_uid!r} was not recorded by setup {self.setup!r}")

    def runs(self, limit: int = 20) -> list[dict]:
        out = []
        for uid in self._raw().keys():
            if not self._is_ours(uid):
                continue
            node = self._raw()[uid]
            channels = list(node.keys())
            n = 0
            last_t = None
            if channels:
                rk = self.row_keys(node, channels[0])
                n = len(rk)
                if rk and get_layout(node) == LAYOUT_STACKED:
                    last_t = int(node[channels[0]]["injection_time"].read()[-1])
                elif rk:
                    last_t = get_trace_metadata(node, channels[0], rk[-1]).get("injection_time")
            out.append({"run_uid": uid, "layout": get_layout(node), "channels": channels,
                        "n_injections": n, "last_injection_time": last_t,
                        **self._start_metadata(uid)})
        out.sort(key=lambda r: (r["last_injection_time"] or 0), reverse=True)
        return out[:limit]

    # ---- data -> exchange files ------------------------------------------

    def trace(self, run_uid: str, channel: str, row_key: int | None = None) -> dict:
        self._check_ours(run_uid)
        node = self._campaign(run_uid)
        keys = self.row_keys(node, channel)
        if not keys:
            raise InspectError("empty_channel", f"{channel} has no injections")
        if row_key is None:
            row_key = keys[-1]
        if row_key not in keys:
            raise InspectError("no_such_row", f"row_key {row_key} not in {keys[:5]}..{keys[-1]}")
        rt, sig = get_trace(node, channel, row_key)
        meta = get_trace_metadata(node, channel, row_key)
        out_dir = self.exchange_dir / _safe(run_uid)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{_safe(channel)}_{row_key:05d}"
        npz = out_dir / f"{stem}.npz"
        np.savez(npz, retention_time=rt, signal=sig)
        (out_dir / f"{stem}.json").write_text(json.dumps(
            {k: (v if isinstance(v, (str, int, float, bool)) or v is None else str(v))
             for k, v in meta.items()}, indent=2) + "\n")
        i_max = int(np.argmax(sig)) if sig.size else 0
        return {
            "path": str(npz), "metadata_path": str(out_dir / f"{stem}.json"),
            "run_uid": run_uid, "channel": channel, "row_key": row_key,
            "n_points": int(sig.size),
            "t_min": float(rt[0]) if rt.size else None, "t_max": float(rt[-1]) if rt.size else None,
            "signal_min": float(sig.min()) if sig.size else None,
            "signal_max": float(sig.max()) if sig.size else None,
            "t_at_max": float(rt[i_max]) if rt.size else None,
            "method_id": meta.get("method_id"), "signal_unit": meta.get("signal_unit"),
            "load_hint": "np.load(path) -> arrays 'retention_time', 'signal'",
        }
