"""Bran's December campaign as tables for the fit.

    uv run python fit/december.py

``2026-12-09-calibration-bottle``: the calibration bottle at split ratio 4,
114 injections on 9 to 11 December 2026, half of them with a molsieve
window. The campaign's GC agent integrated and assigned the peaks, with the
operator's review; its tables are read as they are (``raw_data.py``).
Writes to ``tables/``

- ``methods_december.jsonl``: each injection's method, as ``methods.jsonl``;
- ``peaks_december.csv``: each found peak: the path it took, its apex, its
  width at half height (min), its tailing at a tenth of the height (back over
  front) and its area (signal × s);
- ``baselines_december.csv``, ``noise_december.csv``: the baseline every
  0.25 min and the noise of the runs without a window, as ``extract.py`` does
  for October's.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

import peaks as P
import raw_data
from paths import TABLES

CAMPAIGN = "2026-12-09-calibration-bottle"
ON_MOLSIEVE = {"He", "Ar", "N2", "CO", "CH4"}  # in a run with a window; it was set so that they all are


def rows_of(row: dict, name: str, fields: list[str]) -> list[dict]:
    """The table's flattened list ``name.0.field``, ``name.1.field``, ... as dicts."""
    out = []
    while pd.notna(row.get(f"{name}.{len(out)}.{fields[0]}")):
        out.append({f: float(row[f"{name}.{len(out)}.{f}"]) for f in fields})
    return out


def program(row: dict, name: str, initial: str, final: str) -> dict:
    return {initial: float(row[f"{name}.{initial}"]), "initial_hold": float(row[f"{name}.initial_hold"]),
            "ramps": rows_of(row, f"{name}.ramps", ["rate", final, "hold_time"])}


def parameters(row: dict) -> dict:
    """The part of the method read-back that ``gc_sim.method.conditions`` reads."""
    return {
        "oven": program(row, "oven", "initial_temp", "final_temp"),
        "inlets": [{"inlet": 1, "split_ratio": float(row["inlets.0.split_ratio"]),
                    "pressure_bar": program(row, "inlets.0.pressure_bar", "initial_value", "final_value")}],
        "valve_events": rows_of(row, "valve_events", ["time", "position", "value"]),
        "gas_sampling_valve": {name: float(row[f"gas_sampling_valve.{name}"])
                               for name in ("load_time", "inject_time")},
        "aux_pressures": [{"aux": 3, "pressure_bar": program(row, "aux_pressures.2.pressure_bar",
                                                             "initial_value", "final_value")}],
    }


def baselines(keys) -> tuple[pd.DataFrame, pd.DataFrame]:
    levels, noises = [], []
    for uid, row in sorted(keys):
        for channel in ("FID1B", "TCD2C"):
            t, signal = raw_data.trace("december", uid, row, channel)
            own = {"uid": uid, "row": row, "channel": channel}
            grid = np.arange(0.0, t[-1], 0.25)
            base = np.interp(grid, t, P.als_baseline(P.smooth(signal), lam=1e5))
            levels += [{**own, "t": round(float(a), 3), "baseline": round(float(b), 4)} for a, b in zip(grid, base)]
            level, ripple, noise = P.ripple_and_noise(t, signal)
            noises.append({**own, "noise": round(float(np.percentile(noise, 25)), 5),
                           "ripple_slope": round(float(np.polyfit(level, ripple, 1)[0]), 6)})
    return pd.DataFrame(levels), pd.DataFrame(noises)


def main() -> None:
    TABLES.mkdir(exist_ok=True)
    table = raw_data.table("december/injections")
    table = table.drop_duplicates(["run_uid", "row"])
    runs = [{"uid": r["run_uid"], "row": int(r["row"]), "campaign": CAMPAIGN, "tag": r["tag"],
             "method": r["method_id"], "parameters": parameters(r)} for r in table.to_dict("records")]
    (TABLES / "methods_december.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs))

    switched = {(r["uid"], r["row"]) for r in runs
                if any(e["position"] == 3 and e["value"] == 0 for e in r["parameters"]["valve_events"])}
    peaks = raw_data.table("december/assignments")
    peaks = peaks[(peaks.status == "found") & ~peaks.compound.str.startswith("unknown")]
    lost = raw_data.table("december/exclude_area")  # CH4 the window did not catch in full
    peaks = peaks.merge(lost[["run_uid", "row", "channel", "compound"]].assign(lost=True), how="left")
    peaks.loc[peaks.lost.eq(True), "area"] = float("nan")
    out = pd.DataFrame({
        "uid": peaks.run_uid, "row": peaks.row, "channel": peaks.channel, "compound": peaks.compound,
        "path": ["molsieve" if (u, r) in switched and c in ON_MOLSIEVE else "bypass"
                 for u, r, c in zip(peaks.run_uid, peaks.row, peaks.compound)],
        "t": peaks.t_min, "width": peaks.width_min, "tailing": peaks.tailing,
        "area": (60 * peaks.area).round(4),
    })
    out.to_csv(TABLES / "peaks_december.csv", index=False)
    levels, noises = baselines({(r["uid"], r["row"]) for r in runs} - switched)
    levels.to_csv(TABLES / "baselines_december.csv", index=False)
    noises.to_csv(TABLES / "noise_december.csv", index=False)
    print(f"{len(runs)} injections, {len(switched)} with a window, {len(out)} peaks")


if __name__ == "__main__":
    main()
