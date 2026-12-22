# The GC server

A FastAPI server that drives one Agilent GC through ChemStation and serves
its methods and raw traces over HTTP (API version 0.6). The ophyd device
(`gc_ophyd.GCDetector`) and the agent's gateway are its clients.

```
client ──HTTP──> FastAPI (uvicorn) ── GCController ── cmd/reply files ── gc_talk.mac ── ChemStation ── GC
```

## Where it runs

- **On the lab host (normal since 2026-10, ADR-0011).** The GC PC runs only
  ChemStation and the `gc_talk.mac` macro, and shares its command, data and
  method folders over SMB. The server runs from this repo on the host, with
  `GC_PATH_MAP` mapping ChemStation's folder names to the mounts, and listens
  on `127.0.0.1`, one server per GC, each on its own port. Never run two
  servers for one GC: they would drive one ChemStation.

Bringing up a new GC: [`NEW_GC.md`](NEW_GC.md).

## Runs

| Method | Path | What |
|---|---|---|
| GET | `/health` | `{ok, busy, status, als_vials}`; `status` is the live `AcqStatus$` when idle, the run's phase during a run, `finishing` while the GC gets ready again after it |
| GET | `/dirs` | ChemStation's method, sequence and data folders |
| POST | `/run` | start a run; returns `{run_id, phase, vial}` at once |
| GET | `/runs/{run_id}` | `{phase, method, vial, data_path, message}` (cached, no instrument call) |
| POST | `/runs/{run_id}/stop` | abort (`StopMethod`) |
| GET | `/runs/{run_id}/data` | `{data_path}` once the run is `done` |
| GET | `/runs/{run_id}/result` | the raw traces once `done`: a ChromStream HDF5 file |

`POST /run`:

```json
{"method": "BRAN_RWGS_EmTr_2026",
 "data_dir": "C:\\cs_data\\1\\Data\\Automation",
 "experiment_name": "my_campaign",
 "label": "blank",
 "timeout_s": 1800}
```

- Data lands in `<data_dir>\<experiment_name>\<run_id>.D`. The server makes
  the experiment folder; `label` builds a readable, unique `run_id`
  (`blank-20261022-143022`), which is also the `.D` name.
- On a GC with an autosampler (`GC_ALS_VIALS` set) every run names a
  `vial`; on one without, a vial is refused (422). The server sets the vial
  after loading the method and reads it back before starting.
- Phases: `starting → running → done` (or `error`, `stopped`). One run at a
  time: a second `/run` while busy is 409.
- A run counts as started only at `AcqStatus$` `RUN`. If that does not
  happen within `GC_START_TIMEOUT`, the server sends `StopMethod` and reports
  an error, so that no run goes on unwatched.
- A run is `done` (since 0.7) as soon as its acquisition ended and its data
  is complete: two reads `GC_SETTLE_INTERVAL` apart show a status other than
  `RUN` (an error status such as `NORESPONSE` never counts), and the `.D`'s
  files have stayed unchanged for `GC_DATA_SETTLE` with no empty `.ch`. Over
  SMB a `.ch` is empty during the whole run and complete at its end (the
  liquid GC, 2026-11-23). `/result` works from then on.
- After `done` the server stays busy while the GC gets ready again (the oven
  cooling down, and on Bran the gas-sampling valve's cycle ending when it
  outlasts that: `NOTREADY`, then `PRERUN`; three idle reads 10 s apart
  confirm it): `/health` says `busy: true, status: "finishing"`, `/run` is
  409. A client waits for `busy: false` before its next run, so ChemStation
  never gets a run while it is not ready. On the liquid GC this gives the
  data about 4 min earlier with `AG_B2D_C90`.

`GET /runs/{run_id}/result` parses the run's `.D` with ChromStream and
returns its HDF5 (`application/octet-stream`). The layout is ChromStream's;
read it with `chromstream.parse_experiment_hdf5`. 409 if the run is not
done, 500 if parsing fails.

## Methods

Method editing is file I/O on the method library; it never talks to
ChemStation. Details of the formats: [`method_formats.md`](method_formats.md).

| Method | Path | What |
|---|---|---|
| GET | `/limits` | the limits the server enforces (reads the limits file again) |
| GET | `/methods` | the methods in the library (`.M` folders, `.amx` files) |
| GET | `/methods/{name}/parameters` | one method's editable parameters, read back from the file |
| POST | `/methods` | create a new method from a template, with edits |
| POST | `/methods/archive` | an operator's action: every method but the named ones into one new subfolder (a fresh start) |

`POST /methods` takes the template (`source`), the `new_name`, and any of:
`oven`, `column_flows`, `inlet_pressures`, `inlet_split_ratios`,
`inlet_temperatures`, `aux_pressures`, `valve_events` (the whole run-time
table), `gas_sampling_valve`, `injection_volume` (µL, an autosampler GC
with an `injection_volume_range` in its limits file only; since 0.8).
Pressures are in bar (ADR-0010).

