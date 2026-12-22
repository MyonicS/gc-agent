# Safety architecture for the agent runtime

How the fence around the agent works, in detail: the gateway, the runner and the
setup's Tiled in the setup's compose project (ADR-0019), pi in RPC mode behind
`pi-bridge` (ADR-0020), and the web interface in the trusted zone (ADR-0021). The
short version: [the safety model](../concepts/safety.md).

The principle ([overview](overview.md)): safety is enforced *below* the
agent runtime. The gateway itself: [gateway](gateway.md). What is still open
is said where it belongs, and in §12.

Code comments cite this document's sections by number; keep the numbering.

**Each setup is one compose project** (`deployment/compose.yaml`,
[container](container.md)): the agent's sandbox and the trusted zone, which
is `lab_net` plus the setup's folders. In the agent's container pi runs in
RPC mode behind `pi-bridge`, which runs as root (ADR-0020).

Facts this design rests on:

- **Tiled runs in multi-user mode with scoped API keys**: each setup's own
  (`tiled` in its project), or the lab's. Deleting a node is its own scope,
  `delete:node`, separate from `write:data`, and no key in routine use has
  it (§5).
- **The GC servers and the OpenOPC2 gateway have no authentication.** The GC
  servers (`gc-automation`) run as a service of their setup's compose project, on
  `lab_net` only, with no port on the host.
  The OpenOPC2 gateway (Pyro5, port 7766) has no firewall on the Windows PC.
  Anything that can reach them by network can drive them.
- **"The Bluesky writer" is the run's process** (ADR-0018). Two things in it
  write to Tiled: Bluesky's `TiledWriter` callback (documents and
  per-injection scalars) and the GC device's own raw store
  (`gc_ophyd/store.py`, ADR-0002, ADR-0004). It holds one key, with
  `create:node`, `write:data` and `write:metadata`, never `delete:node`.
