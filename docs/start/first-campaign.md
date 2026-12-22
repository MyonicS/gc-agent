# Your first campaign

A **campaign** is one method-development problem, worked on by the agent
from your first message to its final report. This page walks through one on
the simulated GC, `sim-gc`: how to start it, what to write, what the agent
does by default and where it stops to ask you, how to answer, what the web
interface shows, the three ways to stop, the terminal chat, and the end. It
assumes you have the web interface open ([Try it on the simulator](quickstart.md)).

## The simulated GC

`sim-gc` simulates an Agilent 7890 on-line GC used for catalysis
research. What the agent works with:

- **The sample** is a calibration gas, always on the sample line: CH₄
  0.10, ethylene 0.05, ethane 0.10, propylene 0.05, propane 0.10, 1-butene
  0.05, n-butane 0.10, Ar 5, N₂ 5, CO 20, CO₂ 5, H₂ 60 vol-%, and He the
  rest. H₂ is also the carrier gas, so it gives no peak.
- **Two columns in series:** a gas-sampling valve injects through a
  pre-column onto a **Plot-Q** column, which separates CO₂ and the
  hydrocarbons. A switching valve (V3) can send Plot-Q's outflow through a
  **molecular sieve** (molsieve) for one time **window**, which separates
  Ar, N₂, CH₄ and CO. CO₂ must never reach the molsieve, so the GC server
  accepts a window only within a table of safe closing times, signed in
  advance.
- **Two detectors in series:** a TCD (Ar, N₂, CO, CO₂) and an FID (the
  hydrocarbons).
- **What the agent can change:** the oven program, the inlet pressure
  program, the molsieve's sweep pressure (AUX 3), the valve times and the
  window. The split ratio is fixed at 4. Every method is checked against
  the GC's limits before it is saved.
- **Time:** runs come back within seconds, stamped on the simulated GC's
  own clock, which moves on by each run and its cool-down. The agent
  budgets in this **instrument time**.

