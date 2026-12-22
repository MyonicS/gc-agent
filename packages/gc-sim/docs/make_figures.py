"""The figures of ``performance.md``: the simulator against Bran's runs.

    uv run python packages/gc-sim/docs/make_figures.py

Reads the fit's tables (``fit/tables/``) and December's traces
(``fit/raw_data.py``), as ``fit/reproduce.py`` leaves them; writes
``docs/figures/*.png``. The numbers are in ``fit/check.md``. Colours: grey =
measured (training runs), blue = measured (held-out runs), orange = the
simulator.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import norm

HERE = Path(__file__).parent
FIT = HERE.parent / "fit"
sys.path.insert(0, str(FIT))

import check as C  # noqa: E402
import fit_model as F  # noqa: E402
import raw_data  # noqa: E402
from gc_sim.config import load_config  # noqa: E402
from gc_sim.model import column_temperature  # noqa: E402
from gc_sim.traces import baseline, simulate  # noqa: E402
from paths import TABLES  # noqa: E402

OUT = HERE / "figures"
PICKS = ["AG_S4b4_2T", "AG_S4b1_1W", "AG_S6t_2W"]  # held-out December methods drawn in full
QUIET = (4.2, 4.6), (7.2, 7.6)  # min: no peak in the first of them, on the FID and the TCD
INK, MUTED, GRID = "#2b2a28", "#8a8984", "#e4e3df"
TRAIN, HELD, SIM = "#b3b2ad", "#2a78d6", "#eb6834"
MEASURED = "#3b3a37"
ROWS = [("FID1B", "bypass", c) for c in ("CH4", "C2H4", "C2H6", "C3H6", "C3H8", "1-C4H8", "n-C4H10")] + [
    ("TCD2C", "bypass", "He"), ("TCD2C", "bypass", "CO2"), ("TCD2C", "molsieve", "Ar"),
    ("TCD2C", "molsieve", "N2"), ("FID1B", "molsieve", "CH4"), ("TCD2C", "molsieve", "CO")]
LABEL = {"1-C4H8": "1-butene", "n-C4H10": "n-butane", "C3H6": "propene",
         "C3H8": "propane", "C2H4": "ethene", "C2H6": "ethane", "CH4": "methane"}

plt.rcParams.update({
    "font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
    "ytick.color": MUTED, "text.color": INK, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "legend.frameon": False,
    "figure.facecolor": "white", "axes.facecolor": "white", "savefig.bbox": "tight",
})


def trace(key, channel):
    """One of December's traces."""
    return raw_data.trace("december", *key, channel)


def legend_handles():
    from matplotlib.lines import Line2D

    dot = dict(marker="o", linestyle="", markersize=6)
    return [Line2D([], [], color=TRAIN, label="training runs", **dot),
            Line2D([], [], color=HELD, label="held-out runs", **dot)]


# -- 1: whole chromatograms ------------------------------------------------------

def overlays(cfg, runs) -> None:
    fig, axes = plt.subplots(len(PICKS), 2, figsize=(11, 2.7 * len(PICKS)))
    for i, method in enumerate(PICKS):
        key = next(k for k, r in runs.items() if r["method"] == method)
        cond = runs[key]["cond"]
        assert F.held_out(runs[key])
        sim = simulate(cond, cfg, np.random.default_rng(1))
        mode = f"window {cond.window[0]:.2f}-{cond.window[1]:.2f} min" if cond.window else "no window"
        for j, (ch, span, unit) in enumerate((("FID1B", 330, "pA"), ("TCD2C", 45, "25 µV"))):
            ax = axes[i, j]
            t, y = trace(key, ch)
            ax.plot(t, y, lw=0.7, color=MEASURED, label="Bran")
            ax.plot(sim.time, sim.signals[ch], lw=0.7, color=SIM, alpha=0.9, label="simulator")
            low = min(np.percentile(y, 1), np.percentile(sim.signals[ch], 1))
            ax.set_ylim(low - 0.05 * span, low + span)
            ax.set_xlim(0, cond.run_length)
            ax.set_title(f"{method[3:]}: {cond.oven.initial:.0f} °C, {cond.pressure.initial:.1f} bar, "
                         f"{mode}, {'FID' if j == 0 else 'TCD'}", fontsize=9, loc="left")
            ax.set_ylabel(unit)
    axes[-1, 0].set_xlabel("min")
    axes[-1, 1].set_xlabel("min")
    axes[0, 1].legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(OUT / "overlays.png", dpi=110)


# -- 2: December, per compound and per pair ------------------------------------------

