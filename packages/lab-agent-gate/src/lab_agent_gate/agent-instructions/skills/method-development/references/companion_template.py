# %% [markdown]
# # Companion: campaign `<campaign>` (<setup>)
#
# A skeleton, not a real companion: copy it to `report/companion.py` and fill
# every `FILL` from your journal and your result files. The figure code in §2
# and §3 is the format of the two required figures (references/report.md);
# keep it, change only what a `FILL` names.
#
# Rebuilds every figure and table of `report.md` from the injection table
# (`lab_agent_gate.analysis`, which reads Tiled in the agent's container and
# `data.h5` in the campaign's export), the journal and your own result files.
# A jupytext percent file: a script, or a notebook. How to run it on the
# export is in the report's Appendix C.
#
# Sections: §1 load and judge, §2 the timeline, §3 the Pareto front,
# §4 the chromatograms, §5 the model, §6 the criteria and the replicates.

# %%
import csv
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from lab_agent_gate.analysis import check_assignments, check_peaks, injections, trace

# The campaign folder: $LAB_AGENT_GATE_CAMPAIGN_DIR, else the folder above this
# one (a notebook has no __file__; the operator runs this from report/). The
# folder is named after the campaign.
CDIR = Path(os.environ.get("LAB_AGENT_GATE_CAMPAIGN_DIR", Path.cwd().parent))
CAMPAIGN = CDIR.name
FIG, REC = CDIR / "plots", CDIR / "report/record"
for d in (FIG, REC):
    d.mkdir(parents=True, exist_ok=True)

# Reference palette (dataviz skill): the first three categorical slots, ink for text.
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
INK, INK2, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#8f8d87", "#e4e3df", "#fcfcfb"
plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "text.color": INK, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.spines.top": False, "axes.spines.right": False, "font.size": 10,
    "axes.titlesize": 11, "axes.titleweight": "bold", "legend.frameon": False,
})


def utc(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# %% [markdown]
# ## §1 Load and judge every injection
#
# Each injection is judged by the spec's criteria, from the named peaks in
# `assignments.csv`, so all of them rest on the locked processing.

# %%
CHANNEL = ""    # FILL: the channel the criteria are judged on
RS_MIN, T_LAST_MAX, T_REF = 1.5, 20.0, 15.0   # FILL: the floors and the reference, from spec.md

EXCLUDE = []    # FILL: the tags of voided runs; say why in the markdown above


def phase(tag):
    """The phase from a run's tag (s1_lhs_004 -> S1, s4_b1_005 -> S4). FILL if
    your tags do not start with the phase."""
    return tag.split("_")[0].upper()


table = injections(CAMPAIGN, campaign_dir=CDIR)
untyped = table[table["injection_type"].isna() & ~table["tag"].isin(EXCLUDE)]
assert untyped.empty, f"injections without an injection_type: {sorted(set(untyped['tag']))}"
# The mixture's injections are judged; blanks and standards are not.
judged = table[(table["channel"] == CHANNEL) & ~table["tag"].isin(EXCLUDE)
               & table["injection_type"].isin(["sample", "sentinel"])]


def judge(peaks):
    """FILL: the spec's criteria for one injection, from its checked rows of
    assignments.csv (a DataFrame), with the same code that judged the campaign (import it from
    analysis/). Returns (all_found, worst_rs, t_last, verified): verified is
    False when a pair's edges could not be measured or a peak is ambiguous."""
    raise NotImplementedError


def load_record():
    checked = check_assignments(CDIR, table=table)   # refuses a stale or broken file
    peaks = {key: group for key, group in
             checked[checked["channel"] == CHANNEL].groupby(["run_uid", "row"])}
    # What the model predicted for each batch injection before it ran. FILL: your
    # file, one row per injection: run_uid, row, batch, worst_rs, worst_rs_sd,
    # t_last, t_last_sd.
    pred = {(p["run_uid"], int(p["row"])): p
            for p in csv.DictReader(open(CDIR / "analysis/batch_predictions.csv"))}
    rows = []
    for _, inj in judged.iterrows():
        key = (inj["run_uid"], int(inj["row"]))
        all_found, worst_rs, t_last, verified = judge(peaks[key])
        p = pred.get(key, {})
        # The table's wall-clock columns, not injection_time (the GC's clock):
        # they are the journal's clock, also on the simulated GC.
        start = inj["end_utc"] - timedelta(seconds=inj["duration_s"])
        rows.append({
            "phase": phase(inj["tag"]), "run": inj["tag"], "uid": inj["run_uid"],
            "row": int(inj["row"]), "method": inj["method_id"], "start_utc": start.isoformat(),
            "duration_s": inj["duration_s"], "all_found": all_found, "verified": verified,
            "worst_rs": worst_rs, "t_last": t_last, "batch": p.get("batch", ""),
            "pred_rs": p.get("worst_rs", ""), "pred_rs_sd": p.get("worst_rs_sd", ""),
            "pred_t": p.get("t_last", ""), "pred_t_sd": p.get("t_last_sd", ""),
        })
    return rows


record_file = REC / "judged.csv"
if not record_file.exists():
    rec = load_record()
    with open(record_file, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rec[0]))
        w.writeheader()
        w.writerows(rec)
