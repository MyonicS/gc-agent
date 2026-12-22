# GC-agent's two images, from one file and one lock:
#
#   gc-agent   Python 3.13 with GC-agent's packages installed from wheels
#              (gc-sim left out), Node 22 and pi: the API, the runner, the
#              watchdog, llm-proxy, tiled-ro, the agent, the lab page and the
#              Tiled key job
#   gc-sim     the same, plus gc-sim's wheel: the simulated GC only
#
# Built by `gc-agent build` (and `gc-agent up`), never `docker build .`: the
# context is `git archive` of one commit, or with --dev the working tree's
# tracked and new, not-ignored files (lab_agent_gate/images.py). Either way
# nothing git ignores (.env, .venv, .claude, logs) reaches a build.
#
# The final images hold no source tree. They hold the installed packages
# (each a wheel: its code under src/ and the data files it declares, no
# tests, docs or notebooks), and, under /opt/gc-agent/, only the files named
# below that aren't Python, at their paths in the repo. Why: docs/agent/safety.md
# §6, §11 (the agent reads no tests, docs or earlier campaigns' results; gc-sim's
# fit is Bran's).

# pi is installed with npm in the official Node image and copied across below.
# deployment/pi/ pins pi and every dependency (package-lock.json): since 1.0
# pi ships no npm-shrinkwrap.json, so an unlocked install would float.
FROM node:22-bookworm-slim AS node
COPY deployment/pi/package.json deployment/pi/package-lock.json /opt/pi/
RUN cd /opt/pi && npm ci --ignore-scripts --omit=dev --no-audit --no-fund

# The lab page's frontend (packages/gc-agent-web/frontend): its packages from
# package-lock.json at their exact versions, then `vite build`. Only the built
# files go into the image, served by gc-agent-web.
# The tests are deleted before the build, so it can never take anything from them.
FROM node:22-bookworm-slim AS frontend
COPY packages/gc-agent-web/frontend/package.json packages/gc-agent-web/frontend/package-lock.json /build/
RUN cd /build && npm ci --ignore-scripts --no-audit --no-fund
COPY packages/gc-agent-web/frontend/ /build/
RUN cd /build && rm -rf test && npx vite build

# ---- the packages, built into a venv at its final path --------------------------

FROM python:3.13-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
# Bytecode is compiled now because the containers' filesystems are read-only.
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/gc-agent/venv
WORKDIR /src

# The third-party packages first, from the lock and the workspace's
# pyproject.toml files alone (uv's Docker guide, "intermediate layers"):
# this layer stays cached until one of them changes, so a change to our code
# rebuilds only our own wheels. Every member's dependencies, gc-sim's too.
# A new workspace member needs its line here (test_dockerfile.py checks it).
COPY uv.lock pyproject.toml /src/
COPY packages/gc-agent-web/pyproject.toml /src/packages/gc-agent-web/
COPY packages/gc-automation/pyproject.toml /src/packages/gc-automation/
COPY packages/gc-dash/pyproject.toml /src/packages/gc-dash/
COPY packages/gc-ophyd/pyproject.toml /src/packages/gc-ophyd/
COPY packages/gc-sim/pyproject.toml /src/packages/gc-sim/
COPY packages/lab-agent-gate/pyproject.toml /src/packages/lab-agent-gate/
COPY packages/ophyd-opc-devices/pyproject.toml /src/packages/ophyd-opc-devices/
COPY packages/pi-bridge/pyproject.toml /src/packages/pi-bridge/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-install-workspace --no-dev --frozen
COPY . /src

# Our own packages, each built into a wheel and installed from it
# (--no-editable), at the lock's versions: the venv then needs nothing in /src.
FROM build AS venv-gc-agent
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-install-package gc-sim --no-editable --no-dev --frozen

FROM build AS venv-gc-sim
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --all-packages --no-editable --no-dev --frozen

# ---- what both images share ------------------------------------------------------

FROM python:3.13-slim-bookworm AS base

# jq, file, less: small tools for the agent's shell. fd-find, ripgrep: pi's
# find/grep tools, which it would otherwise try to download at startup (no
# route out here).
RUN apt-get update \
 && apt-get install -y --no-install-recommends jq file less fd-find ripgrep \
 && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /opt/pi /opt/pi
RUN ln -s /opt/pi/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js /usr/local/bin/pi

