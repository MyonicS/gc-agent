# The safety model

This page explains, without assuming a background in IT security, how
GC-agent lets an LLM agent run a real instrument without putting it at risk:
what the agent can and cannot reach, where the limits live, how you stop
everything, what is recorded, and, just as important, what this design does
**not** protect against. The full technical description is the
[safety architecture](../agent/safety.md) in the design record.

## The principle

Four rules, from which everything else follows:

1. **The agent never touches the hardware.** It has no network route to an
   instrument, a lab computer or the internet.
2. **It can only ask for pre-defined plans**, and for new methods made from
   your templates. A plan is a short, reviewed piece of experiment code; the
   agent fills in its settings, such as which methods to inject.
3. **Tested code runs the plan**, in a process of its own, after checks the
   agent cannot change or skip.
4. **Safety code refuses by default.** When a limit is exceeded, a file is
   missing or a check can't run, the answer is "no", with a reason. There is
   no fallback that goes ahead anyway, and no value is quietly clamped.

LLM agents make mistakes, misread instructions and can be misled by text in
the data they read. The design therefore never relies on the agent behaving
well. The agent's own runtime (pi) has no permission system, and none is
counted as a safety control: inside its sandbox the agent may run any shell
command. The fence around the sandbox is what holds.

## Three zones

```mermaid
flowchart TB
    subgraph agentzone["Agent zone: untrusted"]
        agent["Agent container<br/>pi, its shell, the code it writes<br/>no network route out, no secrets"]
    end

    subgraph doors["The three doors"]
        sock["Gateway socket<br/>requests, checked"]
        llm["llm-proxy<br/>listed models only"]
        tro["tiled-ro<br/>reads only"]
    end

    subgraph trusted["Trusted zone: tested code, on the lab PC"]
        gw["Gateway (API)<br/>checks, audit log"]
        runner["Runner and runs<br/>devices, writer key, kill switch"]
        tiled[("Tiled")]
        gcs["GC server<br/>limits file"]
        page["Web interface<br/>stops, chat, settings"]
    end

    subgraph outside["Outside: the lab's own equipment and services"]
        gcpc["GC PC"]
        gaspc["Gas control PC<br/>its own limits and interlocks"]
        provider["LLM provider"]
    end

    agent --> sock --> gw
    agent --> llm --> provider
    agent --> tro --> tiled
    gw --> runner
    runner --> gcs --> gcpc
    runner --> gaspc
    runner --> tiled
    page --> runner
```

- **The agent zone** is the agent's container. Everything in it is treated
  as untrusted: the model's output, the commands it runs, the code it
  writes, and the files it leaves in its working folder.
- **The trusted zone** is the code that is allowed to act: the gateway, the
  runner and its runs, the setup's database (Tiled), the GC server and the
  web interface. These run in their own containers, on a network the agent's
  container is not on.
- **Outside** are the instrument PCs and the model provider. The gas
  control software keeps its own limits and interlocks, and the physical
  emergency stop stays where it is. GC-agent adds to them and never
  replaces them.

## What the agent can and cannot reach

| | The agent can | The agent cannot |
|---|---|---|
| **Network** | reach the gateway through one socket, the model through `llm-proxy`, the data through `tiled-ro` | reach the internet (no route, no DNS), the lab network, the GC PC, the gas control PC, the GC server, the lab PC itself |
| **Instruments** | run the plans its setup offers; list, inspect and create GC methods; stop its own run | send a raw command to any instrument or server; run arbitrary experiment code; clear the kill switch |
| **Data** | read every run of its own setup | write, change or delete anything in the database: the proxy forwards only reads, and its key is read-only, each enough on its own |
| **Files** | read and write its working folder (`/scratch`); read the run logs and the files you give it; read the installed code | change the code, the limits, the device files or the instructions in its image: everything outside `/scratch` is read-only |
| **Models** | call the models you listed, by their short names | call any other model, even on the same provider; it never holds an API key |
| **Secrets** | none | read any key or password: none is in its container, which a check confirms |
| **The operator** | ask a question, write to the journal | answer its own question, or type into its own chat: the channel to the page and the terminal is a socket it can't open |

