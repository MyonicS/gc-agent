# Running GC-agent on a box

One lab folder, `/srv/gc-agent`, its settings in `settings/`, and the `gc-agent`
command for everything typed in a terminal on the lab PC. This is the reference
for whoever maintains the deployment; to set up a lab, start with
[`docs/lab/install.md`](../docs/lab/install.md). What each service is and how
the fence holds: [`docs/agent/container.md`](../docs/agent/container.md); why
there is no other way in: ADR-0022; how settings take effect: ADR-0023; the
page: ADR-0021.

`sudo` is only for Docker: `gc-agent` runs as you and calls `sudo docker`
(plain `docker` if you are in the docker group). GC-agent's projects are
`gc-agent-<setup>` and `gc-agent-lab`; they publish no port and bind only
folders in the lab folder. **Never restart the Docker daemon while a plan
runs:** it restarts every container on the PC.

## The command

`deployment/gc-agent` runs `gc-agent` from the checkout it lives in. Link it
once:

```bash
ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent
gc-agent --help
```

| Command | What it does |
|---|---|
| `gc-agent init` | a new lab folder, its settings in git (below) |
| `gc-agent secret set <name>` | writes a secret, typed without echo or from stdin; never shown |
| `gc-agent up [<setup>] [--dev]` | checks the files, builds the images it lacks, puts the settings into effect, starts the setup and the page; without a setup, every setup |
| `gc-agent down [<setup>]` | stops it (never removes its volumes); without a setup, everything |
| `gc-agent status [<setup>]` | the runner, the plan, the containers, the code and settings it started with, what changed since, the fresh start's check |
| `gc-agent logs <setup>\|lab [service] [-f]` | the containers' logs |
| `gc-agent chat <setup> [--by <name>]` | the terminal chat with the setup's agent |
| `gc-agent doctor <setup> [--notify]` | one line per link, green or red; blocks nothing |
| `gc-agent kill <setup>\|all --engage` / `--clear` | the kill switch, from the host |
| `gc-agent fresh-start <setup> <name>` | a clean period on one setup (below) |
| `gc-agent acceptance <setup>` | the agent's sandbox checks, recorded in the period's `ABOUT.json` |
| `gc-agent backup <setup>` | the setup's data and the settings in one file (below) |
| `gc-agent export <setup> <campaign>` | one campaign in one zip, to work with off the box (below) |
| `gc-agent build <setup> [--dev]` | the setup's images, without starting anything |
| `gc-agent compose <setup>\|lab <args>` | `docker compose` on the project as `up` wrote it, for anything else |
| `gc-agent check-models` | every model in `models.toml` answers on its backend |
| `gc-agent journal <setup> "<text>"` | a note to the agent in its campaign's journal |

## The lab folder

```
/srv/gc-agent/                  owned by your account; $GC_AGENT_LAB elsewhere
  settings/                     the settings, a git repository of their own (ADR-0023)
    lab.yaml                    the page's address and user, the notifier, the rates
    models.toml                 the backends and models
    setups/<setup>/             setup.yaml, devices/, gc/, limits.json
  secrets/                      0700, each file 0600
    llm/<backend>               one API key per backend in models.toml
    mattermost_bot_token        empty for no notifier
    tiled/<setup>/writer/key    made by the key job (its own Tiled) or by you (an external one)
    tiled/<setup>/ro/key
  data/<setup>/                 everything that setup's campaigns produce:
                                state/ (ABOUT.json among it), scratch/, exchange/, tiled/, gc-sim/,
                                compose/, and settings/: the copies `up` put into effect
  archive/<setup>/<date>-<name>/  earlier data folders, after a fresh start
  backups/                      0700: <setup>-<date>-<time>.tar.zst and its .sha256
  web/                          0700: the tunnel's socket (Caddy)
  web-app/                      0700: gc-agent-web's socket
```

**The settings are files you edit and commit** in `settings/` (VS Code
over SSH opens the folder as you). Nothing else writes them: the page only
reads them. `gc-agent up` refuses a setup whose settings aren't committed,
names the files, and records the commit it started with; `--dev` starts
them as they are, marked "dev build".

**A saved edit changes nothing that runs.** The services read a copy of the
settings that `up` saved (ADR-0023), never the files you edit:

