# Plans the agent can request

A plan is the only way the agent spends instrument time. It is a short piece
of ordinary [Bluesky](https://blueskyproject.io/bluesky/) code, reviewed and
tested, that lives in the gateway's package; the agent picks one of the plans
its setup offers and gives it a JSON config, and the gateway checks the
request, runs the plan in a process of its own and records what happened.
The agent cannot write or change a plan. This page describes the one plan
that exists, `injections`, how a request is checked and run, what happens on
a stop and on the kill switch, and how a lab adds a plan of its own. The
design and its reasons: ADR-0013 (limits in the hardware, plans in plain
Bluesky) and ADR-0018 (each run in its own process), in
`docs/architecture/adr/`.

## The agent's commands

The agent uses the `lab-agent-gate` command in its container, which talks to
the gateway over a socket:

| Command | Gateway route | What |
|---|---|---|
| `plan list` | `GET /plans` | the plans this setup offers, each with its one-line summary |
| `plan describe NAME` | `GET /plans/{name}` | the plan's description (its docstring), its config's JSON schema, examples |
| `plan NAME --config FILE` | `POST /plan/{name}` | check and start a run; answers once it is running |
| `plan status`, `plan wait` | `GET /plan/status` | the running or last run: phase, injection, expected end, result or error |
| `plan stop` | `POST /plan/stop` | stop the run before its next injection |

The config is a JSON file the agent writes in its own scratch folder; it
sends only the file's path. The gateway reads the file from its own view of
that folder (a path outside it is refused, `outside_scratch`), at most
1,000,000 bytes, and validates it strictly: an unknown key is refused
(`invalid_config`, naming the field). A refusal comes back as
`{"error": code, "detail": text}`; the agent's list of codes and what to do
about each is `tools/plan-errors.md` in its instructions
([What the agent is told](agent-instructions.md)).

## Every plan's keys

| Key | Type | Meaning |
|---|---|---|
| `campaign` | plain name, required | the campaign the run belongs to; a campaign belongs to one setup |
| `label` | plain name, at most 24 characters, default `run` | the agent's name for the run |

A plain name is letters, digits and `-_.`, not starting with `.`. When the
run is accepted, the gateway gives it a **tag**, `<label>_<NNN>`, where NNN
is the campaign's next run number. The tag names the run's log and sidecar,
goes into the run's metadata in Tiled, and is how the agent and the
operator refer to the run.

## `injections`

One injection per entry, in order. One entry is a blank or a single check;
several are a screen or a series; repeats are fine.

```json
{"campaign": "C1", "label": "screen",
 "injections": [
   {"method": "AG_T100_P20", "injection_type": "sample"},
   {"method": "AG_T120_P20", "injection_type": "sample",
    "gas": {"flows": {"calib_mfc": 10}, "settle_s": 600, "off_after_s": 120}},
   {"method": "AG_T100_P20", "injection_type": "sentinel"}]}
```

`injections` is a list of 1 to 500 entries:

| Key | Type | Meaning |
|---|---|---|
| `method` | plain name, required | a method that already exists on the GC server (the agent makes methods first, with `method create`) |
| `vial` | integer ≥ 1, or null | the autosampler vial; only on a GC with an autosampler, and required there |
| `gas` | object, or null | flows to set before this injection; without it the gas stays as it is |
| `injection_type` | `sample`, `blank`, `sentinel`, `standard`, or null | what the injection is; changes nothing on the instrument, recorded with the run |

`gas`:

| Key | Type | Meaning |
|---|---|---|
| `flows` | `{device name: mL/min}`, at least one | the setpoints, by the setup's device names |
| `settle_s` | number ≥ 0, required | wait this long after setting, before injecting |
| `off_after_s` | number > 0, or null, required | a number: back to the safe value that many seconds after the injection started, while the GC runs; null: keep flowing into the next entries |

**What it does** (`packages/lab-agent-gate/src/lab_agent_gate/plans/injections.py`):

1. Opens one Bluesky run, with `plan_name` and the whole `injections` list
   in its metadata.
2. For each entry:
    1. waits until the GC is ready (`/health` not busy: the previous run's
       oven may still be cooling, minutes after its data came back);
    2. with `gas`: sets the flows, waits `settle_s`, then reads every gas
       device of the setup into the run's `gas` stream;
    3. injects (`RunContext.inject`, below); with `off_after_s`, the flows go
       back to their safe values that long after the trigger, while the GC
       runs.
3. Closes the run.

At the end of the run, however it ended, every device the run set goes back
to its safe value.

**What it refuses**, before anything moves:

| Code | Why |
|---|---|
| `invalid_config` | the config does not match the schema |
| `no_such_method` | a method is not in the GC server's library |
| `method_unreadable` | the GC server lists a method but cannot read its parameters |
| `method_check` | a method fails one of the setup's checks (`checks:` in `setup.yaml`) |
| `vial_required`, `no_such_vial`, `no_autosampler` | the vials do not fit the GC server's `als_vials` |
| `no_such_device` | a flow names a device the setup does not have |
| `limit` | a flow is outside its device's limits (the device's own `check_value`) |