A few details matter for how this holds:

- **Instructions are rebuilt at every start.** The agent's runtime reads its
  instructions and settings from the working folder. Before every start, the
  bridge deletes them and copies them fresh from the read-only image, and
  removes any file the agent could have planted to change them. Within one
  session the agent could still edit its copy, which is why no instruction
  is a safety control.
- **Code the agent writes runs in the same sandbox**, with the same reach as
  the agent: it can read data and request plans through the gateway, and
  nothing more. A package it lacks can't be installed; a human rebuilds the
  image. Code that should ever act on an instrument goes through review by
  a human and becomes part of the trusted zone.
- **What the agent writes is shown as data.** The web interface reads the agent's
  folder read-only, never follows a link, caps each file's size, and shows
  Markdown without raw HTML and images only as PNG or JPEG.

## Limits in layers

Every value that reaches an instrument is checked more than once, by code
the agent can't edit. Only a human changes a limit, by editing a file,
committing it and running `gc-agent up`. There is no approval flow that
widens a limit at run time, and an answer to the agent's question can't
widen one either.

| Layer | Where it lives | What it refuses | Who sets it |
|---|---|---|---|
| **Gas control software** | the vendor software on the gas control PC | any setpoint outside the limit set there, from any client | the lab, in that software |
| **Device limits** | each gas device's file in the setup folder, mirroring the layer above | a flow outside the range, before anything is written: once when the plan starts, again on every setpoint | the lab, in the device file |
| **Method limits** | the setup's `limits.json`, read by the GC server | a method outside the bounds for oven temperatures and ramps, pressures and flows, valve times, split ratio, injection volume and more; checked on the values actually written into the method file, read again for every method, refusing everything if the file doesn't load | the lab |
| **Method checks** | named in `setup.yaml` (`checks:`), code that ships with GC-agent, numbers in `limits.json` | a method that breaks a rule specific to the instrument, such as the molsieve window below; run before a method is created, before a run starts (also for an existing method run by name) and before each injection | the lab names it; the code is reviewed with GC-agent |
| **Plan limits** | the plan's code | an unknown setting, a device the setup lacks, a second run while one is going, more than 500 injections in one run | reviewed code |

Methods are also **create-only**: a new method never overwrites an existing
one, so your templates can't be changed, and every created method is read
back value by value. [Limits and method checks](../lab/limits-and-checks.md)
explains how to set the numbers for your instrument, and
[limits.json](../reference/limits.md) lists every key.

!!! example "A method check: the molsieve window"
    On the example on-line GC (`bran`), a valve can send the gas onto a
    molecular sieve column for a short window after the injection.
    Permanent gases are separated there, but CO₂ must never reach it: that
    would cost at least an overnight bake-out by hand. When the window may
    close depends on the oven temperature and the inlet pressure, so every
    method the agent designs moves it.

    The rule: the agent first measures, for each start temperature and
    pressure, when CO₂ begins to leave the first column (with the molsieve
    bypassed, which is always allowed). The operator signs these times into
    the setup's `limits.json`. From then on a method that opens the window
    must close it before the signed time, minus a safety margin, and must
    hold its start temperature and pressure until then. Nothing on this
    path is predicted by the agent's model: every number is measured and
    signed.

    Two layers enforce it: the GC server on every method it writes, for
    every client, and GC-agent's `molsieve_window` check before a method is
    created, before a run and before each injection. The second layer also
    covers methods already in the library that the agent runs by name.

    In the example setup `bran` only the GC server's layer is switched on
    (`checks: []`): methods already in the library and run by name are not
    checked by GC-agent there. The simulated setup `sim-gc` has both.
    ([ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md))
## Stopping everything

There are three stops in the web interface, each recorded with your name, and a
fourth way on the lab PC itself.

| Stop | What it does | Where |
|---|---|---|
| **Stop the agent's turn** | the agent stops what it is doing; a run already going continues | the chat's stop button |
| **Stop the run** | the run ends before its next injection; the gas goes back to its safe values as after any run | the run card |
| **Emergency stop** | engages the setup's **kill switch**: gas to its safe values now, the run aborted, every instrument action refused until you clear it | the red button in the top bar (two clicks); "Stop all" engages it for every setup |
| **From the lab PC** | the same kill switch, and it sets the safe values itself | `gc-agent kill <setup> --engage`, or `gc-agent kill all --engage` |

