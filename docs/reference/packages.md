# The packages

GC-agent is one uv workspace of eight Python packages under `packages/`
([ADR-0001](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0001-uv-workspace.md)). This page lists
each one: what it does, its main modules, the commands it installs, the
other packages it needs and where its own README is. The packages follow
the data: the GC server drives the instrument, the ophyd devices turn it
into Bluesky devices, `lab-agent-gate` puts the safety gateway, the runner
and the operator's command around them, and `pi-bridge` and `gc-agent-web`
connect the agent and the operator.

## At a glance

| Package | What it is | Commands it installs | Runs as |
|---|---|---|---|
| [`gc-automation`](#gc-automation) | The GC server: drives an Agilent GC through ChemStation and serves its methods and raw traces over HTTP | none (`python -m gc_automation.serve`) | the `gc-server` service of a setup with `gc_server: chemstation:` |
| [`gc-sim`](#gc-sim) | A simulated GC behind the same HTTP API | `gc-sim` | the `gc-sim` service of a simulated setup |
| [`gc-ophyd`](#gc-ophyd) | The GC as an ophyd detector; raw traces into Tiled; the method factory | none | a library, inside the gateway and each run |
| [`ophyd-opc-devices`](#ophyd-opc-devices) | ophyd devices over OPC-DA: the mass flow controller (MFC) | none | a library, inside each run |
| [`lab-agent-gate`](#lab-agent-gate) | The trusted side: gateway, runner, safety checks, LLM proxy, read-only Tiled proxy, the agent's command and the operator's command | `lab-agent-gate`, `gc-agent` | the `gateway`, `runner`, `watchdog`, `llm-proxy` and `tiled-ro` services; `gc-agent` on the lab PC |
| [`pi-bridge`](#pi-bridge) | Runs the agent (pi) and lets the page and the terminal chat talk to it | `pi-bridge` | the `agent` service |
| [`gc-agent-web`](#gc-agent-web) | The web interface: its backend and its React frontend | `gc-agent-web` | the `gc-agent-web` service of the lab project, behind Caddy |
| [`gc-dash`](#gc-dash) | A read-only dashboard in the terminal | `gc-dash` | on the lab PC, `uv run gc-dash` |

How these services fit together in a setup: [The system](../concepts/overview.md)
and [The setup's containers](../agent/container.md). Every command and its
flags: [The `gc-agent` command](command.md).

## How they depend on each other

The arrows are the runtime dependencies in each package's `pyproject.toml`
(`[project] dependencies`). Dependencies used only by a package's tests
(`[dependency-groups] dev`) are left out of the graph and listed under each
package below.

```mermaid
flowchart LR
    web[gc-agent-web] --> bridge[pi-bridge]
    web --> gate[lab-agent-gate]
    web --> dash[gc-dash]
    dash --> gate
    dash --> ophyd[gc-ophyd]
    dash --> opc[ophyd-opc-devices]
    gate --> ophyd
    gate --> auto["gc-automation[server]"]
    gate -.->|imports, not declared| opc
    sim[gc-sim] --> auto
```

- `gc-automation`, `gc-ophyd`, `ophyd-opc-devices` and `pi-bridge` need no
  other package of the workspace at run time. `gc-automation` keeps it that
  way on purpose, so it can be deployed on its own as a GC server for any
  client.
- `lab-agent-gate` imports `ophyd_opc_devices` when it builds an MFC
  (`instrument/devices.py`) but does not list it as a dependency. It works
  because `uv sync --all-packages` and the image install every member.
- The image `gc-agent` holds every package except `gc-sim`; the image
  `gc-sim` holds the same plus `gc-sim` (`deployment/Dockerfile`).

Two build backends are in use: `gc-ophyd`, `ophyd-opc-devices` and
`lab-agent-gate` build with setuptools (the first two with the code at the
package's top level, `gc_ophyd/` and `ophyd_opc_devices/`); the others with
`uv_build` and a `src/` folder.

## gc-automation

Drives an Agilent GC (ChemStation Edition, 7890) from Python: lists and
creates methods, starts runs, reports their progress and returns each run's
raw traces as a ChromStream HDF5 file. It talks to ChemStation through
files: the server writes a command into a shared folder, the macro
`gc_talk.mac` running inside ChemStation on the GC PC executes it and writes
a reply. The server runs on the lab PC and reaches the GC PC's folders over
SMB ([ADR-0011](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0011-gc-server-off-the-gc-pc.md)), or
on the GC PC itself.

| Module | What |
|---|---|
| `backend.py` | the client for the file-based command and reply bridge |
| `controller.py` | `GCController`: runs, status and completion, on top of the bridge |
| `status.py` | ChemStation's acquisition states and their parsing |
| `server.py` | the FastAPI app (`create_app`, `build_default_app`), its settings from the environment |
| `serve.py` | `python -m gc_automation.serve`: starts the server; with `GC_REQUIRE_CIFS=1` refuses unless the GC PC's folders are SMB mounts |
| `mounts.py` | checks that a folder is an SMB mount |
| `parsing.py` | an Agilent `.D` folder to ChromStream HDF5 |
| `methods/editor.py` | new methods from a template, inside the limits |
| `methods/model.py` | typed views of the editable method parameters |
| `methods/limits.py` | the hard limits for generated methods, and their checks (see [`limits.json`](limits.md)) |
| `methods/flows.py` | the column flow the GC computes for a capillary column at a pressure |
| `methods/amx.py` | unpack, repack and verify OpenLab `.amx` method files |
| `methods/limits.json` | the packaged default limits, used when no limits file is named |

Other files: `macros/gc_talk.mac` and `macros/user.mac` (installed in
ChemStation on the GC PC), `scripts/fake_chemstation.py` (the macro's loop
as a Python process, to run the server without an instrument),
`scripts/smoke_test.py`, and `compose.yaml` (the `gc-server` service that a
setup's compose project includes).

**Entry points:** `python -m gc_automation.serve --host H --port P`;
`uvicorn gc_automation.server:build_default_app --factory`;
`python -m gc_automation.methods.amx unpack|pack|verify`.
**Depends on:** no workspace package. The extra `server` adds FastAPI,
uvicorn and ChromStream; the bridge and controller alone use the standard
library only.
**Docs:** `packages/gc-automation/README.md`, `SERVER.md` (the HTTP API and
its settings), `NEW_GC.md` (bringing up another GC), `method_formats.md`
(the `.M` and `.amx` formats), `AGENTS.md` (design notes and confirmed
instrument facts). The API in this site: [The GC server's API](gc-server-api.md).

## gc-sim

A GC server that answers like a two-detector on-line GC for permanent gases
and light hydrocarbons, but computes each chromatogram from a physical model
and returns it at once. It is `gc-automation`'s own `create_app` with a
simulated controller, the real GC's method templates and its limits, so
methods are created and refused as on the real instrument
([ADR-0015](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0015-simulated-gc-behind-the-server-api.md)).
Everything after the server (the GC device, Tiled, the gateway, the agent)
is unchanged. How it works and how well it matches: [The simulator](../concepts/simulator.md).

| Module | What |
|---|---|
| `serve.py` | `gc-sim serve`: the simulated GC on a port, its method library and runs in one folder |
| `controller.py` | `SimController`: what `GCController` does for the real GC, with each run computed |
| `config.py` | the simulator's settings, one YAML file (`config/bran.yaml`, the fitted model) |
| `method.py` | a method's oven, pressure and valve programs as functions of time |
| `model.py` | the physics: each compound's retention, peak width and area |
| `traces.py` | from peaks to the two detector traces |
| `result.py` | a simulated run as the real server returns one: ChromStream HDF5 |
| `methods/` | the method templates the library starts from (package data) |

Other folders: `fit/` (the scripts that fit the model to the real GC's raw
data, `fit/reproduce.py` runs them in order), `docs/` (`model.md`, the
model with its equations; `performance.md`, how close it is, with figures),
`notebooks/demo.ipynb` (a demo with nothing else running), and
`compose.yaml` (the `gc-sim` service a simulated setup's compose project
includes).

**Entry points:** `gc-sim serve --limits FILE [--dir DIR] [--host H]
[--port P] [--config FILE] [--seed N]` (default `127.0.0.1:8031`; the
limits file is required, the simulator never picks one itself).
**Depends on:** `gc-automation[server]`. Tests also use `gc-ophyd`.
**Docs:** `packages/gc-sim/README.md`.

## gc-ophyd

The GC's data path in Bluesky. `GCDetector` is an ophyd detector:
`trigger()` starts one injection through the GC server, the raw traces go
to Tiled, and the event holds scalars and a reference to them
([ADR-0002](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0002-gc-chromatogram-data-path.md),
[ADR-0004](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0004-gc-raw-storage-dual-layout.md)). It
also holds the method factory that turns named parameters into a method on
the GC server.

| Module | What |
|---|---|
| `gc_device.py` | `GCDetector`: one injection per `trigger()`; raw traces to Tiled, scalars into the event |
| `gc_client.py` | `HTTPGCClient` (the real GC server) and `ReplayGCClient` (replays a `.D` folder at once, for tests) |
| `store.py` | the raw stores in Tiled, stacked or one per injection |
| `reading.py` | the one way to read raw traces back (`get_trace`, `get_trace_metadata`, `get_window`), whatever the layout |
| `method_factory.py` | flat named parameters to method edits, `POST /methods`, and the read-back check |
| `parsing.py` | ChromStream HDF5 to per-channel arrays and metadata |
| `config.py` | `load_device`: a device from its YAML file (`setups/<setup>/devices/gc.yaml`; see [setup.yaml and device files](setup-yaml.md)) |

`dummy_data/264547.D` is an example Agilent run that the tests replay.

**Entry points:** none.
**Depends on:** no workspace package (Bluesky, ophyd, Tiled, ChromStream,
httpx).
**Docs:** `packages/gc-ophyd/README.md`, `AGENTS.md` (the rules for changing
the data path).

## ophyd-opc-devices

ophyd devices for hardware that only speaks OPC-DA, a Windows-only
protocol. The devices run on Linux and reach the OPC server through an
OpenOPC2 gateway on the Windows PC. One device type is built: the mass flow
controller.

| Module | What |
|---|---|
| `opc/signal.py` | `OpcSignalRO` and `OpcSignal` (like ophyd's `EpicsSignalRO` and `EpicsSignal`), `OpcConnectionManager`; `OpcWriteRefused` when the OPC server rejects a write |
| `devices/mfc.py` | `MassFlowController`: setpoint and readback signals; a value outside its limits is refused before anything is written (`check_value`) |
| `config.py` | `load_device`: a device from its YAML file (`setups/<setup>/devices/*.yaml`) |

**Entry points:** none.
**Depends on:** no workspace package (Pyro5, ophyd). It talks to the
OpenOPC2 gateway over Pyro5 and doesn't use the `openopc2` package.
**Docs:** `packages/ophyd-opc-devices/README.md`, `AGENTS.md`. How to
connect gas devices: [Gas devices](../lab/gas.md).

## lab-agent-gate

The trusted side of the system. Everything that decides whether the
instrument may act is here, and so is everything the operator runs.

| Module | What |
|---|---|
| `gc_agent.py` | `gc-agent`, the operator's command for every setup |
| `deploy.py` | `gc-agent up`, `down`, `status`, `logs`, `compose`, `chat`: thin wrappers over `docker compose` |
| `images.py` | which commit a setup runs and how its images are built |
| `lab.py` | the lab folder and `lab.yaml` ([The lab folder](lab-folder.md)) |
| `manifest.py` | a setup's `setup.yaml` ([setup.yaml and device files](setup-yaml.md)) |
| `settings.py` | the settings in effect: the saved copy a setup's containers read |
| `settings_schema.py` | what each settings key means, for the page's settings form |
| `llm_config.py` | `models.toml`: backends and models by short name ([lab.yaml and models.toml](settings.md)) |
| `llm_proxy.py` | the LLM reverse proxy: the agent's only route to the models |
| `tiled_ro.py` | the read-only Tiled proxy: the agent's only way into Tiled |
| `pi_config.py` | pi's `models.json` and `settings.json`, from the agent's view of `models.toml` |
| `server.py` | the gateway's HTTP app, on a unix socket |
| `client.py` | a Python client for the gateway |
| `cli.py` | `lab-agent-gate`, the command the agent runs |
| `config.py` | the gateway's configuration: a setup in the lab folder, or environment variables |
| `safety/guard.py` | the one check every instrument action goes through |
| `safety/killswitch.py` | the file-presence kill switch |
| `safety/audit.py` | the append-only, hash-chained audit log |
| `instrument/runner_loop.py` | the runner: one per setup, always on, starts each plan as its own process |
| `instrument/run.py` | one run: `python -m lab_agent_gate.instrument.run`, started by the runner |
| `instrument/runner.py` | everything around a plan: checks before, kill switch during, safe values after, records |
| `instrument/runs.py` | a run's records: tag, `plan.json`, request, log, sidecar |
| `instrument/checks.py` | a setup's checks on a GC method ([Limits and method checks](../lab/limits-and-checks.md)) |
| `instrument/devices.py` | the device classes a device file may name, and the safe state |
| `instrument/methods.py` | `method list`, `show`, `create` |
| `instrument/gc.py` | the GC's device, method library and autosampler vials |
| `instrument/inspect.py` | read-only views of Tiled for the agent |
| `instrument/plan_configs.py` | the parts of a plan config and how they load |
| `instrument/gas.py`, `instrument/eta.py` | the flows now, and when a run should end, for the page |
| `plans/` | the plans the agent can choose, one module each ([Plans](plans.md)) |
| `campaigns.py`, `journal.py` | a setup's campaigns and which is active; the per-campaign journal |
| `analysis.py` | the analysis tools every campaign shares |
| `notify.py` | notifications to the operator: built by the gateway, rate-limited |
| `operator_actions.py` | operator commands run on the host against a setup's state |
| `liveness.py` | the watchdog sweep |
| `doctor.py` | `gc-agent doctor`: one line per link of a setup |
| `fresh_start.py`, `backup.py`, `export.py`, `campaign_data.py` | a fresh start, a backup, a campaign's export and its `data.h5` |
| `templates/` | the `lab.yaml` and `models.toml` that `gc-agent init` writes |
| `agent-instructions/` | what the agent is told ([What the agent is told](agent-instructions.md)) |

Other folders: `pi-extensions/` (pi extensions in TypeScript: `ask_operator`
and the subagents), `dev/local_agent.sh` (the agent on your PC without a
container, for development only, see [Developing GC-agent](../develop/index.md)),
`e2e/` (the end-to-end check `deployment/e2e.sh` runs in the agent's
container), `scripts/sandbox_acceptance.py` (the sandbox checks
`deployment/acceptance.sh` runs), `scripts/agent_toolcalls.py` (lists the
agent's tool calls from pi's session files).

**Entry points:** `gc-agent`, `lab-agent-gate`,
`python -m lab_agent_gate.instrument.run`.
**Depends on:** `gc-ophyd`, `gc-automation[server]` (and imports
`ophyd-opc-devices`, see above).
**Docs:** `packages/lab-agent-gate/README.md`,
`packages/lab-agent-gate/pi-extensions/README.md`. Design:
[Overview](../agent/overview.md), [The gateway](../agent/gateway.md),
[Safety architecture](../agent/safety.md).

## pi-bridge

The agent container's main process. It runs as root, starts pi (the coding
agent) as the unprivileged agent user in RPC mode, and serves any number of
clients on a unix socket that only root and the group `bridge-clients` can
open; pi is never in that group. pi runs for the setup's active campaign,
which the page sets ([ADR-0020](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0020-pi-in-rpc-mode-behind-pi-bridge.md)).
Standard library only.

| Module | What |
|---|---|
| `server.py` | the bridge: clients, the allowlist of commands, restarts of pi |
| `pi.py` | pi's command line in the container, and the pi process |
| `active.py` | the active campaign |
| `dialogs.py` | the agent's open questions, kept for every client |
| `client.py` | a Python client (the tests, `pi-bridge ping`, the page's backend) |
| `chat.py` | `pi-bridge chat`: starts the terminal chat where it can read nothing the agent wrote |
| `cli.py` | `pi-bridge serve`, `ping`, `chat` |

`chat/` holds the terminal chat in TypeScript (`chat.ts`, `draw.ts`,
`logic.ts`), run by Node without a build step. What a client sends and
receives: `packages/pi-bridge/protocol.md`.

**Entry points:** `pi-bridge [--socket PATH] serve|ping|chat [--by NAME]
[--pi DIR]`.
**Depends on:** no workspace package. Tests also use `lab-agent-gate`.
**Docs:** `packages/pi-bridge/README.md`, `protocol.md`.

## gc-agent-web

The web interface: one page for every setup on the lab PC, reached through an
SSH tunnel and served behind Caddy
([ADR-0021](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0021-the-browser-as-the-operators-interface.md)).
The backend is FastAPI on a unix socket only Caddy reaches. It is a client
of every setup's `pi-bridge`, reads the setups' state and their Tiled with
the read-only key, and does the operator's actions under the name Caddy
puts in `Remote-User`. How the page works: [Day to day](../lab/operating.md).

| Module | What |
|---|---|
| `app.py` | the FastAPI app: routes, the WebSocket |
| `cli.py` | `gc-agent-web serve` and `ping` |
| `settings.py` | what the page knows about the lab: its address, its one user, each setup's folders |
| `bridges.py` | the connection to each setup's `pi-bridge` |
| `hub.py` | every open tab's WebSocket and what is pushed to it |
| `watch.py` | each setup's files, watched with inotify |
| `files.py` | the agent's files, read safely |
| `identity.py` | who is asking, and whether they may |
| `exports.py` | the page's Export (the same zip as `gc-agent export`) |
| `settings_view.py`, `settings_form.py`, `settings_edit.py` | the settings as the page shows them, the settings form, and editing (a prototype) |

`frontend/` holds the React page (Vite, TypeScript): `src/` (the page,
`components/`, `logic/`) and `test/` (`node --test`). See
[Developing GC-agent](../develop/index.md#the-web-interfaces-frontend).

**Entry points:** `gc-agent-web serve [--socket PATH] [--static DIR]
[--settings FILE]`, `gc-agent-web ping`. Both read the page's settings as
JSON from `--settings` or `GC_AGENT_WEB_CONFIG`, which `gc-agent up` writes.
**Depends on:** `pi-bridge`, `lab-agent-gate`, `gc-dash` (its chromatogram
reader).
**Docs:** `packages/gc-agent-web/README.md`.

## gc-dash

A dashboard in the terminal, one setup at a time: its kill switch, its MFCs
(setpoint and readback), the journal of its active campaign and its last
chromatogram. Read-only: no key changes anything on a setup. A source that
does not answer is shown as such; the kill switch is then "unknown", never
"off".

| Module | What |
|---|---|
| `app.py` | the Textual app: layout and timers |
| `state.py` | the setups in the lab folder, the kill switch, the campaign, the journal |
| `mfcs.py` | the read-only MFC reader over OPC |
| `chromatogram.py` | the last chromatogram from Tiled (also used by the page) |

**Entry points:** `gc-dash` (keys `1` to `9` choose the setup, `c` hides the
chromatogram, `q` quits). It reads the lab folder at `/srv/gc-agent`, or
`$GC_AGENT_LAB`.
**Depends on:** `lab-agent-gate`, `gc-ophyd`, `ophyd-opc-devices`.
**Docs:** `packages/gc-dash/README.md`.

!!! note "Not in a container"
    `gc-dash` runs on the lab PC from the checkout. A setup's own Tiled has
    no port on the host, so there its chromatogram panel reaches only an
    external Tiled.

