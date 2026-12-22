# The check: the simulator against held-out runs

Written by `fit/check.py`. Errors are simulated minus measured. `width`: half
widths at half height added, relative error, median; `vs_ethane`: the area
against ethane in the same run, relative error, median.

## December (split 4), held out: 19 runs

`area`: against ethane on the FID, CO2 on the TCD, in the same run.

```
                            n  missing  apex_mean  apex_rms  apex_max  width   area
channel path     compound                                                          
FID1B   bypass   1-C4H8    19        0      0.012     0.038     0.090 -0.017  0.485
                 C2H4      19        0      0.009     0.023     0.039  0.086  0.003
                 C2H6      19        0      0.002     0.013     0.031  0.087  0.000
                 C3H6      19        0      0.000     0.029     0.074 -0.006  0.126
                 C3H8      19        0     -0.003     0.018     0.042 -0.021  0.077
                 CH4        9        0      0.005     0.007     0.012  0.057 -0.018
                 n-C4H10   19        0      0.014     0.036     0.070  0.001 -0.121
        molsieve CH4       10        0      0.021     0.059     0.135  0.056  0.016
TCD2C   bypass   CO2       19        0      0.007     0.013     0.021  0.027  0.000
                 He         9        0      0.010     0.013     0.025 -0.051 -0.000
        molsieve Ar         9        0      0.010     0.016     0.035  0.195 -0.009
                 CO         9        0     -0.010     0.105     0.297 -0.216 -0.023
                 N2        10        0      0.013     0.025     0.043  0.220 -0.034
```

Resolution, and how often both say the same about 1.2 or more:

```
                   n    Rs  Rs_sim  same_order  agree
pair                                                 
Ar / N2            9  4.97    4.07        0.92   1.00
C2H4 / C2H6       19  3.49    3.15        0.80   1.00
C3H6 / C3H8       19  1.19    1.27        0.69   0.84
1-C4H8 / n-C4H10  19  1.13    1.13        0.85   0.74
```

## December (split 4), training runs: 94 runs

`area`: against ethane on the FID, CO2 on the TCD, in the same run.

```
                            n  missing  apex_mean  apex_rms  apex_max  width   area
channel path     compound                                                          
FID1B   bypass   1-C4H8    94        0      0.004     0.035     0.101 -0.025  0.505
                 C2H4      93        0      0.009     0.019     0.038  0.051  0.002
                 C2H6      92        0      0.002     0.017     0.062  0.068  0.000
                 C3H6      93        0     -0.010     0.027     0.070  0.005  0.191
                 C3H8      94        0     -0.006     0.022     0.052 -0.013  0.118
                 CH4       45        0      0.005     0.007     0.015  0.071 -0.021
                 n-C4H10   94        0     -0.001     0.047     0.098 -0.042 -0.085
        molsieve CH4       46        0      0.019     0.034     0.056  0.097  0.087
TCD2C   bypass   CO2       94        0      0.006     0.013     0.043  0.062  0.000
                 He        45        0      0.005     0.009     0.027 -0.031  0.024
        molsieve Ar        47        0      0.007     0.019     0.067  0.194  0.018
                 CO        49        0     -0.035     0.142     0.647 -0.216  0.024
                 N2        49        0      0.010     0.036     0.138  0.269 -0.000
```

Resolution, and how often both say the same about 1.2 or more:

```
                   n    Rs  Rs_sim  same_order  agree
pair                                                 
Ar / N2           47  4.35    3.35        0.62   1.00
C2H4 / C2H6       91  3.52    3.17        0.90   1.00
C3H6 / C3H8       93  1.21    1.19        0.54   0.77
1-C4H8 / n-C4H10  94  1.15    1.22        0.86   0.73
```

## October (split 3), bypass mode, held out: 19 runs

