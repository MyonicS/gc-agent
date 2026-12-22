# The gateway

The gateway is the code that is allowed to act on the instruments. Per setup
it is three processes, in two containers of the setup's compose project on
`lab_net`, as uid 1000 (ADR-0018, ADR-0019; [container](container.md)):

- **the API** (`gc-agent serve <setup>`): the agent's one unix socket. It
  checks a request, writes it down, and holds no devices;
- **the runner** (`gc-agent runner <setup>`): starts each run as a process of
  its own, watches it, and closes the gas when a run can't;
- **the run**: one process per plan, the runner's child in the runner's
  container. It builds the devices, runs the plan, sets the safe values, and
  ends.

The operator's commands (`gc-agent`) work on the setup's state directory
directly, not through the socket. Code: `packages/lab-agent-gate/`
(`lab_agent_gate`). Why it is shaped this way: ADR-0012 (a setup is the
unit of configuration), ADR-0013 (limits in the hardware, plans in plain
Bluesky), ADR-0018 (each run in its own process). How it is fenced:
[safety](safety.md).

## A setup and its instance

**The setup** is a folder in the lab folder's `settings/setups/`, changed only
by commits there (the repo has examples: `setups/README.md`):

```
setups/<setup>/
  setup.yaml          the manifest
  devices/<name>.yaml one per piece of hardware; names its class from the allowed list
  limits.json         the GC's method limits, and the numbers its checks need
  gc/                 the agent's gc-instrument skill (SKILL.md, references/)
```

```yaml
# setups/sim-gc/setup.yaml
schema: 3
name: sim-gc
description: Simulated on-line GC (gc-sim), Plot-Q and the molsieve with the calibration bottle
operator: operator                  # Mattermost user for questions and alerts
gc: {device: gc, skill: gc/, expected_injection_s: 540}
gc_server: gc-sim                   # or chemstation: {...}, or external
tiled: own
devices: {gc: devices/gc.yaml}
safe_state: {}                      # every device that can be set, with its safe value
checks: [molsieve_window]           # the checks every GC method must pass (ADR-0014)
plans: [injections]
strategies: [standard, valves]      # the agent's strategy skills
```

The loader is strict (ADR-0012): an unknown key, a missing file, a device
class not on the allowed list, a device without a safe value or a safe value
outside its device's `limits`, a check that isn't on its list or can't run,
or a plan the gateway doesn't know is refused, each with its own message.
Device files hold hardware only. When the run builds the GC device it adds
the Tiled address and writer key file (the lab folder's), the campaign name
and the vial (the run).

**The lab folder** (`/srv/gc-agent`, or `$GC_AGENT_LAB`; ADR-0022) is what belongs to this lab, never in the repo:

```
settings/                     a git repository of its own (ADR-0023):
  lab.yaml                    the page, the notifier, the rates
  models.toml                 the model backends and models, the same for every setup
  setups/<setup>/             setup.yaml, devices/, gc/, limits.json
secrets/                      mattermost_bot_token, llm/<backend>, tiled/<setup>/{writer,ro}/key (0700)
data/<setup>/                 state/ (ABOUT.json among it), scratch/, exchange/, tiled/, gc-sim/,
                              compose/, settings/ (the copies in effect)
```

**The gateway and the runner read a copy of the settings, not
`settings/`** (ADR-0023): `gc-agent up` saves the committed settings into
`data/<setup>/settings/<commit>/` and points `current` at it; each process
loads `current` (`$GC_AGENT_SETTINGS`) once, at its start, and a new copy
restarts both. Every run records the code and the settings it ran on,
`gc_agent_code` and `gc_agent_settings` (and `gc_agent_dev` for a dev build
or dev settings), in its start document in Tiled, its `RE.md` and its
sidecar.

`lab.yaml` is strict too: an unknown key is refused, and a key of the old
instance files is refused naming its new place.

**The state directory** (`data/<setup>/state/`), never mounted into the agent's
container as a whole:

| File | What |
|---|---|
| `KILL` | the kill switch: present means engaged |
| `audit.jsonl` | the hash-chained audit log, the record of every action |
| `journal/<campaign>.jsonl` | the campaign journal: the agent's decisions and the operator's notes |
| `notify.jsonl` | every notification attempt, with the text sent |
| `plan.json` | the running (or last) run: its `phase`, a stop the agent asked for, the result |
| `plan_request.json` | the run asked for: its checked config and its tag |
| `runner.lock` | held by the runner while it is alive |
| `agent-socket/agent.sock` | the agent socket, alone in its directory; the container mounts that directory read-only |
| `llm-proxy/` | the model proxy's log and its `LLM_DOWN` flag; the only part the proxy sees |
| `watchdog.json` | what the watchdog has already alerted on, and what its last sweep found with since when (the web interface reads it) |

`exchange/` holds each run's log and sidecar (`runs/<campaign>/<tag>.log`,
`.json`) and the files `inspect` writes; the agent reads it, read-only.
`scratch/` is the agent's `/scratch`.