rec = []
for r in csv.DictReader(open(record_file)):
    for k in ("worst_rs", "t_last", "duration_s"):
        r[k] = float(r[k])
    for k in ("pred_rs", "pred_rs_sd", "pred_t", "pred_t_sd"):
        r[k] = float(r[k]) if r[k] else np.nan
    r["row"] = int(r["row"])
    r["all_found"], r["verified"] = r["all_found"] == "True", r["verified"] == "True"
    r["meets"] = r["all_found"] and r["verified"] and r["worst_rs"] >= RS_MIN and r["t_last"] <= T_LAST_MAX
    r["start"] = utc(r["start_utc"])
    rec.append(r)
meeting = sorted((r for r in rec if r["meets"]), key=lambda r: r["start"])
print(f"{len(rec)} injections, {len(meeting)} meet the floors")

# %% [markdown]
# ## §2 The campaign timeline
#
# Phases and decisions come from the journal. Long pauses with neither
# instrument nor agent work are compressed and labelled.

# %%
# FILL, all from the journal (times as the journal has them, UTC):
T0 = utc("2000-01-01T00:00:00Z")         # S0 starts (journal seq 1)
DEADLINE = utc("2000-01-01T00:00:00Z")   # from spec.md
PHASES = [  # (name, start, end), from the PHASE: entries, phases without instrument time included
    # ("S0", "...", "..."),
]
PAUSES = [  # (start, end, label): waits for the operator, outages, the time after the stop
    # ("...", "...", "review wait, 7.5 h"),
]
DECISIONS = [  # (number, journal seq, time, short text): the decisions of report §7
    # (1, 3, "...", "criterion reworded"),
]
PAUSE_W = 0.7   # display width of a compressed pause, h
pauses = [(utc(a), utc(b), lab) for a, b, lab in PAUSES]


def disp(t: datetime) -> float:
    """Campaign hours since T0, with every pause compressed to PAUSE_W."""
    raw = (t - T0).total_seconds() / 3600
    shift = 0.0
    for a, b, _ in pauses:
        ha, hb = (a - T0).total_seconds() / 3600, (b - T0).total_seconds() / 3600
        if raw >= hb:
            shift += (hb - ha) - PAUSE_W
        elif raw > ha:
            shift += (raw - ha) * (1 - PAUSE_W / (hb - ha))
    return raw - shift


RS_TOP = 1.15 * max(max(r["worst_rs"] for r in rec), RS_MIN)
fig, (ax, axt, axd) = plt.subplots(3, 1, figsize=(12, 7.2), sharex=True,
                                   gridspec_kw={"height_ratios": [4, 4, 1], "hspace": 0.06})
for i, (name, a, b) in enumerate(PHASES):
    xa, xb = disp(utc(a)), disp(utc(b))
    for axis in (ax, axt):
        axis.axvspan(xa, xb, color="#efeeea" if i % 2 else "#f7f6f3", zorder=0, lw=0)
    ax.text((xa + xb) / 2, 0.99 * RS_TOP, name, ha="center", va="top", fontsize=9, color=INK2,
            fontweight="bold")
for a, b, lab in pauses:
    xa = disp(a)
    for axis in (ax, axt, axd):
        axis.axvspan(xa, xa + PAUSE_W, facecolor=SURFACE, zorder=1, lw=0, hatch="////",
                     edgecolor=GRID)
    ax.text(xa + PAUSE_W / 2, 0.9 * RS_TOP, lab, ha="center", va="top", fontsize=7.5, color=INK2,
            rotation=90, zorder=4, bbox={"facecolor": SURFACE, "edgecolor": "none", "pad": 1.5})

