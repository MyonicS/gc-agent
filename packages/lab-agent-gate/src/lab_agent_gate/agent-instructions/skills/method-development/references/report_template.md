> **This is a template, not a real report.** The campaign, every number, name,
> uid and date in it are invented. Copy its structure: the headings in this
> order, the two required figures, the equations, the tables, the kind of
> evidence each claim cites. Replace all content with your campaign's, from
> the journal, the campaign record and `report/companion.py`, never from
> memory. Delete this box.

# Method for 18 alcohols, ethers and polyols in water — campaign `example_wax_alcohols`

Setup `liquid-gc`: Agilent 7890A, Rtx-WAX 30 m × 0.32 mm × 0.25 µm, H₂ carrier,
Polyarc → FID (signal `FID1A`). Campaign 2026-11-02T09:10Z → 2026-11-03T15:40Z,
deadline 2026-11-05T12:00Z. Report written 2026-11-03T16:05Z from the journal
(seq 1–46), the campaign record (`report/record/`) and `report/companion.py`.
Evidence is cited as journal seq, run uid and row, or file.

## 1. Summary

**Recommended method: `AG_S6_T`** (GC-server name). A two-ramp oven program
at constant flow separates all 19 compounds, except the accepted cluster
1,5-/1,6-hexanediol, with a critical resolution of 2.06 ± 0.04 (ethanol /
2-propanol). The last peak, 1,2,6-hexanetriol, elutes at 13.21 min in a
13.79-min program. The template method needs 40.0 min, with the last peak at
34.2 min. Every floor is met on three replicates.

| # | Criterion (§2.3) | Measured (`AG_S6_T`, 3 replicates) | Status | Evidence |
|---|---|---|---|---|
| C1 | All 19 compounds assigned | 19/19, in 18 peaks (1,5-/1,6-hexanediol merged, accepted) | met | `peaks.csv`; standards runs (seq 8) |
| C2 | Every adjacent target pair Rs ≥ 1.5, except inside the accepted cluster | min 2.06 ± 0.04 (ethanol / 2-propanol), all pairs from measured edges | met | `record/pairs.csv`, run `s6_reps_009` rows 1–3 |
| C3 | Last peak within 20 min | 13.21 ± 0.01 min | met | same rows |
| C4 | One deterministic program, no valve events | yes | met | Appendix A |
| Objective | Last target's retention time, as short as possible | 13.21 ± 0.01 min (reference 15 min) | — | same rows |

A criterion is **met**, **not met**, or **not verified**: not verified means
the campaign could not measure it, or the value lies within its replicate
spread of the threshold.

**The trade-off.** The runners-up, all measured:

| Method | Last peak (min) | Rs_crit | Against `AG_S6_T` |
|---|---|---|---|
| `AG_S6_T` (recommended) | 13.21 | 2.06 ± 0.04 | — |
| `AG_S5_06` | 11.31 | 1.88 ± 0.03 | 1.9 min faster; lower worst-pair Rs |
| `AG_S5_02` | 10.42 | 1.58 ± 0.05 | 2.8 min faster; meets C2 by less than two spreads |

**Open questions for you.**
1. 1,5- and 1,6-hexanediol co-elute in every method of the family (§8). If
   they must be quantified separately later, that needs another stationary
   phase.
2. Vial 102 (the mixture) has had 29 of its ~40 injections (S1, S4); S5 and
   S6 drew from vial 108. Refill or replace it before the next campaign.

## 2. The problem as defined

### 2.1 The request

> "We have a mixture of 18 alcohols, ethers and polyols at ~0.1 wt % each in
> water, with 1,4-dioxane added as a standard. The method must run in under
> 20 minutes and separate the alcohols by carbon number with Rs ≥ 1.5. The
> diol isomers need not be separated." (operator, 2026-11-02T09:10Z)

### 2.2 What the problem needs (S0)

