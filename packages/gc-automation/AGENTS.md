# GC ChemStation Python Automation — AGENTS.md

Trigger an Agilent **GC** method from Python and report where the run's data
landed, as one node in a Bluesky/ophyd/Tiled closed-loop catalysis lab.

> The HTTP API: `SERVER.md`. Bringing up another GC: `NEW_GC.md`. The method
> formats: `method_formats.md`.

**Original scope: no `.D` trace parsing.** The core bridge only needs to: (a)
load a pre-validated method by name, (b) start a run, (c) detect completion, (d)
hand back the data folder path. *Update:* server-side ChromStream `.D`→HDF5
parsing was since added behind the `server` extra to serve `GET /runs/{id}/result`;
the ophyd **device** still does no parsing.

---

## 1. Software identity — what we confirmed from local files

The brief's §0 "critical first action" was: is this **ChemStation Edition**
(macro/CP scripting, our whole plan) or **OpenLab CDS 2.x** (no macros, plan
dead)? Evidence from ChemStation's own macros and a Bran method (the
macros are Agilent's, so they are not in this repo; the method is
`tests/method_files/old_method_format.M`):

- **ChemStation Edition, Leonardo macro flavor.** Macro headers carry CVS
  paths like `/cag/DRIVERS/leodef/gc/...` (`gcinfo.mac`) and
  `/cag/DRIVERS/leo/gui/...` (`sguiinit.mac`). **`leo`/`leodef` = Leonardo**
  (GC/LC ChemStation), NOT Mustang (GC/MS). Macro syntax/registers follow
  Leonardo conventions. → §0 question (Leonardo vs Mustang) = **Leonardo**.
- **Macro language present** = standard `.mac` Command Processor macros
  (`Name`/`EndMacro`, `Local`, `Evaluate`, `CpStart`). Confirms Edition, not
  CDS 2.x. The "macro command line at the bottom" the user mentioned is the
  ChemStation CP command line — the same one used for `Print _AutoPath$`.
- **Instrument: Agilent 7890 GC** over LAN. Method's
  `RapidControl.InstrumentConfig.xml`: module `Agilent.GC.7890System.GC7890`,
  `Type=LAN_IP`, `Address=<the GC's LAN address>`. Method payload uses schema
  `.../Instrument/GC7890/2006/`. GC firmware `GCApplication="A.01.13"`.

**STILL UNCONFIRMED (needs on-instrument check, see Open Questions):** the
exact ChemStation *revision* string (e.g. `C.01.07`, `C.01.10`). Not present
in any local file — it lives in Help → About / `_Revision$`. Needed only to
double-check `MonitorFile`/CP-thread builtins exist; the macro corpus strongly
implies a modern Edition where they do.

### Confirmed on the instrument (2026-07-01)

- Help → About: **"Agilent OpenLAB CDS ChemStation Edition"** → the
  macro-capable line, NOT OpenLab CDS 2.x. `_Revision$` raised a *parse* error
  (macro engine is live; wrong register name) and `Print "hello world"` echoes
  → Command Processor confirmed. Framework label "2.3.54" + OpenLab Intelligent
  Reporting V5.0 — a modern ChemStation Edition. The "2.x" number is NOT the CP
  revision and does not imply CDS 2.x (brief §0 warned of exactly this).
- `_AutoPath$` = `C:\Program Files (x86)\Agilent Technologies\ChemStation\CORE`
  — **write-protected; needs admin to drop macro files** (done). No pre-existing
  `user.mac`.