**What the kill switch does.** It is a file in the setup's state folder.
The page's button writes that file and nothing else, so it works even when
the gateway is down. Then:

- **Every gas device goes to its safe value at once**, set by the runner,
  whether a run is going or not. If one doesn't confirm, you get an alert,
  and the runner keeps trying until it does or you clear the switch.
- **A run going** is aborted within about a second by a watcher inside it,
  and sets the devices it used to their **safe values** too. If it hasn't
  confirmed this within 15 seconds, the runner ends it.
- **Every instrument request is refused** while the switch is engaged.
- **The page shows the gas as read from the instruments**, with the age of
  the reading, never as assumed from the button. If the page can't engage
  the switch, it shows the line to type on the lab PC.
- **The command on the lab PC is independent.** It writes the file and sets
  the safe values from its own process, reading only the setup's devices and
  their safe values, so it works when the runner, the gateway or the page
  are broken, and even when the rest of the setup's settings don't load.
- **Clearing** the switch takes typing the setup's name.

The **safe state** is part of each setup's `setup.yaml` (`safe_state`):
every device that can be set, with its safe value (for an MFC, 0). It is
applied at the end of every run, when the kill switch is engaged, and when a
run dies.

**The GC finishes its current method.** Stopping a GC in the middle of a
method is unwise, so the emergency stop doesn't: the gas goes off, the run
is aborted, and the page says "GC: method finishing" until the GC is idle.
The raw data of that last injection still reach the database, marked as
coming after the abort.

In a test on the example on-line GC with nitrogen at 10 mL/min, the
emergency stop on the page aborted the run 1.0 s after the press and the
run confirmed the flow at zero 3.6 s after it. Killing the run's process
outright made the runner set all four MFCs to zero within the same second.

## Each run in its own process

The gateway answers the agent, the runner starts runs, and each run is a
separate process that lives only as long as its plan. This split is a
safety feature:

- **Restarting the gateway**, for an update or after a crash, does nothing
  to a run that is going.
- **Stopping the runner** (for example with `docker stop`) makes the run
  abort as for the kill switch, with the gas closed, before it exits.
- **A run that dies** (killed, out of memory) is noticed at once by the
  runner, which sets the safe values, marks the run interrupted and alerts
  you.
- **A plan is never started again by itself**, after a crash or a reboot.

| What dies or stops | What happens |
|---|---|
| The agent, its container, or the model provider | nothing for the run: it completes and sets the safe values; the watchdog alerts you if the model stays unreachable or the agent goes idle |
| The gateway | nothing for the run; new requests wait until it is back |
| The run's process | the runner sets the safe values, marks the run interrupted and alerts you |
| The runner | the run notices within a second and aborts, closing the gas; no new run can start until the runner is back |
| The GC server loses track of a run | the run fails, the gas is set safe, the GC finishes the method on its own: data are lost, not safety |
| The lab PC (reboot, power cut) | nothing sets the MFCs until the runner starts again and finds the unfinished run; until then they hold their last setpoint |

The last row is why the gas control software's own limits and interlocks
matter.

## The audit trail

Everything that happens is written down, in places the agent cannot
change:

