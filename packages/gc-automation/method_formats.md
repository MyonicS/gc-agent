# GC Method Files — Agilent .amx / .M formats

Reverse-engineered documentation of the two Agilent GC method file formats
(ADR-0003).
Old software (ChemStation-era RapidControl) uses `.M` directories; new Agilent
OpenLab software uses `.amx` packages. The editing implementation lives in
`src/gc_automation/methods/` (`amx.py` is the repack tool described below;
fixtures in `tests/method_files/`).

## Commands

```sh
uv run python -m gc_automation.methods.amx unpack METHOD.amx OUTDIR   # extract package
uv run python -m gc_automation.methods.amx pack   SRCDIR METHOD.amx   # rebuild (recomputes all .chk)
uv run python -m gc_automation.methods.amx verify METHOD.amx          # check hashes + layout
```

Workflow to edit a method: unpack → edit part files (plain XML) → pack.
`pack()` recomputes every `.chk`, so never edit those by hand.

## .amx format (reverse-engineered, verified against TESTMETHOD_working.amx)

`.amx` = zip in **OPC layout** (.NET `System.IO.Packaging`), like docx/nupkg.

| Entry | Content | .chk? |
|---|---|---|
| `DeviceMethodSettings/GC7890%25231` | **the actual method**: UTF-8 XML `<GCContextualMethod>` — same schema as old `.M` `Agilent/GC78901.RapidControl.MethodXML.xml` (which is UTF-16) | yes |
| `MethodProperties/MethodProperties` | technique + `MethodRuntimeInSeconds` — **must be updated when oven program changes**: runtime_s = (init hold + Σ (ΔT/rate + hold)) × 60 | yes |
| `SchemaVersion/SchemaVersion` | `<Version>2.3</Version>` | yes |
| `Agilent/ApprovalState` | UTF-16 XML, state + salt GUID; leave untouched | yes |
| `Agilent/MethodType` | UTF-16LE string `AcquisitionMethod`, no XML decl | no |
| `Agilent/ReportableInformation` | ACAML `<MethodConfiguration>` (report metadata) | no |
| `Agilent/AuditTrail`, `AuditTrailSettings` | empty | no |
| `package/.../<guid>.psmdcp`, `_rels/.rels`, `[Content_Types].xml` | OPC identity ("identification part") + content types | no |

Key facts:

- **Integrity**: each `X.chk` = raw 20-byte **SHA-1 of part `X`'s bytes**. No
  HMAC/signature/secret — recompute after any edit and the package is valid.
- **Entry names are verbatim OPC-escaped**: `GC7890%25231` = `GC7890#1`
  double-escaped (`#`→`%23`, then `%`→`%25`). Never re-encode.
- **Compression**: `.chk`, `.psmdcp`, `.rels`, `[Content_Types].xml` stored;
  all other parts deflated. Entry order mirrored from original (see `_ORDER`
  in `methods/amx.py`).
- Original packages carry 28-byte OPC padding extra fields between entries;
  `methods/amx.py` omits them (optional per OPC spec). If OpenLab ever rejects a
  repack over this, fall back to byte-surgery: copy original archive and
  splice only the edited entries.
- `.psmdcp` holds method identity (`dc:identifier` GUID, title, revision).
  Repacks currently keep the old GUID; regenerate it if OpenLab dedupes
  methods by identifier.

## Why naive re-zip fails

"package does not contain identification part" = OPC reader can't find root
metadata. Windows Explorer zips the selected folder *as* a top-level entry
(`TESTMETHOD_extracted/[Content_Types].xml` instead of `[Content_Types].xml`)
and adds directory entries. Parts must sit at archive root; `pack()` enforces
this and writes no directory entries.

## tests/method_files/

Instrument-validated fixtures; `tests/test_method_editor.py` requires
byte-identical regeneration of the edited ones from the working ones.

**Anonymized (2026-11-13).** The instruments' serial numbers, LAN addresses
and a person's name were replaced in every fixture, in the same way in each
working/edited pair: serials `CN0000000<n>`, addresses `192.0.2.x` and
`198.51.100.x` (reserved for documentation), the name `Liquid`. Same length
wherever a file is binary. The `.amx` files were repacked with
`gc_automation.methods.amx pack`, so their `.chk` are recomputed. The
methods are otherwise as the instruments wrote them.

- `TESTMETHOD_working.amx` — known-good reference from the instrument.
- `TESTMETHOD_edited.amx` — generated + accepted by OpenLab: oven ramp `Next`
  165→170 °C, `MethodRuntimeInSeconds` 229.714…→238.285…, `.chk` recomputed.
