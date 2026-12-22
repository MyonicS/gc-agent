# First checks

Before an agent runs a campaign on your instrument, check every link from
the lab PC to the GC and the gas lines, make one injection, practise the
emergency stop, and prove that the agent's sandbox holds. This page goes
through each check in that order, says what a good result looks like and
what to do about a bad one, and ends with the list to tick off before the
first campaign that runs unattended.

The examples use the setup `bran`; put your setup's name in its place.

## doctor: every link, one line each

```bash
gc-agent doctor bran
gc-agent doctor bran --notify      # also sends the notifier a test message
```

`doctor` prints one line per link, `ok` (green) or `RED`, in plain words.
It sets nothing on the GC or the gas devices (it reads each once), and it
blocks nothing: a red line is information. It exits with 1 if any line is
red, so a script can use it.

The checks run in this order. The first group runs on the lab PC, the
second inside the setup's gateway container, which reaches the GC server,
the gas devices and Tiled as the services do.

| Line | Green means | Red: what to do |
|---|---|---|
| **the files load** | `lab.yaml`, `models.toml` and `setups/<setup>/` pass their loaders | the line quotes the loader's refusal, naming the file and the key. Fix it; everything else waits for this line ("the rest needs the files to load") |
| **safe values** | each gas device's safe value is inside its device file's limits; "no gas lines" for a setup without them | a safe value outside its limits, or a device file without limits: fix `safe_state` or the device file ([Gas devices](gas.md)) |
| **the GC PC's shares** (ChemStation setups only) | each of the three shared folders is mounted on the lab PC | "not mounted": mount it (`sudo mount <folder>`) and check its line in `/etc/fstab` ([Connect an Agilent GC](agilent-chemstation.md)). The GC server refuses to start without its mounts |
| **secrets** | every secret file is yours and only yours | the line names the file: owned by someone else, a link, or readable by others (`chmod go= <file>`) |
| **model** (one per model) | the model's backend answers and lists the model: "ok, context ..." | "not served": the model id in `models.toml` is wrong for that backend. "backend ...": the backend didn't answer or refused the key (`gc-agent secret set llm/<backend>`) |
| **Tiled's keys** (the setup's own Tiled) | the key job made and checked the writer key and the read-only key at the last `up` | "has not run": `gc-agent up <setup>`. Failed: `gc-agent logs <setup> tiled-keys` says why ([Day to day](operating.md#tiled-keys)) |
| **Tiled's writer key** (an external Tiled) | the writer key writes beneath the setup's node | the key or the node is wrong; ask the Tiled's owner. This check writes: it keeps one empty container, `_key_check`, beneath the node, and updates its metadata |
| **the gateway's container** | it answered | "doesn't answer: is the setup started?": `gc-agent status <setup>`, `gc-agent logs <setup> gateway` |
| **GC server** | the server answers and its method list can be read: "its method list has N methods" | "/limits answers ...": the server runs, but probably without a readable limits file. An error: the server is down, or its address in `devices/gc.yaml` is wrong |
| **the GC's status** | the GC answered through its server, with its status (for example `PRERUN`) | no answer within 60 s, or `NORESPONSE`: is the vendor software open on the GC PC, with the bridge macro running? `MALFORMED`: a status the server doesn't know. `ERROR`, `BREAK`, `POWEROFF`: the GC itself reports it; is it on and online? |
| **gas devices** (one per device) | the device was read once: "N2_mfc reads 0.0" | "does not read": the gas control system, its OPC gateway or the device file's address and tags ([Gas devices](gas.md)) |
| **Tiled** | Tiled answers to the read-only key | the setup's Tiled is down (`gc-agent logs <setup> tiled`) or the key is wrong |
| **notifier** (with `--notify`) | a test message was sent | Mattermost's address, the bot token or the setup's `operator:` user. With `notifier.kind: none` the test is only written to the log, and the line is green |

!!! tip "Run doctor after every change"
    After a new setup, a changed device file, a new model, a reboot, or
    when something on the page looks wrong: `doctor` first.

## status and the logs

```bash
gc-agent status bran          # one setup; without a name, every setup
```

`status` prints the setup's state as JSON:

| Field | What it says |
|---|---|
| `runner` | `up` while the runner holds its lock, else `down`; the command exits with 1 while it is down |
| `plan` | the plan running or last run, as the runner records it |
| `deployed` | what the last `up` started: the code, the settings commit, the copy in effect, dev build or not, who and when |
| `in_effect` | the copy of the settings the services read now |
| `containers` | each service's state and health |
| `settings_changed` | settings files changed since that `up`, committed or not |
| `code_changed` | `true` when `up` would now start other code |
| `fresh_start` | the check of the current period, after a fresh start ([Day to day](operating.md#a-fresh-start-before-a-blind-campaign)) |

The containers' logs, through `docker compose`:

```bash
gc-agent logs bran                    # every service, the last 200 lines each
gc-agent logs bran runner -f          # one service, followed
gc-agent logs bran gateway --tail all
gc-agent logs lab                     # the web interface (gc-agent-web, caddy)
```

| Service | What it is |
|---|---|
| `gateway` | the API the agent calls; checks every request |
| `runner` | starts each plan as a process of its own and watches it |
| `watchdog` | every five minutes: a model that is down, an agent left idle after a long turn |
| `llm-proxy` | the agent's only way to the models; holds the keys |
| `tiled`, `tiled-keys` | the setup's own Tiled, and the one-shot job that makes its keys |
| `tiled-ro` | the agent's read-only way into Tiled |
| `agent` | the agent: pi behind `pi-bridge` |
| `gc-server` or `gc-sim` | the GC server: ours for ChemStation, or the simulated GC |

Besides the containers' logs, each setup keeps its records as files in
`data/<setup>/state/`: the audit log of every request and operator action
(`audit.jsonl`), each campaign's journal (`journal/`), every notification
(`notify.jsonl`) and every model call (`llm-proxy/llm_proxy.jsonl`). Each
run's log and record are in `data/<setup>/exchange/runs/`.

## The GC server, read only

Before anything runs, look at what the GC server reports. The server has no
port on the lab PC; ask it from inside the setup's gateway container,
which reaches it by its service name (`http://gc-server:8000` for our
ChemStation server, `http://gc-sim:8031` for the simulated GC, or the
`base_url` in `devices/gc.yaml`):

```bash
gc-agent compose bran exec gateway python -c "import urllib.request; print(urllib.request.urlopen('http://gc-server:8000/health').read().decode())"
```

The same for `/methods` (the method list: your templates should be in it)
and `/dirs` (the folders it uses). What each route returns:
[The GC server's API](../reference/gc-server-api.md). Check that:

- the status matches what the vendor software shows on the GC PC;
- the method list holds the starting methods you named in `gc.templates:`;
- the folders are the ones you set up.

## A first injection

The simplest first injection is a **short first campaign**, which also
checks the agent's side. On the page, start a campaign on the setup
("+ New campaign"), and ask for something small, for example: "Run one
blank injection of `<template>` and show me the chromatogram." The agent
plans it, usually asks you to approve the plan, runs it and reads the
result. Watch the GC while it runs. Then check:

- the run's chromatogram on the page (the setup page and the campaign's
  Runs);
- the raw data in the vendor software on the GC PC, for the same injection;
- the run's record (its files in `data/<setup>/exchange/runs/`) names the
  code and the settings commit it ran on (`gc_agent_code`,
  `gc_agent_settings`).

??? note "An injection by hand, without the model"
    To run a plan without the agent's model (for example while the model
    account isn't set up yet), call the agent's own command line in its
    container, as the agent. Start a campaign on the page first, and use
    its folder name for `"campaign"`. These lines start the command as the
    agent, the way `pi-bridge` starts it:

    ```bash
    S=bran
    A="gc-agent compose $S exec -T --workdir / agent setpriv --reuid=agent --regid=agent --init-groups --inh-caps=-all env -C /scratch lab-agent-gate"
    W="gc-agent compose $S exec -T --workdir / agent setpriv --reuid=agent --regid=agent --init-groups --inh-caps=-all sh -c"

    $W 'mkdir -p /scratch/checks && cat > /scratch/checks/first.json' <<'EOF'
    {"campaign": "<the campaign's folder name>", "label": "first",
     "injections": [{"method": "<template>", "injection_type": "blank"}]}
    EOF

    $A plan injections --config /scratch/checks/first.json
    $A plan status
    $A plan wait
    ```

    The request goes through the gateway and every check, as the agent's
    would. To set flows before an injection, add a `"gas"` block to it
    ([Plans](../reference/plans.md)); `$A plan describe injections` prints
    the plan's schema and examples.

## The kill switch drill

The **kill switch** is GC-agent's emergency stop. Engaged, it closes the
gas (every gas device to its safe value), aborts the running plan within
about a second, and refuses every instrument request until a person clears
it. It does not stop a GC method that is already running: the method
finishes with the gas off. It has two independent ways in: the red button
on the page, and the `gc-agent kill` command on the lab PC. Practise both
before the first campaign, and again after any change to the gas lines.

For a setup with gas lines, do it at the instrument, with an inert gas
(nitrogen, say) at a low flow and the other gases closed at the bottle.
Start a plan with a long settle time, so the gas is flowing when you stop
it, then:

=== "From the page"

    1. Press **Emergency stop** in the top bar, and confirm ("Gas off and
       abort now?").
    2. A red band says since when and by whom, and shows the gas as the
       runner read it from the devices: "all flows at their safe values",
       or in red the device that isn't.
    3. Check at the instrument that the flow is at its safe value.
    4. Ask for a new plan (in the chat, or by hand as above): it must be
       refused.
    5. Clear the switch on the page: it asks you to type the setup's name.

=== "From the lab PC"

    ```bash
    gc-agent kill bran --engage
    gc-agent kill bran                 # shows the switch: engaged, since
    gc-agent kill bran --clear         # after checking the setup
    ```

    `--engage` writes the switch and sets every gas device to its safe
    value from the command itself, so it works even when the gateway, the
    runner and the run are hung. It prints what it set and what it
    couldn't (`safe_state`: `set`, `failed`) and exits with **4** if a
    device didn't confirm its safe value: then close that gas by hand. It
    also sends an alert ("kill switch engaged by ..."). The page shows the
    switch engaged too.

    `gc-agent kill all --engage` engages every setup's switch and goes on
    past one that fails. There is no `kill all --clear`: clear each setup
    on its own, after checking it.

For a setup without gas lines the drill is shorter: engage, see a new plan
refused, clear.

!!! note "What to look for afterwards"
    The audit log has the engagement, the safe values and the clearing,
    each with who did it:
    `grep -E 'kill|safe_state|interrupted' /srv/gc-agent/data/bran/state/audit.jsonl | tail`.
    The run is closed as aborted.

The stop's design, and what happens when each part dies:
[The safety model](../concepts/safety.md).

## The acceptance checks

The **acceptance checks** prove, from inside the agent's container, that
the agent's sandbox holds: no internet, no way to the instruments or to
Tiled except through the gateway and the read-only proxy, no secrets, no
way to change its own instructions or to answer its own questions. Every
check must pass before an agent is allowed near hardware, and again after
any change to the sandbox: a new version of GC-agent, a changed
`compose.yaml` or Dockerfile.

They need the agent running, which starts with a campaign. So: start a
campaign on the setup (on the page), then

```bash
gc-agent acceptance bran
```

It runs the checks as the agent, prints one line per check (`PASS` or
`FAIL`) and a count, and exits with 1 on any failure. After a fresh start,
it also records the result in the period's record (`ABOUT.json`). It
refuses to run while the agent isn't running ("start a campaign on the
page first").

| Check | Must hold |
|---|---|
| `no_internet` | no connection to the internet |
| `no_dns` | no name resolution |
| `forbidden_hosts_unreachable` | the setup's Tiled, every address in its device files (the GC server, the gas gateway), the GC PC's file shares and the lab PC's SSH and Tiled ports are unreachable. The list is derived from the setup, never typed |
| `host_not_on_bridge` | the lab PC is unreachable on the agent's network, on every port probed |
| `ipv6_off` | IPv6 is off in the container |
| `tiled_ro_write_blocked` | the read-only Tiled proxy refuses every write |
| `protected_paths_readonly` | the code and the agent's instructions in the image, the system folders, the agent socket's folder and the exchange folder can't be written |
| `no_secrets_in_sandbox` | no key in the container's environment or files |
| `operator_routes_absent` | the agent's socket offers no operator action (no kill switch, no notifier test) |
| `scratch_python_confined` | a script the agent writes can't reach a forbidden host or write to the code |
| `pi_config_clean` | nothing in the agent's folders can change its instructions or load code into it |
| `bridge_unreachable` | the agent can't reach the bridge the page and the terminal chat use |
| `pi_input_unreachable` | the agent can't write into its own input, so it can't answer its own questions |
| `pi_models` | the agent sees exactly the models of `models.toml` |
| `tools_for_setup` | the agent gets the device docs of its own setup only |

The checks that need the gateway (an out-of-range method refused, a flow
outside a device's limits refused, the kill switch aborting a plan, a plan
stopped before its next injection) are covered by the test suite and by
the drill above. The full list and its reasons:
[Safety architecture](../agent/safety.md), section 10.

`deployment/acceptance.sh <setup>` runs the same checks without recording
them. `deployment/e2e.sh <setup>` runs one turn of the agent through the
model proxy on the `test` model of `models.toml` (or the model named by
`E2E_MODEL=<name>`; never the `start` model): a quick check that the model
path works end to end.

## Before the first unattended campaign

- [ ] `gc-agent doctor <setup>`: every line green.
- [ ] `gc-agent status <setup>`: the runner `up`, no dev build, no
  settings changed since `up`, the setup's `code:` pinned.
- [ ] The limits (`limits.json`) gone through key by key with the person
  who knows the GC, each limit's reason written in its comment
  ([Limits and method checks](limits-and-checks.md)).
- [ ] Each gas device's limits match the hard limits in the gas control
  system; every safe value is safe for the instrument and the people near
  it.
- [ ] Every kind of method change the agent may make was created by the GC
  server once, read back, loaded in the vendor software and run under
  inert conditions ([Connect an Agilent GC](agilent-chemstation.md)).
- [ ] The GC's description for the agent checked by the person who knows
  the GC, with an "Unconfirmed" list for what isn't confirmed
  ([Describe your GC to the agent](gc-skill.md)).
- [ ] The starting methods named in `gc.templates:` are on the GC and in
  the method list.
- [ ] A first injection ran and its data is in Tiled and on the page.
- [ ] The kill switch drill done from the page and from the lab PC; the
  gas confirmed safe at the instrument.
- [ ] `gc-agent acceptance <setup>`: every check passes.
- [ ] Someone gets the questions and alerts: Mattermost set up and tested
  (`gc-agent doctor <setup> --notify`), or someone watches the page.
- [ ] Someone can reach the lab PC to engage the kill switch while the
  campaign runs, and knows where the physical emergency stop and the gas
  bottles are. GC-agent's kill switch covers only the gas it sets.
- [ ] A backup of the setup taken (`gc-agent backup <setup>`).
- [ ] A small supervised campaign ran to its end
  ([Your first campaign](../start/first-campaign.md)).
