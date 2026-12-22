# The system

This page says what GC-agent can do, which parts it is made of, and how a
request from the agent becomes an injection on your GC. Read it first if you
want the big picture before you install anything or read about safety.

## What GC-agent does

GC-agent lets an LLM agent work on a real gas chromatograph, largely on its
own, while a scientist (the **operator**) sets the goal and approves the
important steps. The agent was built for GC method development: you describe
a separation problem in a chat, and the agent plans a campaign, runs
injections, analyses the chromatograms, builds a model of the separation and
proposes a better method, with a report you can check.

The agent can:

- **Start injections.** It asks for a pre-defined experiment, called a
  **plan**, and fills in its settings: which methods to inject, in which
  order, from which vial, and, on a setup with gas lines, which gas flows to
  set first. Tested code runs the plan; the agent never drives the
  instrument itself.
- **Create GC methods within limits.** A new method is always a copy of one
  of your template methods with a few values changed (oven program, carrier
  pressure or flow, valve times, split ratio). Every method is checked
  against the setup's limits before it is written, and methods are never
  overwritten.
- **Read every raw chromatogram**, read-only, from the database where each
  run is stored.
- **Write and run its own analysis code** in Python, inside its sandbox:
  baselines, peak detection, peak assignment, plots, statistics.
- **Fit retention and peak-width models** of the separation and search them
  in silico, so that only the most promising methods use instrument time.
- **Ask the operator.** A question has 2 to 4 options and the agent's
  recommendation. It either waits for the answer (blocking) or goes on with
  its recommendation after 15 minutes (timed).
- **Keep a journal** of every decision, and write a specification at the
  start, a report at the end with a notebook that rebuilds every figure from
  the raw data, a post-mortem, and proposed hints for future campaigns.
- **Use subagents**: analysts that run several analysis tasks at once in
  their own context, and a reviewer that criticises a result before the
  operator sees it.

Method development is the use the agent's instructions are written for.
Because injections and analysis can be started from a chat, the same
system also handles smaller tasks: a calibration with a set of standards, a
series of injections, or a reproducible, documented processing of existing
data. In our experience such tasks often work with smaller models than
method development needs ([Choosing a model](../start/models.md)).

What the agent **cannot** do: reach the internet, reach an instrument or
any lab computer directly, write to the database, change its limits, its
instructions or the code that runs the plans, install packages, or answer
its own questions. [The safety model](safety.md) explains how this is
enforced.

## The parts

GC-agent runs on a Linux computer of its own, which these pages call the
**lab PC**. It can be a desktop PC in the lab or a server elsewhere, as long
as it stays on and reaches the instruments over the network. It is not the
computer that came with the GC: that one keeps running the vendor's software
(below). You work with GC-agent from the browser on your own computer.

Every part of GC-agent runs on the lab PC, in Docker containers. One lab PC
can run several **setups**: a setup is one instrument with its devices and its
settings, for example the two example setups `bran` (an on-line GC with gas
lines) and `liquid-gc` (a GC with an autosampler). Each setup is a set of
containers of its own; one **web interface** shows all of them.

The instrument's own computers stay as they are: the vendor's software runs
on the **GC PC**, and on a setup with gas lines the mass flow controllers
(MFCs) are driven by their own control software on a **gas control PC**.

```mermaid
flowchart TB
    browser(["Your browser<br/>(through an SSH tunnel)"])
    term(["A terminal on the lab PC<br/>gc-agent chat"])

    subgraph labpc["Lab PC: Linux, Docker"]
        direction TB
        subgraph labwide["For the whole lab"]
            caddy["Caddy<br/>front door"]
            page["Web interface<br/>gc-agent-web"]
        end
        subgraph setup["For each setup"]
            subgraph sandbox["Sandbox: no route out"]
                agent["Agent container<br/>pi behind pi-bridge"]
            end
            llm["llm-proxy"]
            tro["tiled-ro"]
            gw["Gateway<br/>(the API)"]
            runner["Runner<br/>one process per plan"]
            tiled[("Tiled<br/>all runs")]
            gcs["GC server<br/>gc-automation or gc-sim"]
        end
    end

    subgraph outside["Outside the lab PC"]
        gcpc["GC PC<br/>vendor software"]
        gaspc["Gas control PC<br/>MFCs"]
        provider["LLM provider<br/>e.g. OpenRouter, or self-hosted"]
    end

    browser --> caddy --> page
    page -- "chat, answers" --> agent
    page -- "stops" --> runner
    page -- "reads" --> tiled
    term -- "chat" --> agent
    agent -- "requests, one socket" --> gw
    agent --> llm --> provider
    agent -- "reads" --> tro --> tiled
    gw -- "plan requests" --> runner
    gw -- "new methods" --> gcs
    runner -- "injections" --> gcs
    runner -- "writes" --> tiled
    runner -- "gas setpoints" --> gaspc
    gcs --> gcpc
```

