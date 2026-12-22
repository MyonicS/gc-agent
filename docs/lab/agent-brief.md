# Brief for a coding agent adapting GC-agent to a new lab

!!! note "For the person"
    Point your coding agent (Claude Code, Codex, pi, ...) at this file and at the repository's `AGENTS.md`.
    It tells the agent where your lab's changes go, the rules it must keep, and what it must hand back to you to check on the instrument.

This page is written to you, the coding agent. Read it whole before you
change anything, then read the repository's `AGENTS.md` (the rules for every
agent that works on this code). Keep this page open: the rules below hold
for the whole job.

## What GC-agent is

GC-agent lets an LLM agent (the **GC agent**, not you) develop gas
chromatography methods on a real GC. The GC agent runs in a sandboxed
container with no internet and no route to the instruments. It can only ask
a **gateway** to create methods (checked against hard limits by the **GC
server**) and to run pre-defined, tested **plans** (Bluesky code), which a
**runner** executes in a process of their own. Raw data goes to **Tiled**;
the operator works in a browser page. Your job is to connect this system to
one lab's GC and gas devices, not to change how it works.

## The rules

1. **Safety code refuses by default.** The kill switch, the device limits,
   the method limits, a setup's method checks and the sandbox never gain a
   fallback that proceeds: an error, a missing file or an unreadable value
   is a refusal. Keep it that way in everything you write.
2. **Never weaken a limit or a check to make something pass.** Not in
   `limits.json`, a device file's `limits`, `safe_state`, a check, a test, or
   the sandbox. When a test or a refusal blocks you, report it to the human.
3. **The limits and safe values are the human's to set.** Draft the file
   with every value marked for review, ask for each number, write the
   reason the human gives into `_comment`. Never take a number from a
   datasheet, a forum or your memory and present it as the lab's.
4. **Never send anything to a real instrument without the human's explicit
   go-ahead for that action.** That includes starting a GC server against
   a real GC, `gc-agent doctor` or `up` on a lab setup, creating a method in
   a real method library, any run, and any write to a gas device. Reading
   the repository and running its offline tests needs no go-ahead.
5. **Secrets never enter the repository or the GC agent's container.** API
   keys, tokens and Tiled keys live in the lab folder's `secrets/`, set with
   `gc-agent secret set ...` by the human. Never read, print or copy a key.
6. **uv only** (`uv sync --all-packages`, `uv run`, `uv lock`), never pip.
   **Python 3.13.**
7. **Bluesky, ophyd and Tiled are niche libraries: check their documentation,
   do not trust your memory.** https://blueskyproject.io/bluesky/,
   https://blueskyproject.io/ophyd/, https://blueskyproject.io/tiled/
8. **Straightforward, readable code** in the style around it. This is lab
   code that scientists maintain.
9. **Never commit without asking.** Never change another lab's setup in
   `setups/`; add your own.

## The repository

| Path | What it owns |
|---|---|
| `packages/gc-automation` | our GC server: the HTTP API (`server.py`, `create_app`), the ChemStation bridge (`backend.py`, `controller.py`, `macros/`), the method editor and limits (`methods/`), `.D` to HDF5 (`parsing.py`). Needs nothing else from the repo |
| `packages/gc-sim` | the simulated GC: a controller of its own behind `create_app` (`controller.py`, `serve.py`) and the fitted model |
| `packages/gc-ophyd` | the GC as a Bluesky device (`GCDetector`), its HTTP client (`HTTPGCClient`) and a replay client, the raw stores in Tiled, the method factory |
| `packages/ophyd-opc-devices` | the mass flow controller (`MassFlowController`) over OPC-DA |
| `packages/lab-agent-gate` | the gateway, runner and run; plans (`plans/`); safety (`safety/`); the method tool and checks (`instrument/`); the setup loader (`manifest.py`); the notifier; the `gc-agent` and `lab-agent-gate` commands; the GC agent's instructions (`agent-instructions/`) |
| `packages/pi-bridge` | the GC agent's container's main process |
| `packages/gc-agent-web`, `packages/gc-dash` | the web interface; a terminal dashboard |
| `setups/` | example setups: `sim-gc` (simulated, GC only), `bran` (GC and MFCs), `liquid-gc` (GC with autosampler) |
| `deployment/` | compose files, the image, Caddy, the GC agent's container |
| `docs/` | this site; decisions in `docs/architecture/adr/` |