and while it runs, before each injection: `stopped` (the agent or the
operator asked to stop), `kill_switch`, `method_check` (the method as the GC
server reports it then), `gc_not_ready` (the GC stayed busy longer than its
run timeout plus a minute).

**What it records:**

- **In Tiled**, one Bluesky run per plan run. Its start document holds the
  setup's name, the code and settings it ran on (`gc_agent_code`,
  `gc_agent_settings`, and `gc_agent_dev` for a development build), the
  campaign (`gc_agent_gate_campaign`), the tag, and the plan's own
  metadata. The `primary` stream has one event per injection with the GC
  device's fields: `gc_row_key`, `gc_data_ref` (where the raw traces are),
  `gc_run_id` (the GC server's run id), `gc_data_path`, `gc_method_id`,
  `gc_method_parameters` (the method's parameters as the GC server reported
  them, as JSON), `gc_vial`, `gc_sample_name`, `gc_injection_time` (from the
  data file). The raw traces are written by the GC device itself, before the
  event, one array per channel per injection
  ([Data](../concepts/data.md)). The `gas` stream has every gas device's
  reading after each settle.
- **In the exchange folder**, which the agent can read:
  `runs/<campaign>/<tag>.log`, the run's log as it happens (each injection,
  gas on and off, the end, a traceback on failure), and
  `runs/<campaign>/<tag>.json`, the sidecar: the plan, setup, campaign, tag,
  the Bluesky `uid`, the config as parsed, `expected_injection_s`, one row
  per injection (`method_id`, `row_key`, `run_id`, `injection_time`,
  `duration_s`), `raw_rows_missing`, the error if any, and the code and
  settings stamps.
- **In the audit log**: the request (`plan.start` or `plan.refused`), each
  injection the guard allowed or refused, the safe values, the end
  (`plan.done`).

## How a request is checked and run

Three processes share the work and talk only through files in the setup's
state folder (`plan.json`, `plan_request.json`, `KILL`, `runner.lock`):

- **the API** (`gc-agent serve <setup>`, the `gateway` container) checks the
  request and writes it down; it holds no device;
- **the runner** (`gc-agent runner <setup>`, the `runner` container) starts
  each run as a fresh Python process, watches it, and closes the gas when a
  run cannot;
- **the run** (`lab_agent_gate.instrument.run`) builds the devices, runs the
  plan, sets the safe values and ends.

```mermaid
sequenceDiagram
    participant A as agent
    participant API as API (gateway)
    participant R as runner
    participant Run as run process
    participant GC as GC server, gas devices
    A->>API: POST /plan/injections {config_path}
    API->>API: steps 1 to 5: kill switch, config, plan offered, plan's checks, runner up, one run at a time, tag
    API->>R: plan.json "requested", plan_request.json
    R->>Run: start a process
    Run->>Run: step 6: read the request again, build the devices
    Run->>GC: step 7: methods exist and pass the checks, vials, flows inside limits
    Run->>API: plan.json "running"
    API-->>A: {started: true, tag, log_path, sidecar_path}
    Run->>GC: step 8: the plan, with the check before each injection
    Run->>GC: step 9: devices back to their safe values
    Run->>Run: step 10: sidecar, audit, plan.json ended
```

The steps, from `instrument/runner.py`:

