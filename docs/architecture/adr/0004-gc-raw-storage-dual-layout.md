# ADR-0004: Raw traces in two layouts, read through one path; the method is chosen per injection

Accepted 2026-07-19. The rest of the raw-data path is ADR-0002.

## Decision

1. **Two store classes with one interface**, chosen per setup in the GC's
   device file (`layout:`, default `stacked`):
   - `StackedChromatogramStore`: one 2-D array per channel,
     `(n_injections, n_points)`, a row appended per injection, one shared
     retention axis. For runs whose method doesn't change. It refuses a trace
     whose length or sampling rate differs from the first, naming the other
     store.
   - `PerInjectionChromatogramStore`: one 1-D array per injection and channel
     (`<channel>/inj_{row_key:05d}`), written once, with its own metadata
     (`row_key`, `n_points`, `sampling_rate_per_min`, `t0`, `injection_time`,
     `method_id`, units). The retention axis isn't stored; it is
     `t0 + arange(n) / rate`. For runs whose method changes, which is every
     agent campaign: all three setups use it.
2. **The layout is written down.** The run's container carries
   `layout: "stacked" | "per_injection"`; no tag means stacked. Opening a
   container with the wrong store class is refused.
3. **One read path.** Nothing assumes a layout: every reader uses
   `gc_ophyd/reading.py` (`get_trace`, `get_trace_metadata`, `get_window`),
   which reads the tag and always asks for a row by its `row_key`.
4. **The method is chosen per injection.** `GCDetector.set_method(name)`
   switches the method between triggers. Each event records the method
   that made it (`method_id`) and its parameters as read from the GC server
   (`method_parameters`); in the per-injection layout, each raw node records
   `method_id` too.

## Why

- **A stacked array assumes every trace has the same length,** which holds
  only while the method is fixed. When the oven program changes, the
  runtime and the trace length change, and appending to the stack corrupts
  or fails on the second injection.
- **Each layout is better at one kind of run.** A fixed method gains from
  the stack: a window across injections in one request, and the index equal
  to `seq_num`. A changing method gains from one array per injection: a
  whole trace reads back exactly, with its own metadata.
- **The common way of reading is the whole trace.** Measured with zarr
  3.2.1, on the stack as it was:
  - A stack padded with NaN to the longest possible run keeps every
    property of the stacked layout and costs only about 312 bytes per
    injection (26 bytes per all-NaN chunk; Tiled creates arrays filled
    with 0, so the tail has to be written). But every read of a whole trace
    would carry a NaN tail to cut off, forever.
  - One array per injection costs no extra storage: chunks are separate
    zarr objects in both layouts. Its costs are about two catalog nodes per
    injection, windows across injections becoming loops, and a join by key
    name instead of by index.
- **The method per injection** is what lets a run use methods made up
  front. `method_id` joins each result to the method that made it.

## Costs

- **Readers go through `reading.py`.** A reader that opens the arrays
  directly breaks on the other layout. Recorded in `gc-ophyd/AGENTS.md`.
- A window across injections in the per-injection layout is a loop on the
  client (`reading.get_window`): fine at one injection every ~10 minutes and
  hundreds of injections.
- A stacked run fed a trace of another length fails loudly at the append,
  not silently.
- The workspace pinned `click>=8.1,<8.2` in the root `pyproject.toml`:
  `openopc2` pinned `typer==0.6.1`, click 8.2 breaks that typer at import, and
  that crashed Tiled's CLI and `SimpleTiledServer`, which the tests of all
  this run on. Gone since 2026-12-22: the OPC devices no longer use
  `openopc2`.

## Not chosen

- **A NaN-padded stack as the only layout:** see "Why".
- **One array per injection as the only layout:** fixed-method runs would
  lose the stack's stronger guarantees.
- **Ragged storage** (all traces concatenated, plus offsets): the smallest
  on disk, but every reader would do offset arithmetic. Too much for lab
  code that others maintain.
- **Choosing the layout from the first trace:** a wrong choice would then
  fail at the second injection instead of when the run starts.