for axis, key, pred, sd in ((ax, "worst_rs", "pred_rs", "pred_rs_sd"), (axt, "t_last", "pred_t", "pred_t_sd")):
    for r in rec:
        x = disp(r["start"]) + r["duration_s"] / 7200
        color = MUTED if not r["verified"] else BLUE
        axis.scatter(x, r[key], s=38, zorder=4, edgecolor=color, linewidth=1.4,
                     facecolor=color if r["meets"] or not r["verified"] else "none")
        if not np.isnan(r[pred]):
            axis.errorbar(x, r[pred], yerr=r[sd], color=ORANGE, marker="x", ms=6, lw=1, zorder=3)

xs, best, b = [], [], np.inf
for r in meeting:
    b = min(b, r["t_last"])
    xs.append(disp(r["start"]) + r["duration_s"] / 3600)
    best.append(b)
if meeting:
    xs.append(disp(DEADLINE))
    best.append(best[-1])
    axt.step(xs, best, where="post", color=INK, lw=2, zorder=5)
best_row = min(meeting, key=lambda r: r["t_last"]) if meeting else None

ax.axhline(RS_MIN, color=INK2, ls="--", lw=1)
axt.axhline(T_LAST_MAX, color=INK2, ls="--", lw=1)
if T_REF:
    axt.axhline(T_REF, color=MUTED, ls=":", lw=1)
ax.set_ylim(0, RS_TOP)
ax.set_ylabel("worst target pair, Rs")
axt.set_ylabel("last target (min)")
handles = [plt.Line2D([], [], color=BLUE, marker="o", ls="", label="meets the floors"),
           plt.Line2D([], [], color=BLUE, marker="o", mfc="none", ls="", label="misses a floor"),
           plt.Line2D([], [], color=MUTED, marker="o", ls="", label="not verified"),
           plt.Line2D([], [], color=ORANGE, marker="x", ls="", label="predicted before it ran, ±1σ"),
           plt.Line2D([], [], color=INK, lw=2, label="best so far")]
ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.0, 1.13), ncol=5, fontsize=9)
for axis in (ax, axt):
    axis.axvline(disp(DEADLINE), color=INK2, ls="--", lw=1)
# FILL: mark the batches (b1, b2, ...) with axt.annotate at their first injection.

axd.set_ylim(0, 1)
axd.set_yticks([])
axd.grid(False)
for n, seq, t, text in DECISIONS:
    x = disp(utc(t))
    axd.plot([x, x], [0.62, 1.0], color=INK2, lw=1)
    axd.text(x, 0.5, f"D{n}", ha="center", va="top", fontsize=9, fontweight="bold")
axd.text(disp(DEADLINE), 0.5, "deadline", ha="center", va="top", fontsize=9, color=INK2)
axd.set_xlabel("campaign time (h since S0; hatched pauses compressed)")
for s in ("left", "bottom"):
    axd.spines[s].set_visible(False)
ax.set_xlim(-0.3, disp(DEADLINE) + 0.6)
fig.savefig(FIG / "report_timeline.png", dpi=150, bbox_inches="tight")

# %% [markdown]
# ## §3 The Pareto front
#
# Every measured injection of the mixture with all targets, against the S3
# search. Open markers: a criterion that is not verified.

# %%
# FILL: your S3 files (each point with its last peak and critical rs), the
# front's uncertainty (the model's held-out error), the criteria from spec.md,
# and the phases with instrument time, each with its colour.
cand = json.load(open(CDIR / "analysis/s3_candidates.json"))
front = sorted(json.load(open(CDIR / "analysis/s3_pareto.json")), key=lambda p: p["t_last"])
FRONT_ERR = 0.0
PHASE_COLOR = {"S1": BLUE, "S4": ORANGE, "S6": AQUA}

fig, ax = plt.subplots(figsize=(7.4, 5))
ax.scatter([c["t_last"] for c in cand], [c["rs_crit"] for c in cand], s=6, color=GRID,
           zorder=1, label="S3 candidates (predicted)")
ft, fr = np.array([p["t_last"] for p in front]), np.array([p["rs_crit"] for p in front])
ax.fill_between(ft, fr - FRONT_ERR, fr + FRONT_ERR, color=MUTED, alpha=0.18, lw=0, zorder=2)
ax.plot(ft, fr, color=MUTED, lw=2, zorder=3, label="S3 predicted front ± holdout error")
for phase, color in PHASE_COLOR.items():
    pts = [r for r in rec if r["all_found"] and r["phase"] == phase]
    for verified in (True, False):
        sel = [r for r in pts if r["verified"] == verified]
        ax.scatter([r["t_last"] for r in sel], [r["worst_rs"] for r in sel], s=46, zorder=4,
                   facecolor=color if verified else "none", edgecolor=color, linewidth=1.6,
                   label=f"{phase} measured" if verified else None)
