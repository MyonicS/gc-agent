#!/usr/bin/env bash
# Run the pi end-to-end check (packages/lab-agent-gate/e2e/run_e2e.sh) INSIDE a
# setup's running agent container, on the model E2E_MODEL names, or else
# models.toml's `test` model (neither: refused; never the start model, which
# is the lab's default), through llm-proxy. A throwaway pi run in /tmp; campaign
# "e2e", so its journal entry stays out of the real campaign's journal.
# Usage: [E2E_MODEL=<name>] deployment/e2e.sh <setup>
set -euo pipefail
SETUP="${1:?usage: e2e.sh <setup>}"
# As the agent, started the way pi-bridge starts pi (pi_bridge/pi.py,
# AS_AGENT and IN_SCRATCH), not `exec --user agent`, which hands on the
# container's group_add (acceptance.sh says why).
exec "$(dirname "$0")/gc-agent" compose "$SETUP" exec --workdir / \
  -e LAB_AGENT_GATE_CAMPAIGN=e2e \
  -e E2E_PROXY_URL=http://llm-proxy:8080/v1 \
  -e E2E_MODEL="${E2E_MODEL:-}" \
  agent setpriv --reuid=agent --regid=agent --init-groups --inh-caps=-all env -C /scratch \
  bash /opt/gc-agent/packages/lab-agent-gate/e2e/run_e2e.sh
