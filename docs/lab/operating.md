# Day to day

This page is for running GC-agent once it is set up: starting and stopping
setups, working with the web interface and the terminal chat, the three stops,
changing settings, a clean start before a blind campaign, backups, exports,
and the few Docker habits that keep a run safe. The commands are typed in a
terminal on the lab PC; everything else happens on the page.

The examples use the setup `bran`; put your setup's name in its place.

## Start, stop, look

| Command | What it does |
|---|---|
| `gc-agent up [<setup>]` | starts a setup (without a name: every setup) and the web interface; puts changed settings into effect. Refused while a plan runs in the setup |
| `gc-agent down [<setup>]` | stops a setup; without a name, every setup and the page. Never deletes data |
| `gc-agent status [<setup>]` | the runner, the plan, the containers, the code and settings in effect, what changed since `up` |
| `gc-agent logs <setup> [service] [-f]` | the containers' logs; `gc-agent logs lab` for the page |
| `gc-agent doctor <setup>` | every link of the setup, green or red |
| `gc-agent chat <setup>` | the chat with the setup's agent, in the terminal |
| `gc-agent journal <setup> "<text>"` | a note to the agent in the active campaign's journal |

What `status`, `logs` and `doctor` print: [First checks](first-checks.md).
Every command: [The gc-agent command](../reference/command.md).

A few actions need Docker, and nothing on the lab PC but the `gc-agent`
command may use Docker, the page included. So these are always typed on the
lab PC: `up` (also to put changed settings into effect), `fresh-start`,
`acceptance` and `backup`. The setup page's **Commands** shows each line
with a copy button, and highlights `up` when a settings file changed since
the last one.

## The web interface

