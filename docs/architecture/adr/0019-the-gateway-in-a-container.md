# ADR-0019: The gateway in a container, and the lab network as the trusted zone

Accepted 2026-11-13. The lab folder's paths, images from a commit and `up`
refusing while a plan runs: 2026-11-17 (ADR-0022).

## Decision

1. **Every part of a setup is a service of the setup's compose project**,
   `gc-agent-<setup>` (`deployment/compose.yaml`, plus the setup's GC server
   from its own package, e.g. `packages/gc-sim/compose.yaml`): the setup's
   Tiled and its key job, the API (`gateway`), the `runner`, the
   `watchdog`, `llm-proxy`, `tiled-ro` and the `agent`. Each has a restart
   rule; the start order comes from health checks and `depends_on`.
2. **The trusted zone is `lab_net` plus the setup's folders.** The API, the
   runner (and the runs, its children), the watchdog, Tiled and the GC
   server are on `lab_net` only, never on `agent_net`. `llm-proxy` and
   `tiled-ro` are the only services on both.
3. **The agent reaches the API through the agent socket's folder alone**,
   bound read-only into its container, as before. Its network stays
   `internal` with gateway mode `isolated`.
4. **Nothing in the project publishes a port**, and no service reaches the
   host (`extra_hosts`). A setup's Tiled and GC server are reached by
   service name (`http://tiled:8000`, `http://gc-sim:8031`).
5. **Each secret is bound only into the services that use it**: the
   writer key into the runner, the read-only key into the API and
   `tiled-ro`, the Mattermost token into the API, the runner and the
   watchdog, the LLM keys into `llm-proxy`, Tiled's own `server.env` into
   Tiled and the key job. The API's, the runner's and the watchdog's
   secrets folder is an empty `tmpfs` with only those files bound into it.
6. **The containers see the lab folder's paths**: its folders are bound at
   the same absolute paths, `GC_AGENT_LAB` names it, and `HOME` is `/tmp`.
7. **The image is the pinned code.** It records the commit it was built
   from (`GC_AGENT_IMAGE_CODE`, "dev" for a dev build); `gc-agent up`
   gives the services the code it started them for (`GC_AGENT_CODE`), and
   `gc-agent serve` and `runner` refuse a mismatch (ADR-0022; until step
   4a, `build.sh` and `CODE_REF`).
8. **The fence is tested on the rendered config** (`tests/test_compose.py`,
   `docker compose config`, no daemon): the networks, the ports, every
   secret's mounts, the hardening of every service and its two named
   exceptions, the start order, the runner's stop grace.

## Why

- **The host is no longer the trusted zone.** On the lab PC nothing runs as a person's account; the setup's services and
  folders are the zone. In a container the API holds only the secrets it
  uses, where on the host it could read the whole secrets folder, the
  Tiled admin password and the LLM keys included.
- **Nothing is started by hand after a reboot.** Every service has a
  restart rule and a health check; there is no tmux, no start order to
  remember and no Tiled on a host port.
- **Restarts became routine, and are safe** because of ADR-0018: the API
  holds no run, and SIGTERM to the runner aborts the run with the gas
  closed. `KILL_DEADLINE_S` (15 s) and `END_GRACE_S` (2 s) are inside the
  runner's `stop_grace_period` of 60 s, a margin the fence test checks.
- **Service names instead of addresses.** The setup's Tiled and GC server
  need no port on the host, so nothing else on the PC (the
  agent of another setup, for one) can reach them, and the agent's
  acceptance checks can name them as forbidden.

## Costs

- **The runner's container must not be recreated while a plan runs.** A
  changed setting followed by `up` recreates it, and
  that aborts the run: the gas is closed, the run is lost. `gc-agent up`
  refuses while a plan runs.
- **uid 1000.** The containers run as the operator's uid on this PC, which
  is what lets them into the `0700` folders. A lab whose operator has
  another uid needs a service account for the lab folder.
- **One setup per state mount.** A setup's containers see only that setup's
  state, so `GatewayConfig.setups_with_campaign`, which looks for the same
  campaign in other setups' folders, finds none inside a container.
- **A Mattermost token file must exist** for the bind, even with the null
  notifier (an empty file is enough).
- **The kill switch from the host** still writes the state folder directly
  (`gc-agent kill <setup> --engage`), as the operator, on the host.

## Not chosen

- **The gateway on the host**, with only the sandbox in
  compose. The API could read every secret on the host, everything had to be
  started by hand after a reboot, and the setup's Tiled had to be on a host
  port for `tiled-ro` to reach it.
- **A container per plan**, started by a service that holds the Docker
  socket. It would give the agent a path, through the
  gateway, to root on the PC, and a run that dies would have to be noticed
  from outside. The runner starts each run as its own child instead
  (ADR-0018).
- **The whole secrets folder in each tool-zone service**, as the host
  gateway read it: simpler mounts, but every service would hold Tiled's
  admin password and the LLM keys.

"Nothing on the lab PC holds the Docker socket" is ADR-0022, with the
`gc-agent` commands that need Docker.
