# Data

This page says what GC-agent records for each run and each campaign, who
may write and who may only read it, where it is kept on the lab PC, and how
you get a campaign out as one file to analyse elsewhere or to publish.

## The short version

- Every injection's **raw traces**, the **method** that made them and, on a
  setup with gas lines, the **gas setpoints and readbacks** go into a
  database, **Tiled**, written only by the code that runs the plan.
- The agent **reads** everything in its setup's Tiled and **writes nothing**
  there. Its own work (processing code, tables, figures, the report) is in
  its campaign folder.
- The decisions are in the **journal**, every action in the **audit log**,
  both kept by the gateway, outside the agent's reach.
- **`gc-agent export`** (or Export on the page) packs one campaign into one
  zip: the measurements in a single HDF5 file, the agent's folder, its
  sessions and logs, and the settings it ran on.

```mermaid
flowchart LR
    gcpc["GC PC<br/>the vendor's data files"] --> gcs["GC server<br/>ChromStream HDF5"]
    gcs --> run["The run<br/>Bluesky, ophyd"]
    gas["Gas devices"] -- "setpoints, readbacks" --> run
    run -- "writer key" --> tiled[("Tiled")]
    run --> exch["Run log and sidecar"]
    tiled -- "read-only key" --> tro["tiled-ro"] --> agent["The agent"]
    tiled -- "read-only key" --> page["Web interface"]
    agent --> folder["Campaign folder"]
    tiled -- "read-only key" --> zip["Campaign export<br/>data.h5 and the rest"]
    folder --> zip
```

## What is recorded for each run

A **run** is one plan from start to end, for example a series of six
injections. It is recorded with [Bluesky](https://blueskyproject.io/bluesky/),
the experiment orchestration library used at many synchrotrons, whose
records ("documents") go into the setup's Tiled.

| What | Where | Contents |
|---|---|---|
| **The run's start** | Bluesky's start document in Tiled | the setup, the plan, the campaign, the run's tag, and the commits of the GC-agent code and of the settings the run ran on (`gc_agent_code`, `gc_agent_settings`; a dev build is marked) |
| **One record per injection** | the run's event table in Tiled | the method's name and its parameters as the GC server reported them, the vial, the injection time, and a reference to the raw traces |
| **The raw traces** | arrays in Tiled, one per injection and detector channel | the signal against retention time, as the GC recorded it, with its metadata |
| **The gas** | a `gas` table in the same run, on a setup with gas lines | each device's setpoint and readback, read whenever the plan sets gas |
| **The run's end** | Bluesky's stop document | how the run ended: finished, stopped, aborted |
| **The run's log and sidecar** | the setup's exchange folder, `runs/<campaign>/<tag>.log` and `.json` | the run's config as it was parsed (the record of what ran: editing the agent's file afterwards changes nothing), the steps, any error |
| **The audit lines** | the setup's audit log | the request, the checks, each step, the safe values set at the end |

