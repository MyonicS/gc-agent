# The GC agent: overview

A human states a GC method-development problem in plain words ("separate
everything in this test mixture in the shortest run, on this GC"), supplies
the test mixture and the instrument's description, and an LLM agent plans
and supervises the campaign on the real instrument. It delivers a validated
method, the evidence for it, and a report a chemist can act on.

The rest of the agent's documentation:
- [The gateway](gateway.md): what the agent can call, the plans, the API, the
  runner and the run, the operator's commands.
- [Safety](safety.md): the fence around the agent, the kill switch, the
  limits.
- [The setup's containers](container.md): the services of a setup's
  compose project and how the fence holds; running them:
  `deployment/README.md`.

## Principles

1. **The agent plans and supervises; code executes.** Each plan the agent
   launches is deterministic, tested Bluesky code that it configures and
   whose results it reads. The agent is never inside the loop of one
   injection.
2. **Safety is below the agent.** Limits live in the hardware and the
   devices (MFC setpoints), in the GC server (`limits.json`), in the setup's
   checks, in the kill switch and in the sandbox. The agent runtime's own
   permissions are not counted at all.
3. **Campaign state lives outside the context window.** Raw traces and
   events are in Tiled; decisions are in the campaign journal; the agent's
   work is in its campaign folder. A long campaign survives compactions and
   restarts.
4. **Open, model-agnostic runtime.** The runtime is pi, open source; the
   models are any OpenAI-compatible endpoints the operator lists
   (ADR-0016): a commercial provider, a router such as OpenRouter, or a
   self-hosted model.
5. **One tool surface.** A CLI (`lab-agent-gate`) over one gateway API,
   plain-text instruction files and skills; a human can run the same
   commands. Only three tools live in pi itself (`ask_operator`, `analyze`,
   `review`).
6. **Loud failure.** Refuse rather than clamp, guess or fall back.

## The pieces

```mermaid
flowchart TB
    agent["<b>The agent</b>: pi and the model, in a sandbox container, no network<br/>reads the problem, its instructions, skills, hints<br/>calls lab-agent-gate; asks the operator with ask_operator"]
    gateway["<b>The gateway</b>, one per setup, in the setup's containers<br/>the API: plans requested, methods, inspect, journal, notifications<br/>the runner and one process per run; the kill switch; the audit log"]
    packages["<b>The packages</b><br/>gc-ophyd: the GC device, raw storage, method factory<br/>ophyd-opc-devices: the MFCs<br/>gc-automation: the GC server and its limits; gc-sim: the simulated GC"]
    instruments["<b>Instruments</b><br/>the GC: ChemStation, through the GC server on the host<br/>the MFCs: HTE Control PC, through OpenOPC2"]
    records[("<b>Records</b><br/>Tiled; the state dir:<br/>journal, audit, runs")]

    agent --> gateway --> packages --> instruments
    gateway --> records
    packages --> records
```

**What the agent is given:**
- the problem, from a conversation with its operator, whose first message
  is usually the problem in detail, and any files they give it (in the
  exchange folder, `/exchange/uploads/<campaign>/`, read-only); the agent
  writes the spec, quoting the operator's statement of the problem;
- the GC's description, as the `gc-instrument` skill (`setups/<setup>/gc/`):
  plumbing, columns, detectors, what each method parameter does on this GC,
  and what is unconfirmed;
- its instructions (`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/`): the hard
  rules, the loop, when to ask, an incident checklist, one file per tool;
- the campaign skills: `method-development` (the core) and the strategy the
  setup allows and the spec names (`strategy-standard`, `strategy-valves`);
- what is known about GC method development, one skill per topic:
  `gc-retention-models`, `gc-resolution`, `gc-scoring`,
  `gc-experiment-design`;
- hints: lessons from earlier campaigns the operator approved
  (`/scratch/hints/`).

## How a campaign goes

The `method-development` skill is the reference; in short:

- **S0, define.** No instrument time. The agent talks the problem through
  with the operator, writes the spec (targets, criteria and how each is
  measured, budget, what is missing) and a campaign plan, and asks the
  operator to approve both with a blocking question. Nothing runs before
  that approval.
- **The strategy's phases.** The standard strategy: explore with a
  space-filling design (S1); write the peak processing and identify the
  peaks, approved by the operator and then locked (S2a); fit a model (S2b);
  search it in silico (S3); test the best candidates (S4); refine in batches
  the model chooses (S5); validate (S6) (ADR-0017). The valves strategy
  splits the problem by column (S1a, S1b) and joins the two models through
  the valve timing.
- **Throughout.** The agent journals every decision (`DECISION:` entries),
  reads every finished run, and asks when a decision is not its own.
- **The end.** A report from a fixed template, with a companion notebook
  (`report/companion.py`) that rebuilds every figure from Tiled; a
  post-mortem; proposed hints; and a blocking question: which method. The
  campaign ends there, in the chat; there is no "finish" step.

## Who decides what

| Decision | Who |
|---|---|
| The problem, the mixtures, the budget | the operator |
| The campaign plan | the agent proposes, the operator approves (blocking) |
| Strategy, phases, each phase's design | the agent, within the approved plan |
| Each run's methods and gas | the agent, within the limits and the setup's checks |
| Peak processing; which methods to run next | the agent (its own code and model); the processing is locked after the operator's review |
| The criteria (floors and objective) | the agent proposes in the spec, the operator approves |
| Peak identities | the agent, the operator approves |
| Widening any limit; signing a safety table; hints into later campaigns | the operator |
| Stopping a run | the agent (`plan stop`), the operator always (also the kill switch) |

The rule of thumb: what costs instrument time is decided by code inside a
plan; what changes what the code does is decided by the agent; what touches
safety or hardware is decided by a human.

## How the operator and the agent talk

- **In the web interface** (ADR-0021), reached through the SSH tunnel
  at `http://localhost:8420`. The operator starts a campaign there with a
  first message and any files, and the page makes it the setup's active
  campaign: the one `pi-bridge` runs pi for. The chat streams the agent's
  text, its steps folded, its figures and its questions; the side panel
  shows its documents, figures, runs, analysts and the journal. Several
  chats per campaign (`/new`, `/resume`), and switching campaigns when the
  setup is quiet, without a container restart.
- **In a terminal chat**, attached to the same pi
  (`gc-agent chat <setup>`). The page and any number of terminal chats show
  the same conversation live, and closing one leaves the agent working
  (ADR-0020). A decision made in conversation exists only once the agent
  has journaled it.
- **Questions.** The agent asks with `ask_operator`: one question, 2–4
  options and its recommendation. *Blocking* questions wait; *timed* ones
  proceed with the recommendation after 15 minutes, and stop their clock
  for good at the operator's first key in the card. The question also goes
  to the operator as a Mattermost direct message, with a link to the card
  on the page. It is answered from the page or any terminal chat,
  including one opened after it was asked; the first answer wins, the
  agent reads who gave it, and the page journals it with the name.
  Questions are not a safety control: the limits refuse whatever the
  answer.
- **Notes.** The page's "Note", or `gc-agent journal <setup> --by <name>
  "..."`, puts a note in the journal under a name ("I changed the septum at
  14:10"), without starting a turn.
- **Alerts.** The kill switch, a device that didn't reach its safe value, a
  run that died, the model endpoint down, and an agent idle after a long
  turn reach the operator by Mattermost.
- **Stops.** On the page: pause the agent (its turn ends, a plan goes on),
  stop the run (before its next injection), the emergency stop (the kill
  switch); each with the person's name.
- **Watching.** The page; `lab-agent-gate status`, each run's log in the
  exchange dir, Tiled's own web UI.

## The runtime: pi

Chosen 2026-09-18 over OpenCode. Requirements: open source, any
OpenAI-compatible model, a shell tool, instruction and skill files, headless
runs with session resume. OpenCode offered more (built-in permissions, native
subagents, an HTTP server mode), but those are layers this design doesn't
count as safety controls, and its compaction hook was experimental. pi is a
minimal harness with stable extension hooks, meant to be run in a container.
It is pinned in the agent's image (1.5.2), and runs in RPC mode
behind `pi-bridge` (ADR-0020).
