# Equations

Symbols: k retention factor, T temperature (K), R gas constant, beta phase ratio, t_M hold-up time (s), L
column length (m), u local carrier velocity (m/s), eta carrier viscosity (Pa s), p_i, p_o inlet and outlet
pressure (Pa).

## Retention factor

- Two parameters, ln k = ln(a/beta) + dH/(RT), dH in J/mol "expressed positive".
- Two parameters with entropy: k = (1/beta) exp(dS/R - dH/(RT)).
- Three parameters: K = exp(A - B/T + C ln T) (dH, dS, dCp, T0 = 90 C). The 2014 paper prints it with + B/T.
- Claumann: dH(T0), dS(T0), dCp, T0 = 50 C.
- Leppert K-centric form (T_char, theta_char, dCp). With dCp = 0 it reduces to
  ln k = (T_char^2/theta_char)/T - T_char/theta_char (inference). This is the form ln k = A/T + B.

## Migration integral

- Snijders, Delta t in s: sum over x of (Delta t u_x)/(1 + k_x) = L.
- Leppert: dt/dz = (1 + k)/u_m.
- Claumann: 1 = integral from 0 to t_R of dt / (t_M(t) (1 + k(t))), t_M a function of time only.

## Hold-up time

- From flow and geometry (Poiseuille, compressible gas):
  t_M = (128/3) (L^2/d^2) eta(T) (p_i^3 - p_o^3) / (p_i^2 - p_o^2)^2.
- Empirical (He/N2, dichloromethane runs at 150-275 C, applied from 50 C):
  t_M [s] = 4.80037e6 * mu [Pa s] + 13.9052. Fitted to one system; do not reuse.
- H2 viscosity as printed (poise, T in K): eta = -1.089^-10 T^2 + 2.780^-7 T^2 + 1.950^-5. Probably means
  -1.089e-10 T^2 + 2.780e-7 T + 1.950e-5 (inference). Verify before use.

## Prediction variance

- s^2 = (1 + j_c (J^T J)^-1 j_c^T) s_e^2 (s^2 in s^2). The "1 +" is the residual term.

## Reported errors (see SKILL.md for use)

| Source | Error | System |
|---|---|---|
| Snijders 1995 | 0.93-2.07 % (col. A), 2.76-6.21 % (col. B) programmed | HP-1, He, constant pressure |
| Barcaru 2014 | 8.6 s / 0.0521 s RMS; 13.4 s / 0.08 s with 2 runs | DB-1 x DB-17, He |
| McGinitie 2012 | 0.64 % first dimension; two-ramp 0.61 % | HP-5 x Supelcowax, H2 |
| McGinitie 2014a | external ramps 0.1-0.4 s; dCp up to 63.5 % off | 5 % phenyl, 50 % phenyl, wax; H2 constant flow |
| McGinitie 2014b | 1.1-2.1 s calibrated, 7.9-34.1 s nominal | SLB5ms x 4, He |
| Claumann 2015 | 0.25-4.93 s, worst 0.64 % on 2 multi-ramp programs | DB-5, N2 |
| Leppert 2023 | at most 0.7 % programs; at most 2 % isothermal | Rxi-5SilMS, He |

## Sources

- **Snijders 1995**: Snijders H, Janssen H-G, Cramers C. Optimization of temperature-programmed gas chromatographic separations I. Prediction of retention times and peak widths from retention indices. *Journal of Chromatography A* 718, 339-355 (1995). https://doi.org/10.1016/0021-9673(95)00692-3
- **Barcaru 2014**: Barcaru A, Anroedh-Sampat A, Janssen H-G, Vivó-Truyols G. Retention time prediction in temperature-programmed, comprehensive two-dimensional gas chromatography: modeling and error assessment. *Journal of Chromatography A* 1368, 190-198 (2014). https://doi.org/10.1016/j.chroma.2014.09.055
- **McGinitie 2012**: McGinitie TM, Harynuk JJ. Prediction of retention times in comprehensive two-dimensional gas chromatography using thermodynamic models. *Journal of Chromatography A* 1255, 184-189 (2012). https://doi.org/10.1016/j.chroma.2012.02.023
- **McGinitie 2014a**: McGinitie TM, Ebrahimi-Najafabadi H, Harynuk JJ. Rapid determination of thermodynamic parameters from one-dimensional programmed-temperature gas chromatography for use in retention time prediction in comprehensive multidimensional chromatography. *Journal of Chromatography A* 1325, 204-212 (2014). https://doi.org/10.1016/j.chroma.2013.12.008
- **McGinitie 2014b**: McGinitie TM, Ebrahimi-Najafabadi H, Harynuk JJ. A standardized method for the calibration of thermodynamic data for the prediction of gas chromatographic retention times. *Journal of Chromatography A* 1330, 69-73 (2014). https://doi.org/10.1016/j.chroma.2014.01.019
- **Claumann 2015 (Part I)**: Claumann CA, Wüst Zibetti A, Bolzan A, Machado RAF, Pinto LT. Robust estimation of thermodynamic parameters (ΔH, ΔS and ΔCp) for prediction of retention time in gas chromatography, Part I (Theoretical). *Journal of Chromatography A* 1425, 249-257 (2015). https://doi.org/10.1016/j.chroma.2015.10.072
- **Claumann 2015 (Part II)**: Claumann CA, Wüst Zibetti A, Bolzan A, Machado RAF, Pinto LT. Robust estimation of thermodynamic parameters (ΔH, ΔS and ΔCp) for prediction of retention time in gas chromatography, Part II (Application). *Journal of Chromatography A* 1425, 258-264 (2015). https://doi.org/10.1016/j.chroma.2015.10.073
- **Leppert 2023**: Leppert J, Brehmer T, Wüst M, Boeker P. Estimation of retention parameters from temperature programmed gas chromatography. *Journal of Chromatography A* 1699, 464008 (2023). https://doi.org/10.1016/j.chroma.2023.464008
