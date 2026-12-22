# Try GC-agent on the simulator

To try GC-agent without hardware, it includes a simulator of an on-line GC,
fitted to 228 injections on the real instrument from the associated
publication. The simulated GC is an Agilent 7890 with a PLOT Q and a molecular
sieve (molsieve) column behind a switching valve, a TCD and an FID, with
hydrogen as the carrier gas. Its sample is a calibration gas with 11 targets:
Ar, N₂, CO, CO₂ and seven C1 to C4 hydrocarbons. Each run comes back within
seconds instead of taking 15 minutes. More in [The
simulator](../concepts/simulator.md).

This page takes you from nothing to a running GC-agent with its web interface
open in your browser and a first campaign under way. You need a Linux PC
(or Windows with [WSL](wsl.md)) with Docker, and an
[OpenRouter](https://openrouter.ai) API key for the language model.

!!! info "What you get"
    One **setup** (one instrument with its devices and settings) called
    `sim-gc`. Only the GC is simulated: around it runs everything a real
    setup has, the agent in its sandbox, the safety gateway, the runner,
    the setup's own Tiled database, and the web interface.

## What you need

| | What | Check it |
|---|---|---|
| **A Linux PC**, or Windows with WSL 2 | 64-bit Linux. Tested on Debian 13 on x86-64; other distributions and ARM are untested. On Windows: [Windows (WSL)](wsl.md) | `uname -m` |
| **Your account has uid 1000** | GC-agent's services run as uid 1000, and read files your account owns. On most installs the first account has uid 1000 | `id -u` prints `1000` |
| **Docker Engine 28.0 or later**, with the Compose and Buildx plugins | Use Docker's own packages ([docs.docker.com/engine/install](https://docs.docker.com/engine/install/)); a distribution's own Docker package may be too old | `sudo docker version` and `sudo docker compose version` |
| **sudo** | Once, to make GC-agent's folder `/srv/gc-agent`, and for Docker unless you are in the `docker` group | |
| **git**, with your name and email set | GC-agent keeps its settings in git and commits as you | `git config user.name` and `git config user.email` print something |
| **[uv](https://docs.astral.sh/uv/)** | Runs the `gc-agent` command; it fetches Python 3.13 by itself | `uv --version` |
| **Internet** | To build the images (Docker Hub, `ghcr.io`, the Python and npm package indexes) and to reach OpenRouter | |
| **An OpenRouter API key** | With some credit on the account. Make one at [openrouter.ai](https://openrouter.ai) | |
| **A browser** | On the same PC | |

On Debian or Ubuntu, the missing pieces besides Docker:

```bash
sudo apt install git
curl -LsSf https://astral.sh/uv/install.sh | sh      # uv, into ~/.local/bin
git config --global user.name "Your Name"            # if git doesn't know you yet
git config --global user.email "you@example.org"
```

## 1. Get the code and the `gc-agent` command

```bash
git clone https://github.com/MyonicS/gc-agent.git ~/gc-agent
cd ~/gc-agent
mkdir -p ~/.local/bin
ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent
gc-agent --help
```

`gc-agent` is the one command for everything you do on the **lab PC**, as
these pages call the computer GC-agent runs on: here, your own. The link
runs it from this checkout, as you. The first `gc-agent --help` takes a
minute or two: uv downloads Python 3.13 and GC-agent's packages into the
checkout. After that it answers at once.

!!! tip "`gc-agent: command not found`?"
    `~/.local/bin` isn't on this terminal's `PATH` yet. The uv installer
    adds it for every new terminal; in this one, type
    `source $HOME/.local/bin/env`, or open a new terminal.

## 2. Make the lab folder

The **lab folder**, `/srv/gc-agent`, holds everything specific to your lab:
the settings, the API keys, and every campaign's data. It belongs to your
account.

```bash
sudo install -d -o "$USER" /srv/gc-agent     # the only sudo GC-agent needs for itself
gc-agent init --local-page
```

`gc-agent init` writes the settings into `/srv/gc-agent/settings/`, a git
repository with one commit:

| File | What it is |
|---|---|
| `lab.yaml` | the page's address and its user, the notifier, the message rates. `--local-page` sets `page.local_port: 8420`: the page is served on this PC's `127.0.0.1:8420`, for a browser on the same PC |
| `models.toml` | the language models the agent may use, through OpenRouter: GLM-5.4 (what a new campaign starts on), Opus 5.5 (what the paper's campaigns ran on) and GLM-5.3-flash (cheap, for technical checks) |
| `setups/sim-gc/` | the simulated setup, ready to run |

The other folders (`secrets/`, `data/`, `archive/`, `backups/`, `web/`,
`web-app/`) start empty, but for one empty file, `secrets/mattermost_bot_token`
(no notifier). [The lab folder](../reference/lab-folder.md) describes them
all.

## 3. Give it your OpenRouter key

GC-agent talks to models through a **model proxy** that holds the keys and
knows the models only by the short names in `models.toml`. The file `init`
wrote already points at OpenRouter; only the key is missing. It is typed
without being shown, and written to `/srv/gc-agent/secrets/llm/openrouter`,
readable by you only. It never enters the agent's container.

```bash
gc-agent secret set llm/openrouter        # paste the key, then Enter
gc-agent check-models                     # asks OpenRouter whether it serves the models
```

`check-models` prints one line per model, `ok` when OpenRouter serves it.
It also warns that OpenRouter reports a longer context than the file's
`context = 200000`: that is on purpose (a shorter context keeps each call
cheaper). It costs nothing: it only reads OpenRouter's model list.

The file, `/srv/gc-agent/settings/models.toml`, in short:

```toml
start = "glm"               # the model a new campaign starts on
test = "glm-flash"          # the model for technical checks

[roles]                     # the model of each kind of subagent
analyst = "glm"
reviewer = "glm"

[backends.openrouter]       # its key: gc-agent secret set llm/openrouter
url = "https://openrouter.ai/api/v1"

[models.glm]
backend = "openrouter"
id = "z-ai/glm-5.4"         # OpenRouter's id of the model
context = 200000            # tokens of context pi may use
images = true               # the agent looks at its own plots
thinking = "high"           # reasoning effort
label = "GLM-5.4"           # how the page names it

[models.opus]               # the paper's model
backend = "openrouter"
id = "anthropic/claude-opus-5.5"
context = 200000
images = true
thinking = "high"
cache = "5m"                # prompt caching, for a Claude model: cheaper long chats
label = "Opus 5.5"

[models.glm-flash]
backend = "openrouter"
id = "z-ai/glm-5.3-flash"
context = 200000
images = true
label = "GLM-5.3-flash"
```

A new campaign starts on GLM-5.4, a model with open weights. For the
paper's model, pick Opus 5.5 on the new-campaign page, or set `start` and
the roles to `opus`. No full campaign has been run on GLM-5.4 yet
([Which model?](models.md#which-model)).

Any other model on OpenRouter works the same way: change `id`, commit
(`git -C /srv/gc-agent/settings commit -am "..."`), `gc-agent up` again.
[Choosing a model](models.md) explains every key, and how to use a vendor's
API or a self-hosted model instead of OpenRouter.

## 4. Start it

```bash
gc-agent up sim-gc
```

`up` checks every settings file, builds the images it doesn't have yet,
and starts the setup and the web interface. **The first time takes a while**:
it downloads base images and packages and builds two images (`gc-agent`
and `gc-sim`). Docker's output scrolls past. If you are not in the `docker`
group, `sudo` asks for your password. Later `up`s reuse the images and take
seconds.

It ends with where the page is:

```text
the web interface: sim-gc
open http://localhost:8420 in a browser on this PC
```

Then check every link:

```bash
gc-agent doctor sim-gc
```

One line per link, `ok` in green or `RED`: the files load, your secrets are
private, OpenRouter serves the models, Tiled made its keys, and from inside the
setup the simulated GC answers with its method list and Tiled reads. If a
line is red right after `up`, wait a minute (Tiled and its key job start
first) and run it again. `doctor` changes nothing.

## 5. Open the web interface

Open [http://localhost:8420](http://localhost:8420) in a browser on the
same PC (on Windows with WSL: in Windows' own browser, see
[Windows (WSL)](wsl.md)).

!!! warning "Anyone on this PC is you"
    The page knows one user for now: `page.user` in `lab.yaml`
    (`operator`), with every right, and it has no login. With
    `local_port`, every account on this PC that can open
    `127.0.0.1:8420` acts as that user. That's fine on your own laptop. On
    a PC others share, or a lab server, leave `local_port` out and use the
    SSH tunnel below.

!!! note "Open it as `http://localhost:8420`, exactly"
    The page checks that it is opened at the address in `lab.yaml`
    (`page.url`) and refuses any other with `wrong host`. `up` refuses a
    `page.url` that doesn't match `local_port`. To use another port, set
    both, commit, and `gc-agent up sim-gc`.

??? note "On a lab server: the SSH tunnel instead of a port"
    Without `page.local_port` (plain `gc-agent init`), the page has no
    network port at all. It listens only on a file, the socket
    `/srv/gc-agent/web/web.sock`, which only the lab folder's owner can
    open, and your browser reaches it through an SSH tunnel from your own
    computer. This is the way for a PC in the lab that runs a real GC:
    nobody reaches the page without an SSH login as that account.

    On **your own computer**, add an entry to `~/.ssh/config`:

    ```text
    Host gc-agent
        HostName 192.0.2.10               # the lab PC's name or address
        User operator                     # your account on the lab PC: the lab folder's owner
        LocalForward 8420 /srv/gc-agent/web/web.sock
        ExitOnForwardFailure yes
    ```

    then open the tunnel, leave it running, and open
    [http://localhost:8420](http://localhost:8420):

    ```bash
    ssh -N gc-agent
    ```

    Ctrl+C closes the tunnel, not GC-agent. The one-line version:
    `ssh -N -L 8420:/srv/gc-agent/web/web.sock operator@192.0.2.10`.
    [Install on the lab PC](../lab/install.md) has the details.

The page opens on **Home**: `sim-gc` in the sidebar, idle, with no
campaign yet.

## 6. Start a first campaign

1. In the sidebar, under **sim-gc**, click **+ New campaign**.
2. Give it a name, for example `C3 and C4 on Plot-Q`, and click **Create
   the campaign**. Its chat opens.
3. Paste a problem into the message box and send it. A small one to start
   with:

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

The agent reads its instructions and the GC's description, asks what is
missing, writes a specification (`spec.md`, in the side panel), and asks
you to approve it with a card in the chat. Nothing runs before you click
an approving answer. Then it explores, asks you to check its peak
assignment, models, tests and reports.
[Your first campaign](first-campaign.md) walks through all of it, with
more example problems.

!!! note "Simulated runs are instant, but on the GC's clock"
    A simulated run comes back within seconds. The simulator stamps each
    injection on its own clock, which moves on by the run and the cool-down
    after it, as the real GC's would. The agent budgets in this
    **instrument time**, so a campaign on the simulator says how long it
    would have taken on the instrument.

## What it costs, and how long it takes

The model's work costs money, and on the simulator the model does the same
work as on a real GC: only the waiting for runs disappears.

- **The paper's two full campaigns** on real instruments cost $64 and
  $125 in model calls (Opus 5.5, high effort, through OpenRouter). A
  small trial like the one above costs a fraction of that, but a
  campaign that grows can reach those sums on the simulator too.
- **The page shows the cost** of the active campaign on the setup page,
  under "Active campaign:" (for example "Model cost: $3.42"): what
  OpenRouter billed, subagents included.
- **Set a credit limit on the key** in your OpenRouter account, so a
  campaign can't spend more than you intend.
- **Time:** the run itself is seconds; the agent's turns take the time.
  Planning, writing analysis code and fitting a model take minutes per
  step, and the agent waits for you at each approval.

To stop the agent mid-turn, use the round button in the message box (a
square while the agent works). To end a campaign, tell it so in the chat.

## Stop, start, update

```bash
gc-agent down                 # stops the setup and the page; keeps every campaign and its data
gc-agent up sim-gc            # starts them again, as they were
gc-agent status sim-gc        # what runs, and on which code and settings
gc-agent logs sim-gc agent -f     # a service's log (gateway, runner, agent, llm-proxy, gc-sim, tiled)
```

After a reboot nothing needs starting: every service restarts by itself,
unless you stopped it with `gc-agent down`. `up` is refused while a plan
runs, since it would abort the run.

The images are built from the checkout's last commit. To update, `git pull`
in `~/gc-agent`, then `gc-agent up sim-gc`, which builds the new images.

??? warning "Remove everything"
    This deletes every campaign, its data and your settings.

    ```bash
    gc-agent down                          # the page and every setup
    gc-agent compose sim-gc down -v        # the setup's Docker volume too
    sudo rm -rf /srv/gc-agent              # the lab folder: settings, keys, data
    rm ~/.local/bin/gc-agent
    sudo docker image ls                   # then sudo docker image rm the gc-agent and gc-sim images
    ```

## Troubleshooting

| What you see | Why | What to do |
|---|---|---|
| `gc-agent init`: `/srv/gc-agent can't be made by ...` or `isn't writable` | the folder doesn't exist or isn't yours | `sudo install -d -o "$USER" /srv/gc-agent`, or `sudo chown "$USER" /srv/gc-agent` |
| `gc-agent init`: `git doesn't know who commits the settings` | git has no name and email; `init` wrote nothing | `git config --global user.name ...` and `user.email ...`, then `gc-agent init --local-page` again |
| `gc-agent secret set`: `no secret 'llm/<name>' in this lab folder` | `models.toml` has no `[backends.<name>]` | the name after `llm/` is the backend's: `openrouter` in the file `init` writes |
| `up`: `settings not committed: models.toml` | you edited a setting and didn't commit | `git -C /srv/gc-agent/settings commit -am "..."` |
| `up`: `backends.openrouter: no key file ...` | the key isn't set | `gc-agent secret set llm/openrouter` |
| `up`: `unknown key ...` or `... must be ...` in `models.toml` | a typo; the loader names the entry | fix it, commit, `up` again |
| `check-models` or `doctor`: `HTTP 401` | OpenRouter refuses the key | set it again with `gc-agent secret set llm/openrouter`; if the setup is running, then `gc-agent compose sim-gc restart llm-proxy` (the proxy reads the key at its start) |
| `check-models`: `not served` | OpenRouter has no model with that `id` | look the id up on OpenRouter's model page; fix, commit, `up` |
| the build fails on `RUN --mount` | Docker builds without BuildKit | install Docker's `docker-buildx-plugin` |
| `doctor`: red lines right after `up` | the services are still starting | wait a minute, `doctor` again; else `gc-agent logs sim-gc <service>` |
| the browser says `{"error": "wrong host"}` | the page was opened at another address than `page.url` | open exactly `http://localhost:8420` |
| the browser can't connect to `localhost:8420` | the page isn't up, or `lab.yaml` has no `local_port` (plain `init`) | `gc-agent status sim-gc`; add `local_port: 8420` under `page:`, commit, `gc-agent up sim-gc` |
| `up`: `port is already allocated` or `address already in use` | something else uses port 8420 on this PC | pick another port: `page.local_port` and `page.url` both, commit, `up` |
| (tunnel) `ssh` prints `open failed` when the browser connects | the page isn't up, or you logged in as an account that doesn't own `/srv/gc-agent` | `gc-agent up sim-gc`; SSH in as the lab folder's owner |
| "+ New campaign": "The setup is not quiet ... or there is no connection" | the agent's container isn't answering | `gc-agent status sim-gc`, `gc-agent logs sim-gc agent` |
| the chat says "The model can't be reached" | OpenRouter fails: no credit, a wrong key, an outage | check your OpenRouter account and `gc-agent check-models` |

## Next

- [Your first campaign](first-campaign.md): the page, the agent's steps,
  questions and stops, the report and the export.
- [Choosing a model](models.md): every key of `models.toml`, cheaper and
  self-hosted models, costs.
- [The system](../concepts/overview.md) and
  [the safety model](../concepts/safety.md): how it works and why.
- [Set up in your lab](../lab/index.md): connect a real GC.