- `up` puts the committed settings into `data/<setup>/settings/<commit>/`
  (with `--dev`, the files as they are, into `dev-<hash>/`), writes
  `in_effect.json` beside it and points `current` at it. The copies stay;
  a fresh start archives them, a backup packs them.
- When the copy changes, `up` stops the gateway and the runner, swaps
  `current`, starts them again, and recreates the agent's container, so
  pi starts on the new text. Every other service goes on. An `up` that
  changes only settings builds nothing and takes seconds; like every
  `up`, it is refused while a plan runs.
- Every run records the code and the settings it ran on (`gc_agent_code`,
  `gc_agent_settings`) in its start document in Tiled, its `RE.md` and its
  sidecar.
- Until then the page marks each file you saved ("changed since `up`"),
  with its diff and whether every file still loads, and highlights `gc-agent
  up <setup>` under Commands.

### A new lab folder

```bash
sudo install -d -o $USER /srv/gc-agent      # once, the only sudo here
gc-agent init                               # settings/: lab.yaml, models.toml, setups/sim-gc (the example), one commit
$EDITOR /srv/gc-agent/settings/lab.yaml /srv/gc-agent/settings/models.toml
git -C /srv/gc-agent/settings commit -am "This lab's settings"
gc-agent secret set llm/<backend>           # one per backend in models.toml
gc-agent secret set mattermost_bot_token    # only with notifier.kind: mattermost
gc-agent up
gc-agent doctor sim-gc
```

