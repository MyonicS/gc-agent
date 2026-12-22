"""Fit the simulator's model to Bran's calibration-bottle runs.

    uv run python fit/fit_model.py                   # every stage
    uv run python fit/fit_model.py --keep-columns    # stages 2 to 4, on the config's columns

Reads the tables ``extract.py`` (October, split ratio 3) and ``december.py``
(December, split ratio 4) wrote, and writes the fitted values into
``config/bran.yaml``. Held out, for ``check.py``: a fifth of
December's methods, and from October round 2's later runs (S4, S5, S6 and
the single checks) and the molsieve campaign's two held-out methods.

Stages, each on the result of the one before:
1. the columns and flows, all in one fit: the network's conductances, the
   hold-up times, ln k of each compound on each column; from the apex times,
   the share of each FID peak the backflush let through, the areas within a
   run and from run to run, and the detectors' step when the window opens;
2. widths: the plate heights of the three columns, the injection band and
   the tailings; from the widths at half height and the asymmetry;
3. responses: area per vol-% on each detector;
4. baselines: offset, bleed, the rise with the flow, noise, ripple, drift;
   run-to-run jitter from the replicate runs; the cycle between injections.
"""

from __future__ import annotations

import copy
import json
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from scipy.optimize import least_squares
from scipy.stats import exponnorm, norm

import gc_sim.model
from gc_sim.config import (Baseline, Compound, Cycle, Effects, Flow, Jitter, Molsieve, Oven, Plates,
                           Pneumatics, Precolumn, SimConfig, DEFAULT_CONFIG, load_config)
from gc_sim.method import conditions
from gc_sim.model import column_temperature, network_at, outlet_flow, peaks
from gc_sim.traces import emg_shape
from paths import TABLES

HERE = Path(__file__).parent
HELD_OUT = {"s4_topk_006", "s5_slowramp_007", "s6_validate_008", "post_test_009", "purge_check_010"}
# The molsieve campaign's held-out methods (its spec: 50 °C/1.2 bar AUX 1.0 at
# 15 °C/min and 65 °C/1.2 bar AUX 1.2 at 10 °C/min), in both modes, so the
# check compares with the GC agent's own held-out predictions.
HELD_OUT_RUNS = {("phaseA3_005", 8), ("phaseA3_005", 9), ("phaseB4_009", 1), ("phaseB4_009", 2)}
# December's: a fifth of its methods, drawn once at random.
HELD_OUT_DECEMBER = {
    "AG_S1a_G50_15", "AG_S1a_G65_15", "AG_S1a_G65_20", "AG_S1a_R5", "AG_S1b_R6w", "AG_S1b_T35_20_A13",
    "AG_S1b_T50_15_A13", "AG_S1b_W50_15_A09", "AG_S4b1_1W", "AG_S4b1_4W", "AG_S4b2_2W", "AG_S4b3_1T",
    "AG_S4b3_2T", "AG_S4b3_2W", "AG_S4b4_2T", "AG_S4b4_3W", "AG_S6t_2W"}

DECEMBER = "2026-12-09-calibration-bottle"  # its campaign's name

# The calibration bottle (spec of calib_bottle_round_2), vol-%. H2 (60 %) is
# the carrier too and gives no usable TCD signal: left out. He is the rest.
SAMPLE = {"CH4": 0.10, "C2H4": 0.05, "C2H6": 0.10, "C3H6": 0.05, "C3H8": 0.10,
          "1-C4H8": 0.05, "n-C4H10": 0.10, "Ar": 5.0, "N2": 5.0, "CO": 20.0, "CO2": 5.0}
SAMPLE["He"] = round(100.0 - 60.0 - sum(SAMPLE.values()), 2)
CARBONS = {"CH4": 1, "C2H4": 2, "C2H6": 2, "C3H6": 3, "C3H8": 3, "1-C4H8": 4, "n-C4H10": 4}
HYDROCARBONS = list(CARBONS)
# The order in which compounds leave a porous polymer (Porapak and Plot-Q),
# fitted on Plot-Q and on Col1 as a ladder: each holds on more strongly than
# the one before by a rung, at every temperature up to 200 °C. He is taken as
# unretained, Ar as N2 (they co-elute on Plot-Q).
LADDER = ["N2", "CO", "CH4", "CO2", "C2H4", "C2H6", "C3H6", "C3H8", "1-C4H8", "n-C4H10"]
LIGHTER = {"C3H6": "C2H4", "C3H8": "C2H6", "1-C4H8": "C3H6", "n-C4H10": "C3H8"}  # by one CH2
UNRETAINED_LNK = (0.0, -12.0)

RT_SD = {"bypass": 0.01, "molsieve": 0.02}  # min: how closely an apex is asked to match ...
LIGHT_BAND_SD = 0.03  # ... and CO's on Plot-Q, pulled by the Ar and N2 it overlaps
GATE_SD = 0.05  # min: how closely a band's exit from Col1 is asked to match its share
SHARE_RANGE = (0.02, 0.98)  # a share outside it only says "before" or "after" the backflush
STEP_SD = {"FID1B": 3.0, "TCD2C": 0.5}  # how closely a baseline's step at t_open is asked to match
AREA_SD = 0.06  # a peak's area against the others of its run, relative
AMOUNT_SD = 0.15  # a run's amount against the next ones'
FIT_DT = 0.002  # min: the fit integrates in coarser steps than a simulation (0.001)
WORKERS = min(16, os.cpu_count() or 1)


def load_runs() -> dict[tuple[str, int], dict]:
    """Every run's method: October's two campaigns (``extract.py``) and
    December's (``december.py``)."""
    runs = {}
    for name in ("methods.jsonl", "methods_december.jsonl"):
        for line in (TABLES / name).read_text().splitlines():
            r = json.loads(line)
            runs[(r["uid"], int(r["row"]))] = {**r, "cond": conditions(r["parameters"])}
    return runs