```
                   n  apex_mean  apex_max   width  vs_ethane
channel compound                                            
FID1B   1-C4H8     5     0.1026    0.1048 -0.1576     0.2332
        C2H4      13    -0.0244    0.0353  0.0716    -0.0335
        C2H6      13    -0.0187    0.0238  0.0489     0.0000
        C3H6      13    -0.0092    0.0616 -0.1052     0.2517
        C3H8      13    -0.0095    0.0544 -0.1228     0.1130
        CH4       13    -0.0031    0.0083  0.0574    -0.0887
        n-C4H10    5     0.0851    0.0854  0.6549     1.1224
TCD2C   CH4       13    -0.0034    0.0086  0.1237     0.2491
        CO        19    -0.0136    0.0330 -0.3122    -0.3365
        CO2       13    -0.0067    0.0118 -0.0993    -0.0049
        He        19     0.0110    0.0375  0.0402     1.2394
        N2        12    -0.0193    0.0346 -0.4766     0.2030
```

## October, bypass mode, training runs: 77 runs

```
                   n  apex_mean  apex_max   width  vs_ethane
channel compound                                            
FID1B   1-C4H8     7     0.0754    0.1114 -0.0748     0.2324
        C2H4      63    -0.0141    0.0597  0.0597    -0.0126
        C2H6      63    -0.0010    0.1506 -0.0107     0.0000
        C3H6      44     0.0294    0.0534 -0.0469     0.1912
        C3H8      44     0.0191    0.0380 -0.0554     0.1053
        CH4       63    -0.0027    0.0655 -0.0116    -0.1356
        n-C4H10    7     0.0470    0.0914 -0.0143     0.0691
TCD2C   CH4       63    -0.0029    0.0665  0.0307     0.0205
        CO        77    -0.0165    0.0630 -0.0306    -0.3431
        CO2       63    -0.0039    0.0683 -0.0987    -0.2584
        He        74     0.0082    0.0277 -0.0306    -0.1070
        N2        62    -0.0196    0.0525 -0.4923     0.5706
```

## October, molsieve mode, held out: 2 runs

```
                   n  apex_mean  apex_rms  apex_max   width
compound path                                              
Ar       molsieve  2    -0.0200    0.0448    0.0601  0.0797
CH4      molsieve  2    -0.0297    0.0368    0.0514 -0.2149
CO       molsieve  2     0.0080    0.0081    0.0097  0.0547
CO2      bypass    2     0.0185    0.0241    0.0340 -0.1098
He       molsieve  1    -0.1270    0.1270    0.1270 -0.2864
N2       molsieve  2    -0.0057    0.0305    0.0357  0.3301
```

## October, molsieve mode, training runs: 16 runs

```
                    n  apex_mean  apex_rms  apex_max   width
compound path                                               
Ar       molsieve  16    -0.0252    0.0751    0.1228 -0.1971
CH4      molsieve  15    -0.0437    0.0678    0.1429 -0.0663
CO       molsieve  16     0.0782    0.1220    0.2693  0.0150
CO2      bypass    14    -0.0211    0.0495    0.1187 -0.0257
He       molsieve  10    -0.1082    0.1213    0.1467 -0.3740
N2       molsieve  16    -0.0135    0.0725    0.1619  0.1943
```

Each held-out molsieve-mode peak:

```
                    method compound     path  apex  apex_sim  error
AG_MC_B4_50_120_r15_aux100       Ar molsieve 2.308     2.248 -0.060
AG_MC_B4_50_120_r15_aux100       N2 molsieve 2.425     2.389 -0.036
AG_MC_B4_50_120_r15_aux100       CO molsieve 3.092     3.101  0.010
AG_MC_B4_50_120_r15_aux100      CH4 molsieve 3.004     2.953 -0.051
AG_MC_B4_50_120_r15_aux100      CO2   bypass 2.764     2.767  0.003
AG_MC_B4_50_120_r15_aux100       He molsieve 1.917     1.790 -0.127
AG_MC_B4_65_120_r10_aux120       Ar molsieve 2.142     2.162  0.020
AG_MC_B4_65_120_r10_aux120       N2 molsieve 2.202     2.226  0.024
AG_MC_B4_65_120_r10_aux120       CO molsieve 2.577     2.583  0.006
AG_MC_B4_65_120_r10_aux120      CH4 molsieve 2.581     2.573 -0.008
AG_MC_B4_65_120_r10_aux120      CO2   bypass 2.484     2.518  0.034
```