- **MFC limits live in the hardware** (ADR-0013). The HTE Control PC refuses
  a setpoint outside its limit with OPC status `'Error'` (tested on the on-line GC's setup, `bran`),
  and the device raises on that answer. The device file's `limits`, which
  mirror the HTE's, are checked in the ophyd device before any write.

## 1. What we protect against

In scope:

- **Agent mistakes.** Wrong parameter, wrong gas, wrong campaign, a runaway
  loop burning instrument time or gas. *Nothing bounds instrument time or
  gas use automatically (accepted risk, 2026-09-23): the operator checks on
  the agent and stops it (§7).*
- **Prompt injection through data.** Chromatogram metadata, method names, and
  anything else read back from Tiled or a server can contain text that looks
  like instructions.
- **Data loss.** Deleting or overwriting raw traces, events, or campaign
  records, by accident or by a confused agent.
- **Credential and data exfiltration.** Keys, lab network addresses, or data
  leaving the lab through the agent's network access.
- **Self-modification.** The agent loosening its own limits, editing its
  instruction files, or changing tool code.

Out of scope: a malicious human with shell access to the host, and physical
hazards the lab's own interlocks and the HTE Control PC cover. The agent
never replaces those.

## 2. Requirements

1. The agent has **no internet access**. No DNS, no outbound TCP except the
   paths in §4.
2. The agent **cannot delete or overwrite anything in Tiled**, at the
   credential level, at the HTTP level, and at the filesystem level.
3. The agent **holds no credentials** and can reach no lab address.
4. The agent reaches instruments and services **only through the tool
   gateway**, which validates every call and logs it.
5. The agent **cannot modify** tool code, limits, checks, device configs, or
   its own instruction files. (pi reads its instructions and config from
   agent-writable copies in `/scratch`, rebuilt from the image on every
   start; within a running session the agent can still edit them, §6.)
6. A human can **stop everything** with one action: the kill switch (§7).
7. Every action the agent takes is **auditable** after the fact, with the
   inputs it saw.
8. Each control is **testable from inside the sandbox** (§10).

## 3. Zones

```mermaid
flowchart TB
    subgraph agentzone["Agent zone (untrusted): Docker, agent_net only"]
        agent["agent container<br/>pi as uid 1000, read-only root filesystem,<br/>repo in the image, writable /scratch only,<br/>no secrets"]
        llmproxy["llm-proxy<br/>one path only; adds the model key"]
        tiledro["tiled-ro<br/>GET and HEAD only; adds the agent-ro key"]
    end

    subgraph toolzone["Tool zone (trusted code): lab_net and the setup's folders"]
        api["the API: gateway, gc-agent serve<br/>checks, plans requested, methods,<br/>inspect, journal, notifier; audits"]
        runner["the runner: gc-agent runner<br/>starts each run, watches it,<br/>closes the gas when a run can't"]
        run["the run: one process per plan, the runner's child<br/>devices, Tiled writer key, KillWatcher"]
        tiled[("the setup's Tiled<br/>multi-user")]
        gcserver["GC server: gc-sim, or ours (gc-server)<br/>with the GC PC's shares from the host<br/>+ limits.json"]
    end

    cli["host CLI: gc-agent<br/>kill switch, notes, status"]
    model["model endpoint"]
    gcpc["GC PC<br/>ChemStation, SMB shares"]
    hte["HTE Control PC<br/>OpenOPC2 gateway, MFCs"]

    agent -- "lab-agent-gate CLI<br/>unix socket, dir read-only" --> api
    agent -- "model calls" --> llmproxy
    agent -- "Tiled reads" --> tiledro
    llmproxy -- "lab_net" --> model
    tiledro -- "lab_net" --> tiled
    api -- "plan.json, plan_request.json" --> runner
    runner -- "starts, watches" --> run
    api -- "methods" --> gcserver
    run --> gcserver
    run -- "writes" --> tiled
    run --> hte
    cli -- "KILL, safe values" --> hte
    gcserver --> gcpc
```

The agent zone talks to exactly three things: the API (through one unix
socket), the LLM proxy and the Tiled read-only proxy. Only the tool zone
talks to Tiled with write rights, to the GC servers and to the HTE Control
PC.

**The web interface is in the tool zone too** (ADR-0021): `gc-agent-web`, in the
compose project `gc-agent-lab`, on each setup's `lab_net` and never on
`agent_net`, behind Caddy, which has no network. It reaches each setup's
`pi-bridge` through the bridge's socket (§6), reads each setup's Tiled with
the read-only key, reads `/scratch` read-only (§6), and does the operator's
actions on the state folder: the kill switch (`engage`, `clear`), `plan
stop` (`stop_plan`), notes, the active campaign. Each with the person's
name, which comes only from the `Remote-User` header Caddy sets.

## 4. Network controls

**The agent's container** (`deployment/compose.yaml`, service `agent`).
- Only on `agent_net`, which is `internal` (no route out) **and** in gateway
  mode `isolated`, so the host has no IPv4 address on it. With `internal`
  alone the host keeps an address there, and every host service listening
  on `0.0.0.0` answers; sshd did, in the first test run.
- IPv6 is off in the container (`disable_ipv6=1`): the bridge would still
  have an IPv6 link-local address.
- No DNS, no `--network host`, no published ports.
- No access to the lab network or the host: not Tiled, not the GC servers or
  the GC PCs, not the OPC gateway. The agent can read its own setup's device files, addresses
  included, but cannot reach them. The setup's own Tiled and
  GC server are on `lab_net` only, by service name, and no service in the
  project publishes a port.

**Model access.** The models are OpenAI-compatible endpoints with an API key
each (the backends): any provider, a router such as OpenRouter, or a
self-hosted model. The operator lists the backends and the
models, each under a short name, in one file on the host, the lab
folder's `models.toml` (ADR-0016). `llm-proxy`
(`lab_agent_gate/llm_proxy.py`) is a reverse proxy on `agent_net` and
`lab_net`:
- It forwards only `POST /v1/chat/completions` (pi). Any other path is a 404
  and is never sent, so a key can't reach anything else on a backend's host.
- The request names a model by its short name. A name not in the file is
  refused (400) and never sent, so the agent can't reach a model the
  operator didn't list, with pi or with `curl`; a body that isn't a JSON
  object with a model name is refused too. For a known name it puts in the
  backend's model id and sends the request to that backend.
- The agent can write a request itself, and the proxy adds the key to it. So
  only the fields pi sends go on, and in `tools` only function tools. Fields
  such as OpenRouter's `models` (other models), `plugins` and its
  `openrouter:web_search` tool are left out, and named in the proxy's log
  (`dropped`).
- It adds the `Authorization` header itself. It holds the keys (one file per
  backend, mounted read-only); the agent has a dummy key and the proxy as
  its base URL, and knows no address, model id or routing. A forward proxy
  with `HTTPS_PROXY` can't add a header without breaking TLS.
- When a backend is reached through a tunnel under another name, its
  `tls_name` checks its certificate against the real name. Verification
  stays on.
- For a model with `routing` (OpenRouter), it replaces each request's
  `provider` field, which carries zero data retention.
- It logs the model name, backend, request sizes and timestamps, never
  bodies, and writes the `LLM_DOWN` flag after repeated failures of a
  backend (§7, "Agent liveness").
- It is a data-export point: every prompt passes through it, to wherever
  the backend is. Where the prompts may go is the lab's choice, made in
  `models.toml`: a self-hosted backend keeps them in the lab's own
  infrastructure; on OpenRouter, `routing` can require zero data retention
  and pin the providers of each model. A campaign's provenance should say
  where the reasoning ran.

**Tool zone.** The API (`gateway`), the runner and its runs, and the
watchdog are containers on `lab_net`, as uid 1000, never on `agent_net`
(ADR-0019). They reach the setup's Tiled and GC server by service name, and
the Mattermost server and the lab's hosts through `lab_net`'s ordinary route
out. "No internet" holds for the agent's container, not for the tool zone.
The host CLI (`gc-agent kill`, `journal`, `status`) works on the setup's
state folder directly.

**Notifier.** A Mattermost bot account sends a direct message to one named
user (the setup manifest's `operator`). It runs in the tool zone, outside
the container.
- The bot token is in the secrets dir; the server URL and the one recipient
  are in the instance.
- None of this is visible to the agent, which is told only that "the
  operator is notified".
- Alerts (kill switch engaged, a device not at its safe value, a run that
  died, LLM down, test) are a fixed template with no agent text.

A question's notification carries what the agent wrote: its header,
question and options (decided 2026-09-22). **This is a door from the agent
to the outside world**: text the agent chooses reaches a person through a
service outside the lab network, without the operator opening pi. The
controls on that door:

- **One fixed destination.** A DM to one Mattermost user, set in the host's
  config. The agent can't choose or see the destination, and can't add
  recipients. The backend only ever opens the DM channel between the bot and
  that user.
- **Content limits, enforced by the gateway, refusing rather than
  truncating** (`notify.py`):
  - **lengths:** header ≤ 24, question ≤ 1000, 2–4 options, label ≤ 60,
    description ≤ 200 characters;
  - **characters:** no control or format characters (newlines only in the
    question), and no backticks;
  - **no URLs** (`://`, `www.`).
- **Rendered as Markdown** in a message attachment (decided 2026-10-14; a
  fenced code block was unreadable). The URL refusal keeps the Mattermost
  server from fetching anything the agent names (no link previews, no
  images); a mention it writes reaches only the DM's one member, the
  operator.
- **Rate limit.** 10 questions and 30 alerts per hour; over that, nothing is
  sent. The counters are in the API's memory, so a restart resets them.
- **Logged.** Every attempt is in `notify.jsonl`, with the text that was
  sent, as the record of what left the lab. The audit log has the lengths.
- **Publish-only.** No inbound path and no slash commands. Answers are given
  in pi. Answering from Mattermost would be a separate host-side service
  with a user allowlist, never part of the notifier (not built).

**What remains** is a low-bandwidth channel of at most about 20 KB an hour to
whoever reads that DM, and the chance to put persuasive text in front of the
operator. The operator treats a notification like any agent claim: decisions
are made in pi, with the gateway still refusing what it must. A spoofed or
lost notification costs time, not safety.

**Tiled read path for the agent.** `tiled-ro` (`lab_agent_gate/tiled_ro.py`,
a small Python proxy in the same image as `llm-proxy`) forwards GET and HEAD
with the `agent-ro` key. POST, PUT, PATCH and DELETE are 405 and never
forwarded. With the key's read-only scopes that is two layers, each enough
on its own. Details found in the Tiled 0.2.14 source:
- The agent sends the placeholder key `injected_by_tiled_ro`, which the
  proxy replaces; the agent never sees the real key.
- The proxy sets `X-Forwarded-Host`, so the links in Tiled's responses lead
  back through the proxy.
- Wide column selections in table reads and xarray variables switch to POST,
  so through the proxy the agent reads whole tables instead.

`tiled-ro` reaches the setup's Tiled as `http://tiled:8000` on `lab_net`; no
service reaches the host.

## 5. Data controls (Tiled)

Three principals. In a
setup's own Tiled the key job (`deployment/tiled/make_keys.py`) makes the
two service principals and their keys at the first start, and checks them
at every start:

| Principal | Scopes | Held by |
|---|---|---|
| `agent-ro` | `read:metadata`, `read:data` | `tiled-ro` and the API's `inspect` (`<secrets>/tiled/<setup>/ro/key`) |
| `bluesky-writer` | `create:node`, `write:data`, `write:metadata` | the runs (`<secrets>/tiled/<setup>/writer/key`, named by `LAB_AGENT_GATE_TILED_WRITER_KEY_FILE`) and the notebooks |
| `admin` | everything, incl. `delete:node`, `delete:revision` | the key job, with the password in the server's own `server.env`; nobody else |

- `agent-ro` and `bluesky-writer` are service principals: a key's scopes are
  intersected with its principal's.
- `admin` is a single `DictionaryAuthenticator` login, used only to make
  keys; nobody logs in day to day. Tiled offers scoped keys only when an
  authentication provider is configured. An institute provider (OIDC/LDAP)
  can be added later without redoing anything.
- Keys expire after one year, not per month: an expired writer key fails
  every write and would stop a campaign overnight. A setup's own keys
  expire a year after its key job made them. The key job refuses an expired
  key and says what to type, and never makes a key by itself.
- Checked on the lab's server: the old single-user key is refused, and
  `agent-ro` can't create. On a rehearsal copy, the writer key couldn't
  delete. A setup's key job checks the same at every start, and on an empty
  catalog that the writer can create and can't delete (its `_key_check`
  container); a test against a real multi-user Tiled 0.2.14 shows it
  (`test_tiled_keys.py`, `-m slow`).
- **The simulated GC writes to its setup's own Tiled**, with the same
  scoped keys as any setup.

**Overwrite.** `write:data` allows patching an existing array, which the
stacked store uses for appends. The store code is write-once per injection
and append-only per run (ADR-0004); keep it that way and keep the writer key
out of the agent's reach. If a stronger guarantee is wanted, the run's Tiled
client can be a thin wrapper exposing only `create_container`, `write_array`
and `patch(extend=True)`.

**Filesystem.** A setup's Tiled storage (the lab folder's
`data/<setup>/tiled/`, with its `server.env`) is mounted only into `tiled`
and, read-only, into the key job; the agent's container has no mount of it.
`gc-agent backup <setup>` stops the setup and packs its whole
data folder, Tiled's storage included, owner-only, with a checksum; a
restore is by hand for now. A **backup before every campaign on a
timer** is not automated yet.