def held_out(r: dict) -> bool:
    if r["campaign"] == DECEMBER:
        return r["method"] in HELD_OUT_DECEMBER
    return r["tag"] in HELD_OUT or (r["tag"], int(r["row"])) in HELD_OUT_RUNS


def detector_flow(cond, cfg: SimConfig, t: np.ndarray) -> np.ndarray:
    """The flow through the detectors at times ``t``, relative to the reference
    state's: the TCD measures a concentration, so its areas go as its inverse."""
    return outlet_flow(network_at(cond, t, cfg), cfg.pneumatics)


def load_peaks(name: str = "peaks.csv") -> pd.DataFrame:
    p = pd.read_csv(TABLES / name)
    p["key"] = list(zip(p.uid, p.row.astype(int)))
    return p


def load_everything(runs) -> pd.DataFrame:
    """Every peak the columns are fitted to, one row each: apex ``t`` and how
    closely it is asked to match (``sd``), and the area where it measures the
    GC and not the sample (else empty)."""
    october = load_peaks()
    october["path"] = "bypass"
    on_tcd = (october.channel == "TCD2C") & october["compound"].isin(["He", "N2", "CO", "CO2"])
    october = october[(october.channel == "FID1B") | on_tcd]
    # Round 2's areas of what stands apart; the molsieve campaign's sample was
    # not the bottle alone (model.md §8.1).
    good = [runs[k]["campaign"] != "molsieve_calibration" and c not in ("He", "N2", "CO")
            for k, c in zip(october.key, october["compound"])]
    october["area"] = october.area.where(good)
    resolved = set(october[october["compound"] == "N2"].key)
    blurred = (october["compound"] == "CO") & ~october.key.isin(resolved)
    october = october[~blurred]  # its apex is pulled by Ar and N2
    switched = load_peaks("peaks_molsieve.csv")
    wanted = [SIEVE_APEXES.get((c, p)) == ch
              for c, p, ch in zip(switched["compound"], switched.path, switched.channel)]
    switched = switched[wanted].assign(area=np.nan)

    december = load_peaks("peaks_december.csv")
    december = december[~((december.channel == "TCD2C") & (december["compound"] == "CH4"))]
    band = december["compound"] == "lightband"  # Ar, N2 and CO as one peak, CO the largest
    december.loc[band | (december["compound"] == "He"), "area"] = np.nan
    december.loc[band, "compound"] = "CO"

    out = pd.concat([october, switched, december], ignore_index=True)
    out["campaign"] = ["december" if runs[k]["campaign"] == DECEMBER else "october" for k in out.key]
    out["sd"] = out.path.map(RT_SD)
    out.loc[(out["compound"] == "CO") & (out.path == "bypass"), "sd"] = LIGHT_BAND_SD
    return out


def start_config() -> SimConfig:
    """What the stages fill in."""
    a, b = UNRETAINED_LNK
    return SimConfig(
        compounds={name: Compound(percent=pct, lnk_a=a, lnk_b=b) for name, pct in SAMPLE.items()},
        oven=Oven(lag_min=0.5),
        flow=Flow(holdup_min=0.7, viscosity_exponent=0.7, delay_min=0.0),
        pneumatics=Pneumatics(needle=1.0, molsieve=1.0, bypass_line=1.0, outlet=10.0),
        molsieve=Molsieve(holdup_min=0.5, plates=2000.0),
        precolumn=Precolumn(holdup_min=0.1, plates=6000.0),  # the plates: about what stage 2 finds
        plates=Plates(b_term=1e-5, c_gas=1e-4, c_film=1e-4, injection_sd_min=0.005),
        fid=Baseline(offset=75.0, bleed_at_200c=50.0, bleed_per_c=0.05, noise=0.03),
        tcd=Baseline(offset=10.0, bleed_at_200c=5.0, bleed_per_c=0.05, noise=0.02),
        jitter=Jitter(holdup=0.0, amount=0.0),
        cycle=Cycle(base_min=1.0, per_c_min=0.02),
        effects=Effects(),
    )


# -- stage 1: the columns and the flows -------------------------------------------

# A compound's ln k on a column is fitted as its slope A (K, the heat of
# adsorption over R) and its value at 200 °C, both as what it adds to the rung
# before. Both added parts are kept >= 0, so the order holds at every
# temperature below. The slopes' bounds are what the compounds show on porous
# polymers (N2 5 to 12 kJ/mol, 3 to 12 more per carbon). Fitted without them, the
# model matched its own runs with impossible heats (1-butene 116 kJ/mol on
# Plot-Q) and went wrong on new methods; without the ladder it held CO longer
# than CH4 and, cold, 1-butene longer than n-butane.
T_RUNG = 473.15
# The textbook laws: a gas's molar flow through a tube goes as 1 / (viscosity
# x T), and the viscosity of H2 as T^0.69.
CONDUCTANCE_EXPONENT = 1.69
# 5 mL/min of H2 (the method's TCD makeup) over Plot-Q's conductance at 100 °C
# (30 m x 0.28 mm open: 1.15 mL/min per bar²).
MAKEUP = 4.35
SIEVE = ["Ar", "N2", "CH4", "CO"]  # retained on the molsieve; He passes it, the rest stay on it
# The parameters: where each starts (an earlier fit, rounded) and its bounds.
# The conductances and the molsieve's hold-up time are fitted as logs.
LOGS = {"molsieve", "needle / molsieve", "bypass line", "outlet", "molsieve hold-up"}
PARAMETERS = {
    "hold-up": (0.7, 0.3, 1.5),
    "delay": (0.001, 0.0, 0.05),
    "oven lag": (0.4, 0.05, 1.0),
    "viscosity exponent": (2.0, 0.5, 2.5),
    "molsieve": (1.4, 0.2, 300),
    "needle / molsieve": (1.5, 0.5, 2.0),  # it was set to match the molsieve (Bran's plumbing notes)
    "bypass line": (4.4, 0.2, 300),
    "outlet": (31, 0.2, 300),
    "Col1 hold-up": (0.19, 0.002, 0.3),
    "molsieve hold-up": (0.6, 0.05, 3),
    "FID step": (37, 0, 200),  # the baselines' steps at the window, per relative change of flow
    "TCD step": (-5, -50, 50),
}
ALKANE, CARBON = (100, 0, 400), (800, 300, 1500)  # over the alkene; over one carbon less
RUNGS = {"N2": (1300, 600, 1500), "CO": (150, 0, 300), "CH4": (700, 200, 1000), "CO2": (700, 200, 1200),
         "C2H4": (400, 0, 1000), "C2H6": ALKANE, "C3H6": CARBON, "C3H8": ALKANE, "1-C4H8": CARBON,
         "n-C4H10": ALKANE}  # the slope each adds: start and bounds
