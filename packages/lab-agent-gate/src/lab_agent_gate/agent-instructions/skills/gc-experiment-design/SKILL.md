---
name: gc-experiment-design
description: Choosing the next GC runs - model-based optimisation as the default and when to use Bayesian optimisation (BO) instead, which method variables to include, the first runs, how to build a batch from the model, how far to explore at each stage of a campaign, testing the model on each batch, and when to stop. Read it when you design the first runs, plan a batch, decide how far to trust the model, or pick a stopping point.
---

# GC experiment design

"(inference)" means no direct precedent in the literature: our reading of the studies, or our own judgement.
Tables of closed-loop studies and stopping rules are in `references/studies.md`.

The procedure below is built from LC studies and optimisation theory.

## Start here: model-based or BO?

**Default: model-based optimisation.** Fit a model of each compound's retention and width, compute the score
from the predicted peaks, and let the model propose the runs.

The reason is the scorer. BO treats the score as a black box, so every chromatogram has to become a correct
number without supervision. One missed or phantom peak gives a wrong score, and the surrogate learns from it.
Noise read as peaks was the most common failure of an unattended loop.

What the model route gains:

- A missed or doubtful peak is a missing data point for one compound, not a wrong score for the whole run.
- The score is a known function of predicted peaks, so you can change the floors or the objective without new
  runs. Modelling the measured quantities and computing the score on top beat modelling the score directly.
- It can need fewer runs: under 5 injections for 16 parameters, against about 10 for BO with 4, on different
  samples.

What it costs:

- Every peak in every run must be assigned to a compound. A wrong assignment corrupts the fit, so flag
  doubtful peaks instead of guessing. Detectors that give no spectra cannot help with this.
- The model can be wrong. Its predicted best need not be the measured best, and a predicted baseline
  separation can come out as partial overlap. The model proposes; the instrument decides.

No study compares the two routes on one sample, so this default is a judgement, not a result.

Use BO instead only if the model cannot be validated even after you change its form and the scorer has been
validated, or as a comparison arm (see "If you run BO").

## What to vary

Search every method variable that moves the peaks and that this instrument lets you change, not only the
temperature ramp. Read them from the `gc-instrument` skill and the method limits:

- oven: start temperature, holds, ramp rate, further ramps;
- carrier: inlet pressure, constant or programmed, or column flow;
- other pressures that act on a column (auxiliary or sweep pressures);
- valve timing: backflush or cut time, a switching window;
- split ratio, if peak width or amount matters.

Rules:

- The model predicts only what it was fitted on. Each variable you search must have varied in the fit runs,
  and the search must stay inside the range it covered.
- Vary ramp and pressure (or flow) together across the fit runs, or systematic errors hide in dH and dS.
- Compute valve times from the model's predicted times where you can, instead of searching them blindly
  (inference).
- Changes of elution order give several optima, so a search over one variable can miss the best method.
- More variables weaken Thompson sampling and need more fit runs. Leave out variables that do not move the
  pairs that matter.
- Respect the instrument: discrete ramp sets, setpoint resolution, and setpoints that differ from true values.

## First runs

- Fit the model on space-filling runs across all the variables you will search.
- For ramps alone, 4-5 runs with different rates are enough. Those studies mostly varied the ramp only, so add
  runs for each further variable; 2-3 per variable is a starting point (inference). Do not vary one at a time.
- Hold back 1-2 runs to check the fit.
- A cheap temperature scan shows where the elution order changes.

## One at a time, or in batches

Let the length of a run and the cost of a pause decide. Choose in S0 and state it in the spec, with the
reason.

- Long runs: one injection at a time is fine, and each result informs the next choice. Use expected
  improvement (see "One injection at a time").
- Short runs with a step between rounds that only your operator can do, such as allowing new valve timings:
  run batches of about 5, so your operator is not needed after every run.

Keep the batch size fixed within a campaign.

## Building a batch

One draw is one complete set of model parameters. It predicts every candidate method, so all candidates in a
draw are judged in the same imagined world. Never draw separate parameters per method.

1. **Make a wide candidate pool** inside the fitted range, across all the variables. Include very different
   methods; a large share of a wide pool can be useless, and that is fine.
2. **Draw many parameter sets** from the fit, using the full covariance, because the parameters are strongly
   correlated. Parameter spread alone is too narrow: add the residual error of the fit, then calibrate. Widen
   the spread until a stated share of all measured results fall inside it, for example 95 % within 2 sigma
   (inference).
3. **Rank the candidates within each draw.** Methods that meet every floor come first, ordered by the
   objective. The rest follow, ordered by how far they miss the floors. This way the ranking still works
   before any method meets the floors.
