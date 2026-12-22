# The lab folder

Everything specific to one lab lives in one folder on the lab PC, the lab
folder: `/srv/gc-agent` by default, or the folder `$GC_AGENT_LAB` names. It
holds the settings people edit and commit, the secrets, and everything each
setup's campaigns produce. The code lives elsewhere, in the checkout. This
page lists every folder and file in it, who writes it, who reads it, its
permissions, and what a fresh start, a backup and an export take from it.
Why there is one folder and one command:
[ADR-0022](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0022-the-box-one-lab-folder-and-the-gc-agent-command.md).

## The layout

```text
/srv/gc-agent/                      owned by you ($GC_AGENT_LAB elsewhere)
├── settings/                       the settings: a git repository of their own
│   ├── lab.yaml                    the page, the notifier, the message rates
│   ├── models.toml                 the LLM backends and models
│   └── setups/<setup>/             setup.yaml, devices/, gc/, limits.json
├── secrets/                        0700, every file 0600
│   ├── llm/<backend>               one API key per backend in models.toml
│   ├── mattermost_bot_token        empty: no notifier
│   └── tiled/<setup>/{writer,ro}/key
├── data/
│   ├── <setup>/                    everything one setup produces
│   │   ├── state/                  kill switch, plan, audit, journal, campaign records
│   │   ├── scratch/                the agent's working folder (/scratch in its container)
│   │   ├── exchange/               run logs and files for the agent to read
│   │   ├── tiled/                  the setup's own Tiled's storage
│   │   ├── gc-sim/                 the simulated GC's methods and runs
│   │   ├── compose/                the compose project `up` started
│   │   └── settings/               the copies of the settings `up` put into effect
│   └── lab/compose.yaml            the web interface's compose project
├── archive/<setup>/<date>-<name>/  earlier data folders, after a fresh start
├── backups/                        0700: <setup>-<date>-<time>.tar.zst and .sha256
├── exports/<setup>/<campaign>.zip  gc-agent export's zips
├── web/                            0700: the SSH tunnel's socket (Caddy)
└── web-app/                        0700: the page's backend socket
```

