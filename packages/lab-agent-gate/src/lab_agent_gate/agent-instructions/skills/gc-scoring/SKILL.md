---
name: gc-scoring
description: How to score a GC method - floors plus one objective, how to treat lost and merged peaks, how to compute resolution from measured peaks, and what to watch for if you use a composite score such as Dixon's. Read it when you set up or change the scoring, define a criterion, or compare two methods.
---

# GC scoring

"(inference)" means no direct precedent in the literature: our reading of the studies, or our own judgement.
Peak-picking and detector facts are in the `gc-instrument` skill; predicted widths are in `gc-resolution`.

## Default: floors plus one objective

State the criteria in two parts (the numbers are examples):

```
Floors (a method that misses one is not a candidate):
- every target found
- Rs >= 1.5 on every named pair
- last target before 20 min

Objective (one number, no finish line):
- minimise the last target's retention time
- methods within the replicate spread count as equal; among those, the larger worst-pair Rs wins
```

Apply the same criteria to predicted and to measured peaks.

This has not been tested head to head against a composite score. The case for it is how composites failed:
arbitrary weights, weights that changed the conclusions, time that was nearly free, and overlap at the
optimum.

Use a Pareto front only when the trade-off between run time and separation is unknown. It costs runs: one
Pareto search spent many in impractical regions.

## Rules

- Score named peaks against the known target list, one entry per target. A target that is not found fails its
  floor (inference). Do not count detected peaks: noise read as peaks was the most common failure of an
  unattended loop, and a merged pair counts once.
- Treat a merged pair, or a measured Rs below about 1, as failing the floor. Widths are unreliable there
  (Boelrijk 2023).
- Always bound or score time. A resolution-only objective drifted to a 108 min analysis. Do not divide by
  time: a ratio drives the time towards zero.
- Hard limits pull the optimum onto the limit. Choose the final method with a margin (inference).
- Over-resolution should earn nothing. A floor does this; a soft score needs its resolution term capped at
  1.5 or 2.
- Measure the replicate spread in GC before you use it as the tie band (inference).

## Resolution from measured peaks

For near-symmetric peaks, from the widths at half height (Dixon 2024):

```
Rs = 1.18 (t_R2 - t_R1) / (w_h1 + w_h2)
```

For tailing peaks or very unequal heights, use the two edges that face each other. Peak j elutes after peak i:

```python
from math import log, sqrt

def rs_facing(t_i, t_j, b_i, a_j, h_i, h_j):
    """b_i: back half-width of the first peak; a_j: front half-width of the
    second. Both from the apex, at 0.135 of that peak's own height."""
    F = sqrt(1 + 0.5 * abs(log(h_j / h_i)))   # the taller peak is wider at the smaller one's height
    if h_j >= h_i:
        return (t_j - t_i) / (b_i + F * a_j)
    return (t_j - t_i) / (F * b_i + a_j)
```

Check your code against these (equal heights, t_j - t_i = 4):

| Case | b_i | a_j | Rs |
|---|---|---|---|
| both symmetric | 2 | 2 | 1.00 |
| the first tails into the second | 6 | 1 | 0.57 |
| the second tails away from the first | 1 | 1 | 2.00 |

This is Boelrijk 2023, Eq. (3)-(4), with two corrections. The paper prints the asymmetry as front/back, which
counts the outer edges instead of the facing ones; the authors' own code uses back/front. The height factor is
applied only to the taller peak.

- An Rs from a peak whose edge could not be measured (taken from the valley between the peaks, say) is only a
  bound, not a measurement: a floor that rests on one is not verified. A rising baseline can hide edges that
  are there.

## If you use a composite: Dixon's objective

Minimised, with N the detected peaks, RsCrit the lowest Rs between consecutive peaks, t_RL the last peak in
min (Dixon 2024):

```
R = 0.6 (7 - N)/7 + 0.3 (2 - RsCrit)/2 + 0.1 t_RL/22     for RsCrit <= 2
R = 0.6 (7 - N)/7 + 0.1 t_RL/22                          for RsCrit > 2
```

- R is a penalty: 0 is ideal, 1 worthless, lower is better.
- 7 and 22 are one study's analyte count and longest run. Replace them for your problem. Moving the Rs target
  means a new normalisation and new runs.
- Time is nearly free: one minute costs 0.0045, so one lost peak (0.086) is worth about 19 min (inference).
- Merging can pay: a pair at Rs 0.3 costs 0.255, but if the picker merges it the loss is only 0.086
  (inference).
- N has no identity check, so noise can raise it.
- A run that misses targets can score lower than a complete one. Compare R only between runs in which every
  target was found.

## Sources

- **Boelrijk 2023**: Boelrijk J, Ensing B, Forré P, Pirok BWJ. Closed-loop automatic gradient design for liquid chromatography using Bayesian optimization. *Analytica Chimica Acta* 1242, 340789 (2023). https://doi.org/10.1016/j.aca.2023.340789
- **Dixon 2024**: Dixon TM, Williams J, Besenhard M, Howard RM, MacGregor J, Peach P, Clayton AD, Warren NJ, Bourne RA. Operator-free HPLC automated method development guided by Bayesian optimization. *Digital Discovery* 3, 1591-1601 (2024). https://doi.org/10.1039/D4DD00062E