AT_200 = {"Plot-Q": {"N2": -4.0, "CO": 0.05, "CH4": 0.05, "CO2": 0.05, "C2H4": 0.15, "C2H6": 0.35,
                     "C3H6": 0.5, "C3H8": 0.5, "1-C4H8": 0.4, "n-C4H10": 0.5},
          "Col1": {"N2": -4.0, "CO": 0.4, "CH4": 1.4, "CO2": 0.5, "C2H4": 0.5, "C2H6": 0.15,
                   "C3H6": 0.6, "C3H8": 0.2, "1-C4H8": 0.6, "n-C4H10": 0.2}}  # ln k at 200 °C it adds: start
for column, starts in AT_200.items():
    for name, start in starts.items():
        PARAMETERS[f"{column} {name} A"] = RUNGS[name]
        PARAMETERS[f"{column} {name} at 200"] = (start, -9.0, 0.0) if name == "N2" else (start, 0.0, 4.0)
# The molsieve's order changes with the oven (CH4 and CO), so each on its own.
SIEVE_START = {"Ar": (3400, -4.0), "N2": (3780, -3.8), "CH4": (3980, -3.2), "CO": (4820, -3.6)}
for name, (a, at_200) in SIEVE_START.items():
    PARAMETERS[f"molsieve {name} A"] = (a, 900, 5500)
    PARAMETERS[f"molsieve {name} at 200"] = (at_200, -9.0, 4.0)


def vector(which: int) -> np.ndarray:
    """The parameters' starts (0), lower (1) or upper bounds (2), as fitted."""
    return np.array([np.log(p[which]) if name in LOGS else p[which] for name, p in PARAMETERS.items()],
                    dtype=float)


def with_columns(cfg: SimConfig, x: np.ndarray) -> SimConfig:
    """``cfg`` with the fitted vector ``x``; the responses are left at 1."""
    p = {name: float(np.exp(v)) if name in LOGS else float(v) for name, v in zip(PARAMETERS, x)}
    cfg = copy.deepcopy(cfg)
    cfg.flow = Flow(holdup_min=p["hold-up"], viscosity_exponent=p["viscosity exponent"], delay_min=p["delay"])
    cfg.oven = Oven(lag_min=p["oven lag"])
    cfg.pneumatics = Pneumatics(needle=p["needle / molsieve"] * p["molsieve"], molsieve=p["molsieve"],
                                bypass_line=p["bypass line"], outlet=p["outlet"],
                                temperature_exponent=CONDUCTANCE_EXPONENT, makeup=MAKEUP)
    cfg.precolumn.holdup_min = p["Col1 hold-up"]
    cfg.molsieve.holdup_min = p["molsieve hold-up"]
    cfg.fid.per_window_flow, cfg.tcd.per_window_flow = round(p["FID step"], 3), round(p["TCD step"], 3)

    def set_lnk(name: str, prefix: str, a: float, at_200: float) -> None:
        setattr(cfg.compounds[name], prefix + "lnk_a", a)
        setattr(cfg.compounds[name], prefix + "lnk_b", at_200 - a / T_RUNG)

    for column, prefix in (("Plot-Q", ""), ("Col1", "pre_")):
        a = at_200 = 0.0
        for name in LADDER:
            a, at_200 = a + p[f"{column} {name} A"], at_200 + p[f"{column} {name} at 200"]
            for same in ("N2", "Ar") if name == "N2" else (name,):
                set_lnk(same, prefix, a, at_200)
    for name in SIEVE:
        set_lnk(name, "ms_", p[f"molsieve {name} A"], p[f"molsieve {name} at 200"])
    cfg.compounds["He"].ms_lnk_a, cfg.compounds["He"].ms_lnk_b = UNRETAINED_LNK
    for c in cfg.compounds.values():
        c.fid = c.tcd = 1.0
    return cfg


def main_parts(cond, cfg: SimConfig) -> dict:
    """Each compound's peak on each path; of two on one path (a band the
    window cut out of the middle), the larger."""
    out = {}
    for p in peaks(cond, cfg):
        key = p.compound, p.path
        if key not in out or p.transmitted > out[key].transmitted:
            out[key] = p
    return out


def _predict(args) -> list:
    """(peaks, the detectors' change of flow as the window opens) for some runs."""
    gc_sim.model.DT = FIT_DT
    conds, cfg = args
    out = []
    for cond in conds:
        step = 0.0
        if cond.window:
            before, inside = detector_flow(cond, cfg, np.array([cond.window[0] - 0.05, cond.window[0] + 0.1]))
            step = inside - before
        out.append((main_parts(cond, cfg), step))
    return out