**How the raw traces get there.** When an injection ends, the GC server
reads the vendor's data files and returns them as an HDF5 file in
[ChromStream](https://github.com/MyonicS/ChromStream)'s format. The GC
device in the run writes each channel into Tiled, and only then is the
injection's record made, pointing to the traces. The raw data are safe in
the database before the run moves on, and nothing processes them on the
way: peaks are found later, by whoever reads them
([ADR-0002](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0002-gc-chromatogram-data-path.md)). Each
injection's traces are stored on their own, because the method, and with it
the trace's length, changes from one injection to the next
([ADR-0004](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0004-gc-raw-storage-dual-layout.md)).

**After an emergency stop** the GC finishes its method, and that injection's
traces still reach Tiled after the run was closed as aborted, marked as
coming after the abort.

## Who writes and who reads

Tiled runs with scoped API keys: each key may do only what its scope allows,
and the database itself refuses the rest.

| Key | May | Held by |
|---|---|---|
| **writer** (`bluesky-writer`) | read, create, write; **never delete** | the runner's container and its runs |
| **read-only** (`agent-ro`) | read only | `tiled-ro` (the agent's door), the gateway (for `inspect` and the export), the web interface |
| **admin** | everything | the one-off job that makes the two keys; nobody uses it day to day |

- **The agent holds no key.** It sends its reads to `tiled-ro`, which
  forwards only reads (`GET` and `HEAD`), adds the read-only key, and
  refuses every write. Two independent layers.
- **Nothing in routine use can delete.** Not even the code that writes the
  data holds the delete scope.
- **The browser holds no key.** The web interface reads Tiled on the server side.
- Keys are made at a setup's first start and checked at every start. They
  expire after a year; the page warns a month ahead.

## A setup's own Tiled, or an external one

Which Tiled a setup writes to is one of its settings (`tiled:` in
`setup.yaml`).

| | The setup's own Tiled (`tiled: own`) | An external Tiled |
|---|---|---|
| For | getting started, the simulator, a lab without a Tiled, a campaign for a paper | everyday use, with the lab's data in one place |
| Set-up | nothing to do: it starts with the setup, makes its own keys, has no port on the lab PC | its owner makes a node for the setup and two keys (writer and read-only); you store them with `gc-agent secret set` |
| What the agent sees | everything in it, which is only this setup's runs | only the setup's node: `tiled-ro` forwards nothing outside it |
| Fresh start | yes: the database starts empty, a check a reviewer can verify | refused, since nothing could prove that earlier data are out of sight |
| Backups, upgrades, keys | `gc-agent backup` packs it; the release pins its version | the server's owner |

The details are in [setup.yaml](../reference/setup-yaml.md), and setting up
an external Tiled in `deployment/tiled/external.md`. Moving runs from a
setup's own Tiled into an external one is not built yet.

## Where everything is kept

On the lab PC, everything a setup's campaigns produce is in one folder,
`data/<setup>/` inside the lab folder (by default `/srv/gc-agent`). The
settings and the secrets are kept apart from it, so a fresh start or a
backup can treat the data as one piece.
[The lab folder](../reference/lab-folder.md) shows the whole layout.

| Folder in `data/<setup>/` | Who writes it | The agent | What is in it |
|---|---|---|---|
| `tiled/` | the setup's Tiled | can't see it | the database's storage |
| `scratch/` | the agent | reads and writes (as `/scratch`) | the campaign folders, the hints, the agent's sessions (its own and its subagents') |
| `exchange/` | the gateway, the runner, the page | reads only | the run logs and sidecars, files `inspect` wrote, and the files you gave the agent on the page (`uploads/<campaign>/`) |
| `state/` | the gateway, the runner, the page | can't see it (only the gateway's socket) | the journal, the audit log, the notification log, the campaign records, the kill switch, the current run's status, `ABOUT.json` (what this period started from), the exports |
| `settings/` | `gc-agent up` | sees only its own setup's copy, read-only | the copies of the settings that were put into effect, one per commit |