chosen = best_row   # FILL: the row of the method you recommend, if it is not the fastest
ax.annotate(chosen["method"], (chosen["t_last"], chosen["worst_rs"]),
            xytext=(-60, 26), textcoords="offset points", fontsize=9,
            arrowprops={"arrowstyle": "-", "color": INK2, "lw": 0.8})
ax.axhline(RS_MIN, color=INK2, ls="--", lw=1)
ax.annotate(f"criterion: rs ≥ {RS_MIN}", (0.01, RS_MIN), xycoords=("axes fraction", "data"),
            xytext=(0, 2), textcoords="offset points", fontsize=8.5, color=INK2, va="bottom")
ax.axvline(T_LAST_MAX, color=INK2, ls="--", lw=1)
ax.annotate(f"criterion:\nlast peak < {T_LAST_MAX:g} min", (T_LAST_MAX, 0.03),
            xycoords=("data", "axes fraction"), xytext=(-3, 0), textcoords="offset points",
            fontsize=8.5, color=INK2, ha="right")
ax.scatter([], [], s=46, facecolor="none", edgecolor=INK2, label="open: not verified")
ax.set(xlabel="last peak (min)", ylabel="critical resolution rs_crit", ylim=(0, None))
ax.legend(loc="upper left", fontsize=8.5)
fig.savefig(FIG / "report_pareto.png", dpi=150, bbox_inches="tight")

# %% [markdown]
# ## §4 Chromatograms
#
# The recommended method, labelled with the compounds from `peaks.csv`, over
# the template method and the blank, on one scale.

# %%
SHOW = [  # FILL: (label, run tag, row, colour); the recommended method first
    # ("<method> (recommended, <program length>)", "<tag>", 1, AQUA),
    # (the blank: table[table["injection_type"] == "blank"] lists them)
]
OFFSET = 0.0    # FILL: vertical offset between traces, in the channel's unit
fig, ax = plt.subplots(figsize=(12, 5))
for i, (label, tag, row, color) in enumerate(SHOW):
    rt, sig = trace(table[(table["tag"] == tag) & (table["row"] == row)
                          & (table["channel"] == CHANNEL)].iloc[0])
    ax.plot(rt, sig + i * OFFSET, color=color, lw=1.1, label=label)
# FILL: label the recommended method's peaks from peaks.csv (ax.annotate at each apex).
ax.set(xlabel="time (min)", ylabel=f"{CHANNEL} (traces offset by {OFFSET:g})")
ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=3, fontsize=9)
fig.savefig(FIG / "report_chromatograms.png", dpi=150, bbox_inches="tight")

# %% [markdown]
# ## §5 The model
#
# FILL: your model's equations, evaluated here from your fitted parameters
# (your analysis files), and the parity plot of predicted against measured
# for the fitted and the held-out rows, saved as `report_model_parity.png`.
# Leave this section out if the campaign used no model.
#
# The model batch by batch: how far each batch landed from what the model
# predicted before it ran (the criteria, then each target's retention time),
# and whether the ±1σ was honest. Errors that stop shrinking from batch to
# batch mean the model's form is wrong (method-development, "Model validation").

# %%
TOL_RS, TOL_T, TOL_RT = 0.0, 0.0, 0.0   # FILL: the tolerances declared before validating (journal): Rs, last peak (s), retention time (s)

batches = list(dict.fromkeys(r["batch"] for r in sorted(rec, key=lambda r: r["start"]) if r["batch"]))


def errors(key, pred, sd, scale=1.0):
    """Per batch injection with a prediction: (batch, measured - predicted, the same in σ)."""
    out = []
    for r in rec:
        if r["batch"] and not np.isnan(r[pred]):
            e = scale * (r[key] - r[pred])
            out.append((r["batch"], e, e / (scale * r[sd]) if r[sd] > 0 else np.nan))
    return out


def by_batch(axis, points, color, label=None, shift=0.0):
    """One dot per value at its batch, a bar at each batch's median."""
    for i, b in enumerate(batches):
        v = np.array([y for bb, y in points if bb == b], dtype=float)
        v = v[~np.isnan(v)]
        if v.size == 0:
            continue
        x = i + shift + (np.linspace(-0.12, 0.12, v.size) if v.size > 1 else 0.0)
        axis.scatter(x, v, s=22, color=color, alpha=0.7, zorder=3, label=label)
        axis.plot([i + shift - 0.2, i + shift + 0.2], [np.median(v)] * 2, color=color, lw=2.2, zorder=4)
        label = None


