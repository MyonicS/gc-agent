# ADR-0017: The agent processes its chromatograms and chooses methods with its own model

Accepted 2026-11-09. No optimiser or scorer in GC-agent: 2026-11-12.

## Decision

1. **The processing is the agent's code.** Baseline, peak detection and peak
   measurement are the agent's own `processing.py` and `processing.json`,
   in the campaign's folder.
2. **The operator approves it, then it is locked.** At the S2a review the
   operator checks the detected and named peaks on the exploratory runs.
   After that the processing's hash is journalled and stored in every row of
   `assignments.csv`, and `lab_agent_gate.analysis.check_assignments`
   refuses rows from any other processing. A later change needs a timed
   question and a re-extraction of every run.
3. **Methods are judged by the spec, from named peaks:** floors that must
   hold and one objective, computed from `assignments.csv` the same way for
   measurements and for the model's predictions (the `gc-scoring` skill).
   The agent still knows composite scores such as Dixon's `R`, as a
   comparison, not as the criterion.
4. **Methods are chosen by the agent's own model,** in batches or one at a
   time, run with the `injections` plan, through an acquisition rule the
   agent names in the journal. Each batch first tests the model as it stood.
5. **No optimiser and no scorer in GC-agent.** There is no plan that searches
   by itself, no recommendation service and no fixed scoring code. If a
   campaign needs Bayesian optimisation, the agent writes it, as its own
   code, and runs each batch with `injections` (the `gc-experiment-design`
   skill, "If you run BO").
6. **Fixed formats link the agent's code to everything else:** the injection
   table (`injections()`), `peaks.csv` and `assignments.csv`, all in
   `lab_agent_gate.analysis`. The companion and the report read only checked
   files.

## Why

- **A fixed detector has to work on any method, unattended.** Peak widths and
  heights change with the method while a detector's settings are fixed
  numbers, and the baseline shifts with the inlet pressure. Campaigns
  needed several review rounds before a setting could be locked, and one
  wrote its own scoring code with the operator's approval.
- **The search plan wasn't used.** The agents ran their refinement as batches
  of `injections`, chosen with a retention model of their own. A model that
  knows the physics needs fewer injections than a search that treats the GC
  as a black box. A model-guided campaign has since run in full on the
  simulated setup and worked (2026-11-12).
- **A composite score has no names.** It was built for blind scoring; the
  operator approves criteria about named compounds (a pair's resolution,
  the last target's time), which such a score can't state.
- **A current agent can do Bayesian optimisation itself** when a campaign
  needs it, so a built-in optimiser, with its service to start and its call
  inside a running plan, isn't worth keeping.

## Costs

- **The result rests on code the agent writes.** The control is the
  operator's S2a review and the lock, not a fixed implementation.
- **Nothing changes for safety:** the processing and the model run in the
  sandbox and act on nothing; every injection still goes through a plan,
  within the limits in the hardware (ADR-0013) and the setup's checks
  (ADR-0014).
- **The model's quality depends on the model the agent runs on.** Whether it
  reaches peak areas good enough for the criteria is untested.
- **Two campaigns compare directly only under the same processing;** the
  hash says whether they did. Whether the hash check is worth its burden is
  to be judged after the first campaigns.

## Not chosen

- **A fixed scorer with a better detector** (a baseline that follows a
  pressure ramp, settings that scale with the method): still needs a
  detector that works blind on every method, and still scores without
  names.
- **A shared processing and model core in the tool zone:** too narrow for a
  new setup or problem (a valve window, a second column, a liquid sample).
  Deferred, not rejected: if every campaign writes the same parts, they can
  become shared helpers.
- **The agent's own processing without a lock:** the model would be fitted
  on data whose extraction moves under it, and the operator's review would
  no longer cover the data used.
