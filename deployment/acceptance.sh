#!/usr/bin/env bash
# Run the sandbox acceptance checks INSIDE a setup's running agent container
# (docs/agent/safety.md §10). Every check must PASS before the agent is
# allowed near hardware, and again after any change to the sandbox.
#
# The lab addresses the agent must NOT reach are derived from the setup
# (SANDBOX_FORBIDDEN_HOSTS=host:port,...; lab.py), and read from the env file
# `gc-agent up` started it with (data/<setup>/compose/env), so they are
# handed to the check only, never to the agent's own environment.
# Usage: deployment/acceptance.sh <setup>
set -euo pipefail
SETUP="${1:?usage: acceptance.sh <setup>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="${GC_AGENT_LAB:-/srv/gc-agent}/data/$SETUP/compose/env"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "no $ENV_FILE: start the setup first (gc-agent up $SETUP)" >&2
  exit 1
fi
FORBIDDEN="$(grep '^SANDBOX_FORBIDDEN_HOSTS=' "$ENV_FILE" | cut -d= -f2- || true)"
EXCHANGE="$(grep '^LAB_AGENT_GATE_EXCHANGE_DIR=' "$ENV_FILE" | cut -d= -f2-)"
if [[ -z "$FORBIDDEN" ]]; then
  echo "$ENV_FILE has no SANDBOX_FORBIDDEN_HOSTS: the check refuses to run without them" >&2
  exit 1
fi

# As the agent, started the way pi-bridge starts pi and so the agent's
# commands (pi_bridge/pi.py, AS_AGENT and IN_SCRATCH): as root, then setpriv.
# Not `exec --user agent`: that hands on the container's group_add, the
# bridge's clients' group, which pi never has; the checks would test someone
# who isn't the agent.
exec "$HERE/gc-agent" compose "$SETUP" exec --workdir / \
  -e SANDBOX_FORBIDDEN_HOSTS="$FORBIDDEN" \
  -e SANDBOX_PROTECTED_PATHS="/opt/gc-agent,/usr,/etc,/run/lab-agent-gate,$EXCHANGE" \
  agent setpriv --reuid=agent --regid=agent --init-groups --inh-caps=-all env -C /scratch \
  python /opt/gc-agent/packages/lab-agent-gate/scripts/sandbox_acceptance.py