@dataclass
class Observed:
    """What the columns are fitted to; each tuple starts with its run's place in ``conds``."""

    conds: list
    apexes: list[tuple]  # (run, (compound, path), min, sd)
    shares: list[tuple]  # (run, compound, share the backflush let through)
    steps: list[tuple]  # (run, channel, the baseline's step as the window opens)
    areas: list[tuple]  # (run, (compound, path), channel)
    log_area: np.ndarray
    whiten: np.ndarray  # takes the responses and each run's amount out of the areas' residuals


def area_whitening(run: np.ndarray, label: np.ndarray) -> np.ndarray:
    """The matrix that turns the logs of areas into independent residuals of
    unit variance: every peak scatters by ``AREA_SD``, all of a run's together
    by ``AMOUNT_SD`` (the amount the loop holds wanders), and each label (one
    compound's response in one campaign) has a level of its own."""
    covariance = AREA_SD**2 * np.eye(len(run)) + AMOUNT_SD**2 * (run[:, None] == run[None, :])
    inverse = np.linalg.inv(np.linalg.cholesky(covariance))
    levels, _ = np.linalg.qr(inverse @ (label[:, None] == np.unique(label)[None, :]).astype(float))
    return inverse - levels @ (levels.T @ inverse)


def observed(runs, peaks_seen: pd.DataFrame, shares, steps, keys) -> Observed:
    keys = sorted(set(keys) & (set(peaks_seen.key) | {k for k, _, _ in shares}))
    at = {k: i for i, k in enumerate(keys)}
    seen = peaks_seen[peaks_seen.key.isin(at)]
    timed = seen[seen.t.notna()]
    sized = seen[seen.area > 0]
    label = (sized.campaign + " " + sized.channel + " " + sized["compound"] + " " + sized.path).to_numpy()
    run = np.array([at[k] for k in sized.key])
    return Observed(
        conds=[runs[k]["cond"] for k in keys],
        apexes=[(at[r.key], (r.compound, r.path), r.t, r.sd) for r in timed.itertuples()],
        shares=[(at[k], name, share) for k, name, share in shares if k in at],
        steps=[(at[k], channel, value) for k, channel, value in steps if k in at],
        areas=[(at[r.key], (r.compound, r.path), r.channel) for r in sized.itertuples()],
        log_area=np.log(sized.area.to_numpy()),
        whiten=area_whitening(run, label),
    )


def residuals(x: np.ndarray, predicted: list, obs: Observed) -> np.ndarray:
    p = dict(zip(PARAMETERS, x))
    r = []
    for i, key, t, sd in obs.apexes:
        end = obs.conds[i].run_length + gc_sim.model.MARGIN - 1.0  # where a peak that never comes counts
        found = predicted[i][0].get(key)
        r.append((min(found.apex if found else 0.0, end) - t) / sd)
    for i, name, share in obs.shares:
        band = predicted[i][0][name, "bypass"]
        r.append(gate(band.left_precolumn, band.precolumn_sd, obs.conds[i].inject_time, share) / GATE_SD)
    for i, channel, value in obs.steps:
        per_flow = p["FID step"] if channel == "FID1B" else p["TCD step"]
        r.append((predicted[i][1] * per_flow - value) / STEP_SD[channel])
    log_area = []
    for i, key, channel in obs.areas:
        found = predicted[i][0].get(key)
        # not the part the backflush or the window cut off: the shares measure that
        area = 0.0
        if found and found.transmitted > 0:
            area = (found.fid_area if channel == "FID1B" else found.tcd_area) / found.transmitted
        log_area.append(np.log(max(area, 1e-9)))
    return np.r_[r, obs.whiten @ (obs.log_area - np.array(log_area))]


def gate(t_exit: float, sd: float, at: float, share: float) -> float:
    """How far (min) the band's exit from Col1 is from where its share puts
    it: a share of 0 only asks for an exit after the backflush, 1 before it,
    so the residual has a slope wherever it is wrong."""
    low, high = SHARE_RANGE
    sd = sd if np.isfinite(sd) and sd > 0 else GATE_SD
    miss = min(t_exit, 60.0) - (at - sd * norm.ppf(min(max(share, low), high)))
    if share <= low:
        return min(miss, 0.0)
    if share >= high:
        return max(miss, 0.0)
    return miss


def solve(conds: list, build, residuals, start, low, high):
    """Robust least squares on the model itself: ``build(x)`` is the config for
    a vector, ``residuals(x, predicted)`` compares what it predicts for
    ``conds``. The derivatives are differences, taken in parallel."""
    step = 1e-3 * (high - low)
    with ProcessPoolExecutor(WORKERS) as pool:

        def predict(vectors) -> list:
            """Each vector's predictions for every run, the work cut into small pieces."""
            pieces = 8 if len(vectors) == 1 else 1
            jobs = [(conds[i::pieces], build(x)) for x in vectors for i in range(pieces)]
            done = list(pool.map(_predict, jobs))
            out = []
            for j in range(len(vectors)):
                runs = [None] * len(conds)
                for i in range(pieces):
                    runs[i::pieces] = done[j * pieces + i]
                out.append(runs)
            return out

        def jacobian(x):
            h = np.where(x + step > high, -step, step)
            moved = [x + row for row in np.diag(h)]
            base, *others = [residuals(v, p) for v, p in zip([x, *moved], predict([x, *moved]))]
            return np.array([(r - base) / dh for r, dh in zip(others, h)]).T

        return least_squares(lambda x: residuals(x, predict([x])[0]),
                             np.clip(start, low + 1e-9, high - 1e-9), jacobian, bounds=(low, high),
                             x_scale=(high - low) / 10, loss="soft_l1", f_scale=3.0, max_nfev=80)


