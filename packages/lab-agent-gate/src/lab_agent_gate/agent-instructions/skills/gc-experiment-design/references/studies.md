# Closed-loop and sequential studies

| Study | Method, variables | Budget and runs to optimum |
|---|---|---|
| Morgan 1975 (GC) | simplex by hand, 2 (T, flow) | best at vertex 27 of 29; 20 of 25; 9 of 21 |
| Walters 1984 (GC) | simplex, 2 (T0, ramp) | 11 runs |
| Krupcik 1989 (GC) | simplex, 3 (T0, hold, ramp) | 22 + 11 design; best at 11 |
| Lancas 1991 (GC) | simplex after 2^3 factorial, 2 | 16 total; 6 simplex runs |
| Snijders 1996 (GC) | Nelder-Mead on a model | 8 verification runs; 1 per column |
| Berridge 1982, Berridge 1984 (LC) | unattended simplex | cap 30 and 40; optimum about 30 and 32 |
| Wright 1987 (LC) | simplex with DAD, 2 | cap 25, stopped at 19 |
| Bos 2022 (LC) | model, 16 parameters; BO, 4 | under 5 MDIs (model); MDI 8 (BO) |
| Boelrijk 2023 (LC) | GP-BO, 6 Sobol start | 34 runs; best at 27 and 18 |
| Boelrijk 2024 (LC x LC) | multi-task BO | 20 lab runs; measured best at MDI 7 |
| Dixon 2024 (HPLC) | BO and TS-EMO, 3 | 40 and 50; mean 13 and 26.3 |
| MoSeS 2026 (preprint) | BO variants, hierarchy | about 30 simulated, under 10 real |

# Stopping rules in the sources

| Rule | Threshold |
|---|---|
| Movement or response | no variable moved over 3 % of range in n+1 runs; response change under 2 %; cap 30 |
| Memory cap | 40 runs; optimum as mean of last 8 |
| Target hit three times | cap 25 |
| Score ceiling | CRF = 0 |
| Expected improvement | max EI under 1 % of best |
| Gain minus cost | continue while gain exceeds cost |
| Stable top set | top 25 % unchanged for 3 searches |
| Minimum simplex size | no contraction below 5 oven-setting degrees or 0.5 flow units |

## Sources

- **Morgan 1975**: Morgan SL, Deming SN. Optimization strategies for the development of gas-liquid chromatographic methods. *Journal of Chromatography A* 112, 267-285 (1975). https://doi.org/10.1016/S0021-9673(00)99959-X
- **Walters 1984**: Walters FH, Deming SN. A two-factor simplex optimization of a programmed temperature gas chromatographic separation. *Analytical Letters* 17, 2197-2203 (1984). https://doi.org/10.1080/00032718408065366
- **Krupcik 1989**: Krupčík J, Repka D, Hevesi T, Benická E, Garaj J. On the use of sequential simplex procedure for optimization of basic parameters influencing temperature in LTPGC analysis of multicomponent samples. *Chromatographia* 27, 367-370 (1989). https://doi.org/10.1007/BF02321285
- **Lancas 1991**: Lanças FM, Francelin RA, de Souza AJ. Simplex optimization of a programmed temperature capillary gas chromatographic separation. *Journal of High Resolution Chromatography* 14, 407-411 (1991). https://doi.org/10.1002/jhrc.1240140611
- **Snijders 1996**: Snijders H, Janssen H-G, Cramers C. Optimization of temperature-programmed gas chromatographic separations II. Off-line Simplex optimization and column selection. *Journal of Chromatography A* 756, 175-183 (1996). https://doi.org/10.1016/S0021-9673(96)00626-7
- **Berridge 1982**: Berridge JC. Unattended optimisation of reversed-phase high-performance liquid chromatographic separations using the modified simplex algorithm. *Journal of Chromatography A* 244, 1-14 (1982). https://doi.org/10.1016/S0021-9673(00)80117-X
- **Wright 1987**: Wright AG, Fell AF, Berridge JC. Sequential simplex optimization and multichannel detection in HPLC: application to method development. *Chromatographia* 24, 533-540 (1987). https://doi.org/10.1007/BF02688540
- **Bos 2022**: Bos TS, Boelrijk J, Molenaar SRA, van 't Veer B, Niezen LE, van Herwerden D, Samanipour S, Stoll DR, Forré P, Ensing B, Somsen GW, Pirok BWJ. Chemometric strategies for fully automated interpretive method development in liquid chromatography. *Analytical Chemistry* 94, 16060-16068 (2022). https://doi.org/10.1021/acs.analchem.2c03160
- **Boelrijk 2023**: Boelrijk J, Ensing B, Forré P, Pirok BWJ. Closed-loop automatic gradient design for liquid chromatography using Bayesian optimization. *Analytica Chimica Acta* 1242, 340789 (2023). https://doi.org/10.1016/j.aca.2023.340789
- **Boelrijk 2024**: Boelrijk J, Molenaar SRA, Bos TS, Dahlseid TA, Ensing B, Stoll DR, Forré P, Pirok BWJ. Enhancing LC×LC separations through multi-task Bayesian optimization. *Journal of Chromatography A* 1726, 464941 (2024). https://doi.org/10.1016/j.chroma.2024.464941
- **Dixon 2024**: Dixon TM, Williams J, Besenhard M, Howard RM, MacGregor J, Peach P, Clayton AD, Warren NJ, Bourne RA. Operator-free HPLC automated method development guided by Bayesian optimization. *Digital Discovery* 3, 1591-1601 (2024). https://doi.org/10.1039/D4DD00062E
- **MoSeS 2026**: Haddadnia M, Sim M, Hao H, Hotta K, Seifrid M, Fedotov D, Wu TC, Leong SX, Strieth-Kalthoff F, Aspuru-Guzik A. MoSeS enables autonomous chromatography operation through programmable analytical expertise. *ChemRxiv* preprint (2026). https://doi.org/10.26434/chemrxiv.15008042/v1
