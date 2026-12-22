# tiled — read the data yourself, in Python

Everything measured is in Tiled. You can read all of it, and change none of
it: your only way in is `tiled-ro` at `$TILED_RO_URL`, which forwards reads
and refuses writes (HTTP 405). You hold no key; the proxy adds a read-only one.

Use `inspect` (`inspect.md`) for a quick summary. Use this for anything else:
plots, your own analysis, comparing runs.

## Start here: the campaign's injections

```python
from lab_agent_gate.analysis import injections, trace

table = injections()               # this campaign, a pandas DataFrame
t, y = trace(table.iloc[0])        # retention time (min), signal
```

One row per injection and channel, oldest first: `run_uid`, `row`,
`channel`, `tag`, `plan`, `entry` (its place in the plan), `injection_time`
(UTC), `injection_type`, `method_id`, `vial`, `run_exit` (empty while the run
goes on), `signal_unit`, `trace_path`, then the entry's gas (`gas.flows.<device>`)
and the method's parameters, one column each (`oven.initial_temp`,
`inlets.0.pressure_bar.initial_value`, ...). Traces are cached in the campaign
folder (`cache/`), so a second call reads only new runs. Select with pandas;
the same `method_id` means the same method.

Read earlier measurements through this table, not with a trace reader of
your own. Peaks, scores and model fits are not in it: they are yours, and
take their rows from it. The cells below are for what the table does not
cover.

## Connect

```python
import os
from lab_agent_gate.tiled_ro import read_only_client

client = read_only_client()
```

Always connect like this, never with your own `from_uri`: it goes through
`$TILED_RO_URL`. It works only here, in your container. Your operator runs
your companion on the campaign's export, which has no Tiled: there only
`injections()` and `trace()` find the data (`references/report.md` of the
`method-development` skill).

## Find runs and traces

Raw chromatograms are under `client["gc_raw"][<run_uid>][<channel>]`
(usually `TCD2C` and `FID1B`; `runs[i]["channels"]` says which a run has). Never assume how a run is stored; use these,
which work for every layout:

```python
from pathlib import Path
from lab_agent_gate.instrument.inspect import Inspector
from gc_ophyd.reading import get_trace, get_trace_metadata

ins = Inspector(client, Path("/scratch/tiled"))
runs = ins.runs(limit=5)                  # newest first: run_uid, channels, n_injections, ...
run = client["gc_raw"][runs[0]["run_uid"]]
ch = runs[0]["channels"][0]               # the channels this run recorded
rows = ins.row_keys(run, ch)              # injections in that run, oldest first
rt, sig = get_trace(run, ch, rows[-1])            # retention time (min), signal
meta = get_trace_metadata(run, ch, rows[-1])      # method_id, signal_unit, injection_time, ...
```

The Bluesky run has the same uid: `client[run_uid]["primary"]`, one row per
injection.

## Example: "plot the last chromatogram that was measured"

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

last = runs[0]
run = client["gc_raw"][last["run_uid"]]
n = len(last["channels"])
fig, axes = plt.subplots(n, 1, figsize=(10, 3 * n), squeeze=False)
for ax, ch in zip(axes[:, 0], last["channels"]):
    row = ins.row_keys(run, ch)[-1]
    rt, sig = get_trace(run, ch, row)
    meta = get_trace_metadata(run, ch, row)
    ax.plot(rt, sig, lw=0.8)
    ax.set(title=f"{ch}  run {last['run_uid'][:8]}  row {row}  {meta.get('method_id')}",
           xlabel="retention time (min)", ylabel=meta.get("signal_unit"))
fig.tight_layout()
plots = Path(os.environ["LAB_AGENT_GATE_CAMPAIGN_DIR"]) / "plots"
plots.mkdir(parents=True, exist_ok=True)
fig.savefig(plots / "last_chromatogram.png", dpi=120)
```

Report the path, the run, row and method you plotted. Open the image
yourself only when asked to look at it.

## Limits

- Read-only. A write fails with 405; that is the design, not an error to fix.
- Reading a table with a long list of selected columns fails (the client
  switches to POST); read the whole table and select in pandas.
- Large reads are slow over the proxy: read one trace or one window
  (`gc_ophyd.reading.get_window`) rather than whole runs when you can.