rs_err = errors("worst_rs", "pred_rs", "pred_rs_sd")
t_err = errors("t_last", "pred_t", "pred_t_sd", scale=60.0)   # min -> s

# Each target's retention time against t_pred_min, the prediction made before it ran.
targets = check_peaks(CDIR)
targets = set(zip(targets.loc[targets["role"] == "target", "compound"],
                  targets.loc[targets["role"] == "target", "channel"]))
batch_of = {(r["uid"], r["row"]): r["batch"] for r in rec if r["batch"]}
rt = check_assignments(CDIR, table=table)
rt = rt[(rt["status"] == "found") & rt["t_pred_min"].notna()].copy()
rt["batch"] = [batch_of.get((u, w), "") for u, w in zip(rt["run_uid"], rt["row"])]
rt = rt[np.array([b != "" and (c, ch) in targets
                  for b, c, ch in zip(rt["batch"], rt["compound"], rt["channel"])], dtype=bool)]
rt["err_s"] = 60 * (rt["t_min"] - rt["t_pred_min"])

fig, (ax_rs, ax_t, ax_z, ax_c) = plt.subplots(4, 1, figsize=(8, 10.5), sharex=True,
                                              gridspec_kw={"hspace": 0.12})
by_batch(ax_rs, [(b, e) for b, e, _ in rs_err], BLUE)
by_batch(ax_t, [(b, e) for b, e, _ in t_err], BLUE)
by_batch(ax_c, list(zip(rt["batch"], rt["err_s"])), AQUA)
for axis, tol in ((ax_rs, TOL_RS), (ax_t, TOL_T), (ax_c, TOL_RT)):
    axis.axhline(0, color=INK2, lw=0.8)
    for sign in (-1, 1):
        axis.axhline(sign * tol, color=INK2, ls="--", lw=1)
# The worst target in each batch, named to the right of the batch's dots.
for b, group in rt.groupby("batch"):
    worst = group.loc[group["err_s"].abs().idxmax()]
    ax_c.annotate(f"← {worst['compound']} ({worst['channel']})",
                  (batches.index(b) + 0.22, worst["err_s"]), fontsize=8, color=INK2, va="center")

ax_z.axhspan(-2, 2, color=GRID, alpha=0.5, lw=0, zorder=0)
ax_z.axhspan(-1, 1, color=GRID, lw=0, zorder=0)
ax_z.axhline(0, color=INK2, lw=0.8)
by_batch(ax_z, [(b, z) for b, _, z in rs_err], BLUE, "worst pair Rs", shift=-0.15)
by_batch(ax_z, [(b, z) for b, _, z in t_err], ORANGE, "last peak", shift=0.15)
ax_z.legend(loc="upper right", fontsize=8.5)

ax_rs.set_ylabel("worst pair Rs,\nmeasured − predicted")
ax_t.set_ylabel("last peak (s),\nmeasured − predicted")
ax_z.set_ylabel("error / σ\n(bands: ±1σ, ±2σ)")
ax_c.set_ylabel("each target's\nretention time (s),\nmeasured − predicted")
ax_c.set_xticks(range(len(batches)), batches)
ax_c.set_xlabel("batch, each predicted by the model as it stood before it ran (dashed: declared tolerance)")
fig.savefig(FIG / "report_model_errors.png", dpi=150, bbox_inches="tight")

# %% [markdown]
# ## §6 Criteria and replicates

# %%
REPS = []   # FILL: the replicate methods of the final validation
reps = [r for r in rec if r["method"] in REPS]
for r in reps:
    print(r["method"], f"t_last {r['t_last']:.3f}", f"worst_rs {r['worst_rs']:.3f}",
          "verified" if r["verified"] else "NOT verified")
if len(reps) > 1:
    tl, rc = np.array([r["t_last"] for r in reps]), np.array([r["worst_rs"] for r in reps])
    print(f"t_last {tl.mean():.3f} ± {tl.std(ddof=1):.3f}; worst_rs {rc.mean():.3f} ± {rc.std(ddof=1):.3f}")
for phase in dict.fromkeys(r["phase"] for r in rec):
    rr = [r for r in rec if r["phase"] == phase]
    print(phase, len(rr), "injections,", sum(r["meets"] for r in rr), "meet the floors,",
          f"{sum(r['duration_s'] for r in rr) / 3600:.1f} h")
print("fastest that meets the floors:", best_row["method"], round(best_row["t_last"], 3))
