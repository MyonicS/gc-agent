# Connect another GC

GC-agent drives a GC only through one HTTP API, the
[GC server's API](../reference/gc-server-api.md). Everything after the
server (the GC device, Tiled, the gateway, the agent) is the same for every
GC. So connecting a GC that is not an Agilent GC with ChemStation means one
thing: a GC server for it. This page shows the two ways to get one, what is
hard about it (editing methods, and returning the raw data), the tests to
pass, and what else a new GC changes for the agent. For an Agilent GC with
ChemStation Edition, use our server instead:
[Connect an Agilent GC](agilent-chemstation.md).

## What GC-agent needs from a GC

A GC server must be able to:

1. **Run one injection of a named method** and say when it started, when
   its data is ready, and when the GC can take the next one.
2. **Return the raw traces** of a finished run, one per detector channel, as
   an HDF5 file in ChromStream's layout.
3. **List the method library and read a method's parameters** from its file,
   in degC, min, mL/min and bar.
4. **Create a new method from a template with edits**, refusing any value
   outside the limits file, and answer with the parameters read back from
   the file it wrote.
5. **Report its limits**, so the agent designs inside them.

The vendor software does the hardware control; the server is a translator
between this API and that software (its automation interface, macros,
command files, or the method files on disk).

### The API in brief

Eleven routes, JSON in and out (but `/result`, an HDF5 file). The full
contract, with every field: [the GC server's API](../reference/gc-server-api.md).

| Route | What it does |
|---|---|
| `GET /health` | `busy` (one run at a time, and not until the GC is ready again), the GC's status, the autosampler's vials |
| `POST /run` | start one injection of a method, by name; answers a `run_id` at once |
| `GET /runs/{id}` | the run's phase: `starting`, `running`, `done`, `error` or `stopped` |
| `POST /runs/{id}/stop` | abort the run |
| `GET /runs/{id}/result` | the finished run's raw traces, one per detector channel, as HDF5 |
| `GET /runs/{id}/data` | the run's data folder, in the GC software's naming |
| `GET /limits` | the limits every new method is checked against |
| `GET /methods` | the method library: the names that can be run |
| `GET /methods/{name}/parameters` | one method's parameters, read from its file (oven, columns, inlets, valves, ...) |
| `POST /methods` | a new method from a template with a few groups replaced, refused outside the limits; answers its parameters read back |
| `POST /methods/archive` | move the agent's methods out of the library (a fresh start) |

The parts that matter most are the **busy rule** (a run is `done` when its
data is complete, and the GC is busy until it can take the next one), the
**read-back** (the parameters of the file the server actually wrote, never
the request echoed), and the **refusals** (an unknown parameter group, a
value outside the limits, or a name that exists are errors, never a silent
skip). A server that answers these routes this way (`/runs/{id}/data` and
`/methods/archive` are optional) is all GC-agent needs.

### Newer GCs: expect a vendor SDK

The Agilent route works through ChemStation's macro language and the method
files on disk, because that is what ChemStation offers. Newer
chromatography data systems are usually driven through the vendor's own
SDK or automation interface instead: for example Agilent OpenLab CDS,
Thermo Chromeleon, Shimadzu LabSolutions or Waters Empower each ship one
(often a .NET or COM library on the GC PC, sometimes a REST service), and
many keep methods in a database rather than in files. Plan for that:

- **The server runs where the SDK runs**, usually a Windows service on the
  GC PC or a PC next to it, and answers the API over the lab network. Route
  (a) below, in any language the SDK supports (C# is common), is then often
  the shortest way.
- **The SDK decides how methods are made.** If it can copy a method and set
  values through calls, use that rather than editing files; the rules
  below still hold (create-only, only the groups asked for, the read-back
  from what the CDS stored).
- **Licences and versions.** An SDK may need a licence, a developer
  agreement or a matching CDS version; find out before you plan the server.
- **Raw data** may come out through the SDK as arrays, or as an export
  file (AIA/ANDI `.cdf` is a common neutral format); either way the server
  writes the HDF5 that `/result` returns.

An agent that helps you port can start from
[the brief for a coding agent](agent-brief.md).

```mermaid
flowchart LR
    subgraph gcagent["GC-agent (unchanged)"]
        device["GC device<br/>gc_ophyd.GCDetector"]
        gateway["gateway<br/>method tool, checks"]
    end
    subgraph server["your GC server"]
        api["HTTP API"]
        runs["run control"]
        methods["method library<br/>read, create, limits"]
        convert["raw data to HDF5"]
    end
    vendor["vendor software<br/>on the GC PC"]
    gc["GC"]
    device -- HTTP --> api
    gateway -- HTTP --> api
    api --> runs --> vendor --> gc
    api --> methods
    api --> convert
    vendor -. raw data files .-> convert
    vendor -. method files .-> methods
```

## Two ways to build the server

| | (a) Your own server | (b) Our server with your controller |
|---|---|---|
| What you write | a web server that answers the API, in any language | one Python class (the controller) and one function (raw data to HDF5) |
| Run control, the busy rule, one run at a time | you implement it | reused (`gc_automation.server.RunManager`) |
| Method list, read, create, limits, read-back | you implement it | reused, **only for Agilent `.M` and `.amx` method files** |
| Raw data to HDF5 | you implement it (ChromStream in Python, or any HDF5 library) | you write `to_hdf5` (the default reads an Agilent `.D` folder) |
| IP allowlist, folder mapping, archive route | optional | reused |
| Worked example | none yet | the simulated GC: `packages/gc-sim/src/gc_sim/controller.py` and `serve.py` |
| Fits | any GC | a GC whose methods are Agilent 7890-type `.M` folders or `.amx` files, driven by something other than ChemStation's macro |

**Why (b) is limited to Agilent method files.** `create_app` builds its
method routes on `gc_automation.methods.GCMethod`, which reads and writes
only Agilent's method XML inside a `.M` folder or an `.amx` package
(`packages/gc-automation/method_formats.md`). There is no hook to plug in
another method format. With another vendor's method files, `GET /methods`
lists nothing and `GET /methods/{name}/parameters` answers 404, so every
injection is refused before it starts. For those GCs, use (a). You can still
borrow from our code in Python: the limits loader and checks
(`gc_automation.methods.limits`: `load_limits`, `validate_oven`,
`validate_program`, `validate_valve_events`, ...), the program dataclasses
(`gc_automation.methods.model`), and the structure of `RunManager` in
`server.py`.

## The hard part: method editing

The agent never edits a GC's screen; it asks the server for new methods. A
new method is always made from a template the human validated, with a few
groups replaced (the oven program, an inlet pressure, the valve table, ...).
The server is the last line that keeps the GC inside its limits, so it must
be strict.

**Find out how your vendor stores a method first.** Is it a text, XML,
JSON or binary file? Does it carry a checksum or signature? Which values are
setpoints, and which are values the software derives and recalculates on
load (on Agilent GCs, the inlet pressure of a flow-controlled column)? Can
a method be loaded by name for a run? What we found for Agilent's two
formats is in `packages/gc-automation/method_formats.md`; it is a model for
the notes to write for yours.

Then keep these rules, which our server keeps in `GCMethod.save_as`
(`packages/gc-automation/src/gc_automation/methods/editor.py`):

1. **Create-only.** A new method gets a new name; an existing name is 409;
   a template is never changed. Store the method under exactly the
   `new_name` it was sent: GC-agent sends `AG_<name>` with a plain name and
   runs it by that name.
2. **Edit the file as little as possible.** Change only the values of the
   groups in the request, and leave everything else in the template as it
   was, byte for byte where you can. Our editor changes attributes in place
   and has tests that compare its output with methods saved by the vendor's
   software.
3. **Stay inside the template's structure.** An edit the template cannot
   take (a ramp, inlet or valve it does not have, another carrier control
   mode, a group the method does not use) is 422 with a plain sentence.
   Refuse an edit that would change nothing on the instrument, so the agent
   does not believe it changed something.
4. **Check the limits on the value actually written**, after any unit
   conversion and rounding, and before the file is written. A violation is
   422 with `{"limit_violations": ["...", ...]}`, one sentence per
   violation, and nothing is written.
5. **Read the limits file again at every request.** A file that does not
   load is 503. Never fall back to limits read before, nor to defaults.
6. **Answer with the read-back**: load the file you just wrote, and return
   its parameters in the same shape and units as `GET
   /methods/{name}/parameters`. The gateway compares each requested value
   with it (within 1e-9 for whole programs) and reports `verify_failed`
   otherwise. So if your instrument holds a value only in steps (0.1 degC,
   whole percents of a syringe), refuse a value off the step with 422;
   never round it silently.
7. **Units on the API are degC, min, mL/min and bar** (ramps per minute,
   injection volume µL). Convert only where you read and write the file.

Before the agent uses method editing, check each group on the instrument
with the operator, as we did for ours: create a method with one change and
check that only that value changed in the file; make the same change in the
vendor's software and compare the two files; load the method and run it once
under safe conditions. `packages/gc-automation/NEW_GC.md`, section 7, is our
checklist.

### The method read-back

`GET /methods/{name}/parameters` answers `{"name", "format", "parameters"}`.
The `parameters` groups our server returns are listed in the
[API reference](../reference/gc-server-api.md#get-methodsnameparameters).
For another GC:

- **Use the same key names and shapes** for every group your GC has. The
  gateway's method tool (`packages/lab-agent-gate/src/lab_agent_gate/instrument/methods.py`)
  sends only these groups and checks the read-back by these keys; the flat
  `set` targets (`gc_ophyd/method_factory.py`) edit `oven`, `inlets`,
  `aux_pressures` and `valve_events` in these shapes; and the agent's
  instructions describe them.
- **`oven` matters most.** The run card's estimate of a run's end reads
  the run length from it, and the agent's method development is written
  around oven programs.
- **Leave out the groups your GC does not have**, or return an empty list
  or null. A group the agent cannot edit is simply not offered: the server
  refuses it (422).
- **A setting outside these groups** (a detector temperature, a makeup
  flow) cannot be edited by the agent today. It needs a new group on both
  sides: the server's request body, the gateway's `NewMethod` model and
  read-back check in `instrument/methods.py`, the setup's checks if they
  read it, and the agent's `tools/methods.md`.
- **404 means "no such method"**, and the clients rely on it. A method that
  exists but cannot be read is 500 with a `detail` that starts with `cannot
  read method`.

## The other hard part: raw data

Each run's traces come back from `GET /runs/{run_id}/result` as one HDF5
file in ChromStream's layout. The
[API reference](../reference/gc-server-api.md#the-result-hdf5-file) lists
the minimum: one group per detector channel, one injection each, retention
time in minutes and evenly spaced, the column names `Time` and `Signal`,
and the injection time from the instrument's clock.

1. **Find a raw export.** Most vendor software can write each run's
   traces as CSV, AIA/netCDF (ANDI) or its own binary format. Prefer the
   full-rate trace of every detector over an integrated report: the agent
   writes its own peak processing.
2. **Know when the data is complete.** The run is `done` only when every
   channel's file is written. Our server waits until the run's files have
   stayed unchanged for a few seconds and no signal file is empty; over a
   network share a file can stay at 0 bytes during the whole run.
3. **Convert it** with ChromStream (a Python sketch is in the API
   reference) or any HDF5 library, and check it with
   `gc_ophyd.parsing.load_experiment_hdf5(payload)`.
4. **Name the channels** as your GC names its signals, and write the names
   into the setup's [GC skill](gc-skill.md), with what each detector sees.

ChromStream reads Agilent `.D` folders itself
(`Experiment.add_mult_chromatograms`); check its documentation for other
formats before writing a parser.

## Route (a): your own server

Implement the required routes of the
[API reference](../reference/gc-server-api.md#at-a-glance): `GET /health`,
`POST /run`, `GET /runs/{run_id}`, `POST /runs/{run_id}/stop`, `GET
/runs/{run_id}/result`, `GET /limits`, `GET /methods`, `GET
/methods/{name}/parameters` and `POST /methods`. `POST /methods/archive` is
optional (without it, a fresh start asks the operator to move the methods by
hand). The behaviours the clients depend on:

- `POST /run` answers at once with a `run_id`; a second run while busy is 409.
- `/health`'s `busy` stays `true` from the start of a run until the GC can
  take the next one, not only until the data is out.
- A run that does not start acquiring in time is stopped by the server and
  ends as `error`, so that no run goes on unwatched.
- `phase` is one of `starting`, `running`, `done`, `error`, `stopped`; the
  device waits through any other value until its timeout.
- The vial is echoed in `/run`'s answer, and a vial is refused on a GC
  without an autosampler.
- `GET /methods/{name}/parameters` is 404 for a method that does not exist.

Run it on the lab PC as a service of its own, or on the GC PC, where the
setup's gateway and runner containers can reach it (their network,
`lab_net`, is an ordinary Docker bridge with access to the lab network).

## Route (b): our server with your controller

`gc_automation.server.create_app` builds the whole API around a
**controller**: the object that talks to the GC. Our ChemStation server
passes `GCController` (`packages/gc-automation/src/gc_automation/controller.py`);
the simulator passes `SimController`. Nothing in the code declares the
controller's interface; it is what `RunManager` in `server.py` calls:

| Member | When it is called | What it must do |
|---|---|---|
| `status()` | `GET /health` while idle | Return the GC's status as an enum member; `/health` reports its `.value`. Use the members of `gc_automation.status` (`AvailStatus.PRERUN` when ready, `ErrorStatus.NORESPONSE` when the GC does not answer, ...), which `gc-agent doctor` understands. |
| `switch_method(name, method_dir)` | at the start of each run, in the run's thread | Load the method `name` from `method_dir` (None: your default). Raise if the GC did not load exactly that method (`gc_automation.controller.MethodSwitchError`): ChemStation silently keeps the old method for a wrong name, and other software may too. |
| `set_vial(vial)` | after `switch_method`, only when the run names a vial | Select the vial and read it back; raise `VialError` if it did not take. |
| `start_run(data_dir, data_file_name)` | after that | Start the injection. `data_dir` is the run's experiment folder in the GC software's naming, `data_file_name` the run id. The run's data must appear as a **new folder whose name ends in `.D`** inside that folder (as the server sees it): the server finds the run's data by looking for it. |
| `start_timeout` | attribute | Seconds a run may take to start acquiring; named in the error message. |
| `wait_until_started(timeout=...)` | after `start_run`, again and again with about 1 s, so that a stop is seen in between, for `start_timeout` in all | Block until the GC is acquiring; `True`, or `False` on timeout. If it never is, the server calls `stop_run()` and the run ends as `error`. |
| `last_error()` | when the run did not start | A string for the error message, or `""`. |
| `wait_until_acquired(timeout=...)` | once started, in the same way, for the run's `timeout_s` in all | Block until acquisition ended; `True`, or `False` on timeout (at the last, the run ends as `error`). |
| `wait_until_done(timeout=...)` | after the data is complete | Block until the GC is ready for the next run; `True`, or `False` on timeout. The server is busy (`finishing`) meanwhile. |
| `stop_run()` | in the run's thread: after `POST /runs/{id}/stop`, and when a run did not start | Abort the run. |
| `chemstation_dirs()` | `GET /dirs` only | An object with `method_dir`, `sequence_dir`, `data_dirs`; `gc_automation.controller.ChemStationDirs` will do. |

An exception from any of these ends the run as `error`, with the
exception's type and message as the run's `message`.

Then build the app, as `packages/gc-sim/src/gc_sim/serve.py` does:

```python
from gc_automation.server import create_app

app = create_app(
    controller,                      # your controller
    limits_file="limits.json",       # read again at every POST /methods and GET /limits
    method_dir="/path/to/methods",   # the default method library (Agilent .M or .amx)
    to_hdf5=my_result_bytes,         # (local path of the run's .D folder, run id) -> HDF5 bytes
    data_settle_s=5.0,               # seconds the .D folder must stay unchanged; 0 if written at once
    als_vials=None,                  # the autosampler's vials, or None
    paths=None,                      # a PathMap when the server reaches the GC PC's folders by another name
    allowed_ips=None,                # a client allowlist, or None
)
```

and serve it with uvicorn. A sketch of a controller, to fill in:

```python
from gc_automation.controller import ChemStationDirs, MethodSwitchError
from gc_automation.status import AvailStatus, ErrorStatus, Status

class MyController:
    start_timeout = 300.0            # seconds for a run to start acquiring

    def status(self) -> Status: ...
    def switch_method(self, name: str, method_dir: str | None = None) -> None: ...
    def set_vial(self, vial: int) -> None: ...
    def start_run(self, data_dir: str, data_file_name: str) -> None: ...
    def wait_until_started(self, timeout: float | None = None) -> bool: ...
    def last_error(self) -> str: ...
    def wait_until_acquired(self, timeout: float, poll: float | None = None) -> bool: ...
    def wait_until_done(self, timeout: float, poll: float | None = None) -> bool: ...
    def stop_run(self) -> None: ...
    def chemstation_dirs(self) -> ChemStationDirs: ...

def my_result_bytes(data_path: str, run_id: str) -> bytes:
    """Read the run's raw export from data_path; return ChromStream HDF5 bytes."""
```

`SimController` is the worked example: it computes the run in `start_run`,
writes `result.h5` into `<data_dir>/<run id>.D/`, answers every wait at once,
and its `result_bytes` returns that file. A real controller blocks in the
waits and polls the GC.

## Connect it to GC-agent

In the setup's folder ([The setup folder](setup-folder.md)), name the server
as external and give its address in the GC's device file:

=== "setup.yaml"

    ```yaml
    schema: 3
    name: my-gc
    description: My GC (vendor, model), its detectors and columns in a few words
    operator: <the chat user who gets questions and alerts>
    gc:
      device: gc
      skill: gc/
      expected_injection_s: 900       # one injection's cycle: the run plus the cool-down
      templates: [MY_TEMPLATE]        # the methods a fresh start keeps
    gc_server: external               # reached only at the address in devices/gc.yaml
    tiled: own
    devices:
      gc: devices/gc.yaml
    safe_state: {}
    checks: []
    plans: [injections]
    strategies: [standard]
    ```

=== "devices/gc.yaml"

    ```yaml
    type: GCDetector
    name: gc
    base_url: http://192.0.2.10:8000  # your GC server, as the gateway's container reaches it
    method: MY_TEMPLATE               # the default method; each injection sets its own
    method_dir: null                  # optional: passed through to your server
    data_dir: D:\GCData\Automation    # passed through to your server as POST /run's data_dir
    instrument: My GC (vendor model)
    timeout_s: 3600                   # the longest one run may take, on the server
    poll_period: 5.0                  # seconds between GET /runs/{id}
    minutes_per_chunk: 1.0
    layout: per_injection             # methods vary between injections
    ```

- The gateway adds the Tiled address and key, and the campaign's name
  (`experiment_name`), when it builds the device: the device file holds the
  hardware only.
- `gc-agent up` starts no GC server for `gc_server: external`; start yours
  yourself.
- The sandbox check adds `base_url`'s host and port to the addresses the
  agent must not reach, without anyone typing it.
- **Limits.** With `gc_server: external`, `gc-agent up` does not hand the
  setup's `limits.json` to your server (it does for our ChemStation server
  and the simulator). Your server keeps its own limits file. The setup's
  `limits.json` is read by the setup's method checks, and only when
  `checks:` names one.

Then check the links with `gc-agent doctor my-gc` (with the human: it asks
the server for its limits, its method list, and the GC's status), and run
one injection by hand before the agent does ([First checks](first-checks.md)).

## Tests to pass

Run each with `uv run pytest <path> -n0` from the repository's root.
They need no instrument.

| Test file | What it shows | For |
|---|---|---|
| `packages/gc-sim/tests/test_sim_server.py` | a controller of its own behind `create_app`, driven over HTTP as a client would: create a method, run it, read the HDF5 as the device reads it | route (b): copy its `client_for` and `run` helpers for your controller |
| `packages/gc-automation/tests/test_gc_server.py` | the run lifecycle on our server with a stand-in for ChemStation (`tests/fake_macro.py`): busy 409, `done` while the oven cools, the vial rules, a run that does not start, the IP allowlist | the behaviours a server must have; route (a) can port these to its own server |
| `packages/gc-automation/tests/test_method_endpoints.py` | the method routes: list, read-back, create, 409 on an existing name, 422 on a violation with nothing written, 503 on an unreadable folder, the archive | the method rules |
| `packages/gc-automation/tests/test_parsing.py` | ChromStream HDF5 bytes read back with the traces intact | your `to_hdf5` |
| `packages/gc-ophyd/tests/test_gc_client.py` | what the HTTP client sends and how it reads each answer (404 as "no such method", the vial echo, `busy`) | what your server's answers must look like |
| `packages/gc-ophyd/tests/test_device_method.py`, `test_store.py` | the GC device and the Tiled stores, with a replayed run | that your channels store in both layouts |
| `packages/lab-agent-gate/tests/test_methods.py` | the gateway's method tool against our server, in process | the read-back check |

Then the whole suite: `uv run pytest` (about 30 s).

There is no conformance test that runs against a server at a URL. Until
there is, write one for your server in the style of `test_sim_server.py`:
build your app (or point `httpx` at it), drive it with
`gc_ophyd.gc_client.HTTPGCClient` (start, poll, ready, fetch the result,
read the parameters, create a method), and load the result with
`gc_ophyd.parsing.load_experiment_hdf5`.

## What else changes for the agent

The server is only half of a new GC. The agent learns the instrument from
the setup's files:

- **The GC skill**, `setups/<setup>/gc/SKILL.md`: the channels (with the
  names your HDF5 uses), columns, sample path, what each method parameter
  does on this GC, couplings and risks, and what is unconfirmed. The agent
  reads it before every campaign. [Describe your GC to the agent](gc-skill.md).
- **Limits**: what the server enforces and `GET /limits` shows. Set by the
  human, from the weakest part in the oven and the vendor's limits.
  [Limits and method checks](limits-and-checks.md), [limits.json](../reference/limits.md).
- **`expected_injection_s`** in `setup.yaml`: one injection's cycle, the
  run plus the time until the GC is ready again. The run card's estimate of
  a run's end uses it until the run has measured the time between two
  injections, it is recorded in each run's sidecar, and the agent's
  instructions tell it to budget with it.
- **`gc.templates`**: the validated methods the agent starts from, and the
  ones a fresh start keeps in the library.
- **`checks:`** start empty. The one check today, `molsieve_window`, is for
  a molsieve column behind a switching valve (one of our GCs).
- **`strategies:`** `standard` needs nothing special; `valves` needs a
  switching valve.
- **The agent's instructions** for methods
  (`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/methods.md`,
  `devices/gc.md`) describe the parameter groups of our Agilent GCs. If your
  GC has fewer, the agent finds out from `method show` and the refusals;
  review those two files when a group differs in meaning.

