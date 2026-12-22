# Describe your GC to the agent

The agent knows chromatography in general; it knows nothing about your GC
until you tell it. The setup's `gc/` folder is that description: the
plumbing, the columns and detectors, what each method parameter does on this
instrument, the risks, and what nobody has checked yet. This page explains
what the agent does with it, the sections it must have, how to fill them
from your method files and your GC's documents, and how lessons from
campaigns find their way in.

## What the agent does with it

`gc/` is a **skill**: a folder with a `SKILL.md` file that starts with a
short header (its name and a description of when to read it), in the
[Agent Skills format](https://agentskills.io/specification) the agent's
harness (pi) reads. The agent gets it, read only, as its one skill about the
instrument, named `gc-instrument`. Its standing instructions tell it to read
that skill before it plans a campaign or a phase, creates a method, or
interprets a chromatogram, and again after its context was compacted
([What the agent is told](../reference/agent-instructions.md)).

So everything you write there shapes every decision of every campaign on
this GC. Two rules follow:

- **Write facts, and say where each comes from** (the operator, the
  configuration, a measurement on a date). What hasn't been checked goes
  under "Unconfirmed".
- **It is advice, not a safety control.** What must never happen on the GC
  belongs in `limits.json` and the setup's checks, which refuse it
  ([Limits and method checks](limits-and-checks.md)). The skill explains
  them, so the agent doesn't waste runs on methods that will be refused.

The folder sits in the setup, `settings/setups/<setup>/gc/`, and changes
like the rest of the setup: an edit, a commit, `gc-agent up <setup>`. The
agent's container is recreated with the new settings, so the agent reads the
new text from its next start. Keep the folder named `gc/`: the agent's
container loads it under that name.

## The skeleton

```markdown
---
name: gc-instrument
description: The GC you work on (<one line: make, model, inlets, detectors>). Its plumbing, columns and detectors, and what each method parameter does on it. Read it before you plan a campaign or a phase, create a method, or interpret a chromatogram, and again after a compaction.
---

# <Setup>: the GC you work on

Facts about this instrument, confirmed by the operator unless listed under
"Unconfirmed". The part-by-part path is in `references/plumbing.md`.
Anything not written here, ask; do not infer it.

## Channels and detectors

- <Each channel: column(s) → detector, the signal names in the data (e.g. `FID1A`).>
- <Carrier gas.>
- <What each detector does not see.>

## Columns

| Column | Part | Dimensions | Role |
|---|---|---|---|
| <name> | <supplier, part no.> | <length × i.d. × film> | <what it separates; its maximum temperature> |

## Sample path

<From the sample to the detector, in order: autosampler or valve, loop
volume, inlet, split or not, columns, valves, detectors.>

## Method parameters on this GC

| Parameter (`method create`) | What it does here |
|---|---|
| `oven` | ... |
| `inlet_split_ratios`, **inlet 1** | ... |
| <every parameter the GC server lets the agent change> | ... |
| <every parameter it refuses on this GC> | Refused: <why> |

## Couplings and risks

- <What changes together: flow and split, pressure and a valve window.>
- <What can damage the GC or a column, and which limit or check guards it.>

## Unconfirmed

Do not rely on these; ask your operator if they matter.

- <Every fact nobody has checked on the instrument.>
```

**Keep the header's `name: gc-instrument`**: the agent's instructions name
the skill, not the GC. Rewrite only the first sentence of the description.
**Keep the six section headings**, so every setup's description has the same
shape. The agent's other skills send it here for the instrument's facts:
which method variables it may vary, the detectors and their quirks for peak
picking, the blank.

If the setup names the `valves` strategy, the skill must also say which
column is switched in, by which valve, the compound that must never reach
it, what goes onto it during a window, and the checks every run with a
window gets (the on-line GC's skill has a section for this).

Two full examples, written for the paper's GCs, are in the repository:

- `setups/liquid-gc/gc/SKILL.md`: one column, a Polyarc and an FID, an
  autosampler; parameters the GC server refuses on it; injection volume and
  split ratio as one coupling.
- `setups/bran/gc/SKILL.md`: four columns and three valves, a TCD and an
  FID in series, a molsieve window guarded by a signed table; a longer
  section of facts for the valve strategy.

## The `references/` folder

Detail the agent reads when it needs it:

- `references/plumbing.md`: the path, port by port or part by part. For a
  GC with valves, each valve's ports in each position, which pressure source
  feeds what, and the valve numbers as the method uses them. For a simple
  GC, a table of the parts in the path with the template's settings.
- The vendor's valve sheet or your schematic, as an image (`schematic.png`).
  Say in `SKILL.md` that the text wins where the two seem to differ.

## How to fill it

Work through the sources below with the person who knows the GC. A coding
agent can draft from the files; the person checks every line.

| Section | Where the facts are |
|---|---|
| Channels and detectors | the method's configuration file (in a ChemStation `.M` folder, `Agilent/*.RapidControl.ConfigXML.xml`): detectors and their positions; a chromatogram of the template: the signal names |
| Columns | the configuration (configured column, inlet connection, dimensions); the column boxes or the order; the oven limit configured on the GC |
| Sample path | the vendor's valve sheet, the installation drawing, `INJECTOR.MTH` in the method (`GC Valve` or `GC Injector`), the autosampler's setup (syringe, washes) |
| Method parameters | the template as the GC server reads it (`GET /methods/<template>/parameters`, the same the agent sees with `method show`); the limits (`GET /limits`); what the server refuses on this GC ([parameter groups](agilent-chemstation.md#step-9-method-editing-one-parameter-group-at-a-time)) |
| Couplings and risks | the operator's experience; the vendor's manual for inlet flows and column limits; the incidents you want never to repeat |
| Unconfirmed | anything above you took from a drawing, a default or memory, and haven't seen on the instrument |

Things worth saying explicitly, because the agent can't see them:

- **Where the configuration lies.** If the column configured in ChemStation
  isn't the real one, the flows and split ratios the GC computes aren't the
  real ones either. Say so (the on-line GC's skill does).
- **What a template already does**, in numbers: the reference oven program,
  the valve times, the split, the injection volume.
- **What is out of scope**: a second channel, a back inlet, a detector the
  campaign doesn't use. "Do not change it without your operator."
- **Practical limits** that aren't safety limits: injections per vial,
  the minimum total flow the vendor recommends, settings that have never
  been tried. Safety limits belong in `limits.json`.
- **What a blank is** on this GC, and how to make one.

To read the template from the lab PC, use the `gc_get` function of
[Connect an Agilent GC](agilent-chemstation.md#step-6-the-read-only-checks):

```bash
gc_get /methods/MY_TEMPLATE/parameters
```

## Lessons from campaigns: hints

The agent keeps a second kind of advice, closer to the campaigns: **hints**.
At the end of a campaign it drafts the lessons a future campaign could use,
each as a file in its proposed-hints folder; the page lists them with the
campaign's documents. It then asks the operator which to keep, and moves only
the approved ones into the setup's hint folder (in the setup's data,
`data/<setup>/scratch/hints/`), with a line each in its index. Nothing else
in that folder is written without the operator's explicit approval. The
agent reads the index when it plans a campaign and when it decides a phase. A hint can change how the agent plans, never a limit or
a refusal ([Campaigns and the agent](../concepts/campaigns.md)).

A hint that holds **for the instrument in general**, not for one kind of
sample or campaign, belongs in `gc/`: rewrite it there as a fact, with its
source, commit, and `gc-agent up <setup>`. A fresh start, which clears the
agent's memory of earlier campaigns before a blind one, asks which hints to
keep; the skill always stays.

## Check it

```bash
uv run --project ~/gc-agent lab-agent-gate setup-docs mygc
```

prints the skill's folder and the other texts the agent will get. A setup
whose `gc/` has no `SKILL.md` doesn't load. Then start a campaign on the
page and ask the agent what it knows about the GC: a quick way to find a
section it misreads.

Next: [Limits and method checks](limits-and-checks.md).
