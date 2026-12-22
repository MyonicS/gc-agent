"""The check: the simulator against Bran's runs that the fit never saw.

    uv run python fit/check.py

Held out (``HELD_OUT...`` in ``fit_model.py``): from December, at split 4
like the simulator, a fifth of the methods; from October, at split 3, round
2's S4, S5, S6 and two later single runs, and the molsieve campaign's two
held-out methods in both modes. For each, the model's peaks are compared
with the measured ones: apex time, half width, and the area against ethane
(FID) or CO (TCD) in the same run (the amount injected drifts, which the
simulator does not reproduce). For December also what a campaign decides by:
whether two neighbours are separated. Writes ``check.md``, and ``check.png``
and ``check_molsieve.png``, October's measured and simulated traces over each
other.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from gc_sim.config import load_config
from gc_sim.model import peaks
from gc_sim.traces import emg_shape

import fit_model as F
import raw_data

HERE = Path(__file__).parent


def compare(cfg, runs, pk: pd.DataFrame, keys) -> pd.DataFrame:
    rows = []
    for key in sorted(set(keys) & set(pk.key)):
        r = runs[key]
        predicted = {p.compound: p for p in peaks(r["cond"], cfg) if p.path == "bypass"}
        here = pk[pk.key == key]
        ethane = here[(here.channel == "FID1B") & (here.compound == "C2H6")]
        for _, row in here.iterrows():
            p = predicted[row.compound]
            area = p.fid_area if row.channel == "FID1B" else p.tcd_area
            if row.compound == "N2":
                area += predicted["Ar"].tcd_area  # one peak on Plot-Q: Bran's "N2" is Ar+N2
            sim_ethane = predicted["C2H6"].fid_area
            rel_measured = row.area / ethane.area.iloc[0] if len(ethane) else np.nan
            rel_simulated = area / sim_ethane if sim_ethane else np.nan
            rows.append({
                "tag": r["tag"], "row": key[1], "method": r["method"], "channel": row.channel,
                "compound": row.compound, "apex": row.t, "apex_sim": p.apex,
                "width": row.w_front + row.w_back, "width_sim": np.nan,
                "area": row.area, "area_sim": area,
                "vs_ethane": rel_measured, "vs_ethane_sim": rel_simulated,
                "sigma": p.sigma, "tailing": p.tailing,
            })
    df = pd.DataFrame(rows)
    df["width_sim"] = [s * sum(emg_shape(t)[1:]) for s, t in zip(df.sigma, df.tailing)]
    return df


def summary(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(apex_err=df.apex_sim - df.apex,
                   width_err=df.width_sim / df.width - 1,
                   ratio_err=df.vs_ethane_sim / df.vs_ethane - 1)
    return df.groupby(["channel", "compound"]).agg(
        n=("apex", "size"),
        apex_mean=("apex_err", "mean"),
        apex_max=("apex_err", lambda s: s.abs().max()),
        width=("width_err", "median"),
        vs_ethane=("ratio_err", "median"),
    )


def compare_molsieve(cfg, runs, keys) -> pd.DataFrame:
    """Molsieve mode: each measured peak against the model's on the same path."""
    pk = F.load_peaks("peaks_molsieve.csv")
    rows = []
    for key in sorted(set(keys) & set(pk.key)):
        predicted = {(p.compound, p.path): p for p in peaks(runs[key]["cond"], cfg)}
        for _, row in pk[pk.key == key].iterrows():
            if F.SIEVE_APEXES.get((row.compound, row.path)) != row.channel:
                continue
            p = predicted.get((row.compound, row.path))
            rows.append({"tag": runs[key]["tag"], "row": key[1], "method": runs[key]["method"],
                         "compound": row.compound, "path": row.path, "apex": row.t,
                         "apex_sim": p.apex if p else np.nan,
                         "width": row.w_front + row.w_back,
                         "width_sim": p.sigma * sum(emg_shape(p.tailing)[1:]) if p else np.nan})
    return pd.DataFrame(rows)


