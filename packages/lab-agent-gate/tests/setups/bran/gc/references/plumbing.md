# Bran: plumbing, port by port

Traced from the vendor's valve sheet (every valve drawn OFF) and confirmed by
the operator 2026-09-29. The sheet is redrawn in `schematic.png` (source
`schematic.svg`), without the Polyarc. Valve numbers are the method's
valve positions (`valve_events` `position`; the gas-sampling valve is V1).

## Pressure sources

| Source | Feeds |
|---|---|
| Front inlet EPC | V1 → the front inlet VI (142): carrier of the Col1 → Plot-Q channel. This is **inlet 1** in `method show`. |
| Back inlet EPC | V2 → the back inlet CAP (112): carrier of the RTX-WAX channel. **Inlet 2.** |
| Back AUX 1 | V1: backflush of Col1 to vent. |
| Back AUX 3 | V3 port 3: bypass line when V3 is OFF, molsieve when V3 is ON. |
| Back AUX 2, Front AUX | Not connected. |

## V1: 10-port gas-sampling valve, 0.25 mL loop, pre-column Col1

- **LOAD (OFF):** the sample stream fills the loop and leaves at SAMPLE OUT.
  Col1 is flushed backwards to Vent; the front inlet keeps carrier on the
  analytical columns.
- **INJECT (ON):** carrier sweeps the loop through Col1, forwards, into the
  VI and on to Plot-Q.
- `gas_sampling_valve`: `load_time` is the time in LOAD before the
  injection, `inject_time` the time in INJECT before it returns to LOAD, which
  starts the backflush. Reference method: 0.2 and 9 min.
- Which carrier (front inlet or AUX 1) flows through which V1 ports in each
  position is read from the drawing, not confirmed.

## V3: 6-port valve, molsieve in or out, needle-valve restrictor

Ports (OFF pairs 5–4, 3–2, 1–6; ON pairs 5–6, 4–3, 2–1):
5 ← Plot-Q outlet, 4 → molsieve inlet, 3 ← AUX 3, 2 → bypass line to the TCD,
6 and 1 joined outside the valve through a needle valve.

- **OFF:** Plot-Q → molsieve → TCD. AUX 3 → bypass line → TCD.
- **ON:** Plot-Q → needle valve → bypass line → TCD (the needle valve matches
  the molsieve's resistance, so Plot-Q's flow does not jump). AUX 3 →
  molsieve → TCD: what is on the molsieve keeps eluting.
- The molsieve outlet, the bypass line and the RTX-WAX outlet join before the
  TCD.

## V2: 6-port gas-sampling valve, 0.25 mL loop (RTX-WAX channel)

- **OFF:** sample in at port 1 through the loop, on to V1. Back inlet carrier
  5 → 4 → CAP.
- **ON:** back inlet carrier sweeps the loop into the CAP → Col4 RTX-WAX.
- Out of scope for now.

## Detectors

TCD (221, the third detector) → FID (210). The vendor's valve sheet shows a
Polyarc (CAT) between them; none is installed (operator, 2026-11-25): the FID
sees hydrocarbons only. Both columns
configured in ChemStation end at the third detector.