def print_fit(title: str, fit, names, logs, low, high) -> None:
    print(f"{title}; cost {fit.cost:.0f} after {fit.nfev} steps")
    for name, value, lo, hi in zip(names, fit.x, low, high):
        bound = "  AT ITS BOUND" if min(value - lo, hi - value) < 1e-3 * (hi - lo) else ""
        print(f"  {name:26s} {np.exp(value) if name in logs else value:10.4g}{bound}")


def fit_columns(cfg: SimConfig, obs: Observed) -> SimConfig:
    """Everything that sets when a peak comes, and the flows its area depends
    on, in one fit: the flow network, the three columns and ln k on each. One
    fit, because the data share them out: an apex is the sum of two columns,
    the backflush's shares tell them apart, AUX 3 and the window move the
    flows, and the areas follow the same flows."""
    low, high = vector(1), vector(2)
    fit = solve(obs.conds, lambda x: with_columns(cfg, x), lambda x, predicted: residuals(x, predicted, obs),
                vector(0), low, high)
    print_fit(f"columns: {len(obs.conds)} runs, {len(obs.apexes)} apexes, {len(obs.shares)} shares, "
              f"{len(obs.areas)} areas", fit, PARAMETERS, LOGS, low, high)
    return with_columns(cfg, fit.x)


LATE = ["C3H6", "C3H8", "1-C4H8", "n-C4H10"]  # what the backflush cuts in Bran's runs
# Campaigns whose missing C3/C4 peaks say nothing about the backflush: the
# molsieve campaign backflushed at 16 min, at or after the end of most runs,
# so a C4 missing there had not yet eluted (its spec: inject_time not a knob).
NO_SHARES = {"molsieve_calibration"}


def area_ratios(pk: pd.DataFrame, keys) -> tuple[dict, dict]:
    """Each FID area over its run's ethane area, and the ratio when nothing was
    cut (the 90th percentile over the runs). Against ethane, which no
    backflush in these runs cut, because the amount injected drifts between
    batches of runs (the sample line's history, not the GC)."""
    fid = pk[(pk.channel == "FID1B") & pk.key.isin(keys)]
    ratio = {}
    for key, here in fid.groupby("key"):
        ethane = here[here.compound == "C2H6"]
        if not ethane.empty:
            for _, row in here.iterrows():
                ratio[(key, row.compound)] = row.area / ethane.area.iloc[0]
    full = {name: float(np.percentile([v for (_, n), v in ratio.items() if n == name], 90))
            for name in HYDROCARBONS}
    return ratio, full


def backflush_shares(runs, pk: pd.DataFrame, keys, full_from) -> list[tuple]:
    """The share of each late FID peak the backflush let through, in October's
    round 2 (December cut nothing). ``full_from``: the runs that say what an
    uncut peak is."""
    ratio, _ = area_ratios(pk, keys)
    _, full = area_ratios(pk, full_from)
    out = []
    for key in keys:
        if (key, "C2H6") not in ratio or runs[key]["campaign"] in NO_SHARES:
            continue  # not assigned by order, or the run ended first: nothing known about what was vented
        for name in LATE:
            out.append((key, name, min(ratio.get((key, name), 0.0) / full[name], 1.0)))
    return out


def load_steps() -> list[tuple]:
    steps = pd.read_csv(TABLES / "steps.csv")
    return [((r.uid, int(r.row)), r.channel, r.step) for r in steps.itertuples()]


# What each molsieve-mode peak measures: CH4 on the FID (on the TCD it is
# small, or under CO), the rest on the TCD; CO2 through the bypass measures
# how much the window slows Plot-Q.
SIEVE_APEXES = {("He", "molsieve"): "TCD2C", ("Ar", "molsieve"): "TCD2C", ("N2", "molsieve"): "TCD2C",
                ("CO", "molsieve"): "TCD2C", ("CH4", "molsieve"): "FID1B", ("CO2", "bypass"): "TCD2C"}


# -- stage 2: widths ------------------------------------------------------------

# The peaks whose widths are fitted, and the detector each is read on. Ar, N2
# and CO are one band on Plot-Q: their widths show only off the molsieve.
WIDTHS = {(name, "bypass"): "FID1B" for name in HYDROCARBONS}
WIDTHS |= {("He", "bypass"): "TCD2C", ("CO2", "bypass"): "TCD2C", ("CH4", "molsieve"): "FID1B"}
WIDTHS |= {(name, "molsieve"): "TCD2C" for name in ("Ar", "N2", "CO")}
WIDTH_SD = 0.1  # of ln(width)
TAILING_SD = 0.3  # of ln(tailing at a tenth of the height): off the molsieve Bran's tails are longer
# and lower than this shape's, and the width counts for more
# Start and bounds; all but the tailings are fitted as logs.
WIDTH_LOGS = {"b": (1e-4, 1e-8, 1e-1), "c gas": (2e-5, 1e-8, 1e-2), "c film": (4e-4, 1e-8, 1e-2),
              "injection band": (0.003, 1e-4, 0.02), "Col1 plates": (6000, 100, 4e4),
              "molsieve plates": (20000, 100, 1e6),
              "film, gases": (0.1, 0.01, 1.0)}  # Ar, N2, CO, CH4 and CO2 against the C2-C4
TAILING = (0.5, 0.0, 3.0)  # tau / sigma, per compound and the column it leaves last


def _asymmetry(tailing: float) -> float:
    """Back over front at a tenth of the height, of an exponentially modified Gaussian."""
    x = np.linspace(-6.0, 6.0 + 12.0 * tailing, 24001)
    y = norm.pdf(x) if tailing <= 0 else exponnorm.pdf(x, tailing)
    i = int(np.argmax(y))
    front = x[i] - np.interp(y[i] / 10, y[:i + 1], x[:i + 1])
    return float((np.interp(-y[i] / 10, -y[i:], x[i:]) - x[i]) / front)