`gc-agent init` makes `settings/`, `secrets/`, `data/`, `archive/`,
`backups/`, `web/` and `web-app/`; everything else is made when first
needed. See [`gc-agent init`](command.md#init).

!!! warning "The folder's owner"
    The services in the containers run as uid 1000 and gid 1000, and they
    write into the folders under `data/` that are bound into them. The lab
    folder must belong to that user: on a lab PC where the operator's
    account is uid 1000, make it yours (`sudo install -d -o $USER
    /srv/gc-agent`).
## Who reads and writes what

The containers never see the lab folder whole: each service gets only the
folders it needs, each bound at the same absolute path as on the lab PC
(except inside the agent's container, which sees its own paths). The agent
itself gets its scratch folder (read and write), the exchange folder (read
only), the folder holding the agent socket, the active-campaign file and
its own setup's folder in the settings in effect (read only). It never sees
`state/`, `secrets/` or any other setup. See
[The sandbox and the gateway](../concepts/safety.md).

| Path | Written by | Read by | Mode |
|---|---|---|---|
| `settings/` | people (edit, then `git commit`); the page only with `page.edit_settings: true`, and it never commits | `gc-agent up` (copies from git), `gc-agent` on the lab PC, the page (read only, its `.git` hidden) | yours, default |
| `secrets/llm/<backend>` | `gc-agent secret set llm/<backend>` | `llm-proxy`, `check-models`, `doctor` | 0600 in 0700 |
| `secrets/mattermost_bot_token` | `gc-agent init` (empty), `secret set` | `gateway`, `runner`, `watchdog`, `gc-agent` on the lab PC | 0600 |
| `secrets/tiled/<setup>/writer/key` | the `tiled-keys` job (own Tiled) or you (external Tiled) | `runner` (writes runs), `tiled-keys` | 0600 in 0700 |
| `secrets/tiled/<setup>/ro/key` | the same | `gateway` (`inspect`, export), `tiled-ro`, the page | 0600 in 0700 |
| `data/<setup>/state/` | `gateway`, `runner`, `watchdog`, the page, `gc-agent` on the lab PC | the same | default; `agent-socket/` 0700, `active/` 0755 |
| `data/<setup>/state/llm-proxy/` | `llm-proxy` | `watchdog`, `gateway`, export | default |
| `data/<setup>/scratch/` | the agent; `prepare_pi.sh` at each pi start; a fresh start (kept hints) | `gateway`, `runner` and `watchdog` (read only), the page (read only), export | default |
| `data/<setup>/exchange/` | `gateway`, `runner`, the page (uploads) | the agent (read only), `watchdog`, the page, export | default |
| `data/<setup>/tiled/` | the `tiled` service | `tiled`, `tiled-keys` (`server.env`) | 0700 |
| `data/<setup>/gc-sim/` | the `gc-sim` service | `gc-sim` | 0700 |
| `data/<setup>/compose/` | `gc-agent up` | `down`, `logs`, `compose`, `chat`, `acceptance.sh` | 0700, `env` 0600 |
| `data/<setup>/settings/` | `gc-agent up` | every service of the setup (read only); the agent's container binds its setup's folder of the copy in effect; the page | copies 0755 and 0644 |
| `data/lab/` | `gc-agent up`, `down` | `gc-agent compose lab`, `logs lab` | 0700 |
| `archive/` | `gc-agent fresh-start` | people | default |
| `backups/` | `gc-agent backup` | people | 0700 |
| `exports/` | `gc-agent export` | people | default |
| `web/` | Caddy (its socket `web.sock`) | your SSH tunnel | 0700 |
| `web-app/` | the page's backend (its socket `app.sock`) | Caddy | 0700 |

"default" means made with your umask.

## `settings/`

The settings, a git repository of their own. People edit and commit them;
`gc-agent up` refuses settings that are not committed (unless `--dev`) and
puts the committed version into effect. No service reads these files
directly: see [the settings in effect](#the-settings-in-effect).

| File | What it is | Reference |
|---|---|---|
| `lab.yaml` | The page's address and user, the notifier, the message rates. | [Settings](settings.md#labyaml) |
| `models.toml` | The LLM backends and models, by short name. | [Settings](settings.md#modelstoml) |
| `setups/<setup>/setup.yaml` | What the setup is: its GC, devices, safe values, checks, plans, GC server, Tiled, code. | [setup.yaml](setup-yaml.md) |
| `setups/<setup>/devices/*.yaml` | One file per piece of hardware. | [setup.yaml](setup-yaml.md#device-files) |
| `setups/<setup>/gc/` | The agent's skill about this GC (`SKILL.md`, `references/`). | [The GC skill](../lab/gc-skill.md) |
| `setups/<setup>/limits.json` | The GC server's method limits, also read by the setup's checks. | [limits.json](limits.md) |

A setup's name is its folder's name: lowercase letters, digits and `-`;
`lab` and `all` are refused.

## `secrets/`

`0700`, every file `0600`, none of them a link. Written only by
`gc-agent secret set` (or the `tiled-keys` job for a setup's own Tiled
keys), never printed. Each secret is bound only into the services that use
it; none reaches the agent's container.

| File | Holds |
|---|---|
| `llm/<backend>` | The API key of one backend in `models.toml`; one line. `up` refuses a backend whose key file is missing or empty. |
| `mattermost_bot_token` | The Mattermost bot's token; empty for `notifier.kind: none`. |
| `tiled/<setup>/writer/key` | The setup's Tiled writer key, `TILED_API_KEY=<key>`: read, create and write, never delete. |
| `tiled/<setup>/ro/key` | The setup's Tiled read-only key, `TILED_API_KEY=<key>`. |

For a setup's own Tiled, the `tiled-keys` job makes both keys at the first
`up` (valid one year) and checks them at every `up`; it never makes a key
again by itself. When it refuses (an expired key, replaced Tiled storage),
its log says what to type: remove the two key files and `up` again.

## `data/<setup>/`

Everything one setup's campaigns produce. It moves to the archive as a
whole at a fresh start.

### `state/`

The setup's state. The agent never sees this folder (except the two
sub-folders bound read only, noted below).

| Path | What it is |
|---|---|
| `KILL` | The kill switch: engaged while the file exists, whoever made it. Holds who and when. |
| `audit.jsonl` | The audit log: every gateway request and every operator action, as a hash chain. A fresh start begins a new chain. |
| `journal/` | One journal per campaign: the agent's notes and the operator's (`gc-agent journal`). |
| `campaigns/<slug>.json` | A campaign's record: its title, who started it and when, its chats and their models, the files the operator gave it. |
| `active/campaign.json` | The active campaign, the one the agent's bridge runs pi for; set from the page. Bound read only into the agent's container. |
| `plan.json` | The running or last plan: phase, tag, estimated end, error. `running: true` is the one-run lock. |
| `plan_request.json` | The run the gateway accepted, for the runner. |
| `runner.lock` | Held by the runner while it lives. `gc-agent status` reads it. |
| `gas.json` | The gas devices' latest readings, for the page. |
| `watchdog.json` | The watchdog's last findings. |
| `notify.jsonl` | Every question and alert sent. |
| `agent-socket/agent.sock` | The gateway's socket for the agent; the folder is bound read only into the agent's container. 0700. |
| `llm-proxy/llm_proxy.jsonl` | The proxy's log: model, backend, sizes, status, cost; never message bodies. |
| `llm-proxy/LLM_DOWN` | Written after a backend fails several times in a row; the watchdog reads it. |
| `deployed.json` | What the last `up` started: code, settings commit, copy in effect, dev or not, who, when. Removed by `down`. |
| `deploys.jsonl` | Every `up`'s record, oldest first, so an export names every code and settings version a campaign ran on. |
| `ABOUT.json` | The current period: written by a fresh start, with its check and the acceptance checks' result. |
| `exports/` | Exports made from the page (`<campaign>.zip`), and `export-here`'s `data.h5` while `gc-agent export` runs. |

### `scratch/`

The agent's working folder, `/scratch` in its container, the only folder it
can write. The gateway reads plan and method configs from it (read only).

| Path | What it is |
|---|---|
| `campaigns/<slug>/` | The agent's folder for one campaign: its notes, scripts, tables, report and companion notebook. |
| `sessions/<campaign>/` | pi's session files for the campaign (the main chat, the analysts' and reviewers'). |
| `hints/` | Lessons the agent keeps across campaigns, with `INDEX.md`. `hints/proposed/<campaign>/` holds drafts the operator reviews; a fresh start never keeps them. |
| `AGENTS.md`, `INCIDENTS.md`, `tools/` | Copied in by `prepare_pi.sh` at every pi start; whatever the agent changed there is replaced. |
| `.pi-agent/` | pi's configuration, rewritten at every pi start. |

Anything the agent writes here is untrusted: the page and the export read
it one path component at a time and never follow a link.

### `exchange/`

Files GC-agent writes for the agent to read (read only in its container).

| Path | What it is |
|---|---|
| `runs/<campaign>/<tag>.log` | One run's progress, as it happens. |
| `runs/<campaign>/<tag>.json` | One run's sidecar: its config, uid, one row per injection, its error. |
| `<run uid>/` | Traces the agent asked for with `inspect trace` (`.npz`). |
| `uploads/<slug>/` | Files the operator gave the campaign on the page. |

### `tiled/`

The setup's own Tiled (with `tiled: own`): its catalog, `authn.db`, data
and `server.env`, the server's own secrets (a secret key and the admin
password, 0600, written once at the first start). Nobody needs the admin
password day to day. Absent for an external Tiled.

### `gc-sim/`

The simulated GC (with `gc_server: gc-sim`): `methods/` (its method
library, seeded with the packaged templates at the first start), `data/`
(one `<run id>.D` folder per run) and its clock. Delete the folder, with
the setup down, to start the simulator clean.

### `compose/`

The compose project `up` started: the compose files from the same commit
as the images, at their paths in the repo (`deployment/compose.yaml`, the
own Tiled's files, the GC server's), and `env`, the variables they take
(0600). `down`, `logs`, `compose` and `chat` act on exactly this.

### The settings in effect

`data/<setup>/settings/` holds the settings in effect
([ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md)).
No service reads `settings/` at the top of the lab folder; they read a copy
`up` made.

| Path | What it is |
|---|---|
| `<commit>/` | `lab.yaml`, `models.toml` and `setups/<setup>/` as the settings commit has them (taken from git), and `copy.json`. Made once, never changed. |
| `dev-<hash>/` | The same for `up --dev` with uncommitted settings: the files as they were. |
| `current` | A link to the copy in effect. Every service reads through it. Replaced in one rename. |
| `in_effect.json` | The copy in effect, the code, dev or not, who, when. |

The copies stay; a fresh start archives them, a backup packs them. Every
run records the code and the settings copy it ran on in Tiled, its log and
its sidecar.

## `data/lab/`

`compose.yaml`, the web interface's project (`gc-agent-lab`: the page's backend
and Caddy) for every started setup, and `Caddyfile`, Caddy's settings from
the page's code. Written by `up` and `down`; do not edit them by hand.

## What a fresh start archives

`gc-agent fresh-start <setup> <name>` moves `data/<setup>/` as a whole to
`archive/<setup>/<date>-<name>/` (a rename: nothing is deleted), so the
archive holds the setup's state, scratch, exchange, own Tiled storage,
compose project and settings copies. The setup's old Tiled keys move into
the archived `tiled/keys/`: they fit only that Tiled. Then:

- the hints you keep are copied into the new `scratch/hints/` with their
  index lines (`hints/proposed/` never);
- the setup starts with an empty Tiled, new keys and a new audit chain;
- on the GC server, every method except `gc.templates` moves into a
  subfolder `_archive_<date>-<name>` that the method list doesn't show.

Not touched: `settings/`, `secrets/` other than the setup's Tiled keys,
other setups. The archive is never bound into any container. See
[`gc-agent fresh-start`](command.md#fresh-start).

## What a backup packs

`gc-agent backup <setup>` writes `backups/<setup>-<date>-<time>.tar.zst`
(0600, in a 0700 folder) and `<same name>.sha256`:

| Inside | What it is |
|---|---|
| `data/<setup>/` | The setup's whole data folder: Tiled's storage and its server secrets, state, scratch, exchange, settings copies. |
| `settings.bundle` | A git bundle of `settings/`, every commit. Uncommitted settings are named in `BACKUP.json`, not packed. |
| `secrets/` | Only with `--with-secrets`. |
| `BACKUP.json` | What is inside, when, by whom, the settings commit, the code. |

Not packed: other setups, the archive, the GC's methods on the GC PC.
Backups hold campaigns and Tiled's server secrets: keep them private. See
[`gc-agent backup`](command.md#backup).

## What an export packs

`gc-agent export <setup> <campaign>` writes
`exports/<setup>/<campaign>.zip`; the page's Export writes the same zip to
`data/<setup>/state/exports/<campaign>.zip`.

```text
<campaign>/
  data.h5          the campaign's runs and traces, and the agent's final tables
  agent/           the campaign folder as the agent left it, without cache/
  trace/           sessions/ (main, analysts/, reviewers/), this campaign's lines of
                   llm_proxy.jsonl, audit.jsonl and notify.jsonl, its journal,
                   instructions/ (AGENTS.md, tools/, hints/, INCIDENTS.md), steps.csv
  record/          campaign.json, ABOUT.json, deployed.json, deploys.jsonl, settings/
                   (the settings copies), runs/ (run logs and sidecars), versions.txt
  README.md        how to read data.h5 and run the agent's scripts on it
  SHA256SUMS
```

No secrets are in it: the agent's folders hold none, and the logs record
fixed fields without keys. Links in the agent's folders are left out. See
[Data](../concepts/data.md).