- **The audit log** (`audit.jsonl` in the setup's state folder): every
  request, every check that refused or passed, each step of a run, every
  method created, every action of the runner, and the kill switch with the
  safe values it set. It is append-only and hash-chained, so a line removed
  or changed afterwards is detected.
- **The database:** each injection's method and its parameters as the GC
  server reported them, the gas setpoints and readbacks, and the commits of
  the code and the settings the run ran on ([Data](data.md)).
- **The journal:** the agent's decisions, your notes, and every answer to a
  question with the name of who gave it.
- **The notification log:** the full text of every message sent out.
- **Your actions** from the page (a stop, a note, a new campaign) carry your
  name.

The agent's own chat history is kept too, but it is a view, not a record:
the agent could edit its session files. The journal and the audit log are
written by the gateway, outside the agent's reach.

## Your checkpoints

The agent asks you to approve the steps that decide what a campaign is
worth. It waits for your answer at each:

- **the specification and the campaign plan**, before any injection;
- **the peak assignment and the processing**, after the first runs, which
  are then locked;
- **every new row of a safety table**, such as the molsieve window, which
  only you sign into the limits file;
- **the final report and the choice of method**;
- **the hints** it proposes for future campaigns;
- **anything at the bench**: a bottle to change, a leak to check.

These checkpoints protect the science, not the instrument. The limits refuse
an unsafe value whatever the answer to a question was.
[Campaigns and the agent](campaigns.md) describes them in context.

## What this does not protect against

Being clear about the limits of the design is part of using it safely.

- **Physical hazards and the instrument's own failures.** GC-agent adds
  checks; it doesn't replace the lab's interlocks, the gas control
  software's limits or the physical emergency stop.
- **Limits that aren't set where they should be.** The gas devices' limits
  are meant to mirror limits set in the gas control software. GC-agent
  can't check that they are set there; if they aren't, the device files are
  the only layer.
- **Gas only through GC-agent.** The kill switch closes the flows GC-agent
  set. It doesn't stop a GC method in progress, and it knows nothing about
  gas set by hand or by other software.
- **Combinations of gases.** Each device has its own limits; nothing checks
  combinations of gases, a total flow, or a purge after a run.
- **A lost connection to the gas control PC.** What the vendor software does
  when GC-agent stops talking to it depends on that software. A hung
  connection also delays the abort until it answers.
- **Using too much.** No budget of instrument time, gas or money is
  enforced. The agent tracks the budget in the specification, and you watch
  and stop it. The agent's working folder has no disk quota.
- **Bad science.** The agent writes its own processing and models. A wrong
  peak assignment or a wrong model is caught by your review at the
  checkpoints and by the replicates, not by the safety code.
- **Text in the data that looks like instructions** (prompt injection). The
  agent is told that everything it reads is data, but that is an
  instruction, not a control. What holds is the fence: whatever the agent is
  persuaded to try, it can only request what the limits allow.
- **Hints and questions.** Hints are advice in the agent's writable folder,
  and a hint written under such influence would persist into later
  campaigns. A timed question goes ahead with the agent's own
  recommendation. Neither can widen a limit.
- **The agent acting on its own chat.** The agent's shell runs under the
  same user as its runtime, so it could edit its own chat history or, on a
  host that allows it, attach to the runtime's process. This is why the
  chat history is not counted as a record.
- **What leaves the lab.** Every prompt, and so every piece of data the agent
  puts in its context, goes to the model provider you chose. Questions sent
  as notifications carry the agent's text to the operator, through a
  narrow, rate-limited channel with no links.
- **Access to the lab PC.** Whoever can log in to the lab PC with Docker
  rights controls everything, and for now whoever has the SSH tunnel to the
  page open (or, with `page.local_port`, any account on the lab PC) acts as the page's one user. A login service in front of the
  page is planned and not built yet.

## How the fence is tested

- **From inside the agent's container**, `gc-agent acceptance <setup>` runs
  the sandbox checks: no internet, no DNS, no route to the database's write
  side, the instrument PCs or the lab PC; writes to the database refused;
  the code, the limits and the instructions read-only; no secret in the
  container's files or environment; the bridge's socket and pi's input out
  of reach; no planted instruction files. Each check fails when it finds
  nothing to check.
- **Without Docker running**, the test suite renders each setup's Compose
  configuration and checks the networks, the ports, where each secret is
  mounted and the hardening of every service.
- **The gateway's tests** cover the refusals: a value out of range, a flow
  outside a device's limits, the kill switch during a run, a stop between
  injections.

Run the acceptance checks before an agent first works on real hardware, and
again after any change to the sandbox ([First checks](../lab/first-checks.md)).

## Read more

- [The safety architecture](../agent/safety.md): every control, its test,
  and the open points.
- [The setup's containers](../agent/container.md): how the fence is built in
  Docker Compose.
- [The core decisions](decisions.md): why the system is built this way.