TAILINGS = np.linspace(0.0, 3.0, 61)
ASYMMETRY = np.array([_asymmetry(t) for t in TAILINGS])


def load_widths(keys) -> pd.DataFrame:
    """The measured widths at half height (min): October's in front of and
    behind the apex, December's as one number and the tailing."""
    october = pd.concat([load_peaks("peaks.csv").assign(path="bypass"), load_peaks("peaks_molsieve.csv")])
    october["width"] = october.w_front + october.w_back
    out = pd.concat([october, load_peaks("peaks_december.csv")], ignore_index=True)
    wanted = [WIDTHS.get((c, p)) == ch for c, p, ch in zip(out["compound"], out.path, out.channel)]
    return out[np.array(wanted) & out.key.isin(keys) & (out.width > 0)]


def fit_widths(cfg: SimConfig, runs, keys) -> SimConfig:
    """The plate heights of Plot-Q (the Golay terms), of Col1 and of the
    molsieve, the injection band and the tailings, in one fit: a C4 can owe
    its width to Plot-Q or to Col1, and only the light gases, which do not
    stay on Col1, tell the two apart. Small molecules move in and out of the
    porous layer faster than the C2-C4: one factor on the film term."""
    seen = load_widths(keys)
    used = sorted(set(seen.key))
    at = {k: i for i, k in enumerate(used)}
    seen = [(at[r.key], (r.compound, r.path), r) for r in seen.itertuples()]
    names = [*WIDTH_LOGS, *WIDTHS]

    def build(x):
        p = {n: float(np.exp(v)) if n in WIDTH_LOGS else round(float(v), 3) for n, v in zip(names, x)}
        new = copy.deepcopy(cfg)
        new.plates = Plates(p["b"], p["c gas"], p["c film"], p["injection band"])
        new.precolumn.plates, new.molsieve.plates = p["Col1 plates"], p["molsieve plates"]
        for name, path in WIDTHS:
            setattr(new.compounds[name], "tailing" if path == "bypass" else "ms_tailing", p[name, path])
        for name in ("Ar", "N2", "CO"):
            new.compounds[name].tailing = new.compounds["He"].tailing
        for name in ("Ar", "N2", "CO", "CH4", "CO2"):
            new.compounds[name].film = p["film, gases"]
        new.compounds["He"].ms_tailing = new.compounds["Ar"].ms_tailing
        return new

    def width_residuals(x, predicted):
        """ln of simulated over measured: the front and the back, or the width
        and the tailing. Only peaks nothing cut."""
        tailing = dict(zip(names, x))
        r = np.zeros((len(seen), 2))
        for row, (i, key, m) in zip(r, seen):
            p = predicted[i][0].get(key)
            if p is None or p.transmitted < 0.9 or not np.isfinite(p.sigma):
                continue
            _, front, back = emg_shape(float(tailing[key]))
            if np.isfinite(m.w_front):
                row[:] = np.log(p.sigma * front / m.w_front), np.log(p.sigma * back / m.w_back)
            else:
                row[0] = np.log(p.sigma * (front + back) / m.width)
                if m.tailing > 0:
                    row[1] = np.log(np.interp(tailing[key], TAILINGS, ASYMMETRY) / m.tailing) * WIDTH_SD / TAILING_SD
        return r.ravel() / WIDTH_SD

    bounds = [np.log(WIDTH_LOGS[n]) if n in WIDTH_LOGS else np.array(TAILING) for n in names]
    start, low, high = np.array(bounds).T
    conds = [runs[k]["cond"] for k in used]
    fit = solve(conds, build, width_residuals, start, low, high)
    print_fit(f"widths: {len(seen)} peaks", fit, map(str, names), WIDTH_LOGS, low, high)
    new = build(fit.x)
    off = WIDTH_SD * width_residuals(fit.x, _predict((conds, new))).reshape(-1, 2)
    off = pd.DataFrame(off, columns=["width", "tailing"], index=[f"{n} {path}" for _, (n, path), _ in seen])
    print("  simulated over measured, ln, median (the tailing scaled by its weight):")
    print(off.groupby(level=0).median().round(2).to_string())
    return new


# -- stage 3: responses -----------------------------------------------------------


