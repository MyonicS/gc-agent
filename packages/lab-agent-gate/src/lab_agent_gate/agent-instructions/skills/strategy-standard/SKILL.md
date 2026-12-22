---
name: strategy-standard
description: The standard strategy of a GC method-development campaign, after S0 - explore with a space-filling design, identify the peaks and lock the processing, model, search in silico, test, refine, validate (S1-S6). Read it when your spec names strategy standard, when you decide the next phase, and again after a compaction.
---

# Strategy: standard

The phases after S0 (the `method-development` skill) for a method on one
column path.

## When to use it

The targets reach the detectors along one path: no valve switches a column
in or out of the path during the run. This is the default.

## What the setup must have

Nothing beyond the core: a template method per family in scope.

## Its operator approvals

Besides the core's (the spec in S0, the final choice): the review of the processing and the assignment in S2a (blocking).

## What it adds to the report

Nothing beyond the core's report.

## S1 — Explore with a space-filling design

- First, with the canary method: a blank (the system peaks: wash solvent,
  septum), the canary, and the standards if the spec has them. Then 2-3
  canary variants that bracket each hard gate: a cut or transfer time, the
  final temperature the last target needs. After them, trim the run time to
  the last peak plus a margin.
- Then a Sobol or Latin-hypercube design (`scipy.stats.qmc`) over the feasible space of every family in scope, and over every variable S3 will search, not the corners of one family.
  Feasible: every target reaches the detector and elutes before the end.
- Every point serves three uses: peak identification, the processing (S2a)
  and the model (S2b). Hold back 1-2 points to validate the model.
- Replicate one method 2-3 times. Ties and the stop rule need the replicate
  spread from the first batch on.
- Reach the extremes of the feasible space: the sharpest and the broadest
  peaks, the largest height ratio between targets. Processing that holds
  across them is unlikely to fail later.
- Analyse rows while the run goes, in every phase: `plan wait --timeout-s`
  returns while it continues, and `inspect` reads every finished row. After
  each wait, check each new row against the run's first: far fewer peaks or a
  much smaller signal (an empty vial, a cut) is a reason to stop the run and
  look.

## S2a — Identify the peaks, then lock the processing

Identify the peaks on the S1 traces, in `peaks.csv` in the campaign folder
(its columns: `method-development`): per target, its retention time in the
reference runs, the evidence (standard, blank, elution order on this phase,
the model) and a confidence; the system peaks from the blank with the role
`system`. Check each assignment: it is
physically possible (a cut or transfer gate, the program's end), its size is
consistent with the reference row (within your operator's rule on response
factors), its width is plausible. A peak you cannot name is `unknown_N`, and
a criterion that depends on it is a question for your operator.

Then the review of the processing and the assignment (the `method-development` skill).

## S2b — Model, with a declared tolerance

Fit a model that covers every family in scope, with the uncertainty of every
prediction (`gc-retention-models`, `gc-resolution`).

Then the model validation (the `method-development` skill).

## S3 — Optimise in silico, over all families

Rank the predicted methods by the spec's floors and objective (`gc-scoring`),
over all families and every variable the model was fitted on. Only if the spec
leaves the trade-off open: the Pareto front (critical resolution against the
last peak's time) with the model's uncertainty.

## S4 and S5 — Runs chosen by the model

Injections one at a time or in batches, as the spec says, chosen as in
`gc-experiment-design`, until the stop rule. Each round: the loop in AGENTS.md
§4. The first round is S4, and it tests the model on methods it has not seen.
S5 goes on from there, ending in small steps around the best method.

## The fallback

If the model cannot be validated even after a change of form: ask (timed), then
search on the instrument as `gc-experiment-design` describes ("If you run
BO"): your own code chooses each batch, and an `injections` plan runs it.

## S6 — Validate

Replicate the winner and report the spread. Trim the time after the last
peak and check the trimmed method with one injection. Check it against the
spec's criteria.