## What the agent can call

The `lab-agent-gate` CLI, over the agent socket (`tools/lab-agent-gate.md` in
the agent's instructions explains each with examples):

| Command | What |
|---|---|
| `plan list`, `plan describe NAME` | the plans the setup offers, each config's schema and examples |
| `plan NAME --config f.json` | run a plan (one at a time) |
| `plan status`, `plan wait`, `plan stop` | the running plan; stop before its next injection |
| `method list`, `method show`, `method limits` | the GC server's methods and limits |
| `method create --config f.json` | new methods from a template, named `AG_...`, checked by the setup's checks and by the GC server |
| `inspect runs`, `inspect trace` | read-only views of Tiled; big data goes to a file in the exchange dir |
| `devices` | the setup's devices: type, limits and safe value |
| `journal append`, `journal tail` | the campaign journal |
| `status` | kill switch, running plan, the campaign's usage, journal tail |
| `audit`, `health`, `kill` | the audit tail, the API's health, the kill switch (read-only) |

Besides these, the agent reads Tiled itself through `tiled-ro`, mostly
through `lab_agent_gate.analysis`: the campaign's injection table, cached in
its folder, and the check of its `peaks.csv` and `assignments.csv`
(ADR-0017). It has three pi tools: `ask_operator` (its question also goes out
through the notifier), `analyze` (analysts in the container) and `review`.

Output is capped so it can't flood the agent's context: strings at 500
characters, lists at 200 items (`--full PATH` writes the whole result to a
file). Every result carries `now_utc`. Errors are `{"error": code,
"detail": text}`; what each code of a plan means, and what the agent does
about it: `tools/plan-errors.md`.

**A request, end to end.** The agent hands the API a file name, never the
config itself, and the file names only a plan, methods, devices by name and
numbers: no device file, URL or key.

1. The agent writes a config in its campaign folder, e.g.
   `/scratch/campaigns/C1/runs/hold.json`:
   ```json
   {"campaign": "C1", "label": "hold",
    "injections": [{"method": "AG_ref", "injection_type": "sample",
                    "gas": {"flows": {"calib_mfc": 10}, "settle_s": 600, "off_after_s": null}},
                   {"method": "AG_ref", "injection_type": "sample"}]}
   ```
2. It runs `lab-agent-gate plan injections --config <that path>`. The CLI
   makes the path relative to scratch and sends
   `POST /plan/injections {"config_path": "campaigns/C1/runs/hold.json"}`.
3. The API reads the file from its own view of scratch (confined to that
   folder), validates it (unknown keys refused), does steps 1 to 5 below, and
   writes the request for the runner. The runner starts the run, which does
   steps 6 and 7.
4. The API answers once the run reports it is running:
   `{"started": true, "plan": "injections", "tag": "hold_004", "log_path":
   ..., "sidecar_path": ...}`. A refusal comes back on the same call
   instead, e.g. a flow outside a device's limits: `{"error": "limit", ...}`.
   With no runner up, the answer is `runner_not_running` at once; a run not
   running after about 100 s is answered `started: false, starting: true`,
   with its tag, and `plan status` tells how it went.
5. The config as parsed is written into the run's log and sidecar, and the
   tag into the Bluesky run's metadata. That copy is the record of what ran;
   editing the scratch file afterwards changes nothing.

## Plans and the runner

**A plan** is ordinary Bluesky code, one module in `lab_agent_gate/plans/`
with a pydantic `Config` (unknown keys refused), examples and a docstring. A
setup offers the plans its manifest lists. One exists, `injections`: one
injection per entry, in order; each entry its method, its `injection_type`,
optionally a vial and gas (hold, pulse, or a flow series).

Gas is set in the plan's own code (`plans/_gas.py`: `set_flows`,
`read_flows`, `off_after`); every flow is checked against its device's
limits before anything moves. To add a plan: one module with one `Plan`
subclass, and its name in the `plans:` list of each setup that offers it.
Inject only through `RunContext.inject`, where the check before each
injection runs.

