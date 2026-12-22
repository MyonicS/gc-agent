# The setup's containers

What runs in which container, and how the fence between them holds. The
decisions: ADR-0019 (the containers), ADR-0020 (the bridge), ADR-0021 (the
page), ADR-0023 (the settings each container reads). How to run it:
`deployment/README.md` in the repository.

Each setup is one compose project, `gc-agent-<setup>`: two setups share no
container, network, folder or socket. The project is
`deployment/compose.yaml` plus the compose file of the setup's GC server,
which belongs to that server's package (the simulated GC's is
`packages/gc-sim/compose.yaml`).

**The settings each container reads** (ADR-0023): never the
files people edit in `settings/`, only the copy `gc-agent up` saved and put
into effect.
- The gateway, the runner, the watchdog and gc-sim bind
  `data/<setup>/settings/` read only and read `current` through
  `GC_AGENT_SETTINGS`, each once at its start.
- The agent's container binds only its copy's setup folder, by name, at
  `/setups/<setup>` (`GC_AGENT_SETUP_COPY`): never `lab.yaml`,
  `models.toml` or another setup's files.
- The web interface binds `settings/` read only (its `.git` covered by an empty
  tmpfs) to show the files as they are, and each setup's copies to compare.
- A new copy at `up` stops the gateway and the runner, swaps `current`,
  starts them again and recreates the agent's container (pi starts again
  on the same chat); the other services go on.

## The picture

```mermaid
flowchart LR
    operator(["the operator's terminal"])
    page(["the web interface<br/>(project gc-agent-lab)"])

    subgraph sandbox["The sandbox: agent_net, no route out"]
        agent["<b>agent</b><br/>pi-bridge (root)<br/>runs pi as uid 1000<br/>no secrets"]
    end

    subgraph proxies["On both networks"]
        llm["<b>llm-proxy</b><br/>holds the LLM keys"]
        ro["<b>tiled-ro</b><br/>reads only"]
    end

    subgraph trusted["The trusted zone: lab_net"]
        gateway["<b>gateway</b><br/>the API"]
        runner["<b>runner</b><br/>runs each plan"]
        tiled[("<b>tiled</b><br/>the setup's own")]
        gcsim["<b>gc-sim</b><br/>the simulated GC"]
        watchdog["<b>watchdog</b>"]
    end

    model(["model endpoints"])
    mm(["Mattermost"])

    operator -- "pi-bridge chat" --> agent
    page -- "bridge.sock (group 1100),<br/>the active campaign" --> agent
    page -- "KILL, plan stop" --> runner
    page -- "read-only key" --> tiled
    agent -- "lab-agent-gate" --> gateway
    agent --> llm --> model
    agent --> ro --> tiled
    gateway -- "plan.json" --> runner
    runner --> gcsim
    runner --> tiled
    gateway & runner & watchdog --> mm
```

How each arrow is made:
- **the operator → agent:** `gc-agent chat <setup>` (`pi-bridge chat` in the agent's container),
  through the bridge's socket folder (`bridge_sock`, `0750 root:1100`),
  which the agent can't open.
- **the web interface → agent:** `gc-agent-web` mounts each setup's
  `bridge_sock` and has the group 1100 (`bridge-clients`), which pi never
  has. It writes the active campaign (`state/active/campaign.json`),
  which the bridge reads, mounted read-only. **page → runner:** files in
  the state folder (`KILL`, `stop_requested` in `plan.json`), never
  through the gateway; it reads `plan.json` and `gas.json` back. **page → tiled:** the read-only
  key, on the setup's `lab_net`. How the page is reached: ADR-0021,
  `deployment/README.md`.
- **agent → gateway:** the agent socket, in a folder of the state directory
  bound read-only into the agent.
- **gateway → runner:** files in the setup's state folder (`plan.json`,
  `plan_request.json`, `KILL`, `runner.lock`). The runner starts each run
  as its child; the run drives the GC and writes to Tiled with the writer
  key. The gateway also reads both (methods, inspect).
- **tiled:** `tiled-keys`, a one-shot job, makes and checks its keys at the
  first start.

No service publishes a port and none reaches the host. Inside the project
the setup's Tiled is `http://tiled:8000` and its GC server
`http://gc-sim:8031`.

## The services

| Service | What it is | Image | Networks |
|---|---|---|---|
| `tiled` | the setup's own Tiled, multi-user; `start.sh` makes its secrets at the first start | `ghcr.io/bluesky/tiled`, 0.2.14 by digest | `lab_net` |
| `tiled-keys` | one shot per `up`: makes the writer and read-only keys once, checks that each does its job and no more | `gc-agent` | `lab_net` |
| `gateway` | `gc-agent serve <setup>`: the API on the agent socket; holds no run, so it can be restarted at any time | `gc-agent` | `lab_net` |
| `runner` | `gc-agent runner <setup>`: starts each plan as a process of its own and watches it (ADR-0018) | `gc-agent` | `lab_net` |
| `watchdog` | `gc-agent watchdog <setup>` every five minutes | `gc-agent` | `lab_net` |
| `llm-proxy` | the agent's only route to the models; adds the keys | `gc-agent` | both |
| `tiled-ro` | the agent's read-only way into Tiled; adds the read-only key | `gc-agent` | both |
| `agent` | `pi-bridge serve` as root (ADR-0020): pi in RPC mode, and pi and its commands as uid 1000 | `gc-agent` | `agent_net` |
| `gc-sim` | the simulated GC behind the GC server's API (ADR-0015) | `gc-sim` | `lab_net` |

