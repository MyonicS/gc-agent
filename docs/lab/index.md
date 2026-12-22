# Set up GC-agent in your lab

This section takes you from a bare Linux PC (the **lab PC**, on which
GC-agent runs) to an agent that runs campaigns
on your own GC. This page is the route: who and what you need, the order of
the work, how much of it there is, and how to share it with a coding agent.
Each step has its own page.

!!! tip "Try the simulator first"
    The quickest way to see whether GC-agent suits you is the simulated GC:
    a few commands and a model key, no hardware
    ([Try it on the simulator](../start/quickstart.md)). The lab PC you
    install for that is the same one you connect your GC to later.

## What you need

### People

| Who | What they do |
|---|---|
| Someone with **admin rights on the lab PC** (`sudo`) | installs Docker, makes the lab folder, mounts the GC PC's shared folders, and types the `gc-agent` commands that start and stop things |
| Someone who **knows the GC** | its plumbing, columns and detectors, which method settings are safe on it, the starting methods; writes or checks the GC's description for the agent and its limits |
| Someone with **admin rights on the GC PC** | installs the bridge macro (Agilent) or the vendor's remote interface, and shares the folders the GC server needs |
| If you control gases: whoever runs the **gas control system** | sets the hard limit of each mass flow controller (MFC) there, which GC-agent mirrors |