- `_MethPath$` = `c:\cs_data\1\Methods` — method library for load-by-name.
- `_DATAPATHS$` = `C:\cs_data\1\Data\` **|** a second folder
  (pipe-separated, matching `chemstation_dirs()` split). Runs go to
  `C:\cs_data\1\Data`.
- `AcqStatus$` idle value = **`PRERUN`** — already in `AvailStatus`, so status
  mapping works for idle out of the box. Running-state strings still to be
  captured during the first live run.
- **Comm dir chosen:** `C:\cs_data\GC_bluesky` (writable, not Program Files).
  Baked into `GCTalk_Loop` in `macros/gc_talk.mac` and `scripts/smoke_test.py`.

---

## 2. Mechanism — file-based macro bridge (from `pychemstation`)

Adopt the `pychemstation` cmd/reply pattern (Hein Group; the macro itself is
the Cronin Group's AnalyticalLabware `hplctalk.mac`, CC BY-NC 4.0, so
`gc_talk.mac` is CC BY-NC 4.0, not MIT: `THIRD_PARTY_NOTICES.md`). Its files are
named below by their path in the pychemstation repository (not in this one).

**Protocol** (`tests/hplc_talk.mac`):
- A ChemStation-side macro polls a `cmd` file; Python writes
  `"<cmd_no> <command>"`; macro `Evaluate`s the command, writes `cmd_no ACK`,
  then results, then `cmd_no DONE` into a `reply` file. Python polls `reply`.
- The loop runs in its own Command Processor thread via
  `CpStart`/`CpRequest`/`CpTerminate` (so the ChemStation UI stays responsive).
- **Encoding gotcha:** ChemStation writes the reply file as **UTF-16**; Python
  reads `encoding="utf_16"`, writes cmd as `utf8`. Match this exactly.
- `cmd_no` monotonic counter dedupes; reply is only valid when its leading
  number matches the sent `cmd_no`.

**Note vs the brief:** the brief mentions a CP builtin `MonitorFile`. The
actual shipped macro *defines its own* `MonitorFile` macro doing manual file
polling — no exotic builtin required. Lower compatibility risk; reuse as-is.

### Generic CP commands that port to GC unchanged
From `pychemstation/utils/macro.py` `Command` enum —
these are CP-level, instrument-agnostic, and are the entire surface we need:

| Need | Macro |
|------|-------|
| Load method by name | `LoadMethod "<dir>", "<name>.M"` |
| Start a run | `RunMethod "<data_dir>",, "<experiment_name>"` |
| Stop | `StopMethod` |
| Acquisition status | `response$ = AcqStatus$` |
| Current data dir | `response$ = _DATAPath$` |
| Current data file | `response$ = _DATAFILE1$` |
| Data dirs list | `response$ = _DATAPATHS$` |
| Method dir/file | `_METHPATH$`, `_MethFile$` |

**Drop everything HPLC-specific:** `LampAll`, `PumpAll`, `ColumnAll`, DAD/pump
method classes, `HPLCMethodParams(flow, organic_modifier)`,
`MethodDetails`/timetable editing, chromatogram/`rainbow` parsing. We load
methods by name only (§3) and don't parse traces (out of scope).

### Status lifecycle to mirror
`reference/.../utils/abc_tables/run.py`: poll until `AcqStatus$` becomes a
running state → record start time → poll until not-running + timeout elapsed →
fuzzy-match newest `.D` folder under the data dir → return its path. Reuse this
shape; GC status strings may differ from HPLC (verify on instrument).

---

## 3. Methods — load by name; generate only via the limits-guarded editor

Methods are `.M` folders (ChemStation) or `.amx` packages (OpenLab) on disk.
Runs pick a method by **name**. Never edit ChemStation registers or rebuild a
method from scratch programmatically.

*Update (2026-07):* file-level method **generation** is now supported
(ADR-0003, format details in `method_formats.md`):
`gc_automation.methods.GCMethod` creates a new method from an existing template
via minimal byte-level edits. Editable groups: the **oven program**
(instrument-validated, byte-regression fixtures); **column flow / inlet
pressure programs** (mode-dependent, see `method_formats.md`) — also
instrument-validated as of 2026-07-21, with editing scope fixed by ADR-0005
(within a template's existing control mode, never switching flow↔pressure);
and **run-time valve events** (the whole table: time, on/off state, events
added or removed — since 2026-09-25 — but only on valves the template already
switches), **still validation-pending**, as is the gas-sampling valve's
LOAD/INJECT timing; and **inlet split ratios** (since 2026-10-06, preliminary
limits, checked against each inlet's total flow, `method_formats.md` "Split ratio"),
also validation-pending; and **inlet temperatures** (since 2026-10-06,
validation-pending; pinned to 250 °C in the packaged limits); and **AUX
pressures** (since 2026-10-21, validation-pending; one range per AUX in
`aux_pressure_range`, none editable in the packaged limits, AUX 3 only on
Bran). With a `molsieve` block in the limits (Bran), every save also checks
the whole method against the molsieve window rule (ADR-0014). Edits that would
change nothing on the instrument are refused: gas-sampling-valve timing when
`INJECTOR.MTH` names another injection source, a derived inlet pressure, and
programs that are switched off. Oven ramps must never go down (a hard rule in
`validate_oven`, not a `limits.json` key).
Carrier editing stays within the template's control mode (ADR-0005). Pressures are **bar × 1e6** in
the XML and **bar everywhere else** — `GCMethod`, `limits.json`, the server's
API (0.2, read-back key `pressure_bar`); only the editor converts (ADR-0010). Safety
is enforced in the library, not the caller: every `save_as` requires hard
limits loaded from a config file (packaged `limits.json`, whose defaults are
pinned to the value envelope of the current validated methods; widen via an
instrument-specific copy + `GC_LIMITS_FILE` on the GC PC), so an optimizer
cannot push unsafe setpoints, and writes are create-only — generated methods
never overwrite existing ones. The server reads `GC_LIMITS_FILE` again at every
`POST /methods` and `GET /limits` (an operator's edit needs no restart); a file
that does not load refuses with 503, never falls back to the old limits.
Server surface: `GET /limits`, `GET /methods`,
`GET /methods/{name}/parameters`, `POST /methods`.

Example method: `tests/method_files/old_method_format.M/` (Bran's RWGS method, anonymized).
- `INFO.MTH`, `RECALIB.MTH`, `DAMETHOD.REG` — binary register files (no useful
  ASCII; do not try to parse). `INJECTOR.MTH` is text.
- `Agilent/GC78901.RapidControl.*.xml` — the actual GC setpoints (dual split
  inlets, `SplitRatio=4`, oven program, pressure ramps).
- `INJECTOR.MTH` → `_InjectionSource$=GC Valve` — **gas sampling valve**
  injection (no autosampler vial), typical for online catalysis. Means the run
  trigger likely fires the valve via the method, not an ALS sequence.
- `rpthead.txt` — report header banner.

**Second GC, liquid injection** (since 2026-10-06):
a 7890A with a 7693 autosampler on its own PC. Same method format; a run names
its autosampler `vial` (set via `_ALSBOTTLE1`, read back; ChemStation numbers
turret position n as 100 + n), allowed vials come from `GC_ALS_VIALS`, and its
reviewed limits are `setups/liquid-gc/limits.json`. Its PC runs Windows 7, so its
server runs on the lab PC over SMB shares (ADR-0011; the `gc_server:` block of
`setups/liquid-gc/setup.yaml`). The vial mechanism and its status strings were confirmed on
2026-10-07.

Bran's server runs on the lab PC too since 2026-10 (ADR-0011), with its limits
in `setups/bran/limits.json`. An old install on the GC PC must never run at the
same time: both would drive one ChemStation. In GC-agent each server is a
service of its setup's compose project (`compose.yaml` here, `gc_server:
chemstation:` in `setup.yaml`), started by `python -m gc_automation.serve`,
which refuses to start without the GC PC's folders mounted (`mounts.py`).

Closed-loop server chooses which method *name* to load next — from the curated,
GUI-validated library or from methods it generated via the limits-guarded
editor (§ above). Register-macro method editing remains explicitly out of
scope.

---

## 4. Code structure (BUILT)

As-built `uv` project — the `src/gc_automation` layer is implemented and tested:

```
gc-automation/
  pyproject.toml            # stdlib-only core; `server` extra adds fastapi + chromstream
  AGENTS.md  SERVER.md  NEW_GC.md  method_formats.md
  macros/
    gc_talk.mac             # GC port of hplc_talk.mac (cmd/reply loop)
    user.mac                # autoload: `macro gc_talk.mac` + `GCTalk_Run`
  src/gc_automation/
    backend.py              # pure-Python cmd/reply client (port of comm.py)
    controller.py           # high-level: switch_method / run / wait / data path
    server.py               # FastAPI app: /run, /runs/{id}, /result, /methods, ...
    parsing.py              # ChromStream .D→HDF5 for /result (server extra only)
    status.py               # GC status enums + str_to_status
    methods/                # method generation: GCMethod editor, amx tool, limits
  scripts/                  # smoke test, fake ChemStation
  tests/                    # offline tests (fake ChemStation stand-in; run on Linux)
    method_files/           # instrument-validated method fixtures (both formats)