| Information | Needed for | Source | Status |
|---|---|---|---|
| Which peak is which compound | C1, C2 | 5 subgroup standards prepared by the operator (vials 103–107) | provided (seq 4) |
| Elution order on a WAX phase | the criteria | literature retention indices, from the agent's knowledge, labelled as such: secondary alcohols elute near the primary alcohol one carbon shorter | known; criterion reworded (seq 3) |
| Rs from measured peak edges | C2 | each pair's edges from the assigned peaks; a pair whose edges cannot be measured counts as not verified | available |
| System peaks (wash solvent, septum) | detection | a blank (water vial) in S1 | measured (seq 7) |
| Injections per vial | the budget | operator: ~40 per 1.5 mL vial with 3 sample washes | provided (seq 4) |
| Polyarc in operation; highest column flow | the flow range | operator: on; ≤ 3.7 mL/min | provided (seq 5) |

### 2.3 The criteria as approved

The request groups the alcohols by carbon number. On a WAX phase those groups
interleave: 2-propanol elutes next to ethanol, and 2-butanol before
1-propanol. The group boundaries are therefore the hardest pairs, and "group
A separated from group B" is not one measurable quantity. Reworded with the
operator before approval (seq 3):

- **C1** All 19 compounds assigned in the method's chromatogram.
- **C2** Every adjacent pair of target peaks Rs ≥ 1.5, measured from peak
  edges, except inside the accepted cluster (1,2-, 1,5-, 1,6-hexanediol;
  1,2-, 1,5-pentanediol may also merge).
- **C3** Last peak within 20 min. **C4** One deterministic program.
- **Objective:** the last target's retention time, as short as possible; within
  the replicate spread, the larger worst-pair Rs wins. Reference 15 min, for
  this report only.

Approved 2026-11-02T09:31Z (seq 6). Budget: 25 h of instrument time, with an
8.8-h reserve for re-injections after hardware checks and for a second
refinement.

### 2.4 Changes after approval

- seq 9 (agent, timed question, unanswered → recommendation): the design's
  final temperature narrowed from 200–250 °C to 240–250 °C. The canary showed
  the triol elutes only above ~238 °C.
- seq 34 (agent): S5 ended after b3, 8 of up to 15 injections (§7, deviation 4).
- The plan changes are listed in §7.1.

## 3. Approach

| Phase | What it was for | Runs | Injections | Instrument time, planned / used (h) |
|---|---|---|---|---|
| S0 define | spec, inputs, criteria | — | 0 | 0 / 0 |
| S1 explore | blank, canary, 5 standards, 24-point LHS | `s1_blank_001`, `s1_canary_002`, `s1_std_003`, `s1_lhs_004` | 31 | 9.0 / 11.6 |
| S2a identify, process | the processing, `peaks.csv`, `assignments.csv`; operator review | — | 0 | 0 / 0 |
| S2b model | tier 3 (retention, width with tailing, size), with uncertainty; validated | — | 0 | 0 / 0 |
| S3 in silico | 4000 candidates: probability of meeting the floors, the objective | — | 0 | 0 / 0 |
| S4 batch b1 | the model's first test on new methods | `s4_b1_005` | 4 | 1.2 / 1.6 |
| S5 batches b2, b3; the hexanediol pair | refine with the model; 2 targeted injections on the pair | `s5_b2_006`, `s5_b3_007`, `s5_diol_008` | 10 | 4.5 / 3.8 |
| S6 validate | 3 replicates, trimmed method check | `s6_reps_009`, `s6_trim_010` | 4 | 1.5 / 1.5 |
| Total | | 10 runs | 49 | 16.2 / 18.5 (reserve 8.8; 6.5 h unused) |

**The design (S1).** Space, read from `lab-agent-gate method limits` and the
canary:
- oven start 35–80 °C, hold 0–1.5 min;
- ramp 1 at 5–30 °C/min to 90–200 °C;
- ramp 2 at 5–30 °C/min to 240–250 °C;
- end hold 0.5–1.5 min;
- constant column flow 2.5–3.7 mL/min;
- program length ≤ 17 min.

A Latin hypercube (scipy `qmc`, seed 42) over 4000 candidates, filtered for
the limits, then 24 points by maximin distance. The design includes the
fastest and slowest programs the limits allow; every point elutes the triol.