A lab's own setups live in its lab folder (`settings/setups/<setup>/`, a git
repository of its own; [The lab folder](../reference/lab-folder.md)). The
repository's `setups/` are the examples you copy.

## Where a lab's changes go

In order of how often a lab needs them. Most labs need 1 to 3; a GC that is
not an Agilent with ChemStation Edition needs 4.

**1. The setup folder.** `setups/<setup>/setup.yaml` (schema 3), one
`devices/<name>.yaml` per piece of hardware, `limits.json`, `gc/`. Copy
`setups/liquid-gc/` (a GC only) or `setups/bran/` (GC and MFCs);
`setups/sim-gc/` runs the simulated GC. The loader is
`lab_agent_gate.manifest.load_setup`: strict, an unknown key or missing file
is refused. Check it from the repository's root with
`uv run lab-agent-gate setup-docs <setup> --setups-dir setups`.
[The setup folder](setup-folder.md), [setup.yaml and device files](../reference/setup-yaml.md).

**2. The GC skill**, `setups/<setup>/gc/SKILL.md`: what the GC agent knows
about this instrument. Frontmatter `name: gc-instrument`; the headings
Channels and detectors, Columns, Sample path, Method parameters on this GC,
Couplings and risks, Unconfirmed; details in `references/`. Everything the
human has not confirmed goes under Unconfirmed.
[Describe your GC to the agent](gc-skill.md).

**3. The limits**, `setups/<setup>/limits.json`: what the GC server lets a
new method do, and what the setup's checks read.
`gc_automation.methods.limits.MethodLimits` and `load_limits`: every key
required, an unknown key refused, keys starting with `_` ignored. The human
sets every value (rule 3). [limits.json](../reference/limits.md),
[Limits and method checks](limits-and-checks.md).

**4. The GC server.** An Agilent GC with ChemStation Edition: our server,
configured in `setup.yaml`'s `gc_server: chemstation:` block
([Connect an Agilent GC](agilent-chemstation.md); a new status string goes
into `gc_automation/status.py`). Any other GC: a server that meets
[the API](../reference/gc-server-api.md), either your own or
`create_app` with a controller of yours (`gc-sim/src/gc_sim/controller.py`
is the example); read [Connect another GC](other-gc.md) whole first. The
hard parts are method editing and the raw data.

**5. Gas devices.** A device class is an entry in `DEVICE_CLASSES`
(`lab_agent_gate/instrument/devices.py`: a build function, and whether it
can be set). The device is an ophyd device with `limits`, `check_value(value)`
(raises `ophyd.utils.errors.LimitError`, writes nothing), `set(value)`
returning a status that completes when the read-back confirms, `target` (the
last setpoint it accepted, `None` before), `position`, and `read`/`describe`.
`ophyd_opc_devices/devices/mfc.py` is the example. The GC agent's page for
the type goes in `agent-instructions/devices/` and `DEVICE_DOCS` in
`lab_agent_gate/cli.py`. A device's `limits` mirror the limits set in the
hardware (ADR-0013). [Gas devices](gas.md).

**6. Method checks.** `CHECKS` in `lab_agent_gate/instrument/checks.py`: a
`Check(run, needs)`, where `run(read_back, limits)` returns the problems
with a method and `needs(limits)` says what `limits.json` lacks for it. A
check that cannot read a value reports a problem, never a pass. A setup
names its checks in `checks:`. Tests: `packages/lab-agent-gate/tests/test_checks.py`.
[Limits and method checks](limits-and-checks.md).

**7. Plans.** One module in `lab_agent_gate/plans/`, injecting only through
`ctx.inject`. [Plans](../reference/plans.md).

**8. The notifier.** `lab_agent_gate/notify.py`: a backend has a `name`
and `post(msg) -> bool`; `build_notifier_backend` picks one from
`lab.yaml`'s `notifier.kind` (`none` or `mattermost` today). A new one also
needs its keys where `lab.yaml` is read (`NOTIFIERS` and `LAB_KEYS` in
`lab.py`), in `config.py`, and in `settings_schema.py` for the page.
[lab.yaml and models.toml](../reference/settings.md).

## The order of the work

