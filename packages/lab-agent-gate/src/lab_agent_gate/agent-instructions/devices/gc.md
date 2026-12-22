# gc — your setup's GC

What this GC is (plumbing, columns, detectors, what each method parameter
does on it) is the `gc-instrument` skill. This page is how runs use it.

- **Methods.** Every method a run names must already exist on the GC server
  (`lab-agent-gate method list`); a missing one refuses the run before
  anything moves (`no_such_method`). A method the server lists but cannot
  read cannot be used either (`method_unreadable`; `method show NAME` tells
  you). Make methods first: `tools/methods.md`.
- **Limits** (oven, pressure, valve times) are the GC server's, applied when
  a method is created; only a human changes them. Needing wider ones is a
  blocking question (`ask_operator`).
- **Vials.** On a GC with an autosampler every injection names its `vial`
  (in `injections`, per entry), one
  of the vials the GC server allows; the skill says which. Without one the
  run is refused (`vial_required`); a vial it does not allow too
  (`no_such_vial`). On a GC without an autosampler (gas-sampling valve) a
  vial is refused (`no_autosampler`).
- **The kill switch** ends a run between injections; a GC run already going
  finishes on the instrument.