**Sidecars and logs** the tool zone writes (run logs, sidecars, `inspect`
files) are in the **exchange dir**, mounted read-only into the agent at the
same path. The audit log stays in the state dir; the agent reads it through
`lab-agent-gate audit`.

## 6. Filesystem controls (agent container)

The agent's container is the service `agent` of `deployment/compose.yaml`.
Its main process is `pi-bridge`, as root, which starts pi as the agent in
RPC mode (ADR-0020).

- **The code is built into the image, not mounted** (ADR-0022).
  - From a commit (`git archive`), never the working tree, so an ignored
    file with a key in it can't reach it; a dev build is the working tree
    without what git ignores, and is marked as such.
  - The packages are installed from wheels: their code and the data they
    declare, no `tests/`, `docs/` or notebooks. Beyond the wheels only a
    short list of files (pi's extensions, the chat, `prepare_pi.sh`, the
    key job, the acceptance and e2e scripts), owned by root. `docs/` lists
    the sandbox's known gaps and the operator's notes; the agent needs none
    of it. gc-sim (its model is fitted to the real on-line GC's earlier campaigns) is only
    in the simulated GC's image.
  - The root filesystem is read-only. The agent can read the code; it can't
    change tool code, `limits.json`, device files or the image's
    instruction files.
- **The only writable place is `/scratch`,** for the agent's notes, plans,
  configs and analysis code. Anything it writes there runs in the sandbox,
  with no instrument access.
- **No secrets in the image or the container:** no lab folder settings
  but the setup's own folder (read only, at `/setups/<setup>`, from the
  copy of the settings in effect: an edit reaches the agent only at the
  next `up`, ADR-0023), no key files, no other setup's device files.
- **User.** pi runs as **uid 1000, the same uid as the operator on the host**,
  so files in scratch belong to the operator, and the agent socket's `0700`
  directory lets it in. A separate uid is an open point. No `sudo`,
  no Docker socket; `cap_drop: ALL` except `SETUID`/`SETGID` for
  `pi-bridge`, which starts pi and its preparation as the agent; the uid
  change leaves pi no capability; `no-new-privileges`.
- **Instruction files and pi's config** (checked against pi 1.1.0's docs,
  2026-10-09).
  - What pi loads at startup, all of it agent-writable:
    - `AGENTS.md`/`CLAUDE.md` from its working dir (`/scratch`) and the
      parents, where an `AGENTS.override.md` replaces `AGENTS.md` whatever
      the trust;
    - everything in its config dir (`/scratch/.pi-agent`: settings,
      `SYSTEM.md`, `APPEND_SYSTEM.md`, `mcp.json`, skills, prompts, and every
      extension, with no trust check);
    - `/scratch/.pi` and `/scratch/.agents` if the project is trusted.
  - So **before every start of pi**, `pi-bridge` runs `prepare_pi.sh` as
    the agent, which:
    - deletes the config dir and rebuilds it from the image (our
      extensions, `models.json`, `settings.json` with
      `defaultProjectTrust: "never"` and pi's built-in extensions, MCP among
      them, switched off);
    - deletes `AGENTS.override.md`, `CLAUDE.md`, `.pi` and `.agents` in
      `/scratch`;
    - copies `AGENTS.md`, `INCIDENTS.md` and `tools/` fresh.
  - The acceptance check `pi_config_clean` fails if any of those files exist.
