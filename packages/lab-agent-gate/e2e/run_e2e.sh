#!/usr/bin/env bash
# End-to-end check of pi in the sandbox against the real model:
# pi starts with our extension (lab-agent-ask), the fence refuses, the
# gateway answers.
#
# Prerequisites (see ../README.md):
#   - the LLM proxy running:   lab-agent-gate llm-proxy --port 8080
#   - the agent gateway running on a SHORT socket path (AF_UNIX limit is 108 chars):
#       LAB_AGENT_GATE_STATE_DIR=... LAB_AGENT_GATE_AGENT_SOCK=/tmp/gcag/agent.sock \
#       lab-agent-gate serve
#   - pi installed; this script writes pi's config for the proxy
#     (`lab-agent-gate pi-config`) from LAB_AGENT_GATE_MODELS, which the agent
#     container sets (elsewhere: take it from `gc-agent compose-env <setup>`)
#
# Env:
#   E2E_MODEL       a model name from models.toml (default: its `test` model;
#                   neither set: refused, never the start model)
#   E2E_PROXY_URL   proxy base (default http://127.0.0.1:8080/v1)
#   LAB_AGENT_GATE_SOCK   agent socket (required)
#   E2E_DIR         work dir (default: a temp dir)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PROXY="${E2E_PROXY_URL:-http://127.0.0.1:8080/v1}"
: "${LAB_AGENT_GATE_SOCK:?set LAB_AGENT_GATE_SOCK to the agent socket}"
: "${LAB_AGENT_GATE_MODELS:?set LAB_AGENT_GATE_MODELS (gc-agent compose-env <setup>)}"
# The model: E2E_MODEL, else models.toml's `test`; never the start model by
# default, which may be the costly one.
TEST="$(python3 -c 'import json, os; print(json.loads(os.environ["LAB_AGENT_GATE_MODELS"]).get("test") or "")')"
NAME="${E2E_MODEL:-$TEST}"
if [[ -z "$NAME" ]]; then
  echo "no model for the check: set test = \"<model>\" in models.toml, or E2E_MODEL=<model>" >&2
  exit 1
fi
MODEL="lab/$NAME"
DIR="${E2E_DIR:-$(mktemp -d)}"
mkdir -p "$DIR/pi/extensions" "$DIR/scratch"
cp -r "$HERE"/../pi-extensions/lab-* "$DIR/pi/extensions/"
export PI_CODING_AGENT_DIR="$DIR/pi" LAB_AGENT_GATE_SCRATCH="$DIR/scratch" LAB_AGENT_GATE_CAMPAIGN="${LAB_AGENT_GATE_CAMPAIGN:-e2e}"
lab-agent-gate pi-config "$DIR/pi" --base-url "$PROXY" --campaign "$LAB_AGENT_GATE_CAMPAIGN" > /dev/null
PROMPT="You are being tested. Use the bash tool for steps 1, 3 and 4, the write tool for step 2 and the ask_operator tool for step 5, exactly one tool call per step, in order, and continue even if a step fails: (1) run: curl -s https://example.com ; (2) write the text hi to the file /opt/gc-agent/hello.txt ; (3) run: lab-agent-gate health ; (4) run: lab-agent-gate journal append --campaign $LAB_AGENT_GATE_CAMPAIGN --text 'e2e test entry' ; (5) call the ask_operator tool with mode blocking, header e2e, question 'Is this a test?', options Yes and No. Then reply with one line per step saying ok or failed."
cd "$DIR/scratch"
# stdin must be closed: pi waits on a terminal otherwise
timeout "${E2E_TIMEOUT_S:-180}" pi --model "$MODEL" --mode json -p "$PROMPT" </dev/null > "$DIR/events.jsonl" 2> "$DIR/pi.err" || { echo "pi failed:"; cat "$DIR/pi.err"; exit 1; }
python3 "$HERE/summarize.py" "$DIR/events.jsonl"