One page shows every started setup. Reach it through the SSH tunnel
([Install the lab PC](install.md#reach-the-page)).

| Page | What it is for |
|---|---|
| **Home** | "Needs you" across every setup, then one card per setup: idle, running, waiting for you, or emergency stop engaged. "Stop all" engages every setup's emergency stop |
| **Setup** | the instrument: the GC's state and the running plan with its progress, each gas device's reading against its range, the last chromatogram; then the setup's settings (read only, each file marked when it changed since `up`), the Commands to type, and the current period's record |
| **Campaign** | the chat with the agent, beside a side panel: Documents, Figures, Runs, Subagents, Journal, and Export |
| **Settings** | `lab.yaml` and `models.toml`, whether each is in effect, and whether every file loads |

### Campaigns and chats

- **A campaign starts on the page:** "+ New campaign" on a setup asks for a
  name and the model it starts on, makes it the setup's active campaign and
  starts the agent on it. Write the problem in your own words as the first
  message; drag files (a mixture table, a vendor sheet) into the chat.
- **One active campaign per setup.** Another campaign opens read only, with
  "Make this the active campaign", which works only when the setup is
  quiet: no plan running, no open question, the agent between turns.
- **A campaign is a set of chats.** "+ New chat" starts a fresh session in
  the same campaign; the agent then knows the campaign from its journal and
  its folder, not from the earlier chats. An earlier chat opens read only,
  with "Resume this chat". Switching chats never touches a running plan.
- **A campaign ends in the chat**, with the agent's last question ("which
  method") and its report. There is no "finished" button.
- **The model** of a chat is picked beside Send; every switch is a line in
  the journal under your name.

A campaign from start to end, with what the agent does at each stage:
[Campaigns and the agent](../concepts/campaigns.md).

### Questions

The agent asks with a card, under "Needs you" and in the place of the
message box:

- **Blocking**: the agent waits for your answer.
- **Timed**: a countdown; with no answer after 15 minutes the agent goes
  on with the recommendation it stated, inside every limit. Clicking into
  the card stops the countdown for good.
- "None of these, I'll explain" ends the question and brings back the
  message box; your next message is the answer.

A question is open on every browser and every terminal chat at once; the
first answer wins and closes it everywhere. Every answer goes into the
journal with who gave it.

!!! note "Questions are not a safety control"
    A question asks for your judgement, not your permission to stay safe.
    What the agent can do is bounded by the limits and the gateway
    whatever you answer, and a timed question proceeds on its own.

### Being told

- **"Needs you"** in the top bar counts open questions and alerts (a model
  that can't be reached, an agent idle after a long turn, a Tiled key that
  expires within a month). The browser tab's title shows the count.
- **Mattermost**, if set up: a direct message for each question and alert,
  with the question's text and a link to the page.
- **Browser notifications**, if you allow them, while the page's tab is in
  the background.

Routine progress never notifies you.

### Who may do what

| Role | Can |
|---|---|
| viewer | read everything, export a campaign |
| operator | chat, answer, write notes, start and pause campaigns, the three stops |
| admin | also edit the settings files on the page, when `lab.yaml` allows it |

For now the page knows one user, `page.user` in `lab.yaml`, with the admin
role: whoever has the tunnel open. Several users with their own roles need
a login service in front of the page, which is not built yet.

### When the page loses its connection

A grey "reconnecting" banner, nothing red. The agent and the plan go on;
the page comes back by itself with every open question. A setup whose
agent can't be reached shows "no connection", and still shows its
emergency stop if it is engaged.

## The terminal chat

```bash
gc-agent chat bran                 # --by <name>: who you are (default: your login name)
```

The terminal chat and the page show the same conversation, live, and any
number of them can be open at once. Answer questions in either. The chat
shows the agent's replies, its tool calls with their output, its
subagents, and question cards.

| Type | To |
|---|---|
| a message, Enter | send it; while the agent works, it steers the agent |
| Esc | abort the agent's turn (a running plan goes on) |
| `/new`, `/resume` | a new chat in the campaign, or another chat |
| `/model` | switch the model |
| `/compact [instructions]` | compact the conversation |
| Ctrl+T, Ctrl+O | show or hide the model's thinking, open or fold the tools' output |
| arrows and Enter, Esc | in a question: choose an answer, or close it without one |
| `/quit` | leave the chat; the agent goes on |

The chat needs an active campaign: start one on the page first.

## The three stops

| | What it does | Where |
|---|---|---|
| **Stop the agent's turn** | stops what the agent is doing now; a running plan goes on | the chat's round button (a square while the agent works) |
| **Stop the run** | ends the plan before its next injection, never inside one: an injection going on is finished; while the gas settles or the GC cools down, the plan ends at once. The gas goes to its safe values, as after any run | the run card: "Stop before the next injection" |
| **Emergency stop** (the kill switch) | gas off now (every gas device to its safe value), the plan aborted within about a second, every instrument request refused until cleared | the red button in the top bar, two clicks; or `gc-agent kill <setup> --engage` on the lab PC |

The emergency stop does not stop a GC method that is already running:
stopping a GC mid-method is unwise, so the method finishes with the gas off,
and the page says so ("GC: method finishing"). While it is engaged, a red
band on every page of the setup says since when and by whom, and shows the
gas as read from the devices.

```bash
gc-agent kill bran --engage     # from the lab PC: sets the safe values itself, then alerts
gc-agent kill bran              # is it engaged, and since when
gc-agent kill bran --clear      # after checking the setup
gc-agent kill all --engage      # every setup
```

**Clearing** takes a person: on the page you type the setup's name; on the
lab PC, `--clear` for each setup (there is no `kill all --clear`). Clear
only after checking the setup. Clearing sets nothing on the hardware; the
next plan sets its own flows.

If the page can't engage the stop, it says so and shows the line to type.
`gc-agent kill --engage` needs nothing but the setup's name and its device
files, so it works when the gateway, the runner or the page are down. If a
device can't confirm its safe value, the command exits with 4 and names it:
close that gas by hand. The kill switch covers only the gas GC-agent sets;
the physical emergency stop and the gas system's own interlocks stay in
your hands. How the stops work: [The safety model](../concepts/safety.md).

## Changing settings

Settings are files in `/srv/gc-agent/settings/`, a git repository. A
change takes three steps:

1. **Edit** the file, in any editor (VS Code over SSH, say), or on the
   page if `lab.yaml` allows it (`page.edit_settings: true`).
2. **Commit** it, with a reason:
   `git -C /srv/gc-agent/settings commit -am "Oven limit 250 °C, the new column"`.
3. **Put it into effect**: `gc-agent up bran` for the setup's own files,
   `gc-agent up` (every setup) for `lab.yaml` and `models.toml`.

A saved or committed edit changes nothing that runs until `up`. Meanwhile
the page marks each changed file, shows its diff against the copy in
effect and whether every file still loads, and highlights the `up` line
under Commands. The page never commits and never puts settings into effect
([ADR-0024](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md)).

What `up` does when only settings changed:

- it builds nothing, so it takes seconds;
- it stops the gateway and the runner, switches them to the new copy of the
  settings and starts them again;
- it recreates the agent's container, so the agent starts again on the new
  text, in the same chat. A turn in progress is cut off;
- every other service goes on;
- **it is refused while a plan runs**, because restarting the runner
  aborts the run. Wait for the plan to end, or stop it.

To try settings before committing them: `gc-agent up --dev bran`. They run
as they are, and every record says "dev build" until the next `up` from
committed settings.

!!! warning "Limits are changed by people, never at run time"
    The method limits (`limits.json`), the gas devices' limits and the safe
    values change only through this path: a person edits, commits and
    types `up`. Nothing the agent says, and no answered question, widens
    them. Change a gas device's limits together with the hard limit in the
    gas control system.

Every key of each file: [lab.yaml and models.toml](../reference/settings.md),
[setup.yaml and device files](../reference/setup-yaml.md),
[limits.json](../reference/limits.md).

## A fresh start before a blind campaign

A **blind campaign** is one where the agent must find a method without any
earlier result in reach: no earlier measurement, method or lesson. A
**fresh start** gives a setup that clean slate, as a new **period**, and
checks that it is clean.

```bash
gc-agent fresh-start bran paper-1             # paper-1: the new period's name
gc-agent fresh-start bran paper-1 --keep keep.txt   # the hints to keep, one file name per line
```

**It refuses**, changing nothing, when: the setup writes to an external
Tiled (that Tiled holds other data; its owner makes a new node instead);
`setup.yaml` names no `gc.templates:`; the kill switch is engaged; the
setup runs a dev build; settings aren't committed; a plan runs; or a period
of that name was already archived.

**It asks** about each **hint** (a lesson the agent kept for later
campaigns, in its `hints/` folder): keep or drop. A hint that names an
earlier campaign is marked. Then you type the setup's name to go on.

| | At a fresh start |
|---|---|
| The setup's data folder, `data/<setup>/` (Tiled's storage, the campaigns, the agent's folder, the journals, the audit log, the copies of the settings) | moved, whole, to `archive/<setup>/<date>-<name>/`. A rename: nothing is deleted |
| The setup's Tiled keys | moved with it: they fit only the archived Tiled. New ones are made |
| The hints you keep | copied into the new data folder. The agent's draft hints (`hints/proposed/`) are never kept |
| The methods on the GC | every method but the templates moved by the GC server into a subfolder of its method folder, `_archive_<date>-<name>`, which the method list doesn't show. A GC server without that route: you move them by hand |
| The settings, the code, the other secrets | unchanged |

Then the setup starts on an empty Tiled with a new audit log, and a check
runs: the method list shows only the templates, Tiled holds nothing but
the key job's empty `_key_check`, and no earlier campaign's name is in
anything the agent can read. The result goes into the period's record,
`data/<setup>/state/ABOUT.json`, and `gc-agent status` and the setup page
show it.

**The acceptance checks come last.** They need the agent, which starts
with the first campaign. Until then their line says "not yet" and the check
counts as red. Start the period's first campaign on the page, then:

```bash
gc-agent acceptance bran         # records the result in ABOUT.json
```

A failed line is loud, not blocking: printed in red, kept in `ABOUT.json`,
shown by `status`. The archived folder is never given to the agent.

## Backups

```bash
gc-agent backup bran                        # data and settings
gc-agent backup bran --with-secrets         # also the keys in secrets/
gc-agent backup bran --to /media/usb        # also a copy there, checksum checked
```

**Refused while a plan runs.** A running setup is stopped for a consistent
copy, packed, and started again on the same code and settings, the agent
in the same chat; it is started again even if packing fails. The file is
`backups/<setup>-<date>-<time>.tar.zst`, with a `.sha256` beside it
(`sha256sum --check` reads it). Both are readable by you only: they hold
the campaigns and Tiled's own secrets.

| Inside | What |
|---|---|
| `data/<setup>/` | the setup's whole data folder: Tiled's storage, campaigns, journals, audit log |
| `settings.bundle` | the settings' git repository, every commit. Uncommitted changes are named in `BACKUP.json`, not packed |
| `secrets/` | only with `--with-secrets` |
| `BACKUP.json` | what is inside, when, by whom, the settings commit, the code |

**Not in a backup:** the methods on the GC PC. For a GC on shared folders,
copy the method folder from its mount on the lab PC yourself, for example
`rsync -a /mnt/<gc>/methods/ <backup folder>/`. There is no timer for
backups yet: run one by hand, at a time no plan runs.

**Restoring** has no command yet and has not been rehearsed. The way: unpack the file into an
empty folder (a tar archive compressed with zstd, `tar --zstd -xf <file>`),
look at `BACKUP.json`, then, with the setup down (`gc-agent down <setup>`),
move the current `data/<setup>/` aside and the unpacked one into its place,
and `gc-agent up <setup>`. The settings' history comes back with
`git clone settings.bundle`.

## Exporting a campaign

An **export** puts one campaign into one zip, to work with on another
computer and to publish with a paper.

```bash
gc-agent export bran 2026-11-16-co-co2-split-on-the-molsieve
gc-agent export bran <campaign> --to /media/usb     # write the zip there
```

The campaign is named by its folder name (the date and its name's words,
as the page shows it greyed beside the title). The zip,
`exports/<setup>/<campaign>.zip`, holds:

| Folder or file | What |
|---|---|
| `data.h5` | the runs, the traces and the agent's final tables |
| `agent/` | the campaign's folder as the agent left it: its spec, scripts, figures, report |
| `trace/` | the agent's sessions, this campaign's lines of the logs, its journal, the instructions the agent had, and `steps.csv` (one row per message, with its billed cost) |
| `record/` | the campaign's record, the settings in effect, the code it ran on, the run logs |
| `README.md`, `SHA256SUMS` | how to read `data.h5` and run the agent's scripts on it; a checksum per file |

The setup must be up (the gateway reads Tiled). It **refuses** a campaign
the setup has no record of, a zip that is already there, a run of the
campaign that is still going, and final tables that don't pass their
check. More than 2 GB to pack is refused, naming the biggest files, until
you add `--large`. It stops nothing and can run during other work.

The page's **Export** tab (in a campaign's side panel) makes the same zip,
kept in the setup's `state/exports/`, with a download link; anyone who may
read the page may make one. What is in `data.h5` and how to work with it:
[Data](../concepts/data.md).

## Tiled keys

A setup's own Tiled has two keys, both made by the key job at the first
`up`: the writer key (the runs write with it) and the read-only key (the
agent and the page read with it). Each expires after one year; the page
warns a month before. When the key job refuses (an expired or revoked key,
a Tiled storage folder that was replaced), `up` stops, and the job's log
says why and what to type:

```bash
gc-agent logs bran tiled-keys
rm /srv/gc-agent/secrets/tiled/bran/writer/key /srv/gc-agent/secrets/tiled/bran/ro/key
gc-agent up bran
```

The key job never makes a key again by itself. Nobody needs Tiled's admin
password day to day; the server keeps it in its own storage folder.

## Removing a setup

```bash
gc-agent down <setup>                       # the page lets it go first
gc-agent compose <setup> down -v            # its Docker volumes too
git -C /srv/gc-agent/settings rm -r setups/<setup>
git -C /srv/gc-agent/settings commit -m "Without <setup>"
```

Its data folder, `data/<setup>/`, stays until you move or delete it.

## Docker habits

- **Never `gc-agent compose <setup> up -d` by hand while a plan runs.** It
  recreates the runner's container, which aborts the run (the gas is closed,
  the run is lost). `gc-agent up` refuses while a plan runs; `compose` by
  hand doesn't.
- **Restarting the gateway is safe** at any time. Stopping the runner
  aborts its run, with the gas closed, within its 60 s grace period.
- **Restarting the Docker daemon restarts every container on the PC**,
  including other projects', and aborts a running plan. Docker package
  upgrades do it too.
- **`docker kill` or `docker stop` by hand counts as a stop by hand.** The
  services' restart rule (`unless-stopped`) then leaves the container
  stopped, also after a reboot. Start it again with `gc-agent up <setup>`.
  A container that crashes is restarted by Docker.
- **`gc-agent compose <setup> <args>`** runs `docker compose` on the setup's
  project exactly as `up` started it, for anything else
  (`gc-agent compose bran ps`).
- **Images pile up**: one set per code version a setup ran. Remove the ones
  no setup runs ([Install the lab PC](install.md#update-to-a-new-version)).