def errors(df: pd.DataFrame) -> None:
    df = df.assign(apex_err=df.apex_sim - df.apex, width_ratio=df.width_sim / df.width,
                   area_ratio=df.area_sim_rel / df.area_rel)
    panels = [("apex_err", "apex time, simulated − measured (min)", False, 0.0, (-0.3, 0.3)),
              ("width_ratio", "width at half height, simulated / measured", True, 1.0, (0.25, 4)),
              ("area_ratio", "area in its run, simulated / measured", True, 1.0, (0.25, 4))]
    fig, axes = plt.subplots(1, 3, figsize=(11, 4.6), sharey=True)
    rng = np.random.default_rng(0)
    for ax, (col, title, log, ref, lim) in zip(axes, panels):
        for y, (ch, path, comp) in enumerate(ROWS):
            here = df[(df.channel == ch) & (df.path == path) & (df["compound"] == comp)]
            if col == "area_ratio" and (ch, comp) in (("FID1B", "C2H6"), ("TCD2C", "CO2")):
                continue  # the reference itself
            for held, colour in ((False, TRAIN), (True, HELD)):
                v = here[here.held == held][col].dropna().to_numpy(dtype=float)
                v = np.clip(v, *lim)
                ax.scatter(v, y + (0.17 if held else -0.17) + rng.uniform(-0.09, 0.09, v.size),
                           s=9, color=colour, alpha=0.8, linewidths=0)
        ax.axvline(ref, color=INK, lw=0.8)
        if log:
            ax.set_xscale("log")
            ax.minorticks_off()
            ax.set_xticks([0.25, 0.5, 0.8, 1, 1.25, 2, 4])
            ax.set_xticklabels(["0.25", "0.5", "0.8", "1", "1.25", "2", "4"])
            ax.axvspan(0.8, 1.25, color=GRID, alpha=0.5, lw=0)
        else:
            ax.axvspan(-0.05, 0.05, color=GRID, alpha=0.5, lw=0)
        ax.set_xlim(*lim)
        ax.set_title(title, fontsize=9, loc="left")
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(len(ROWS)))
    axes[0].set_yticklabels([f"{LABEL.get(c, c)}{', molsieve' if path == 'molsieve' else ''} "
                             f"({'FID' if ch == 'FID1B' else 'TCD'})" for ch, path, c in ROWS])
    axes[0].invert_yaxis()
    fig.legend(handles=legend_handles(), loc="upper left", fontsize=8, ncols=1, bbox_to_anchor=(0.0, 1.0))
    fig.text(0.01, -0.02, "Shaded: within ±0.05 min, or within −20 %/+25 %. Values beyond the axes "
             "are drawn at its edge. Areas against ethane (FID) and CO2 (TCD).", fontsize=8, color=MUTED)
    fig.tight_layout()
    fig.savefig(OUT / "errors.png", dpi=110)


def resolution(df: pd.DataFrame) -> None:
    """Each pair's resolution, run by run: does a method that separates them on
    Bran do it here?"""
    fig, axes = plt.subplots(1, len(C.PAIRS), figsize=(12, 3.1))
    for ax, (a, b) in zip(axes, C.PAIRS):
        for held, colour in ((False, TRAIN), (True, HELD)):
            rs = C.resolutions(df[df.held == held])
            rs = rs[rs.pair == f"{a} / {b}"]
            ax.scatter(rs.Rs, rs.Rs_sim, s=14, color=colour, linewidths=0, alpha=0.8)
        top = 1.05 * max(ax.get_xlim()[1], ax.get_ylim()[1])
        ax.plot([0, top], [0, top], color=INK, lw=0.8)
        for line in (ax.axvline, ax.axhline):
            line(C.SEPARATED, color=MUTED, lw=0.8, ls="--")
        ax.set_xlim(0, top)
        ax.set_ylim(0, top)
        ax.set_title(f"{LABEL.get(a, a)} / {LABEL.get(b, b)}", fontsize=9, loc="left")
        ax.set_xlabel("Bran")
    axes[0].set_ylabel("simulator")
    axes[0].legend(handles=legend_handles(), loc="lower right", fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "resolution.png", dpi=110)


# -- 3: the backflush ------------------------------------------------------------------