**A new setup** is a folder copied from `settings/setups/sim-gc/` and edited
(`setup.yaml`, `devices/`, `gc/`, `limits.json`), then committed and `up`.
A setup named `lab` is refused (the page's project). `doctor` says what
doesn't answer.

### `lab.yaml`

```yaml
page:
  url: http://localhost:8420    # as you open it: the link in a question's message
  user: operator                # the one user the page knows, for now
notifier:
  kind: none                    # or mattermost, with url: and the secret mattermost_bot_token
rates:
  questions_per_hour: 10
  alerts_per_hour: 30
```

### `models.toml`

pi knows the models only by short names; `llm-proxy` knows what each name
means and refuses any other (ADR-0016). `gc-agent init` writes a commented
example; the shape:

```toml
start = "opus"       # the model pi starts a new session on: the lab's default
test = "glm"         # the model checks run on (e2e.sh); never falls back to start

[roles]              # each kind of subagent and its model
analyst = "glm"
reviewer = "glm"

[backends.institute] # key: secrets/llm/institute
url = "https://<host>/<tenant>/v1"

[models.glm]
backend = "institute"
id = "<the backend's model id>"
context = 250000     # tokens, required: the backends do not report it
images = true
label = "GLM-5.3-flash"   # optional: how the web interface names it (the short name stays in the journal)
```

`gc-agent up` refuses a file that doesn't load, naming the entry;
`gc-agent check-models` asks each backend.

### `setup.yaml`: where its GC server, Tiled and code come from

```yaml
gc_server: gc-sim          # gc-sim (its compose file ships with GC-agent) | external (devices/gc.yaml's address)
# gc_server:               # or our ChemStation server, in the setup's project (setups/bran is the example)
#   chemstation:
#     pc: 192.0.2.11          # the GC PC (a made-up address)
#     folders: {comm: {mount: /mnt/bran-gc/comm},
#               data: {mount: /mnt/bran-gc/data, chemstation: 'C:\cs_data\1\Data\Automation'},
#               methods: {mount: /mnt/bran-gc/methods, chemstation: 'C:\cs_data\1\Methods\Automation'}}
#     start_timeout_s: 900
#     vials: null           # a GC with an autosampler: "101-116"
tiled: own                 # its own Tiled, in its project; or, beneath a node of an external one:
# tiled:
#   external: {url: https://tiled.example:8443, node: gc-agent/bran}
code: v0.4.0               # optional: the tag or commit it runs; default HEAD at `up`
gc:
  templates: [BRAN_RWGS_EmTr_2026]   # the methods a fresh start keeps
```

The hosts the agent must not reach are derived from these (the setup's
Tiled, every device file's address, our ChemStation server's GC PC on 445,
the Docker host's 22 and 8000), never typed. An external Tiled: [`tiled/external.md`](tiled/external.md).

## The code a setup runs

Images are built from a commit, never from the working tree: `git archive`
of the setup's `code:`, or of the checkout's `HEAD`. One image for every
service (`gc-agent:<12 characters of the commit>`), from wheels, so tests,
docs and notebooks never reach it; the simulated GC's adds gc-sim
(`gc-sim:<commit>`). `up` builds what Docker lacks; `gc-agent build` does
it beforehand (harmless while a plan runs). The containers check that their
image is the code `up` started them for.

`--dev` builds the working tree as it is (`gc-agent:dev`), and is refused
on a setup with `code:`. The image carries a hash of the files it was built
from (the label `gc-agent.dev-context`), so `up --dev` builds again only
when the working tree changed. `status` says "dev
build", and a fresh start refuses one.

A setup's project (`data/<setup>/compose/`) holds the compose files from
the same commit as its images and the env file, so `down`, `logs`,
`compose` and `chat` act on what was started; `state/deployed.json`
records the code, the settings commit, the copy in effect, who and when.
`up` decides the code once, at its start: a commit made during its build
waits for the next `up`.

## Up, down, status

```bash
gc-agent up sim-gc                # or every setup: gc-agent up
gc-agent status sim-gc            # exit 1 while no runner holds the lock
gc-agent logs sim-gc runner -f
gc-agent compose sim-gc ps
gc-agent down sim-gc
```

Nothing needs starting by hand after a reboot: every service has a restart
rule.

**`up` is refused while a plan runs** in the setup: recreating the runner's
container aborts the run (the gas is closed safely, but the run is lost).
It asks again after the build, which takes minutes. Restarting the
`gateway` is safe at any time; stopping the runner aborts its run with the
gas closed, within its 60 s grace period.

**The kill switch** is on the page (the emergency stop) and on the host,
the second, independent way:

```bash
gc-agent kill sim-gc --engage        # the runner sees KILL at once and sets the safe values
gc-agent kill sim-gc --clear         # after checking the setup
gc-agent kill all --engage           # every setup
```

### `doctor`

```bash
gc-agent doctor sim-gc               # --notify also sends the notifier a test message
```

One line per link, green or red, in plain words: the files load, the safe
values are inside their limits, every secret is yours only, each model
answers, Tiled's key job passed (its own Tiled) or the writer key writes
beneath the node (an external one), and from inside the gateway's
container the GC server and its method list, each gas device, Tiled with
the read-only key. Exit 1 if any is red; it blocks nothing.

## The chat

```bash
gc-agent chat sim-gc                 # --by <name>: who answers questions (default: you)
```

The agent's container runs `pi-bridge`, which holds pi in RPC mode
(ADR-0020) for the setup's active campaign. The page and any number of
terminal chats show the same conversation at once, and a question is
answered from any of them. `/compact [instructions]`, Ctrl+T (thinking),
Ctrl+O (tool output); `/quit` leaves pi running.

## The web interface

One page for every started setup, in its own project, `gc-agent-lab`:
`gc-agent-web` and Caddy in front of it. `up` writes its compose file
(`data/lab/compose.yaml`) from the setups that have been started, and
`down` lets the page go of a setup before stopping it.

**Reaching it** from your PC, through an SSH tunnel to Caddy's socket: one
entry in the PC's `~/.ssh/config`,

```
Host gc-agent
    HostName <this PC>
    LocalForward 8420 /srv/gc-agent/web/web.sock
    ExitOnForwardFailure yes
```

then `ssh -N gc-agent` and `http://localhost:8420`. Whoever has the tunnel
open is `page.user`. Nothing else reaches the page: no port is published,
and Caddy has no network.

**A campaign starts on the page:** "+ New campaign" on a setup, its name,
then the chat. The page makes it the setup's active campaign, and the
bridge starts pi on it. Until then a setup has no active campaign and no pi
runs (`gc-agent compose sim-gc exec agent pi-bridge ping` says
`no_campaign`).

**After a crash** of `gc-agent-web` the page shows "reconnecting" and comes
back by itself, with every open question; the agent and the plan go on.
`docker kill` doesn't count as a crash: Docker treats it as a stop by hand,
and `restart: unless-stopped` leaves the container stopped.

**Removing a setup:**

```bash
gc-agent down <setup>                          # the page lets it go first
gc-agent compose <setup> down -v               # its volumes too
git -C /srv/gc-agent/settings rm -r setups/<setup> && git -C /srv/gc-agent/settings commit -m "Without <setup>"
```

Its data folder stays until you move or delete it.

## A setup's own Tiled and its keys

The `tiled` service is the setup's own Tiled, multi-user, on its network
only, its storage in `data/<setup>/tiled/`.

- At its first start, `tiled/start.sh` writes the server's own secrets into
  `tiled/server.env` (a secret key, the admin password; `0600`) and never
  rewrites them. Nobody needs the admin password day to day.
- At every `up`, the one-shot `tiled-keys` (`tiled/make_keys.py`) makes the
  two keys if their files don't exist (`bluesky-writer`: read, create,
  write, never delete; `agent-ro`: read only; one year each) and checks
  them; on an empty Tiled it leaves one empty container, `_key_check`. It
  prints no key. The gateway, the runner and `tiled-ro` start only after it
  has ended well.
- **When the key job refuses** (an expired or revoked key, a Tiled storage
  folder that was replaced), its log says so and gives the line to type:

  ```bash
  gc-agent logs sim-gc tiled-keys
  rm /srv/gc-agent/secrets/tiled/sim-gc/writer/key /srv/gc-agent/secrets/tiled/sim-gc/ro/key
  gc-agent up sim-gc
  ```

  It never makes a key again by itself.

`tiled/check_keys.py` checks the keys by hand while Tiled runs:

```bash
gc-agent compose sim-gc run --rm --no-deps tiled-keys \
  python /opt/gc-agent/deployment/tiled/check_keys.py http://tiled:8000 \
  --writer /run/keys/writer/key --ro /run/keys/ro/key       # 3/3
```

The terminal dashboard (`gc-dash`) on the host can't reach a setup's own
Tiled, which has no host port.

## A fresh start

Before a blind campaign, every earlier measurement, method and lesson out
of the agent's reach (design choice 10). For one setup, with its own Tiled:

```bash
gc-agent fresh-start sim-gc pub-1            # --keep <file>: the hints to keep, one per line
```

It refuses, changing nothing: an external Tiled, no `gc.templates:`, the
kill switch engaged, a dev build, uncommitted settings, a running plan, a
name already archived. Then it lists the hints (`scratch/hints/`, with
their index lines; one that names an earlier campaign is marked) and asks
keep or drop for each, and you type the setup's name. Then:

1. the setup stops;
2. `data/<setup>/` moves to `archive/<setup>/<date>-<name>/` (a rename:
   nothing is deleted), and the old Tiled keys with it, into its
   `tiled/keys/`: they fit only the archived Tiled;
3. the kept hints and their index lines are copied into the new
   `scratch/hints/` (`proposed/` never);
4. the setup starts: an empty Tiled, new keys, a new audit chain;
5. the GC server moves every method but the templates into a subfolder,
   `_archive_<date>-<name>`, which its method list doesn't show (asked from
   the gateway's container; a GC server without the route: by hand);
6. the check, in the new `ABOUT.json`: the method list shows only the
   templates, Tiled has nothing but the empty `_key_check`, no earlier
   campaign's name in what the agent can read.

**The acceptance checks come last:** they need pi, which starts with the
first campaign. Their line says "not yet" and counts as red until, once the
first campaign has started on the page, you type

```bash
gc-agent acceptance sim-gc                   # 15/15, and ABOUT.json's check green
```

A failed line is loud, not blocking: printed red, in `ABOUT.json`, in
`gc-agent status`. The archived folder is never mounted into the agent.

## A backup

```bash
gc-agent backup sim-gc                       # --with-secrets adds secrets/; --to /media/usb copies both files
```

Refused while a plan runs. A running setup is stopped (the gateway, the
runner and the agent all write its data folder), packed, and started again
from the same project, so it comes back on the same code and settings and
pi on the same chat; it is started again even if packing fails.
`backups/<setup>-<date>-<time>.tar.zst` holds `data/<setup>/`, a git bundle
of the settings (uncommitted ones are named in its `BACKUP.json`, not
packed) and, with `--with-secrets`, `secrets/`; `.sha256` beside it
(`sha256sum --check`). Both are yours only: they hold Tiled's server
secrets and the campaigns. `--to` checks the copy's checksum there.

## A campaign's export

```bash
gc-agent export liquid-gc 2026-12-01-alcohols   # --to <folder> writes the zip there
```

One campaign in one zip, `exports/<setup>/<campaign>.zip`, to work with on
another computer and to publish with a paper: `data.h5` (the
runs, traces and the agent's final tables, read from Tiled in the gateway
with the read-only key), the campaign folder without its cache, the agent's
sessions and this campaign's lines of the logs, `steps.csv` (one row per
message, with its billed cost), the record, the settings in effect and
`SHA256SUMS`. The zip's `README.md` says how to read `data.h5` and run the
agent's scripts on it (`LAB_AGENT_GATE_DATA`). The setup must be up, and
on code that has `export-here`; refused while a run of the campaign goes on.
More than 2 GB to pack is refused, naming the biggest files, until asked
again with `--large`. It doesn't stop anything. Links in the agent's
folders are left out, never followed.