The agent learns all this from the instrument's description, its
`gc-instrument` skill (the real GC's text), and from the GC server's
limits. [The simulator](../concepts/simulator.md) says what is simulated
and how well it matches the real instrument.

## Start it

1. In the sidebar, under **sim-gc**, click **+ New campaign**.
2. **Name** it in your words, for example "C3 and C4 on Plot-Q". Below it
   the page shows the campaign's folder name, made from the date and the
   name (`2026-12-19-c3-and-c4-on-plot-q`). The name can change later; the
   folder name never does.
3. **Model:** the lab's default is chosen (`start` in `models.toml`). The
   picker offers every model in the file ([Choosing a model](models.md)).
4. Click **Create the campaign**. It becomes the setup's **active
   campaign**, the agent starts on it, and its chat opens.

A setup runs one campaign at a time. "+ New campaign" waits until the setup
is quiet: no plan running, no open question, the agent between turns.

## Write the problem

Your first message is the problem statement. The agent quotes it word for
word in its specification, so write it as you would brief a colleague:

- **the targets:** which compounds, on which detector;
- **the sample:** what is in it and how it was made (the agent always asks
  if you don't say);
- **the criteria:** for example a resolution floor for each adjacent pair,
  and what to make as short as possible;
- **the budget and the deadline:** injections, or instrument hours;
- **what it must not do**, if anything.

Files go into the chat by drag and drop: a mixture table, a vendor sheet.
The agent can read them but not change them.

Three problems that suit the simulator, from small to the full problem of
the paper:

=== "Small: hydrocarbons in bypass mode"

    The cheapest real campaign: one column path, the standard strategy.

    ```text
    This is a simulated on-line GC. The sample is its calibration bottle,
    always on the sample line (vol-%): CH4 0.10, ethylene 0.05, ethane 0.10,
    propylene 0.05, propane 0.10, 1-butene 0.05, n-butane 0.10, Ar 5, N2 5,
    CO 20, CO2 5, H2 60, He the rest.

    In bypass mode only (no molsieve window), find the shortest oven program
    that separates the C2 to C4 hydrocarbons on the FID with a resolution of
    at least 1.2 for every adjacent pair. Budget: 20 injections. Keep it
    simple: this is a first trial of the system.
    ```

=== "Explore and model only"

    Watch the agent design experiments and build a retention model, without
    the optimisation.

    ```text
    This is a simulated on-line GC, with its calibration bottle on the
    sample line (vol-%): CH4 0.10, ethylene 0.05, ethane 0.10, propylene 0.05,
    propane 0.10, 1-butene 0.05, n-butane 0.10, Ar 5, N2 5, CO 20, CO2 5,
    H2 60, He the rest.

    In bypass mode, explore how the oven program and the inlet pressure move
    CO2 and the C2 to C4 peaks on Plot-Q: about 12 space-filling runs, then
    identify the peaks, fit a retention and width model, and show me how
    well it predicts two runs it was not fitted on. Stop after the model;
    no optimisation. Budget: 15 injections.
    ```

=== "The paper's problem: all 11 targets"

    The on-line GC problem of the paper: two columns, the molsieve window,
    the valves strategy. A long campaign: on a frontier model expect costs
    like the paper's ($125 on the real GC).

    ```text
    This is a simulated on-line GC, with its calibration bottle on the
    sample line (vol-%): CH4 0.10, ethylene 0.05, ethane 0.10, propylene 0.05,
    propane 0.10, 1-butene 0.05, n-butane 0.10, Ar 5, N2 5, CO 20, CO2 5,
    H2 60, He the rest.

    Develop one method that measures all 11 targets in one injection: Ar,
    N2, CO and CH4 through one molsieve window, CO2 and the C2 to C4
    hydrocarbons through the bypass. Every adjacent pair on each detector
    at a resolution of at least 1.5, and an oven program shorter than
    10 min, preferably 9. If the columns can't reach 1.5 for the C3 and C4
    pairs, tell me what they can reach. Budget: 48 instrument hours.
    ```

Then the agent asks what is missing. Answer in the chat, or in a question
card when it asks one.

## What the agent does by default

The agent follows a fixed strategy, written in its skills (the
`method-development` skill and one strategy skill). It stops for your
approval at three checkpoints and journals every decision.

```mermaid
flowchart TB
    S0["<b>Define</b> (S0)<br/>asks what is missing, writes spec.md and a plan<br/>no instrument time"]
    A1{{"You approve the spec and the plan"}}
    S1["<b>Explore</b> (S1)<br/>a blank and the template, then space-filling runs<br/>and a replicate"]
    S2a["<b>Identify</b> (S2a)<br/>its own peak processing, which peak is which"]
    A2{{"You approve the peak assignment;<br/>the processing is then locked"}}
    S2b["<b>Model</b> (S2b)<br/>retention and widths, checked on runs it wasn't fitted on"]
    S3["<b>Optimise in silico</b> (S3)<br/>thousands of methods scored on the model"]
    S45["<b>Test and refine</b> (S4, S5)<br/>batches the model picks, refit after each"]
    S6["<b>Validate</b> (S6)<br/>replicates of the best method"]
    R["<b>Report</b><br/>report, companion notebook, post-mortem, proposed hints"]
    A3{{"You choose the method,<br/>and which hints to keep"}}

    S0 --> A1 --> S1 --> S2a --> A2 --> S2b --> S3 --> S45 --> S6 --> R --> A3
```

- **Define (S0).** The agent reads its instructions, the GC's description
  and any hints from earlier campaigns. It asks only for what is missing,
  writes `spec.md` as you talk (you watch it fill in, in the side panel),
  and a campaign plan: the phases, what each should tell it, and roughly
  how much instrument time each takes. A reviewer subagent checks both.
  Then it asks, blocking: "Approve the spec and the plan?" **Nothing runs
  on the instrument before you choose an approving option.** A friendly
  reply in free text is not approval: it answers and asks again.
- **Explore (S1).** A blank and the template method first, then a few
  variants that bracket the hard limits, then a space-filling design
  (Sobol or Latin hypercube) over every parameter it will later search.
  It replicates one method to know the run-to-run spread, and holds one or
  two runs back to test its model.
- **Identify (S2a).** The agent writes its own peak processing
  (`processing.py`) and names every peak in every run (`peaks.csv`,
  `assignments.csv`). A reviewer checks the assignment against the data.
  Then it asks you, blocking, with one figure of every trace and every
  peak labelled. After your approval the processing is locked by its hash.
- **Model (S2b).** A physical retention and width model, its tolerance
  declared first, then checked on the runs it held back.
- **Optimise, test, refine (S3 to S5).** It scores many candidate methods
  on the model, then runs the best ones in batches (by default the best
  prediction plus draws from the model's uncertainty), refits after each
  batch, and records how far the old model was off.
- **Validate (S6).** Replicates of the winner, the run trimmed after the
  last peak.
- **Stop.** When the budget is spent or you say so. When the floors are met
  and the gains flatten, it asks you (timed) and recommends going on.

A problem with a molsieve window follows the **valves** strategy instead:
it explores each column on its own, works within the signed table of safe
window closing times, checks every window run against a twin without the
window, and joins one model per column. On `sim-gc` the table is already
signed (the real GC's 11 rows), so windows inside it are allowed from the
start.

What the agent does in each step, and why, is in
[Campaigns and the agent](../concepts/campaigns.md); its instructions word
for word in [What the agent is told](../reference/agent-instructions.md).

!!! note "Refusals are the limits at work"
    Now and then the chat shows a refused request, for example a method
    with another split ratio, or a window that closes too late. The agent
    can't get around a refusal and is told not to try: it reads the reason
    and changes its plan, or asks you.

## Questions and how to answer them

The agent asks with a **question card**: one question, two to four
options, the one it recommends marked, and a line why. While a question is
open, the card takes the message box's place; "Needs you" in the top bar
counts it.

| Kind | What happens |
|---|---|
| **Blocking** | the agent waits for your answer, however long. Approvals, anything at the bench, anything that may be unsafe, going over budget |
| **Timed** | a countdown of 15 minutes; at zero the agent goes on with its recommendation and journals that nobody answered. **Clicking into the card stops the countdown for good**, so you can read and type in peace |

- Pick an option and click **Answer**, or type your own answer.
- **None of these, I'll explain** closes the question and gives you the
  message box: the agent waits for your message.
- Your answer goes into the campaign's journal with your name and the time.
- A question can be answered from the page or any terminal chat; the first
  answer wins and the card closes everywhere.

## The page while the agent works

The chat shows the agent's text as it writes. Its commands and file reads
are folded into one line per group ("4 steps"); its thinking is folded
too ("show thinking" opens it). Files it writes appear as chips ("updated
spec.md"), figures it saves as thumbnails, a `DECISION:` from the journal as
a highlighted line, and each new phase as a divider ("S2a: processing").
When it hands work to **subagents** (analysts for long analyses, reviewers
to check its work), a row shows them at work.

**The side panel**, to the right of the chat (drag the line between them
to resize):

| Tab | What it shows |
|---|---|
| **Documents** | "For you": `spec.md`, `rules.md`, the report, the post-mortem. "Proposed hints": lessons it drafted for later campaigns. "Working files", folded: its code, CSVs and logs. Markdown is shown formatted, CSV as a table, Python with colours |
| **Figures** | every image in the campaign's folder, newest first, grouped by phase |
| **Runs** | every plan run, each injection with its method; click one to see its chromatogram, every channel on one time axis |
| **Subagents** | every analyst and reviewer, its task and its whole session |
| **Journal** | the timeline: the agent's decisions, your notes, every answer |
| Export (the last icon) | the whole campaign in one zip (below) |

**Talking to it while it works.** A message you send while the agent is
busy waits, greyed, at the end of the chat until its current tool calls are
done; then it reads it. When it is idle, your message starts its next turn.
In the message box:

- the **journal button** turns the box into a journal entry: a note under
  your name ("Changed the septum at 14:10"), with "notify agent?" to tell
  the agent too;
- `/new` starts a new chat in the same campaign (the agent picks up from the
  journal and its folder), `/compact` compacts the chat's context, `/model`
  switches the model; the **model picker** beside the send button does the
  same, journaled with your name;
- `@` completes a file name from the campaign's folder.

**The setup page** (click `sim-gc` in the sidebar) shows the instrument:
the GC's state, the last chromatogram, the active campaign and what its
model calls have cost so far.

## A plan running: the run card

When the agent starts a plan, a **run card** appears in the chat: how many
injections of how many, the time left, the method running now, and **Stop
before the next injection**. On the simulator a plan is done within seconds to
minutes, so the card does not stay long; the run's chromatograms are then
under Runs.

## The three stops

| Stop | What it does | Where |
|---|---|---|
| **Stop the agent's turn** | ends what the agent is doing now; a running plan goes on | the round button in the message box: a square while the agent works and the box is empty |
| **Stop the run** | ends the plan before its next injection; the gas goes to its safe values as after any run | **Stop before the next injection** on the run card |
| **Emergency stop** | the **kill switch**: gas to its safe values now, the plan aborted, every instrument action refused until someone clears it | **Emergency stop, sim-gc** in the top bar, red: two clicks ("Gas off and abort now?") |

While the emergency stop is engaged, a red band across the setup's pages
says since when and by whom, and how the flows read. **Clear the emergency
stop** takes typing the setup's name. The GC's method is never stopped
midway: the band says when the GC is idle again.

The kill switch also works from a terminal on the lab PC (the computer
GC-agent runs on), independently of the page:

```bash
gc-agent kill sim-gc --engage
gc-agent kill sim-gc --clear        # after checking the setup
```

!!! tip "Practise on the simulator"
    `sim-gc` has no gas lines and its GC is a program, so the stops cost
    nothing here. Try each once, so you know them before a real instrument.

More on what each stop guarantees: [The safety model](../concepts/safety.md).

## The terminal chat

The same conversation, in a terminal on the lab PC:

```bash
gc-agent chat sim-gc
```

It shows the active campaign's chat live, as the page does; a question can
be answered here or on the page. Enter sends; `/new`, `/resume`, `/model`,
`/compact` work as on the page; Ctrl+T shows the thinking, Ctrl+O the tools'
output; Esc stops the agent's turn. `/quit` (or Ctrl+C) leaves the chat;
the agent keeps working. It needs a campaign started on the page first.

A note into the journal from the terminal:

```bash
gc-agent journal sim-gc "Swapped the calibration bottle at 14:10"
```

## The end

A campaign ends in the chat; there is no "finish" button. At the end the
agent writes, in its folder's `report/`:

- **the report**, `report.md`: the problem, the approach, the results, each
  claim citing a run or a journal entry, reviewed by a reviewer subagent
  before you see it;
- **a companion notebook**, `companion.py`, that rebuilds every figure of
  the report from the raw data;
- **the model** it built, with its parameters and the range it holds for;
- **a post-mortem**: what went wrong and what would have prevented it.

Then it asks you, blocking, which method to keep, with the report linked
from the card. After that it proposes **hints**, lessons for later
campaigns, and asks which to keep; only the ones you approve reach later
campaigns.

**Export** the campaign as one zip: the Export icon in the side panel, or on
the lab PC

```bash
gc-agent export sim-gc 2026-12-19-c3-and-c4-on-plot-q
```

which writes `/srv/gc-agent/exports/sim-gc/<campaign>.zip`. It holds
`data.h5` (every run's traces and the agent's final tables), the agent's
folder, its sessions and logs, `steps.csv` (one row per message with its
billed cost), the settings it ran on, and a `README.md` on how to read it.
[Data](../concepts/data.md) describes it.

## Next

- Start another campaign with "+ New campaign"; the earlier one opens read
  only, and "Make this the active campaign" returns to it when the setup is
  quiet.
- A clean slate before a blind test, backups, day-to-day running:
  [Day to day](../lab/operating.md).
- Other models, cheaper trials, costs: [Choosing a model](models.md).
- Connect your own GC: [Set up in your lab](../lab/index.md).
