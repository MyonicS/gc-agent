---
name: gc-instrument
description: The GC you work on ("Bran" setup, Agilent 7890 with valves, TCD and FID). Its plumbing, columns and detectors, and what each method parameter does on it. Read it before you plan a campaign or a phase, create a method, or interpret a chromatogram, and again after a compaction.
---

# Bran: the GC you work on

Facts about this instrument, confirmed by the operator unless listed under
"Unconfirmed". The port-by-port plumbing is in `references/plumbing.md`; the
valve schematic, redrawn from the vendor's sheet, is `references/schematic.png`
(the text here wins where they seem to differ). Anything not written here,
ask; do not infer it.

## Channels and detectors

- One detector chain, in series: **TCD → FID**. Every column ends at the
  TCD. The vendor's valve sheet showed a Polyarc ("CAT") between them;
  **no Polyarc is installed** (operator, 2026-11-25; the schematic leaves it
  out): nothing is converted to CH₄. **CO and CO₂ are seen on the TCD only**; the FID sees
  hydrocarbons only.
- Signals: `TCD2C` (TCD) and `FID1B` (FID).
- **Carrier gas is H₂** (both inlets). H₂ in the sample gives no usable TCD
  signal: this GC cannot quantify H₂.
- The FID does not see O₂, N₂ or water; the TCD sees everything but H₂.

## Columns

| Column | Part | Dimensions | Role |
|---|---|---|---|
| Col1 | pre-column | — | on V1; holds back heavy compounds (see `inject_time`) |
| Col2 HP-PLOT Q | Agilent 19091P-Q04 | 30 m × 0.32 mm × 20 µm | CO₂, C2+, water; light gases pass it nearly unseparated |
| Col3 CP-Molsieve 5Å | Agilent CP7537 | 10 m × 0.53 mm × 50 µm | O₂, N₂, CH₄, CO |
| Col4 RTX-WAX | — | — | back inlet channel: **out of scope** |

All columns share the one oven.

## Sample path

IN SAMPLE → V2's loop → V1's loop → SAMPLE OUT. Both loops fill from the same
stream; each valve injects its own loop. The gas lines you can set on that
stream, and their limits: `lab-agent-gate devices`.

The channel you work on: **V1** injects its loop through Col1 into the front
inlet (VI), then Col2 Plot-Q, then **V3** sends Plot-Q's outflow either
through Col3 Molsieve or around it, to the TCD.

## Method parameters on this GC

| Parameter (`method create`) | What it does here |
|---|---|
| `inlet_pressures` / `inlet_pressure_initial`, **inlet 1** | Front inlet (VI): head pressure of Col1 → Plot-Q, and of the molsieve while V3 is off. Column 1 is pressure-controlled: edit the pressure, not the flow. |
| `inlet_split_ratios`, **inlet 1** | Front inlet (VI) split ratio. The VI delivers at most 100 mL/min, so a higher inlet 1 pressure allows a lower split ratio; the GC server refuses what does not fit and names the range. The configured column does not match the real columns (see Unconfirmed), so this is the GC's setpoint, not the real split. The server's limits are safety limits only: Agilent recommends at least 20 mL/min total flow for stable control (the server allows down to 3), and splits below 4 or above 5 have not been tried on Bran. |
| inlet 2 | Back inlet (CAP) → RTX-WAX. Out of scope: do not change it without your operator. |
| `gas_sampling_valve.inject_time` | How long V1 stays in INJECT. When it returns to LOAD, Col1 is flushed backwards to vent. Short: heavy compounds are vented instead of reaching Plot-Q. Too short: late light compounds are vented too. The gates move with pressure and oven. The reference method uses 9 min. The data ends with the oven program whatever `inject_time` is, but the GC is ready for the next run only once V1 is back in LOAD: an `inject_time` that outlasts the oven program and its cooling (about 3.5 min after the reference method) delays the next run. |
| `valve_events`, position 3 | V3, the molsieve valve. ON: Plot-Q bypasses the molsieve (through a restrictor), and AUX 3 sweeps the molsieve to the TCD. OFF: Plot-Q feeds the molsieve. The reference method starts ON, switches OFF at 0.8 min and ON at 1.5 min: the window in which the light gases go onto the molsieve. |
| `oven` | Every column at once. |
| `aux_pressures` / `aux_pressure_initial`, **AUX 3** (0.8 bar in the reference method) | The pressure that sweeps the molsieve to the TCD while V3 is ON; it also adds H₂ through the TCD into the FID's flame. The GC server allows 0.5-1.5 bar. |
| AUX 1 (1.5 bar, V1 backflush) | Not editable by `method create`. |

## Couplings and risks