**The batches.** From S4 on, the model chose every method (§6). Before each
batch, the spread of the model's parameter draws was widened until the
measured results so far fell inside it (§6.5). One line per batch in the
journal; `record/batches.csv`:

| Batch | Seq | Rule | Methods | Why | Result |
|---|---|---|---|---|---|
| b1 | 22 | best predicted, 2 Thompson; the template method as reference | 4 | the model's first methods outside S1 | the best predicted method measured best; errors within tolerance |
| b2 | 27 | best predicted, 4 Thompson | 5 | the default | width errors grew at high flow: the width model's form changed (D7) |
| b3 | 33 | best predicted, 2 by probability of meeting the floors | 3 | the model held again after D7; towards the final choice | `AG_S5_08` met every floor at 13.21 min |

The 2 injections on the hexanediol pair (`s5_diol_008`) were chosen by hand,
not by the model: a test of whether the slowest ramp separates the pair (§8).

**The stop.** §7, decision D10.

## 4. The processing and the assignment

**The processing** turns a trace into peaks: where each is, its width, tailing
and area. It is the campaign's own code, `processing.py`, locked after the
operator's review (seq 14) with its hash, `a91c03fe`, recorded in every row of
`assignments.csv`:

1. An asymmetric-least-squares baseline (Eilers and Boelens), λ = 10⁷,
   p = 0.01, removed first. At 3.7 mL/min the baseline rises 3–6 pA over the
   last 4 min (the blank `s1_blank_001` and two LHS rows); against a flat
   baseline the gate took that rise for a region.
2. The peak detector in `processing.py`, on the corrected signal: threshold
   θ 0.004, minimum width 1.5 s, minimum separation 1.6 s, prominence
   fraction 0.02, gaps under 1.2 s merged, smoothing window 0.4 s.
3. Width, tailing and area from the corrected signal; an area only where the
   peak is separated from its neighbours down to the baseline.

**The assignment.** `peaks.csv` holds each compound's identity and its evidence
(the five standards, seq 8). `assignments.csv` holds each compound's position
on every run, with a status. On the 25 mixture injections of S1 (canary and
LHS, 18 targets each):

| Status | Rows | Where |
|---|---|---|
| found | 441 | |
| missed | 6 | 1-hexanol in the two fastest programs: a shoulder of 1-pentanol without its own maximum |
| ambiguous | 3 | 2-butanol and 1-propanol within 0.02 min in three cold-start rows |

From S2b on, each row also holds where the model expected the compound before
the injection ran.

**Review.** One figure (`plots/s2a_review.png`): a panel per S1 injection, every
peak labelled, the misses and ambiguous peaks marked. The operator approved the
processing and the assignment together (blocking question, seq 14).

**The criteria from named peaks.** C1: every target `found` (the accepted
cluster as one). C2: each adjacent target pair's resolution, from the two
edges that face each other, as in the `gc-scoring` skill; for symmetric peaks
of equal height it is

$$
R_s = \frac{t_{R,j} - t_{R,i}}{2\,(\sigma_i + \sigma_j)} .
$$

A pair whose edges cannot be measured (a missed or ambiguous peak, or no
baseline between them) makes C2 "not verified" for that run. C3: the last
target's retention time. The same three are computed from the model's
predictions (§6), so a measured and a predicted method are judged alike.

## 5. Results

### 5.1 The campaign timeline (required)

![Campaign timeline](../plots/report_timeline.png)

*Figure 1. Every injection of the mixture over campaign time, in two panels on
one time axis:*
- *top: the worst target pair's resolution, with C2 (1.5) as a line;*
- *bottom: the last target's retention time (the objective), with C3 (20 min)
  and the reference (15 min) as lines;*
- *filled where the injection meets C1–C3, open where not, grey where a
  criterion is not verified;*
- *for every batch injection, the model's prediction made before it ran, as a
  cross with its ±1σ bar;*
- *the step line in the bottom panel: the fastest method so far that meets
  C1–C3.*

*Shaded spans are the phases, from the `PHASE:` journal entries; b1–b3 mark the
batches, D1–D10 below the axis the decisions of §7. The overnight wait for the
S2a review (7.5 h) is compressed and labelled. The dashed line is the deadline.
Made by `companion.py` §2.*