One person can be several of these. The **operator**, who runs campaigns
later, works in the browser. For now they reach the page through an SSH
tunnel, logged in to the lab PC as the account that owns GC-agent's lab
folder ([Install the lab PC](install.md#reach-the-page)).

### Hardware

- **A Linux PC on the lab network: the lab PC.** A computer for GC-agent,
  separate from the one that runs the GC's software; a desktop PC or a
  server, which stays on. It runs everything: the agent, the gateway, the
  database and the web interface. It must reach the GC
  PC, the gas control (if any) and the internet (for the model provider,
  and to build the images). Details: [Install the lab PC](install.md).
- **The GC and the PC that runs its vendor software: the GC PC.** For an
  Agilent GC that is ChemStation Edition on Windows.
- **Optional: gas control.** Today that means MFCs reached through an OPC
  gateway on the gas system's control PC ([Gas devices](gas.md)). A GC
  without gas lines (a liquid-injection GC, say) needs none.

### Software and accounts

- **Docker** with the Compose plugin, **git** and **uv** on the lab PC.
- **An LLM account.** OpenRouter is the default; any OpenAI-compatible
  endpoint works ([Choosing a model](../start/models.md)).
- Optional: a **Mattermost** server with a bot account, for questions and
  alerts on your phone. Without it, everything still shows on the page.

## The order of the work

```mermaid
flowchart TD
    A["1. Install the lab PC<br/>and try the simulator"] --> B{"2. Which GC?"}
    B -- "Agilent with ChemStation" --> C1["Connect it through ChemStation"]
    B -- "another make or software" --> C2["Write a GC server<br/>for its software"]
    C1 --> D{"3. Gas lines<br/>under GC-agent's control?"}
    C2 --> D
    D -- "yes" --> E["Connect the gas devices"]
    D -- "no" --> F
    E --> F["4. Write the setup folder"]
    F --> G["5. Describe the GC to the agent"]
    G --> H["6. Limits and method checks"]
    H --> I["7. First checks"]
    I --> J["8. First campaign"]
    J --> K["9. Day to day"]
```

A **setup** is one instrument with its devices and settings: one GC, the
gas lines GC-agent may set, the GC's limits, and the text that describes the
GC to the agent. A lab PC can run several setups side by side; each is
started, stopped and checked on its own.

The checklist, with the page for each step:

- [ ] **1. Install the lab PC** and start the simulated setup `sim-gc` on
  it: [Install the lab PC](install.md). If you haven't tried GC-agent yet,
  run a short campaign on the simulator first
  ([Your first campaign](../start/first-campaign.md)).
- [ ] **2. Connect the GC.** An Agilent GC with ChemStation Edition:
  [Connect an Agilent GC](agilent-chemstation.md). Any other GC: GC-agent
  talks to every GC through a small HTTP server, and you write one for your
  software: [Connect another GC](other-gc.md), with the contract in
  [The GC server's API](../reference/gc-server-api.md).
- [ ] **3. Gas devices**, if GC-agent is to set flows (an on-line GC fed by
  MFCs): [Gas devices](gas.md).
- [ ] **4. Write the setup folder**: `setup.yaml`, one file per device, the
  starting methods, copied from an example: [The setup folder](setup-folder.md).
- [ ] **5. Describe the GC to the agent**: the plumbing, the columns and
  detectors, what each method setting does on this GC, what is not
  confirmed: [Describe your GC to the agent](gc-skill.md).
- [ ] **6. Limits and method checks**: the values no method may exceed, and
  the rules every method must pass before it runs:
  [Limits and method checks](limits-and-checks.md).
- [ ] **7. First checks**: every link answers, a first injection, the
  kill switch drill, the sandbox's acceptance checks:
  [First checks](first-checks.md).
- [ ] **8. First campaign**: a small, supervised one on the real GC
  ([Your first campaign](../start/first-campaign.md)).
- [ ] **9. Day to day**: starting and stopping, the stops, changing
  settings, backups, a clean start before a blind campaign:
  [Day to day](operating.md).

## How much work it is

| Your situation | What you do | Effort |
|---|---|---|
| Simulator only | install Docker, uv and git; clone; set a model key; start | small |
| An Agilent GC with ChemStation Edition, no gas lines | the steps above; the GC server exists. Most of the time goes into the checks on the instrument (each kind of method change made once and read back), the GC's description for the agent, and its limits | medium |
| An Agilent GC with MFCs on an OPC gateway | as above, plus one device file per MFC, its limits mirrored from the gas control system, and a kill switch drill with an inert gas | medium |
| A GC from another vendor, or Agilent with OpenLab CDS 2.x | a new GC server for that software: start runs, read the status, create methods from a template, deliver the raw data. This is a software project | large |
| Gas devices other than MFCs on an OPC gateway | a new device class in the code, with its limits and a safe value | large |

!!! note "Be honest with yourself about the instrument work"
    Installing the software is the small part. What takes time is making sure
    every method change the agent may request does exactly what it should
    on your GC: each change made once by the GC server, read back, loaded
    in the vendor software and run under inert conditions. That work is the
    reason the agent can be left alone with the instrument later. Don't
    skip it.

## Doing it with a coding agent

GC-agent is meant to be adapted with help from a coding agent such as
Claude Code, Codex or pi. Most of the adaptation is reading code, writing a
few files in a fixed format and checking them, which coding agents do well.

**Point your coding agent at the brief:**
[Brief for a coding agent](agent-brief.md) (`docs/lab/agent-brief.md` in
the repository). It names the extension points, the rules of the codebase
(the repository's `AGENTS.md`), the files a new setup needs, and what the
agent must leave to you. A first prompt could be:

```text
Read docs/lab/agent-brief.md and AGENTS.md in this repository.
Our GC is a <make and model>, run by <vendor software and version> on a
Windows PC. Our gas lines are <none | MFCs on ...>. We have a working
simulator setup (sim-gc) on this lab PC.
Make a plan for connecting our GC to GC-agent: what already exists, what we
must write, what you need to know from us, and in what order. Don't change
any limits, safe values or facts about the instrument, and don't run
anything that reaches the instrument: ask me first.
```

**Keep these in your own hands.** The agent may draft them; a person who
knows the instrument decides and commits them:

- **The limits**: `limits.json` (the GC's method limits) and the `limits`
  in each gas device file, which must mirror the hard limits set in the gas
  control system.
- **The safe values** (`safe_state`): where each gas device goes when a run
  ends and when the kill switch is engaged.
- **The facts in the GC's description** (`gc/`): plumbing, columns,
  detectors, what each setting does. A wrong fact here misleads the GC
  agent in every campaign. Anything not confirmed on the instrument goes
  into the description's "Unconfirmed" list.
- **Anything that sends a command to the instrument**: creating a method on
  the real GC, starting a run, setting a flow, clearing the kill switch.
  You start these yourself, watching the instrument.
- **Secrets.** Never paste a key into a coding agent's chat. Type it with
  `gc-agent secret set` ([Install the lab PC](install.md#secrets)).

!!! warning "A coding agent's permission prompts are not a safety control"
    The safety of GC-agent rests on the gateway, the limits, the kill
    switch and the sandbox, not on what a coding agent asks before it acts.
    A coding agent working on the lab PC can run anything your account can,
    `sudo docker` included. Give it a clone on another PC or the simulator
    setup to work on, and review its changes before they reach a setup
    that drives hardware.

## What is specific to our lab

GC-agent was built and run on two Agilent GCs at one institute. A new lab
should expect to change or write these parts:

| Part | What we use | What you may need |
|---|---|---|
| **The GC server** | Agilent 7890 and 7890A with ChemStation Edition, driven through a macro and three shared folders on the GC PC | for another vendor's software, or OpenLab CDS 2.x, a server of your own that speaks the same HTTP API ([Connect another GC](other-gc.md)) |
| **Method editing** | the server writes ChemStation method files from a template, one value at a time, and reads each value back | your software's method format; every kind of change checked on the instrument |
| **Gas devices** | MFCs on an HTE Control PC, through its OPC gateway | another gas system needs a device class in the code ([Gas devices](gas.md)) |
| **Method checks** | one rule for our on-line GC's molecular sieve valve (`molsieve_window`) | rules for your own plumbing, if a wrong valve timing can harm a column ([Limits and method checks](limits-and-checks.md)) |
| **The GC's description** | the text for our two GCs | yours, written for your instrument ([Describe your GC to the agent](gc-skill.md)) |
| **Notifications** | Mattermost direct messages, or none | Mattermost is the only messenger built in; anything else needs a notifier in the code |
| **The page's users** | one user, reached through an SSH tunnel | several people with their own logins need a login service in front of the page: not built yet |
| **The lab PC** | Debian Linux, x86-64, the operator's account with uid 1000 | see [Install the lab PC](install.md) for what is assumed |