```

Resolved (was an Open Q): **no `pychemstation` runtime dependency** — the cmd/reply
macro was ported and the bridge reimplemented in pure stdlib Python, so none of the
LC/`rainbow`/`aghplctools` weight is carried. The ophyd **device** (`GCDetector`)
lives in `packages/gc-ophyd` (`gc_ophyd`), not here.

### Tooling
- **`uv`** for deps. A member of the GC-agent uv workspace (resolved by the root
  lock); `uv sync --extra server` adds the server layer. Python 3.13.
- ChemStation itself runs on the lab **Windows** box; this repo is developed on
  Linux. Backend logic is OS-agnostic file I/O; paths are Windows on-target.
  Mock/offline tests must run on Linux.

---

## 5. Open questions

Answered on the instruments (2026-07 to 2026-10): `_AutoPath$`, the data
and method folders, the comm folders, the status strings (a run starts at
`RUN`), `RunMethod` alone firing the gas-sampling valve, the method
libraries (`...\Methods\Automation\`), and no `pychemstation` dependency.
Still open:

1. **The exact ChemStation revision** on Bran (`Print _Revision$` gave a
   parse error; Help → About shows the framework, "2.3.54").
2. **`result.xml`** (ChemStation's integrated peak table, `CHEMSTATION.INI
   [PCS]`): not used. The raw traces from the `.D` folder are enough today.

---

## 6. Key references
The `pychemstation` upstream (which `gc_talk.mac` and the bridge were ported
from) is no longer vendored in-repo. Re-clone if you need to inspect it:
`git clone https://gitlab.com/heingroup/device-api/pychemstation reference/pychemstation`
- `tests/hplc_talk.mac` — the macro that was ported.
- `pychemstation/control/controllers/comm.py` — cmd/reply client.
- `pychemstation/utils/macro.py` — `Command` enum, status enums.
- `pychemstation/utils/abc_tables/run.py` — run lifecycle.
- ChemStation's `gcinfo.mac` (in its macro folder on the GC PC) — Leonardo GC interrogation example (register names).
- Agilent ChemStation XML Connectivity Guide (mirror):
  https://www.chem-agilent.com/pdf/ChemStation_XML.pdf
- Agilent MACROS reference: https://www.agilent.com/cs/library/usermanuals/Public/MACROS.PDF