No S1 design point meets all three criteria; the two fastest miss C2. Batch b1
found the first method that does (11.9 min). In b2 the crosses sit above the
measured resolutions at the three highest flows: the width model predicted
peaks narrower than they were (D7). After the change the crosses of b3 fall
within their bars, and `AG_S5_08` meets every floor with its last peak at
13.21 min, below the 15-min reference. The trim in S6 shortened the program by
0.55 min without moving any peak.

### 5.2 The Pareto front (required)

![Pareto front](../plots/report_pareto.png)

*Figure 2. Critical resolution over the target pairs against the last peak's
time:
- every measured injection of the mixture, probes included, coloured by
  phase; open where Rs is not verified;
- the model's predicted front from S3, with its ±1σ band, over its candidate
  cloud;
- the chosen method, circled;
- the floors (Rs 1.5, 20 min) and the reference (15 min) as lines.

Made by `companion.py` §3.*

The measured front follows the predicted one within its band from 10.4 to
14.0 min. Below 10.4 min no program reaches Rs 1.5 on ethanol / 2-propanol:
the fast first ramp compresses the early region. `AG_S6_T` is the fastest
measured point with Rs ≥ 2.0.

### 5.3 Chromatograms

![Recommended vs template](../plots/report_chromatograms.png)

*Figure 3. `AG_S6_T`, labelled with the compounds from `peaks.csv`, over the
template method (`testmethod_ex_situ_GC`, commissioning run, 40.0 min) and
the blank, on the same y-scale. The inset shows 1.3–3.0 min, where the
critical pair elutes. Made by `companion.py` §4.*

### 5.4 Replicates

| Run, row | Last peak (min) | Rs_crit (pair) | Targets found |
|---|---|---|---|
| `s6_reps_009` r1 | 13.21 | 2.06 (EtOH / 2-PrOH) | 18 |
| `s6_reps_009` r2 | 13.21 | 2.02 (EtOH / 2-PrOH) | 18 |
| `s6_reps_009` r3 | 13.22 | 2.09 (EtOH / 2-PrOH) | 18 |
| mean ± sd | 13.21 ± 0.01 | 2.06 ± 0.04 | |

## 6. The model

**Tier 3:** retention, peak width with tailing, and size, each with its
uncertainty. It can judge all three criteria; nothing in the spec needs tier 4
(baseline and noise).

### 6.1 Retention

Each compound $i$ has a retention factor that depends on the column
temperature $T$ (in K):

$$
\ln k_i(T) = \frac{A_i}{T} + B_i .
$$

At constant column flow $F$ the hold-up time is the column volume over the
flow; the gas compressibility is absorbed into $B_i$:

$$
t_M = \frac{\pi r^2 L}{F} = \frac{2.41\ \mathrm{mL}}{F} .
$$

A compound elutes when the integral of its migration speed over the oven
program $T(t)$ reaches the column's end:

$$
\int_0^{t_{R,i}} \frac{\mathrm{d}t}{t_M\,\bigl(1 + k_i(T(t))\bigr)} = 1 .
$$

### 6.2 Peak width and tailing

The peak's standard deviation follows from a plate height that depends on the
carrier's linear velocity $u$ (D7: until batch b2 the plate number was one
constant per compound):

$$
H_i(u) = a_i + \frac{b}{u} + c\,u, \qquad
N_i = \frac{L}{H_i(u)}, \qquad
\sigma_i = \frac{t_M\,\bigl(1 + k_i(T_{e,i})\bigr)}{\sqrt{N_i}} .
$$

$b$ and $c$ are shared by all compounds, $a_i$ is per compound. Each peak is an
exponentially modified Gaussian with tailing $\tau_i = \lambda_i \sigma_i$, one
$\lambda_i$ per compound.

### 6.3 Size

The FID's area for a compound does not depend on the method, except through
the split:

$$
\mathcal{A}_i = \mathcal{A}_{i,\mathrm{ref}}\;\frac{1 + s_\mathrm{ref}}{1 + s} .
$$