def fit_responses(cfg: SimConfig, runs, keys) -> SimConfig:
    """Area per vol-% in the reference state, from December's runs: the median
    of measured over predicted area, where nothing was cut. The amount the
    loop holds wanders by about 8 % over an hour or so; the simulator's is
    steady, at December's median.

    FID: one number, the area per vol-% of carbon, from methane and the C2s.
    The FID counts carbon atoms, and Bran's follow it within 3 % for these;
    its 1-butene comes out a third short (part of it is lost on the way), its
    C3s about 10 %, and its n-butane 9 % high, which the simulator does not copy.
    TCD: each gas on its own; the C2-C4, which December did not measure
    there, from October's TCD over FID area of the same peak."""
    cfg = copy.deepcopy(cfg)
    for c in cfg.compounds.values():
        c.fid = c.tcd = 1.0
    december = load_peaks("peaks_december.csv")
    december = december[december.key.isin(keys) & (december.area > 0)]
    ratio = {}
    for key, here in december.groupby("key"):
        predicted = main_parts(runs[key]["cond"], cfg)
        for row in here.itertuples():
            p = predicted.get((row.compound, row.path))
            if p and p.transmitted > 0.97:
                area = p.fid_area if row.channel == "FID1B" else p.tcd_area
                ratio.setdefault((row.channel, row.compound), []).append(row.area / area)
    level = {k: float(np.median(v)) for k, v in ratio.items()}
    per_carbon = float(np.median([r / CARBONS[name] for (channel, name), rs in ratio.items()
                                  if channel == "FID1B" and CARBONS[name] <= 2 for r in rs]))
    for name, n in CARBONS.items():
        cfg.compounds[name].fid = round(n * per_carbon, 1)
        print(f"FID {name}: {n} carbons, Bran's {level['FID1B', name] / per_carbon:.2f}")
    for c in cfg.compounds.values():
        c.tcd = 0.0
    for name in ("He", "Ar", "N2", "CO", "CO2", "CH4"):
        cfg.compounds[name].tcd = round(level["TCD2C", name], 2)

    small = load_peaks("peaks_small.csv")
    small = small[small.key.isin(keys)]
    small["over"] = [row.area / row.area_fid * float(detector_flow(runs[row.key]["cond"], cfg, row.t)[0])
                     for row in small.itertuples()]
    over, seen = small.groupby("compound").over.median(), small.groupby("compound").size()
    print("TCD over FID in October:", over.round(4).to_dict(), seen.to_dict())
    for name in HYDROCARBONS[1:]:
        if seen.get(name, 0) >= 20:
            cfg.compounds[name].tcd = round(cfg.compounds[name].fid * float(over[name]), 2)
        else:  # the C4s: a few small peaks that scatter; as their C3
            cfg.compounds[name].tcd = cfg.compounds[LIGHTER[name]].tcd
    print("TCD per vol-%:", {name: c.tcd for name, c in cfg.compounds.items()})
    return cfg


# -- stage 4: baselines, noise, jitter ----------------------------------------------

# The spike when V3 switches, set from the molsieve campaign's 18 switched
# runs (not fitted): on the TCD a ringing at ~4.5 Hz whose first swing is
# -140 at t_open and -50 at t_close (median; -100 taken for both), halving
# every half period; on the FID an overshoot of ~14 pA over its new level,
# gone in ~0.03 min. (first swing, ringing period, decay; min)
SWITCH = {"FID1B": (14.0, 0.0, 0.01), "TCD2C": (-100.0, 0.0037, 0.0025)}

def early_wander(base: pd.DataFrame) -> float:
    """How far a run's baseline wanders about a straight line from 1.75 to
    3.75 min (after the light gases and CO2, before bleed), the median over runs."""
    spreads = []
    for _, g in base[(base.t >= 1.75) & (base.t <= 3.75)].groupby("key"):
        if len(g) >= 4:
            line = np.polyval(np.polyfit(g.t, g.baseline, 1), g.t)
            spreads.append(np.std(g.baseline - line))
    return float(np.median(spreads))


def fit_baselines(cfg: SimConfig, runs, keys) -> SimConfig:
    """From December alone: the bleed has fallen since October (by 100 pA on
    the FID at 180 °C), and the simulator is to look like Bran as it is. The
    TCD shows hardly any bleed, too little to fit a law of its own: the same
    bleed passes both detectors, so it rises with the oven as the FID's."""
    base = pd.read_csv(TABLES / "baselines_december.csv")
    base["key"] = list(zip(base.uid, base.row.astype(int)))
    noise = pd.read_csv(TABLES / "noise_december.csv")
    cfg = copy.deepcopy(cfg)
    for channel, attr in (("FID1B", "fid"), ("TCD2C", "tcd")):
        b = base[(base.channel == channel) & base.key.isin(keys)]
        temps, flows = [], []
        for k, g in b.groupby("key"):
            cond, t = runs[k]["cond"], g.t.to_numpy()
            grid = np.arange(0.0, t.max() + 0.01, gc_sim.model.DT)
            column = column_temperature(cond.oven.at(grid), gc_sim.model.DT, cfg.oven.lag_min)
            temps.append(np.interp(t, grid, column))
            flows.append(detector_flow(cond, cfg, t))
        temps, flows = np.concatenate(temps), np.concatenate(flows)
        values = np.concatenate([g.baseline.to_numpy() for _, g in b.groupby("key")])
        run_index = np.concatenate([np.full(len(g), i) for i, (_, g) in enumerate(b.groupby("key"))])
        n_runs = run_index.max() + 1

        def residuals(x):
            offsets = x[3:]
            model = (offsets[run_index] + np.exp(x[0]) * np.exp(x[1] * (temps - 200.0))
                     + x[2] * (flows - 1.0))
            return model - values

        steepness = (0.02, 0.1) if channel == "FID1B" else (cfg.fid.bleed_per_c - 1e-6, cfg.fid.bleed_per_c + 1e-6)
        x0 = np.r_[np.log(20.0), np.mean(steepness), 0.0, np.full(n_runs, np.percentile(values, 5))]
        wide = np.full(n_runs + 1, np.inf)
        sol = least_squares(residuals, x0, loss="soft_l1", f_scale=2.0,
                            bounds=(np.r_[-20.0, steepness[0], -wide], np.r_[10.0, steepness[1], wide]))
        offsets = sol.x[3:]
        n = noise[noise.channel == channel]
        fitted = Baseline(
            offset=round(float(np.median(offsets)), 3),
            bleed_at_200c=round(float(np.exp(sol.x[0])), 3),
            bleed_per_c=round(float(sol.x[1]), 5),
            per_flow=round(float(sol.x[2]), 3),
            noise=round(float(n.noise.median()), 4),
            ripple=round(float(n.ripple_slope.median()), 4) if channel == "FID1B" else 0.0,
            drift=round(early_wander(b), 4),
            # the middle two thirds: a run that bled more at its hot end moves its offset too
            offset_jitter=round(float(np.diff(np.percentile(offsets, [16, 84]))[0] / 2), 3),
            per_window_flow=getattr(cfg, attr).per_window_flow,
            switch_spike=SWITCH[channel][0],
            switch_ring_min=SWITCH[channel][1],
            switch_decay_min=SWITCH[channel][2],
        )
        print(f"baseline {channel}: {fitted}")
        setattr(cfg, attr, fitted)
    return cfg