- `old_method_format.M/` — old-format method dir for schema reference.
- `old_method_format_edited.M/` — generated + accepted: oven ramp `Rate`
  15→10 °C/min in `Agilent/GC78901.RapidControl.MethodXML.xml` (UTF-16 —
  always byte-edit or read/write with `encoding='utf-16'`, never re-save as
  UTF-8). No checksums in the `.M` format; a plain copy+edit is valid.

One float subtlety found during implementation: the instrument's own stored
`MethodRuntimeInSeconds` (`229.71428571428569`) differs in the last ulp from
what the documented formula gives in Python (`229.7142857142857`) — .NET vs
IEEE evaluation order. The editor therefore rewrites the runtime element only
when the oven program actually changes it, so an unchanged method round-trips
byte-identically.

## Which of flow/pressure is the setpoint (carrier gas)

Every method stores *both* a `<Flow>` program on each of the six `<Column>`
entries and a `<Pressure>` program on each `<Inlet>` (all sharing the oven
`<Temperature>` schema: `InitialValue`/`InitialHoldTime`/`PostRunValue` +
`<Ramp Rate Next HoldTime>` children). Only one of the pair is the operator's
setpoint; the software recomputes the other. Evidence from the fixtures:

- `TESTMETHOD_working.amx` (flow-controlled): columns 1–2 have modes
  `CONSTANT_FLOW`/`RAMPED_FLOW` with clean user values (`3.8`-ish, `3`, ramps
  `Rate=20 Next=15/17`), while the inlet `<Pressure>` elements hold derived
  floats (`828372.04904780351`) and no ramps.
- `old_method_format.M` (pressure-controlled): the inlets carry clean ramped
  `<Pressure>` programs (`1500000 → 2500000` = 1.5 → 2.5 bar,
  `Rate=1000000` = 1 bar/min), while the
  column `<Flow>` values are derived (`7.0203715010431766`).
- **Anomaly**: `.M` column 2 claims `CONSTANT_FLOW` yet holds a derived value
  (`30.401421244369843`) while its inlet has the real ramped pressure program
  — the column-mode flag alone is not fully reliable on old methods.