$\mathcal{A}_{i,\mathrm{ref}}$ is the median over the S1 rows where the peak is
separated down to the baseline (at least 9 rows per compound; the
1,5-/1,6-hexanediol cluster has one size for both). Every method of this
campaign ran at split 20:1, so the size predicts only which peaks are small
beside a big neighbour (methanol beside the acetone system peak).

### 6.4 Fit

$A_i$, $B_i$, $a_i$, $b$, $c$ and $\lambda_i$ were fitted by least squares on 18
of the 24 design points, the canary and the standards; 6 design points were
held out (§6.6). Physical bounds: $A_i \in [2500, 10000]$ K, and the elution
order of the standards was kept. First rows of `record/model_params.csv`:

| Compound | $A_i$ (K) | $B_i$ | $a_i$ (mm) | $\lambda_i$ | $\mathcal{A}_{i,\mathrm{ref}}$ (pA s) | rms $t_R$ (min) |
|---|---|---|---|---|---|---|
| methanol | 3120 | −8.91 | 0.31 | 0.18 | 412 | 0.02 |
| 2-propanol | 3390 | −9.48 | 0.29 | 0.21 | 655 | 0.02 |
| ethanol | 3460 | −9.62 | 0.28 | 0.19 | 540 | 0.03 |
| … | … | … | … | … | … | … |
| 1,2,6-hexanetriol | 8400 | −16.2 | 0.22 | 0.44 | 980 | 0.07 |

### 6.5 Uncertainty

The parameters' covariance from the least-squares fit; 500 parameter draws from
it. Every prediction (a retention time, a resolution, the probability that a
method meets the floors) is taken over the draws. Before each batch the draws'
spread was widened until the measured values so far fell inside it: ×1.0 before
b1, ×1.1 before b2, ×1.4 before b3 (`record/batches.csv`).

### 6.6 Validation, batch by batch

The tolerance was declared before validating (seq 17): $t_R$ within
max(0.15 min, 3 %), widths within ±20 %, $R_{s,\mathrm{crit}}$ within ±0.25,
areas within ±15 %. Each batch was predicted by the model as it stood **before**
that batch, so every row is a test on methods the model had not seen:

| Predicted by | Tested on | $t_R$ within tol. | width within ±20 % | $R_{s,\mathrm{crit}}$, max \|Δ\| | area within ±15 % |
|---|---|---|---|---|---|
| S1 fit (18 LHS rows, canary, standards) | 6 held-out S1 rows | 104/108 | 91 % | 0.19 | 93 % |
| the same | b1, 4 methods | 70/72 | 89 % | 0.21 | 95 % |
| + b1 | b2, 5 methods | 88/90 | **54 %** | **0.48** | 92 % |
| + b2, new width model (D7) | b3, 3 methods | 54/54 | 94 % | 0.09 | 96 % |

The b2 row is the model failing a test: retention and size held, the width did
not. All five b2 methods ran at 3.4–3.7 mL/min, and the width error grew with
the flow (+12 % at 3.4, +31 % at 3.7): a constant plate number cannot follow
the plate height's rise at high velocity. Refitting the same form with the b2
rows would have averaged that out instead of fixing it; the form changed
instead (§6.2, D7).

![Model parity](../plots/report_model_parity.png)

*Figure 4. Predicted against measured retention times (left), widths (middle)
and critical resolutions (right), for the held-out S1 rows and each batch,
coloured by batch; every point is a prediction made before its injection ran.
Made by `companion.py` §5.*

![Model errors, batch by batch](../plots/report_model_errors.png)

*Figure 5. Each batch's errors against the model that predicted it: the worst
pair's resolution, the last peak, both in units of their predicted σ, and each
target's retention time, the worst named; dashed, the declared tolerance. The
b2 errors fall outside ±2σ in resolution; after the width model's change (D7),
b3 is back inside. Made by `companion.py` §5.*

**Range of validity:**
- two-ramp programs at constant flow 2.5–3.7 mL/min;
- final temperature 240–250 °C;
- ramps 5–30 °C/min;
- flows 2.5–3.7 mL/min for the width model since D7.


