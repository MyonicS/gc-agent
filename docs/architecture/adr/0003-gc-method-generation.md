# ADR-0003: GC methods are made by editing a template file, within limits from a file

Accepted 2026-07-16.

## Decision

1. **A new method is always a copy of an existing one, with a few values
   changed.** The GC server (`gc-automation`) treats the source method as an
   opaque template. It rewrites only the attributes of the parameters being
   edited, by exact string replacement, and keeps every other byte. No
   ChemStation register editing, no re-serialised XML, no method model built
   from scratch.
2. **`GCMethod` is a facade, not a data model** (`gc_automation.methods`):
   load, typed accessors (the oven program, inlet pressures, flows, split
   ratios, valve events, the gas-sampling valve, AUX pressures, inlet
   temperatures), then `save_as(dst, limits)`. A new editable parameter is a
   new accessor; the byte-preserving mechanics stay in one place.
3. **Hard limits, from a file, checked in the library.** `save_as` requires a
   `MethodLimits` and checks the whole method before any file is written,
   on every path, HTTP or direct. The limits come from a JSON file
   (`GC_LIMITS_FILE`; for a setup, `setups/<setup>/limits.json`), which the
   server reads again at every `POST /methods` and `GET /limits`. No API
   call can change it; a file that doesn't load refuses every method.
4. **Create-only.** A generated method never overwrites an existing one.
   "Changing" a method means creating a new one from it. Methods the agent
   creates get the prefix `AG_` (`lab-agent-gate`).
5. **Both of Agilent's formats**, `.amx` (OpenLab) and `.M` (ChemStation),
   chosen by suffix; the output has the source's format. The routes,
   `GET /limits`, `GET /methods`, `GET /methods/{name}/parameters` and
   `POST /methods`, are file work on the method library only, independent
   of the link to ChemStation, so they work while a run is going.

## Why

- **The method file can be checked before the instrument ever loads it.**
  Editing registers in a running ChemStation has no such check and can leave
  the instrument half edited.
- **Minimal edits make "everything else unchanged" true by construction.** A
  writer that re-emits the whole document has to reproduce the declaration,
  CRLF line ends, attribute order, the spacing of self-closing tags and two
  encodings, across two formats. One slip gives a method the instrument may
  silently distrust.
- **Validated on the instrument software.** A format-analysis session
  reverse-engineered both formats and showed that a minimal byte-level edit
  of the method XML (for `.amx`, plus a recomputed
  `MethodRuntimeInSeconds` and fresh SHA-1 `.chk` parts) gives methods the
  software accepts. The fixtures are in
  `packages/gc-automation/tests/method_files/`, the formats in
  `method_formats.md`.
- **Limits in a file**, because limits in the request or in code could be
  weakened by any client, and constants in code need a redeploy to tune. A
  file is reviewed and versioned with the setup.
- **Create-only** is the simplest rule that protects hand-validated
  templates.

## Costs

- Safety moves from "the capability doesn't exist" to "the capability is
  limited by a file". The packaged default limits are pinned to the values
  of the validated methods; widening a bound is a deliberate edit of the
  setup's limits file.
- Each new editable parameter needs its own validated fixture pair before it
  can be trusted on the instrument.
- Methods pile up in the library, one per created method; cleaning up is not
  automated.
- The instrument's stored runtime can differ from the documented formula in
  the last bit of a float (.NET and IEEE evaluate in a different order). So
  the editor rewrites `MethodRuntimeInSeconds` only when the program really
  changes it; that is what keeps an unchanged round trip byte-identical.
- The tests require byte-identical regeneration of instrument-validated
  fixtures, so a formatting or encoding slip (the UTF-16 `.M` trap) fails
  them. That is the point, but it makes every editor change slower to get
  right.

## Not chosen

- **Editing registers through ChemStation macros:** no check before the
  method is used, and a half-edited instrument when something fails.
- **A full method model, serialised back to XML:** see "Why".
- **Limits in the request or in code:** see "Why".
- **Overwriting with a flag:** create-only is simpler, and nothing has
  needed overwriting so far.
