---
name: strategy-valves
description: The strategy for a method in which a valve switches a second column into the path for part of the run (on the Bran setup, V3 and the molsieve) - measure each column, model both, search on the model, test the best methods, refine what comes after the valve window. Read it when your spec names strategy valves, when you decide the next phase, and again after a compaction.
---

# Strategy: valves

On some GCs a valve can put a second column into the path for part of the
run. One method can then measure compounds that one column alone cannot
separate (on the Bran setup: the permanent gases on the molsieve, CO₂ and the
hydrocarbons on Plot-Q). It also brings a risk: certain compounds must never
reach the second column (CO₂ on molsieve). If they do, your operator has to
bake the column out by hand, overnight. So the GC server accepts a valve
window only where your operator has signed it as safe, and this strategy is
built around that.

The plan: characterise each column, fit a model of each, search for the
best method on the models, test the best candidates on the instrument, then
refine what comes after the window.

## When to use it

The method switches a column into the path during the run, and the targets
reach the detectors along more than one path.

## What the setup must have

- The GC server's window rule (`lab-agent-gate method limits`). Without a
  signed table (below), only bypass mode runs, and S1a measures the table.
- Templates from your operator: bypass mode (the second column out of the
  path throughout) and switched mode (with the window's valve events).
- On two detectors: each target judged on the detector that measures it.

## Its operator approvals

Besides the core's: the signed table (S1a, blocking), the peak assignment and the processing (S2a, blocking), the new table rows for the best methods
(S4a, blocking), the fallback if the model fails (S2b, timed).

## What it adds to the report

- The main table per target, not per detector: the detector that measures
  it, its path (switched column or bypass), its retention time, its worse
  neighbour and that pair's Rs, the criterion's status.
- The main figure: both traces stacked on one time axis, peaks coloured by
  path, the critical pair marked.
- The comparison with two separate methods (S3, S6). If the combined method
  is not faster than the two together, that is the result.

## Some vocabulary

- The **first column** is always in the path. The **switched column** is in
  it only during the **window**, from `t_open` to `t_close` (two valve
  events). The rest of the time the first column's outflow takes the
  **bypass**. A run without a window is in **bypass mode**, one with a
  window in **switched mode**.
- The **guarded compound** must never reach the switched column (CO₂ on
  Bran). Everything that leaves the first column before it goes onto the
  switched column: one window takes it all (on Bran: Ar, N₂, CO and CH₄).
- A method's **start** is its initial oven temperature and inlet pressure.
  A method with a window must hold both until the window closes.

Your `gc-instrument` skill names the columns, the guarded compound, what
goes onto the switched column, and the checks every switched-mode run gets.

## The table: what the server allows

**The table** is a list in the GC server's limits file, written there by
your operator only. Each row is one start and the time at which the guarded
compound reached the detector in a bypass-mode run that stayed at that
start: measured by you, signed by your operator. For the whole table it also
holds the margin, the window's flow gain (a safety allowance) and the split
ratio. Read it with `lab-agent-gate method limits`.

When a method has a window, the server refuses it unless:
- the valve starts in bypass, switches in once and back once;
- the oven and the inlet stay at the start until `t_close`;
- the split ratio is the signed one, and `inject_time` is at least
  `t_close`;
- `t_close` is no later than the **latest allowed close**. Take the rows
  that are at least as hot and at least as high in pressure as the method's
  start; of those, the latest arrival time; subtract the margin and the flow
  gain × (`t_close` − `t_open`). No such row: refused. A table signed
  `exact_only` (the arrival time did not always come earlier as the start
  got hotter or higher) only allows a start that matches a row.

Compute the latest allowed close yourself, the server's way, before you
create a method. A row also covers colder and lower-pressure starts, because
there the guarded compound arrives later still. But everything else arrives
later there too, so the further a start is from its row, the less room the
window has.

The server does not check `load_time` or the gas: keep both as signed. The
table holds only for the gas it was measured with.

**Changing the table** (S1a, S4a, a re-signing) always takes the same steps:
you draft the rows; your operator signs them (blocking), adds them to the
limits file, commits the settings and runs `gc-agent up` for this setup.
Until that `up` the server knows only the old table. It is refused while a
plan runs, and it restarts your container too, so ask when nothing runs and
journal the signed rows first. Then you read them back with `lab-agent-gate
method limits`, check them against what was signed, and journal it; your
operator approves (blocking). Nothing runs in switched mode in between.

## The window: where it goes

Never a factor you search. For a given start, place it from the times at
which compounds leave the first column, measured in bypass mode at that
start (or, in S3, predicted by the model):
- **Open** before the first compound for the switched column leaves the
  first column, with a margin. Opening early costs little.
- **Close** in the middle of the gap between the last of those compounds
  leaving the first column (CH₄ on Bran) and the latest allowed close.
  While the window is open the first column runs slower, so what is still
  on it leaves later than in bypass mode, more at hot starts (S2b): the
  middle leaves room for that. In S3, place it from the model's times with
  the window open.

If the gap is too small for that, no window fits at that start.

## S1a — The first column, in bypass mode

The switched column stays out of the path; the server always allows it.

1. A blank and the canary (your operator's reference method) in bypass
   mode: the system peaks, a first position for every target, and the delay
   between the two detectors (the blank: your `gc-instrument` skill).
2. A design for the first column's model, your choice. It must contain a
   **small grid of isothermal, isobaric runs**: one oven temperature and one
   inlet pressure for the whole run. They fit the model most simply, and
   each one is a table row: its start, and when the guarded compound
   arrived. Add a few runs that hold their start past where a window would
   close, then ramp, and cover the inlet pressures the search will use:
   isothermal runs alone do not show how the column follows a ramp, and
   the methods S3 finds will ramp.

Choose the grid for the starts you expect the method to need. A row helps
only where a window fits: where the last compound for the switched column
and the guarded compound leave far enough apart. At the coldest points the
heaviest targets may not come out within the oven cap: end those runs with a
fast ramp that clears the column, and leave the compounds it pushes out out
of the fit. Measure with the campaign's gas, split ratio and `load_time`.
For dry gas, `inject_time` is the program's end minus `load_time`, at most
16 min.

One grid run replicated 2-3 times: ties and the stop rule need the replicate
spread from the first batch on.

Analysis: the first column's model for every target, the light gases as one
band. Per grid start: when the guarded compound arrived, when the last
compound for the switched column left, and whether a window fits.

**Gate (blocking): your operator signs the table.** The question shows, per
row, the start, the arrival time and the run's tag; for the whole table, the
split ratio, `load_time`, the gas, the margin and the flow gain you propose;
and a figure of the arrival times against the start. Then change the table
as above.

## S1b — The switched column

The grid runs again, now in switched mode, at two or three levels of the
switched column's own pressure (AUX 3 on Bran, only once your operator has
confirmed the GC applies it). E.g. 6 starts × 3 levels: 18 runs.

Each run is an S1a run plus a window and an AUX 3 level, nothing else: the
grid runs, and the ramped ones. That S1a run is its **twin**: the same run
without the window. Place the window as above. The run must last until the
last compound has left the switched column (CO on Bran): lengthen the
isothermal time if needed.

1. A blank in switched mode: the detector steps at the valve switches.
2. **The first window**, at the start with the most room. Compare it with
   its twin: nothing for the switched column left in the bypass (no light
   band, no CH₄ just after `t_close`); the guarded compound not earlier
   than in the twin. Anything you cannot explain:
   stop, ask your operator (blocking).
3. The rest of the starts and levels.

## Checks in every switched-mode phase

- Every switched-mode run gets the checks in your `gc-instrument` skill. A
  failure stops the run (`INCIDENTS.md`).
- **Sentinel** injections show whether the first column has drifted since the table
  was signed. A sentinel is one grid run repeated (the start nearest the
  campaign's, bypass mode, the table's gas): before S1b, after every ~8 h of
  switched-mode runs, and in S6. An arrival earlier than the signed one
  stops the campaign: ask your operator (blocking) whether to re-sign.

## S2a — Peaks, then the processing

Identify the peaks on the S1 traces in `peaks.csv` (its columns:
`method-development`), with a **detector (`channel`) and a `path` per
target**, the evidence and a confidence; the system peaks from the blanks
with the role `system`.

Then the review of the processing and the assignment (the
`method-development` skill), with one processing per detector, the TCD's
first, and the delay between the detectors and its tolerance from S1a. The
review figure: one panel per injection, TCD and FID stacked. Your operator
approves (blocking) the assignment (each target's name, detector, path and
retention time, with its evidence) and the processing.

## S2b — The model

General rules for both columns: `gc-retention-models`, `gc-resolution`.

**The first column,** fitted on S1a: ln k = A/T + B per compound, and the
migration integral for methods with ramps
([background](../method-development/references/gc_optimization_background.md)).
It gives when each compound leaves the first column.

**The switched column,** fitted on S1b. A compound enters it when it leaves
the first column. Until `t_close` it moves at the speed the inlet gives the
column; after `t_close`, at the speed its own pressure gives. In the grid
runs the oven is constant, so no integral is needed for the fit (the
ramped runs need it):
- the share of the column covered before `t_close` = (`t_close` − entry) /
  (t_M,window × (1 + k));
- the rest takes (1 − that share) × t_M,after × (1 + k).

Fit A and B per compound, one t_M,window per inlet pressure, one t_M,after
per AUX 3 level, and the transfer time to the detector. For a method with a
ramp, predict with the migration integral and the same values.

**The window's own effect:** while the window is open, the first column
runs slower: on Bran it pushes into the switched column instead of the
needle valve. Fit it as one factor, the first column's speed while the
window is open, from the guarded compound's shift against its twin. It
acts on everything still on the first column during the window, so what
spends longest there moves most; at a hot start it can hold a compound for
the switched column past `t_close`.

Then the model validation (the `method-development` skill), on runs not
fitted, ramped ones among them.

If the model misses its tolerance after one refit: the fallback.

## S3 — Search in silico

On the model, search inside the method limits: the start, the oven and inlet
programs after the window, and AUX 3 between the lowest and highest level
S1b measured (outside them the switched column's model does not hold). For
each candidate, place the window as above from the model's times; drop it
if no window fits. The model predicts the guarded compound too, so the search
does not need the table.

Rank the candidates by the spec's floors and objective, each target on its
own detector (`gc-scoring`). The start is the expensive choice: each new one
needs a signed table row (S4a). So choose the starts here, about five in one
go, as a batch (`gc-experiment-design`).

The baseline, from the model and the S1 data: two separate methods (the
fastest switched-mode method for its targets, the fastest bypass method for
the rest) and their run times together.

## S4 — The best methods on the instrument

The candidates' starts are probably not in the table. So measure them
first.

**S4a, bypass first.** For each candidate, one bypass-mode run at its start,
the oven and inlet held there until the guarded compound has arrived, the
run ending there. It gives, for exactly that start, when the compounds for
the switched column leave and when the guarded compound arrives. Place each
window from it; drop a candidate where no window fits. Draft one table row
per candidate, and change the table as above (blocking).

**S4b, with the window.** One `injections` run of the candidates. Compare
each with its S4a twin, with the usual checks, and with the model's
prediction. Refit. A miss beyond the tolerance sends the campaign back to
S2b, once.

## S5 — Refine after the window

The start stays as signed and tested in S4b: the oven and inlet until
`t_close`, and the window. Change only what comes after `t_close`, where
the guarded compound cannot reach the switched column. Set the ranges so
nothing changes before `t_close`.

1. **The failing pair's own knob first:** 3-5 points from the model, one
   `injections` run.

   | Failing pair | Knob |
   |---|---|
   | A switched-column peak on a bypass peak | AUX 3 (moves the switched-column peaks only), or the inlet after `t_close` (the bypass peaks only) |
   | Two first-column peaks | the oven ramp, the inlet ramp |
   | Two early switched-column peaks (Ar/N₂ on Bran) | the start temperature: a new start, so back to S3 and S4 |

2. **Then in batches** of about five, chosen as in `gc-experiment-design`,
   over what comes after `t_close`, so your operator signs nothing new. Each
   round: the loop in AGENTS.md §4. Go on until the stop rule. A new start
   goes back to S3 and S4.

## S6 — Validate

Three replicates, the trim (`inject_time` moves with the program's end, at
most 16 min), one injection of the trimmed method, a sentinel. Report each
criterion per target on its detector, and the comparison with the two
separate methods.

## The fallback

If the model cannot be validated (S2b): take the best S1b method as the
start (`DECISION:`, timed question) and go to S5, using the first column's model only. The spec's criteria still apply, each target on its own detector.
