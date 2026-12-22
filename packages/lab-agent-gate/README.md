# lab-agent-gate

The trusted tool zone of the agentic GC system: a small HTTP-over-unix-socket
gateway, the `lab-agent-gate` CLI the agent calls, and a Python client library.

Design: [`docs/agent/overview.md`](../../docs/agent/overview.md),
[`docs/agent/gateway.md`](../../docs/agent/gateway.md) and
[`docs/agent/safety.md`](../../docs/agent/safety.md).

```bash
uv run pytest                    # from this directory
uv run gc-agent serve <setup>      # a setup's gateway, on its agent socket
uv run gc-agent runner <setup>     # a setup's runner: starts each plan as a process of its own
uv run lab-agent-gate serve      # development only: a gateway without a setup, from the env file, no plans
uv run lab-agent-gate --sock /srv/gc-agent/data/<setup>/state/agent-socket/agent.sock health
```

In a setup's compose project (`deployment/compose.yaml`,
`docs/agent/container.md`) the API is the `gateway` service and the runner
the `runner` service, both on `lab_net`.

The socket defaults to `<state>/agent-socket/agent.sock`; `serve` makes its
directory `0700`, and the agent container mounts only that directory. There
is no operator socket (since 2026-09-22): the operator's commands
(`gc-agent kill|journal|status|notify-test <setup>`) run on the host,
directly on the setup's state directory, which the agent's container never
sees.

A setup's state is the lab folder's `data/<setup>/state/`, its secrets are
in `secrets/` (`0700`; the layout: `docs/agent/gateway.md`).
Neither is mounted into the agent container as a whole: it gets only `<state>/agent-socket/` and the exchange dir
(both read-only); each other service gets only the secrets it uses, one
bind each (safety doc §8).

## Talking to the agent

The agent runs in the `agent` service of `deployment/compose.yaml`, where
`pi-bridge` holds pi in RPC mode for the setup's active campaign (ADR-0020).
Every way in is a client of the bridge; none attaches to pi itself.

```bash
gc-agent chat <setup>                            # the terminal chat, beside the page; /quit leaves pi running
gc-agent journal <setup> "changed the septum 14:10"   # a note the agent reads on its next turn
gc-agent kill <setup> --engage                   # every device of safe_state to its safe value, every
                                                 # instrument action refused (exit 4: a device not
                                                 # confirmed safe); `kill all --engage` for every setup
```

The agent's questions are answered on the page or in any terminal chat; a
crashed pi is started again by the bridge on the same session file.

## LLM reverse proxy

