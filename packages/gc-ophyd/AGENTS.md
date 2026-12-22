# AGENTS.md

## What this package is

The **GC device and its data path**: a Bluesky-readable GC detector that
drives the instrument through a GC server's HTTP API (`gc-automation` for
ChemStation, `gc-sim` for the simulator, ADR-0011, ADR-0015), and lands raw
chromatograms and per-injection scalars in **Tiled**. It also holds the
method factory, which turns named parameters into a created, read-back-verified
method on the GC server. The design is recorded in **ADR-0002**
(`docs/architecture/adr/0002-gc-chromatogram-data-path.md`) and **ADR-0004**
(the two raw-store layouts and the method chosen per injection): read those
for the *why*. This file is the working map.

The scientific setup: `trigger()` starts one injection; the GC method runs
~10–15 min on a real GC; the server parses the Agilent `.D` and returns
**ChromStream HDF5 bytes** (`GET /runs/{id}/result`).

Its callers are in `lab-agent-gate`: the rig the run builds (the GC device),
the plans (`plans/base.py`, `RunContext.inject`) and `method create`
(`instrument/methods.py`, the method factory).

## Architecture (reference passing, ADR-0002)

Each injection produces one event and a raw write, joined by explicit keys:

1. **GC device (`gc_device.py`): control and raw persistence.** `trigger()`
   starts a run via its transport client; at completion it fetches the HDF5,
   parses it, and **writes the raw traces to Tiled itself** via the store it
   was constructed with (`store.py`), *before* the event exists
   (area-detector pattern). Two store layouts (ADR-0004):
   `StackedChromatogramStore` for fixed-method runs (the
   `(n_injections, n_points)` arrays; refuses varying trace lengths loudly)
   and `PerInjectionChromatogramStore` for runs whose method varies (one
   immutable 1-D array per injection, self-describing metadata). The
   campaign container carries a `layout` tag. `set_method(name)` switches
   the GC method between triggers and reads its parameters from the GC
   server (`method_parameters`, which the setup's checks read before each
   injection); `read()` records `method_id` per injection. `read()` emits
   scalars + `data_ref` (catalog path) + `run_id` (server run id == `.D`
   name); **no reduction in the device**. `stop()` aborts an in-flight
   acquisition.
