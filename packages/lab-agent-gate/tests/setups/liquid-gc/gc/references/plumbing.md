# Liquid GC: the path, part by part

From the operator's schematic (`schematic.png`, 2026-10-06) and the
template method `testmethod_ex_situ_GC.M` (its ChemStation configuration).
There are no valves on this GC.

| Part | What | From the template |
|---|---|---|
| Sample injector | Agilent 7693 front injector (G4513A), 16 sample positions on the turret (101–116 in ChemStation) plus wash A = acetone, B = water and waste W; no tray; 10 µL syringe | washes: 3 × solvent A, 3 × solvent B, 3 × sample before; 3 × A and B after; 6 sample pumps |
| Front inlet (inlet 1) | split/splitless (`SS_150`), H₂ | 230 °C, split 20:1, septum purge off, gas saver 40 mL/min after 3 min |
| Column (column 1) | Rtx-WAX, 30 m × 0.32 mm; Tmax 250 °C | constant flow 3.74 mL/min |
| Polyarc | in the back detector position, between column and FID | auxiliary heater 2 at 400 °C (role unconfirmed) |
| FID (front) | signal `FID1A` | 300 °C; H₂ fuel 5 mL/min, air 350 mL/min, N₂ makeup 10 mL/min |

Not in the path: the back inlet (inlet 2, off) with a CP Volamin 60 m column
that ends at no detector.

The oven limit configured on the GC is 250 °C, the same as the column's.
