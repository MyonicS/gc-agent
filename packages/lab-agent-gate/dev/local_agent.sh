#!/usr/bin/env bash
# Run the agent locally WITHOUT the container: proxy + gateway + interactive pi.
#
# For development only. There is no sandbox here: pi runs any command it likes
# as you, with your network and your files. Never use this against real
# hardware or with instrument routes configured; the container is for that.
#
# Needs: the lab folder's models.toml with their keys in its secrets/llm/
#        ($GC_AGENT_LAB, default /srv/gc-agent; gc-agent init), pi on PATH,
#        `uv sync --all-packages` done. The state is in $WORK; no env file is read.
#
# Usage: dev/local_agent.sh [campaign-id] [--no-pi]
#   Starts the LLM proxy and both gateway sockets in the background (logs in
#   $WORK), seeds a campaign dir, then launches pi in $WORK/scratch with the
#   ask_operator extension and AGENTS.md. Ctrl-C / exit in pi leaves the services running;
#   `dev/local_agent.sh --stop` stops them.
set -euo pipefail
PKG="$(cd "$(dirname "$0")/.." && pwd)"
LAB="${GC_AGENT_LAB:-/srv/gc-agent}"
WORK="${LAB_AGENT_GATE_DEV_DIR:-$HOME/.local/state/gc-agent/dev}"
SOCK_DIR="/tmp/gcag-$(id -u)"           # short: AF_UNIX paths are limited to 108 chars
PORT="${LLM_PROXY_PORT:-8080}"
CAMPAIGN="${1:-dev}"

if [[ "${1:-}" == "--stop" ]]; then
  for f in "$WORK"/*.pid; do [[ -f "$f" ]] && kill "$(cat "$f")" 2>/dev/null && rm -f "$f"; done
  echo "stopped"; exit 0
fi

mkdir -p "$WORK" "$SOCK_DIR" "$WORK/scratch/campaigns/$CAMPAIGN" "$WORK/pi/extensions"
export LAB_AGENT_GATE_AGENT_SOCK="$SOCK_DIR/agent.sock" LAB_AGENT_GATE_ENV_FILE=/dev/null \
       LAB_AGENT_GATE_STATE_DIR="$WORK/state" LAB_AGENT_GATE_SECRETS_DIR="$LAB/secrets"

# The two views of models.toml that `gc-agent compose-env` gives the containers:
# the proxy's (by name: backend, id, routing) and pi's (the names).
VIEWS="$(cd "$PKG" && uv run --quiet python -c 'from lab_agent_gate import llm_config as c
from lab_agent_gate.lab import Lab
lab = Lab.here(); m = c.load(lab.models_file, lab.secrets_dir / "llm")
print(c.to_env_value(c.proxy_view(m))); print(c.to_env_value(c.agent_view(m)))')"
LLM_PROXY_MODELS="$(sed -n 1p <<<"$VIEWS")"
LAB_AGENT_GATE_MODELS="$(sed -n 2p <<<"$VIEWS")"
export LLM_PROXY_MODELS LAB_AGENT_GATE_MODELS LLM_PROXY_KEY_DIR="$LAB/secrets/llm"

start() {  # name, command...
  local name="$1"; shift
  if [[ -f "$WORK/$name.pid" ]] && kill -0 "$(cat "$WORK/$name.pid")" 2>/dev/null; then return; fi
  ( cd "$PKG" && nohup "$@" > "$WORK/$name.log" 2>&1 & echo $! > "$WORK/$name.pid" )
}
start llm-proxy uv run lab-agent-gate llm-proxy --port "$PORT"
start gate-agent uv run lab-agent-gate serve
for i in $(seq 1 40); do
  [[ -S "$LAB_AGENT_GATE_AGENT_SOCK" ]] \
    && curl -sf -m 2 "localhost:$PORT/health" >/dev/null && break
  sleep 0.25
done
curl -sf -m 5 "localhost:$PORT/health" >/dev/null || { echo "proxy not up, see $WORK/llm-proxy.log"; exit 1; }
[[ -S "$LAB_AGENT_GATE_AGENT_SOCK" ]] || { echo "gateway not up, see $WORK/gate-agent.log"; exit 1; }

# pi config: provider via the proxy, our extension, instruction files as
# context. $WORK persists, so drop old extension copies first (any name: the
# extensions were called gc-agent-* before the rename).
rm -rf "$WORK"/pi/extensions/*
cp -r "$PKG"/pi-extensions/lab-* "$WORK/pi/extensions/"
(cd "$PKG" && uv run --quiet lab-agent-gate pi-config "$WORK/pi" --base-url "http://127.0.0.1:$PORT/v1" \
  --campaign "$CAMPAIGN" > /dev/null)
cp "$PKG/src/lab_agent_gate/agent-instructions/AGENTS.md" "$WORK/scratch/AGENTS.md"
cp "$PKG/src/lab_agent_gate/agent-instructions/INCIDENTS.md" "$WORK/scratch/INCIDENTS.md"
mkdir -p "$WORK/scratch/tools" && cp "$PKG"/src/lab_agent_gate/agent-instructions/tools/*.md "$WORK/scratch/tools/"
[[ -f "$WORK/scratch/campaigns/$CAMPAIGN/problem.md" ]] || cat > "$WORK/scratch/campaigns/$CAMPAIGN/problem.md" <<'EOF'
# Problem (dev placeholder)
Separate N2, CH4 and CO2 from the calibration bottle in the shortest cycle time.
No instrument tools exist yet: plan and journal only.
EOF

cat <<EOF
services up:  proxy :$PORT   agent sock $LAB_AGENT_GATE_AGENT_SOCK
logs:         $WORK/*.log        stop: $0 --stop
kill switch:  touch $WORK/state/KILL   (no setup here: no plans run anyway)
EOF
[[ "${2:-}" == "--no-pi" ]] && exit 0

export PATH="$PKG/../../.venv/bin:$PATH" PI_CODING_AGENT_DIR="$WORK/pi" \
       LAB_AGENT_GATE_SOCK="$LAB_AGENT_GATE_AGENT_SOCK" LAB_AGENT_GATE_SCRATCH="$WORK/scratch" \
       LAB_AGENT_GATE_CAMPAIGN="$CAMPAIGN" LAB_AGENT_GATE_CAMPAIGN_DIR="$WORK/scratch/campaigns/$CAMPAIGN" \
       LAB_AGENT_GATE_ROLES_DIR="$PKG/src/lab_agent_gate/agent-instructions/roles"
cd "$WORK/scratch"
exec pi --session-dir "$WORK/scratch/sessions/$CAMPAIGN" -c \
  --skill "$PKG/src/lab_agent_gate/agent-instructions/skills/method-development" \
  --skill "$PKG/src/lab_agent_gate/agent-instructions/skills/gc-retention-models" \
  --skill "$PKG/src/lab_agent_gate/agent-instructions/skills/gc-resolution" \
  --skill "$PKG/src/lab_agent_gate/agent-instructions/skills/gc-scoring" \
  --skill "$PKG/src/lab_agent_gate/agent-instructions/skills/gc-experiment-design"
