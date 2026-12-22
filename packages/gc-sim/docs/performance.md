# How well the simulator matches Bran

The simulator is meant as a testbed: every setting should move the peaks as
on Bran, by about the right amount. It is not meant to copy Bran exactly.

This page compares it with Bran's runs of the calibration bottle. The test
set is **40 runs the fit never saw**: 19 of December 2026 at split ratio 4,
the simulator's only split ratio, and 21 of October at 3. The model is
described in [`model.md`](model.md); every number here is in
[`../fit/check.md`](../fit/check.md). The figures:
`uv run python packages/gc-sim/docs/make_figures.py` (needs the fit's tables
and December's campaign folder). In all of them **dark grey** is Bran,
**orange** the simulator; light grey dots are training runs, blue dots
held-out runs.

The held-out runs were looked at several times while the model was being
built, so they are a fair test but not a blind one.

## At a glance

December's 19 held-out runs, split ratio 4; widths and areas are medians:

| What | Verdict | How far off |
|---|---|---|
| Peak order | **good** | no peak is missing |
| Retention times | **good** | 0.035 min rms over all peaks; 94 % within 0.05 min |
| ... CO off the molsieve | **fair** | 0.05 min or less at AUX 3 1.0–1.3 bar, 0.3 min early in the run at 0.9 |
| ... He off the molsieve | **fair** | about 0.1 min early (October's runs; December's campaign did not assign it) |
| Widths | **good** | within 10 % for what leaves Plot-Q |
| ... off the molsieve | **fair** | Ar and N₂ 20 % too wide, CO 20 % too narrow |
| Ethene / ethane and Ar / N₂ separated (Rs ≥ 1.2) | **good** | the same answer in every run |
| Propene / propane, 1-butene / n-butane separated | **fair** | the same answer in 84 % and 74 % of the runs; most of Bran's lie right at 1.2 |
| Areas within a run: CH₄, C₂s, He, Ar, N₂, CO, CO₂ | **good** | within 4 % |
| ... propene, propane, n-butane | **fair** | +13, +8 and −12 % |
| ... 1-butene | **not reproduced** | 1.5 times Bran's, which loses a third of it |
| Absolute areas | **not reproduced** | Bran's amount wanders by 8 %, and once jumped by 20–80 % for three hours; the simulator's is steady |
| Baseline | **good** | FID within about 7 pA of the median run up to 150 °C; above that single runs spread by tens of pA |

The simulator before this fit (October only, split ratio 3) was 0.11 min rms
off on the same December runs.

## Whole chromatograms

![Three held-out runs, measured and simulated](figures/overlays.png)

**Figure 1.** Three held-out December methods, FID (left) and TCD (right).
The peaks, their spacing, the steps and spikes at V3's switches and the
baseline all match. What differs: 1-butene is too big, and He, the small TCD
peak inside the window, comes 0.1 min early.

## Peak by peak

![Errors per compound](figures/errors.png)

**Figure 2.** Every assigned peak of December. Areas are taken against ethane
(FID) and CO₂ (TCD) in the same run, which cancels the injected amount.

CO off the molsieve is the least certain time. It spends the longest there
under AUX 3, and at low AUX 3 the simulator is too early: up to 0.65 min at
0.5 bar, 0.3 at 0.9, but within 0.08 at 1.0–1.2 bar.

## Separations

![Resolution of four pairs](figures/resolution.png)

**Figure 3.** The resolution of each pair, run by run. Dashed: 1.2, what the
December campaign asked for.

A method that separates a pair better on Bran also does so here (rank
correlation 0.7 for the C₃s, 0.85 for the C₄s; 0.3 for both before this fit).
But the simulator exaggerates: where Bran's C₄ pair goes from 0.9 to 1.25,
the simulator's goes from 0.6 to 1.5. So it ranks methods well, and it is a
poor judge of one that is right at the limit.

## The backflush

![Share through the backflush](figures/backflush.png)

**Figure 4.** The share of each C₃ and C₄ band that reached the detector,
against how long before the backflush the model has it leave Col1. October's
runs: in December's the backflush cut nothing.

- Which bands pass and which are vented is right for all but one of the 204
  bands in the training runs.
- A band right at the switch is the weak point. In October's held-out S6
  method Bran passes about half of n-butane, the simulator all of it: it
  leaves Col1 0.12 min before the switch. Trust the position of a cut to
  about 0.15 min.
- The C₃s' shares a little below 1, far from the switch, are not a backflush
  effect. Their areas against ethane drifted between October's batches.

## Baseline and noise

![Baseline and noise](figures/baseline.png)

**Figure 5.** Left and middle: 0.4 min of baseline without peaks, about a
straight line. Right: December's FID baselines less the model's, each from
its run's start (grey), and their median (black).

The FID's 5 Hz ripple matches on the peaks and on strong bleed (about 2.5 %
of the signal). Where the bleed is weak it is off by a few tenths of a pA.

## Edge cases

The model was run on 3000 random methods inside the limits of
`setups/sim-gc/limits.json`, on their corners, and on sweeps of one setting
at a time, looking for anything a real GC could not do. What that and the
rebuild found, all fixed:

| What the model did | Now |
|---|---|
| AUX 3 took gas back in when set below the junction's pressure (4 % of the methods) | it closes, and the molsieve stands still |
| n-Butane came before 1-butene in long cold runs | the order holds up to 200 °C |
| CO was held longer than CH₄ on Plot-Q | the same |
| The FID's bleed stayed at October's level, 100 pA too high at 180 °C | December's |

What is left is physical: a band cut by an edge of the window jumps from one
path to the other, and TCD areas jump by up to 25 % when the window changes
the flow under a peak. `tests/test_edge_cases.py` keeps these checks.

## Where it is valid

| Setting | Fitted on | The limits allow |
|---|---|---|
| Initial oven temperature | 35–80 °C | 35–200 °C |
| Oven program | up to three ramps, 6–80 °C/min, to 180 °C | to 100 °C/min, to 200 °C |
| Inlet-1 pressure | 1.0–3.4 bar (split 4: 1.5–2.9) | 1–5 bar |
| AUX 3 | 0.5–1.5 bar (split 4: 0.5–1.3) | 0.5–1.5 bar |
| V3 window | one: open 0.5–1.4 min, closed 1.0–2.1 min | Bran's signed window rule |
| `inject_time` | 2.3–16 min | 0–16 min |
| Split ratio | 3 and 4 | 4 |
| Sample | the calibration bottle | the same |

Outside the middle column the result stays physical, but it is an
extrapolation.

## What this means for a campaign on it

Carries over to Bran: the order of the peaks, which settings help a
separation and which hurt it, what the window and the backflush take, how long
a run takes.

Has to be settled on Bran: a separation right at its limit, an `inject_time`
within 0.15 min of a C₄, CO on the molsieve at AUX 3 below 1 bar, anything
about 1-butene's area, absolute areas, and how a method copes with a drifting
amount. The choice of a split ratio cannot be practised here at all.