4. **First slot, best predicted:** the best objective among methods that meet the floors in at least half the
   draws.
5. **Other slots, Thompson sampling:** take one draw per slot and pick that draw's top method. Where the draws
   disagree, the batch spreads out by itself.
6. **Replace duplicates** with that draw's next method. A method is a duplicate if a run could not tell it
   from a method already in the batch or already run: its predicted retention times and critical-pair
   resolutions lie within the replicate spread of the other's (inference).

Thompson sampling is the default because it has no setting to tune and adds little to the parameter draws. Its
support is theoretical, and its one chromatography use was slower than single-objective BO.

### One injection at a time

Use the same draws and floors as for a batch, but average over the draws instead of using one draw per slot.

1. For each candidate in each draw, compute the improvement: how much it beats the best measured method that
   met the floors. It is zero if the candidate is worse, or misses a floor in that draw.
2. Average over the draws. Run the candidate with the largest average.
3. Before any measured method meets the floors, run the candidate that meets them in the most draws.

Why this rule:

- It is the standard one-at-a-time rule when a known score sits on top of modelled quantities.
- It weighs the gain against the uncertainty, so it needs no separate rule for how much to explore. It is only
  as good as the spread, so calibrate it as above.
- Thompson sampling's advantage is that a batch spreads out by itself. With one run per round that advantage
  is gone, and what remains is randomness.
- Searches driven purely by uncertainty failed less often than always running the predicted best, but proposed
  runs about 4 times longer when run time was not limited. Where runs are long, that is a poor trade. Use the
  largest disagreement only when the model fails its test.

## How far to explore, by stage

| Stage | Signs | The batch | How far apart |
|---|---|---|---|
| Model unsure | large errors in the last batch, wide spread | best predicted, then the methods where the draws disagree most among those that may be good | far apart |
| Model holds | errors within the spread | best predicted, then Thompson sampling | as the draws fall |
| Final refinement | floors met, one pair or the run time left | mostly best predicted and small steps around it; move the variable that acts on the failing pair | small steps are fine |

- Running the predicted best is normal and belongs in every batch. While the model is unsure, it should not be
  the whole batch, because it teaches the model about one place only.
- How much this matters is unclear. One LC loop that always ran the predicted best improved usefully within 5
  injections. In an LC simulation, the same rule failed on 1.6 % of samples with perfect peak detection and up
  to 42 % with poor detection, against 0-8 % for uncertainty-driven searches. Known targets and checked
  assignments should lower that risk; an imperfect model and real noise, which the simulation did not have,
  could raise it (inference).
- Small final steps must still change something you can measure: the predicted change has to exceed the
  replicate spread, or the runs cannot be ranked.
- Choose the final method with a margin above the floors, for example the best one that meets them in 90 % of
  the draws. With hard limits the optimum sits on the boundary.
- Write one journal line per batch: which rule you used and why.

## Testing the model on each batch

- Before refitting, predict the new batch with the old model and record the errors per compound. Then refit.
- A new batch is the honest test of the model. Leave-one-out errors on the fit runs are optimistic.
- Errors within the spread: carry on.
- Errors outside the spread: calibrate the spread again, and make the next batch improve the model.
- Errors that stop shrinking from batch to batch mean the model's form is wrong, not that it lacks data.
  Change the form (inference; state your threshold before you start).

## Stopping

- When the floors are met and the predicted gain has stayed below the replicate spread for several batches in
  a row, ask your operator and recommend going on. Without an answer, go on. The campaign ends when your
  operator says so or the budget is spent.
- Gains flatten early: the best run came at 11 of 22 in one GC simplex, and the first acceptable method at
  runs 9-19 of 40 with BO.
- Do not stop at the first run that is worse than the best. A single worse run is expected.
- A stable set of top candidates is a better signal than a stable best score.
- Confirm the final method with replicates and runs close around it. In one case such a check found two better
  methods than the search had.

## If you run BO

BO has no model of the separation. It fits a statistical surrogate to the scores and needs a validated scorer.

- First runs: there is no consensus, from about 10 per variable down to 2(d+1) for d variables. Published
  chromatography loops used 6-7 runs for 3-6 variables.
- Compare it with random search or a space-filling design at the same budget. Among black-box methods at
  25-200 runs, BO was the most data-efficient.
- For a batch, BO has to pick several runs before it sees any result. Without a mechanism to keep them apart
  they cluster: one test put 9 of 10 points in the same place. There are two kinds of mechanism. One pretends
  the first pick already has a result, refits, and picks the next (Constant Liar, Kriging Believer). The other
  lowers the score around points already picked (local penalisation). Sources disagree on which is best and
  none tested GC. Use the library's default, sequential greedy qNEI.