**The start order** comes from health checks. Tiled first; `tiled-keys`
once it answers; `gateway`, `runner` and `tiled-ro` once the keys are made
and checked; the `agent` once `llm-proxy` and `tiled-ro` are healthy.
Nothing waits for the GC server: a GC server that is down is a refusal the
API answers, not a reason for the API to be down.

| Service | Health check |
|---|---|
| `tiled` | `GET /api/v1/` answers (200 or 401), in Python: the image may have no curl |
| `gateway` | `lab-agent-gate health` on the agent socket |
| `runner` | `gc-agent status <setup>`: 0 while it holds `runner.lock` |
| `llm-proxy` | `GET /health` |
| `tiled-ro` | `GET /api/v1/` through it |
| `agent` | `pi-bridge ping`: the bridge answers and pi is running |
| `gc-sim` | `GET /health` |

## How a request travels

1. pi runs `lab-agent-gate plan run injections <config>` in the agent's
   container. The CLI talks to the agent socket, in a folder of the state
   directory that is bound read-only into the agent.
2. The `gateway` checks the request (the kill switch, the config, the plan,
   its checks, the one-run lock), writes `plan_request.json` and sets
   `plan.json` to `requested`. No runner holding `runner.lock`: 503
   `runner_not_running` at once.
3. The `runner` sees the request and starts the run as its child, in its
   own container, with the writer key. The run builds the devices, checks
   the GC's methods against `http://gc-sim:8031`, and writes `running` into
   `plan.json`; the gateway then answers "started".
4. Each injection's raw traces and events go to `http://tiled:8000` with
   the writer key. The run's log and sidecar go into the exchange folder,
   which the agent reads, read-only.
5. The agent reads the traces through `tiled-ro`, which forwards only GET
   and HEAD and adds the read-only key.

## The agent's box: pi behind the bridge

`pi-bridge serve` is the agent container's main process, as root with
`SETUID` and `SETGID` only (`packages/pi-bridge`, ADR-0020).

