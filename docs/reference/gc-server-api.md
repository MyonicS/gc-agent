# The GC server's HTTP API

The GC server is the one program that talks to the GC. Everything else in
GC-agent (the GC device in each run, the gateway's method tool, `gc-agent
doctor`, the fresh start) reaches the GC only through this HTTP API. It is
therefore the contract a new GC must meet: a server that answers these routes
as described here can be driven by GC-agent, whatever language it is written
in and whatever vendor software it talks to. This page describes the API as
the code serves it (`packages/gc-automation/src/gc_automation/server.py`) and
as the clients read it (`packages/gc-ophyd/gc_ophyd/gc_client.py`,
`packages/lab-agent-gate/src/lab_agent_gate/`). How to build a server for
another GC: [Connect another GC](../lab/other-gc.md).

## At a glance

Two servers implement the API today, both built by the same function,
`gc_automation.server.create_app`:

- **our ChemStation server** (`packages/gc-automation`), which drives an
  Agilent GC through ChemStation Edition ([Connect an Agilent GC](../lab/agilent-chemstation.md));
- **the simulated GC** (`packages/gc-sim`), which computes each run instead
  of measuring it ([The simulator](../concepts/simulator.md)).

| Method | Path | What | A new server |
|---|---|---|---|
| GET | `/health` | is the server busy; the GC's status; the autosampler's vials | required |
| POST | `/run` | start one injection; answers at once with a `run_id` | required |
| GET | `/runs/{run_id}` | the run's phase | required |
| POST | `/runs/{run_id}/stop` | abort the run | required |
| GET | `/runs/{run_id}/result` | the run's raw traces, as HDF5 | required |
| GET | `/runs/{run_id}/data` | where the run's data is on the GC PC | optional: no client calls it |
| GET | `/limits` | the limits every new method must keep | required |
| GET | `/methods` | the methods in the library | required |
| GET | `/methods/{name}/parameters` | one method's editable parameters, read from its file | required |
| POST | `/methods` | create a method from a template, with edits | required |
| POST | `/methods/archive` | move every method but the named ones into a subfolder | optional |
| GET | `/dirs` | ChemStation's folders | optional, ChemStation-specific: no client calls it |

One injection, as the GC device drives it:

```mermaid
sequenceDiagram
    participant D as GC device (in the run)
    participant S as GC server
    participant G as GC and its software
    D->>S: GET /health
    S-->>D: busy: false
    D->>S: GET /methods/{name}/parameters
    S-->>D: the method's parameters
    D->>S: POST /run
    S-->>D: run_id, phase "starting"
    S->>G: load the method, set the vial, start
    loop every poll_period seconds
        D->>S: GET /runs/{run_id}
        S-->>D: phase "starting" or "running"
    end
    S-->>D: phase "done"
    D->>S: GET /runs/{run_id}/result?format=hdf5
    S-->>D: HDF5 bytes
    Note over S,G: busy ("finishing") until the GC is ready again
```

## Conventions

- **JSON** in and out, except `/result` (HDF5 bytes).
- **Errors** are FastAPI's: a status code and `{"detail": ...}`. `detail` is
  a string, except for a limit violation (`{"limit_violations": [...]}`) and
  a request that does not match the body's schema (FastAPI's list of
  validation errors, status 422).
- **Units** on every route: degrees Celsius, minutes, mL/min, bar (pressure
  ramps in bar/min), injection volume in µL. A server converts to its
  instrument's own units internally and never shows them on the API.
- **Names.** A method name, and an archive label, is a plain name: 1 to 128
  characters of `A-Z a-z 0-9 _ . -`, not `.` or `..`. Anything else is 422.
  GC-agent names its methods `AG_<name>` and keeps names plain itself.
- **Folders.** `data_dir` and `method_dir` are strings in the GC software's
  own naming (on our ChemStation server, Windows paths such as
  `C:\cs_data\1\Data\Automation`). The clients never interpret them: they
  come from the setup's device file (`devices/gc.yaml`) and are passed
  through. A server may ignore them if it has one data folder and one method
  library.
- **One GC, one run.** A server drives one instrument and runs one injection
  at a time. Only the most recent run is kept: an older `run_id` is 404.
- **Access.** With `GC_ALLOWED_IPS` set, our server answers 403
  `{"detail": "IP <address> not allowed"}` to any other client. In GC-agent
  the server has no port on the host and only the setup's gateway reaches
  it; the agent never does.
- **A folder that cannot be read or written** (on our server, most often a
  GC PC share whose mount is down) is 503 on any route, with the reason in
  `detail`.

### The API's version

Our server reports version `0.8.0` in its OpenAPI document (`GET
/openapi.json`, `info.version`; FastAPI also serves the interactive `/docs`).
There is no `/capabilities` route, and no client checks the version: the
clients assume the behaviour described on this page. The OpenAPI document
lists every route and request body, but not the response bodies; this page is
the description of those.

## Runs

### `GET /health`

Whether the server can take a run, and the GC's status.

```json
{"ok": true, "busy": false, "status": "PRERUN", "als_vials": null}
```

| Field | Type | Meaning |
|---|---|---|
| `ok` | bool | always `true` when the server answers |
| `busy` | bool | `true` while a run is starting or running, and after it is `done` until the GC is ready again |
| `status` | string | while busy: `starting`, `running` or `finishing`; when idle: the GC's own status |
| `als_vials` | list of int, or null | the autosampler vials a run may name; `null` on a GC without an autosampler |

- **`busy` is the one field the runs depend on.** Before every injection the
  GC device asks `/health` and waits until `busy` is `false` (the JSON
  `false`, not a falsy value). A server must report `busy: true` until its GC
  can really take the next injection: the oven cooled down, the valve cycle
  ended. A GC that is never ready ends the run with `gc_not_ready` after the
  device's `timeout_s` plus a minute.
- **`status` when idle** is the GC's status as the server reads it. Our
  ChemStation server asks the GC each time (a few seconds; up to about 50 s
  when ChemStation's macro does not answer) and reports ChemStation's
  `AcqStatus$` mapped to one of the names in `gc_automation/status.py`:
  `PRERUN`, `OFFLINE`, `STANDBY` (ready); `RUN`, `NOTREADY`, `POSTRUN`,
  `INJECTING`, `PREPARING`, `RAWDATA`, `INITIALIZING`, `NOMODULE`
  (busy on the instrument); `ERROR`, `BREAK`, `POWEROFF`, `NORESPONSE`
  (the macro did not answer), `MALFORMED` (a status string the server does
  not know). `gc-agent doctor` shows a red line for `NORESPONSE`,
  `MALFORMED`, `ERROR`, `BREAK` and `POWEROFF`, and the status as it is
  otherwise. Another server may report its GC's own words; only those five
  have a meaning to a client. The simulator always answers `PRERUN`.
- **`als_vials`**: the gateway reads it when it builds a run, and refuses a
  run whose injections name a vial on a GC without an autosampler
  (`no_autosampler`), name none on a GC with one (`vial_required`), or name
  one not in the list (`no_such_vial`).

### `POST /run`

Starts one injection and answers at once.

```json
{"method": "AG_T100_P20",
 "method_dir": "C:\\cs_data\\1\\Methods\\Automation\\",
 "data_dir": "C:\\cs_data\\1\\Data\\Automation",
 "experiment_name": "C1",
 "label": "inj0001",
 "timeout_s": 1800,
 "vial": null}
```

| Field | Type | Default | Meaning |
|---|---|---|---|
| `method` | string | required | the method to run, by name (no suffix) |
| `data_dir` | string | required | where the run's data goes, in the GC software's naming |
| `experiment_name` | string | required | a subfolder grouping a campaign's runs; GC-agent sends the campaign's name |
| `label` | string or null | null | a readable tag for the `run_id`; the GC device sends `inj0001`, `inj0002`, ... |
| `timeout_s` | number | 1800 | the longest the run may take, from the start of acquisition until its data is complete and the GC is ready again |
| `method_dir` | string or null | null | the method library; null means the server's own default |
| `vial` | int or null | null | the autosampler vial; only on a GC with an autosampler |

Answer:

```json
{"run_id": "inj0001-20261219-143022", "phase": "starting", "vial": null}
```

- `run_id` is any string unique on this server that is safe in a URL path.
  Our server builds it from the label and the time to the second
  (`<label>-YYYYMMDD-HHMMSS`, or `run-YYYYMMDD-HHMMSS-<6 hex digits>`
  without a label) and asks ChemStation to name the run's data folder after
  it, in `<data_dir>\<experiment_name>\`. The GC device records it per
  injection; it treats it as opaque.
- **`vial` is echoed.** When the client sent a vial and the answer's `vial`
  is not the same number, the client stops the run at once and fails the
  injection: a server that ignored the vial would inject from whatever vial
  the GC still had selected.

| Status | When |
|---|---|
| 200 | the run was started |
| 409 | a run is going on, or the GC is not ready again yet (`busy`) |
| 422 | a vial on a GC without an autosampler; no vial, or a vial not in `als_vials`, on a GC with one; a `data_dir` the server cannot reach (outside `GC_PATH_MAP`) |

### Run phases, and the busy rule

```mermaid
stateDiagram-v2
    [*] --> starting: POST /run
    starting --> running: the GC started acquiring
    starting --> error: not started within the start timeout
    running --> done: acquisition ended and the data is complete
    running --> error: timeout_s passed, or a failure
    starting --> stopped: POST /runs/{id}/stop
    running --> stopped: POST /runs/{id}/stop
    done --> [*]
    error --> [*]
    stopped --> [*]
```

| Phase | Meaning | `busy` |
|---|---|---|
| `starting` | the command was sent; the GC has not started acquiring | yes |
| `running` | the GC is acquiring | yes |
| `done` | acquisition ended and the data is complete; `/result` works from now on | yes while the GC gets ready again (`/health` status `finishing`), then no |
| `error` | the run failed; `message` says why | no |
| `stopped` | aborted through `/runs/{id}/stop` | no |

**`done` comes before the GC is ready.** A run is `done` as soon as its data
is out, so its chromatogram reaches Tiled minutes earlier. The server stays
busy until the GC can take the next injection (on our ChemStation server:
three idle reads 10 s apart; the oven cooling down, and on a GC with a
gas-sampling valve the valve's cycle ending). During that time `/run` is 409
and `/health` says `busy: true, status: "finishing"`. A client waits for
`busy: false` before its next run; the GC device does.

On our ChemStation server a run is `starting` until ChemStation reports
`RUN`; one that does not get there within `GC_START_TIMEOUT` is sent a stop
and ends as `error`, so that no run goes on unwatched. It is `done` when two
reads 10 s apart show a status other than `RUN` (an error status never
counts), a new `.D` folder appeared in the experiment folder, and its files
stayed unchanged for `GC_DATA_SETTLE` seconds with no empty `.ch` file.

### `GET /runs/{run_id}`

The run's state, from memory (no call to the GC).

```json
{"run_id": "inj0001-20261219-143022", "phase": "done", "method": "AG_T100_P20",
 "vial": null, "data_path": "C:\\cs_data\\1\\Data\\Automation\\C1\\inj0001-20261219-143022.D",
 "message": null}
```

| Field | Type | Meaning |
|---|---|---|
| `run_id` | string | as returned by `/run` |
| `phase` | string | `starting`, `running`, `done`, `error` or `stopped` |
| `method` | string | the method asked for |
| `vial` | int or null | the vial asked for |
| `data_path` | string or null | where the run's data is, in the GC software's naming; set when `done` |
| `message` | string or null | why the run failed or was stopped; also a note when the GC was not ready again in time |

The GC device polls this every `poll_period` seconds (the device file's,
5 s by default). It reads `phase`, `data_path` and `message`. On `done` it
fetches the result; on `error` or `stopped` it fails the injection with the
message; any other phase means "keep waiting". It gives up `timeout_s` plus
60 s after the start. 404 for a `run_id` that is not the most recent run.

### `POST /runs/{run_id}/stop`

Aborts the run if it is `starting` or `running` (on our server,
ChemStation's `StopMethod`); answers `{"run_id": ..., "phase": ...}`. A run
that has ended is left as it is. 404 for an unknown `run_id`.

GC-agent rarely calls it. The kill switch, `plan stop` and an aborted run
never stop a GC run in progress: the GC finishes its method and the run
waits for its data (see [Plans](plans.md#stop-and-the-kill-switch)). The GC
device calls it from its `stop()`, and the HTTP client calls it when the
server did not echo the vial.

### `GET /runs/{run_id}/data`

`{"run_id": ..., "data_path": ...}` once the run is `done`; 409 before. No
client calls it: `data_path` is in `/runs/{run_id}` too.

### `GET /runs/{run_id}/result`

The run's raw traces, once it is `done`: an HDF5 file in ChromStream's layout
(below), `Content-Type: application/octet-stream`, `Content-Disposition:
attachment; filename="<run_id>.h5"`. The query parameter `format` defaults
to `hdf5`, the only format.

| Status | When |
|---|---|
| 200 | the HDF5 bytes |
| 404 | an unknown `run_id` |
| 409 | the run is not `done`, or has no data path |
| 500 | the data could not be converted; `detail` names the file |
| 501 | another `format` |

Our ChemStation server converts the run's Agilent `.D` folder when asked
(`gc_automation.parsing.parse_to_hdf5`, with ChromStream); the simulator
returns a file it wrote during the run. The GC device allows 120 s for the
answer.

## The `/result` HDF5 file

The file is the [ChromStream](https://github.com/MyonicS/ChromStream)
library's experiment layout (schema `chromstream-experiment/v0.1.0`). The GC
device reads it with `chromstream.parse_experiment_hdf5`
(`gc_ophyd.parsing.load_experiment_hdf5`), takes one chromatogram per
channel, and writes each channel's trace to Tiled. The minimum a server must
return:

```text
/                                   attrs: schema = "chromstream-experiment/v0.1.0"
                                           label  = <the run id>
/Channels/                          group
/Channels/<channel>/                attrs: name = <channel> (the same as the group's name)
/Channels/<channel>/injections/     group
/Channels/<channel>/injections/inj-0000/
                                    attrs: injection_time = ISO 8601 time, e.g. "2026-12-19T14:30:22"
    retention_time                  1-D float dataset   attrs: unit = "min", column_name = "Time"
    signal                          1-D float dataset   attrs: unit = e.g. "pA", column_name = "Signal"
```

- **One group per detector channel**, named as the GC names the signal
  (for example `FID1B`, `TCD2C`). The agent sees these names, and the
  setup's [GC skill](../lab/gc-skill.md) explains them.
- **Exactly one injection per channel.** The device refuses a file with
  more.
- **`column_name` must be `Time` and `Signal`**: the device reads the
  columns by these names.
- **Retention time in minutes, evenly spaced.** Each injection is stored
  as its first time and its sampling rate (points per minute, from the mean
  step); the retention axis is rebuilt from those.
- **`injection_time`** is when the GC injected, from the instrument's own
  clock. It becomes the injection's `injection_time` in Tiled.
- **`retention_time` and `signal` have the same length.** Channels may
  differ in length and rate. Runs of different methods may differ too; the
  setup's device file then has `layout: per_injection`.
- Other root attributes (`creation_date`, `author`, your own scalars) are
  allowed and ignored. The method name, instrument and sample name do not
  survive the round trip; the device records the method name itself.

In Python, build the file with ChromStream, as the simulator does
(`packages/gc-sim/src/gc_sim/result.py`):

```python
import chromstream as cs
import pandas as pd
from gc_automation.parsing import experiment_to_hdf5_bytes

experiment = cs.Experiment(name=run_id)
for channel, (minutes, values, unit) in traces.items():
    experiment.add_chromatogram(cs.Chromatogram(
        data=pd.DataFrame({"Time": minutes, "Signal": values}),
        injection_time=injected_at,             # a pandas Timestamp
        metadata={"time_unit": "min", "Signal Unit": unit},
        channel=channel,
        path=None,
    ))
payload = experiment_to_hdf5_bytes(experiment)   # the bytes /result returns
```

Check a payload as the device will read it:
`gc_ophyd.parsing.load_experiment_hdf5(payload)` returns one entry per
channel, with its `retention_time`, `signal` and `sampling_rate_per_min`. In
another language, write the layout above with any HDF5 library.

## Methods

The method routes work on the GC's method library: files on disk, never the
instrument. On our server they are pure file I/O, safe during a run.

### `GET /limits`

The limits every new method must keep, as the server will apply them: its
limits file, read again at every call. GC-agent shows this JSON to the agent
as it is (`lab-agent-gate method limits`), so that it designs inside the
limits instead of finding them by refusal, and `gc-agent doctor` calls it
first to check the server and its limits file.

```json
{"oven_temp_min": 35, "oven_temp_max": 251, "ramp_rate_min": 5, "ramp_rate_max": 100,
 "hold_time_min": 0, "hold_time_max": 25, "max_runtime": 25, "max_ramps": 2,
 "pressure_min": 1.5, "pressure_max": 3.15, "pressure_ramp_rate_max": 1,
 "...": "...",
 "injection_volume_range": null, "molsieve": null}
```

The keys of our server are those of `gc_automation.methods.limits.MethodLimits`
([limits.json](limits.md)). A file that does not load is 503: the server
never falls back to limits it read before. Another server may use its own
keys; the agent reads whatever this route returns, but the agent's
instructions and a setup's method checks are written for these keys.

### `GET /methods`

Query: `method_dir` (optional). The methods at the top level of the library:

```json
[{"name": "BRAN_RWGS_EmTr_2026", "format": "M"}, {"name": "AG_T100_P20", "format": "M"}]
```

`format` is `M` (a ChemStation `.M` folder) or `amx` (an OpenLab `.amx`
file) on our server; another server may report its own word. Methods in
subfolders, archives among them, are not listed. 400 when the server has no method
library (none in the request, none configured, or the folder is missing).

### `GET /methods/{name}/parameters`

Query: `method_dir`, `format` (both optional). The method's editable
parameters, read from its file:

```json
{"name": "BRAN_RWGS_EmTr_2026", "format": "M", "parameters": { ... }}
```

`parameters` on our server (every group; a GC without the part has an
empty list or null):

| Key | Shape | Meaning |
|---|---|---|
| `oven` | `{initial_temp, initial_hold, ramps: [{rate, final_temp, hold_time}]}` | the oven program |
| `columns` | `[{column, mode, flow: program}]` | each column, 1-based; `mode` is the carrier control mode, e.g. `CONSTANT_FLOW`, `RAMPED_FLOW`, `CONSTANT_PRESSURE`, `RAMPED_PRESSURE`; `flow` in mL/min |
| `inlets` | `[{inlet, pressure_bar: program, split_ratio, temperature}]` | each inlet, 1-based; `split_ratio` null when the inlet does not split |
| `aux_pressures` | `[{aux, pressure_bar: program}]` | each AUX pressure channel |
| `valves` | `[{valve, initial_state}]` | each valve's state at the start of a run: `ON`, `OFF` or `UNKNOWN` |
| `valve_events` | `[{time, position, value}]` | the run-time valve table: minutes, valve number, 1 on or 0 off |
| `gas_sampling_valve` | `{load_time, inject_time}` | the gas-sampling valve's LOAD and INJECT times, min |
| `injection_source` | string or null | `GC Valve` or `GC Injector` (ChemStation's words); null when unknown |
| `injection_volume` | number or null | the autosampler's volume in µL; null without one |

A `program` is `{initial_value, initial_hold, ramps: [{rate, final_value,
hold_time}]}`. Which of a column's flow and its inlet's pressure is the real
setpoint depends on the column's `mode`; the other is a value the GC software
derived (`packages/gc-automation/method_formats.md`).

| Status | When |
|---|---|
| 200 | the parameters |
| 404 | no such method. **The clients rely on this**: 404 means "does not exist" |
| 409 | the name exists in two formats; pass `format` |
| 422 | not a plain name, or an unknown `format` |
| 500 | the method exists but cannot be read; `detail` starts with `cannot read method` |
| 400 | no method library (as above) |

**Who reads it.** Before every injection the GC device reads the method's
parameters: a 404 fails the injection before anything runs, and the
parameters are recorded with the injection in Tiled
(`gc_method_parameters`). The gateway reads them for every method a run
names before the run starts, and runs the setup's method checks on them
then and before each injection. A 500 whose detail starts with `cannot read
method` becomes `method_unreadable` for the agent. The run card's estimate of
a run's end uses `oven`. The keys and shapes above are what the gateway's
method tool, the setup's checks and the agent's instructions expect; see
[Connect another GC](../lab/other-gc.md#the-method-read-back) for what a new
server must keep.

### `POST /methods`

Creates a new method from an existing one (the template), with edits. Never
changes an existing method.

```json
{"source": "BRAN_RWGS_EmTr_2026",
 "new_name": "AG_RAMP2",
 "oven": {"initial_temp": 35, "initial_hold": 1.3,
          "ramps": [{"rate": 15, "final_temp": 100, "hold_time": 1},
                    {"rate": 30, "final_temp": 150, "hold_time": 2}]},
 "inlet_pressures": [{"inlet": 1, "program": {"initial_value": 1.6, "initial_hold": 2,
                      "ramps": [{"rate": 1, "final_value": 2.5, "hold_time": 3}]}}],
 "valve_events": [{"time": 0.5, "position": 3, "value": 1},
                  {"time": 1.5, "position": 3, "value": 0}],
 "gas_sampling_valve": {"load_time": 0.2, "inject_time": 3.0}}
```

| Field | Type | Meaning |
|---|---|---|
| `source` | string, required | the template's name |
| `new_name` | string, required | the new method's name |
| `oven` | oven program or null | replaces the whole oven program |
| `column_flows` | `[{column, program}]` | replaces a column's flow program (mL/min) |
| `inlet_pressures` | `[{inlet, program}]` | replaces an inlet's pressure program (bar) |
| `inlet_split_ratios` | `[{inlet, split_ratio}]` | split vent flow / column flow |
| `inlet_temperatures` | `[{inlet, temperature}]` | a constant inlet temperature, degC |
| `aux_pressures` | `[{aux, program}]` | replaces an AUX channel's pressure program (bar) |
| `valve_events` | `[{time, value, position}]` or null | the whole run-time valve table; null keeps the template's, `[]` removes every event; `position` may be left out to keep the template's event's valve at the same index |
| `gas_sampling_valve` | `{load_time, inject_time}` or null | the gas-sampling valve's times |
| `injection_volume` | number or null | the autosampler's volume, µL |
| `method_dir` | string or null | the library; null means the server's default |
| `source_format` | string or null | `M` or `amx`, when the template exists in both (ChemStation-specific) |

Unknown fields are ignored by our server; the gateway's own model refuses
them before they are sent. A group left out keeps the template's values.

The answer is the new method's parameters, **read back from the file the
server wrote**, in the same shape as `GET /methods/{name}/parameters`:

```json
{"name": "AG_RAMP2", "format": "M", "parameters": { ... }}
```

The gateway compares every value it asked for with this read-back (equal
within 1e-9 for whole programs; within small tolerances for the flat `set`
targets, `gc_ophyd/method_factory.py`). A difference is `verify_failed` for
that method.

| Status | When |
|---|---|
| 200 | created; the read-back |
| 409 | a method of that name exists: methods are create-only |
| 422, `detail` `{"limit_violations": [...]}` | a value outside the limits; one string per violation; nothing was written |
| 422, `detail` a string | an edit the template cannot take: an index it does not have, a pressure on a flow-controlled column, a valve it does not switch, an edit that would change nothing on the instrument (e.g. gas-sampling-valve times on a method that injects with the autosampler); a `new_name` with no usable characters |
| 404 | no such template |
| 503 | the limits file does not load: nothing is written |
| 500 | the template cannot be loaded, or writing failed |
| 400 | no method library (as above) |

The rules a server must keep, on our server in `GCMethod.save_as`
(`packages/gc-automation/src/gc_automation/methods/editor.py`):

1. **Create-only.** An existing name is 409; a template is never changed.
2. **Every value is checked against the limits file, on the value actually
   written**, before the file is written. A violation writes nothing.
3. **The limits file is read again at every call.** One that does not load
   refuses with 503; there is no fallback.
4. **The answer is read back from the written file**, not echoed from the
   request.
5. **Edits stay inside the template's structure** (its control modes, the
   valves it switches); anything else is 422.

The gateway maps 409 to `exists`, 422 to `rejected` (with the violations),
and a read-back mismatch to `verify_failed`, per method; the agent sees one
status per method.

### `POST /methods/archive` (optional)

Moves every method but the named ones into one new subfolder,
`_archive_<label>`. `gc-agent fresh-start` calls it with the setup's
templates (`gc.templates:` in `setup.yaml`), so the agent of a new campaign
sees only those. Never the agent's action; nothing is deleted.

```json
{"keep": ["BRAN_RWGS_EmTr_2026"], "label": "2026-12-19-pub-1", "method_dir": null}
```

Answer: `{"folder": "_archive_2026-12-19-pub-1", "archived": ["AG_T100_P20.M", ...],
"kept": ["BRAN_RWGS_EmTr_2026.M"]}`.

| Status | When |
|---|---|
| 409 | a run is going on, or the subfolder exists; nothing moved |
| 422 | `keep` is empty, a name or the label is not plain, a kept method is not in the library; nothing moved |
| 500 | a method could not be moved; `detail` lists what was moved |

A server without this route answers 404 or 405; the fresh start then says to
move the methods by hand and carries on.

### `GET /dirs` (ChemStation-specific)

`{"method_dir": ..., "sequence_dir": ..., "data_dirs": [...]}`: ChemStation's
configured folders (`_METHPATH$`, `_SEQUENCEPATHS$`, `_DATAPATHS$`); 409
during a run. A help when bringing up a ChemStation GC; no client calls it.

## Who calls which route

| Route | Called by |
|---|---|
| `GET /health` | the GC device before each injection (`HTTPGCClient.ready`, through `RunContext.wait_for_gc`); the run when it builds its devices (`als_vials`, `instrument/gc.py`); `gc-agent doctor`; `gc-agent fresh-start` (waits until the server answers) |
| `POST /run` | the GC device (`HTTPGCClient.start`) |
| `GET /runs/{id}` | the GC device (`HTTPGCClient.poll`) |
| `GET /runs/{id}/result` | the GC device (`HTTPGCClient.fetch_result`) |
| `POST /runs/{id}/stop` | the GC device's `stop()`; `HTTPGCClient.start` when the vial is not echoed |
| `GET /limits` | `lab-agent-gate method limits` (the agent); `gc-agent doctor` |
| `GET /methods` | `lab-agent-gate method list`; `gc-agent doctor`; `gc-agent fresh-start` |
| `GET /methods/{name}/parameters` | the GC device before each injection (`GCDetector.set_method`); the run's check of every method it names; `method show`; `method create` (the template) |
| `POST /methods` | `lab-agent-gate method create` (`HTTPGCClient.create_method`, also through `gc_ophyd.method_factory.MethodSpace`) |
| `POST /methods/archive` | `gc-agent fresh-start` |
| `GET /runs/{id}/data`, `GET /dirs` | nobody; for people |

The GC device runs inside each run's process, in the setup's runner
container; the method tool, `doctor` and the fresh start run in the setup's
gateway container. The agent's container has no route to the GC server.

## What is ChemStation-specific

The API grew around Agilent GCs driven by ChemStation. These parts carry
that history; a server for another GC answers them in its own terms or
leaves them out:

- `GET /dirs` (ChemStation's registers).
- Windows paths in `data_dir`, `method_dir` and `data_path`, and
  `GC_PATH_MAP` on our server.
- `/health`'s idle `status` values (ChemStation's `AcqStatus$`).
- `als_vials` in ChemStation's numbering (turret position n is `100 + n`).
- `format` and `source_format`: `M` and `amx`.
- The method read-back's groups: the Agilent 7890 method's columns, inlets,
  AUX channels, valves, gas-sampling valve, and `injection_source` in
  ChemStation's words.
- The OpenAPI title, "GC ChemStation bridge".

## Our server's settings

Our ChemStation server reads its settings from the environment
(`gc_automation.server.build_default_app`); in GC-agent `gc-agent up` derives
them from the setup's `gc_server: chemstation:` block
([Connect an Agilent GC](../lab/agilent-chemstation.md)).

| Variable | Default | What |
|---|---|---|
| `GC_COMM_DIR` | `C:\cs_data\GC_bluesky` | the command folder shared with the ChemStation macro |
| `GC_PATH_MAP` | unset | for a server off the GC PC: `<ChemStation folder>=<local folder>` pairs, `;`-separated |
| `GC_METHOD_DIR` | `c:\cs_data\1\Methods` | the default method library, in ChemStation's naming |
| `GC_LIMITS_FILE` | the packaged `limits.json` | the limits file, read again at every `POST /methods` and `GET /limits` |
| `GC_ALS_VIALS` | unset | the autosampler vials, e.g. `101-116`; unset: no autosampler |
| `GC_START_TIMEOUT` | `60` | seconds for a run to start acquiring |
| `GC_SETTLE_CHECKS` | `3` | idle reads that confirm the GC is ready again |
| `GC_SETTLE_INTERVAL` | `10` | seconds between those reads |
| `GC_DONE_POLL` | `10` | seconds between completion checks |
| `GC_DATA_SETTLE` | `5` | seconds the run's files must stay unchanged before it is `done` |
| `GC_ALLOWED_IPS` | unset | client allowlist, comma-separated; others get 403 |
| `GC_REQUIRE_CIFS` | unset | `1`: `python -m gc_automation.serve` refuses to start unless the command folder and every mapped folder is an SMB mount |