def summary_molsieve(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(apex_err=df.apex_sim - df.apex, width_err=df.width_sim / df.width - 1)
    return df.groupby(["compound", "path"]).agg(
        n=("apex", "size"),
        apex_mean=("apex_err", "mean"),
        apex_rms=("apex_err", lambda s: float(np.sqrt(np.mean(s**2)))),
        apex_max=("apex_err", lambda s: s.abs().max()),
        width=("width_err", "median"),
    )


def compare_december(cfg, runs, keys) -> pd.DataFrame:
    """December, both modes: each measured peak against the model's on its path."""
    pk = F.load_peaks("peaks_december.csv")
    rows = []
    for key, here in pk[pk.key.isin(keys)].groupby("key"):
        predicted = F.main_parts(runs[key]["cond"], cfg)
        for row in here.itertuples():
            p = predicted.get((row.compound, row.path))
            if row.compound == "lightband" or (row.channel == "TCD2C" and row.compound == "CH4"):
                continue
            area = (p.fid_area if row.channel == "FID1B" else p.tcd_area) if p else np.nan
            rows.append({"key": key, "method": runs[key]["method"], "channel": row.channel,
                         "compound": row.compound, "path": row.path,
                         "apex": row.t, "apex_sim": p.apex if p else np.nan,
                         "width": row.width, "width_sim": p.sigma * sum(emg_shape(p.tailing)[1:]) if p else np.nan,
                         "area": row.area, "area_sim": area})
    df = pd.DataFrame(rows)
    against = {"FID1B": "C2H6", "TCD2C": "CO2"}  # in every run, on either path
    for column in ("area", "area_sim"):
        own = df[df["compound"] == df.channel.map(against)].set_index(["key", "channel"])[column]
        df[column + "_rel"] = df[column] / [own.get((k, c), np.nan) for k, c in zip(df.key, df.channel)]
    return df


def summary_december(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(apex_err=df.apex_sim - df.apex, width_err=df.width_sim / df.width - 1,
                   area_err=df.area_sim_rel / df.area_rel - 1)
    return df.groupby(["channel", "path", "compound"]).agg(
        n=("apex", "size"),
        missing=("apex_sim", lambda s: int(s.isna().sum())),
        apex_mean=("apex_err", "mean"),
        apex_rms=("apex_err", lambda s: float(np.sqrt(np.nanmean(s**2)))),
        apex_max=("apex_err", lambda s: s.abs().max()),
        width=("width_err", "median"),
        area=("area_err", "median"),
    )


# Neighbours a campaign on the calibration bottle has to separate.
PAIRS = [("Ar", "N2"), ("C2H4", "C2H6"), ("C3H6", "C3H8"), ("1-C4H8", "n-C4H10")]
SEPARATED = 1.2  # the resolution December's campaign asked of them


def resolutions(df: pd.DataFrame) -> pd.DataFrame:
    """The resolution of each pair in each run, 1.18 (t2 - t1) / (w1 + w2) from
    the widths at half height, measured and simulated."""
    rows = []
    for key, here in df.groupby("key"):
        here = here.drop_duplicates("compound").set_index("compound")
        for a, b in PAIRS:
            if a in here.index and b in here.index:
                one, two = here.loc[a], here.loc[b]
                rs = {which: 1.18 * (two[f"apex{which}"] - one[f"apex{which}"])
                      / (one[f"width{which}"] + two[f"width{which}"]) for which in ("", "_sim")}
                rows.append({"pair": f"{a} / {b}", "Rs": rs[""], "Rs_sim": rs["_sim"]})
    return pd.DataFrame(rows).dropna()


def separation(df: pd.DataFrame) -> pd.DataFrame:
    """The resolutions pair by pair, and how far the two agree."""
    rs = resolutions(df)
    rs["agree"] = (rs.Rs >= SEPARATED) == (rs.Rs_sim >= SEPARATED)
    table = rs.groupby("pair").agg(n=("Rs", "size"), Rs=("Rs", "median"), Rs_sim=("Rs_sim", "median"),
                                   same_order=("Rs", lambda s: s.corr(rs.Rs_sim[s.index], method="spearman")),
                                   agree=("agree", "mean"))
    return table.loc[[f"{a} / {b}" for a, b in PAIRS if f"{a} / {b}" in table.index]]


def overlay(cfg, runs, keys, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from gc_sim.traces import simulate

    first = {}
    for k in keys:
        first.setdefault(runs[k]["method"], k)  # one run per method
    picks = [k for m, k in first.items() if m in OVERLAID][:4]
    fig, axes = plt.subplots(len(picks), 2, figsize=(14, 3.2 * len(picks)), squeeze=False)
    for i, key in enumerate(picks):
        sim = simulate(runs[key]["cond"], cfg, np.random.default_rng(0))
        end = OVERLAID[runs[key]["method"]]
        for j, (ch, top) in enumerate((("FID1B", 450), ("TCD2C", 60))):
            ax = axes[i, j]
            t, signal = raw_data.trace("october", *key, ch)
            measured = t <= end
            simulated = sim.time <= end
            ax.plot(t[measured], signal[measured], lw=0.6, label="measured", color="#2a78d6")
            ax.plot(sim.time[simulated], sim.signals[ch][simulated], lw=0.6, label="simulated",
                    color="#eb6834", alpha=0.85)
            low = min(np.percentile(signal, 1), np.percentile(sim.signals[ch], 1))
            ax.set_ylim(low - 2, low + top)
            ax.set_title(f"{runs[key]['method']} ({runs[key]['tag']}) {ch}", fontsize=10)
            ax.set_xlabel("min")
        axes[i, 0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=80)


# The runs drawn in the overlays, and how far (min)
OVERLAID = {"AG_S4C": 12, "AG_S5A": 12, "AG_S6A": 12, "AG_S6D": 12,
            "AG_MC_B4_50_120_r15_aux100": 7, "AG_MC_B4_65_120_r10_aux120": 7,
            "AG_MC_B2_80_100_aux150": 6, "AG_MC_B1_35_158_w080": 6}


def main() -> None:
    runs = F.load_runs()
    pk = F.load_peaks()
    cfg = load_config()
    held = [k for k, r in runs.items() if F.held_out(r)]
    train = [k for k, r in runs.items() if not F.held_out(r)]
    lines = ["# The check: the simulator against held-out runs", "",
             "Written by `fit/check.py`. Errors are simulated minus measured. `width`: half",
             "widths at half height added, relative error, median; `vs_ethane`: the area",
             "against ethane in the same run, relative error, median.", ""]
    for title, keys in (("held out", held), ("training runs", train)):
        df = compare_december(cfg, runs, keys)
        lines += [f"## December (split 4), {title}: {df.key.nunique()} runs", "",
                  "`area`: against ethane on the FID, CO2 on the TCD, in the same run.", "",
                  "```", summary_december(df).round(3).to_string(), "```", "",
                  f"Resolution, and how often both say the same about {SEPARATED} or more:", "",
                  "```", separation(df).round(2).to_string(), "```", ""]
    for title, keys in (("October (split 3), bypass mode, held out", held),
                        ("October, bypass mode, training runs", train)):
        keys = sorted(set(keys) & set(pk.key))
        table = summary(compare(cfg, runs, pk, keys)).round(4)
        lines += [f"## {title}: {len(keys)} runs", "", "```", table.to_string(), "```", ""]
    held_ms = compare_molsieve(cfg, runs, held)
    for title, df in (("October, molsieve mode, held out", held_ms),
                      ("October, molsieve mode, training runs", compare_molsieve(cfg, runs, train))):
        lines += [f"## {title}: {df.groupby(['tag', 'row']).ngroups} runs", "", "```",
                  summary_molsieve(df).round(4).to_string(), "```", ""]
    held_ms = held_ms.assign(error=held_ms.apex_sim - held_ms.apex)
    lines += ["Each held-out molsieve-mode peak:", "", "```",
              held_ms[["method", "compound", "path", "apex", "apex_sim", "error"]].round(3).to_string(index=False),
              "```", ""]
    (HERE / "check.md").write_text("\n".join(lines))
    print("\n".join(lines))
    overlay(cfg, runs, [k for k in held if k in set(pk.key)], HERE / "check.png")
    switched = [k for k in held + train if runs[k]["cond"].window and runs[k]["method"] in OVERLAID]
    overlay(cfg, runs, sorted(switched, key=lambda k: runs[k]["method"]), HERE / "check_molsieve.png")
    print("wrote check.png, check_molsieve.png")


if __name__ == "__main__":
    main()
