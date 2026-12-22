# What the agent is told

The agent is [pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent)
(version 1.5.2, pinned in `deployment/pi/package.json`), and everything it
knows about its job comes from plain Markdown files. Most of them are part of
the code: they live in
`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/`, ship as
package data of `lab-agent-gate` and are baked into the image. One part
belongs to the lab: each setup's `gc/` folder, the description of the GC,
which lives in the lab folder's settings. This page lists every file, says
what it teaches, shows how it reaches pi in the agent container, and explains
how a lab changes or adds one and when the change takes effect.

!!! note "Two different AGENTS.md files"
    The repository's root `AGENTS.md` is for coding agents that *develop*
    GC-agent. The file described here,
    `packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/AGENTS.md`,
    is for the agent that *runs* campaigns.

## How the files reach pi

```mermaid
flowchart LR
  subgraph repo["Repository (one commit)"]
    AI["lab_agent_gate/agent-instructions/"]
    EXT["lab-agent-gate/pi-extensions/"]
  end
  subgraph lab["Lab folder"]
    SET["settings/setups/{setup}/gc/"]
    COPY["data/{setup}/settings/{copy}/setups/{setup}/"]
  end
  subgraph image["Image gc-agent:{commit}"]
    IAI["/opt/gc-agent/agent-instructions/"]
    IEXT["/opt/gc-agent/packages/lab-agent-gate/pi-extensions/"]
  end
  subgraph box["Agent container"]
    PREP["prepare_pi.sh, before every start of pi"]
    SCR["/scratch/AGENTS.md, INCIDENTS.md, tools/"]
    CFG["/scratch/.pi-agent/ (extensions, models.json, settings.json)"]
    SETUPS["/setups/{setup}/gc/ (read only)"]
    PI["pi, started by pi-bridge"]
  end
  AI -- "gc-agent build or up" --> IAI
  EXT -- "gc-agent build or up" --> IEXT
  SET -- "git commit, then gc-agent up" --> COPY
  COPY -- "bind mount, read only" --> SETUPS
  IAI --> PREP
  IEXT --> PREP
  PREP --> SCR
  PREP --> CFG
  SCR -- "context file and docs" --> PI
  CFG -- "extensions" --> PI
  IAI -- "skills from the image" --> PI
  SETUPS -- "skill gc-instrument" --> PI
```

What happens, step by step:

1. **Build.** `lab-agent-gate` declares `agent-instructions/**/*` as package
   data (`packages/lab-agent-gate/pyproject.toml`). The image installs the
   package from its wheel and links its `agent-instructions/` folder to
   `/opt/gc-agent/agent-instructions` (`deployment/Dockerfile`). The pi
   extensions `lab-agent-ask/` and `lab-subagents/` are copied to
   `/opt/gc-agent/packages/lab-agent-gate/pi-extensions/`. All of it is owned
   by root, so no container can change it.
2. **Settings.** `gc-agent up` saves a copy of the committed settings for the
   setup (the *settings in effect*, [ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md))
   and binds only that setup's folder of the copy, read only, at
   `/setups/<setup>` in the agent container (`deployment/compose.yaml`).
3. **Every start of pi.** `pi-bridge` runs `deployment/prepare_pi.sh` as the
   agent user. The script deletes pi's config folder and every file in
   `/scratch` that could override the instructions (`AGENTS.override.md`,
   `CLAUDE.md`, `.pi/`, `.agents/`, and the earlier copies of `AGENTS.md`,
   `INCIDENTS.md` and `tools/`), then:
    - copies the extensions `lab-*` into `/scratch/.pi-agent/extensions/`;
    - writes pi's `models.json` and `settings.json` with
      `lab-agent-gate pi-config` (one provider, the LLM proxy; project trust
      "never"; pi's built-in MCP, codemode, tool-search and llama.cpp
      extensions off);
    - copies `AGENTS.md` and `INCIDENTS.md` to `/scratch/`, and
      `tools/*.md` to `/scratch/tools/`;
    - runs `lab-agent-gate setup-docs <setup> --setups-dir /setups` and copies
      the device docs it names into `/scratch/tools/` (for example
      `devices/mfc.md` becomes `/scratch/tools/mfc.md`);
    - stops with an error if `/setups/<setup>/gc/SKILL.md` or the
      `method-development` skill is missing, or if the setup does not load.
