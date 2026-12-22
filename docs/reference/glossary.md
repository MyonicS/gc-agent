# Glossary

The words these docs use, in alphabetical order, each in a sentence or two
with a link to the page that explains it. Names in `code` are commands,
files or services; the rest are ideas.

Acceptance checks
:   The sandbox checks run inside a setup's agent container: the agent can
    reach nothing it must not (the network, the secrets, the hosts derived
    from the setup). They must all pass before an agent goes near hardware.
    See [First checks](../lab/first-checks.md) and
    [`gc-agent acceptance`](command.md#acceptance).

Active campaign
:   The one campaign per setup that pi currently runs for, set on the page
    (`state/active/campaign.json`). Without one, no pi runs. See
    [Campaigns](../concepts/campaigns.md).

Agent
:   The LLM agent that develops a GC method: pi, in the agent container,
    with no network and no secrets, reaching the instrument only through
    the gateway. See [The system](../concepts/overview.md).

Agent socket
:   The gateway's Unix socket, the agent's only way to the instrument
    (`state/agent-socket/agent.sock`). See [The lab folder](lab-folder.md#state).

Analyst
:   A kind of subagent: the agent hands it one analysis of existing data
    (the `analyze` tool) and gets back only its summary. See
    [What the agent is told](agent-instructions.md).

Audit log
:   `state/audit.jsonl`: every gateway request and every operator action,
    as a hash chain. A fresh start begins a new chain. See
    [The lab folder](lab-folder.md#state).

AUX pressure
:   An auxiliary pressure channel of the GC. A method may change one only
    within its range in `limits.json`. See [limits.json](limits.md#aux-pressures).

Backup
:   One setup's data folder and the settings in one file, made by
    `gc-agent backup`. See [What a backup packs](lab-folder.md#what-a-backup-packs).

Bluesky
:   The experiment-orchestration library GC-agent's plans are written in.
    Each run is a Bluesky plan in a process of its own. See
    [Plans](plans.md) and
    [ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md).

Bran
:   The name of one of the two instruments GC-agent was built on: a GC with
    a gas-sampling valve, a molsieve column and four gas flow controllers.
    The repository's `setups/bran/` describes it, as an example. See
    [setup.yaml](setup-yaml.md#examples).

Caddy
:   The web server in front of the web interface. It listens only on a socket in
    the lab folder, reached through an SSH tunnel; no port is published,
    unless `lab.yaml` sets `page.local_port` (then on `127.0.0.1` only).
    See [Day to day](../lab/operating.md).

Campaign
:   One method-development job: a problem from the operator, a spec, runs on
    the GC, and a final report. It belongs to one setup. See
    [Campaigns](../concepts/campaigns.md).

ChemStation
:   Agilent's GC software on the GC PC. The ChemStation GC server drives it
    through a macro and shared folders. See
    [Connect an Agilent GC](../lab/agilent-chemstation.md).

CO2 front
:   The time at which CO2 starts to leave the column before the molsieve,
    measured at a given oven temperature and inlet pressure. The signed
    table of fronts bounds the molsieve window. See
    [limits.json](limits.md#the-molsieve-block).

Companion notebook
:   `report/companion.py` in the campaign folder: a script (or notebook)
    that rebuilds every figure and table of the final report from the data,
    so a reader can check it. See [Campaigns](../concepts/campaigns.md).

Compose project
:   A setup's containers as Docker Compose runs them, `gc-agent-<setup>`;
    the page's is `gc-agent-lab`. `gc-agent up` writes each into the lab
    folder. See [The lab folder](lab-folder.md#compose).

Dev build
:   Images built from the working tree as it is, uncommitted edits
    included (`gc-agent up --dev`, `gc-agent build --dev`), marked "dev"
    everywhere. See [`gc-agent build`](command.md#build).

Device file
:   One YAML file per piece of hardware in a setup's `devices/`, naming its
    class and its hardware settings only. See
    [Device files](setup-yaml.md#device-files).

`doctor`
:   `gc-agent doctor <setup>`: one green or red line per link of a setup.
    Information only. See [`gc-agent doctor`](command.md#doctor).

Exchange folder
:   `data/<setup>/exchange/`: run logs, sidecars and files GC-agent writes
    for the agent, read only in its container. See
    [The lab folder](lab-folder.md#exchange).

Export
:   One campaign in one zip (`data.h5`, the agent's folder, its sessions,
    the logs, the settings), for working elsewhere and publishing. See
    [`gc-agent export`](command.md#export) and [Data](../concepts/data.md).

Fresh start
:   `gc-agent fresh-start`: a clean period on one setup before a blind
    campaign. The data folder is archived and the GC's methods except the
    templates are moved away, so the agent sees nothing earlier. See
    [`gc-agent fresh-start`](command.md#fresh-start).

Gas control PC
:   The PC that runs the gas system's own control software and its OPC
    server; GC-agent sets flows there through an OpenOPC2 gateway. See
    [Gas devices](../lab/gas.md).

Gas-sampling valve
:   The valve that injects a gas sample from the sample loop into the GC.
    Its LOAD and INJECT times are bounded in `limits.json`. See
    [limits.json](limits.md#valves).

Gateway
:   The service that answers the agent's requests on the agent socket:
    it checks each one (the kill switch, the plan's config, the methods,
    the limits) and hands runs to the runner. Restartable at any time. See
    [The gateway](../agent/gateway.md).

GC PC
:   The Windows PC that runs the GC's software (ChemStation for an Agilent
    GC). See [Connect an Agilent GC](../lab/agilent-chemstation.md).

GC server
:   An HTTP service in front of one GC: it lists, reads and writes methods
    within the limits, starts runs and returns raw data. GC-agent has two:
    the ChemStation server and the simulator. See
    [The GC server's API](gc-server-api.md).

GC skill
:   The setup's `gc/` folder: the agent's text about this GC (channels,
    columns, sample path, what each setting does). Loaded into pi as the
    `gc-instrument` skill. See [Describe your GC](../lab/gc-skill.md).

`gc-sim`
:   The simulated GC: a model of the on-line GC `bran` behind the GC server's API, whose
    runs come back at once. See [The simulator](../concepts/simulator.md).

Hints
:   Lessons the agent keeps across a setup's campaigns, in
    `/scratch/hints/` with an index. Drafts for the operator go to
    `hints/proposed/`. A fresh start keeps only the ones you choose. See
    [What the agent is told](agent-instructions.md).

Injection
:   One GC run: one method, one sample (one vial with an autosampler), one
    chromatogram. A plan runs one or more injections. See [Plans](plans.md).

Journal
:   A campaign's append-only notes, the agent's and the operator's
    (`gc-agent journal`), outside the agent's context: what it reads back
    after a compaction. See [Campaigns](../concepts/campaigns.md).

Kill switch
:   The file `state/KILL`. While it exists, no run starts, a running one
    aborts and every gas device goes to its safe value. Engaged from the
    page or with `gc-agent kill`. See [Safety](../concepts/safety.md).

Lab folder
:   `/srv/gc-agent` (or `$GC_AGENT_LAB`): everything specific to one lab,
    its settings, secrets and data. See [The lab folder](lab-folder.md).

Lab PC
:   The Linux computer that runs GC-agent: every setup's containers and the
    web interface. A desktop PC or a server, separate from the GC PC, which
    it reaches over the network. See [Install the lab PC](../lab/install.md).

Limits file
:   `limits.json` in a setup's folder: the hard limits on every method the
    GC server may write for that GC. See [limits.json](limits.md).

Liquid GC
:   The second instrument GC-agent was built on: a GC with a liquid
    autosampler. The repository's `setups/liquid-gc/` describes it, as an
    example. See [setup.yaml](setup-yaml.md#examples).

`llm-proxy`
:   The agent's only route to a model. It knows the models by short name,
    holds the API keys and refuses any name not in `models.toml`. See
    [models.toml](settings.md#modelstoml) and
    [ADR-0016](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0016-the-proxy-owns-the-model-list.md).

MFC
:   Mass flow controller: a gas device that sets a flow. In a setup it is a
    `MassFlowController` device with limits and a safe value. See
    [Device files](setup-yaml.md#massflowcontroller) and
    [Gas devices](../lab/gas.md).

Method
:   A GC method on the GC PC (an Agilent `.M` folder): oven, inlets,
    valves, detectors. The agent runs existing methods and creates new ones
    from templates. See [The GC server's API](gc-server-api.md).

Method check
:   A check GC-agent runs on every GC method before it is created, when a
    run starts and before each injection, on top of the GC server's limits.
    A setup turns checks on in `setup.yaml`; today there is one,
    `molsieve_window`. See [Limits and checks](../lab/limits-and-checks.md).

Molsieve window
:   The time a method switches the molsieve column into the sample's path.
    It must close before the CO2 front arrives, with a margin; the rule is
    checked on every method. See [limits.json](limits.md#the-molsieve-block)
    and [ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md).

Notifier
:   Where questions and alerts go when the operator isn't watching the
    page: none, or Mattermost. See [lab.yaml](settings.md#labyaml).

ophyd
:   The device library of Bluesky. The GC and the MFCs are ophyd devices.
    See [The packages](packages.md).

OpenOPC2
:   The gateway through which GC-agent reads and writes OPC DA tags on the
    gas control PC. See [Gas devices](../lab/gas.md).

Operator
:   The person responsible for a setup's campaigns: approves the spec,
    answers the agent's questions, signs limits, engages the kill switch.
    `setup.yaml`'s `operator` is who gets the notifications. See
    [Day to day](../lab/operating.md).

Period
:   The time since a setup's last fresh start, recorded with its check in
    `state/ABOUT.json`. See [`gc-agent fresh-start`](command.md#fresh-start).

pi
:   The coding-agent program the agent runs in, in RPC mode, with GC-agent's
    instructions, skills and extensions. See
    [What the agent is told](agent-instructions.md).

`pi-bridge`
:   The agent container's main process: it holds pi and lets the page and
    any number of terminal chats share one conversation. See
    [ADR-0020](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0020-pi-in-rpc-mode-behind-pi-bridge.md).

Plan
:   A pre-defined Bluesky procedure the agent may request by name with a
    JSON config, such as `injections`. The agent can run nothing else on
    the instrument. See [Plans](plans.md).

Question
:   A question the agent asks the operator (the `ask_operator` tool),
    shown on the page and sent through the notifier, answered from the page
    or a terminal chat. See [What the agent is told](agent-instructions.md).

Read-back
:   A method's parameters as the GC server reads them from the method file.
    The checks run on it. See [The GC server's API](gc-server-api.md).

Report
:   The campaign's final report, `report/report.md` in its folder: the
    recommended method, the criteria, the path to it, each claim with its
    evidence. See [Campaigns](../concepts/campaigns.md).

Reviewer
:   A kind of subagent: it reviews a piece of the agent's work (the spec,
    the peak assignment, the report) and returns its findings (the `review`
    tool). See [What the agent is told](agent-instructions.md).

Run
:   One execution of a plan, in a process of its own, with a tag, a log and
    a sidecar in the exchange folder. One run holds one or more injections;
    one run at a time per setup. See [Plans](plans.md) and
    [ADR-0018](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0018-each-run-in-its-own-process.md).

Runner
:   The service that starts each requested run as a process and watches
    it, and closes the gas when a run cannot. See
    [`gc-agent runner`](command.md#runner).

Safe state
:   The value each gas device goes to at the end of every run that set it
    and when the kill switch is engaged (`safe_state` in `setup.yaml`;
    0 for an MFC). The GC has none. See
    [setup.yaml](setup-yaml.md#safe_state).

Scratch folder
:   `data/<setup>/scratch/`, `/scratch` in the agent's container: the only
    folder the agent can write. See [The lab folder](lab-folder.md#scratch).

Settings
:   The files people edit and commit in `settings/`: `lab.yaml`,
    `models.toml` and each setup's folder. See [Settings](settings.md) and
    [setup.yaml](setup-yaml.md).

Settings in effect
:   The copy of the settings that `gc-agent up` saved and that every
    service reads. A saved edit changes nothing until the next `up`. See
    [The lab folder](lab-folder.md#the-settings-in-effect) and
    [ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md).

Setup
:   One GC and the hardware around it, described by one folder
    (`setup.yaml`, device files, the GC skill, `limits.json`), with its own
    containers, data and agent. See [The setup folder](../lab/setup-folder.md)
    and [setup.yaml](setup-yaml.md).

Sidecar
:   A run's JSON record in the exchange folder: its config, uid, one row
    per injection, its error. See [The lab folder](lab-folder.md#exchange).

`sim-gc`
:   The example setup on the simulated GC, which `gc-agent init` copies into
    a new lab folder; it reads the GC skill of `bran`, and its limits are those of `bran`
    with the split ratio fixed at 4. Not to be confused with `gc-sim`, the
    simulator program it runs. See
    [The simulator](../concepts/simulator.md).

Skill
:   A folder of instructions (`SKILL.md`) pi loads on demand: knowledge
    about GC, method development, a strategy, or the setup's GC. See
    [What the agent is told](agent-instructions.md).

Spec
:   `spec.md` in a campaign's folder: the problem, the targets, the floors
    and the objective, the budget and the strategy, written by the agent
    and approved by the operator before anything runs. See
    [Campaigns](../concepts/campaigns.md).

Split ratio
:   The ratio of the inlet's vented flow to its column flow. A method may
    change it only within `limits.json`'s bounds and the inlet's total-flow
    limit. See [limits.json](limits.md#inlets).

Strategy
:   A skill that lays out a campaign's phases (`standard`, or `valves` for a
    GC with a switching valve); `setup.yaml` names the ones offered. See
    [setup.yaml](setup-yaml.md#strategies).

Subagent
:   A short-lived pi process the agent starts for one task, whose summary
    comes back: an analyst or a reviewer. Its model is set in
    `models.toml`'s `[roles]`. See [What the agent is told](agent-instructions.md).

Template method
:   A validated method on the GC that new methods are made from: the GC
    server copies it and changes only what the request names, within the
    limits, and never overwrites a method. `gc.templates` lists the ones a
    fresh start keeps. See [The GC server's API](gc-server-api.md) and
    [ADR-0003](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0003-gc-method-generation.md).

Tiled
:   The data server the runs are stored in: each setup's own, or a node on
    an external one. See [Data](../concepts/data.md).

`tiled-ro`
:   The agent's read-only way into Tiled: a proxy that passes only reads,
    with a read-only key the agent never sees. See [Data](../concepts/data.md).

Vial
:   An autosampler position. A run names one on a GC with an autosampler,
    and only the vials `setup.yaml` allows. See
    [setup.yaml](setup-yaml.md#gc_server).

Watchdog
:   The service that checks a setup every five minutes for a model backend
    that is down or an agent left idle after a long turn, and alerts. See
    [`gc-agent watchdog`](command.md#watchdog).

Web interface
:   The browser page where the operator starts campaigns, chats with the
    agent, answers questions, sees runs and chromatograms, and engages the
    kill switch. See [Day to day](../lab/operating.md) and
    [ADR-0021](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0021-the-browser-as-the-operators-interface.md).