- **The active campaign:** the bridge reads which campaign pi runs for
  from `/run/gc-agent-active/campaign.json`, the state folder's `active/`
  bound read-only (a folder, not the file, so the page's rename is seen).
  Only the page writes it. With no active campaign no pi runs, and a
  client may only ask how things are or switch. `switch_campaign` reads
  it again and starts pi on the new campaign, only when the setup is quiet
  (no open question, pi between turns); before pi starts, every process of
  the agent's user is killed, as the agent.
- **Each start of pi:** as the agent, `prepare_pi.sh` rebuilds pi's config
  and instructions from the image, and `lab-agent-gate setup-docs` names
  the setup's strategies. Then pi starts as the agent, in `/scratch`, in
  RPC mode, on the campaign's most recent session (`-c`), in its own
  process group, with its input and output on a socketpair the bridge
  holds, and with only the agent's own groups (`setpriv --init-groups`).
- **Its clients** connect to `/run/pi-bridge/bridge.sock`, in a folder the
  bridge makes `0750 root:1100` on the named volume `bridge_sock`, mounted
  into this container and the web interface's. 1100 is the group
  `bridge-clients`; this container has it (`group_add`) only so that the
  bridge, root without `CAP_CHOWN`, can give the folder and socket that
  group. A client may send only an allowlist of pi's commands; `bash` and
  the rest are refused (`packages/pi-bridge/protocol.md`).
- **pi exits:** the bridge kills what pi left in its process group (its
  subagents), as the agent (root here has no `CAP_KILL`), and starts pi
  again on the same session after 2 s, 10 s, 30 s, then every 2 min, never
  giving up. The container is not restarted. The agent's shell commands
  are not in that group (pi's bash tool starts each in a group of its own),
  so one left running, such as a script in the background, runs on, as the
  agent, in the sandbox.
- **`docker stop`:** the bridge closes pi's input (pi's orderly shutdown)
  and kills pi's group after 10 s; the `stop_grace_period` is 20 s.
- **The chat** (`pi-bridge chat`, run by `gc-agent chat <setup>`)
  is root in this container: it starts in `/` with `HOME` on a new empty
  folder and only the terminal's variables, and strips every escape
  sequence from pi's text before drawing it.

## How a question travels

```mermaid
sequenceDiagram
    participant pi as pi (the agent)
    participant gw as gateway
    participant b as pi-bridge
    participant c as every open chat

    pi->>gw: the question
    Note right of gw: sent on to Mattermost
    pi->>b: the question, as a card
    b->>c: the card, with its clock
    Note over b,c: a chat opened later gets the card too

    c->>b: a first key in the card
    b->>pi: hold
    pi->>b: the card again, without a clock
    b->>c: the clock stops

    c->>b: an answer, with who gave it
    Note over b,c: the first answer wins
    b->>pi: the answer
    b->>c: the card closes
    Note left of pi: the model reads<br/>"The operator (Anna) chose: 2. ..."
```

In pi's records: the card is `ask_operator`'s tool call
(`tool_execution_start`) with its `select` dialog
(`extension_ui_request`); an answer is an `extension_ui_response`; "the
card closes" is the bridge's `dialog_closed`
(`packages/pi-bridge/protocol.md`). A timed question with no answer ends on
the extension's own clock, and an abort ends it too; either way pi ends the
tool call, and the bridge closes the card in every chat.

## The fence

What holds it, each tested on the rendered compose config
(`packages/lab-agent-gate/tests/test_compose.py`) or from inside the agent's
container (`deployment/acceptance.sh`, safety doc §10):

- **The agent's network** is `internal` with gateway mode `isolated`: no
  route out and no address of the host. IPv6 is off in its container.
- **Only `llm-proxy` and `tiled-ro`** are on both networks. The gateway,
  the runner, the watchdog, Tiled, the key job and the GC server are never
  on `agent_net`.
- **No `ports:`, no `extra_hosts:`** anywhere in the project.
- **Each secret is bound only where it is used:**

  | Secret | Bound into |
  |---|---|
  | `secrets/llm/` | `llm-proxy` |
  | `secrets/tiled/<setup>/ro/` (read-only key) | `tiled-ro`, `gateway`, `tiled-keys` |
  | `secrets/tiled/<setup>/writer/` (writer key) | `runner`, `tiled-keys` |
  | `secrets/mattermost_bot_token` | `gateway`, `runner`, `watchdog` |
  | `<setup>/tiled/server.env` (Tiled's admin password, secret key) | `tiled`, `tiled-keys` |

  The gateway's, the runner's and the watchdog's secrets folder is an empty
  `tmpfs` with only their files bound into it, so `read_secret` finds what
  it may see and nothing else.
- **The agent sees** its scratch folder (read-write), the agent socket's
  folder and the exchange folder (read-only), and nothing else of the state
  folder. Scratch is read-only everywhere else.
- **Every service** has a read-only root filesystem, `/tmp` as a `tmpfs`,
  `cap_drop: [ALL]`, `no-new-privileges`, runs as uid 1000 and restarts
  `unless-stopped`. Two named exceptions: `tiled-keys` is one shot
  (`restart: "no"`); `agent` runs as root with `SETUID` and `SETGID`, for
  `pi-bridge` to start pi and its preparation as uid 1000.
- **The agent can't reach the bridge or pi's input**: the bridge's socket
  folder is `0750 root:1100` and pi isn't in 1100, and pi's input and output
  are a socketpair, which can't be opened through `/proc/<pi>/fd`
  (`bridge_unreachable`, `pi_input_unreachable`). tmux is not in the image.
  `acceptance.sh` and `e2e.sh` start the agent's side as the bridge starts
  pi (root, then `setpriv --init-groups`), not with `exec --user agent`,
  which would hand on the container's `group_add`.
- **The web interface** (`gc-agent-lab`, ADR-0021) joins this project's
  `lab_net` and `bridge_sock` and nothing else of it; it is never on
  `agent_net`, and mounts this setup's scratch read-only.
- **The runner's grace period** (60 s) is longer than the run needs to close
  its gas after SIGTERM (`KILL_DEADLINE_S` plus `END_GRACE_S`, 17 s), so
  `docker stop` never kills a run that is closing its gas.
- **The images** are built from a commit (`git archive`), the packages
  installed from wheels, plus a short list of other files (ADR-0022); gc-sim
  and every `tests/` and `docs/` stay out of the agent's image.

## Day to day

```bash
gc-agent up sim-gc                                     # the setup, and the web interface with it
gc-agent chat sim-gc                                   # /quit leaves pi running
gc-agent status sim-gc                                 # runner up? plan.json, the containers
gc-agent kill sim-gc --engage                          # the kill switch, on the host
gc-agent journal sim-gc "changed the septum at 14:10"
```

- **What survives what:** the gateway can be restarted at any time; the
  runner's SIGTERM aborts its run with the gas closed; a runner that dies
  comes back under its restart rule, marks the run it lost interrupted and
  alerts, and never starts a plan again (safety doc §7, "When something
  dies"). pi killed or crashed is started again by the bridge on the same
  session; the agent's container restarted comes back on it too. Neither
  touches a running plan.
- **The chat:** the page and any number of terminal chats at once, each
  showing the same chat; a question is answered from any of them. In a
  terminal, `--by <name>` says who answers (default `operator`); the page
  fills it from its login. A campaign is started and made active from the
  page.
- **Never `gc-agent compose <setup> up -d` by hand during a run:** it
  recreates the runner's container, which aborts the run. `gc-agent up`
  refuses while a plan runs, before its build and again after.
- **Never restart the Docker daemon on the lab PC during a run:** it
  restarts every container.
- **What the simulator can't show:** no gas path (it has no MFC). The gas
  paths were run on the real on-line GC (`bran`), with N2 ([safety](safety.md), §7). A reboot of the
  lab PC was not tried.