The agent's only route to the models (safety doc §4). Forwards only `POST
/v1/chat/completions` (so a key reaches no other path on a backend's host).
The request names a model by its short name from the lab folder's `models.toml`
(`lab_agent_gate/llm_config.py`; `deployment/README.md`, "Models"); a
name not in it is refused and never sent. For a known name the proxy puts in
the backend's model id, the model's routing and the backend's key, from a
file the agent never sees (`LLM_PROXY_KEY_DIR/<backend>`), and sends it to
that backend. It logs the name, backend, sizes and status only, and writes
`<state>/llm-proxy/LLM_DOWN` while a backend has `LLM_PROXY_FAIL_N`
consecutive failures, one line per backend.

`gc-agent compose-env` gives the proxy its view of the file
(`LLM_PROXY_MODELS`) and the agent its own (`LAB_AGENT_GATE_MODELS`: the
names, no url, id or routing), from which `lab-agent-gate pi-config` writes
pi's `models.json` and `settings.json`. `gc-agent check-models` asks each
backend whether it serves the file's model ids.

For a setup, the configuration is the lab folder (`/srv/gc-agent`, listed
in `deployment/README.md`). The development gateway
(`lab-agent-gate serve`, `dev/local_agent.sh`) reads its environment instead,
and the file named by `LAB_AGENT_GATE_ENV_FILE` if that is set (there is no
default file), `KEY=VALUE` lines; real environment variables override it.
The state and secrets folders have no default: unset, it refuses. Paths and
URLs only, never secrets:

```
# the file named by LAB_AGENT_GATE_ENV_FILE
LAB_AGENT_GATE_SECRETS_DIR=<a folder of yours>/secrets
LAB_AGENT_GATE_STATE_DIR=<a folder of yours>/state
LAB_AGENT_GATE_TILED_URI=http://<tiled-host>:8000      # + secret `tiled_ro_key` (read-only); enables `inspect`
LAB_AGENT_GATE_EXCHANGE_DIR=<a folder of yours>/exchange
LAB_AGENT_GATE_NOTIFIER=mattermost                 # or null (the default): records only
LAB_AGENT_GATE_MATTERMOST_URL=https://<server>:<port>   # + secret `mattermost_bot_token`
LAB_AGENT_GATE_MATTERMOST_USER=<username>          # the one user the bot sends direct messages to
```

The notifier sends questions (with the agent's text, within the limits in
`notify.py`) and alerts as a bot's direct message to that one user; the
agent never learns where they go (`docs/agent/safety.md` §4,
"Notifier"). `gc-agent notify-test <setup>` on the host checks it.

`plan` and `method` need a setup (`setups/<setup>/`: its GC device file,
MFC device files with their limits, safe values, plans) and the lab folder
(its Tiled, the writer key), and the gateway started as
`gc-agent serve <setup>` (the `gateway` service, `deployment/README.md`). The agent names none
of them, which is what keeps a config from pointing the gateway at another
instrument. Plans live in `src/lab_agent_gate/plans/` (one module each);
the runner, which does everything around a plan, in
`src/lab_agent_gate/instrument/runner.py` (ADR-0013).

### Adding a plan

A plan is ordinary Bluesky code: one module in `src/lab_agent_gate/plans/`
with one `Plan` subclass, and its name in the `plans:` list of each setup
that offers it. The registry finds it; `plan list`, `plan describe` and the
CLI follow. It opens its run, sets what it sets, injects with `ctx.inject`
(which runs the gateway's check before each injection) and closes the run.
The runner does the rest: the checks before the run, the kill switch while
it runs, the devices back to their safe values afterwards, the records.

```python
class FlowSeries(Plan):
    """One injection per N2 flow, after a settle."""

    name = "flow-series"

    class Config(PlanConfig):
        method: str
        flows: list[float] = Field(min_length=1)
        settle_s: float = Field(ge=0)

    examples = [{"campaign": "C1", "method": "M_A", "flows": [10, 20], "settle_s": 600}]

    def methods(self, cfg): return [cfg.method]
    def vials(self, cfg): return [None]

    def check_rig(self, rig, cfg):            # refused before anything moves
        for flow in cfg.flows:
            rig.devices["N2_mfc"].check_value(flow)

    def run(self, ctx, cfg):
        uid = yield from ctx.open_run({"plan_name": self.name})
        for flow in cfg.flows:
            yield from bps.mv(ctx.rig.devices["N2_mfc"], flow)
            yield from bps.sleep(cfg.settle_s)
            yield from ctx.inject(cfg.method)
        yield from ctx.close_run()
        return uid
```

`plans/_gas.py` has the gas pieces the built-in plans use (`Gas`,
`check_flows`, `set_flows`, `read_flows`, `off_after`).

The agent's instrument commands:

```bash
lab-agent-gate method list | show NAME | create --config m.json   # make methods up front
lab-agent-gate plan list | describe NAME                         # the setup's plans, their configs
lab-agent-gate plan injections --config c.json
lab-agent-gate plan status
```

Every run leaves `runs/<campaign>/<tag>.log` and `.json` (sidecar) in the
exchange dir. The agent reads them there, and so can you, live:
`tail -f $LAB_AGENT_GATE_EXCHANGE_DIR/runs/<campaign>/<tag>.log`. The runner's
log (`gc-agent runner`) has the same lines for every run: each run is a process
the runner starts, so the gateway (`serve`) can be stopped or restarted during
a run without touching it.

```bash
uv run gc-agent check-models                          # every model id served by its backend
uv run lab-agent-gate llm-proxy --host 127.0.0.1 --port 8080   # with LLM_PROXY_MODELS, LLM_PROXY_KEY_DIR
curl -s localhost:8080/health                       # failures per backend
```

pi is then pointed at `http://127.0.0.1:8080/v1` with a dummy key
(`lab-agent-gate pi-config <dir> --base-url http://127.0.0.1:8080/v1`;
`dev/local_agent.sh` does all of this).

## Read-only Tiled proxy (`tiled-ro`)

The agent's read-only way into Tiled (safety doc §5). Forwards GET and HEAD
with the `agent-ro` key from `TILED_RO_KEY_FILE` (default
`<secrets>/tiled_ro_key`, `TILED_API_KEY=<key>`); every other method is 405
and never reaches Tiled. It sets `X-Forwarded-Host`, so the links Tiled puts
in its responses lead back through the proxy. The agent's client sends the
placeholder key `injected_by_tiled_ro` (without a key the Tiled client asks
for a login). How the agent uses it: `agent-instructions/tools/tiled.md`.

```bash
TILED_RO_UPSTREAM=http://localhost:8000 uv run lab-agent-gate tiled-ro --port 8081
curl -s -o /dev/null -w '%{http_code}\n' localhost:8081/api/v1/metadata/          # 200
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE localhost:8081/api/v1/metadata/x   # 405
```
