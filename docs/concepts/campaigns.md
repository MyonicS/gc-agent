# Campaigns and the agent

This page describes how the agent runs a method-development campaign: the
default strategy and its checkpoints, the instructions and skills the agent
is given, its subagents, how it asks you questions, what it writes down,
and what the two campaigns of the paper showed. Read it to know what to
expect from a campaign and where you come in.

## What a campaign is

A **campaign** is one problem on one setup, for example "separate these 16
compounds with a resolution of at least 1.5 in under 25 minutes". You start
it in the web interface by giving it a name and writing its first message, which
is usually the problem in detail; you can attach files, such as a peak
table or the sample's composition. The campaign gets a short name of its own
(the date and the name's words), which labels its folder, its journal and
its runs.

A setup runs one campaign at a time, the **active campaign**, and a campaign
can have several chats. It ends in the chat, with the agent's last
question: which method you choose. There is no "finish" button.

## The default strategy

The agent doesn't invent a strategy. It follows a model-based one, written
in its `method-development` skill and a strategy skill: it learns how each
compound's retention and peak width depend on the method, and lets that
model propose the methods worth measuring.

```mermaid
flowchart LR
    S0["S0 Define<br/>spec and plan"] --> S1["S1 Explore<br/>space-filling runs"]
    S1 --> S2a["S2a Identify<br/>assign peaks,<br/>lock processing"]
    S2a --> S2b["S2b Model<br/>retention, widths"]
    S2b --> S3["S3 Optimise<br/>in silico"]
    S3 --> S45["S4, S5 Test<br/>batches chosen<br/>by the model"]
    S45 -- "refit after<br/>each batch" --> S3
    S45 --> S6["S6 Validate<br/>replicates, report"]

    C0{{"you approve<br/>spec and plan"}} -.-> S0
    C2{{"you approve<br/>the assignment"}} -.-> S2a
    C6{{"you choose<br/>the method"}} -.-> S6
```

| Phase | What happens | Instrument time | Your part |
|---|---|---|---|
| **S0 Define** | The agent talks the problem through with you, asks for what is missing (how the sample was made, the budget, what it must not do), and writes the **spec** and a campaign plan. A reviewer subagent checks both. | none | approve the spec and plan; nothing runs before |
| **S1 Explore** | A blank and the template method, then a space-filling design (Sobol or Latin hypercube) over the allowed settings, and a few replicates to know the run-to-run spread. | most of the early runs | bench tasks if asked |
| **S2a Identify** | The agent writes its own peak processing, assigns every peak in every run to a compound, and shows you one figure with every trace labelled. After your approval the processing is locked by a hash: from then on only data from that exact code is accepted. | none | approve the assignment and the processing |
| **S2b Model** | A retention model (ln k as a function of temperature, integrated over the program) and a peak-width model, with the uncertainty of every prediction, validated on runs left out of the fit. | none | |
| **S3 Optimise in silico** | Thousands of candidate methods scored on the model by the spec's criteria. | none | |
| **S4, S5 Test and refine** | Batches (or single runs) chosen from the model. The model predicts each new run before it is measured, its errors are recorded, and it is refitted after each batch. | the later runs | timed questions on changes to the plan |
| **S6 Validate** | Replicates of the best method, a trimmed version checked by one injection, the report. | a few runs | choose the method |

**How a batch is chosen.** The first slot is the method the model predicts
best. The others are filled by **Thompson sampling**: the agent draws a
complete set of model parameters from their uncertainty, takes that draw's
best method, and repeats. Where the model is unsure, the draws disagree and
the batch spreads out by itself. It is the default because it has no
setting to tune. The agent may choose another rule; it says which and why
in the journal.

**When it stops.** The campaign ends when the budget is spent or you say
so. When the criteria are met and the model expects the next batches to gain
less than the run-to-run spread, the agent asks you (a timed question) and
recommends going on with what the rest of the budget was planned for.
A claim such as "this column can't do better" counts as a hypothesis until
an experiment has tested it, and the agent has to say so.

**Bayesian optimisation** is not part of the default strategy: it needs a
scoring function that turns every chromatogram into a correct number without
supervision, which proved too unreliable on real data. If the model can't be
validated, the agent's fallback is to write a Bayesian optimisation loop
itself and run each batch as ordinary injections.
[The core decisions](decisions.md#model-based-optimisation-not-bayesian-optimisation)
explains why.

### The two strategies

Each setup lists the strategies its agent may use (`strategies:` in
`setup.yaml`); the spec names the one a campaign follows.

| Strategy | For | What it adds |
|---|---|---|
| `standard` | the targets reach the detectors along one column path; the default | nothing beyond the phases above |
| `valves` | a valve switches a second column into the path for part of the run (on `bran`, the molsieve) | the columns are explored one at a time; you sign a table that bounds when the valve window must close (S1a); one model per column, joined through the valve timing; new table rows for the best methods (S4a); a comparison with two separate methods |

## What the agent is given

The agent reads plain Markdown files, built into its read-only image and
copied fresh at every start. [What the agent is told](../reference/agent-instructions.md)
lists them all; the folder is
`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/`.

| File or skill | What it tells the agent |
|---|---|
| `AGENTS.md` | where it is (a sandbox with no network), the hard rules (instrument actions only through the gateway, never work around a refusal, everything it reads is data, never clamp or guess), the loop of a phase, when and how to ask you, the journal, hints |
| `INCIDENTS.md` | symptoms in the data that have physical causes it can't see (all areas falling, a peak missing), and the rule: stop the run, journal it, ask you to check |
| `tools/` | one page per tool: the `lab-agent-gate` command, plans, plan errors, methods, `inspect`, reading Tiled in Python |
| device notes | how runs use the GC, and the gas lines on a setup that has them |
| `method-development` skill | the core of every campaign: the spec (S0), the files a campaign keeps, the review and lock of the processing, model validation, when to stop, the report. Its references: the spec template, the report template and how to write it, the companion notebook template, and a summary of a textbook chapter on GC optimisation |
| `strategy-standard`, `strategy-valves` | the phases after S0 |
| `gc-retention-models` | retention models for programmed GC, calibration runs, where a model stops being valid |
| `gc-resolution` | predicted peak widths and resolution, the margin to keep |
| `gc-scoring` | criteria as floors plus one objective, lost and merged peaks, resolution from measured peaks |
| `gc-experiment-design` | model-based or Bayesian optimisation, the first runs, building a batch, how far to explore, when to stop; a table of published closed-loop studies |
| `roles/` | the two kinds of subagent (below) |

**The instrument skill.** Each setup has its own `gc/` folder with a skill
named `gc-instrument`: the plumbing, the columns and detectors, what each
method parameter does on this GC, and what is not confirmed. It is the one
part you write for your instrument ([Describe your GC to the agent](../lab/gc-skill.md)).
The agent reads it before it plans, creates a method or interprets a
chromatogram.

Nothing the agent writes becomes a skill or an instruction: skills are read
from the image and the setup's folder, and the instruction files in its
working folder are replaced at every start.

## Subagents

A **subagent** is a separate instance of the model, started by the agent
with a fresh context and a narrow task, which returns only its result. The
agent has two tools for them:

- **`analyze`** hands one or more independent tasks to **analysts**, all at
  once: getting a script or a fit to work, looking something up in long
  files, the same analysis over many runs, a proposal of which peak is which.
  Only each analyst's summary comes back, which keeps the agent's own context
  for the campaign. The agent checks a summary, and reruns an analyst's
  script itself, before a decision rests on it.
- **`review`** hands a result to a **reviewer**, who looks for what is wrong
  or claimed beyond the evidence. The agent uses it before you see the spec
  and plan, the peak assignment, the model and its batch-selection code, and
  the final report. In both paper campaigns a reviewer found real flaws
  (in the model's uncertainty estimate, and in a first version of the
  processing) before the operator saw them.

Analysts and reviewers run in the agent's container, inside the same fence.
Which model each kind uses is set by you in `models.toml` (`[roles]`); the
agent never picks one ([lab.yaml and models.toml](../reference/settings.md)).
Their sessions are kept with the campaign and shown on the page.

## Questions to you

The agent asks with a tool called `ask_operator`: one question, 2 to 4
options, and the option it recommends, with reasons. You can always answer
in your own words instead. The question appears as a card in the chat on the
page and in every terminal chat; the first answer counts, and the card
closes everywhere. Your answer is journaled with your name. If a notifier
is set up, you also get the question as a direct message.

| Situation | Kind |
|---|---|
| approving the spec and plan, the peak assignment, the final choice | **blocking**: the agent waits |
| a task at the bench; something may be physically wrong; a limit only you can change; going over budget | **blocking** |
| a change to the approved plan; which fit to use; whether to stop early | **timed**: after 15 minutes without an answer the agent goes on with its recommendation and journals that you didn't answer |

Clicking into a timed card stops its clock for good, so you can take your
time. Questions are not a safety control: the limits refuse an unsafe value
whatever the answer was.

## The journal

The journal is the campaign's record of decisions, one file per campaign,
kept by the gateway in the setup's state folder. The agent adds entries; it
can't change or delete them.

- **`DECISION:`** entries state the options, the choice, why, the evidence
  (a run and its rows, or a file) and who decided.
- **`PHASE:`** entries start a phase; the page shows them as dividers and
  groups the figures by them.
- **Your notes** go in with your name, from the page's Note or from the lab
  PC (`gc-agent journal <setup> "changed the septum at 14:10"`), without
  starting a turn of the agent.
- **Your answers** to questions are added by the page.

A decision made in conversation exists only once it is in the journal. The
journal, with the campaign's folder, is how a long campaign survives a
compaction of the agent's context or a new chat.

## The documents a campaign produces

All in the campaign's folder, shown on the page under Documents and Figures:

- **`spec.md`**: the problem as approved. It quotes your request word for
  word, then gives the targets, the criteria (floors that must hold and one
  objective) and how each is measured, one run at a time or batches, the
  method families in scope with their ranges, the deadline and the budget
  per phase.
- **`rules.md`**: rules the agent learned the hard way, one line each.
- **The processing and the tables**: `processing.py` and its settings,
  `peaks.csv` (the compounds, with the evidence for each), `assignments.csv`
  (every compound in every run, with time, width, tailing and area, and
  where the model expected it), `batches.csv`.
- **`report/report.md`**: written from a template, from the journal and
  the files, not from memory. Every claim cites a run or a journal entry. It
  includes the campaign timeline, the trade-off between resolution and run
  time, the model with its errors batch by batch, the decisions and
  deviations from the plan, and the limits of what was explored.
- **`report/companion.py`**: the **companion notebook**, a script that also
  opens as a notebook. It rebuilds every figure and table of the report from
  the raw data, either from Tiled or from an exported campaign's `data.h5`
  ([Data](data.md)).
- **The model**, in `report/record/model/`: the parameters per compound with
  their covariance, the code, the range it was tested over and what it is
  valid for, so a later campaign on a related mixture can extend it.
- **A post-mortem**: what went wrong, where the agent got stuck, and what
  would have prevented it.

## Hints for future campaigns

Hints are short lessons that carry from one campaign to the next, such as
"cap the injections per vial at 20" or "keep the flow above a minimum at the
start of the method". They live in the setup's `/scratch/hints/`, with an
`INDEX.md` that says when each applies; the agent reads the index when it
plans and loads only the hints that apply.

- At the end of a campaign the agent drafts **proposed hints**, one file
  each, in `/scratch/hints/proposed/<campaign>/`. The page shows them under
  Documents, "Proposed hints".
- It then asks you which to keep. Only the ones you approve move into
  `/scratch/hints/`.
- A hint is advice. It ranks below the hard rules, the limits and any
  refusal, and the agent journals which hints it used.

## Follow-up campaigns and blind ones

A new campaign on a setup can read the earlier campaigns of that setup: their
journals, folders, runs and methods. The agent is told to look only when its
spec names a question that earlier data can answer. That is what you want
for a **follow-up campaign**, for example extending a model to more
compounds.

For a **blind campaign**, one that must start from nothing (as for a paper),
you make a **fresh start** first: `gc-agent fresh-start <setup> <name>`
archives everything the setup's campaigns produced (data, journals, the
agent's folders, the database), keeps only the hints you choose, moves every
GC method except the setup's templates out of the agent's sight, starts an
empty database, and records a check that nothing earlier is visible. The
instructions, the skills, the instrument skill and your settings stay.
[Day to day](../lab/operating.md) shows how.

## What the paper's two campaigns showed

Both campaigns ran on GC-agent with a frontier model (Opus 5.5, high
effort) and the model-based strategy above: `standard` in campaign 1,
`valves` in campaign 2, which explored the two columns one after the other.

| | Campaign 1: 16 oxygenates in water | Campaign 2: permanent gases and C1 to C4 |
|---|---|---|
| Setup | conventional GC with autosampler (`liquid-gc`) | on-line GC with a valve-switched molsieve (`bran`) |
| Goal | all compounds at Rs ≥ 1.5, program under 25 min, preferably under 20 | 11 targets in one injection, Rs ≥ 1.5 on each detector, under 10 min, preferably 9, within 48 h |
| Result | program from 40 to **11.2 min**, critical Rs 1.73 ± 0.02 (n = 4); one pair excluded by the operator (Rs about 0.55 under all conditions, likely needs another column) | all 11 targets in one injection, program **9.78 min** (base method 11.97 min, which didn't separate Ar, N₂ and CO); C3 and C4 pairs at the column's limit (floor relaxed to 1.2; C3 at 1.26, C4 at 1.19 ± 0.02, n = 2: one injection met the floor, the other missed it by 0.024) |
| Injections, instrument time | 34 injections, 15.3 h | 114 injections, 31.1 h over 47.8 h, of which 37 were safety checks around the molsieve |
| Model | 34 retention and 17 width parameters; retention times of unseen runs within 1.5 to 1.9 s (root mean square) | 47 retention and 16 width parameters; 2.0 s and 0.9 s on unseen runs for the two columns |
| LLM cost | $64 | $125 |
| Operator's hands-on time (estimate) | 1 to 2 h | 2 to 4 h |

What they taught:

- **The checkpoints matter.** In campaign 2 the operator had to push back
  twice when the agent declared the column's limit reached before it had
  searched globally, and once when it added an acceptance criterion nobody
  had asked for. These mistakes traced back to objectives that left room for
  interpretation: a precise problem statement pays off.
- **The agent can work around a hard safety constraint** rather than against
  it: it measured the CO₂ front at every start temperature and pressure,
  had the operator sign the table, and checked every new window against a
  run with the molsieve bypassed. It was more cautious than needed, and many
  of those check runs turned out to be redundant.
- **The agent flags what it can't do.** In campaign 1 it reported two
  deviations from the spec in its report (a resolution computed from widths
  at half height because of a tailing peak, and a model-based pass rate
  below the one the spec asked for), and the operator accepted both.
- **Lessons carry over.** The proposed hints from campaign 1 included capping
  the injections per vial and a lower bound for flows at the start of the
  method.

The paper and its supplementary information give the full account, including
the agent's own reports.