Outside this range, for example at a higher flow or with a third ramp, its
predictions are extrapolations, and each would be tested with one injection
first.

## 7. Decisions and deviations from the plan

### 7.1 Deviations from the approved plan

| # | Seq | Approved plan | Done instead | Why | Who | Effect |
|---|---|---|---|---|---|---|
| 1 | 3 | 9 carbon-number groups, Rs ≥ 1.5 between groups | adjacent target pairs, except the accepted cluster (C2) | groups interleave on WAX | operator, approving the agent's proposal | criterion measurable |
| 2 | 8 | S1: LHS of 28 points | LHS of 24 + blank + 5 standards | identities before the design, within the S1 budget | agent, timed question answered "yes" | all peaks named from S1 on |
| 3 | 9 | final temperature 200–250 °C | 240–250 °C | canary: the triol elutes only above ~238 °C | agent, timed question unanswered | no design point without the triol |
| 4 | 34 | S5: up to 15 injections | 8 | batch b3 met every floor at 13.21 min; the next batch was expected to gain 0.3 min (D8) | agent | 1.4 h saved |
| 5 | 44 | reserve 8.8 h | 6.5 h unused | the gains had flattened (D10) | operator, timed question answered | — |

### 7.2 The decisions that shaped the result

**D1 — Reword the criterion (seq 3).**
- Situation: on WAX, 2-propanol elutes next to ethanol and 2-butanol before
  1-propanol.
- Options: keep "groups" and judge them by hand later; reword to target
  pairs.
- Choice: reword, with the operator.
- Held: yes. The critical pair of the final method is such a boundary pair.

**D2 — Identities from standards (seq 4).** Five subgroup vials of 3–5
compounds each, spread over the expected order, so that none co-elute in the
canary method. Five injections in S1. Held: yes; every peak was named before
the design ran.

**D3 — Narrow the final temperature to the feasible region (seq 9).** Held:
yes.

**D4 — Lock the processing, approved with the assignment (seq 14).** A flexible
baseline before the gate, because the baseline rises at high flow (§4). Held:
yes; no run was re-extracted.

**D5 — Adopt the model at tier 3 (seq 18).** Validated against the tolerance
declared in seq 17. Held: until b2 (D7).

**D6 — S4 as the first batch (seq 22).** The best predicted method, two by
Thompson sampling, and the template method as a reference. Held: the best
predicted method also measured best.

**D7 — Change the width model's form after b2 (seq 29).**
- Situation: b2's widths were 12–31 % wider than predicted, growing with the
  flow; the errors had grown since b1, not shrunk.