| Step | Where | What |
|---|---|---|
| 1 | API | the guard (`safety/guard.py`): refused while the kill switch is engaged, audited either way; the campaign has no runs on another setup |
| 2 | API | the config is valid for the plan's `Config` |
| 3 | API | the setup offers the plan (`plans:` in `setup.yaml`) |
| 4 | API | the plan's own `check(cfg, svc)` |
| 5 | API | a runner holds `runner.lock` (else `runner_not_running`); no other run is going (else `plan_running`); the tag; the request written to `plan_request.json`; `plan.start` audited |
| 6 | run | reads the request again with the same strict model; builds the rig: the GC device and its clients from the setup's device file, the setup's other devices |
| 7 | run | every method the plan names exists on the GC server and passes the setup's checks; the vials fit; the plan's `check_rig` (each flow's `check_value`). Then `plan.json` says `running` |
| 8 | run | the RunEngine runs the plan, writing to Tiled, with the `KillWatcher`; before each injection, the check below |
| 9 | run | always: every device the run set goes back to its safe value; then `gas_safe_at` |
| 10 | run | the sidecar, the audit, `plan.json` ended |

Nothing reaches the hardware before step 8; a refusal in steps 1 to 7 has
sent nothing. The API answers once the run reports `running`, or with the
run's refusal; after 100 s it answers `started: false, starting: true` with
the tag, and `plan status` tells how it went.

**The check before each injection** is `RunContext.inject` in
`plans/base.py`. It waits for the GC, then: a stop asked for (`plan stop`,
or "Stop the run" on the page), the kill switch, the audit line, then the
GC device reads the method's parameters from the GC server and the setup's
checks run on them. A refusal closes the Bluesky run as aborted and ends the
plan; the devices go back to their safe values as after any run. A plan that
triggers the GC itself, not through `ctx.inject`, skips this check; the kill
switch still aborts it.

**Each run in its own process** (ADR-0018): a run keeps its code and its
devices for its whole life, the RunEngine runs on its process's main thread,
and restarting the API changes nothing for a run under way. A runner never
starts a plan again by itself: a run that died is ended and reported, not
repeated.

## Stop and the kill switch

| Event | What happens |
|---|---|
| `plan stop` (agent), "Stop the run" (operator's page) | `stop_requested` in `plan.json`; the run ends before its next injection (`stopped`), never inside one: at the check, or at once while it waits for the gas to settle or for the GC to be ready |
| kill switch engaged during a run | the run's `KillWatcher` looks every second and aborts the RunEngine: a wait or a settle ends at once. Every device the run set goes back to its safe value; `gas_safe_at` is written |
| kill switch engaged, run does not report gas safe within 15 s | the runner ends the run's process and sets every device of `safe_state` itself |
| kill switch engaged, with or without a run | the runner sets every device of `safe_state` to its safe value at once, once per engagement |
| a device doesn't confirm its safe value | alerted; the runner tries again every 10 s until every device confirms, the switch is cleared or a new run starts |
| `plan.json` can't be read (damaged by a power cut) | handled as a run that died; the damaged file is kept as `plan.json.damaged-<time>`, and new runs may start |
| SIGTERM or SIGINT to the run | as the kill switch (`terminated`) |
| the runner dies during a run | the run sees its parent change and aborts as for the kill switch (`runner_gone`) |
| the run's process dies | the runner sets the safe values, marks the run `interrupted`, audits and alerts |

**A GC run in progress is never stopped.** After an abort during an
injection, the GC finishes its method; the run writes `phase:
gc_finishing` and waits for that injection's raw traces to reach Tiled (up
to the GC device's `timeout_s` plus 60 s), then ends. If they do not arrive,
the run ends with `raw_rows_missing`, naming the injection. The kill switch
closes the gas; it does not touch the GC.

## Adding a plan

A plan is one Python module in
`packages/lab-agent-gate/src/lab_agent_gate/plans/`, with exactly one
subclass of `Plan` (`plans/base.py`). The registry (`plans/__init__.py`)
finds it; a module with none or two, two plans of one name, or a name that
is a `plan` subcommand (`list`, `describe`, `status`, `stop`, `wait`) is an
error at import. Modules whose name starts with `_` (such as `_gas.py`) are
helpers, not plans.

```python
from pydantic import Field
import bluesky.plan_stubs as bps

from .base import Plan, PlanConfig


class FlowSeries(Plan):
    """One injection per N2 flow, after a settle.

    The rest of this docstring is what the agent reads in `plan describe`:
    what the plan does, when to use it, what each key means.
    """

    name = "flow-series"

    class Config(PlanConfig):                  # campaign and label come from PlanConfig
        method: str
        flows: list[float] = Field(min_length=1)
        settle_s: float = Field(ge=0)

    examples = [{"campaign": "C1", "method": "M_A", "flows": [10, 20], "settle_s": 600}]

    def methods(self, cfg): return [cfg.method] * len(cfg.flows)   # checked on the GC server
    def vials(self, cfg): return [None] * len(cfg.flows)

    def check_rig(self, rig, cfg):            # refused before anything moves
        for flow in cfg.flows:
            rig.devices["N2_mfc"].check_value(flow)

    def run(self, ctx, cfg):
        uid = yield from ctx.open_run({"plan_name": self.name})
        for flow in cfg.flows:
            yield from ctx.wait_for_gc()
            yield from bps.mv(ctx.rig.devices["N2_mfc"], flow)
            yield from bps.sleep(cfg.settle_s)
            yield from ctx.inject(cfg.method)
        yield from ctx.close_run()
        return uid
```

What a `Plan` has:

| Member | Required | What |
|---|---|---|
| docstring | yes | the first line is `plan list`'s summary; the whole is `plan describe`'s description |
| `name` | yes | the plan's name in `plans:` and on the command line |
| `Config` | yes | a subclass of `PlanConfig` (pydantic, unknown keys refused); give no default to anything that decides gas or instrument time |
| `examples` | yes | valid configs; the tests validate them on every setup and run the last one |
| `methods(cfg)` | yes | every method the run will inject, in order; checked on the GC server before the run starts |
| `vials(cfg)` | yes | the vial of each injection, `None` for none |
| `settles(cfg)` | no | seconds of settling before each injection, for the estimate of the run's end |
| `check(cfg, svc)` | no | refuse (`PlanError`) what the config alone can tell, in the API |
| `check_rig(rig, cfg)` | no | refuse what the built devices can tell, before anything moves: call each setpoint's `device.check_value(value)` |
| `run(ctx, cfg)` | yes | the Bluesky plan: `ctx.open_run`, set and inject, `ctx.close_run` |
| `summary(ctx, cfg)`, `record(ctx, cfg)` | no | extra keys for the agent's result and the sidecar, or the sidecar only |

The rules:

- **Inject only through `ctx.inject(method, vial=..., during=...)`.** That
  is where the check before each injection runs. `during` is a Bluesky plan
  that runs while the GC runs (`_gas.off_after`).
- **Set gas in the plan's own code**, with `plans/_gas.py` (`Gas`,
  `check_flows`, `set_flows`, `read_flows`, `off_after`) or `bps.mv` on
  `ctx.rig.devices[name]`, and check every setpoint in `check_rig`. Each
  device refuses a value outside its limits again when it is set.
- **Call `ctx.wait_for_gc()` before an injection's gas**, so that a settle
  counts from a GC that injects at once.
- **Leave the safe values to the runner.** It sets every device the run set
  back to its safe value after the plan, however the plan ended.
- **No device files, addresses or keys in a config.** The agent names
  methods, devices by name and numbers only.

Then:

1. **Offer it**: add its name to `plans:` in the `setup.yaml` of each setup
   that should have it ([setup.yaml](setup-yaml.md)).
2. **Test it.** `packages/lab-agent-gate/tests/test_plans.py` runs for every
   plan in the registry: the docstring, the examples on every setup, the
   schema, `methods` and `vials`, and a run of the last example to its end
   on a simulated rig. Its first test lists the registry's plans: add yours
   there. Write tests for your plan's own logic beside it, as
   `test_the_readmes_example_plan_runs` does (a gas device's setpoints
   during the run, the safe value at the end, a refusal outside the
   limits). Run them with
   `uv run pytest packages/lab-agent-gate/tests/test_plans.py -n0`, then the
   whole suite with `uv run pytest`.
3. **Tell the agent**: add the plan to "Choosing" in
   `packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/plans.md`
   (when to use it, what it costs), and any new error code to
   `tools/plan-errors.md`. `plan describe` gives the agent the rest from the
   plan itself.
4. **Run it on the simulator** before the instrument
   ([The simulator](../concepts/simulator.md)), and once on the instrument
   with the operator watching.