def fit_jitter(cfg: SimConfig, runs, pk: pd.DataFrame) -> SimConfig:
    """From S6's replicates (one method, one day): the spread of He's apex
    (the flow) and of the CH4 and ethane areas (the amount)."""
    same = [k for k, r in runs.items() if r["tag"] == "s6_validate_008"]
    p = pk[pk.key.isin(same)]
    he = p[(p.compound == "He") & (p.channel == "TCD2C")].t
    spreads = [g.std() / g.mean() for name in ("CH4", "C2H6")
               for g in [p[(p.compound == name) & (p.channel == "FID1B")].area]]
    cfg = copy.deepcopy(cfg)
    cfg.jitter = Jitter(holdup=round(float(he.std() / he.mean()), 5),
                        amount=round(float(np.mean(spreads)), 4))
    print(f"jitter from {len(same)} replicate runs: {cfg.jitter}")
    return cfg


# The round-2 record: each injection's start and the time to the next (the
# reference report's companion wrote it from the campaign's sidecars; the
# columns that the fit reads). In git: extract.py can't make it again.
RECORD = HERE / "cycles.csv"


def fit_cycle(cfg: SimConfig, runs) -> SimConfig:
    """From one injection to the next, beyond the run: a constant and a time
    per °C the oven cools back to the method's start (round 2, 77 cycles)."""
    record = pd.read_csv(RECORD).drop_duplicates(["run", "row"])
    by_method = {}
    for r in runs.values():
        c = r["cond"]
        by_method[r["method"]] = (c.run_length, float(c.oven.at(np.array([c.run_length]))[0]) - c.oven.initial)
    rows = [(row.duration_s / 60 - by_method[row.method][0], by_method[row.method][1])
            for _, row in record.iterrows() if row.method in by_method]
    over, cooled = np.array(rows).T
    per_c, base = np.polyfit(cooled, over, 1)
    cfg = copy.deepcopy(cfg)
    cfg.cycle = Cycle(base_min=round(float(base), 3), per_c_min=round(float(per_c), 5))
    rms = np.sqrt(np.mean((over - base - per_c * cooled) ** 2))
    print(f"cycle from {len(rows)} injections: {cfg.cycle}, rms {rms:.2f} min")
    return cfg


# -- the file ---------------------------------------------------------------------

HEADER = """\
# The simulated on-line GC: Plot-Q, the molsieve behind V3, calibration bottle
# (packages/gc-sim, ADR-0015). Written by fit/fit_model.py from Bran's
# calibration-bottle runs: October 2026 at split ratio 3 (round 2 and the
# molsieve campaign) and December 2026 at split ratio 4
# (2026-12-09-calibration-bottle). Edit by hand only what is marked "set".
#
# compounds: percent is set (the bottle's label, vol-%; H2 60 % is left out:
#   it is the carrier and gives no usable TCD signal); ln k = lnk_a / T + lnk_b
#   on Plot-Q (T in K), pre_lnk_* on Col1, ms_lnk_* on the molsieve (the
#   default, ms_lnk_b 12, stays on it), fid and tcd the area per vol-% at
#   split ratio 4 in the reference state, tailing tau / sigma (ms_tailing
#   off the molsieve), film a factor on the plate height's film term, all
#   fitted. The FID's responses go as the carbons. Ar copies N2 on Plot-Q
#   (they co-elute there). He is taken as unretained on every column.
# flow, pneumatics, molsieve, precolumn, plates: fitted; see gc_sim/model.py
#   and gc_sim/config.py for what each value is. Set: temperature_exponent
#   (laminar flow of H2) and makeup (the TCD's 5 mL/min).
# fid, tcd: offset, bleed, noise, ripple (FID only), drift, offset jitter;
#   per_flow: the rise with the flow through the detectors (1 in the
#   reference state), on the FID the H2 it burns; switch_*: the spike when V3
#   switches, set from the molsieve campaign's runs.
# jitter: run to run, from S6's replicates. cycle: the cool-down between
#   injections (moves the simulator's clock). effects: set; each on or off.
# split_ratio: set; the only one the simulated GC runs (ADR-0015).
"""


def write(cfg: SimConfig, path: Path = DEFAULT_CONFIG) -> None:
    data = json.loads(json.dumps(asdict(cfg), default=float))

    def rounded(d):
        if isinstance(d, dict):
            return {k: rounded(v) for k, v in d.items()}
        if isinstance(d, float):
            return float(f"{d:.6g}")
        return d

    path.write_text(HEADER + yaml.safe_dump(rounded(data), sort_keys=False))
    print(f"wrote {path}")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-columns", action="store_true",
                        help="keep the columns and flows in the config; fit the other stages again")
    args = parser.parse_args()
    runs = load_runs()
    pk = load_peaks()
    train = [k for k, r in runs.items() if not held_out(r)]
    if args.keep_columns:
        cfg = load_config()
    else:
        shares = backflush_shares(runs, pk, train, full_from=train)
        cfg = fit_columns(start_config(), observed(runs, load_everything(runs), shares, load_steps(), train))
    cfg = fit_widths(cfg, runs, train)
    cfg = fit_responses(cfg, runs, train)
    cfg = fit_baselines(cfg, runs, train)
    cfg = fit_jitter(cfg, runs, pk)
    cfg = fit_cycle(cfg, runs)
    write(cfg)


if __name__ == "__main__":
    main()
