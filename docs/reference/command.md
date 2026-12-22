# The `gc-agent` command

`gc-agent` is the one command an operator types on the lab PC. It makes the
lab folder, stores secrets, builds and starts each setup's containers, shows
their state, engages the kill switch, writes to a campaign's journal, and
packs backups and exports. This page lists every subcommand and flag, what
each one refuses, its exit codes and the environment it reads. The other
commands you may meet (the agent's `lab-agent-gate`, `pi-bridge`, `gc-sim`,
the GC server) are at the end. For the order in which to use them, see
[Install](../lab/install.md) and [Day to day](../lab/operating.md).

## Running it

`gc-agent` is a console script of the `lab-agent-gate` package. Two ways to
run it from a checkout:

=== "From anywhere (recommended)"

    `deployment/gc-agent` is a small wrapper that runs
    `uv run --project <checkout> --quiet gc-agent "$@"`. Link it into your
    `PATH` once:

    ```bash
    ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent
    gc-agent --help
    ```

=== "From the checkout"

    ```bash
    uv run gc-agent --help
    ```

`gc-agent` runs as your own user. The only thing it runs as root is Docker:
it calls `docker` if you are in the `docker` group, otherwise
`sudo docker` (so it may ask for your password). Nothing else needs `sudo`,
except making the lab folder once (see [`init`](#init)).

!!! note "Output"
    Most subcommands print JSON. `init`, `secret set`, `up`, `down`,
    `build`, `backup` and `export` print plain lines; `compose-env` prints
    the env file; `doctor`, `fresh-start`, `acceptance` and `check-models` print
    one line per check. `logs`, `chat` and `compose` hand the terminal over to
    `docker compose`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done. |
| 1 | Refused or failed. The reason is printed as `gc-agent <subcommand>: <reason>` (or as the subcommand's own message), never as a traceback. Also: `status` while a runner is down, `doctor` with a red line, `check-models` with a model not served, `acceptance` with a failed check, `fresh-start` with a failed check, `kill` when a setup's switch may not be engaged. |
| 2 | The command line is wrong (argparse's usage error). |
| 4 | `kill`: the switch is engaged, but some device did not confirm its safe value. |

`logs`, `chat` and `compose` exit with `docker compose`'s own code.

## Environment

| Variable | Read by | Meaning |
|---|---|---|
| `GC_AGENT_LAB` | every subcommand | The lab folder. Default `/srv/gc-agent`. Read at every call, so you can point one command at another folder. See [The lab folder](lab-folder.md). |
| `USER` | `kill`, `journal`, `chat` | The default for `--by`: who did it, in the audit log, the journal and on the page's cards. |
| `GC_AGENT_SETTINGS` | every subcommand | Set inside a setup's containers to the copy of the settings in effect. Leave it unset on the lab PC: there the settings are read from `settings/`. |
| `GC_AGENT_IMAGE_CODE`, `GC_AGENT_CODE` | `serve`, `runner`, `status` | Set inside the containers (by the image and by `up`). They tell `serve` and `runner` to check that the image is the code the setup was started for. Not set on the lab PC. |

## The subcommands at a glance

| Subcommand | For | What it does |
|---|---|---|
| [`init`](#init) | setting up | Makes a new lab folder, its settings in git. |
| [`secret set`](#secret-set) | setting up | Writes one secret (an API key, a token, a Tiled key). |
| [`check-models`](#check-models) | setting up | Asks each LLM backend whether it serves the models in `models.toml`. |
| [`up`](#up) | daily | Checks a setup's files, builds missing images, puts the settings into effect, starts the setup and the web interface. |
| [`down`](#down) | daily | Stops a setup, or everything. |
| [`status`](#status) | daily | The runner, the running plan, the containers, the code and settings in effect. |
| [`logs`](#logs) | daily | A setup's or the page's container logs. |
| [`chat`](#chat) | daily | The terminal chat with a setup's agent. |
| [`doctor`](#doctor) | daily | One green or red line per link of a setup. |
| [`kill`](#kill) | safety | Shows, engages or clears a setup's kill switch. |
| [`journal`](#journal) | daily | Writes a note to the agent in its campaign's journal. |
| [`notify-test`](#notify-test) | setting up | Sends a test notification. |
| [`export`](#export) | data | One campaign in one zip. |
| [`backup`](#backup) | data | A setup's data folder and the settings in one file. |
| [`fresh-start`](#fresh-start) | data | Archives a setup's data and starts a clean period, before a blind campaign. |
| [`acceptance`](#acceptance) | safety | Runs the agent's sandbox acceptance checks and records the result. |
| [`build`](#build) | power users | Builds a setup's images without starting anything. |
| [`compose`](#compose) | power users | `docker compose` on a setup's project as `up` started it. |
| [`compose-env`](#compose-env) | power users | Prints the variables a setup's compose files take. |
| [`serve`](#serve), [`runner`](#runner), [`watchdog`](#watchdog) | containers | The gateway, the runner and the liveness sweep, in the foreground. |
| [`doctor-here`, `export-here`, `fresh-start-here`](#doctor-here-export-here-fresh-start-here) | containers | The parts of `doctor`, `export` and `fresh-start` that run inside the setup's gateway container. |

---

## Setting up

### `init`

```text
gc-agent init [--local-page]
```

Makes a new lab folder at `$GC_AGENT_LAB` (default `/srv/gc-agent`):

- `settings/` with `lab.yaml` and `models.toml` from the templates and the
  example setup `setups/sim-gc/` (links resolved, so its `gc/` is a real
  copy), as a git repository with one commit by you;
- `secrets/`, `backups/`, `web/` and `web-app/` (mode 0700), `data/` and
  `archive/`;
- an empty `secrets/mattermost_bot_token` (0600), so the services can bind
  it from the start (an empty token means no notifier).

With `--local-page`, `lab.yaml` gets `page.local_port: 8420`: the page is
also served on this PC's `127.0.0.1:8420`, for a browser on the same PC
(the quickstart). Without it, the page is reached only through the SSH
tunnel.

It prints what to do next. **Refuses** a folder that is not empty, one it
cannot create, and one you cannot write; and, before writing anything,
when git doesn't know your name and email to commit with. The usual first step:

```bash
sudo install -d -o $USER /srv/gc-agent     # once: the folder is yours
gc-agent init
```

### `secret set`

```text
gc-agent secret set NAME
```

Writes one secret into `secrets/`, mode 0600, in folders of mode 0700. At a
terminal the value is typed without echo; otherwise it is read from stdin
(`gc-agent secret set llm/main < keyfile`). The file is replaced in one
rename, so no reader ever sees half a key. The value is never printed.

| `NAME` | The file | Who uses it |
|---|---|---|
| `llm/<backend>` | `secrets/llm/<backend>` | `llm-proxy`, `check-models`, `doctor`. One per backend in `models.toml`. |
| `mattermost_bot_token` | `secrets/mattermost_bot_token` | The notifier, with `notifier.kind: mattermost`. |
| `tiled/<setup>/writer` | `secrets/tiled/<setup>/writer/key` | The runner writes runs with it. Only for an external Tiled: a setup's own Tiled makes its keys itself. |
| `tiled/<setup>/ro` | `secrets/tiled/<setup>/ro/key` | `tiled-ro`, the gateway's `inspect`, the page. Same as above. |

**Refuses** a name the lab folder does not know (the error lists the known
ones: the backends come from `models.toml`, the setups from
`settings/setups/`), an empty value, a value of more than one line, and a
link anywhere in the secret's folder path.

A Tiled key can be pasted alone or as `TILED_API_KEY=<key>`, the form in
which the key job writes it.

### `check-models`

```text
gc-agent check-models
```

Asks each backend in `models.toml` for its model list (`GET <url>/models`,
with the backend's key) and prints one line per model: `ok`, `not served`,
or why the backend gave no list. If the backend reports a context length
that differs from the file's `context`, the line says so as a warning. Lines
hold model ids and numbers, never a key. **Exit 1** if any model is not
served or a backend gives no list. Needs network access to the backends.

### `notify-test`

```text
gc-agent notify-test SETUP
```

Sends a test message through the setup's notifier (`lab.yaml`'s
`notifier`) to the setup's `operator`. Prints the result as JSON.

---

## Starting and stopping

### `up`

```text
gc-agent up [SETUP] [--dev]
```

| Argument | Meaning |
|---|---|
| `SETUP` | The setup to start. Without it: every setup in `settings/setups/`, then the page. |
| `--dev` | A dev build: the working tree as it is (uncommitted edits included) and the settings files as they are, without a commit. Marked "dev build" everywhere. |

What `up` does, for each setup named:

```mermaid
flowchart TD
    A[Load lab.yaml, models.toml and the setup through the loaders] --> B{Any refusal?}
    B -- yes --> X[Stop, change nothing]
    B -- no --> C[Decide the code: setup.yaml's code:, else HEAD; --dev: the working tree]
    C --> D[Build the images Docker lacks]
    D --> E{A plan running now?}
    E -- yes --> X
    E -- no --> F[Copy the committed settings into data/SETUP/settings/ and switch current to it]
    F --> G[Write the compose project into data/SETUP/compose/]
    G --> H[docker compose up -d]
    H --> I[Record code and settings in state/deployed.json and state/deploys.jsonl]
    I --> J[Write and start the web interface's project for every started setup]
```

When the copy of the settings changed, `up` stops the gateway and the runner
before the switch and starts them again; the agent's container is
recreated so pi starts on the new text. An `up` that changes only settings
builds nothing and takes seconds. See
[ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md).

**Refuses**, before it changes anything:

- any file the loaders refuse, in the settings folder or in the copy that
  would take effect (a setup's `gc/` that is a link to another setup's is
  not in the copy): `lab.yaml`, `models.toml` (including a
  backend whose key file is missing or empty), the setup's `setup.yaml`,
  its device files and, if it names checks, its `limits.json`;
- settings not committed in `settings/` (`lab.yaml`, `models.toml`,
  `setups/<setup>/`), unless `--dev`; the message names the files;
- a plan running in the setup: recreating the runner aborts the run. It
  asks again after the build, which can take minutes;
- `--dev` on a setup pinned with `code:`;
- a `code:` that is not a commit in the checkout;
- no setups in the lab folder.

If `docker compose up` fails after the gateway and the runner were stopped,
the message says so and tells you to run `gc-agent up <setup>` again once
fixed.

### `down`

```text
gc-agent down [SETUP]
```

Stops a setup's containers (`docker compose down`, never `-v`, so nothing
the setup keeps is removed). The page lets go of the setup's network first.
Without `SETUP`: the page, then every started setup. Removes
`state/deployed.json` once the setup has stopped, so the page no longer lists
it. A problem with the page or with another setup's files is reported at the
end, and stops nothing from being stopped.

### `status`

```text
gc-agent status [SETUP]
```

Without `SETUP`: every setup. Prints JSON per setup:

| Key | Meaning |
|---|---|
| `runner` | `up` while a runner holds `state/runner.lock`, else `down`. |
| `plan` | `state/plan.json`: the running or last plan, its phase, its estimated end. |
| `deployed` | What the last `up` started: code, settings commit, the copy in effect, dev or not, who, when. |
| `in_effect` | `data/<setup>/settings/in_effect.json`. |
| `containers` | Each container's service, state and health. |
| `settings_changed` | Settings files changed since that `up`, committed or not. |
| `code_changed` | Whether the code `up` would start now differs (not for a dev build). |
| `fresh_start` | The check of the last fresh start, from `state/ABOUT.json`. |

**Exit 1** while any setup asked about has no runner holding the lock.
Inside a container (the runner's health check) only `runner` and `plan` are
reported: there is no Docker and no git there.

### `logs`

```text
gc-agent logs SETUP|lab [SERVICE] [-f] [--tail N]
```

`docker compose logs` on the project `up` wrote. `lab` is the page's
project (`gc-agent-web`, `caddy`).

| Argument | Meaning |
|---|---|
| `SERVICE` | One service: `gateway`, `runner`, `watchdog`, `llm-proxy`, `tiled-ro`, `agent`, `tiled`, `tiled-keys`, `gc-sim` or `gc-server` (whichever the setup has). Default: all. |
| `-f`, `--follow` | Keep following. |
| `--tail N` | Lines per container. Default 200; `all` for everything. |

**Refuses** a setup that was never started.

### `chat`

```text
gc-agent chat SETUP [--by NAME]
```

The terminal chat with the setup's agent: `pi-bridge chat` in the agent's
container (`docker compose exec agent pi-bridge chat --by NAME`). The page
and any number of terminal chats show the same conversation. `--by` is who
answers the agent's questions, as the page's cards show it (default
`$USER`). `/quit` leaves pi running.

### `doctor`

```text
gc-agent doctor SETUP [--notify]
```

One line per link of the setup, green or red, in plain words. **Information
only**: it blocks nothing and writes nothing to a device. On an external
Tiled, the writer key's check keeps one empty container, `_key_check`,
beneath the setup's node and updates its metadata; nothing else is written
to Tiled.

- On the lab PC: the files load; the safe values are inside their limits;
  the GC PC's three folders are mounted (a ChemStation setup); every secret
  file is yours only; every model is served by its backend; Tiled's key job
  passed at the last `up` (own Tiled) or the writer key writes beneath the
  setup's node (external Tiled).
- In the setup's gateway container (`doctor-here`): the GC server answers
  and its method list can be read; each gas device reads once; Tiled
  answers to the read-only key.
- `--notify`: also sends the notifier a test message.

**Exit 1** if any line is red.

---

## Safety

### `kill`

```text
gc-agent kill SETUP|all [--engage | --clear] [--by NAME]
```

The kill switch from the lab PC, the second way besides the page's
emergency stop. See [Safety](../concepts/safety.md).

| Form | What it does |
|---|---|
| `kill SETUP` | Shows the switch's state as JSON. |
| `kill SETUP --engage` | Writes `state/KILL` and audits it: the runner sees it, a waiting request is withdrawn, and a running plan aborts and closes the gas (a GC injection already going finishes). Then sets every device in `safe_state` to its safe value from this process, then alerts the operator. |
| `kill SETUP --clear` | Clears the switch and audits it. Never touches hardware: the next plan sets its own conditions. Check the setup first. |
| `kill all --engage` | Engages every setup in the lab folder, going on past one that fails. |
| `--by NAME` | Who did it, in the audit log (default `$USER`). |

`--engage` needs only the setup's name to engage the switch, and only
`setup.yaml`'s `devices` and `safe_state` (and those device files) to make
it safe, so a setup that refuses every run still has its gas closed. If
`setup.yaml` cannot be read at all, the switch is still engaged and the
result says nothing was made safe. If alerts cannot be sent, the result
says why (`not_alerted`).

**Refuses** `kill all` without `--engage` (clear each setup on its own,
after checking it), and `--engage` with `--clear`.

**Exit codes:** 1 if some setup's switch may not be engaged (an `error` in
its result); 4 if the switch is engaged but some device did not confirm its
safe value.

### `acceptance`

```text
gc-agent acceptance SETUP
```

Runs the sandbox acceptance checks (`deployment/acceptance.sh`) in the
setup's running agent container and writes the result into the period's
`state/ABOUT.json`. The checks need pi running, so a campaign must have
started on the page. **Exit 1** unless every check passes. See
[First checks](../lab/first-checks.md).

---

## Campaigns and data

### `journal`

```text
gc-agent journal SETUP TEXT [--campaign NAME] [--by NAME]
```

Appends a note from a human to the campaign's journal, which the agent
reads. `--campaign` defaults to the setup's active campaign; `--by` to
`$USER`. **Refuses** when there is no `--campaign` and the setup has no
active campaign.

### `export`

```text
gc-agent export SETUP CAMPAIGN [--to FOLDER] [--large]
```

One campaign in one zip, to work with on another computer and to publish:
`exports/<setup>/<campaign>.zip` by default. `CAMPAIGN` is the campaign's
name as in `state/campaigns/` (its slug, such as
`2026-11-16-separate-the-c4-isomers`).

| Flag | Meaning |
|---|---|
| `--to FOLDER` | Write the zip there instead. |
| `--large` | Pack it even if it is over 2 GB. |

The zip holds `data.h5` (the runs, the traces and the agent's final tables,
read from Tiled in the gateway with the read-only key), the agent's campaign
folder, its sessions, this campaign's lines of the logs, the settings in
effect and a `README.md`. See [Data](../concepts/data.md).

**Refuses**, changing nothing: a campaign the setup has no record of; a
setup that is not up (its gateway reads Tiled); a zip already there; a run
of the campaign still going; final tables that don't pass their check; over
2 GB to pack without `--large` (the message names the biggest files). It
stops nothing; an active campaign can be exported, up to that moment.

The page's Export tab makes the same zip.

### `backup`

```text
gc-agent backup SETUP [--with-secrets] [--to FOLDER]
```

The setup's data folder and the settings in one file,
`backups/<setup>-<date>-<time>.tar.zst`, with a `.sha256` beside it
(`sha256sum --check` reads it).

| Flag | Meaning |
|---|---|
| `--with-secrets` | Also pack `secrets/` (the keys). |
| `--to FOLDER` | Also copy both files there (a USB stick) and check the copy's checksum. |

A running setup is stopped for the copy (the gateway, the runner and the
agent all write its data folder) and started again from the same project,
so it comes back on the same code, settings and chat. It is started again
even if packing fails. **Refuses** while a plan runs. What is packed: see
[The lab folder](lab-folder.md#what-a-backup-packs).

There is no `restore` command: unpack into an empty folder, check it, and
move `data/<setup>/` back with the setup down.

### `fresh-start`

```text
gc-agent fresh-start SETUP NAME [--keep FILE]
```

A clean period on one setup before a blind campaign: every earlier
measurement, method and lesson moved out of the agent's reach.

| Argument | Meaning |
|---|---|
| `NAME` | The new period's name; the archived folder is `archive/<setup>/<date>-<NAME>/`. |
| `--keep FILE` | The hints to keep, one file name per line, instead of being asked about each. |

It lists the hints in `scratch/hints/` (marking any that names an earlier
campaign) and asks keep or drop for each, unless `--keep`. You confirm by
typing the setup's name. Then it stops the setup, moves `data/<setup>/` to
the archive (a rename: nothing is deleted) with the old Tiled keys, copies
the kept hints into the new `scratch/hints/`, starts the setup (empty
Tiled, new keys, a new audit chain), asks the GC server to move every
method except `gc.templates` into an archive subfolder, and checks the
result into the new `state/ABOUT.json`. See
[The lab folder](lab-folder.md#what-a-fresh-start-archives).

**Refuses**, changing nothing: a setup the loaders refuse; an external
Tiled; no `gc.templates` in `setup.yaml`; the kill switch engaged; a dev
build; uncommitted settings; a running plan; a `NAME` that is not one
folder name; an archived folder of that name already there.

**Exit codes:** 0 when the check passes, or when only the acceptance checks
are pending (they need the first campaign: run
[`acceptance`](#acceptance) once it has started); 1 when the check fails.
A failed check does not undo anything: it is printed in red, kept in
`ABOUT.json` and shown by `status`.

---

## Images and compose (power users)

### `build`

```text
gc-agent build SETUP [--dev]
```

Builds the setup's images without starting anything: `gc-agent:<commit>`
for every service, and `gc-sim:<commit>` for a setup with
`gc_server: gc-sim`. `<commit>` is the first 12 characters of the setup's
`code:` or the checkout's `HEAD`. The build context is `git archive` of that
commit, so nothing uncommitted gets in. Harmless while a plan runs.

| Flag | Meaning |
|---|---|
| `--dev` | Build the working tree as it is, uncommitted edits and new untracked (not ignored) files included, as `gc-agent:dev`. The image carries a hash of those files (label `gc-agent.dev-context`), so `up --dev` rebuilds only when they changed. |

**Refuses** `--dev` on a setup pinned with `code:`, and a `code:` that is
not a commit in the checkout.

### `compose`

```text
gc-agent compose SETUP|lab ARGS...
```

`docker compose` with the project name, files and env file `up` wrote
(`data/<setup>/compose/`, or `data/lab/compose.yaml` for `lab`), followed
by your arguments. For anything the other subcommands don't cover:

```bash
gc-agent compose sim-gc ps
gc-agent compose sim-gc exec agent pi-bridge ping
gc-agent compose sim-gc down -v         # also removes the setup's volumes
```

**Refuses** a setup that was never started.

### `compose-env`

```text
gc-agent compose-env SETUP [--dev]
```

Prints the variables the setup's compose files take, one `KEY=VALUE` per
line: the images, the lab folder's paths, the models (as one line of JSON
each for the proxy and the agent), the Tiled addresses, the hosts the
sandbox check must find unreachable, and the ChemStation server's settings.
`up` writes the same into `data/<setup>/compose/env`. It creates the
folders the containers bind if they are missing. `--dev` names the dev
build's images.

---

## Run by the containers

These run inside a setup's containers (`deployment/compose.yaml`). You
rarely type them.

### `serve`

```text
gc-agent serve SETUP
```

The gateway in the foreground, on the agent socket
(`data/<setup>/state/agent-socket/agent.sock`). It is the `gateway`
service's command. **Refuses** to start from code the setup was not started
for: in a container, an image other than the one `up` started; on the lab
PC, for a setup pinned with `code:`, a checkout not at that commit or with
uncommitted changes.

### `runner`

```text
gc-agent runner SETUP
```

The runner in the foreground until SIGTERM: it starts each requested plan
as a process of its own and closes the gas when a run cannot. It is the
`runner` service's command. Same refusal as `serve`.

### `watchdog`

```text
gc-agent watchdog SETUP [--campaign NAME]
```

One liveness sweep: a model backend that is down, and an agent left idle
after a long turn, each alerted once. The `watchdog` service runs it every
five minutes. `--campaign` defaults to the active campaign; with none, only the
model outage is checked.

### `doctor-here`, `export-here`, `fresh-start-here`

```text
gc-agent doctor-here SETUP
gc-agent export-here SETUP CAMPAIGN
gc-agent fresh-start-here SETUP LABEL
```

The steps of `doctor`, `export` and `fresh-start` that need what only the
setup's gateway container reaches (the GC server, the devices, the setup's
own Tiled, which has no port on the lab PC). The host commands run them
there; each prints JSON.

---

## Other commands you may meet

### `lab-agent-gate`: the agent's command

The agent runs `lab-agent-gate` in its container; every subcommand except
the last five is a request to the gateway on the agent socket. Output is
JSON, capped so a tool result never floods the agent's context
(`--full PATH` writes the whole result to a file). Each answer carries
`now_utc`. What the agent is told about it:
[What the agent is told](agent-instructions.md).

| Subcommand | What it does |
|---|---|
| `health` | The gateway answers. |
| `kill` | Shows the kill switch (only the operator engages it). |
| `status --campaign C` | The kill switch, the running plan, the campaign's usage, the journal's tail. |
| `devices` | The setup's devices: type, limits, safe value. |
| `journal append --campaign C --text T`, `journal tail --campaign C [-n N]` | The campaign's journal. |
| `audit [-n N]` | The audit log's tail. |
| `inspect runs [--limit N]`, `inspect trace --run UID --channel CH [--row N]` | Read-only views of Tiled; a trace is written as `.npz` into the exchange folder. |
| `plan list`, `plan describe NAME`, `plan <name> --config FILE`, `plan status`, `plan stop`, `plan wait [--timeout-s S]` | The plans: see [Plans](plans.md). A config must be a JSON file in the agent's scratch folder. |
| `method list`, `method limits`, `method show NAME`, `method create --config FILE` | The GC server's method library: see [The GC server's API](gc-server-api.md). |
| `notify question --campaign C --mode blocking\|timed --json Q [--tool-call ID]` | Asks the operator (used by the `ask_operator` tool). |
| `setup-docs SETUP [--setups-dir DIR]` | Prints the setup's GC skill folder, the docs of its device types and its strategy skills. Loads the setup, so it is also a quick check that a setup folder loads. |
| `pi-config DIR [--base-url URL] [--campaign C]` | Writes pi's `models.json` and `settings.json` from `LAB_AGENT_GATE_MODELS`. |
| `llm-proxy [--host H] [--port P]` | The `llm-proxy` service. |
| `tiled-ro [--host H] [--port P]` | The `tiled-ro` service. |
| `serve [--uds PATH]` | Development only: a gateway without a setup, configured from the environment, with no plans. |

Global options: `--sock PATH` (the gateway's socket; default
`$LAB_AGENT_GATE_SOCK` or `/run/lab-agent-gate/agent.sock`), `--full PATH`.
Exit codes: 0 done; 2 the gateway refused (JSON with `error`, `detail`,
`status` on stderr); 3 the gateway is unreachable.

To check that a new setup folder loads before committing it:

```bash
GC_AGENT_LAB=/srv/gc-agent uv run lab-agent-gate setup-docs <setup>
# or, for a folder elsewhere:
uv run lab-agent-gate setup-docs <setup> --setups-dir path/to/setups
```

### `pi-bridge`

The agent container's main process (`packages/pi-bridge`).

| Subcommand | What it does |
|---|---|
| `pi-bridge serve` | Starts pi in RPC mode for the setup's active campaign and serves its clients on a socket that only root and the page's group open, never pi (as root, in the agent container). |
| `pi-bridge ping` | The container's health check: exit 0 if the bridge answers and pi runs, or no campaign is active yet (`no_campaign`). |
| `pi-bridge chat [--by NAME] [--pi DIR]` | A chat in the terminal; `gc-agent chat` runs it for you. |

All take `--socket PATH`.

### `gc-sim serve`

The simulated GC behind the GC server's API (`packages/gc-sim`). In a
setup with `gc_server: gc-sim` it runs as the `gc-sim` service; you can
also run it by hand for development:

```bash
uv run gc-sim serve --limits setups/sim-gc/limits.json       # on 127.0.0.1:8031
```

| Flag | Meaning |
|---|---|
| `--limits FILE` | Required: the limits file it runs under. It never picks one itself. |
| `--dir DIR` | Its method library and runs. Default `~/.local/state/gc-agent/gc-sim`. Delete it to start clean. |
| `--host H` | Default `127.0.0.1`; `0.0.0.0` in a container. |
| `--port P` | Default 8031. |
| `--config FILE` | The simulator's model. Default: its packaged `config/bran.yaml`. |
| `--seed N` | Default: the config's seed. |

See [The simulator](../concepts/simulator.md).

### `python -m gc_automation.serve`

The ChemStation GC server (`packages/gc-automation`), configured from
environment variables (`GC_COMM_DIR`, `GC_PATH_MAP`, `GC_METHOD_DIR`,
`GC_LIMITS_FILE`, `GC_START_TIMEOUT`, `GC_ALS_VIALS` and others; see
[The GC server's API](gc-server-api.md)). In a setup with a
`gc_server: chemstation:` block it runs as the `gc-server` service and
`up` derives every variable from that block.

| Flag | Meaning |
|---|---|
| `--host H` | Default `127.0.0.1`. |
| `--port P` | Default 8000. |

With `GC_REQUIRE_CIFS=1` (set by the service) it refuses to start, exit 2,
unless the command folder and every folder in `GC_PATH_MAP` is an SMB
mount.

### `gc-agent-web`

The web interface's backend, run by the page's container.

| Subcommand | What it does |
|---|---|
| `gc-agent-web serve [--socket PATH] [--static DIR] [--settings FILE]` | Serves the page on a unix socket that only Caddy reaches. Settings from `--settings` or `$GC_AGENT_WEB_CONFIG` (JSON, written by `up`). |
| `gc-agent-web ping` | Health check: exit 0 if the backend answers. |

### `gc-dash`

```bash
uv run gc-dash
```

A read-only terminal dashboard on the lab PC: the kill switch, the gas
devices, the journal and the last chromatogram of every setup in the lab
folder. It cannot reach a setup's own Tiled, which has no port on the lab
PC.

### Scripts in `deployment/`

| Script | What it does |
|---|---|
| `deployment/gc-agent` | The wrapper above. |
| `deployment/acceptance.sh SETUP` | The sandbox acceptance checks, in the setup's running agent container. `gc-agent acceptance` runs it and records the result. |
| `[E2E_MODEL=NAME] deployment/e2e.sh SETUP` | One pi turn through `llm-proxy`, on `models.toml`'s `test` model or `E2E_MODEL`; refused if neither is set (it never falls back to the start model). |
| `deployment/prepare_pi.sh` | Run by `pi-bridge` in the agent container before pi starts: writes pi's configuration and copies the agent's instructions into `/scratch`. Not for you to run. |