def backflush(cfg, runs) -> None:
    """October's runs: in December's the backflush cut nothing."""
    train = [k for k, r in runs.items() if not F.held_out(r)]
    seen = F.load_peaks()
    rows = []
    for key, comp, share in F.backflush_shares(runs, seen, [k for k in runs if k in set(seen.key)], train):
        p = F.main_parts(runs[key]["cond"], cfg)[comp, "bypass"]
        rows.append({"held": F.held_out(runs[key]), "compound": comp, "share": share, "sd": p.precolumn_sd,
                     "margin": runs[key]["cond"].inject_time - p.left_precolumn})
    d = pd.DataFrame(rows)
    fig, axes = plt.subplots(1, 4, figsize=(12, 3.0), sharey=True)
    for ax, comp in zip(axes, F.LATE):
        here = d[d.compound == comp]
        for held, colour in ((False, TRAIN), (True, HELD)):
            h = here[here.held == held]
            ax.scatter(h.margin, h.share, s=14, color=colour, linewidths=0)
        x = np.linspace(-1.5, 5.0, 400)
        ax.plot(x, norm.cdf(x / here.sd.median()), color=SIM, lw=1.5, label="simulator")
        ax.axvline(0, color=MUTED, lw=0.8, ls="--")
        ax.set_xlim(-1.5, 5.0)
        ax.set_title(LABEL[comp], fontsize=9, loc="left")
        ax.set_xlabel("backflush − exit from Col1,\nas the model puts it (min)")
    axes[0].set_ylabel("share through the backflush\n(area vs ethane, 1 = uncut)")
    axes[0].legend(handles=legend_handles() + [axes[0].lines[0]], loc="lower right", fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "backflush.png", dpi=110)


# -- 4: baseline and noise ---------------------------------------------------------------

def baselines(cfg, runs) -> None:
    """The noise of one run, and the FID's baseline over the oven temperature:
    December's training runs less the model."""
    key = next(k for k, r in runs.items() if r["method"] == PICKS[0])
    sim = simulate(runs[key]["cond"], cfg, np.random.default_rng(1))
    fig, axes = plt.subplots(1, 3, figsize=(11, 2.8))

    def detrended(t, y):
        return y - np.polyval(np.polyfit(t, y, 1), t)

    for ax, ch, (a, b), title in ((axes[0], "FID1B", QUIET[0], "FID"), (axes[1], "TCD2C", QUIET[1], "TCD")):
        t, y = trace(key, ch)
        m = (t >= a) & (t <= b)
        ms = (sim.time >= a) & (sim.time <= b)
        ax.plot(t[m], detrended(t[m], y[m]), lw=0.7, color=MEASURED, label="Bran")
        ax.plot(sim.time[ms], detrended(sim.time[ms], sim.signals[ch][ms]), lw=0.7, color=SIM,
                label="simulator")
        ax.set_title(f"{title}, {a}-{b} min, about a straight line", fontsize=9, loc="left")
        ax.set_xlabel("min")
    axes[0].set_ylabel("pA")
    axes[1].set_ylabel("25 µV")
    axes[0].legend(loc="lower right", fontsize=8, frameon=True, framealpha=0.9, edgecolor="none")
    # Bran's FID baseline (baselines_december.csv) less the model's (bleed and flow),
    # both from the run's start, for every training run.
    base = pd.read_csv(TABLES / "baselines_december.csv")
    base["key"] = list(zip(base.uid, base.row.astype(int)))
    fid = base[base.channel == "FID1B"]
    ax = axes[2]
    temps, gaps = [], []
    for k, g in fid.groupby("key"):
        if k not in runs or F.held_out(runs[k]):
            continue
        cond, t = runs[k]["cond"], g.t.to_numpy()
        grid = np.arange(0.0, t.max() + 0.01, 0.001)
        temp = np.interp(t, grid, column_temperature(cond.oven.at(grid), 0.001, cfg.oven.lag_min))
        model = baseline(temp, F.detector_flow(cond, cfg, t), cfg.fid)
        gap = (g.baseline.to_numpy() - g.baseline.iloc[:4].median()) - (model - model[:4].mean())
        ax.plot(cond.oven.at(t), gap, lw=0.5, color=TRAIN, alpha=0.6)
        temps.append(cond.oven.at(t))
        gaps.append(gap)
    temps, gaps = np.concatenate(temps), np.concatenate(gaps)
    bins = np.arange(40, 185, 10)
    centre = [np.median(gaps[(temps >= a) & (temps < a + 10)]) for a in bins]
    ax.plot(bins + 5, centre, color=INK, lw=1.5, label="median")
    ax.axhline(0, color=SIM, lw=1.2, label="the model")
    ax.set_ylim(-30, 30)
    ax.legend(loc="lower left", fontsize=8)
    ax.set_title("FID baseline: Bran less the model", fontsize=9, loc="left")
    ax.set_xlabel("oven setpoint (°C)")
    ax.set_ylabel("pA, both from the run's start")
    fig.tight_layout()
    fig.savefig(OUT / "baseline.png", dpi=110)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    runs = F.load_runs()
    cfg = load_config()
    df = C.compare_december(cfg, runs, list(runs))
    df["held"] = [F.held_out(runs[k]) for k in df.key]
    overlays(cfg, runs)
    errors(df)
    resolution(df)
    backflush(cfg, runs)
    baselines(cfg, runs)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
