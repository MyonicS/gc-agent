# Install the lab PC

This page installs GC-agent on the lab PC for real use: Docker, the
`gc-agent` command, the lab folder with its settings and secrets, the first
start, and the way to the web interface. At the end the simulated setup
`sim-gc` runs on the PC, ready for your own GC to be added beside it. If
you only want to try the simulator, the shorter
[Try it on the simulator](../start/quickstart.md) is enough; this page
explains the same steps in full and adds what a production PC needs.

## What the lab PC needs

The **lab PC** is the Linux computer that runs GC-agent: a desktop PC or a
server that stays on and reaches the GC PC over the network. It is not the
GC PC itself, the Windows computer with the GC's software. Everything runs
on it in Docker containers: the agent, the gateway that checks its requests, the
runner that drives the instruments, the database (Tiled) and the web interface.

| | What is needed |
|---|---|
| **Operating system** | Linux. GC-agent is developed and run on Debian 13 on x86-64; other distributions and ARM are untested |
| **Docker** | Docker Engine with the Compose plugin and Buildx. Engine 28.0 or later (the agent's network needs its `isolated` gateway mode). We run Docker's own packages (`docker-ce`), Engine 29 |
| **Other software** | `git`, [uv](https://docs.astral.sh/uv/) and an SSH server for the operators' logins |
| **An account** | one Linux account that owns GC-agent's folder and types the `gc-agent` commands. **Its uid must be 1000** (below) |
| **CPU and memory** | each setup's agent container may use up to 8 CPUs and 16 GB of memory (its limits); the other services need little |
| **Disk** | the images (one set per code version you run), each setup's data and Tiled storage, backups |
| **Network** | the lab network: the GC PC, the gas control system (if any). The internet over HTTPS: the model provider, and while images are built, the container registries (Docker Hub, `ghcr.io`) and the Python and npm package indexes |

!!! warning "The account must have uid 1000"
    GC-agent's services run as uid 1000 (the agent's container starts as
    root and runs the agent itself as uid 1000), the uid of the operator's
    account on our PC; that is how the containers can read and write the lab folder,
    which belongs to that account and is closed to everyone else. Check
    with `id -u`: it must print `1000`. On most single-user Linux
    installs the first account has uid 1000. A lab whose account has
    another uid needs a dedicated account for GC-agent and images built
    for its uid: not supported yet.

## Docker

Install Docker Engine from Docker's guide for your distribution
([docs.docker.com/engine/install](https://docs.docker.com/engine/install/)),
with the Compose and Buildx plugins it lists. Docker must start at boot,
since GC-agent's services restart with it after a reboot:

```bash
systemctl is-enabled docker        # enabled
```

`gc-agent` runs as you and calls Docker in one of two ways:

| Your account | `gc-agent` runs | You are asked |
|---|---|---|
| in the `docker` group | `docker` | nothing |
| not in it | `sudo docker` | your sudo password, when a command needs Docker |

Membership of the `docker` group gives the same power as root on the PC.
With `sudo`, every command that touches Docker asks for your password,
which is a useful pause on a PC that drives instruments. Either works.

!!! danger "Never restart the Docker daemon on a PC that runs other containers"
    Restarting Docker restarts every container on the PC, GC-agent's and
    anyone else's. Upgrading Docker's packages restarts the daemon too.
    GC-agent's own services come back by themselves, but a running plan is
    aborted (its gas closed). Plan Docker upgrades for a time when no plan
    runs.

## The code and the `gc-agent` command

**Clone the repository** into the account's home folder. The clone stays:
the `gc-agent` command runs from it, and the images are built from its
commits.

```bash
git clone https://github.com/<owner>/gc-agent.git ~/gc-agent
cd ~/gc-agent
```

**Link the command** into a folder on your `PATH`, once:

```bash
mkdir -p ~/.local/bin
ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent
gc-agent --help
```

`deployment/gc-agent` is a short script that runs the command from the
clone it lives in, through `uv`; the first call sets up the Python
environment, which takes a moment. Every command and its options:
[The gc-agent command](../reference/command.md).

**Make sure git knows who you are** before the next step, since the
settings are committed under your name:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.org"
```

## The lab folder

The **lab folder** holds everything specific to your lab: the settings, the
secrets, each setup's data, the archive and the backups. It is
`/srv/gc-agent` unless the variable `GC_AGENT_LAB` names another folder.
Make it yours (the only `sudo` of the install besides Docker), then let
`gc-agent init` fill it:

```bash
sudo install -d -o $USER /srv/gc-agent
gc-agent init
```

??? note "Another folder than /srv/gc-agent"
    Set `GC_AGENT_LAB` in your shell's profile (`~/.bashrc` or
    `~/.profile`), so that every `gc-agent` command, now and after the next
    login, finds the same folder:

    ```bash
    echo 'export GC_AGENT_LAB=/data/gc-agent' >> ~/.bashrc
    ```

    The containers are given the same path; nothing else needs to change.

`gc-agent init` refuses a folder that isn't empty. It makes:

```text
/srv/gc-agent/
  settings/            the settings: a git repository with one commit
    lab.yaml             the page, the notifier, the message rates
    models.toml          the model providers and models (OpenRouter; only the key is missing)
    setups/sim-gc/       the example setup: the simulated GC
  secrets/             only you can open it; each file only you can read
    mattermost_bot_token   empty: no notifier
  data/                each setup's data, data/<setup>/, made at its first start
  archive/             earlier data folders, after a fresh start
  backups/             only you can open it
  web/, web-app/       the page's sockets, only you can open them
```

Every folder and file is described in
[The lab folder](../reference/lab-folder.md).

### Why the settings are in git

The settings are files you edit (in any editor; VS Code over SSH opens the
folder as you) and commit. The services never read the files you edit:
`gc-agent up` saves a copy of the committed settings and the services read
that copy ([ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md)).
So:

- a saved edit changes nothing that runs until you commit it and type
  `gc-agent up`;
- every run records the code commit and the settings commit it ran on, in
  its data in Tiled; years later you can say exactly which limits and which
  GC description a result came from;
- `gc-agent up` refuses settings that aren't committed and names the files.
  `gc-agent up --dev` starts them as they are, for trying something; every
  record then says "dev build".

## lab.yaml

`settings/lab.yaml` holds what is the same for every setup on the PC. The
file `init` writes:

```yaml
page:
  url: http://localhost:8420   # as you open the page in your browser
  user: operator               # the one user the page knows, for now
notifier:
  kind: none                   # or mattermost
rates:
  questions_per_hour: 10
  alerts_per_hour: 30
```

| Key | What it is |
|---|---|
| `page.url` | the page's address as your browser opens it, through the SSH tunnel below. The page refuses requests that come from any other address, so change it if you forward another local port. It is also the link in a notification |
| `page.user` | the one user the page knows: whoever has the tunnel open acts under this name, with every right. Letters, digits, `.`, `_`, `-` |
| `page.local_port` | optional, not set on a lab server: the page then has no port at all, only the tunnel's socket. Set (for example `8420`), the page is also served on this PC's `127.0.0.1`, and every account on the PC acts as `page.user`: for a laptop, not for a shared lab PC |
| `page.edit_settings` | optional, `false` unless set: `true` lets the page edit the settings files. It still never commits them or puts them into effect ([ADR-0024](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md)) |
| `notifier.kind` | `none`: questions and alerts show on the page only. `mattermost`: also a direct message from a bot to the setup's `operator` (a Mattermost user name in each `setup.yaml`) |
| `notifier.url` | the Mattermost server, `https://host[:port]`; only with `kind: mattermost` |
| `rates.questions_per_hour`, `rates.alerts_per_hour` | at most this many messages an hour, per setup |

The loader is strict: an unknown key, a missing one or a wrong value stops
`gc-agent up` with a message naming the file and the key. All keys:
[lab.yaml and models.toml](../reference/settings.md).

!!! note "Mattermost"
    With `kind: mattermost` you need a bot account on your Mattermost
    server (your Mattermost administrator makes it) and its token as the
    secret `mattermost_bot_token`. Each message goes to the Mattermost user
    named in the setup's `setup.yaml` (`operator:`). Mattermost is the only
    messenger built in.

## models.toml

`settings/models.toml` names the model providers (backends) and the
models the agent may use, by short names. The agent knows only the short
names; the proxy that holds the keys knows what each one means and refuses
any other
([ADR-0016](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0016-the-proxy-owns-the-model-list.md)).
`init` writes one for OpenRouter (GLM-5.4, Opus 5.5 and, for checks, GLM-5.3-flash), so with
OpenRouter only the key is left to set. For another provider or a
self-hosted model, and which models we use:
[Choosing a model](../start/models.md).

```bash
$EDITOR /srv/gc-agent/settings/lab.yaml /srv/gc-agent/settings/models.toml
git -C /srv/gc-agent/settings commit -am "This lab's settings"
```

## Secrets

Secrets are files in `secrets/`, written only by `gc-agent secret set`. It
reads the value without showing it (typed, or from a pipe), writes it so
that only you can read it, and never prints it. Each secret goes only into
the container that uses it; the agent's container gets none.

| Secret | When | |
|---|---|---|
| `llm/<backend>` | one for each `[backends.<backend>]` in `models.toml` | `gc-agent secret set llm/<backend>` |
| `mattermost_bot_token` | only with `notifier.kind: mattermost` | `gc-agent secret set mattermost_bot_token` |
| `tiled/<setup>/writer`, `tiled/<setup>/ro` | only for a setup that writes to an external Tiled; a setup's own Tiled makes its two keys itself | `gc-agent secret set tiled/<setup>/writer` |

For a backend named `openrouter` in `models.toml`:

```bash
gc-agent secret set llm/openrouter               # asks for the key, not shown
gc-agent secret set llm/openrouter < key.txt     # or from a file
```

A name `secret set` doesn't know is refused, with the list of names it
does know; a backend's name is known once it is in `models.toml`. The
value must be one line.

!!! warning "Keep keys out of chats and commits"
    Never paste a key into the agent's chat, a coding agent's chat or a
    settings file. The settings are in git and are copied into backups and
    exports; the secrets are not.

## Start

```bash
gc-agent up
```

Without a setup's name, `up` starts every setup in `settings/setups/`;
after `init` that is `sim-gc`. `gc-agent up <setup>` starts one. In order,
`up`:

1. loads every settings file and refuses any that doesn't load, naming the
   problem;
2. refuses settings that aren't committed (unless `--dev`), and a setup
   where a plan is running;
3. builds the images Docker doesn't have yet. **The first build downloads
   the base images and every package and takes several minutes**; later
   ones are needed only for new code;
4. saves the copy of the settings the services will read;
5. starts the setup's services (its own Tiled, the gateway, the runner,
   the watchdog, the model proxy, the read-only Tiled proxy, the agent, and
   the GC server when the setup runs one), then the web interface for every
   started setup.

It prints one line per setup, then the page's:

```text
sim-gc: started, code 3f2a9c1e0b7d, settings 8d41c0a2f9e3, new settings in effect
the web interface: sim-gc
open http://localhost:8420 through the SSH tunnel: ssh -N -L 8420:/srv/gc-agent/web/web.sock <you>@<this PC>
```

Then check every link of the setup: `gc-agent doctor sim-gc`. Every line
should be green ([First checks](first-checks.md)).

## Reach the page

The web interface has **no published port**: no container listens on any
network port of the lab PC. The page's front door is a Unix socket in the
lab folder, `/srv/gc-agent/web/web.sock`, in a folder only the lab folder's
owner can open; the proxy in front of the page (Caddy) has no network at
all. You reach it through an SSH tunnel, logged in as that account. Someone
else on the lab network, or a process in another container, cannot reach
the page.

On the PC you work from, add an entry to `~/.ssh/config`:

```text
Host gc-agent
    HostName lab-pc.example
    User operator
    LocalForward 8420 /srv/gc-agent/web/web.sock
    ExitOnForwardFailure yes
```

with your lab PC's name or address for `HostName` and the lab folder's
owner for `User` (and the lab folder's path if it isn't `/srv/gc-agent`).
Then:

```bash
ssh -N gc-agent
```

and open [http://localhost:8420](http://localhost:8420) in the browser.
`-N` keeps the tunnel open without a shell; close it with Ctrl+C. The page
comes back by itself when the tunnel is opened again.

!!! note "One user, for now"
    Whoever has the tunnel open is `page.user`, with every right: the same
    trust as an SSH login to the account. Several people with their own
    names and roles need a login service in front of the page (planned,
    not built). If you forward another local port, set `page.url` to match,
    commit and `gc-agent up`.

## After a reboot

Nothing needs starting by hand. Every long-running service has a restart
rule, so Docker starts them again when it starts. A plan that was running when the PC went
down is never started again: when the runner starts, it finds the
unfinished run, sets every gas device to its safe value, marks the run
interrupted and sends an alert. Until the runner is back, nothing sets
the MFCs: they hold their last setpoint.

A GC connected through shared folders needs those folders mounted again
after a reboot; with the mount lines in
[Connect an Agilent GC](agilent-chemstation.md) that happens by itself.

## The code a setup runs

A setup always runs a commit, never the files in your working copy:

- `gc-agent up` builds the images from a commit with `git archive`: one
  image for every service, `gc-agent:<12 characters of the commit>` (and
  `gc-sim:<commit>` for the simulated GC). Tests, documentation and
  notebooks never reach an image.
- The commit is the setup's `code:` in its `setup.yaml` (a tag or a commit),
  or, without `code:`, the clone's `HEAD` when `up` starts. Pin `code:` on
  a setup that drives hardware, so a `git pull` for another setup doesn't
  change it.
- `gc-agent up --dev <setup>` builds the working copy as it is, for
  development. It is refused on a setup with `code:`, marked "dev build" in
  `status`, on the page and on every run, and a fresh start refuses it.
- `gc-agent build <setup>` builds the images without starting anything;
  that is harmless while a plan runs.
- The web interface runs the clone's `HEAD`.

```yaml
# settings/setups/<setup>/setup.yaml
code: v1.0.0          # a tag or a commit; without it, the clone's HEAD at `up`
```

## Update to a new version

1. Read the release notes.
2. Get the new code in the clone: `git -C ~/gc-agent pull`, or
   `git -C ~/gc-agent checkout <tag>`.
3. Optionally build the images now, while plans run:
   `gc-agent build <setup>`.
4. When no plan runs, `gc-agent up`. Setups without `code:` start on the
   new `HEAD`. A pinned setup stays on its code until you change its
   `code:`, commit and `gc-agent up` it. `gc-agent status <setup>` says
   `"code_changed": true` when a setup runs other code than `up` would
   start now.
5. Run the checks again: `gc-agent doctor <setup>`, and the acceptance
   checks, which must pass after any change to the agent's sandbox
   ([First checks](first-checks.md#the-acceptance-checks)).

Old images stay on disk until you remove them: list them with
`sudo docker image ls gc-agent` (and `gc-sim`) and remove the ones no
setup runs with `sudo docker image rm <image>`.

## Next

- Connect your GC: [Connect an Agilent GC](agilent-chemstation.md) or
  [Connect another GC](other-gc.md).
- A new setup next to `sim-gc`: [The setup folder](setup-folder.md).
- Day-to-day commands: [Day to day](operating.md).