# uid 1000 matches the operator on the host, so files in the bound folders
# belong to the same uid inside and out. The agent's container starts as root
# (pi-bridge), which runs pi as this user; every other service runs as it from the start.
RUN useradd --uid 1000 --no-create-home --home-dir /scratch agent
# The bridge's clients (the lab page's backend, gc-agent-web, through
# group_add): pi-bridge gives its socket this group. No user is ever a member:
# pi starts with the agent user's groups (setpriv --init-groups), so pi and
# the agent's commands can't open the socket (test_bridge_campaigns.py and bridge_unreachable check it).
RUN groupadd --gid 1100 bridge-clients

# The built page (gc-agent-web's default --static).
COPY --from=frontend /build/dist /opt/gc-agent-web/static

# The files that aren't Python, by name, at their paths in the repo, owned by
# root: no container can change them. The chat imports the question's rules
# from lab-agent-ask (../../lab-agent-gate/...), so the two keep their places.
# GC_AGENT_FILES tells pi-bridge's chat where they are (pi_bridge/chat.py).
#   pi's extensions, which prepare_pi.sh copies into pi's config at each start
COPY --from=build /src/packages/lab-agent-gate/pi-extensions/lab-agent-ask/ /opt/gc-agent/packages/lab-agent-gate/pi-extensions/lab-agent-ask/
COPY --from=build /src/packages/lab-agent-gate/pi-extensions/lab-subagents/ /opt/gc-agent/packages/lab-agent-gate/pi-extensions/lab-subagents/
#   the terminal chat (`pi-bridge chat`), without its tests
COPY --from=build /src/packages/pi-bridge/chat/chat.ts /src/packages/pi-bridge/chat/draw.ts /src/packages/pi-bridge/chat/logic.ts /src/packages/pi-bridge/chat/package.json /opt/gc-agent/packages/pi-bridge/chat/
#   pi's config and instructions, rebuilt before every start of pi (pi_bridge/pi.py)
COPY --from=build /src/deployment/prepare_pi.sh /opt/gc-agent/deployment/
#   the Tiled key job (the tiled-keys service)
COPY --from=build /src/deployment/tiled/make_keys.py /src/deployment/tiled/check_keys.py /opt/gc-agent/deployment/tiled/
#   the sandbox's acceptance check and the agent's end-to-end check
#   (deployment/acceptance.sh, e2e.sh), run in the agent's container
COPY --from=build /src/packages/lab-agent-gate/scripts/sandbox_acceptance.py /opt/gc-agent/packages/lab-agent-gate/scripts/
COPY --from=build /src/packages/lab-agent-gate/e2e/run_e2e.sh /src/packages/lab-agent-gate/e2e/summarize.py /opt/gc-agent/packages/lab-agent-gate/e2e/

# LANG: a UTF-8 locale, for pi and for `pi-bridge chat`, which draws °, — and
# the rest. C.UTF-8 is built into glibc, no locales package needed. HOME is
# the agent's; compose sets /tmp for every other service (nothing reads ~;
# deployment/compose.yaml).
ENV PATH=/opt/gc-agent/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    GC_AGENT_FILES=/opt/gc-agent \
    HOME=/scratch \
    LANG=C.UTF-8

# ---- the two images ----------------------------------------------------------------

# GC_AGENT_IMAGE_CODE: the commit the image was built from (its full hash), or
# "dev" for a build of the working tree. `gc-agent serve` and `runner` compare
# it with GC_AGENT_CODE, the code `gc-agent up` started the setup for
# (gc_agent.pinned_code).

FROM base AS gc-agent
COPY --from=venv-gc-agent /opt/gc-agent/venv /opt/gc-agent/venv
# The agent's instructions are lab-agent-gate's package data; pi, its
# extensions and prepare_pi.sh read them at this fixed place.
RUN ln -s /opt/gc-agent/venv/lib/python3.13/site-packages/lab_agent_gate/agent-instructions /opt/gc-agent/agent-instructions \
 && test -f /opt/gc-agent/agent-instructions/AGENTS.md
ARG GC_AGENT_CODE=dev
ENV GC_AGENT_IMAGE_CODE=$GC_AGENT_CODE
LABEL org.opencontainers.image.revision=$GC_AGENT_CODE
USER agent
WORKDIR /scratch

FROM base AS gc-sim
COPY --from=venv-gc-sim /opt/gc-agent/venv /opt/gc-agent/venv
RUN ln -s /opt/gc-agent/venv/lib/python3.13/site-packages/lab_agent_gate/agent-instructions /opt/gc-agent/agent-instructions \
 && test -f /opt/gc-agent/agent-instructions/AGENTS.md
ARG GC_AGENT_CODE=dev
ENV GC_AGENT_IMAGE_CODE=$GC_AGENT_CODE
LABEL org.opencontainers.image.revision=$GC_AGENT_CODE
USER agent
WORKDIR /scratch
