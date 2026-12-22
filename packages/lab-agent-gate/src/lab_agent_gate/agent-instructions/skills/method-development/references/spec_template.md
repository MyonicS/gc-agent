# Spec: <campaign>

Strategy: <standard, or another of the strategy skills you have>

Approved by the operator: <journal seq>. Changes after approval: one line
each below, with the journal seq and who decided.

## The problem

> Your operator's statement of the problem, quoted word for word from the chat
> (usually their first message).

Your reading of it, and the mixture.

## Targets

| Channel | Targets that must be separated | Pairs known or expected to be hard |
|---|---|---|
| | | |

Compounds that are present but not targets, and why they are not.

## Floors and objective

As numbers, so "done" can be checked (`gc-scoring`).

Floors (must hold; a method that misses one is not a candidate):

- e.g. every target found on <channel>
- Rs >= 1.5 on every named pair, from measured edges
- last target before <t> min

Objective (no finish line; improve it until the stop rule):

- e.g. minimise the last target's retention time
- methods within the replicate spread count as equal; among those, the larger
  worst-pair Rs wins

Reference, for the report only (optional): e.g. <t> min would be excellent.

Floors should be reachable, as far as anyone knows. Use a Pareto front instead
only if your operator does not know the trade-off in advance.

## One at a time or in batches

One injection at a time, or batches of <n>, and why (`gc-experiment-design`).

## What the problem needs

Think it through before you plan a phase. Ask your operator for what is
missing, in the approval question.

| Information | Needed for | Source | Status |
|---|---|---|---|
| How the sample was prepared, exactly | every peak's identity | your operator, always asked | provided / to ask |
| e.g. which peak is which compound | criteria 1, 2 | standards / an assigned reference chromatogram / a bottle of known composition | provided / to ask / missing |

- **Identities:** where they come from. Without them, a criterion about
  named compounds cannot be judged.
- **The column's selectivity for the critical pairs:** from literature or
  your own knowledge, labelled as which. Compounds that interleave on this
  phase can turn a stated criterion into a different one.
- **Hardware facts the design depends on:** cut or transfer times, caps,
  vial capacity.
- **What the operator means** by the request's terms.

## How each criterion is measured

Per criterion: the quantity that judges it (Rs between which peaks, which
targets present, which time) and how you compute it from your processing
(`gc-scoring`). A criterion that cannot be measured as stated is reworded with
the operator now, not reinterpreted later.

## Method families in scope

For each family (isothermal, step: hold -> ramp -> hold, temperature ramp,
pressure ramp, combined): in or out, and why. For each one in: its parameters
and their ranges, inside `lab-agent-gate method limits`. A limit that rules
something out is named as a limit.

## Time

- Deadline: <YYYY-MM-DD HH:MM> UTC
- Budget: <h> of wall clock since the first plan (what `status` reports as
  `elapsed_h`; on a simulated GC, `instrument_h`), split per phase (S1, S4,
  S5, S6) and a reserve, with what the reserve is for. Plan to use the time before the deadline, less the report: the budget buys a better method.
- What the rest of the budget is for once the gains flatten, in order: e.g.
  one batch where the model has not been tested, robustness runs, replicates.

## Questions for earlier data

Earlier campaigns' data is read only to answer these.
