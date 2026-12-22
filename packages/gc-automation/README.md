# gc-automation

Drive an Agilent **GC** (ChemStation Edition, 7890) from Python: load or
create methods, start runs, and get each run's raw chromatogram traces back
as ChromStream HDF5. One node in a Bluesky/ophyd/Tiled closed-loop
catalysis lab.

A file-based macro bridge talks to ChemStation on the GC PC; a small FastAPI
server wraps it; the ophyd device (`gc_ophyd.GCDetector`) and the agent's
gateway drive it over HTTP. The server runs on the lab host and reaches the
GC PC's folders over SMB (ADR-0011), or on the GC PC itself.

```
client ──HTTP──> FastAPI server ─ cmd/reply files ─ gc_talk.mac ─ ChemStation ─ GC
```

## Status

In use on two GCs (Bran, the liquid GC): methods by name, method creation
from templates within a limits file, runs, completion, and the raw traces
(`GET /runs/{id}/result`).

## Layout

```
src/gc_automation/   bridge (backend.py), controller, status, FastAPI server, .D parsing
  methods/           method editing (GCMethod), the .amx tool, limits (limits.json, the default) and their checks
macros/              ChemStation-side macros (run on the GC PC)
scripts/             fake ChemStation, smoke test
tests/               offline tests (Linux; a fake ChemStation stand-in)
  method_files/      instrument-validated method fixtures (anonymized)
```

## Docs

| File | Read it for |
|---|---|
| [`SERVER.md`](SERVER.md) | the HTTP API, the settings, running without ChemStation |
| [`NEW_GC.md`](NEW_GC.md) | bringing up another GC |
| [`method_formats.md`](method_formats.md) | the `.M` and `.amx` method formats, reverse-engineered |
| [`AGENTS.md`](AGENTS.md) | design, decisions, confirmed instrument facts |

## Dev

```bash
uv sync --extra server   # env + server deps
uv run pytest            # tests (Linux, no instrument needed)
```

`gc-automation` stays deployable on its own, as a GC server for any client:
no runtime dependency on another package of the workspace.
