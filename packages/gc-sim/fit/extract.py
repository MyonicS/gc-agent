"""Bran's calibration-bottle runs as tables: which peak is which compound,
the method of each run, and its baselines.

    uv run python fit/extract.py

Reads October's raw data (``raw_data.py``). Writes to ``tables/``:
  methods.jsonl   one line per run: the method read-back stored with its trace
  peaks.csv       one row per peak assigned by elution order: the retention fit
  peaks_small.csv the C2-C4 on the TCD, where they are small, each with its
                  area on the FID (for their responses)
  baselines.csv   each trace's baseline every 0.25 min
  noise.csv       each trace's white noise, and its 5 Hz ripple against the level
  peaks_molsieve.csv  the molsieve campaign's runs with a window: one row per
                  peak, with the path it took (molsieve or bypass)
  steps.csv       in those runs, each detector's baseline step when the window
                  opens (the flow through the detectors changes)

Baselines and noise come from the runs in bypass mode only (V3 ON throughout).

By elution order: on the FID the seven hydrocarbons come in a fixed order, and
the backflush cuts them from the heavy end, so a run shows CH4, then the
C2 pair, the C3 pair, the C4 pair; a run whose peak count does not fit that
pattern is left out. On the TCD the largest peak is CO, Ar+N2 the peak just
before it, He a small one before that; CH4 sits at the FID's CH4, CO2 is the
largest peak between CH4 and ethene.

By the window, in a run that opens one (V3 OFF from t_open to t_close),
leaving out the valves' spikes at either edge: on the TCD the three large
peaks after t_open are Ar, N2 and CO, the molsieve's order (CH4 is a small
TCD peak, at the FID's); He that went through the molsieve is a small peak
before Ar; CO2, through the bypass, the largest of the rest after t_close.
On the FID, CH4 off the molsieve is the largest narrow peak after t_close
(the C2+ are wider); a CH4 peak just after t_close is the part of its band
that left Plot-Q after the window closed.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

import peaks as P
import raw_data
from gc_sim.method import conditions
from paths import TABLES

HERE = Path(__file__).parent
FID_ORDER = ["CH4", "C2H4", "C2H6", "C3H6", "C3H8", "1-C4H8", "n-C4H10"]
TCD_COMPOUNDS = ["He", "N2", "CO", "CH4", "CO2"]
PROMINENCE = {"FID1B": 2.0, "TCD2C": 0.3}
SAME_TIME_MIN = 0.02  # a C2+ on the TCD is this close to itself on the FID
MAX_HALF_WIDTHS_S = 20.0  # wider than this is a baseline bump, not a peak (ethane at 35 °C: 18 s)
# By order, a peak counts when it is at least this share of the run's
# largest FID peak: what the backflush only partly cut is left out.
# In the molsieve campaign the sample carried several times the bottle's
# CH4 (the lines' earlier gas), so there the C2+ are measured against the
# largest peak after CH4.
FID_MIN_SHARE = 0.15
INFLATED_CH4 = {"molsieve_calibration"}
# Voided by the operator (started without approval; the gas had not settled):
# its areas are a fifth of the repeat's. And the molsieve campaign's first
# run: a blank (nothing injected) and a canary after a purge that ran
# without gas.
LEFT_OUT = {"s1canary_001", "phaseA1_001"}
# Runs whose FID peaks elution order cannot name: two peaks of the line's
# earlier gas (7.87 and 8.29 min, of equal size) come before the C3s, so by
# order they would be the C3s and the C3s the C4s.
FID_NOT_BY_ORDER = {("phaseA3_005", "9")}


def wanted_runs() -> list[dict]:
    """Every calibration-bottle run of both campaigns, as the run lists name it."""
    runs = []
    for name in ("runs.csv", "runs_molsieve.csv"):
        with open(HERE / name) as f:
            runs += [r for r in csv.DictReader(f) if r["gas"] == "calib" and r["tag"] not in LEFT_OUT]
    return runs


def calibration_runs() -> list[dict]:
    """The same, each with its traces and its method read-back."""
    table = raw_data.table("october/injections")
    read_back = {(r.run_uid, r.row): r.method_parameters for r in table.itertuples()}
    runs = wanted_runs()
    for r in runs:
        r["traces"] = {ch: raw_data.trace("october", r["uid"], r["row"], ch) for ch in ("FID1B", "TCD2C")}
        r["parameters"] = json.loads(read_back[r["uid"], int(r["row"])])
    return runs


def switched(r: dict) -> bool:
    """V3 goes OFF: the run has a molsieve window."""
    return any(e["position"] == 3 and e["value"] == 0 for e in r["parameters"]["valve_events"])


def narrow(peaks: list[dict]) -> list[dict]:
    return [p for p in peaks if (p["w_front"] + p["w_back"]) * 60 < MAX_HALF_WIDTHS_S]


def by_order_fid(peaks: list[dict], inflated_ch4: bool = False) -> dict[str, dict] | None:
    found = [p for p in narrow(peaks) if p["t"] > 0.85]
    if not found:
        return None
    top = max(p["height"] for p in found)
    found = [p for p in found if p["height"] >= FID_MIN_SHARE * top]
    if inflated_ch4:
        ch4 = max(found, key=lambda p: p["height"])
        later = [p for p in narrow(peaks) if p["t"] > ch4["t"]]
        top = max((p["height"] for p in later), default=0.0)
        found = [ch4] + [p for p in later if p["height"] >= FID_MIN_SHARE * top]
    if len(found) not in (1, 3, 5, 7):
        return None
    named = dict(zip(FID_ORDER, found))
    # Within each pair the alkene (0.05 %) is the smaller peak.
    for alkene, alkane in (("C2H4", "C2H6"), ("C3H6", "C3H8"), ("1-C4H8", "n-C4H10")):
        if alkene in named and named[alkene]["area"] > named[alkane]["area"]:
            return None
    return named


def by_order_tcd(peaks: list[dict], fid: dict[str, dict]) -> dict[str, dict]:
    found = narrow(peaks)
    co = max(found, key=lambda p: p["height"])
    named = {"CO": co}
    before = [p for p in found if co["t"] - 0.06 < p["t"] < co["t"] and p["height"] > 100]
    if before:
        named["N2"] = before[-1]
    first = named.get("N2", co)["t"]
    he = [p for p in found if first - 0.15 < p["t"] < first - 0.01 and p["height"] < 50]
    if he:
        named["He"] = he[-1]
    if "CH4" in fid:
        ch4 = [p for p in found if abs(p["t"] - fid["CH4"]["t"]) < 0.01]
        if ch4:
            named["CH4"] = ch4[0]
        if "C2H4" in fid:
            between = [p for p in found if fid["CH4"]["t"] + 0.02 < p["t"] < fid["C2H4"]["t"] - 0.02]
            if between:
                named["CO2"] = max(between, key=lambda p: p["height"])
    return named


EDGE_MIN = (-0.02, 0.08)  # min around a valve switch where its spike is, not a peak
LARGE_TCD = 60.0  # Ar, N2 and CO on the TCD: 5-20 % of the sample
NARROW_S = 6.0  # CH4 off the molsieve: its half widths add to less (the C2+: 7 s and more)
JUST_AFTER = 0.15  # min after t_close: where CH4 that missed the window comes
MISSED_MIN = 10.0  # pA: smaller is the baseline settling after the switch


CO2_SHIFT = (-0.02, 0.25)  # min: CO2 in molsieve mode against its twin (the window slows Plot-Q)


def piecewise_baseline(t: np.ndarray, y: np.ndarray, window: tuple[float, float]) -> np.ndarray:
    """A baseline fitted between the valve switches: each switch steps the
    baseline, which one smooth baseline over the whole trace cannot follow."""
    base = np.empty_like(y)
    edges = [0, *np.searchsorted(t, window), t.size]
    for lo, hi in zip(edges[:-1], edges[1:]):
        base[lo:hi] = P.als_baseline(y[lo:hi], lam=1e5)
    return base


def twin_of(r: dict, bypass: list[dict]) -> dict | None:
    """The bypass-mode run with the same start, oven ramps and AUX 3."""
    def key(params):
        oven, inlet = params["oven"], params["inlets"][0]["pressure_bar"]
        aux = [a["pressure_bar"]["initial_value"] for a in params.get("aux_pressures", []) if a["aux"] == 3]
        return (oven["initial_temp"], tuple(x["rate"] for x in oven["ramps"]), inlet["initial_value"],
                round(aux[0], 3) if aux else None)
    same = [b for b in bypass if key(b["parameters"]) == key(r["parameters"])]
    return same[0] if same else None


def window_step(t: np.ndarray, y: np.ndarray, window: tuple[float, float]) -> float:
    """How far the baseline steps when the window opens: its level early in
    the window (after the switch's spike, before t_close) less its level just
    before. Nothing the FID sees leaves Plot-Q that early in the window."""
    t_open, t_close = window
    before = (t > t_open - 0.15) & (t < t_open - 0.01)
    inside = (t > t_open + 0.05) & (t < min(t_open + 0.3, t_close - 0.02))
    return float(np.median(y[inside]) - np.median(y[before]))


def twin_co2_time(peaks: list[dict], tcd: dict[str, dict]) -> float | None:
    """CO2 on the TCD of a bypass run, for its twin: as assigned, else the
    largest peak 0.3-1.6 min after CO (where it is in every run of the
    molsieve campaign; CH4 between them is small on the TCD)."""
    if "CO2" in tcd:
        return tcd["CO2"]["t"]
    after = [p for p in narrow(peaks) if tcd["CO"]["t"] + 0.3 < p["t"] < tcd["CO"]["t"] + 1.6]
    return max(after, key=lambda p: p["height"])["t"] if after else None


def by_window(tcd: list[dict], fid: list[dict], window: tuple[float, float],
              twin_co2: float | None) -> list[tuple]:
    """(channel, compound, path, peak) for a run with a window; CO2 only near
    where it came in the twin (else it is hidden under the molsieve's peaks)."""
    t_open, t_close = window

    def away_from_switches(found):
        return [p for p in narrow(found)
                if not any(e + EDGE_MIN[0] <= p["t"] <= e + EDGE_MIN[1] for e in window)]

    tcd, fid = away_from_switches(tcd), away_from_switches(fid)
    named = []
    large = [p for p in tcd if p["t"] > t_open and p["height"] >= LARGE_TCD][:3]
    if len(large) < 3:
        return named
    named += [("TCD2C", name, "molsieve", p) for name, p in zip(("Ar", "N2", "CO"), large)]
    rest = [p for p in tcd if p["t"] > t_close and p not in large]
    later = [p for p in fid if p["t"] > t_close + JUST_AFTER
             and (p["w_front"] + p["w_back"]) * 60 < NARROW_S]
    if later:
        ch4 = max(later, key=lambda p: p["height"])
        named.append(("FID1B", "CH4", "molsieve", ch4))
        on_tcd = [p for p in rest if abs(p["t"] - ch4["t"]) < 0.01]
        if on_tcd:
            named.append(("TCD2C", "CH4", "molsieve", on_tcd[0]))
        rest = [p for p in rest if p not in on_tcd]
    near = [] if twin_co2 is None else \
        [p for p in rest if twin_co2 + CO2_SHIFT[0] <= p["t"] <= twin_co2 + CO2_SHIFT[1]]
    if near:
        co2 = max(near, key=lambda p: p["height"])
        named.append(("TCD2C", "CO2", "bypass", co2))
        tcd = [p for p in tcd if p is not co2]
    he = [p for p in tcd if t_open + EDGE_MIN[1] < p["t"] < large[0]["t"] - 0.1]
    if he:
        named.append(("TCD2C", "He", "molsieve", max(he, key=lambda p: p["height"])))
    missed = [p for p in fid if t_close < p["t"] <= t_close + JUST_AFTER and p["height"] >= MISSED_MIN]
    if missed:
        named.append(("FID1B", "CH4", "bypass", max(missed, key=lambda p: p["height"])))
    return named


def small_on_tcd(peaks: list[dict], fid: dict[str, dict]) -> dict[str, dict]:
    """The C2+ on the TCD, where they are small: the gas passes both detectors,
    so each is at its time on the FID."""
    named = {}
    for name in FID_ORDER[1:]:
        near = [p for p in narrow(peaks) if name in fid and abs(p["t"] - fid[name]["t"]) < SAME_TIME_MIN]
        if near:
            named[name] = min(near, key=lambda p: abs(p["t"] - fid[name]["t"]))
    return named


def main() -> None:
    TABLES.mkdir(exist_ok=True)
    peak_rows, small_rows, base_rows, noise_rows, method_lines, window_rows, step_rows = [], [], [], [], [], [], []
    skipped = []
    runs = calibration_runs()
    bypass = [r for r in runs if not switched(r)]
    co2 = {}  # bypass run -> its CO2 on the TCD, for the twins
    for r in bypass + [r for r in runs if switched(r)]:
        if switched(r):
            window = conditions(r["parameters"]).window
            found = {}
            for ch in ("FID1B", "TCD2C"):
                t, raw = r["traces"][ch]
                y = P.smooth(raw)
                found[ch] = P.find(t, y, piecewise_baseline(t, y, window), PROMINENCE[ch])
                step_rows.append({"uid": r["uid"], "row": r["row"], "channel": ch,
                                  "step": round(window_step(t, y, window), 4)})
            twin = twin_of(r, bypass)
            twin_co2 = co2.get((twin["uid"], twin["row"])) if twin else None
            for ch, name, path, p in by_window(found["TCD2C"], found["FID1B"], window, twin_co2):
                window_rows.append({"uid": r["uid"], "row": r["row"], "tag": r["tag"],
                                    "method": r["method"], "channel": ch, "compound": name, "path": path,
                                    **{k: round(v, 5) for k, v in p.items()}})
            method_lines.append(json.dumps({"uid": r["uid"], "row": r["row"], "campaign": r["campaign"], "tag": r["tag"],
                                            "method": r["method"], "parameters": r["parameters"]}))
            continue
        traces = {}
        for ch in ("FID1B", "TCD2C"):
            t, raw = r["traces"][ch]
            y = P.smooth(raw)
            base = P.als_baseline(y, lam=1e5)
            traces[ch] = (t, P.find(t, y, base, PROMINENCE[ch]))
            grid = np.arange(0.0, t[-1], 0.25)
            for tg, bg in zip(grid, np.interp(grid, t, base)):
                base_rows.append({"uid": r["uid"], "row": r["row"], "channel": ch,
                                  "t": round(float(tg), 3), "baseline": round(float(bg), 4)})
            levels, amplitudes, noises = P.ripple_and_noise(t, raw)
            slope, intercept = np.polyfit(levels, amplitudes, 1)
            noise_rows.append({"uid": r["uid"], "row": r["row"], "channel": ch,
                               # the quiet windows: not on a peak, not at the injection
                               "noise": round(float(np.percentile(noises, 25)), 5),
                               "ripple_slope": round(float(slope), 6),
                               "ripple_zero": round(float(-intercept / slope), 3) if slope else ""})
        fid = by_order_fid(traces["FID1B"][1], r["campaign"] in INFLATED_CH4)
        if fid is None or (r["tag"], r["row"]) in FID_NOT_BY_ORDER:
            skipped.append(r["method"])
            fid = {}
        tcd = by_order_tcd(traces["TCD2C"][1], fid)
        for name, p in small_on_tcd(traces["TCD2C"][1], fid).items():
            small_rows.append({"uid": r["uid"], "row": r["row"], "compound": name, "t": round(p["t"], 5),
                               "area": round(p["area"], 5), "area_fid": round(fid[name]["area"], 5)})
        co2[(r["uid"], r["row"])] = twin_co2_time(traces["TCD2C"][1], tcd)
        for ch, named in (("FID1B", fid), ("TCD2C", tcd)):
            for name, p in named.items():
                peak_rows.append({"uid": r["uid"], "row": r["row"], "tag": r["tag"],
                                  "method": r["method"], "channel": ch, "compound": name,
                                  **{k: round(v, 5) for k, v in p.items()}})
        method_lines.append(json.dumps({"uid": r["uid"], "row": r["row"], "campaign": r["campaign"], "tag": r["tag"],
                                        "method": r["method"], "parameters": r["parameters"]}))

    with open(TABLES / "peaks.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(peak_rows[0]))
        w.writeheader()
        w.writerows(peak_rows)
    with open(TABLES / "baselines.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(base_rows[0]))
        w.writeheader()
        w.writerows(base_rows)
    with open(TABLES / "noise.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(noise_rows[0]))
        w.writeheader()
        w.writerows(noise_rows)
    for name, rows in (("peaks_small.csv", small_rows), ("peaks_molsieve.csv", window_rows), ("steps.csv", step_rows)):
        with open(TABLES / name, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    (TABLES / "methods.jsonl").write_text("\n".join(method_lines) + "\n")
    print(f"{len(method_lines)} runs, {len(peak_rows)} peaks; left out by order: {skipped}")


if __name__ == "__main__":
    main()
