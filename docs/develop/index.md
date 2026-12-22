# Developing GC-agent

This page is for anyone who changes GC-agent's code: how the repository is
laid out, how to get one environment for every package, how to run the
tests, the frontend and the docs, how the container images are built, and
the rules the code follows. It assumes a Linux PC with git; Docker is
needed only to build images and run a setup, never for the tests.

## The workspace

The repository is one uv workspace
([ADR-0001](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0001-uv-workspace.md)): eight packages under
`packages/`, one lock (`uv.lock`), one environment. The root
`pyproject.toml` is virtual (`package = false`): it lists the members and
holds the shared test settings, and is not a package itself. Every package
needs **Python 3.13**. **uv is the only tool**: `uv sync`, `uv run`,
`uv lock`, never pip.

```bash
git clone https://github.com/MyonicS/gc-agent.git gc-agent
cd gc-agent
uv sync --all-packages                 # one .venv with every package, editable, and the test tools
uv run gc-agent --help
```

A package depends on another through a `workspace = true` source, never a
git URL, so an edit in one package is seen by every package that uses it
without a reinstall. What each package does and how they depend on each
other: [The packages](../reference/packages.md).

A version conflict in one member is a conflict for all; that is the cost of
one lock.

To run `gc-agent` from anywhere, link the wrapper script into your `PATH`
once. It runs `uv run gc-agent` in the checkout it lives in:

```bash
ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent
```

## The repository

| Path | What is in it |
|---|---|
| `packages/` | the eight packages ([The packages](../reference/packages.md)) |
| `deployment/` | `Dockerfile` (both images), `compose.yaml` (a setup's services), `caddy/` (the page's web server), `tiled/` (a setup's own Tiled and its keys), `pi/` (pi's version, locked), the `gc-agent` wrapper, `acceptance.sh` and `e2e.sh`, and `README.md`, the operator's guide to the lab PC |
| `setups/` | example setups: `sim-gc` (the simulated GC), `bran` (an on-line gas GC with MFCs), `liquid-gc` (a liquid-injection GC with an autosampler); `README.md` and `limits.md` describe the files |
| `docs/` | this site (Zensical), the ADRs in `docs/architecture/adr/`, the design of the agent and its fence in `docs/agent/` |
| `mkdocs.yml` | the site's configuration |
| `pyproject.toml`, `uv.lock` | the workspace and its lock |
| `AGENTS.md` | the rules for a coding agent that works on this repository |
| `README.md` | the front page |

Two different `AGENTS.md` files matter, and they are easy to confuse:

| File | For whom |
|---|---|
| `AGENTS.md` at the root | a coding agent (Claude Code, pi, others) that *develops* GC-agent |
| `packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/AGENTS.md` | the GC agent that *runs* campaigns ([What the agent is told](../reference/agent-instructions.md)) |

## The tests

One command from the root runs every package's suite:

| Command | What it runs |
|---|---|
| `uv run pytest` | every suite, in 8 processes (pytest-xdist), in about 30 s; skips the `slow` and `browser` tests |
| `uv run pytest packages/<package>` | one package's suite |
| `uv run pytest -n0 path/to/test_file.py` | one file, in this process; add `--pdb` for the debugger |
| `uv run pytest -m slow` | the tests that start a real server for a while |
| `uv run pytest -m browser` | the walk-through of the web interface in a browser |

Each suite also runs from its own package folder (`cd packages/gc-ophyd &&
uv run pytest`). Test file names are unique across the whole repository,
because the suites share one run; keep them so.

**Nothing has to be configured for the tests**, and your lab's setups don't
matter to them: they use fixed setups of their own
(`packages/lab-agent-gate/tests/setups/`). You can change or delete the
examples in `setups/` and every test still passes; `test_example_setups.py`
checks that the ones that are there load. Keep `setups/sim-gc`, which
`gc-agent init` copies. The tests check GC-agent's code, not your
instrument: to check a setup of your own, use `gc-agent doctor <setup>` and
[First checks](../lab/first-checks.md).

No test reaches an instrument, a running service or the Docker daemon.
They use stand-ins: a fake ChemStation macro for the GC server, a replayed
Agilent run (`ReplayGCClient`) for the GC device, Tiled in the test process,
simulated MFCs, a fake pi and a fake bridge. The compose tests render
`docker compose config`, which needs the Docker Compose plugin but not the
daemon; without the plugin they are skipped.