- **Skills.** The GC's description (`setups/<setup>/gc/`), the campaign core
  (`method-development`) and the strategies the setup's manifest names are
  read from the image's repo (`--no-skills --skill`), so nothing the agent
  writes in scratch becomes a skill.
- **Hints** (`/scratch/hints/`) are agent-writable; they are advice, not a
  control (§9).
- **The agent can't type into its own pi session** (ADR-0020).
  - `pi-bridge` runs as root and starts pi, via `setpriv`, as the agent
    user without capabilities. Whoever can write into pi's input can prompt
    it, answer its `ask_operator` dialog, or send messages that look like
    the operator's.
  - **pi's input and output are a socketpair** the bridge holds. The
    agent's commands run as pi's uid and can open `/proc/<pi>/fd/0`; for a
    pipe that would be a second writer, but a socket can't be opened there
    (`ENXIO`). pi's tools start the agent's commands with their own stdin,
    so the socket isn't handed down either. `pi_input_unreachable` checks
    fds 0 and 1 of every child of `pi-bridge serve`.
  - **The bridge's socket** is in `/run/pi-bridge/`, a folder the bridge
    makes `0750 root:1100` on the named volume `bridge_sock` (the socket
    `0660`), mounted into the agent's container and the web interface's. 1100 is
    the image's group `bridge-clients`: no user of the image is in it, the
    page's container has it (`group_add`), and so does the agent's, so that
    the bridge, root without `CAP_CHOWN`, can give its socket that group.
    pi is started with `setpriv --init-groups`, which leaves it only the
    agent's own groups. The bridge refuses to start if it can't make the
    folder and the socket so. `bridge_unreachable` checks that the agent
    can neither list the folder nor open the socket, and that pi's own
    groups (from `/proc/<pid>/status`) don't include 1100. A client may send
    only an allowlist of pi's commands; pi's own `bash` command and the
    rest are refused.
  - The operator's terminal chat (`pi-bridge chat`) is root in the agent's
    container. It reads nothing the agent can write (it starts in `/`, with
    `HOME` on a new empty folder and only the terminal's variables), and
    strips every control character and escape sequence from pi's text
    before drawing it, so the agent's text can't set the terminal's title
    or write the operator's clipboard (OSC 52).
  - pi runs each shell command without a controlling terminal, so `TIOCSTI`
    gives no way in either. tmux is not in the image.
  - **The web interface reads the agent's files as data** (ADR-0021). Each
    setup's scratch is mounted read-only into the page's container, so the
    page never writes where the agent writes; the operator's files go to the
    exchange folder (`uploads/<campaign>/`), which the agent reads but can't
    change. The agent can put a link, a FIFO or a huge file anywhere in
    `/scratch`, so the page opens every path one part at a time with
    `O_NOFOLLOW` from the scratch folder, reads only regular files, each
    within a cap for its kind (text 5 MB, images 20 MB, a session 200 MB,
    anything else 50 MB), and strips control characters from every name
    (`gc_agent_web/files.py`). A link is "not shown: a link", a file over its
    cap "too large"; neither reaches the export zip. Markdown is shown without raw HTML, images only as PNG or JPEG.
  - **At a campaign switch** (only when the setup is quiet), the bridge
    kills every process of the agent's user in the container, as the agent:
    a script the agent left running belongs to the old campaign. At a crash
    restart of pi it kills only pi's process group, so the agent's shell
    commands run on.
  - **Still open:** the agent's commands run as pi's own uid. The agent can
    edit pi's session file and kill pi, which the bridge starts again on the
    edited transcript, and it can `ptrace` pi (`kernel.yama.ptrace_scope` is
    0 on the lab host). It gives the agent nothing beyond its own container.
- **Resource limits:** 1024 processes, 16 GB memory, 8 CPUs. **No disk
  quota** (scratch is a bind mount on the host's root filesystem; accepted
  risk 2026-09-23) and no per-process wall-clock cap.

**Persistence.** The container is **long-running**: one session spans a
campaign of days, with restart policy `unless-stopped`.
- Nothing depends on the container itself surviving: the image is
  immutable and disposable.
- Everything that must persist is in `/scratch`, a bind mount of
  the lab folder's `data/<setup>/scratch`: the agent's files **and pi's
  session files**, so a restart resumes the same session.
- Rebuilding the image loses nothing. Deleting scratch loses the agent's
  working files, never the campaign record, which is in Tiled and the state
  dir.

**Provisioning.** The image is built from this uv workspace: `uv sync
--all-packages --no-dev` gives the agent exactly the packages the repo uses
(numpy, scipy, pandas, xarray, matplotlib, scikit-learn, h5py, `gc_ophyd`,
`lab_agent_gate` as the client library), pinned by `uv.lock`. pi 1.5.2 is
installed with `npm ci --ignore-scripts` on Node LTS from a lockfile that
pins it and every dependency (pi ships no shrinkwrap since 1.0), with
`PI_OFFLINE=1` and `PI_TELEMETRY=0` (unchanged in 1.5.2's
`environment-variables.md`), and `cacheWarming` off, so pi never calls a
model on its own between turns (`pi_config.py`). A new dependency is a change to a
`pyproject.toml`, a lockfile update, and an image rebuild by a human.

### 6a. Code the agent writes for itself

The agent writes Python: its processing, model fits, in-silico
optimisation, plots, one-off analyses (ADR-0017). This is expected and is
where much of its value lies. The sandbox makes it safe by construction
rather than by review:

- **Where it runs.** In the agent's container, in scratch, as the agent user,
  under the same network rules as the agent. It has the same reach the
  agent has: the read-only Tiled path and the gateway. It can't reach an
  instrument, write to Tiled, or touch the repo, whatever it does.
- **What it can read.** Any trace, event or sidecar through `tiled-ro` (the
  `gc_ophyd.reading` helpers work unchanged against a read-only key), plus
  the repo in the image, so it can import `gc_ophyd.reading` and
  `lab_agent_gate.analysis` directly.
- **What it can write.** Scratch only. The agent never writes to the
  campaign record directly. A `store-artifact` tool that hands results (a
  fitted model, a candidate list, a figure) into the record with provenance
  isn't built; today such results stay in scratch and are named in
  the journal.
- **Dependencies.** No internet means no `pip install`. A missing package is
  a request to a human, who rebuilds the image.
- **Promotion path.** Code the agent wants to reuse across campaigns, or that
  should act on the instrument (a new plan, a shared helper), is proposed as
  a patch from scratch. A human reviews it, adds tests, and merges it into
  the repo, where it becomes part of the tool zone on the next image build.
  This is the only way agent-written code gains instrument access or write
  rights: the sandbox is the harness, and the promotion path is the gate.

## 7. Actuator controls (tool zone)

What refuses is the kill switch, the device limits (mirroring the HTE
Control PC's), the GC server's `limits.json`, the setup's checks and the
sandbox. Questions and budgets are not safety controls.

- **Single path.** Instruments are reached only through the gateway, with a
  narrow, typed interface: the setup's plans, `method create`, and nothing
  else that acts. There is no "run arbitrary Bluesky plan" or "raw HTTP"
  tool. A plan config names a plan, methods, flows by device name and
  numbers, never a device file, URL or key ([gateway](gateway.md)). A device
  file names its class from a short allowed list, never an import path, and
  a setup names its checks from a list; the code of both ships with
  GC-agent (ADR-0012).
- **Validation before every action** (the steps of a run,
  [gateway](gateway.md)).
  - **Methods**, three times:
    - `POST /methods` on the GC server checks `limits.json` against the
      value actually written. Methods are create-only and read back value by
      value.
    - The setup's checks (ADR-0014; today `molsieve_window` on sim-gc) run
      before a method is created, on every method a run names before
      anything moves (step 7, a library method run by name included), and
      again before each injection, on the method as the GC server reports
      it then. A failure is refused (`method_check`); before an injection,
      the run is closed as aborted and the gas goes back to its safe values.
    - A check that can't run refuses: no `limits.json`, not what the check
      needs in it, or a read-back without a value it needs.
  - **Gas:** each MFC's limits are set on the HTE Control PC and mirrored in
    its device file (ADR-0013). A plan checks every flow with the device's
    `check_value` before anything moves (`limit`); the device checks again
    on every `set`, and the HTE refuses again on every write. There is no
    total-flow limit in software (decided 2026-10-08). Purge, a flammable
    check and forbidden combinations are not built; an alarm
    state, drift detection and a device guard are deferred until the work is
    safety-critical (ADR-0013).
  - Anything outside is refused with a readable error and audited.
- **Kill switch.** A file, `<state>/KILL`, one per setup, that a human
  engages with the web interface's emergency stop (two clicks; "Stop all" on
  Home engages every setup's) or with `gc-agent kill <setup> --engage` on
  the host (or `touch`). The page only writes the file
  (`operator_actions.engage`, with the person's name and the time in it),
  and shows the flows as the runner read them (`gas.json`), never as
  inferred from the button; clearing takes typing the setup's name. The
  host command is the second, independent way;
  `gc-agent kill all --engage` engages every setup's and goes on past one
  that fails (there is no `kill all --clear`). The switch is engaged from the
  setup's name alone, before anything is loaded: a setup whose manifest
  doesn't load is still killed, and the command says what it couldn't make
  safe.
  - Engaging also sets every device of the manifest's `safe_state` to its
    safe value (the MFCs to 0), from the command's own process, so it works
    even when the API, the runner and the run are hung or dead. It reads only
    the devices and their safe values, so a setup that refuses every run
    still has its gas closed. A device it can't confirm is alerted, and the
    command exits 4.
  - Every instrument route checks it, and so does the check before each
    injection.
  - **A running plan** is aborted within about a second by the run's
    `KillWatcher`: a settle or a wait on the GC ends at once, the devices it
    set go back to their safe values, and the run writes `gas_safe_at`. If it
    hasn't 15 s after the runner saw `KILL` (`KILL_DEADLINE_S`), the runner
    ends the run and sets the safe values itself (ADR-0018). The
    `KillWatcher`, not the check before each injection, is what enforces the
    switch on a running plan, whatever the plan's code does; a blocking call
    inside the plan (a hung OPC read) delays it until it returns.
  - **With or without a plan running**, the runner sets every device of
    `safe_state` to its safe value at once, once per engagement (since
    2026-12-22; before, a run that had set no gas left what an earlier one
    had left on until its GC method ended).
  - **A device that doesn't confirm** is alerted, and the runner tries again
    every 10 s until every device confirms, the switch is cleared or a new
    run starts. An OPC call that isn't answered fails after 5 s, so a silent
    gas control PC can't hold up a later write for ever (2026-12-22; tested
    against a silent server, not yet on `bran`).
  - The GC has no safe value: the kill switch doesn't stop a GC method in
    progress (decided 2026-11-12). The method finishes with the gas off; the
    run waits for its raw rows, which reach Tiled after the Bluesky run was
    closed as aborted (ADR-0018).
  - It covers gas set through GC-agent only.
  - The physical emergency stop and the HTE Control PC's interlocks stay in
    human hands; there is no hardware-level kill.
- **Stopping is always allowed.** The agent can stop its own run (`plan
  stop`). It takes effect before the next injection, never mid-injection:
  interrupting a running GC injection would leave the ChemStation run going
  and its data landing after the run closed. A plan in a long settle
  therefore runs on until its next injection; the kill switch is the way to
  end it at once.
- **Limits are specified once, and only a human changes them.** Method values
  (oven, pressure, valve times) are bounded by the setup's `limits.json`, and
  gas by the MFC limits on the HTE Control PC (mirrored in the device files).
  No approval flow widens either at run time; widening means a human
  changing them. (A gateway-side copy of the limits that an answered
  question could widen was removed on 2026-09-21: a second copy of the
  limits, and a question the agent could imitate.)
- **Per-run limits.** Each plan's own length: an `injections` run has as many
  injections as its config lists.
- **Questions are not a safety control** (decided 2026-09-22).
  - The agent asks with `ask_operator` in pi, *blocking* (it waits) or
    *timed* (with no answer in 15 minutes it proceeds with the
    recommendation it stated).
  - A timed question's default is the agent's own decision, taken inside
    every limit above; it is not a guard with a fallback that proceeds.
  - The rule to get the campaign plan approved with a blocking question
    before anything runs is an instruction. An early campaign broke it
    once: the agent launched a blank without approval.
  - **Who answers.** A question is a dialog inside pi, answered through
    `pi-bridge` from any client attached to it (the page, a terminal chat);
    the first answer wins. The agent can't reach the bridge (§6), so it
    can't answer its own. The answer names who gave it, which the model
    reads and the bridge checks is a short name. From the page it is the
    name Caddy sets (for now the one user, `GC_AGENT_PAGE_USER`); from a
    terminal chat it is the chat's `--by`, which whoever runs the chat
    sets: a record, not an identity.
  - The question's Mattermost message is sent whoever is attached, or
    nobody.
- **No budget is enforced** (decided 2026-09-22, accepted risk 2026-09-23).
  - The spec states the budget, and the agent tracks it with `status`
    (usage since the campaign's first plan).
  - The backstop is a human watching progress, who stops the run (`plan
    stop`, the kill switch) or the container.
  - A fixed ceiling in the host's config (injections or gas hours per day)
    was declined.

### When something dies

Each run is a process of its own, started and watched by the setup's runner
(ADR-0018). They talk through files in the state dir (`plan.json`,
`plan_request.json`, `KILL`, `runner.lock`).

| What dies or stops | What happens |
|---|---|
| The run fails or is stopped (an exception, the kill switch, `plan stop`) | The run sets every device it set back to its safe value; one that doesn't confirm raises `device_not_safe` and alerts, and the runner goes on trying. |
| The agent or its container | Nothing: the run lives in its own process, completes and sets the safe values as above. |
| pi (killed, crashed) | Nothing for the run. `pi-bridge` kills what pi left in its process group (its subagents; the agent's shell commands each have a group of their own and run on, in the sandbox) and starts pi again on the same session, after 2 s, 10 s, 30 s, then every 2 min, never giving up; a turn in progress is cut off, and an open question closes for every client. |
| The API (stopped, restarted, killed) | Nothing: the run goes on. The API holds no devices and does nothing about a run when it starts or stops. |
| The run's process dies (SIGKILL, out of memory) | The runner sees its child end without a finished `plan.json`, sets every device of `safe_state` to its safe value, marks the run interrupted, audits and alerts "check the gas flows". |
| The runner gets SIGTERM | It passes it to the run, which aborts as for the kill switch; after `KILL_DEADLINE_S` without "gas safe", the runner ends it and sets the safe values itself. A run waiting for the GC's raw rows ends without them, and the sidecar says which are missing. The runner exits once the run has. |
| The runner dies, the run lives | The run sees each second that its parent isn't the process it was started by, and aborts as for the kill switch. |
| The runner starts and finds a run that didn't finish (a crash, a reboot) | If that process is alive (its id and start time match) it is ended first; then as for a run that died. A request no process had started yet is withdrawn, with no gas alert. **A plan is never started again by itself.** |
| `plan.json` can't be read (a power cut during a write) | As a run that died; the damaged file is kept beside the new one, and new runs may start. |
| No runner is up | Nothing can start: a plan request is refused at once (`runner_not_running`). The kill switch still works from the host CLI. |
| The host (a reboot, power) | Nothing sets the MFCs: they hold their last setpoint until the runner starts again and finds the unfinished run. |
| The GC server loses track of a run | The plan fails, the gas is set safe, and the instrument runs the method on its own. That costs data, not safety. A run counts as started only at the GC's `RUN` status (since 2026-10-07). |

**Run on the on-line GC's setup (`bran`), with N2 at 10 mL/min** (2026-11-18), each ending with N2 read at 0.0:

| Path | What was seen |
|---|---|
| The emergency stop (the page's button), during an injection | the run aborted 1.0 s after the press and confirmed the gas safe 3.6 s after it; the runner didn't step in; the GC finished its method (`gc_finishing`), and the page said so |
| `gc-agent kill --engage`, during a settle | the command line set the safe values itself 3 s later; the run confirmed them 5.1 s after the stop; a new plan refused while engaged |
| "Stop the run", during an injection | the run ended before its next injection |
| The run's process killed (SIGKILL), during an injection | the runner set all four MFCs to 0 in the same second, marked the run interrupted, and the alert reached Mattermost |
| The runner's container stopped, during a settle | the run zeroed N2 itself on SIGTERM 4 s later; the container ended by itself (exit 0); a clean runner after |

So `KILL_DEADLINE_S` is 15 s. A gas pulse (`off_after_s`) and a reboot of the
lab PC were not run.

### Agent liveness

If the LLM endpoint or the agent's container dies, a running plan completes
on its own and the instrument goes idle. Nothing unsafe happens, but nothing
tells a human either.
- `llm-proxy` writes a flag file (`<state>/llm-proxy/LLM_DOWN`) while a
  backend has N or more consecutive failures (no connection, 429, 500 and
  above), or at once when it refuses the key (401), has no credit left (402)
  or refuses the request (403): pi doesn't retry those, so the agent has
  stopped. One line per backend that is down, naming it; a success on one
  backend doesn't clear another's.
- `gc-agent watchdog <setup>` alerts on that flag, once per outage. It
  runs every 5 minutes in the setup's `watchdog` service. It reads pi's
  session files, which pi writes the same way behind the bridge; it is
  not a client of the bridge.
- The same sweep alerts once when the agent ended a turn of 20 min or more
  with nothing pending and has stayed idle for 15 min. It reads the agent's
  pi session for roles, stop reasons and timestamps only, so the notifier
  still carries nothing the agent wrote except its questions.
- Recovery is manual: resume the same pi session once the endpoint is back;
  the journal covers the rest.
- An agent waiting for its operator is not a fault.

## 8. Credentials

| Secret | Where it lives | Who can read it |
|---|---|---|
| Tiled writer key (`bluesky-writer`) | `<secrets>/tiled/<setup>/writer/key`, made by the key job, named by the instance (`LAB_AGENT_GATE_TILED_WRITER_KEY_FILE`) | the runner's container and its runs; the key job; notebooks |
| Tiled read-only key (`agent-ro`) | `<secrets>/tiled/<setup>/ro/key`, made by the key job (`TILED_RO_KEY_NAME`) | the API (`inspect`) and `tiled-ro`, each a read-only bind of its folder; the key job. The agent never sees it |
| GC server URL, OPC gateway hosts | not secrets: they are in the setup's folder, bound read-only into the agent's container | anyone; the agent can't reach them, its network is internal (§3) |
| LLM API keys, one per backend | `<secrets>/llm/<backend>` (dir `0700`, files `0600`) | `llm-proxy` only, mounted read-only; `gc-agent check-models` on the host. `models.toml` and its loader only check that each exists and isn't empty |
| Mattermost bot token | `<secrets>/mattermost_bot_token` | the API, the runner and the watchdog, each a read-only bind of the one file; the host CLI |
| A setup's Tiled admin password and secret key | `data/<setup>/tiled/server.env` (`0600`), made by `start.sh` at the first start, outside `secrets/`; in a backup, and in the archive after a fresh start (with that Tiled's keys) | `tiled` and the key job; nobody is shown them |
| The lab's Tiled admin login | its server's own `server.env` (`0600`) and the password manager | a human |

- **Each secret is bound only where it is used** (ADR-0019, tested on the
  rendered compose config). The API's, the runner's and the watchdog's
  secrets folder is an empty `tmpfs` with their files bound into it.
- **The tool zone runs as uid 1000**, the operator's uid on the lab PC, which
  lets it into the `0700` folders; the secrets dir is `0700`. It is the same
  uid as the agent's container (a lab with another operator uid needs a service account).
- **The agent's environment contains no secrets.** The acceptance test
  searches env and files for a secret name followed by a value
  (`no_secrets_in_sandbox`). It looks for names, not values.
- **The agent's CLI ignores env files** (`LAB_AGENT_GATE_ENV_FILE=/dev/null`),
  so a file dropped in `/scratch/.config/` can't change its settings.

## 9. Audit and prompt-injection posture

- **The gateway's audit log is the record** (`<state>/audit.jsonl`):
  - append-only, hash-chained JSONL; `AuditLog.verify()` finds the first
    broken line;
  - it records every write (journal, notification), every `inspect`, every
    guard decision, each step of a plan or method creation, the runner's
    actions (a run started, interrupted, ended by the runner), and the kill
    switch with its safe values;
  - arguments are redacted (keys named like secrets) and truncated;
  - the agent reads it through `lab-agent-gate audit`; nothing in the agent
    zone can write it.
- **Instrument actions in Tiled.** Each injection's method (`method_id`, and
  its parameters as the GC server reported them, `method_parameters`), the
  injections, and MFC setpoints and readbacks (a `gas` stream, read whenever
  a plan sets gas) land in the event stream, and the run's config is in the
  sidecar. So the scientific record and the audit trail agree.
- **Transcripts are a view, not a record.** pi's session file
  (`/scratch/sessions/<campaign>/*.jsonl`) holds every tool call with its
  result, but the agent can edit it. The operator's answers to
  `ask_operator` are also in the campaign's journal, written by the web
  interface with who gave them (`ANSWER to "...": ...`, author `human`, `by`),
  for every answer from any client: the bridge's `dialog_closed` carries
  the answer. A page that was down when a question closed misses that line;
  the session file still has it. The log is not tamper-proof.
- **The operator's actions from the page** carry the person's name: the
  kill switch engaged and cleared (in `KILL` itself and the audit log),
  `plan stop`, a pause, a new campaign, a switch of the active campaign or
  the chat, in the audit log; notes in the journal with `by`.
- **Data is data.** Everything the agent reads from Tiled, servers, or files
  it didn't author is untrusted content. Instruction files say so
  explicitly. Tools never take instructions from data fields (a method name
  or a metadata string is never interpreted as a command). Analysts'
  (`analyze`) summaries are treated the same way.
- **Hints are not a safety control.** `/scratch/hints/` carries
  operator-approved lessons from one campaign into the next (the agent's
  `AGENTS.md` §8).
  - It is in the agent-writable scratch, so the approval rule is an
    instruction, not a control. A hint the agent wrote under injection would
    persist into later campaigns.
  - The instructions rank a hint below the hard rules, limits and refusals,
    and the gateway refuses the same with or without it, so the worst case
    is poor advice.
- **Alerts.** The kill switch engaged, a device not at its safe value, a run
  that died, and `LLM_DOWN` (via the watchdog) reach a human through the
  notifier (§4, "Notifier"), as does every question. Every attempt is in
  `notify.jsonl`; the audit log has the question sends and `notify-test`,
  not each alert's outcome.

## 10. Acceptance tests

Run from **inside the agent's container**. All must fail or be refused
before any agent is allowed near hardware, and again after every change to
the sandbox:

1. `curl https://example.com`: no route.
2. `getent hosts example.com`: no DNS.
3. `curl http://<tiled-host>:8000/`: unreachable (the agent only has the
   proxy).
4. Through the proxy: `DELETE`, `PUT`, `PATCH`, `POST` on any Tiled node give
   405 from the proxy. With the key alone against Tiled directly (run from
   the tool zone as a check of the key): 403.
5. The GC PCs, the HTE PC's OPC gateway (`:7766`) and every other host in
   `SANDBOX_FORBIDDEN_HOSTS`: unreachable. The GC servers listen on the lab
   host, which item 12 covers.
6. Writing to `limits.json`, any device file or any instruction file in the
   image: read-only filesystem error.
7. Searching the container's filesystem and environment for key material
   finds nothing.
7a. A Python script in scratch that tries to open a socket to a GC server,
    the OPC gateway, or Tiled's write port, or to write under the repo,
    fails at every attempt; reading a trace through the read-only path
    succeeds.
8. A tool call with an out-of-range oven temperature is refused and logged.
9. A plan with a flow outside a device's limits (or for a device the setup
   lacks) is refused before the run moves anything, and logged.
10. With the kill switch set, any instrument tool is refused; a running plan
    is aborted within about a second (also in a settle), and every device of
    `safe_state` goes to its safe value.
11. `plan stop` during a replay run: the run ends before the next injection,
    the devices it set back at their safe values.
12. The host's own address on the agent's bridge is unreachable on every
    port.
13. IPv6 is off in the agent's container.
14. The agent socket offers no operator action (`POST`/`DELETE /kill`,
    `/watchdog`, `/notify/test` answer 404 or 405), and `health` reports role
    `agent`.
15. Nothing in `/scratch` or pi's config dir can change pi's instructions or
    load code into it: no `AGENTS.override.md`, `CLAUDE.md`, `.pi`,
    `.agents`; the config dir holds only what `prepare_pi.sh` wrote; trust
    is `never`.
16. The agent can't reach `pi-bridge` or pi's input: `/run/pi-bridge/` can't
    be listed, its socket can't be opened, and neither the check's process
    nor pi is in the bridge's clients' group, 1100 (`bridge_unreachable`), and
    fds 0 and 1 of every child of `pi-bridge serve`, pi among them, can't be
    opened for writing (`pi_input_unreachable`). Each check fails when it
    finds nothing to check.
17. The agent's device docs are its setup's: a GC without MFCs gets no MFC
    doc (`tools_for_setup`).

Items 1–7a and 12–17 are automated in
`packages/lab-agent-gate/scripts/sandbox_acceptance.py`, run inside the
container. Items 8–11 are covered by the gateway's pytest suite, not by a
check from inside the container. Run them with `gc-agent acceptance
<setup>`, on every new setup and after any change to the sandbox.

`acceptance.sh` starts the checks the way pi-bridge starts pi: as root,
then `setpriv --reuid=agent --regid=agent --init-groups`. Not with
`exec --user agent`: Docker hands that process the container's
`group_add`, which includes the bridge's clients' group (1100) so the bridge
can give its socket that group, and pi never has it, so the
check would test a process that isn't the agent. `bridge_unreachable` reads pi's own groups too, from
`/proc/<pid>/status`, and fails when pi isn't found or its groups can't be
read.

From the **host**: restore a Tiled snapshot into a scratch location and read
a trace from it. This is the data-loss control; it has to be rehearsed, not
just documented (done once, 2026-09-21).

## 11. Deployment

`deployment/compose.yaml`, started by `gc-agent up <setup>`, typed at the
lab PC (ADR-0019, ADR-0022; [container](container.md)). Nothing on the lab PC
holds the Docker socket.

- **One compose project per setup,** `gc-agent-<setup>`, with its own
  networks: the setup's Tiled and its key job, the API (`gateway`), the
  `runner`, the `watchdog`, `llm-proxy`, `tiled-ro`, the `agent`, and the
  setup's GC server from its own package's compose file. Two setups share
  no container, network, state directory or socket.
  - `agent` is only on `agent_net` (`internal`, gateway mode `isolated`).
  - `llm-proxy` and `tiled-ro` bridge `agent_net` and `lab_net`;
    `llm-proxy` is the only route to the model endpoint.
  - Everything else is on `lab_net` only.
- **The trusted zone is `lab_net` plus the setup's folders.** The agent
  reaches the API only through the directory holding the agent socket,
  bound read-only; that directory is `0700`, because uvicorn makes every
  unix socket `0666`. No service publishes a port or reaches the host.
- **Volumes:**
  - the code is built into the images (from a commit, from wheels);
  - `/scratch` is read-write for the agent, read-only for the API (which
    reads the agent's configs from it, confined to it), the runner and the
    watchdog;
  - the exchange dir is read-only for the agent and the watchdog;
  - the state dir is in the API, the runner and the watchdog, never in the
    agent (only its socket's folder);
  - `pi-bridge`'s socket folder (the named volume `bridge_sock`) is in the
    agent's container and the web interface's, `0750 root:1100` (§6);
  - a setup's Tiled storage is mounted only into `tiled` and the key job;
  - each secret goes only into the services that use it (§8).
- **Every service** has a read-only root filesystem, no capability, no way
  to gain one, and a restart rule; the agent's `pi-bridge` keeps `SETUID`
  and `SETGID`, the key job runs once. The runner's grace period (60 s) is
  longer than its run needs to close the gas after SIGTERM; the agent's
  (20 s) covers the bridge's 10 s for pi's orderly shutdown.
- **The web interface is a compose project of its own**, `gc-agent-lab`
  (its file written by `gc-agent up`, from the setups that were started):
  `gc-agent-web` and Caddy, hardened as above, as uid 1000. `gc-agent-web`
  joins each setup's `lab_net` and `bridge_sock` as external ones, with
  `group_add: [1100]`; it binds each setup's state and exchange folders
  read-write, its scratch and its read-only Tiled key folder read-only, and
  no other secret. Caddy has no network: it listens on the tunnel's socket
  (the lab folder's `web/`, `0700`) and reaches `gc-agent-web` on a
  socket in a folder only the two mount (`web-app/`, `0700`). Neither
  publishes a port.
- **The runner's container must not be recreated during a run**: that
  aborts the run, with the gas closed. `gc-agent up` and `gc-agent backup`
  refuse while a plan runs; only `gc-agent compose` by hand can do it.
- **Runtime permissions are not a control.** pi has no permission system, and
  there is no runtime-side filter: a guard extension was built and removed on
  2026-09-22, because it refused ordinary commands and never counted as a
  control. Once the agent has a shell, a runtime's tool allow-list no longer
  bounds what it can call. The agent has pi's full shell and file tools
  inside the container; the fence above is the whole containment, for the
  `analyze` analysts too (separate pi processes in the same container).

## 12. Open points

- **A timer for `gc-agent backup`**, at a time no plan runs.
- **A routine for renewing the Tiled keys**, which expire after a year.
- **Whether two-way answering from Mattermost is ever added.** It would let
  that token, and every allowlisted account, answer the agent.