2. **Transport client (`gc_client.py`): the testing seam.**
   `HTTPGCClient` talks to the real server (blocking httpx, safe: it runs in
   the device's worker thread). `ReplayGCClient` replays a local `.D` through
   the *same* ChromStream-HDF5 wire format with zero wait: **swapping the
   client is the entire difference between testing and production**. No sim
   mode exists in the deployable server (it has its own rehearsal harness,
   `gc-automation/scripts/fake_chemstation.py`).
3. **One event per injection.** `RunContext.inject` (`lab-agent-gate`,
   `plans/base.py`) triggers the GC, then reads it into one `primary` event,
   so the table's `seq_num` == `row_key` == the array coordinate. `open_run`
   returns the run UID; the plan passes it to the device
   (`set_campaign`), so the raw store is keyed `gc_raw/<run_uid>`.
4. **Method factory (`method_factory.py`).** A caller passes flat named
   values; the factory overlays them on a template's read-back, creates the
   method (`POST /methods`, where the GC server enforces its limits,
   ADR-0003) and verifies the read-back. A **target descriptor** owns one
   knob's encoding (inlet indices, the isothermal oven, valve-event order).
   Pressures are bar on both sides (ADR-0010); stored read-backs carry them
   under `pressure_bar`.

Raw-first failure ordering: rows are safe in Tiled before the trigger status
completes.

## Layout

```
gc_ophyd/
  parsing.py        # ChromStream HDF5 bytes -> ChannelData per channel
  store.py          # StackedChromatogramStore | PerInjectionChromatogramStore (ADR-0004)
  reading.py        # THE read path: get_trace/get_window dispatch on the layout tag
  gc_client.py      # HTTPGCClient (real GC server) | ReplayGCClient (instant test)
  gc_device.py      # GCDetector: trigger -> run -> parse HDF5 -> store.append; read() -> scalars+ref
  config.py         # load_device: the device file, with overrides at load time
  method_factory.py # flat named values -> method on the GC server; MethodSpace.create_method
                    #   -> POST /methods (+ read-back verify); target descriptors own encoding
tests/              # pytest suite (SimpleTiledServer-backed; both layouts, guard, device)
dummy_data/264547.D # example Agilent .D, replayed by the tests
```

**Raw-store rule (ADR-0004): readers never assume a storage layout.** They
read chromatograms through `gc_ophyd.reading` (`get_trace`,
`get_trace_metadata`, `get_window`), which dispatches on the campaign's
`layout` metadata tag (missing tag = stacked).

## Key facts (learned by inspecting the real data/stack — don't re-derive)

- **Two detector channels**, `FID2B` (13650 pts @ 3000/min, `pA`) and `TCD1A`
  (1365 pts @ 300/min, `25 µV`). They differ in length **and** sampling rate,
  so each channel is its own stacked array. `store.py` creates one per channel.
- **GC server contract** (`gc-automation/src/gc_automation/server.py`):
  `POST /run` → `run_id` immediately (409 if busy); poll `GET /runs/{id}`
  (phases `starting → running → done | error | stopped`, cached, cheap);
  `GET /runs/{id}/result?format=hdf5` → ChromStream HDF5 bytes (409 until
  done); `POST /runs/{id}/stop` aborts. Only the most-recent run is tracked.
- **Autosampler vial (liquid-injection GC, gc-automation `NEW_GC.md` §8).**
  `GCDetector.set_vial(n)` (or `vial:` in the device config; the liquid
  GC's, `setups/liquid-gc/devices/gc.yaml`, leaves it to the run) — the client sends it on `/run` and stops the run
  if the server does not echo it back (a server before gc-automation 0.3
  ignores the field). Recorded per injection as `gc_vial` in the event table
  (0 = none, valve injection); not on the raw nodes. Bran sends no vial.
- **ChromStream HDF5 round-trip is lossy**: `Method Name`, `Instrument`,
  `Sample Name`, `Operator` are dropped (only units survive). The device fills
  `method_id` from its client config; `sample_name`/`operator` are None on the
  real path. `cs.parse_experiment_hdf5` accepts a **path only** → temp-file
  round-trip in `load_experiment_hdf5`.
- **`tiled` must be installed as `tiled[all]`** — the bare package lacks the
  server, client CLI, zarr, dask, pyarrow, uvicorn, duckdb, etc.
- **Test server**: `tiled.server.SimpleTiledServer` — in-process,
  auto-provisions the SQL catalog + DuckDB tabular storage + writable file
  storage that `TiledWriter` requires. Exposes `.uri`, `.api_key`,
  `.web_ui_link`. Call `.close()` in scripts, or the server thread keeps the
  process alive.
- **`TiledWriter` run layout** (bluesky 1.15): `client[uid]["primary"]` is a
  *composite* node; the scalar table is
  `client[uid]["primary"].base["internal"]`, with `ts_*` timestamp siblings.
  Descriptor configuration (the GC transport settings) is merged into
  `client[uid]["primary"].metadata["configuration"]`.
- **`bps.open_run(md)` returns the run UID**; `Msg("trigger")` returns the
  Status object to the plan (useful for poll-while-waiting plans).
- **Direct array data keys in events would NOT give array nodes**: TiledWriter's
  internal path writes events via `pyarrow.Table.from_pylist` into the DuckDB
  table (arrays become `list<double>` cells — not sliceable); its external path
  only *registers file references*. Hence the device-side managed Zarr write.
- **`write_array` derives chunks from the array** — to control chunking, pass a
  **dask array with explicit chunks**. `patch(array, offset, extend=True)` grows
  axis 0; `array.dtype` must match exactly.

## Metadata handling (ADR-0002 — the part to get right)

Split every field by "does it vary per injection?":

- **Invariant → array node metadata** (JSON, searchable): `signal_unit`,
  `time_unit`, `sampling_rate_per_min`, `n_points`, `channel`, `method_id`,
  `instrument`, `run_uid`.
- **Retention axis → a fixed 1-D coordinate array** (`retention_time`), stored
  once, not per row.
- **Per-injection → the scalar table + growing coordinate arrays**:
  `injection_time` (sourced from the **file**, not the Bluesky event time) and
  `row_key`, which grow along axis 0 in lockstep with the signal rows.
- **Device settings → descriptor configuration**: the GC transport settings
  travel in `describe_configuration()`.
- **Drift protection**: rows are stamped with an explicit `row_key` coordinate
  (== `seq_num`); readers dereference by `row_key`, never "the latest row";
  every table row carries `data_ref` + `run_id`. A skipped write can't
  silently shift alignment. These Zarr stores are long-lived / backup-bound
  and must be interpretable without the Tiled catalog.

## Chunking (ADR-0002)

- Retention axis: `~1 minute of points` per chunk (`2730` for FID2B, `273` for
  TCD1A after divisor-snapping — a partial final chunk would be zero-padded by
  `patch(extend=True)`). **Never one chunk for the whole retention axis**, or
  a 2-min query reads the full trace. Set via `minutes_per_chunk` on
  `ChromatogramStore`.
- Injection axis: chunk of 1 (clean row-by-row appends).

## Running

This package is a **uv workspace member**: `uv run` here resolves to the
workspace root's venv.

```bash
uv run pytest                    # SimpleTiledServer-backed suite
```

Against the real instrument, the only change is constructing the device with
`HTTPGCClient("http://127.0.0.1:<port>", method=..., data_dir=...,
experiment_name=...)`: the GC's server (how it runs: gc-automation's
`SERVER.md`).

## Conventions

- Dependency management is **uv** (`uv add`, `uv sync`, `uv run`). Do not use pip.
- `dummy_data/264547.D` is parsed with the **ChromStream** library
  (`chromstream`); it is the source of truth for parsing and for the HDF5 wire
  format — `parsing.py` only reshapes its output.