- **CO₂ and water must never reach the molsieve.** They stick to it; retention
  drifts and a bake-out follows, overnight and by hand (`INCIDENTS.md`). V3
  must be back ON before CO₂ leaves Plot-Q; the GC server's window rule
  checks every method you create (below, "The molsieve").
- **Inlet 1 pressure moves the V3 window.** A higher pressure makes the light
  gases, and CO₂, leave Plot-Q earlier. If you change inlet 1 without moving
  the V3 events, light gases can miss the molsieve or CO₂ can reach it.
- Changing `inject_time` changes which compounds reach the columns at all:
  compare peak sets, not only retention times. A peak where a vented
  compound would be is a bump on the baseline, not that compound.
- **Other changes can make `inject_time` too short.** A lower inlet 1
  pressure or a cooler oven slows the compounds through Col1; one still in
  Col1 when the backflush starts is vented, and its peak is lost.
- **Column bleed at the hot end.** Late peaks sit on a rising baseline above
  ~170 °C. It can hide a peak's edges, so an Rs there may be only a bound
  (`gc-scoring`, "Resolution from measured peaks"), which makes the scoring
  less reliable.
- **Caps from the GC server:** the oven program at most 25 min, and the
  inlet pressure program's hold at most 25 min. Only your operator can
  change them.

## The molsieve: Bran's facts for `strategy-valves`

**The names.** The first column is Plot-Q (after Col1), the switched column
the molsieve, the valve V3: OFF puts the molsieve in the path (the window),
ON sends Plot-Q's outflow through the needle valve (the bypass). The
guarded compound is **CO₂**; water and anything heavier must never reach the
molsieve either. The switched column's own pressure is AUX 3.

**What goes where.** On Plot-Q the order is: the light gases (Ar, O₂, N₂, CO)
as one band, CH₄, CO₂, then the C₂-C₄. The light band and CH₄ leave Plot-Q
too close together to cut between them, so one window takes everything
before CO₂:

| Target | Path | Measured on |
|---|---|---|
| Ar, O₂, N₂, CO | molsieve | TCD |
| CH₄ | molsieve | FID (and TCD) |
| CO₂ | bypass | TCD |
| C₂-C₄ | bypass | FID |

On the molsieve the order is Ar/O₂, N₂, CH₄, CO. CH₄ can come off the
molsieve among the C₂s on the FID: AUX 3 moves the molsieve peaks only (although very minor shifts can occur), inlet 1 after the window the bypass peaks only.

**The window rule** is the `molsieve` block in `lab-agent-gate method
limits` (valve 3, inlet 1, the signed split ratio, the margin, the flow
gain, the signed rows). Every method you create must start with V3 ON; the
server refuses anything else.

**The blank** is a run in which V1 never injects, with the gas left on:
turning the gas off takes a long purge before the blank is clean. You can create a blank method by setting gas_sampling_valve.inject_time to 0.0

**Checks on every molsieve-mode run.** Compare it with its twin (the same
method in bypass mode) and with the model, once you have one:
- every molsieve target is there (within the model's tolerance of its
  prediction, once there is a model);
- CO₂ comes through the bypass, not earlier than in the twin;
- nothing for the molsieve is left in the bypass: no light-gas peak on the
  TCD where the light band leaves Plot-Q (the window opened late), no CH₄
  on the FID where it leaves Plot-Q or just after `t_close` (the window
  closed early).

A failure stops the run (`INCIDENTS.md`).

**What earlier runs showed** (twins in Bran's data, 2026-10-21):
- Switching the molsieve in can move the CO₂ peak slightly.
- The window can also hold CH₄ back past `t_close`: CH₄ that left Plot-Q
  just before `t_close` in bypass mode went mostly to the bypass in
  molsieve mode.
- From V3 to the detector takes under a second; the delay from the TCD to
  the FID is below the sampling step.
- The valve switches show as short spikes on the TCD at the switch times,
  and a small FID artefact can follow the switch back ON.
- Retention times can vary slightly with concentration.
- The carrier is H₂ and the TCD's outflow feeds the FID's flame: an inlet 1
  pressure change can shift FID response factors, not only retention times.

## Unconfirmed

Do not rely on these; ask your operator if they matter.

- V1's loop volume: the valve sheet says 0.25 mL, ChemStation's configuration
  1 mL.
- ChemStation's column configuration for the front inlet (60 m × 0.32 mm ×
  1 µm) does not match the real columns: any flow or velocity it computes for
  this channel is not real. The same goes for the split ratio's real value.
- The whole inlet 1 total flow, not only the column flow, may pass V1's loop
  and Col1 while V1 is in INJECT: a split ratio change would then also change
  what `inject_time` cuts.