1. **Get a green baseline.** `uv sync --all-packages`, then `uv run pytest`
   (about 30 s). If it is not green before you change anything, stop and
   tell the human.
2. **Run the simulated setup** with the human ([Quickstart](../start/quickstart.md)),
   so both of you see the whole system work before touching the GC.
3. **Ask, and write down the answers.** The GC's vendor, model and control
   software, and how it can be automated (macros, an API, command files);
   where its method files and raw data files are, in what format; the
   detectors and their signal names, columns, valves and sample path;
   whether it has an autosampler; the gas devices and how they are reached;
   which PC runs what, and the network between them; where alerts should go.
4. **Checkpoint: the human confirms the plan.** Which route for the GC
   server, which files you will add or change, what you will test without
   hardware, and what you will ask them to do on the instrument. Do not
   start before they say yes.
5. **Build without hardware**: the GC server and its tests if needed (step
   4 above), gas device classes if needed, then the setup folder with
   `limits.json` and safe values as clearly marked placeholders for the
   human, and the GC skill with everything unconfirmed under Unconfirmed.
6. **Verify** (next section) until everything is green.
7. **Checkpoint: hand back** (the list below). The human fills in and signs
   off the limits and safe values, reviews the skill, and commits the setup
   in the lab folder.
8. **On the instrument, only with the human, one action at a time**: the
   read-only checks, one method created and compared on the instrument, one
   injection by hand, one `injections` run through the gateway, and only
   then a campaign ([First checks](first-checks.md)).

## How to verify without hardware

| What | How |
|---|---|
| everything still works | `uv run pytest`; one file: `uv run pytest <path> -n0` |
| a setup loads | `uv run lab-agent-gate setup-docs <setup> --setups-dir setups` |
| a GC server built on `create_app` | a test in the style of `packages/gc-sim/tests/test_sim_server.py`: FastAPI's `TestClient`, a run to its end, the result read with `gc_ophyd.parsing.load_experiment_hdf5` |
| any GC server's answers | drive it with `gc_ophyd.gc_client.HTTPGCClient` (start, poll, ready, fetch_result, get_method_parameters, create_method); `packages/gc-ophyd/tests/test_gc_client.py` shows what the client expects |
| our ChemStation server, end to end | `packages/gc-automation/scripts/fake_chemstation.py` stands in for ChemStation (`packages/gc-automation/SERVER.md`, "Without ChemStation") |
| the device and Tiled with a recorded run | `ReplayGCClient` replays a `.D` folder (`packages/gc-ophyd/dummy_data/264547.D`) |
| the whole system on a simulated GC | `uv run gc-sim serve --limits setups/sim-gc/limits.json` (listens on 127.0.0.1:8031), or the `sim-gc` setup |
| a plan | `packages/lab-agent-gate/tests/test_plans.py` runs every plan on a simulated rig |

`gc-agent doctor <setup>` checks a started setup's links (the GC server,
the gas devices, Tiled). On a real setup it reads the GC's status through
its server, so it is the human's step, or yours only with their go-ahead.

## What to hand back to the human

A short report: what you changed (files), what the tests show, and this
list of what only they can check, filled in for their GC:

- [ ] every value of `limits.json`: which keys are safety limits for this
      instrument (the weakest column's maximum temperature, pressures,
      valve times) and which only keep the GC agent on tested ground, with
      the reasons in `_comment`;
- [ ] each gas device's `limits` against the limits set in the hardware,
      and each safe value;
- [ ] the GC's statuses during a real run, and the start timeout (oven
      cool-down, autosampler washes);
- [ ] for each method group the GC agent may edit: a method with one change,
      created through the server, differs from its template only in that
      value, loads in the vendor's software and shows the value; the same
      change made in the vendor's software gives the same file; one run of
      it under safe conditions;
- [ ] a finished run's data: every channel, the whole run, complete when
      the server says `done`;
- [ ] the time from one injection to the next (`expected_injection_s`);
- [ ] the GC skill's facts, and its Unconfirmed list;
- [ ] the kill switch: engaged, every gas device goes to its safe value;
- [ ] the sandbox: the GC agent cannot reach the GC server, the GC PC or the
      gas devices (`gc-agent acceptance <setup>`);
- [ ] one injection by hand, then one `injections` run through the gateway,
      before the first campaign.