- **Create-only:** an existing name is 409; templates are never changed.
- **Every save is checked against the limits file** (`GC_LIMITS_FILE`), on
  the value actually written. A violation is 422 with the list of
  violations. With a `molsieve` block (Bran), every save is also checked
  against the molsieve window rule (ADR-0014).
- The limits file is read again at every `POST /methods` and `GET /limits`,
  so an operator's edit takes effect without a restart. A file that does not
  load refuses (503); the server never falls back to limits it read before.
- An edit that is structurally impossible (a missing ramp, a valve the
  template does not switch, a pressure on a flow-controlled column) is 422.
- The response is the new method's parameters, read back from the written
  file.

`POST /methods/archive` takes `keep` (the methods that stay, the setup's
`gc.templates:`) and a `label`, and moves every other method into a new
subfolder `_archive_<label>`; `GET /methods` lists the top level only, so
the agent sees the kept ones alone. Nothing is deleted. Refused with nothing
moved: while a run goes (409), an empty `keep`, a kept method not in the
library, a name or label that isn't a plain name (422), a subfolder that
exists (409). It is an optional part of the API (0.6): GC-agent's
`gc-agent fresh-start` calls it from the setup's gateway container, never
through the agent's routes; with a server without it, the step is done by
hand. Since 0.6 a method name anywhere is a plain name (`[A-Za-z0-9_.-]`),
so nothing in a subfolder can be named.

Each GC has its own limits file in its setup, `setups/<setup>/limits.json`
(`setups/limits.md`); its `_comment` says which keys are safety limits.

## Settings (environment)

| Variable | Default | What |
|---|---|---|
| `GC_COMM_DIR` | `C:\cs_data\GC_bluesky` | the command/reply folder shared with `gc_talk.mac` |
| `GC_PATH_MAP` | (unset) | only for a server off the GC PC: `<ChemStation folder>=<local path>;...` for the data and method folders |
| `GC_METHOD_DIR` | `c:\cs_data\1\Methods` | the method library, in ChemStation's name |
| `GC_LIMITS_FILE` | the packaged `limits.json` | this GC's limits for generated methods |
| `GC_ALS_VIALS` | (unset) | autosampler vials a run may name, e.g. `101-116`; only on a GC with an autosampler |
| `GC_START_TIMEOUT` | `60` | seconds for a run to reach `RUN`; with an autosampler or a long cool-down, more |
| `GC_SETTLE_CHECKS` | `3` | idle reads that confirm the GC is ready again after a run |
| `GC_SETTLE_INTERVAL` | `10` | seconds between those reads |
| `GC_DONE_POLL` | `10` | seconds between completion polls |
| `GC_DATA_SETTLE` | `5` | seconds a finished run's `.D` files must stay unchanged before it is `done` |
| `GC_ALLOWED_IPS` | (unset) | client IP allowlist, comma-separated; others get 403 |
| `GC_REQUIRE_CIFS` | (unset) | `1`: `python -m gc_automation.serve` refuses to start unless `GC_COMM_DIR` and every local folder of `GC_PATH_MAP` is an SMB mount (`mounts.py`) |

In GC-agent the server is a service of its setup's compose project
(`compose.yaml` here, ADR-0011): `gc-agent up` derives these from the setup's
`gc_server: chemstation:` block in `setup.yaml`, and starts it with `python -m
gc_automation.serve --host 0.0.0.0 --port 8000` and `GC_REQUIRE_CIFS=1`: the
GC PC's folders are the host's SMB mounts (fstab, a lab step), and a share
that didn't mount would be an empty local folder, where ChemStation never
sees a command.

## Without ChemStation

`scripts/fake_chemstation.py` runs the same command/reply loop as
`gc_talk.mac` as a plain Python process, so the whole server and client
path can run on any machine:

```bash
uv run python scripts/fake_chemstation.py /tmp/gc_comm --run-seconds 15
GC_COMM_DIR=/tmp/gc_comm GC_SETTLE_INTERVAL=1 GC_DONE_POLL=1 \
  uv run python -m uvicorn gc_automation.server:build_default_app --factory --port 8000
```

`tests/test_gc_server.py` runs the HTTP flow against `FakeMacro`, a
ChemStation stand-in: health, the run lifecycle, 409 when busy, the vial
rules, the IP allowlist.

## First-contact issues

| Symptom | Fix |
|---|---|
| `/health` status `MALFORMED` | a new `AcqStatus$` string: add it to `status.py` |
| a run goes `running` and never `done` | the GC's "acquiring" string is not in the right category in `status.py` |
| a run errors with "did not start acquiring" | `GC_START_TIMEOUT` too short for the oven cool-down or the autosampler's washes |
| the server refuses to start on the host | a share is not mounted (`python -m gc_automation.serve` checks the folders named in `GC_REQUIRE_CIFS`) |
