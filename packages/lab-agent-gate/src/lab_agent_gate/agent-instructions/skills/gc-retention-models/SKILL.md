---
name: gc-retention-models
description: Retention models for temperature-programmed GC - the ln k(T) forms, the migration integral, hold-up time, how to design the calibration runs, predicting programmed runs, moving a model to another column, and where the model stops being valid. Read it before you fit or use a retention model, choose calibration runs, or trust a predicted retention time. Instrument facts are in the `gc-instrument` skill, not here.
---

# GC retention models

Equations and reported errors are in `references/equations.md`.  "(inference)" means no direct precedent in
the literature: our reading of the studies, or our own judgement.

## Where these models apply

- The models below were built for gas-liquid partition on wall-coated columns. On adsorption columns,
  ln k = A/T + B is an empirical fit that has not been validated (inference).
- Very polar analytes on polar phases are poorly covered. Treat such fits as untested.

## Model form

- Predict programmed retention by stepping the solute along the column with a local k(T) and a local carrier
  velocity until the distance reaches L (the migration integral).
- Integrate in equal time steps, not equal length steps, because late eluters are cold-trapped. A step of 1 s
  is accurate enough.
- Default (inference): start with two parameters per solute, ln k = A/T + B, calibrated over the elution
  temperatures of the methods you will run. Add dCp only to extrapolate, and report it as weakly determined.
- Sources disagree on whether dCp is needed, and none compares the two forms on the same data. Programmed runs
  determine it poorly: it can be far off while the retention times still fit.
- Choose a reference temperature inside the elution range, not at the start temperature (inference).

## Hold-up time and carrier flow

- Calibrate the column dimensions before you trust a hold-up time computed from flow. Nominal dimensions cost
  up to 34 s of mean error, against 1-2 s calibrated.
- Only L/d can be fitted from retention, because t_R scales with L^2/d^2.
- Alternatively measure t_M and back-calculate the inlet pressure from it.
- Methane is retained on low-beta columns, so it is a poor t_M marker there. Check that your marker is
  unretained on your column, or ask your operator.
- The velocity equations assume constant inlet pressure. For constant flow, the only stand-in is Leppert's
  linear pressure ramp.
- The H2 viscosity law in `references/equations.md` is printed with a probable typesetting error. Check it
  against a table before use. Leppert's law is for He.

## Fit design

- Programs can replace isotherms for fitting, at about 5 % of the instrument time.
- Design (inference): 4 single ramps spread over the usable rate range, 5 or more if L/d is fitted, and 1-2
  extra ramps held out. Two very different runs can work, at a larger error.
- Vary the ramp and the pressure (or flow) across the fit runs, or systematic errors hide in dH and dS.
- One fit from a random start is unreliable: it reached the optimum in about half of the fits. Use several
  starts (10 in one study) or a start set in the dH-dS valley.
- Bound k between 0.01 at the lowest and 100 at the highest program temperature.
- Expect dH, dS and dCp to trade off: different parameter sets fit equally well. Do not read single parameters
  as chemistry.

## Checking a fit and its uncertainty

- Predict one or two held-out ramps after every fit. Leave-one-out errors are optimistic.
- Reject a fit where dCp sits on its bound, or where dH and dS sit in a different valley from a second start
  (inference).
- Slow ramps give the largest absolute misses.
- Parameter uncertainty alone understates the error (1-2 s against misses of up to 16 s). Add a residual term
  to the prediction variance.
- Draw parameters with the full covariance, because dH and dS correlate strongly (inference). Where dCp sits
  on a bound, a Laplace covariance is not valid (inference).

## Transfer between columns

- Parameters transfer between columns of the same phase after the dimensions are re-estimated. Calibrate in
  the order length, ID, film.
- Parameters fitted with a wrong L/d predict on that column but do not transfer.
- Recalibrate after trimming or ageing.

## Range of validity

- Inside the elution temperatures of the fit runs, expect about 1 % or a few seconds. Beyond them the fit no
  longer holds: errors reached about 30 % in isothermal extrapolation.
- Fits on single ramps carry over to multi-ramp programs.
- Extrapolating from programs to an isothermal run gave up to 2 %, biased low. Make fit runs resemble the runs
  to predict, including isothermal segments (inference).
- Weakly retained compounds failed at low ramps and low pressures.

## Sources

- **Leppert 2023**: Leppert J, Brehmer T, Wüst M, Boeker P. Estimation of retention parameters from temperature programmed gas chromatography. *Journal of Chromatography A* 1699, 464008 (2023). https://doi.org/10.1016/j.chroma.2023.464008
