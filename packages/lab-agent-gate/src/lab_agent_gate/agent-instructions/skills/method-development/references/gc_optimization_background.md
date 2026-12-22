# Background: how GC separations respond to what you can change

Optional background. A summary of
J. V. Hinshaw, "Optimization of Separations and Computer Assistance", ch. 4
in R. L. Grob, E. F. Barry (eds.), *Modern Practice of Gas Chromatography*,
4th ed., Wiley 2004, pp. 193-228; plus R. D. Sacks, ch. 5 (high-speed GC),
§5.5-5.6, on carrier gas and speed. Section numbers refer to the book. It is
advice: the spec, the hard rules and your operator's answers come first.

## What you can and cannot change

The column (length, diameter, film, stationary phase) is fixed on our
instruments; what you change is the temperature program, the inlet pressure
(program) and, on some setups, valve timings and the split (§4.4). If no
temperature and pressure meet the resolution goal in the time allowed, the
column is the limit: report it as such (a longer or narrower column, or
another phase, is the operator's decision, §4.2, §4.4.2.1).

## Set the goal as "the resolution of the critical pair, in the least time"

- The critical pair is the adjacent pair with the lowest resolution; it
  alone decides the trade-off between speed and resolution (§4.4.1).
- The chapter treats resolution 1.5 as baseline separation and recommends
  about 2.0, so that column ageing or an unexpected peak does not break the
  method (§4.3.2, §4.4.1). Its numbers refer to the classical resolution;
  check how your Rs compares on a few peaks before you adopt them as S0 criteria.
- "Time" can mean the last peak or the whole cycle. A temperature program
  adds oven cool-down and re-equilibration before the next injection,
  minutes that isothermal runs do not pay (§4.4.2.2). Say in the spec which
  one counts.

## Pressure (carrier velocity): a speed knob that keeps the order

- Retention time scales with 1/velocity: faster carrier, proportionally
  shorter run (§4.3.2, §4.4.1).
- Resolution is best near an optimum velocity: it drops below it (diffusion
  in the gas) and, gradually, above it. With hydrogen the efficiency falls
  more slowly with velocity than with helium, so speed costs less resolution; hydrogen also gives about
  twice the velocity of helium at the same pressure (§4.4.1; Sacks §5.6.1).
- In isothermal runs a change of velocity does not change the elution order
  or relative retention (§4.4.2). In temperature-programmed runs it can:
  peaks then reach the column end at different temperatures, so pairs may
  shift or even swap (§4.1).
- Very narrow peaks (fast conditions) lose resolution that models do not
  predict, because the injection plug and the detector's response cannot
  keep up (§4.3.2, Sacks §5.5.2). On a valve-injected GC, expect model
  predictions to get optimistic at the fastest conditions.

## Temperature: changes the order

- Retention roughly halves for every 15-20 °C (§4.4.2.1).
- Each compound has its own line ln k = A/T + B (T in kelvin). Two
  temperatures fix it; three (the lowest, the highest and one in the middle
  of the range you will use) are more reliable (§4.4.2.1, §4.5.1.1).
- Because the lines have different slopes, peaks can merge at one
  temperature and swap order at another. Re-identify peaks whenever
  conditions move far; never assume the order of the last run (§4.4.2.1).
- A window diagram (separation factor, or better resolution, of each
  adjacent pair against temperature) shows where all pairs are separated
  at once; the optimum is the fastest point inside a window. Resolution
  windows need peak widths, not only retention (§4.4.2.1).

## Temperature programs

- A peak elutes when its accumulated migration reaches the column end: the
  integral over time of 1 / (t_M(t) (1 + k(T(t)))) reaches 1. Step through
  the program numerically; small steps are needed (§4.4.2.2, §4.5.1.2). The
  same works for pressure programs, holds and steps.
- The program rate moves peaks relative to each other like temperature
  does: pairs can co-elute at one rate and reverse at the next. The useful
  view is resolution of every adjacent pair against the rate (or the
  parameter you vary); the optimum is the fastest setting where no pair
  falls below the goal (§4.4.2.2).

## Models (S2b, S3)

`gc-retention-models` and `gc-resolution`. Two things from the book that they
do not say: programmed runs show small extra deviations, because the carrier
flow lags behind changes of temperature and pressure, and a small time offset
in the model often absorbs them (§4.5.1.2); and the column's temperature can
lag behind the oven's setpoint.

## Speed versus capacity

Faster separations hold fewer peaks: in the book's example, a column four
times shorter separates four times faster but fits only half as many peaks
at a given resolution (Sacks §5.5.2). The faster the method, the more a crowded region (many targets
close together) limits it.

## Sources

- **Hinshaw ch. 4**: Hinshaw JV. Optimization of separations and computer assistance. In: Grob RL, Barry EF (eds.), *Modern Practice of Gas Chromatography*, 4th ed., Wiley, 193-228 (2004). ISBN 978-0-471-22983-4. https://doi.org/10.1002/0471651141.ch4
- **Sacks ch. 5**: Sacks RD. High-speed gas chromatography. In: Grob RL, Barry EF (eds.), *Modern Practice of Gas Chromatography*, 4th ed., Wiley, 229-274 (2004). ISBN 978-0-471-22983-4. https://doi.org/10.1002/0471651141.ch5