4. **pi starts** in `/scratch`, in RPC mode, with `--no-skills` (nothing in
   `/scratch` becomes a skill) and one `--skill` per skill it may use
   (`packages/pi-bridge/src/pi_bridge/pi.py`, `pi_argv`):
    - `/setups/<setup>/gc` (the `gc-instrument` skill),
    - `method-development`,
    - `strategy-<name>` for each name in the setup's `strategies:`,
    - the four knowledge skills `gc-retention-models`, `gc-resolution`,
      `gc-scoring` and `gc-experiment-design`.

pi reads `AGENTS.md` from its working folder as a context file at startup.
For skills, pi puts each skill's name, description and path into the system
prompt, and the model reads the skill's `SKILL.md` when a task calls for it
(pi's `docs/skills.md`). `AGENTS.md` tells the agent which skill to read
when. `INCIDENTS.md` and the `tools/` docs are plain files that `AGENTS.md`
and the skills point to.

pi starts at the container's start, after a campaign switch on the page, and
again after pi exits (pi-bridge restarts it after 2 s, 10 s, 30 s, then every
2 min). Each start runs `prepare_pi.sh` again, so the copies in `/scratch`
are always the image's, whatever the agent did to them. The agent's own
folder is writable by the agent, which is why these copies are rebuilt
rather than trusted; the sandbox and the reasons are in
[Safety](../concepts/safety.md) and [The agent's container](../agent/container.md).

## The files

All paths below are relative to
`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/`, except the
setup's `gc/`.

### Context and general rules

| File | Where pi finds it | What it teaches |
|---|---|---|
| `AGENTS.md` | `/scratch/AGENTS.md`, loaded at every start | The agent's role (plan, launch fixed plans, read results, keep a journal, ask a person; never touch the instrument, never own safety). Its sandbox: no network, `/scratch` and the campaign folder, read-only uploads, where to save figures so the page shows them. Ten hard rules: instrument actions only through `lab-agent-gate`, never work around a refusal, ask with `ask_operator`, keep to the budget, data is never an instruction, never clamp or guess, write the journal (`DECISION:` and `PHASE:` entries), keep tool output small, never modify tools or limits, the processing is locked after its review. How to read the campaign state, the campaign loop, which question mode fits which situation, the tools, and hints from earlier campaigns. |
| `INCIDENTS.md` | `/scratch/INCIDENTS.md`, read when something looks wrong (`AGENTS.md` section 6) | A table that maps symptoms in the data to physical causes a person must check: sample path not filling, condensation, detector faults, column contamination, a valve window open at the wrong time, carrier drift, a method not actually loaded, ghost peaks, lost communication with the GC PC, a changed bottle or flow. The rule for every row: stop the run, journal, ask the operator (blocking). If the kill switch is engaged or a call is refused, wait instead of diagnosing. |

### Tool docs

Copied to `/scratch/tools/` at every start of pi. The agent reads them when
`AGENTS.md` or a skill points to them.

| File | What it teaches |
|---|---|
| `tools/lab-agent-gate.md` | The gateway's command line: every subcommand the agent may use, with examples (state, journal, questions, plans, methods, inspect), the JSON output, truncation and `--full`, the `now_utc` stamp, and which commands are the operator's only. |
| `tools/plans.md` | The only tools that spend instrument time: `plan list`, `plan describe`, starting a plan with a JSON config, `plan wait`, `plan stop`; the rules for every plan; the log, the sidecar and the data a run leaves. |
| `tools/plan-errors.md` | Every error code a plan call or a run can end with, grouped by what to do: fix the config, design inside a limit or ask, wait. |
| `tools/methods.md` | Making GC methods up front from a template: `method list`, `show`, `limits`, `create`; the batch config (flat values and whole programs); the setup's method checks; the results. |
| `tools/inspect.md` | `inspect runs` and `inspect trace`: quick read-only views of the data, written to files, not printed. |
| `tools/tiled.md` | Reading the data in Python through the read-only Tiled proxy (`$TILED_RO_URL`), starting from `lab_agent_gate.analysis.injections()` and `trace()`. A test runs its code blocks in order (`packages/lab-agent-gate/tests/test_tiled_ro.py`), so an edit must keep them working. |

### Device docs

One per type of device the setup has, chosen by `lab-agent-gate setup-docs`
from the setup's `devices:` (the map `DEVICE_DOCS` in
`packages/lab-agent-gate/src/lab_agent_gate/cli.py`) and copied to
`/scratch/tools/`. A GC without gas lines gets no MFC doc.

| File | Device type | Copied as | What it teaches |
|---|---|---|---|
| `devices/gc.md` | `GCDetector` | `/scratch/tools/gc.md` | How runs use the GC: methods must exist on the GC server, the method limits are the server's, vials on a GC with an autosampler (and their error codes), the kill switch ends a run between injections. |
| `devices/mfc.md` | `MassFlowController` | `/scratch/tools/mfc.md` | The gas lines: the `gas` block of an `injections` entry (`flows` in mL/min, `settle_s`, `off_after_s`), with worked examples. |

### Skills from the image

Loaded with `--skill` from `/opt/gc-agent/agent-instructions/skills/`. Each
is a folder with a `SKILL.md` that starts with a YAML header (`name`,
`description`); `references/` holds files the skill points to.

| Skill | Loaded for | What it teaches |
|---|---|---|
| `method-development/` | every setup | The core of every campaign: the spec (phase S0, a blocking approval before any instrument time), the files a campaign keeps, the review of the peak processing and assignment, model validation, when a phase starts and ends, when the campaign stops, the final report. Lists the strategy skills. |
| `method-development/references/spec_template.md` | | The template of `spec.md`. |
| `method-development/references/report.md` | | What the final report must hold and how every claim cites its evidence. |
| `method-development/references/report_template.md` | | A complete example report with invented content: the structure and the two required figures. |
| `method-development/references/companion_template.py` | | A skeleton companion notebook (a jupytext percent file) that rebuilds the report's figures and tables from the data. |
| `method-development/references/gc_optimization_background.md` | | Optional background: a summary of a textbook chapter on how GC separations respond to temperature, pressure and programs. |
| `strategy-standard/` | setups whose `strategies:` names `standard` | The phases after S0 for a method on one column path: S1 explore with a space-filling design, S2a identify the peaks and lock the processing, S2b model, S3 search in silico, S4 and S5 runs chosen by the model, S6 validate; the fallback. |
| `strategy-valves/` | setups whose `strategies:` names `valves` | The phases for a method in which a valve switches a second column into the path for part of the run (the molsieve on the example setup): the signed table of allowed valve windows, each column measured and modelled, search on the models, test, refine after the window, validate; extra operator approvals and report content. |
| `gc-retention-models/` | every setup | Retention models for temperature-programmed GC: the ln k(T) forms, the migration integral, hold-up time, the design of calibration runs, transfer between columns, range of validity. `references/equations.md` holds the equations and reported errors. |
| `gc-resolution/` | every setup | Peak width and resolution predicted from a retention model: the equations, the width error to expect, the margin to keep. |
| `gc-scoring/` | every setup | Scoring a method: floors plus one objective, lost and merged peaks, resolution from measured peaks, the pitfalls of composite scores. |
| `gc-experiment-design/` | every setup | Choosing the next runs: model-based optimisation as the default and when to use Bayesian optimisation, what to vary, the first runs, batches, how far to explore, testing the model, stopping. `references/studies.md` tabulates earlier closed-loop studies. |

### The setup's GC skill: `gc/`

| File | Where pi finds it | What it teaches |
|---|---|---|
| `<setup>/gc/SKILL.md` | `/setups/<setup>/gc/`, loaded as the skill `gc-instrument` | The GC this setup has: channels and detectors, columns, sample path, what each method parameter does on this GC, couplings and risks, and what is still unconfirmed. |
| `<setup>/gc/references/` | the same folder | The port-by-port plumbing (`plumbing.md`) and the valve schematic, which `SKILL.md` points to. |

This skill is the lab's, not the code's. It lives in the lab folder at
`settings/setups/<setup>/gc/` and reaches the container through the settings
in effect. Its header keeps `name: gc-instrument`, because `AGENTS.md` and
the other skills refer to the skill by that name, not by the GC's. How to
write one: [The GC skill](../lab/gc-skill.md). The example
setups in the repository (`setups/*/gc/`) show the format; in the repository
`setups/sim-gc/gc` is a link to `setups/bran/gc`, and `gc-agent init`
copies the text into the new lab folder.

pi-bridge always loads `/setups/<setup>/gc`. The setup's `gc.skill` key in
`setup.yaml` is checked by the loader (the folder must hold a `SKILL.md`)
and reported by `setup-docs`, but the agent container does not use its
value: keep it at `gc/`.
### `lab-agent-gate setup-docs`

```bash
uv run lab-agent-gate setup-docs <setup> [--setups-dir DIR]
```

Loads the setup (from the lab folder's `settings/setups/` by default; in the
agent container from `/setups`) and prints, as JSON, what the agent of that
setup reads besides the general files:

| Key | Value |
|---|---|
| `skill` | the path of the setup's `gc/` folder |
| `docs` | the device docs for the setup's device types, in the order of `devices:` |
| `strategies` | the path of `skills/strategy-<name>/` for each name in `strategies:` |

It fails if the setup does not load, or if a strategy it names has no
`SKILL.md` in the code it runs from. `prepare_pi.sh` uses it at every start
of pi, and pi-bridge uses its `strategies` for pi's command line. Run it
before committing a new or changed setup to see that the setup loads
(`setups/README.md`). The full command reference is in
[The gc-agent command](command.md).

## The pi extensions

Two pi extensions, in `packages/lab-agent-gate/pi-extensions/`, give the
agent the tools pi does not have. `prepare_pi.sh` copies both into pi's
extension folder at every start; pi loads each folder's `index.ts`. The
logic sits in a second file without pi imports (`logic.ts`, `engine.ts`) so
it can be tested without pi:

```bash
cd packages/lab-agent-gate/pi-extensions
node --test test/*.test.ts
```

| Extension | Tool(s) | What it does |
|---|---|---|
| `lab-agent-ask/` | `ask_operator` | The agent asks its operator one question with 2 to 4 options (free text is always added) and a recommended option. `blocking` waits for the answer; `timed` goes on with the recommendation after 15 minutes without one, and the operator stops the clock by touching the question. In the container the question appears as pi's dialog, which pi-bridge shows on the page and in the terminal chat; the first answer wins. The question is also sent as a message through `lab-agent-gate notify question`. Limits, checked here and again by the gateway: header 24 characters, question 1000, option label 60, description 200; no control characters (line breaks only in the question), no backticks, no links. |
| `lab-subagents/` | `analyze`, `review` | One tool per kind of subagent, each kind defined by one file in `roles/` (below). A subagent is its own `pi -p` process in the same container, with only its kind's tools, no extensions, no context files (so no `AGENTS.md`), and the setup's `gc-instrument` skill as its only skill. Its instructions are the role file's body. Only its summary returns to the agent. It is stopped after its kind's timeout or when the agent's call is aborted. |

Neither extension is a safety control: a subagent runs in the same sandbox as
the agent, and the gateway refuses what it must whatever a question's answer
was ([Safety](../concepts/safety.md)).

## The subagent roles

Each file in `roles/` is one kind of subagent, in the format of pi's agent
files: a YAML header, then the instructions the subagent gets as its system
prompt. The header's `name`, `description` and `tools` are pi's; `tool`,
`snippet`, `guidelines`, `task`, `work`, `max_tasks`, `timeout_minutes`,
`sessions` and `files_hint` are read by `lab-subagents`. A missing, unknown
or wrong field stops the extension. The model is not in the file: it is the
line for the role under `[roles]` in `models.toml`
([Settings](settings.md)), and a role without a line there gets no tool.
`models.toml` is refused if `[roles]` names a role that has no file.

| File | Tool | Per call | Timeout | What the subagent is told |
|---|---|---|---|---|
| `roles/analyst.md` | `analyze` | 1 to 4 tasks, all at once | 20 min each | Work only on existing data and files (read, grep, find, ls, bash); write only under the campaign's `analysis/`; never start or stop a plan, create a method or write the journal; no operator to ask; finish with a short summary of findings, what they rest on, and the files written. |
| `roles/reviewer.md` | `review` | 1 | 20 min | Review a result before the operator sees it (a plan, a peak assignment, a model and its batch-selection code, a report) and find where it is wrong or claims more than its evidence; specific checks for the model and selection code; keep objections in the campaign's `review/` as they come; finish with a verdict (sound, sound with changes, not sound) and the objections, most important first. |

`AGENTS.md` (section 7) asks the agent to use `review` before the spec and
plan approval, the peak assignment, the first batch and the final choice, so
the template `models.toml` names a model for both roles.
## Hints from earlier campaigns

Hints are not part of the code or the settings. They are files the operator
curates in the agent's own folder, `/scratch/hints/` (on the lab PC
`data/<setup>/scratch/hints/` in the lab folder), with an `INDEX.md` of one
line per hint. `AGENTS.md` tells the agent to read the index when it plans
and to load only the hints that apply; a hint is advice and never overrides
a hard rule, a limit or a refusal. The agent drafts new hints in
`/scratch/hints/proposed/<campaign>/` and moves one into `hints/` only with
the operator's approval. A fresh start keeps the hints you choose and drops
`proposed/`. A lesson that holds for the instrument in general belongs in
the setup's `gc/` skill instead. More in [Campaigns](../concepts/campaigns.md).

