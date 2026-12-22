# ADR-0002: GC raw data: the device writes it to Tiled, the event carries a reference

Accepted 2026-07-09. The raw-store layouts are ADR-0004.

## Decision

1. **Two kinds of data per injection, written two ways.**
   - **The scalars** go into the run's event, one row per injection, written
     by Bluesky's `TiledWriter`: `row_key`, `data_ref`, `run_id`,
     `data_path`, `method_id`, `method_parameters`, `vial`, `sample_name`,
     `injection_time`.
   - **The raw traces** are arrays in Tiled that the GC device writes
     itself, under `gc_raw/<run_uid>/<channel>/`. One array per channel,
     since the channels differ in length and sampling rate.
2. **The device writes the raw rows before the event exists.** When an
   injection ends, `GCDetector` (`gc_ophyd/gc_device.py`) fetches the
   server's result, parses it and writes the rows to Tiled; then the event
   is made. The event carries only a reference: `data_ref` (the catalog
   path) and `row_key`. This is the area-detector pattern: the detector
   writes to storage, the event points to it.
3. **One event per injection**, so the table's `seq_num`, the `row_key` and
   the array's coordinate are the same number. `RunContext.inject`
   (`lab-agent-gate`, `plans/base.py`) makes it.
4. **No processing in the device or in the run.** Peaks are found later,
   from the stored rows, by whoever reads them: today the agent's own
   processing (ADR-0017) and `inspect`. Every reader goes through
   `gc_ophyd.reading` and asks for a row by its `row_key`, never "the
   latest row".
5. **Classic ophyd**, with a thread-backed `Status`, not ophyd-async.
6. **Tests swap the transport client.** `HTTPGCClient` talks to a GC server;
   `ReplayGCClient` replays a local `.D` through the same ChromStream HDF5
   wire format, with no wait. The GC server has no simulation mode of its
   own (the simulator is a server of its own, ADR-0015).
7. **Chunks and metadata.**
   - Retention axis: about one minute of points per chunk, rounded to a
     divisor of the trace length (a partial last chunk would be padded with
     zeros on every append). Injection axis: one per chunk.
   - Metadata is split by "does it change per injection?": what doesn't goes
     on the array node; the retention axis is one fixed coordinate array;
     what does goes into the event table and growing coordinate arrays.

## Why

- **The raw trace is the ground truth,** and it must stay queryable: "minutes
  A to B of injections C to D" is one request, sliced on the server before
  it crosses the network.
- **No shared filesystem.** The GC server may run anywhere (on the lab PC with
  CIFS mounts, or on the GC PC), and
  Tiled never sees its files. So the bytes have to travel, and the device
  is the one that has them.
- **Raw data first.** The rows are safe in Tiled before the trigger's
  `Status` completes. Anything that goes wrong later loses no data: rerun
  the processing, not the injection.
- **One way to read** means a result can always be rebuilt from the stored
  rows, with the same code.
- **The `row_key` join** works even without Tiled's catalog. The arrays are
  long-lived and go into backups.
- **Classic ophyd**, because ophyd-async would change only how the device
  waits inside. The RunEngine can already do other work while a
  thread-backed `Status` is pending, and a second device style would sit
  next to the classic ophyd MFC devices for no new capability.
- **Tests run in seconds**, with no instrument and no server, through the
  same HDF5 parsing as the real GC.

## Costs

- The raw arrays can't be rebuilt from the document stream: the side write
  owns the link to the run. `data_ref` and `row_key` in every event row, and
  self-describing coordinates, make up for it.
- The GC device holds a Tiled client with the writer key: a storage job
  beyond "the truth of the hardware".
- The device's worker thread writes the rows. After an abort, the run's
  process has to wait for it before it exits, or the last injection's raw
  data is lost (ADR-0018).
- ChromStream's HDF5 drops `Method Name`, `Instrument`, `Sample Name` and
  `Operator` (only the units survive). The device fills `method_id` from
  its own state. A fix on the server's side is possible.

## Not chosen

- **Arrays inline in the events.** Checked against Bluesky 1.15:
  `TiledWriter` writes event data through pyarrow into a DuckDB table, so a
  trace becomes a `list<double>` cell. No slicing on the server, no control
  of chunks, and the scalar table drags the traces along.
- **Registering external files** (`StreamResource`/`StreamDatum`). Keeps
  the provenance in the documents, but Tiled must then read the file, which
  needs a filesystem shared with the GC's data. Worth another look if Tiled
  can reliably mount the GC's exports.
- **Processing in the run, from the arrays in memory.** Faster, but the
  processing during a run and the one afterwards could drift apart.
- **An ophyd-async device:** see "Why".
- **A simulation mode inside the GC server.** Test scaffolding in the
  deployable server, and still a running server per test. The server keeps
  its own rehearsal harness (`fake_chemstation.py`); fast tests swap the
  client instead.