The agent's container sits on a network with no route out. It reaches
exactly three things: the gateway (through one socket), the model (through
`llm-proxy`) and the stored data (through `tiled-ro`, read-only). Everything
that can act on an instrument or write data is outside it.

| Part | What it does | Built on | Package or folder |
|---|---|---|---|
| **Agent container** | runs the agent: the LLM harness, its shell and the Python code it writes, with no network and no secrets | [pi](https://github.com/earendil-works/pi), a minimal open-source coding agent, in RPC mode | instructions, tools and pi extensions in `lab-agent-gate`; image in `deployment/` |
| **pi-bridge** | the agent container's main process: starts pi, keeps it running, passes the chat between pi and the page or a terminal, and lets only a fixed list of commands through | Python standard library | `pi-bridge` |
| **llm-proxy** | the agent's only route to a model: refuses any model not on your list, adds the API key the agent never sees | Python | `lab-agent-gate` |
| **tiled-ro** | the agent's read-only way into the database: forwards reads, refuses writes, adds a read-only key | Python, Tiled | `lab-agent-gate` |
| **Gateway** (the API) | the agent's one way to request anything: checks every request, writes it down, keeps the audit log, holds no devices | FastAPI | `lab-agent-gate` |
| **Runner** and **runs** | the runner starts each plan as a fresh process (a **run**), watches it, and closes the gas if a run can't; the run drives the devices | [Bluesky](https://blueskyproject.io/bluesky/), [ophyd](https://blueskyproject.io/ophyd/) | `lab-agent-gate`; the GC device in `gc-ophyd`; MFC devices in `ophyd-opc-devices` |
| **Tiled** | the setup's database: every run's raw traces, events and metadata | [Tiled](https://blueskyproject.io/tiled/), a pinned image | `deployment/tiled/` |
| **GC server** | an HTTP API in front of one GC: methods, runs, raw traces; checks every new method against the setup's limits file | FastAPI, [ChromStream](https://github.com/MyonicS/ChromStream) | `gc-automation` (Agilent ChemStation), `gc-sim` (the simulator) |
| **Watchdog** | alerts the operator when the model is unreachable or the agent has gone idle | Python | `lab-agent-gate` |
| **Web interface** | the operator's interface in the browser: campaigns and chats, documents, figures, runs, questions, the stops, the settings | FastAPI backend, React page, behind Caddy | `gc-agent-web`; Caddy config in `deployment/caddy/` |
| **`gc-agent` command** | what the operator types on the lab PC: start and stop setups, back up, export, fresh start, the kill switch, the terminal chat | Docker Compose | `lab-agent-gate` (`deployment/gc-agent`) |
| **`gc-dash`** (optional) | a read-only dashboard in the terminal | Python | `gc-dash` |

[The packages](../reference/packages.md) lists every package with its
contents. Each setup is one Docker Compose project, `gc-agent-<setup>`; the
web interface is the project `gc-agent-lab`. No service publishes a port on
the lab's network: you reach the page through an SSH tunnel or, with
`page.local_port` set, at `127.0.0.1` on the lab PC itself.

**Outside the lab PC:**

- **The GC PC** keeps running the vendor software. For Agilent
  ChemStation, GC-agent's server talks to a small macro on the GC PC through
  shared folders, so the GC PC needs only that macro and three shared
  folders ([Connect an Agilent GC](../lab/agilent-chemstation.md)). Another GC needs
  a server of its own that speaks the same API
  ([Connect another GC](../lab/other-gc.md)).
- **The gas control PC** keeps its vendor software and its own limits and
  interlocks. GC-agent sets flows through it (today over OPC-DA) and never
  replaces it ([Gas devices](../lab/gas.md)).
- **The LLM provider** is any OpenAI-compatible endpoint: a provider such as
  OpenRouter, or a model server you host yourself. Only `llm-proxy` talks
  to it.

## How a request becomes an injection

The agent never sends a command to the GC. It writes a small JSON file that
names a plan, the methods and the settings, and hands the file's name to the
gateway with the `lab-agent-gate` command. From there, code that the agent
can't change takes over.

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent (sandbox)
    participant G as Gateway
    participant R as Runner
    participant P as The run (new process)
    participant S as GC server
    participant T as Tiled
    participant RO as tiled-ro

    A->>A: writes a run config in its campaign folder
    A->>G: lab-agent-gate plan injections, naming the config file
    G->>G: kill switch off? config valid? plan offered?<br/>its own checks? no other run going?
    G->>R: the checked request (a file)
    R->>P: starts the run as a fresh process
    P->>S: every method exists? read each one back
    P->>P: the setup's method checks, every gas flow within its device's limits
    P-->>G: running
    G-->>A: started, with the run's tag and log
    loop each injection
        P->>P: stop asked for? kill switch? method checks again
        Note over P: sets the gas flows first, if the entry asks
        P->>S: start the injection
        S-->>P: done: the raw traces
        P->>T: raw traces, then the injection's record (writer key)
    end
    P->>P: every device it set back to its safe value
    A->>RO: read the traces
    RO->>T: GET only, read-only key
```

1. **The agent writes a config** in its campaign folder, for example two
   injections of the method `AG_ref`. The file names only a plan, methods,
   devices by name and numbers: never a file path on the instrument, an
   address or a key.
2. **The gateway checks what needs no hardware**: the kill switch, the
   config (unknown keys are refused), whether the setup offers this plan,
   the plan's own checks, and that no other run is going. It writes the
   request down for the runner and in the audit log.
3. **The runner starts the run as a new process.** The run builds the
   devices from scratch, asks the GC server whether every method exists,
   runs the setup's method checks on each one, and checks every gas flow
   against its device's limits. Only then does it report "running", and only
   then does the agent hear "started". A refusal comes back on the same
   call, with a reason.
4. **The run injects**, one entry at a time. Before each injection it
   checks again: a stop requested, the kill switch, the method as the GC
   server reports it now. A watcher in the same process aborts the run
   within about a second if the kill switch is engaged.
5. **The data are stored before anything else happens.** When an injection
   ends, the GC device fetches the raw traces from the GC server and writes
   them to Tiled, then the run records the injection. At the end, every
   device the run set goes back to its safe value.
6. **The agent reads the result** through `tiled-ro`, which forwards only
   reads. It processes the traces with its own code and decides what to do
   next.

**New methods take a similar path.** The agent writes the changes it wants
(for example a faster oven ramp) into a config and runs `lab-agent-gate
method create`. The gateway lays the changes over the template's values and
runs the setup's method checks on the result; a failing method is refused
and never sent. The GC server then checks the method against the setup's
limits file, on the values it actually writes, saves it under a new name
starting with `AG_`, and reads it back value by value. No instrument time is
used.

[Plans](../reference/plans.md) and [The GC server's API](../reference/gc-server-api.md)
have the details; the design record has the full path in
[The gateway](../agent/gateway.md).

## How you work with it

- **The web interface** in your browser is where you start a campaign (by writing
  its first message), follow the chat, answer questions, read the agent's
  documents and figures, watch runs, export a campaign and press the
  emergency stop. It reaches the lab PC through an SSH tunnel, or
  runs on the lab PC itself (`page.local_port`).
- **A terminal chat** (`gc-agent chat <setup>` on the lab PC) shows the same
  conversation at the same time, for people who prefer a terminal. A
  question can be answered from either; the first answer counts.
- **Notifications** (optional, through Mattermost) tell you when the agent
  asks something or something needs you.
- **Settings are files** in one folder on the lab PC, kept in git: you edit
  them, commit them, and make them take effect with `gc-agent up`
  ([The lab folder](../reference/lab-folder.md)).

## Where to go next

- [Try it on the simulator](../start/quickstart.md): the whole system
  without an instrument.
- [The safety model](safety.md): what keeps the agent from harming the
  instrument.
- [Campaigns and the agent](campaigns.md): how a campaign runs and what the
  agent is told.
- [Data](data.md): what is recorded and how to get it out.
- [The core decisions](decisions.md): why it is built this way.
