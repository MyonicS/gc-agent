---
name: gc-resolution
description: Peak width and resolution predicted from a retention model in programmed GC runs - the equations, the width error to expect, extra-column broadening, and the margin to keep. Read it before you predict peak widths or resolution of a candidate method, or set a margin on predicted resolution.
---

# GC peak width and resolution

"(inference)" means no direct precedent in the literature: our reading of the studies, or our own judgement.
Instrument facts are in the `gc-instrument` skill.

## Equations

Resolution of two Gaussian peaks (Snijders 1996):

```
Rs_ij = (t_R,j - t_R,i) / (2 (sigma_i + sigma_j))
```

Width of an isothermal peak (Snijders 1995):

```
sigma = t_M (1 + k) / sqrt(N)
```

Width of a programmed peak (Snijders 1995). Step through the run with the retention model's time steps. In
each step x, at the band's position:

```
H_x    = [ 2 D_G/u + f(k) d^2 u / D_G + 2 k d_f^2 u / (3 (1+k)^2 D_L) ] / CE     (Golay)
f(k)   = (1 + 6k + 11k^2) / (96 (1+k)^2)
dL_x   = u_x dt / (1 + k_x)
S_x    = S_(x-1) (p_(x-1) / p_x)^2 + H_x dL_x                                    (S_0 = 0)
sigma  = sqrt(S_n) (1 + k_n) / u_n                                               (n = elution step)
```

- sigma: peak standard deviation in time. H: plate height (m). u: local carrier velocity (m/s). p: local
  pressure.
- d: column internal diameter (m). d_f: film thickness (m).
- D_G: solute diffusivity in the carrier (m^2/s), from the solute's molecular formula. D_L: diffusivity in the
  stationary phase, taken as D_G / 5e4.
- CE: coating efficiency, assumed to be 0.90.

## Using them

- Expect the predicted sigma to be off by about 10 %, and up to about 28 % at worst (Snijders 1995). Retention
  errors in the same study were generally under 4 %.
- Nothing in these equations is fitted, so a bias is possible: sigma was over-predicted on one column
  (Snijders 1995). Compare predicted and measured widths on your first runs.
- Keep a margin on predicted Rs near the target. With sigma about 10 % off, a predicted 1.5 is not a safe 1.5
  (inference).
- Extra-column broadening (injection band, valves) is not in these equations, and it matters: predicted
  separations came out as partial overlap, put down to injection broadening (Snijders 1996). Add a fitted
  variance to sigma^2 (inference), or a minimum width; one LC loop used a minimum base width of 0.3 min
  (Bos 2022).
- The equations assume He carrier and constant inlet pressure. Another carrier or constant flow needs new
  diffusivities and velocities (inference).
- Do not judge widths on overlapping peaks. Measured widths, and so a measured Rs below about 1, are
  unreliable (Boelrijk 2023).

## Sources

- **Snijders 1995**: Snijders H, Janssen H-G, Cramers C. Optimization of temperature-programmed gas chromatographic separations I. Prediction of retention times and peak widths from retention indices. *Journal of Chromatography A* 718, 339-355 (1995). https://doi.org/10.1016/0021-9673(95)00692-3
- **Snijders 1996**: Snijders H, Janssen H-G, Cramers C. Optimization of temperature-programmed gas chromatographic separations II. Off-line Simplex optimization and column selection. *Journal of Chromatography A* 756, 175-183 (1996). https://doi.org/10.1016/S0021-9673(96)00626-7
- **Golay**: Golay MJE. Theory of chromatography in open and coated tubular columns with round and rectangular cross-sections. In: Desty DH (ed.), *Gas Chromatography 1958*, Butterworths, London, 36-55 (1958).
- **Bos 2022**: Bos TS, Boelrijk J, Molenaar SRA, van 't Veer B, Niezen LE, van Herwerden D, Samanipour S, Stoll DR, Forré P, Ensing B, Somsen GW, Pirok BWJ. Chemometric strategies for fully automated interpretive method development in liquid chromatography. *Analytical Chemistry* 94, 16060-16068 (2022). https://doi.org/10.1021/acs.analchem.2c03160
- **Boelrijk 2023**: Boelrijk J, Ensing B, Forré P, Pirok BWJ. Closed-loop automatic gradient design for liquid chromatography using Bayesian optimization. *Analytica Chimica Acta* 1242, 340789 (2023). https://doi.org/10.1016/j.aca.2023.340789