Rule used by the editor: the settable program follows the column's
`Setpoints Mode` (`*_FLOW` → column `<Flow>`; `*_PRESSURE` → connected
inlet's `<Pressure>`); flow edits are gated on a `*_FLOW` mode. Pressure
edits are refused only in the clear case (since 2026-10-06): the
inlet's configured column (`InletConnection` in the hardware configuration)
is in a `*_FLOW` mode **and** the template's `<Pressure>` is a constant
(self-closing): a derived value, as in the `.amx` fixture and the
liquid-injection template. A ramped pressure under a flow-mode column stays
editable because of the anomaly. Any program whose `State` is not `ON` is
not editable.

**Derived siblings — settled (2026-07-21).** Editing a setpoint leaves its
derived siblings (inlet `TotalFlow`, the displayed inlet pressure / column
flow) stale in the file, and that is fine: the GUI does **not** persist them.
Saving a ramp edit from the method editor changes *only* the edited program's
`<Ramp>` attributes — nothing else in `MethodXML.xml`, and nothing in
`ConfigXML.xml` — even though the GUI visibly recomputes the sibling on
screen while you type. They are live-computed readouts. Confirmed both ways:
byte-diffing GUI-saved single-edit methods against their template, and by
loading a method we generated with an XML-only edit, which read back
correctly on the instrument. **The editor therefore never has to reproduce
Agilent's flow↔pressure model.** Fixtures: `tests/method_files/BASE_PRES.M`
+ `carrier_expected/`.

## Injection source and autosampler (`.M`)

`INJECTOR.MTH` is a small text file: `_InjectionSource$=GC Valve` (Bran,
gas-sampling valve) or `_InjectionSource$=GC Injector` (liquid autosampler,
`tests/method_files/LIQUID_ALS.M`). The editor reads it
(`GCMethod.injection_source`) and refuses gas-sampling-valve edits when it
names another source; the `<GasSamplingValve>` element exists in both kinds
of method. Where an `.amx` stores the source is not known.

Autosampler settings sit under `<method><Sampler><FrontInjector>`: washes
(`PreWashA`, `SampleWash`, ... with `Reps` and `Volume`), `SamplePumps`,
three `<Sample Volume=...>` lines and `<Injection>`. Wash volumes of `80`
with a 10 µL syringe can only be % of the syringe, so `Sample Volume="10"` is
most likely 1 µL. The syringe size is in the
hardware configuration: `<ALS><FrontInjector SyringeVolume="10">`.

**Checked on the liquid GC (2026-11-26):** the template saved in ChemStation
with 2 µL (`tests/method_files/LIQUID_2UL.M`) changes only the **first**
`<Sample>` line, `Volume="10"` → `"20"`; the other two stay at 10. The
editor does the same (`GCMethod.injection_volume`, in µL): µL = `Volume` /
100 × `SyringeVolume`, whole percents only, first line only, and its 2 µL
method has the same method XML as ChemStation's (a test). It refuses unless
`INJECTOR.MTH` names `GC Injector`, the front injector's `injmode` is
`NORMAL`, and every front `SyringeVolume` in the XML agrees. Still open:
whether `Volume` is % of the syringe or 0.1 µL; with the 10 µL syringe both
give the same numbers, so only another syringe size would tell them apart.

Ramped column flow, saved in ChemStation the same day
(`tests/method_files/LIQUID_RAMPFLOW.M`): `Setpoints Mode="RAMPED_FLOW"`,
and the self-closing `<Flow .../>` opens to hold one `<Ramp Rate Next
HoldTime>` line, nothing else in the method XML. The editor never makes
that change itself (ADR-0005); it edits ramps on such a template.

Every save in ChemStation also rewrites the heaters' `Power` readings in the
method XML (live values), and `MethodMetaData.xml` holds a CRC of the method
XML that the editor leaves stale; the instrument has run many methods made
that way. The vial
is not part of the method: it is chosen per run (`_ALSBOTTLE1`, `NEW_GC.md` §8).

Units in the XML: flow mL/min, pressure **bar × 1e6** — raw ÷ 1e6 = bar, i.e.
0.1 Pa units, *not* Pa (`689475.7` = 0.69 bar = 10 psi, Agilent's default
post-run pressure). Established from GUI-entered values: 2.3 bar → `2300000`
and a 0.1 bar/min ramp → `Rate="100000"`. **The editor converts where it reads
and writes these attributes; `GCMethod`, the limits and the GC server's API
are all in bar** (ADR-0010).
Times min. Valve actuations during the run are
`<PersistentRuntimeEvents RunTime="0.8" Type="RTE_VALVE" Position="3"
Value="0/1">` entries under `<GC>` (times in min). An event added in the GUI
is one more such line, same attributes, in time order with the others
(`BASE_PRES.M`'s third event vs `old_method_format.M`); the editor writes
added events the same way.

## Split ratio

One `<Operation>` element per inlet, under the inlet's `<Setpoints>`
(`Mode`, `SplitRatio`, a stored `TotalFlow`). The stored total flow obeys
`TotalFlow = (SplitRatio + 1) × column flow` (+ the septum purge, if on): a
value the GC derived at the initial pressure and oven, like the other
derived siblings. The editor rewrites only `SplitRatio`; the GC recalculates
the total flow on load (checked on both GCs, 2026-10-07).

**Why the usable split depends on pressure.** With a configured column, the
GC computes the column flow from the *configured* column at the current
pressure and oven temperature, then sets the inlet's total flow to
`(SR + 1) × F_col`:
- **Maximum:** the volatiles interface (Bran's front inlet) takes at most
  100 mL/min, the split/splitless inlet 1,250 mL/min for H₂ (Agilent 7890A
  Advanced User Guide). More pressure means more column flow, so the
  highest split falls as the pressure rises. Beyond it, the GC most likely
  caps the flow and the real split falls below the setpoint without an
  error.
- **Minimum:** Agilent recommends at least 20 mL/min total flow, and the
  real column train must take less than the total flow, or the inlet cannot
  hold its pressure. On Bran the configured front column does not match the
  real channel, so only a measurement gives the real minimum.

So `save_as` checks, for an inlet whose split, pressure or column flow was
edited, or whose column is pressure-controlled when the oven was,
`(SR+1) × F_col,max + purge ≤ inlet_total_flow_max` and `(SR+1) × F_col,min +
purge ≥ total_flow_min`, with `F_col` from the GC's own model
(`methods/flows.py`: Poiseuille over the configured column, H₂ viscosity ∝
T^0.68; it reproduces the stored flows within 2 %; other carriers are
refused). A refusal names the split range that passes. On Bran the total
flow also passes V1's loop and Col1 in INJECT, so the split changes what
`inject_time` cuts.