**A campaign's folder** (`/scratch/campaigns/<campaign>/` for the agent)
holds the spec, the agent's notes, the method and run configs, its
processing code and tables (`peaks.csv`, `assignments.csv`), its analysis
code, the figures in `plots/` and the report in `report/`. A `cache/`
subfolder keeps a local copy of the injection table and the traces it has
read. You see the folder on the page under Documents and Figures; the page
reads it without following links and with a size cap on each file.
[Campaigns and the agent](campaigns.md#the-documents-a-campaign-produces)
describes the documents.

## The audit log and the journal

- **The audit log** (`state/audit.jsonl`) records every request to the
  gateway, every check that passed or refused, each step of a run, every
  method created, the runner's actions and the kill switch. It is
  append-only and hash-chained: each line carries a hash of the one before,
  so a line changed or removed afterwards is found. Arguments that look like
  secrets are redacted. The agent can read it (`lab-agent-gate audit`) and
  not write it.
- **The journal** (`state/journal/<campaign>.jsonl`) is the record of
  decisions: the agent's entries, your notes and your answers, each with
  who wrote it.
- **The notification log** (`state/notify.jsonl`) has the text of every
  message that was sent out.
- **The model calls** are logged by `llm-proxy`: the model, the sizes and
  tokens, the time and, on OpenRouter, the cost it billed; never the
  content.

## Reading the data yourself

- **In the web interface**: every run with its injections, the figures, the
  agent's documents and the journal.
- **From an export** (below): `data.h5` opens in any HDF5 reader, in Python,
  MATLAB or R.
- **With GC-agent's Python helpers**: `lab_agent_gate.analysis.injections()`
  gives the campaign's injection table, one row per injection and channel,
  and `trace(row)` one trace. They read Tiled, or an exported `data.h5` when
  the environment variable `LAB_AGENT_GATE_DATA` names it, so the agent's
  scripts and the companion notebook run unchanged on an export, off the
  lab PC.
- **Directly in Tiled**: a setup's own Tiled has no port on the lab PC, so
  reading it from your own computer with a personal key is not built yet.
  An external Tiled is read as its owner allows.
## Exporting a campaign

One campaign in one zip, to work with on another computer and to publish
with a paper:

```bash
gc-agent export <setup> <campaign>               # into exports/<setup>/<campaign>.zip
gc-agent export <setup> <campaign> --to <folder> # the zip into another folder
```

The page's Export tab makes the same zip; anyone who may read the page may
make one. The export stops nothing, and the campaign's files stay as they
are. It is refused for a
campaign the setup has no record of, for a setup that isn't up (the gateway
reads Tiled for it), while a run of that campaign is going, and when the zip
already exists. Over 2 GB to pack, it names the biggest files and asks first
(`--large` on the command line).

```text
<campaign>/
  data.h5          the measurements and the agent's final tables
  agent/           the campaign folder as the agent left it, without cache/
  trace/           sessions/ (the agent's, analysts/, reviewers/), this campaign's
                   lines of the model-call log, the audit log and the notification
                   log, its journal, the agent's instructions and hints as at the
                   export, steps.csv (one row per message, with tokens and cost)
  record/          the campaign's record, ABOUT.json, the settings in effect,
                   the run logs and sidecars, versions.txt (the packages it ran on)
  README.md        how to read data.h5 and run the agent's scripts on it
  SHA256SUMS       a checksum for every file
```

**`data.h5`** holds only measurements and the agent's final tables:

| Path | What |
|---|---|
| `/` (attributes) | the campaign, its title, the setup, the Tiled it came from, when it was exported, the code |
| `/injections/` | the injection table, one row per injection and channel |
| `/traces/<run>/<channel>/<row>/` | each trace: retention time (min) and signal, with its metadata; compressed without loss |
| `/runs/<run>` | the Bluesky start and stop documents, and each event table (the gas readings among them) |
| `/results/peaks/`, `/results/assignments/` | the agent's `peaks.csv` and `assignments.csv`, as checked at the export |

A table is a group with one dataset per column, so MATLAB and R read it as
well as Python. Each run keeps its run identifier and the address of the
Tiled it came from, which is the provenance. Links and anything else the
agent left in its folder that isn't a regular file are left out.

A campaign that is still going can be exported; the logs are taken up to
that moment, and the README says when.

## Backups and fresh starts

- **`gc-agent backup <setup>`** stops the setup, packs its whole data folder
  (Tiled's storage included) and a copy of the settings' git history into
  one compressed file with a checksum, and starts the setup again on the
  same code and settings. It is refused while a run is going. Restoring is
  by hand for now.
- **`gc-agent fresh-start <setup> <name>`** moves the setup's data folder
  into the lab folder's `archive/`, nothing deleted, and starts with an
  empty one, for a blind campaign.

[Day to day](../lab/operating.md) has both, step by step.