**What `-m slow` needs.** Two kinds of test are slow. One starts a real
multi-user Tiled server from the environment, offline, in a temporary
folder. The other runs the real pi behind `pi-bridge` with a scripted model
(no real model is called). pi must be installed at the exact version the
agent's image locks (`deployment/pi/package-lock.json`); the test finds it
through `PI_PACKAGE` (its package folder) or `npm root -g`, and is skipped
otherwise.

**What `-m browser` needs.** Playwright's Chromium and the system libraries
it needs, pi as for `-m slow`, and the frontend's packages:

```bash
uv run playwright install chromium-headless-shell
(cd packages/gc-agent-web/frontend && npm ci)
uv run pytest -m browser
```

The walk-through builds the page itself (`npm run build`), then runs one
campaign from start to end as the operator sees it, against the real bridge,
runner and run code, a replayed GC and an in-process Tiled.

**The TypeScript tests** run with Node's own test runner. Node 22 (the
version in the image) runs the `.ts` files directly, with no build step:

```bash
(cd packages/gc-agent-web/frontend && npm test)                    # the page's logic
(cd packages/lab-agent-gate/pi-extensions && node --test test/*.test.ts)   # ask_operator, the subagents
(cd packages/pi-bridge/chat && node --test test/*.test.ts)         # the terminal chat
```

**On GitHub**, `.github/workflows/tests.yml` runs all of these on every push
to `main` and every pull request, and `docs.yml` builds this site and
publishes it from `main`. They use stand-ins only: no instrument, no model,
no secret.

**Lint and types.** `gc-automation`'s `pyproject.toml` configures ruff (line
length 100) and mypy (strict); the other Python packages configure neither.
The frontend type-checks with `npm run check` (`tsc --noEmit`).

## The web interface's frontend

The page is React and TypeScript, built with Vite, in
`packages/gc-agent-web/frontend/`. Its scripts (`package.json`):

| Command (in `frontend/`) | What it does |
|---|---|
| `npm ci` | installs the exact versions in `package-lock.json` |
| `npm test` | the logic's tests (`node --test test/*.test.ts`) |
| `npm run check` | type-checks (`tsc --noEmit`) |
| `npm run build` | builds the page into `dist/` |

There is no script for a dev server of the page against a live backend: to
see a change on a running setup, build the image (below) and start the setup
again. The image's build installs the packages with `npm ci`, deletes
the tests, and runs `vite build`; only the built files go into
the image, where `gc-agent-web` serves them. Nothing is loaded from the
internet at run time.

## Running parts without a setup

These are for development on your own PC. None of them is a sandbox.

| What | How |
|---|---|
| The GC server without an instrument | `uv run python packages/gc-automation/scripts/fake_chemstation.py /tmp/gc_comm --run-seconds 15`, then `GC_COMM_DIR=/tmp/gc_comm GC_SETTLE_INTERVAL=1 GC_DONE_POLL=1 uv run python -m uvicorn gc_automation.server:build_default_app --factory --port 8000` (`packages/gc-automation/SERVER.md`) |
| The simulated GC | `uv run gc-sim serve --limits setups/sim-gc/limits.json` (on `127.0.0.1:8031`) |
| The simulator in a notebook | `packages/gc-sim/notebooks/demo.ipynb` |
| The agent on your PC | `packages/lab-agent-gate/dev/local_agent.sh [campaign] [--no-pi]`, and `--stop` to stop its services: starts the LLM proxy and a gateway, then pi in a work folder. Needs a lab folder with `models.toml` and its keys (`gc-agent init`), pi on `PATH`, and `uv sync --all-packages` |
| The dashboard | `uv run gc-dash` |

!!! danger "`local_agent.sh` has no sandbox"
    pi runs any command it likes, as you, with your network and your
    files. Never use it against real hardware or with instrument routes
    configured. A setup's containers are the only place an agent may
    reach an instrument.

## Building the images

A setup runs in containers built from one commit of this repository. Build
them with the `gc-agent` command, never with `docker build .`:

```bash
gc-agent build <setup>          # the commit in setup.yaml's code:, or HEAD
gc-agent build <setup> --dev    # the working tree as it is, uncommitted edits included
gc-agent up <setup> --dev       # build what is missing or changed, and start the setup
```