The web interface's Export tab makes the same zip, kept in the setup's
`state/exports/<campaign>.zip` (and so in its backup); anyone who may read
the page may make one.

There is no `restore` command yet: unpack into an empty folder, look, and
move `data/<setup>/` back with the setup down.

## The acceptance checks and the end-to-end run

```bash
deployment/acceptance.sh sim-gc       # the sandbox checks, in the agent's container (gc-agent acceptance records them)
deployment/e2e.sh sim-gc              # one pi turn through llm-proxy, on models.toml's test model
E2E_MODEL=<name> deployment/e2e.sh sim-gc
```

Every acceptance check must pass before an agent is allowed near hardware,
and again after any change to the sandbox (docs/agent/safety.md §10). They
need pi running: a campaign on the setup.

## Our ChemStation server: the GC PC's shares

With `gc_server: chemstation`, our GC server (`gc-automation`) is a service
of the setup's project, `gc-server`, reached as `http://gc-server:8000`
(`devices/gc.yaml`'s `base_url`; the loader refuses another). It reaches the
GC PC's three folders through **SMB mounts on this PC, set up by hand**: a
lab step, since every GC PC differs (ADR-0011). On this PC they are
`/etc/fstab`'s lines, one per share, with a root-only credential file:

```
//<GC PC>/GC_comm     /mnt/bran-gc/comm     cifs  credentials=/etc/bran-gc.cred,vers=3.1.1,cache=none,uid=<you>,gid=<you>,_netdev,nofail,x-systemd.automount  0 0
```

(`vers=2.1` for a Windows 7 PC; the shares and the account:
`packages/gc-automation/NEW_GC.md`). The server's container binds each folder and **refuses to
start unless each is an SMB mount**: a share that didn't mount is an empty
local folder, where ChemStation would never see a command. `gc-agent doctor
<setup>` shows a red line per folder that isn't mounted; mount it (`sudo
mount <folder>`) and the restart rule starts the server. The mounts stay on
the host so the methods can be backed up from it (`rsync -a
/mnt/bran-gc/methods/ <backup>/`).

### The share account on the GC PC

The shares belong to one local account on the GC PC, `gcshare`.
**Its password must never expire**: Windows' default is 42 days, and when it
runs out every share stops at once.

Creating it, in a command prompt run as administrator (Windows 7 and later;
`*` asks for the password without showing it):

```
net user gcshare * /add
wmic useraccount where name="gcshare" set PasswordExpires=false
```

**The symptom of an expired password**: on this PC, `ls /mnt/<gc>/methods`
says `Key has expired` (Linux's name for Windows' `STATUS_PASSWORD_EXPIRED`),
the same for the three shares; our GC server answers 503, "a GC PC folder
can't be read or written", and the agent can neither read nor create a method
nor start a run.

**Changing the password**:

1. On the GC PC, as administrator: `net user gcshare *`, then the
   `wmic` line above (or Computer Management, Local Users and Groups, the
   account's Properties: "Password never expires" ticked, "User must change
   password at next logon" not).
2. On this PC, in your own terminal (never in an agent's chat): the
   `password=` line of the setup's credential file, `sudo nano
   /etc/<gc>.cred`, which stays `chmod 600`, root's.
3. The shares mounted again; systemd's automount mounts each at its next
   access: `sudo umount /mnt/<gc>/comm /mnt/<gc>/data /mnt/<gc>/methods`,
   then `ls /mnt/<gc>/methods` and `gc-agent doctor <setup>`. The server's
   container sees the new mounts (`rslave`); if it doesn't, restart `gc-server`.
