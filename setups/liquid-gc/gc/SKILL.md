---
name: gc-instrument
description: The GC you work on (liquid-injection GC, Agilent 7890A with autosampler, one Rtx-WAX column, Polyarc and FID). Its sample path, column and detector, and what each method parameter does on it. Read it before you plan a campaign or a phase, create a method, or interpret a chromatogram, and again after a compaction.
---

# Liquid GC: the GC you work on

Facts about this instrument, from the operator's schematic
(`references/schematic.png`) and the template method's configuration.
Anything listed under "Unconfirmed" has not been checked; anything not
written here, ask; do not infer it. The path, part by part, is in
`references/plumbing.md`.

## Channels and detectors

- One channel, one signal: **Rtx-WAX → Polyarc → FID**. Signal `FID1A`
  ("FID1 A, Front Signal").
- The **Polyarc** sits between the column and the FID (it occupies the GC's
  back detector position; it has no signal of its own). It converts the
  organic compounds leaving the column into methane before the flame. The
  FID response is then proportional to the number of carbon atoms in a
  compound, largely independent of its structure: peak areas of different
  compounds can be compared per carbon atom, without a calibration per
  compound. Do not name a compound from its peak area unless your operator
  says so: concentrations are only approximate (operator, 2026-10-10).
- The FID does not see water, N₂, O₂ or H₂: a water sample gives **no
  solvent peak**. Large early peaks come from the wash solvents (wash A is
  acetone) or the system. A blank (a water vial, the same method) shows
  them.
- **Carrier gas is H₂.**

## Columns

| Column | Dimensions | Role |
|---|---|---|
| Rtx-WAX | 30 m × 0.32 mm × 0.25 µm | the only analytical column: front inlet → Polyarc → FID |

- **Maximum temperature 250 °C** (the operator's schematic). The GC's oven
  limit is also 250 °C.
- A polar (polyethylene glycol) phase: polar compounds (alcohols, acids,
  water) are retained longer than on a non-polar column of the same size.
- On wax phases compounds do not elute in boiling-point or carbon-number
  order: a secondary alcohol elutes near the primary alcohol one carbon
  shorter (2-propanol near ethanol, 2-butanol before 1-propanol). From
  application notes, not yet checked on this column: identify peaks with
  standards, and check a criterion about groups against this order.
- A second column (CP Volamin) is configured on the back inlet, which is
  switched off and not connected to a detector: **out of scope**.

## Sample path

Liquid sample in a vial → autosampler syringe (10 µL) → **front inlet**
(split/splitless, split mode, 230 °C in the template, split 20:1) → Rtx-WAX →
Polyarc → FID.

- The template injects **1 µL**. `method create` can change it
  (`injection_volume`, 0.1 to 2 µL in steps of 0.1 µL); see "Method
  parameters" below.
- **Which vial is injected is not part of the method:** each injection in a
  plan config names its `vial` (`tools/plans.md`). Ask your operator which
  vial holds what (sample, standards, a blank).
- Each injection draws far more than its volume: 3 sample washes and 6 sample
  pumps before it (`references/plumbing.md`). **Plan on at most 31 injections
  per sample vial** (operator, 2026-10-12): vial 102 gave 35 good injections in
  `first_test` and the 36th came up empty; 31 is that less 10 %. Count the
  injections per vial, and ask your operator for a fresh one before the
  limit.
- One injection of the template takes **40 min** of oven program, plus the
  autosampler's washes before it.

## Method parameters on this GC

| Parameter (`method create`) | What it does here |
|---|---|
| `oven` | The one column's temperature program. Maximum 250 °C. The run time is the oven program's length. |
| `column_flows`, **column 1** | Carrier (H₂) flow through the Rtx-WAX, in mL/min. This is the setpoint: the inlet pressure follows from it. Constant on `testmethod_ex_situ_GC`. **Ramps need the ramped-flow template, `testmethod_ex_situ_GC_rampflow`**: the same method with column 1 in ramped flow and at least one ramp (a ramped template cannot go back to no ramps: use the constant one for that). Ramps up to 5 mL/min/min, never above 5 mL/min. If `method list` does not show it, ask your operator. |
| `inlet_split_ratios`, **inlet 1** | Front inlet split ratio. A higher split puts less sample on the column and vents more H₂: the GC server checks the inlet's total flow, `(split + 1) × column flow`, and refuses what does not fit, naming the range. |
| `inlet_pressures` | Refused on this GC: inlet 1's pressure is derived from the column flow; inlet 2 is off. Change the column flow instead. |
| `injection_volume` | The volume the autosampler injects, in µL: 0.1 to 2, steps of 0.1 (the GC server's limits). At the same split ratio, twice the volume puts twice the sample on the column: peak areas grow about in proportion, and large peaks can broaden or overload the column. |
| `valve_events`, `gas_sampling_valve` | Refused: this GC injects with the autosampler, it has no run-time valves. |
| Inlet temperature, detector and Polyarc settings | Not editable by `method create`. |

## Couplings and risks

- **Flow and split together.** A higher column flow raises the total inlet
  flow at the same split ratio; the GC server refuses a combination above the
  inlet's limit. Raising the flow can therefore require lowering the split.
- **Column flow and retention.** A higher flow shortens retention times and
  changes resolution. A flow ramp during the run does the same to the peaks
  that elute after it; the split check uses the program's highest flow.
- **Volume and split together.** Volume and split ratio both set how much
  sample reaches the column: 2 µL at split 40 puts about as much on the
  column as 1 µL at split 20. Water expands more than any other common
  solvent when it vaporises in the inlet: a larger volume risks more vapour
  than the liner holds (backflash), which can show up as ghost peaks or poor
  repeatability in later runs. The 2 µL limit is set for that; prefer a
  lower split ratio when you need more sample on the column.
- **Never exceed 250 °C** on the column; the GC server refuses it.
- Every edited method also keeps the template's inlet temperature, detector
  and Polyarc settings: they cannot drift between your methods.

## Unconfirmed

Do not rely on these; ask your operator if they matter.

- That the Polyarc is in operation for your campaign, and the gas flows and
  temperature it runs at. The template keeps an auxiliary heater at 400 °C
  and the FID's H₂ fuel at only 5 mL/min, which fits a Polyarc supplying H₂
  upstream, but what each setting does here is not confirmed.
- The highest column flow the Polyarc accepts: the GC server's limit is 5
  mL/min, not a Polyarc specification.
- How many injections the wash solvents allow.