| | Normal build | Dev build (`--dev`) |
|---|---|---|
| Build context | `git archive` of the setup's `code:` (a tag or commit), or of `HEAD` | the working tree: tracked files with their edits, and new files git does not ignore |
| Image tags | `gc-agent:<first 12 characters of the commit>`, and `gc-sim:<the same>` for a setup whose GC server is the simulator | `gc-agent:dev` (and `gc-sim:dev`) |
| Rebuilt by `up` | when Docker lacks the image | when the files changed (the image's label `gc-agent.dev-context` holds a hash of them) |
| Refused | | on a setup pinned with `code:` |

A dev build is marked "dev build" in `gc-agent status`, and a fresh start
refuses one. `up --dev` also takes the settings as they are, uncommitted
edits included; without `--dev`, `up` refuses uncommitted settings. Either
way `up` is refused while a plan runs, because recreating the runner
aborts the run.

The images (`deployment/Dockerfile`) hold each package installed from its
wheel, pi from `deployment/pi/package-lock.json`, and the built page; no
source tree, tests, docs or notebooks. `gc-agent` holds every package but
`gc-sim`; `gc-sim` adds it. Docker is called as `docker` if you are in the
`docker` group, otherwise as `sudo docker`; nothing else runs as root.
Building needs a lab folder with the setup in it: see
[Install the lab PC](../lab/install.md) and [The `gc-agent` command](../reference/command.md).

On a running setup, two scripts check the agent's container:
`deployment/acceptance.sh <setup>` runs the sandbox checks and
`deployment/e2e.sh <setup>` runs one pi turn through the LLM proxy on
`models.toml`'s test model ([First checks](../lab/first-checks.md)).

## Building the docs

The site is built with [Zensical](https://zensical.org), the successor of
Material for MkDocs, in Material's look (its `classic` variant). It reads
`mkdocs.yml`; the pages are in `docs/`:

```bash
uv run --group docs zensical serve    # http://localhost:8000, reloads on save
uv run --group docs zensical build    # into site/ (ignored by git)
```

Diagrams are Mermaid code blocks (`mermaid` as the block's language), never ASCII art. The colours (the Max
Planck Society's green and its tints, light and dark) are in
`docs/stylesheets/mpg.css`. The internal spec files and build plans are
excluded from the site.

## Conventions

- **Straightforward, readable code.** This is lab code that others
  maintain. Match the surrounding style; no clever tricks.
- **Safety code refuses by default.** The kill switch, the device limits,
  the method limits, a setup's checks and the sandbox never gain a fallback
  that proceeds. The agent runtime's own
  permissions are not a safety control ([The safety model](../concepts/safety.md)).
- **Secrets never enter the repository or the agent's container.**
- **Tiled:** write with the writer key, read with read-only keys, never use
  the admin login in code, never read or print a key.
- **Bluesky, ophyd and Tiled are niche libraries:** check their APIs
  against their documentation
  ([Bluesky](https://blueskyproject.io/bluesky/),
  [ophyd](https://blueskyproject.io/ophyd/),
  [Tiled](https://blueskyproject.io/tiled/)), not memory.
- **Nothing in development reaches a real instrument.** The tests use
  stand-ins; never run a development tool against a setup's hardware.
- **Decisions that are hard to reverse get an ADR** in
  `docs/architecture/adr/`: Decision, Why, Costs, Not chosen. ADRs are
  append-only; a new one supersedes an old one
  ([Architecture decision records](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/README.md)).
  Everyday decisions that are easy to change don't need one.
- **A new workspace package** needs its folder in the root
  `pyproject.toml` (`members`, `[tool.uv.sources]` and, for its tests,
  `testpaths`) and a line in `deployment/Dockerfile`, which a test checks.

## Where a change goes

| To add | Start at |
|---|---|
| A plan the agent can choose | one module in `packages/lab-agent-gate/src/lab_agent_gate/plans/` with a `Plan` subclass, and its name in a setup's `plans:` ([Plans](../reference/plans.md)) |
| A device type | an ophyd class and its YAML loader, then an entry in `DEVICE_CLASSES` in `lab_agent_gate/instrument/devices.py`; only listed classes can be named in a device file ([Gas devices](../lab/gas.md)) |
| Another kind of GC | a server that answers the GC server's HTTP API ([Connect another GC](../lab/other-gc.md), [The GC server's API](../reference/gc-server-api.md)) |
| A method check for a setup | the setup's `checks:` and `lab_agent_gate/instrument/checks.py` ([Limits and method checks](../lab/limits-and-checks.md)) |
| Something the agent is taught | `lab_agent_gate/agent-instructions/` or a setup's `gc/` skill ([What the agent is told](../reference/agent-instructions.md)) |
| A kind of subagent | a role file in `agent-instructions/roles/` and a line under `[roles]` in `models.toml` (`packages/lab-agent-gate/pi-extensions/README.md`) |
| A settings key | its loader (`lab.py`, `manifest.py` or `llm_config.py`), which is the only rulebook, and its entry in `settings_schema.py` for the page's form; a test fails when the two disagree ([lab.yaml and models.toml](../reference/settings.md)) |