**The steps of a run** (`instrument/runner.py`), shared by three processes:

*The API:*
1. the kill switch allows the run; the campaign is this setup's;
2. the config is valid for the plan;
3. the setup offers the plan;
4. the plan's own checks;
5. a runner is up (`runner.lock`); one run at a time (`plan.json`), its tag,
   its request (`plan_request.json`), the audit.

*The run, a process the runner started:*

6. it reads its request again with the same strict model, and builds the
   rig: the GC and its clients, the setup's other devices;
7. the GC server has every method the run names, each passes the setup's
   checks, and its vials; the flows are inside the devices' limits. Only then
   is the run `running`, and the API answers "started";
8. the RunEngine runs the plan, with the Tiled writer and the
   `KillWatcher`, which aborts within about a second on the kill switch, a
   SIGTERM or SIGINT to the run, or its runner gone. Before each injection: a
   `plan stop`, the kill switch, the audit, then the setup's checks on the
   method as the GC server reports it;
9. always afterwards: every device the run set goes back to its safe value;
   one that doesn't confirm is an error and an alert. After an abort during
   an injection, the GC finishes its method and the run waits for its raw
   rows;
10. the sidecar, the audit, the lock released.

*The runner* watches the run throughout, and steps in when it dies, hangs
after a kill, or has to stop ([safety](safety.md) §7, "When something
dies").

Nothing reaches the hardware before step 8. The run's records (`plan.json`,
the log, the sidecar, `usage`) are in `instrument/runs.py`.

**Methods** go to the GC server: `method create` lays the edits over the
template, runs the setup's checks on the method as it will be (a failing
method is `rejected` and never sent), then sends the edits. The server
checks them against its `limits.json` on the value it actually writes, and
the method is read back value by value. Methods are create-only.

## The operator's commands

`gc-agent`, directly on a setup's state directory (no socket). The operator
types it on the host; `serve`, `runner`, `watchdog` and `status` are also
what the setup's containers run (`deployment/compose.yaml`):

| Command | What |
|---|---|
| `gc-agent serve <setup>` | run the setup's API in the foreground (the `gateway` service) |
| `gc-agent runner <setup>` | run the setup's runner in the foreground (the `runner` service); no runner, no runs |
| `gc-agent status <setup>` | whether a runner holds `runner.lock`, and `plan.json`; exit 1 while none does. The runner's health check |
| `gc-agent kill <setup> --engage` / `--clear` | the kill switch; engaging sets every device of `safe_state` to its safe value from this process. `kill all --engage` for every setup |
| `gc-agent journal <setup> [--by <name>] "..."` | a note to the agent in the active campaign's journal, under a name |
| `gc-agent watchdog <setup>` | the liveness sweep (model down, agent idle); the `watchdog` service runs it every five minutes |
| `gc-agent notify-test <setup>` | a test notification |
| `gc-agent check-models` | checks that every model in `models.toml` is served |
| `gc-agent compose-env <setup>` | the variables the setup's compose files take (`up` writes them into `data/<setup>/compose/env`); makes the folders the containers bind |

The commands over Docker (`up`, `down`, `logs`, `chat`, `compose`,
`doctor`, `fresh-start`, `acceptance`, `backup`, `build`) are typed at the
lab PC only; `deployment/README.md` has them all.

The web interface (ADR-0021) does the operator's part of these from the browser,
with the same functions (`operator_actions`) on the state directory: the
kill switch, a note, and "Stop the run" (`stop_plan`, which writes
`stop_requested` into `plan.json` with the person's name and audits it, as
`plan stop` does for the agent).

Stopping or restarting the API changes nothing for a run. Stopping the runner
(SIGTERM) aborts its run safely; a runner that starts and finds an unfinished
run makes it safe and alerts; it never starts a plan again (ADR-0018).

## Records

- **Tiled** is the scientific record: raw traces, the event stream with each
  injection's method and its parameters, a `gas` stream with setpoints and
  readbacks.
- **The audit log** is the record of actions: append-only, hash-chained; the
  agent reads it with `audit` and can't write it.
- **The journal** is the record of decisions, one file per campaign; each
  operator's entry (a note, an answer) carries who wrote it (`by`).
- **pi's session files** (`/scratch/sessions/<campaign>/`) hold every tool
  call, but the agent can edit them: a view, not a record.