## Changing or adding instructions

Nothing the agent reads is picked up live. The image's files change only
with a new image, the setup's `gc/` only with new settings in effect, and
pi reads its context file and skills only when it starts. A campaign switch
or a restart of pi alone changes nothing: pi starts on the same image and
the same copy.

| What you change | Where | When it takes effect |
|---|---|---|
| The setup's GC description | the lab folder's `settings/setups/<setup>/gc/` (by hand, or in the page's settings editor when `page.edit_settings` is on, admins only) | After a commit in `settings/` and `gc-agent up <setup>`. `up` saves a new copy of the settings, recreates the agent container (its bind names the copy) and pi starts on the new text. `gc-agent up <setup> --dev` takes uncommitted settings as they are. |
| The setup's strategies | `strategies:` in the setup's `setup.yaml` | The same as any setting: commit, then `gc-agent up <setup>`. |
| `AGENTS.md`, `INCIDENTS.md`, a tool doc, a device doc, a skill, a role | `packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/` in your checkout | After a commit and `gc-agent up <setup>`: the setup runs the checkout's `HEAD` (or the commit or tag in its `code:` key), `up` builds `gc-agent:<commit>` if Docker does not have it and recreates the containers on it. `gc-agent build <setup>` builds the image without starting anything. With `--dev`, the working tree as it is, built again whenever its files changed. A setup pinned with `code:` keeps its commit until you change `code:`. |
| A new strategy | a new folder `skills/strategy-<name>/SKILL.md`; name it in `method-development/SKILL.md`'s list of strategies; add `<name>` to `strategies:` in the setups that may use it | Code and settings: commit both, then `gc-agent up <setup>`. `setup-docs` (and so `up`'s check and pi's start) refuses a strategy without its `SKILL.md`. |
| A new knowledge skill for every setup | a new folder `skills/<name>/SKILL.md`, and its name in `KNOWLEDGE` in `packages/pi-bridge/src/pi_bridge/pi.py` (and that list's test, `packages/pi-bridge/tests/test_pi_command.py`) | Code: commit, then `gc-agent up`. A folder under `skills/` that nothing names is never loaded. |
| A doc for a new device type | `devices/<doc>.md`, and the type's line in `DEVICE_DOCS` in `packages/lab-agent-gate/src/lab_agent_gate/cli.py` | Code: commit, then `gc-agent up`. |
| A new kind of subagent | `roles/<name>.md`, plus a line `<name> = "<model>"` under `[roles]` in `models.toml` | Code for the file, settings for the line: commit both, then `gc-agent up`. |
| A hint | `data/<setup>/scratch/hints/` and its `INDEX.md` | When the agent next reads the index; no restart needed. |

`gc-agent up` refuses while a plan is running in the setup, and refuses
uncommitted settings unless `--dev`. `gc-agent status <setup>` shows the code
and settings a setup was started with and what changed since. Details of
both commands: [The gc-agent command](command.md).

!!! tip "Writing a skill"
    Follow the existing skills: a folder with `SKILL.md`, a YAML header with
    `name` (lowercase letters, digits and hyphens) and a `description` that
    says what the skill covers and when to read it, and relative paths to
    files in `references/`. pi loads neither a malformed `SKILL.md` nor one
    without a description, and only warns about it (pi's `docs/skills.md`):
    `prepare_pi.sh` checks only that the setup's `gc/SKILL.md` and
    `method-development/SKILL.md` exist. After a change, check the agent's
    container log (`gc-agent logs <setup> agent`) for pi's warnings.

!!! note "For development without the container"
    `packages/lab-agent-gate/dev/local_agent.sh` runs the LLM proxy, the
    gateway and an interactive pi on your own account, with the extensions
    and `AGENTS.md` read from the checkout. It has no sandbox: never use it
    with real hardware. See [Developing GC-agent](../develop/index.md).

