"""Collect the raw data of the fit into ``data/gc-sim-fit-data.h5``, the file to upload.

    uv run python fit/collect_data.py

For the lab only: it reads the lab's Tiled (with the read-only key) and Bran's
campaign folder, and writes neither. Everyone else downloads the file
(``data/README.md``). Writes the file's checksum to ``data.sha256`` too.

- October: the runs of ``runs.csv`` and ``runs_molsieve.csv`` that the fit uses.
- December: its campaign, with the peaks the agent assigned and the operator reviewed.

The layout is the one of ``gc-agent export``'s ``data.h5`` (a table is a group
with a dataset per column, a trace a group with ``retention_time`` and
``signal``), once for each of the two periods.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

from extract import wanted_runs
from lab_agent_gate.campaign_data import trace_key, write_table, write_trace
from paths import CHECKSUM, RAW

CAMPAIGN = Path("/srv/gc-agent/data/bran/scratch/campaigns/2026-12-09-calibration-bottle")
CHANNELS = {"FID1B": "pA", "TCD2C": "25 µV"}


def october_from_tiled():
    """Each run of October with its method read-back (JSON), its time and its traces."""
    from gc_ophyd.reading import get_trace, get_trace_metadata
    from lab_agent_gate.tiled_ro import read_only_client

    client = read_only_client()
    for r in wanted_runs():
        node, row = client["gc_raw"][r["uid"]], int(r["row"])
        meta = get_trace_metadata(node, "FID1B", row)
        yield (r, json.dumps(json.loads(meta["method_parameters"])), int(meta["injection_time"]),
               {channel: get_trace(node, channel, row) for channel in CHANNELS})


def write_october(group: h5py.Group, runs) -> None:
    rows = []
    for r, parameters, injected, traces in runs:
        rows.append({"run_uid": r["uid"], "row": int(r["row"]), "campaign": r["campaign"], "tag": r["tag"],
                     "method_id": r["method"], "injection_time": injected, "method_parameters": parameters})
        for channel, (t, signal) in traces.items():
            write_trace(group, r["uid"], channel, int(r["row"]), t, signal, {"signal_unit": CHANNELS[channel]})
    write_table(group.create_group("injections"), pd.DataFrame(rows))


def write_december(group: h5py.Group) -> None:
    table = pd.read_csv(next(CAMPAIGN.glob("cache/*/injections.csv")), low_memory=False)
    keys = []
    for r in table.itertuples():
        z = np.load(CAMPAIGN / r.trace_path)
        write_trace(group, r.run_uid, r.channel, r.row, z["retention_time"], z["signal"],
                    {"signal_unit": r.signal_unit})
        keys.append(trace_key(r.run_uid, r.channel, r.row))
    write_table(group.create_group("injections"), table.assign(trace_path=keys))
    for name, path in (("assignments", "assignments.csv"), ("exclude_area", "model/exclude_area.csv")):
        write_table(group.create_group(name), pd.read_csv(CAMPAIGN / path))


def main() -> None:
    RAW.parent.mkdir(exist_ok=True)
    partial = RAW.with_suffix(".partial")
    with h5py.File(partial, "w") as f:
        f.attrs["title"] = "The calibration-bottle runs on the GC Bran that gc-sim is fitted to"
        write_october(f.create_group("october"), october_from_tiled())
        write_december(f.create_group("december"))
    partial.replace(RAW)
    CHECKSUM.write_text(f"{hashlib.sha256(RAW.read_bytes()).hexdigest()}  {RAW.name}\n")
    print(f"wrote {RAW}, {RAW.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