- Options: refit the same form with the b2 rows; a plate height that depends on
  the velocity; stop using the model in S5 (the strategy's fallback).
- Choice: the velocity-dependent plate height, because the error was systematic
  with flow. Agent, timed question (which model); the operator answered "go on".
- Held: yes; b3's widths 94 % within tolerance.

**D8 — Batch b3 by the probability of meeting the floors (seq 33).** The model
held again, so towards the final choice: the best predicted method and the two
fastest with a probability ≥ 0.9 of meeting C1–C3. S5 ended after b3: `AG_S5_08`
met them at 13.21 min, as predicted; the best next batch was expected to gain
0.3 min. Held: yes.

**D9 — Trim the end hold from 1.60 to 1.05 min (seq 38).** The triol's tail is
back at baseline 0.4 min after its apex (`s6_trim_010` r1). Held: yes.

**D10 — Stop with 6.5 h (26 %) of the budget left (seq 44).** The gains had
flattened: the model's best next method, at 12.9 min, would gain 0.3 min for
~3 h of instrument time. A timed question named the next use of the budget from
the spec's list (one batch at low flow, where the width model was not tested)
and recommended going on. The operator answered "stop".

## 8. Limits and what was not explored

- **1,5-/1,6-hexanediol co-elute** in every method of the family. The fitted
  selectivity of the pair is α = 1.004–1.006 over 120–200 °C (two standard
  runs at different programs). At N ≈ 60 000 that gives Rs < 0.5. Two
  targeted injections at the slowest ramp the limits allow, 2 °C/min through
  150–190 °C, still showed one peak with a shoulder (`s5_diol_008` r1–r2).
  Separating them needs another stationary phase, which is the operator's
  decision.
- **Not explored:**
  - column flows above 3.7 mL/min (operator's cap, seq 5);
  - split ratios (out of scope);
  - pressure or flow programs: the templates hold the column flow constant,
    and a ramped-flow template would have to come from the operator;
  - three-ramp programs (the model's range of validity).
- **Budget left:** 6.5 of 25 h; deadline margin 44 h.
- **Next step, if the campaign went on:** S5 in a three-ramp family. The
  model predicts −0.3 min at Rs ≥ 2.0, as an extrapolation; expected gain
  about 2 % of runtime.
- **Caveats:**
  - The result holds for this column, at its age and with this split (20:1).
  - It holds for this mixture in water; a matrix with more acetone would
    move the system peak onto methanol.
  - Retention shifts with column trimming: after maintenance, re-check with
    one injection of standard mix 1.

## Appendix A. Method card: `AG_S6_T`

| Setting | Value | Edited? |
|---|---|---|
| Template | `testmethod_ex_situ_GC` | — |
| Oven | 50 °C, 0.60 min → 7 °C/min → 100 °C → 30 °C/min → 250 °C, hold 1.05 min (13.79 min) | yes |
| Column 1 flow | 2.80 mL/min H₂, constant | yes |
| Inlet 1 | split/splitless, split 20:1, 230 °C | no |
| Injection | 1 µL, 3 × acetone, 3 × water, 3 × sample washes | no |
| FID, Polyarc | as the template | no |

## Appendix B. Provenance

| Run label | uid (first 8) | Injections | What |
|---|---|---|---|
| `s1_blank_001` | 3f2a9c1e | 1 | blank, water vial 101 |
| `s1_canary_002` | 7b10d4aa | 1 | canary, vial 102 |
| `s1_std_003` | c41e0b72 | 5 | standards, vials 103–107 |
| `s1_lhs_004` | 9a8f3e05 | 24 | design, vial 102 |
| `s4_b1_005` | 52d7c9b1 | 4 | batch b1: 3 model methods + template, vial 102 |
| `s5_b2_006` | e09b1f43 | 5 | batch b2, vial 108 |
| `s5_b3_007` | 6c3e91d0 | 3 | batch b3, vial 108 |
| `s5_diol_008` | 4b7a2d19 | 2 | hexanediol pair at 2 °C/min, vial 108 |
| `s6_reps_009` | 1d6c2a90 | 3 | replicates, vial 108 |
| `s6_trim_010` | 8e4f7b12 | 1 | trimmed method, vial 108 |

Files:
- `spec.md`, `peaks.csv`, `assignments.csv`, `processing.py`, `processing.json`, `rules.md`;
- `record/judged.csv`, `record/pairs.csv`, `record/decisions.csv`,
  `record/model_params.csv`, `record/batches.csv`;
- `record/model/`: the code, the parameters with their covariance, the validity, the last test;
- `plots/report_*.png`.

## Appendix C. Reproduce

`companion.py` reads the record and the raw traces by run uid, and rebuilds
every figure and table in this report. It runs on the campaign's export. On
the lab PC:

```bash
gc-agent export <setup> <campaign>      # writes the zip and says where
```

Unpack it, and in the folder it makes:

```bash
mkdir work && cp -r agent work/<campaign>
export LAB_AGENT_GATE_DATA=$PWD/data.h5 LAB_AGENT_GATE_CAMPAIGN_DIR=$PWD/work/<campaign>
cd work/<campaign>/report
uv run --project <GC-agent checkout> python companion.py
```

<!-- Write in the setup, the campaign, and <GC-agent checkout>: the path in $GC_AGENT_CHECKOUT. -->

Its sections:
- §1 load;
- §2 timeline;
- §3 Pareto front;
- §4 chromatograms;
- §5 model fit and validation;
- §6 criteria and replicates.

It is a jupytext percent file, so it also runs as a notebook: in VS Code,
with `<GC-agent checkout>/.venv` as the interpreter, Run All.
