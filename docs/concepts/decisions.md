# The core decisions

GC-agent is the result of a series of design decisions, most of them about
keeping an LLM agent useful on a real instrument without letting it put the
instrument at risk. This page gives each one in a few sentences: what was
decided, why, and what it costs. Each links its architecture decision record
(ADR), where the full reasoning and the alternatives are, and the paper
where it discusses the point.

## The agent and the instrument

### The agent never touches the hardware

The agent can only request pre-defined plans from a gateway, which checks
every request against fixed limits; tested code then runs the plan. With
current LLMs and coding agents it is easy to hook an agent straight up to an
instrument, but in a lab with flammable gases and columns that a wrong valve
setting can ruin, the agent's mistakes must not reach the hardware. The cost
is flexibility: an experiment the plans don't offer needs new, reviewed plan
code. ([ADR-0012](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0012-setup-is-the-unit-of-configuration.md),
[ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md);
the paper, section 2.1; [The safety model](safety.md))

### Limits live in the hardware; plans are plain Bluesky

Each gas setpoint's limits are set in the gas control software and mirrored
in the device's file, so the device refuses a bad value and the hardware
refuses it again, for every client, not only the agent. A plan is a short
piece of ordinary [Bluesky](https://blueskyproject.io/bluesky/) code that
reads from top to bottom, with no wrapper that rewrites what it does. The
cost: until the limits can be read from the hardware itself, the device
files have to be kept in step with the gas control software by hand.
([ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md))

### Methods are edited copies of templates, within a limits file

A new GC method is always a copy of a validated template with a few values
changed byte by byte, checked against the setup's limits file before
anything is written, and never overwrites an existing method. This makes
"everything else unchanged" true by construction, and lets every method be
checked before the instrument ever loads it. The cost is that each newly
editable parameter needs its own validated test files, and methods pile up
in the library.
([ADR-0003](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0003-gc-method-generation.md),
[ADR-0005](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0005-gc-carrier-template-family.md),
[ADR-0010](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0010-pressure-in-bar-above-the-method-xml.md))

### An instrument's own safety rules are code that ships with GC-agent

Some rules belong to one instrument, such as the molsieve window on the
example on-line GC, whose closing time is bounded by a table the operator
signs. Such a rule is a check whose code ships with GC-agent, reviewed and
tested; a setup only names it and holds its numbers. A settings file can
therefore never run code, and an update can't break a check unnoticed. The
cost: a lab with a new kind of rule adds code to GC-agent rather than a line
to a file.
([ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md))

### A setup is the unit of configuration

One instrument is one folder: a manifest, one file per device naming its
class from a short allowed list (never an import path), the limits file and
the agent's description of the instrument. It is loaded strictly: an
unknown key or a missing file refuses the setup rather than running it with
less protection than it seems to have. Each setup has its own gateway,
runner, kill switch and containers, so one instrument's problem never stops
another. The cost is one container stack per setup, and a strict loader to
maintain. ([ADR-0012](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0012-setup-is-the-unit-of-configuration.md))

### The GC server runs off the GC PC, behind an HTTP API

The vendor software stays alone on its Windows PC; a server on the lab PC
reaches it through shared folders and a small macro, and offers methods,
runs and raw traces over HTTP. The vendor's quirks stay in one place, the
server is updated like everything else, and GC-agent needs only the
server's address and API, so another vendor's GC means another server, not
changes to GC-agent. The cost: the GC PC shares folders over the network,
and the server can't run without them.
([ADR-0011](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0011-gc-server-off-the-gc-pc.md);
[Connect another GC](../lab/other-gc.md))

### The simulated GC sits behind the same API

The simulator is a GC server of its own, built on the real server's code,
so that everything after it (the device, the database, the gateway, the
agent) can't tell it from the real instrument. That makes it a fair demo and
a fair testbed for the agent's harness; replaying measured runs couldn't do
either, since their chromatograms don't follow the method. The cost is that
it is only as good as the data it was fitted to.
([ADR-0015](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0015-simulated-gc-behind-the-server-api.md);
[The simulator](simulator.md))

### The raw data go to Tiled before anything else

When an injection ends, the GC device writes the raw traces to
[Tiled](https://blueskyproject.io/tiled/), and only then records the
injection, with a reference to them. The raw trace is the ground truth: once
it is stored, anything that goes wrong later means rerunning the analysis,
not the injection. The cost is that the device holds a key that can write to
the database. ([ADR-0002](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0002-gc-chromatogram-data-path.md),
[ADR-0004](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0004-gc-raw-storage-dual-layout.md); [Data](data.md))

## The agent's work

### The agent processes its own chromatograms

There is no fixed peak detector or scoring function in GC-agent. The agent
writes its own processing, the operator reviews the detected and named peaks
on the first runs, and the processing is then locked by its hash, so the
model is never fitted to data whose extraction changed under it. Methods are
judged by the criteria in the approved specification, computed from named
peaks. The cost: the result rests on code the agent wrote, and the control
is the operator's review.
([ADR-0017](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0017-the-agent-processes-and-models.md))

### Model-based optimisation, not Bayesian optimisation

The default strategy fits a physical model of retention and peak width,
searches it in silico, and measures only its best proposals, refitting
after each batch. Bayesian optimisation treats the GC as a black box and
needs every chromatogram turned into a correct score without supervision;
on heterogeneous real data no peak-detection settings proved reliable
enough, while agent-assigned peak tables reviewed by the operator, fed into
a thermodynamic model, worked with fewer iterations. The cost: every peak
must be assigned, a wrong model can mislead (which is why each batch tests
it), and the agentic route can't be benchmarked against a black-box one
with a simple best-so-far curve. The agent can still write a Bayesian
optimisation loop itself as a fallback.
([ADR-0017](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0017-the-agent-processes-and-models.md);
the paper's Supplementary Note S1; [Campaigns and the agent](campaigns.md))

### Frontier models for method development

GC-agent works with any OpenAI-compatible model, and was first meant to run
on open-weight models that need little hardware. A small open-weight model
(GLM 5.3 Flash) handled simple workflows, such as starting injections and
simple analyses, but assigning many peaks across many chromatograms was
beyond it: it got stuck in loops, and tuning the instructions became a game
of whack-a-mole. Frontier models generally got the assignments right on the
first try; in a small peak-assignment test on more than 100 chromatograms,
they made six or fewer errors against 34. The paper's campaigns therefore
ran on a frontier model, at a cost of $64 and $125. Without one, the
framework can still improve methods, but with much more human help, such as
hand-labelled peak tables.
(The paper's Supplementary Notes S2 and S4; [Choosing a model](../start/models.md))

## The fence

### The proxy owns the model list

The agent knows models only by short names; `llm-proxy` knows what each
name means, adds the API key, and refuses any name not on the operator's
list. Since the agent's own settings are in its writable folder, a list kept
there would not bind it: whatever it can name, it could reach. The cost is
that adding a model is an edit, a commit and a restart.
([ADR-0016](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0016-the-proxy-owns-the-model-list.md))

### Each run in its own process

The gateway's API only checks and records requests; a runner starts each
plan as a fresh process and watches it. Restarting the gateway, an update,
or Docker stopping a container no longer kills a run with gas flowing: the
run aborts and closes the gas itself, and if it dies outright the runner
closes the gas for it. A plan is never restarted by itself. The cost is one
more process per setup, and a run that hangs can let gas flow for up to 15
seconds before the runner steps in.
([ADR-0018](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0018-each-run-in-its-own-process.md))

### The gateway in a container; the lab network is the trusted zone

Every part of a setup is a container of one Docker Compose project, with
restart rules and health checks, so nothing is started by hand after a
reboot. The agent's container is on a network with no route out; only the
two proxies bridge it to the trusted network, and each secret is mounted
only into the service that uses it. The cost: the runner's container must
not be recreated during a run, which `gc-agent up` refuses to do.
([ADR-0019](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0019-the-gateway-in-a-container.md);
[The setup's containers](../agent/container.md))

### pi in RPC mode, behind pi-bridge

The agent's runtime is [pi](https://github.com/earendil-works/pi), a
minimal open-source coding agent with stable extension points, chosen over
OpenCode, whose extra features (built-in permissions, native subagents) are
layers this design doesn't count as safety controls. pi runs in its RPC mode
behind `pi-bridge`, which owns its input, lets only an allowlist of commands
through, and serves any number of chats at once, in the browser and the
terminal. The agent can't open the channel its answers travel on, so it
can't answer its own questions, and a closed chat changes nothing for the
running agent. The cost: the bridge follows pi's protocol, and one more
service holds the open questions in memory.
([ADR-0020](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0020-pi-in-rpc-mode-behind-pi-bridge.md))

## The operator's side

### The browser as the operator's interface

A web interface, outside the agent's reach, holds the chat, the questions, the
agent's documents and figures, the runs, the settings and the emergency
stop, so that a chemist needs no terminal day to day. It reaches each
setup's agent through a group the agent never has, takes the user's
identity only from the front door (Caddy), shows the agent's files as data,
and its emergency stop only writes the kill-switch file, so it works with
the gateway down. The cost is a bigger target than a terminal, kept small
by reaching it only through an SSH tunnel by default.
([ADR-0021](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0021-the-browser-as-the-operators-interface.md))

### One lab folder, the `gc-agent` command, and no Docker socket

Everything specific to a lab is in one folder on the lab PC: the settings in
git, the secrets, each setup's data. Whatever needs Docker (starting a
setup, a backup, a fresh start) is a `gc-agent` command typed at the lab PC
by a person; no service, the page included, holds the Docker socket, since
that would put a web server's bugs one step from root on a PC that drives
instruments. The cost: every change to a running setup is a line typed in a
terminal on the lab PC.
([ADR-0022](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0022-the-box-one-lab-folder-and-the-gc-agent-command.md);
[The lab folder](../reference/lab-folder.md))

### Settings take effect by switching to a saved copy

The services never read the files people edit. `gc-agent up` refuses
uncommitted settings, saves the committed ones as a copy and switches to
it, and every run records the commits of its code and settings. So "what
ran" is always a commit a paper can cite, and a file saved by mistake changes
nothing. The page may optionally edit the settings files, but it never
commits them or puts them into effect. The cost: every change is an edit, a
commit and an `up`.
([ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md),
[ADR-0024](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md))

### A setup's own Tiled by default, and a fresh start for a blind campaign

By default each setup runs a small database of its own, with nothing to set
up; a lab may point a setup at its existing Tiled instead. A fresh start
moves everything a setup's campaigns produced into an archive and starts
with an empty database, so "this campaign saw no earlier data" is a check
anyone can verify. Within one period, a campaign can read the earlier ones,
which is what a follow-up campaign wants. Fresh starts need the setup's own
Tiled. ([Data](data.md); [Campaigns and the agent](campaigns.md#follow-up-campaigns-and-blind-ones))

### Questions, hints and budgets are not safety controls

The agent's questions, its hints from earlier campaigns and the budget in
its specification all shape how it works, and all of them depend on the
agent following its instructions. None is counted on for safety: the limits
refuse an unsafe value whatever was answered, and no time, gas or money
budget is enforced automatically. The operator watches and stops.
([The safety model](safety.md#what-this-does-not-protect-against))

### The emergency stop lets the GC finish its method

Stopping a GC in the middle of a method is unwise, so the emergency stop
turns the gas off and aborts the run, and the GC finishes the method it is
running, with the page saying so. The last injection's data still reach the
database, marked as coming after the abort.
([The safety model](safety.md#stopping-everything))

### Python 3.13, one uv workspace, Linux only

All packages live in one [uv](https://docs.astral.sh/uv/) workspace with one
lock file and one environment, so code is shared between packages without
publishing it. The lab PC runs Linux; the GC PC keeps its vendor software.
([ADR-0001](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0001-uv-workspace.md))

## Decided, not built yet

- **An EPICS control layer for gas devices.** Gas devices would be driven by
  a small EPICS server (an "IOC") on its own PC next to the MFCs, holding the
  limits itself and closing the flows if it stops hearing from the lab PC.
  Today gas devices are reached through the vendor's OPC-DA interface.
  ([ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md))
- **A real login in front of the page**, with an existing login service
  (such as Authelia or oauth2-proxy), never one of GC-agent's own. For now
  whoever has the SSH tunnel open is the page's one user.
- **Prebuilt images and an install script.** For now the images are built on
  the lab PC from the repository.

## Considered and not chosen

| Alternative | Why not |
|---|---|
| A ready-made agent platform with its own web page (such as Hermes Agent or OpenClaw) | its plugins would have to be ported and the fence rebuilt around it, it releases often, and a trusted page for the stops and the limits would still be needed |
| A chat app (Mattermost) for talking to the agent | it is used for notifications only; the conversation and the answers stay in the page |
| LiteLLM instead of `llm-proxy` | a large dependency for a proxy of a few hundred lines, and the refusal rules would have to be rebuilt in its configuration |
| A chat interface for models (Open WebUI, LibreChat) | made for chatting with a model, not for watching a long-running agent with tool calls and blocking questions |
| JupyterLab on the lab PC | figures and the report are on the page and the companion notebook is a download |
| A container manager (Portainer) | a chemist would see containers, not setups and campaigns |
| A ready-made operating system image | the easiest install, but it would mean maintaining an operating system |
| Bluesky's queue server for running plans | it loads devices once instead of for each run, needs Redis, and has its own permission model; the runner reuses what was there |
| A new container per plan, or a service behind the page, holding the Docker socket | a path from the agent, through the gateway or the page, to root on the lab PC |
| A built-in optimiser or a fixed scoring function | a fixed detector must work on every method unattended, and a composite score can't state criteria about named compounds |
| Replaying measured runs as a simulator | a replayed chromatogram doesn't change when the method does |
| One shared Tiled with a filter per period | the claim "nothing earlier was visible" would rest on GC-agent's own filter |
| The page committing settings or putting them into effect | committing and `up` are one paste each at a terminal; a page that commits could be turned into a way into the operator's account |
| A database of device definitions (happi) | it imports whatever class an entry names; a short allowed list does the job for a handful of devices |
