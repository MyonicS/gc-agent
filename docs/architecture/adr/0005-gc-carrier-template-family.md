# ADR-0005: Carrier editing: one template per control mode, edits within the mode only

Accepted 2026-07-21. Extends ADR-0003 from the oven to the carrier.

## Decision

1. **A small family of validated templates, one per carrier control mode:**
   constant flow, ramped flow, constant pressure, ramped pressure. Every
   method that edits the carrier is made from one of them, by ADR-0003's
   byte-level edit.
2. **Edits stay within the template's mode.** The editor never changes a
   channel's control mode. A flow program is edited only on a column whose
   mode is `CONSTANT_FLOW` or `RAMPED_FLOW`, a pressure program only on a
   pressure-mode template. Another mode means another template.
3. **The derived values are left as they are.** Editing a setpoint leaves
   the values the instrument derives from it (the inlet's `TotalFlow`, the
   displayed inlet pressure or column flow) stale in the file. That is
   correct: the GUI doesn't store them either; it computes them when the
   method is loaded (settled 2026-07-21, `method_formats.md`, "Derived
   siblings").

## Why

- **The mode decides where the active program lives.** It is set at
  `Column/Setpoints/@Mode`; the column flow program is in
  `Column/Setpoints/Flow`, the column head pressure in
  `Inlet/Setpoints/Pressure` (there is no column pressure element).
- **The two sides are coupled.** Changing the mode would mean writing the
  other side's program, which the GUI computes from a flow-pressure model we
  can't reproduce byte for byte. Within a mode, an edit stays a minimal byte
  edit.
- **Stale derived values are safe,** shown both ways: GUI-saved single edits
  byte-compared with their templates change only the edited program, and a
  method made with an XML-only edit read back correctly on the instrument.

## Costs

- Four templates to curate and validate instead of one, to cover all four
  ways of controlling the carrier.
- The way the carrier is controlled is fixed when the template is chosen; a
  method can't switch from flow to pressure control.

## Not chosen

- **Switching the mode in the editor:** it would have to compute the other
  side's program, the physics we keep out of our code. If it is ever
  needed, it is a project of its own.
