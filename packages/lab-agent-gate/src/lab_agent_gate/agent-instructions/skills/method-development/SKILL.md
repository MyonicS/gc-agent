---
name: method-development
description: The core of every GC method-development campaign - the spec (S0), the campaign's files, how a phase starts and ends, when the campaign stops, and the final report - and the strategies whose phases follow S0. Read it when you start or continue a campaign, when you decide the next phase, before you stop, and again after a compaction.
---

# Method development: the core

Every campaign has these parts. The phases after S0 come from a strategy,
a skill of its own; the spec names it and your operator approves it with
the spec. Leaving it is a `DECISION:` in the journal (AGENTS.md rule 7) that
your operator approves, in S0 or later with a timed question. Name the
phases in the journal as the strategy names them. After a compaction,
re-read this skill, the spec and the strategy it names.

## The strategies

The strategy skills you have are the ones your setup allows:

- `strategy-standard`: one column path, the default. S1-S6: explore, identify and process, model, search in silico, test, refine, validate.
- `strategy-valves`: a valve switches a column in or out of the path during
  the run (Bran's molsieve). One model per column, joined through the valve
  timing; a signed table bounds the window.

Optional background, from a GC textbook chapter: how separations respond to
temperature, pressure and programs, and what retention models need
([references/gc_optimization_background.md](references/gc_optimization_background.md)).
Worth reading when you set the criteria (S0), build the model (S2b) and
search in silico (S3).

What is known, by topic. Read each before the phase that needs it:

| Skill | Read it for |
|---|---|
| `gc-retention-models` | the design of S1, the model (S2b), any predicted retention time |
| `gc-resolution` | predicted widths and resolution, margins (S2b, S3) |
| `gc-scoring` | the criteria (S0), the processing (S2a), comparing methods |
| `gc-experiment-design` | one at a time or batches (S0), the design of S1, every batch, the stop |

What the campaign keeps in files in its folder, `$LAB_AGENT_GATE_CAMPAIGN_DIR`
(AGENTS.md §1), so a new session or a compaction loses nothing:

| File | Written in | What |
|---|---|---|
| `spec.md` | S0 | the problem as approved ([template](references/spec_template.md)) |
| `peaks.csv` | S1-S2a | which compounds there are, the system peaks too (below) |
| `processing.py`, `processing.json` | S2a | the peak processing and its settings, locked by hash |
| `assignments.csv` | S2a on | one row per compound per run (below) |
| `batches.csv` | S4 on | per batch: the rule used and why, the methods, the result |
| `rules.md` | any time | rules you learned the hard way, one line each |
| the journal | always | decisions and results |

## S0 — Define. No instrument time; a blocking gate

A campaign starts from a conversation with your operator, not from a
file. Their first message is usually a detailed description of the problem:
take it as the problem statement. Files they gave you are in the exchange
folder, read only (the message names each path); copy what you need into
the campaign's folder. Ask only for what is missing: the mixture, the
deadline and budget, and anything you must not do. Write `spec.md` as you
talk; your operator watches it fill up in the web interface. Its section "The
problem" quotes your operator's statement of the problem word for word
(usually the first message), then gives your reading of it.

Write `spec.md` from the template: the strategy, the targets per channel, the
floors and the objective (`gc-scoring`), whether runs go one at a time or in
batches and why (`gc-experiment-design`), the method families in scope, each family's parameter
space read from `lab-agent-gate method limits`, the deadline in UTC and the
budget per phase, including what the reserve is for. Read data from earlier
campaigns only to answer a question the spec names.

Think the problem through first: what information solving it requires
(which peak is which compound, the column's selectivity for the critical
pairs, the hardware facts the design depends on), and how each criterion
will be measured. A criterion that cannot be measured as stated is reworded
with your operator now. Put what is missing in the approval question: what
you need, what depends on it, what you will do without it, what it costs
them (e.g. "5 standard vials, ~20 min at the bench"). "Deal with it" is a
valid answer; the spec records it.

Always ask how the sample was prepared, exactly: the solvent, each component
and how much of it ends up in the vial (an internal standard too), the stock
solutions and their solvents, the dilutions. Write the answer into the spec.
Ask about any gap in what your operator gave you; never fill it from an
earlier campaign.

Have the spec and the plan reviewed first (`review`, AGENTS.md §7): what is
missing, what contradicts the problem or this skill.
Then ask (blocking) "Approve the spec and the plan?" (AGENTS.md §3).
Nothing runs on the instrument before.

## The review of the processing and the assignment

When your strategy reaches its peak phase (S2a), once the peaks are
identified.

The processing turns a trace into peaks: where each is, its width, tailing
and area. It is your own code, `processing.py`. Make it fit what the data
need, such as a baseline that follows a pressure ramp.

1. **Tune by eye.** Plot what the processing finds on every S1 trace and
   adjust it until each shows the target peaks and no phantom peaks. If this
   setup and mixture already have an approved processing (a `DECISION:` in an
   earlier campaign's journal), start from it and check it on its runs too.
2. **Write `peaks.csv` and `assignments.csv`** in the formats below, then
   check them; later code reads only checked files:

   ```python
   from lab_agent_gate.analysis import check_assignments, injections, processing_hash
   rows = check_assignments(table=injections())   # checks peaks.csv too; lists every problem
   ```

   `peaks.csv`, one row per compound and channel, the system peaks too:

   | Column | What |
   |---|---|
   | `compound`, `channel` | the key |
   | `role` | `target`, `system` (from a blank) or `other` (present, not a target) |
   | `path` | the column or path, on a setup with several; else empty |
   | `t_ref_min` | its retention time in the reference runs |
   | `evidence`, `confidence` | standard, blank, elution order, ...; `high`, `medium` or `low` |

   `assignments.csv`, one row per compound, injection and channel:

   | Column | What |
   |---|---|
   | `run_uid`, `row`, `channel` | the key, as in the injection table |
   | `compound` | a name from `peaks.csv` on that channel, or `unknown_N` |
   | `t_min`, `width_min`, `tailing`, `area` | measured by the processing; empty where they could not be |
   | `t_pred_min` | where the model expected it before the run, never updated after a refit (empty before the model) |
   | `status` | `found`, `missed` (expected, not found), `ambiguous` (more than one candidate) |
   | `processing` | `processing_hash()`: of `processing.py` and `processing.json` |

   Every target gets a row on every injection you assign: a target not found
   is `missed`, not left out.
3. **Operator review.** One multi-panel figure: a panel per trace, every
   peak labelled with its compound, misses and ambiguous peaks marked,
   found/expected in each title, failing panels marked, a zoom on crowded
   regions. Have the assignment reviewed against the data first (`review`).
   Ask (blocking) whether the peaks are detected and named correctly and name
   the figure's path; the operator opens the file. If they reject panels,
   rework and ask again.
4. **The validated dataset.** Journal the approval as a `DECISION:` with the
   runs and rows, the figure, the settings and the hardware state (column,
   split). Those runs are the reference for this setup and mixture; after a
   hardware change, review again.
5. **Lock** the processing: journal its `processing_hash()` with the
   approval. From then on `check_assignments` refuses a row written by any
   other processing.
6. **A later change** to the processing changes the data the model is fitted
   on. Ask (timed) first, re-extract every run, and check it against the
   validated runs by numbers: per trace, peaks found, missed and phantom.

A failure you cannot fix, or criteria that cannot judge what the spec asks
for, is a question for your operator (blocking).

## Model validation

The model is your own code (`gc-retention-models`, `gc-resolution`). Each tier
adds to the one before it:

| Tier | Predicts, per compound | What it can judge |
|---|---|---|
| 1. Retention | retention time | elution order; whether two peaks coincide |
| 2. Peak shape | + width and tailing | the separation of each named pair |
| 3. Size | + area (the detector's response) | a small peak next to a big one; whether a peak is big enough to be seen |
| 4. Whole signal | + baseline and noise | a peak detector run on predicted traces |

To choose methods the model needs tier 3, with the uncertainty of every
prediction. Below that it can still plan S1 runs. Say which tier it has
reached in the S2b journal entry and in the report. A criterion its tier
cannot judge is checked on the instrument.

Declare the model's tolerance before you validate, then validate on rows it
was not fitted on, judged by the spec's criteria. A family you cannot model
stays in scope, explored on the instrument; say so in the journal. Do not drop
it.

A prediction outside the range the model was fitted on is an extrapolation:
say so, and test it with one injection before a batch relies on it.

From S4 on, before each refit, predict the new runs with the old model and
record the errors per compound (time, width, area) in the journal. If the
errors stop shrinking from batch to batch, the model's form is wrong, not
short of data: reconsider the form, not only the parameters. If that fails,
the strategy's fallback applies.

## When a phase starts and ends

When it starts, journal `PHASE: <S0, or the strategy's phase> <what it is for>`; the report's
timeline is drawn from these entries. When it ends, journal the criteria's
status, the headroom, the budget left (from `status`), the inputs the next
phase needs that you do not have (ask for them), and the next phase. Check
it against the approved plan; a change of plan is a `DECISION:` and a timed
question (AGENTS.md §5).

## When the campaign stops

The campaign ends when the budget is spent or your operator says so. When
the floors are met and the model expects the next batch to gain less than the
replicate spread, several batches in a row, ask (timed) and recommend going
on. Without an answer, go on. The spec's budget section lists what the rest of
the budget is for, in order; the question names the next item, and you ask
again only when that item is done.

- A criterion is **met**, **not met**, or **not verified** (it could not be
  measured, or the value lies within its replicate spread of the threshold).
  Not verified is not met.
- A claim that a limit is reached ("the column is the limit",
  "unreachable") needs a measured-edge Rs on the pair (`gc-scoring`) and one experiment that tests the limit itself, not the model. Until then
  it is a hypothesis; say so in the question, the report, and any hint you
  draft from it.

## Rules you learned

When something fails in a way that will happen again (an instrument
rounding, a limit, a config slip), add one line to `rules.md`: the rule and
the journal entry it comes from. Read `rules.md` with the spec and the journal
tail after every compaction and in every new session, before you act.

## The final report

`report/report.md` in the campaign folder, built from the journal and the
files, not from memory, with `report/companion.py` that rebuilds its figures.
How: [references/report.md](references/report.md); the structure to copy:
[references/report_template.md](references/report_template.md); the
companion to start from, with the code of the required figures:
[references/companion_template.py](references/companion_template.py). Read
all three before you write
the report's first line, even if you read them before: a compaction keeps
that they exist, not what they say. Before you ask for the final choice,
have the report reviewed (`review`): every claim cites a run or a journal entry, every number matches the record. The post-mortem is a separate file (AGENTS.md §8).

The model is a deliverable. Leave it in `report/record/model/`: the parameters
per compound, keyed by name, with their covariance; the code and its tier; the
range it was tested over; what it was valid for (the setup, the column and its
state, the processing hash, the date); and the errors of the last batch.
