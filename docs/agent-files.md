# The agent's files, in full

This page shows, word for word, every file that goes into the agent's
harness: the context file pi reads at its start, the tool and device docs,
the skills, the subagents' instructions, the incident table, and one
setup's description of its GC. Nothing else tells the agent how to do its
job. The text below is taken from the repository when the site is built,
so it is always the code's own.

How the files reach the agent, and when each is read, is in
[What the agent is told](reference/agent-instructions.md). In short:

| What | When the agent sees it |
|---|---|
| **pi's own system prompt** | always. It is pi's built-in one (pi 1.5.2, pinned in `deployment/pi/package.json`), not ours; it describes pi's tools (read, write, edit, bash) and lists the skills below by name and description |
| **`AGENTS.md`** | always: pi loads it as a context file at every start, into the system prompt |
| **The skills** | by name and description always; a skill's `SKILL.md` and its references when the agent reads them (`AGENTS.md` says which, when) |
| **The tool and device docs**, **`INCIDENTS.md`** | when the agent reads them; `AGENTS.md` and the skills point to them |
| **A subagent's instructions** | given to an analyst or reviewer subagent when the agent starts one |
| **The setup's GC skill** (`gc-instrument`) | like the other skills; it belongs to the lab, one per setup |
| **Which device docs and strategies apply** | `lab-agent-gate setup-docs` picks them from the setup at every start of pi; the plans and limits the agent reads with `plan list` and `method limits` |

The paths below are relative to
`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/` in the
repository, but for the setup's GC skill.

## The context file

??? abstract "`AGENTS.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/AGENTS.md"
    `````

## The tool docs

How to use the commands the agent has in its container: running plans, making methods, reading data from Tiled, and what each refusal means.

??? abstract "`tools/lab-agent-gate.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/lab-agent-gate.md"
    `````

??? abstract "`tools/plans.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/plans.md"
    `````

??? abstract "`tools/plan-errors.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/plan-errors.md"
    `````

??? abstract "`tools/methods.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/methods.md"
    `````

??? abstract "`tools/tiled.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/tiled.md"
    `````

??? abstract "`tools/inspect.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/tools/inspect.md"
    `````

## The device docs

What the agent may do with each kind of device. A setup gets only the docs of the device types it has.

??? abstract "`devices/gc.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/devices/gc.md"
    `````

??? abstract "`devices/mfc.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/devices/mfc.md"
    `````

## When something looks wrong

??? abstract "`INCIDENTS.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/INCIDENTS.md"
    `````

## The skills

The campaign's core (`method-development`), the strategies a spec can name,
and four knowledge skills. A skill is a folder with a `SKILL.md`; its
`name` and `description` at the top are what pi lists in the system
prompt.

### method-development

??? abstract "`skills/method-development/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/SKILL.md"
    `````

??? abstract "`skills/method-development/references/spec_template.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/references/spec_template.md"
    `````

??? abstract "`skills/method-development/references/report.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/references/report.md"
    `````

??? abstract "`skills/method-development/references/report_template.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/references/report_template.md"
    `````

??? abstract "`skills/method-development/references/gc_optimization_background.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/references/gc_optimization_background.md"
    `````

??? abstract "`skills/method-development/references/companion_template.py`"

    `````python
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/method-development/references/companion_template.py"
    `````

### The strategies

??? abstract "`skills/strategy-standard/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/strategy-standard/SKILL.md"
    `````

??? abstract "`skills/strategy-valves/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/strategy-valves/SKILL.md"
    `````

### The knowledge skills

??? abstract "`skills/gc-retention-models/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-retention-models/SKILL.md"
    `````

??? abstract "`skills/gc-retention-models/references/equations.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-retention-models/references/equations.md"
    `````

??? abstract "`skills/gc-resolution/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-resolution/SKILL.md"
    `````

??? abstract "`skills/gc-scoring/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-scoring/SKILL.md"
    `````

??? abstract "`skills/gc-experiment-design/SKILL.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-experiment-design/SKILL.md"
    `````

??? abstract "`skills/gc-experiment-design/references/studies.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/skills/gc-experiment-design/references/studies.md"
    `````

## The subagents

The agent can start an analyst (a second look at data) or a reviewer (a
critical read of a plan or a report). The pi extension `lab-subagents`
gives each the instructions below.

??? abstract "`roles/analyst.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/roles/analyst.md"
    `````

??? abstract "`roles/reviewer.md`"

    `````markdown
    --8<-- "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/roles/reviewer.md"
    `````

## The setup's GC skill: the example on-line GC

Each setup describes its own GC in `gc/SKILL.md`, the `gc-instrument`
skill: the plumbing, the columns and detectors, what each method parameter
does on it. This one is for the on-line GC of the paper, the example setup
`bran`; the simulator `sim-gc` uses it too. It is the file a lab writes for its own GC
([The GC skill](lab/gc-skill.md)).

??? abstract "`setups/bran/gc/SKILL.md`"

    `````markdown
    --8<-- "setups/bran/gc/SKILL.md"
    `````

??? abstract "`setups/bran/gc/references/plumbing.md`"

    `````markdown
    --8<-- "setups/bran/gc/references/plumbing.md"
    `````

## The tools the extensions add

Two pi extensions add three tools: `ask_operator` (`lab-agent-ask`), and
the subagents `analyze` and `review` (`lab-subagents`). The
model sees each tool's name, description and parameters, defined in these
files.

??? abstract "`pi-extensions/lab-agent-ask/index.ts`"

    `````typescript
    --8<-- "packages/lab-agent-gate/pi-extensions/lab-agent-ask/index.ts"
    `````

??? abstract "`pi-extensions/lab-subagents/index.ts`"

    `````typescript
    --8<-- "packages/lab-agent-gate/pi-extensions/lab-subagents/index.ts"
    `````
