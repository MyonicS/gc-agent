#!/usr/bin/env bash
# pi's config and instructions, rebuilt from the image before every start.
# Run by pi-bridge (pi_bridge/pi.py) as the agent user (uid 1000), so everything it writes
# into /scratch belongs to the operator on the host.
set -euo pipefail
: "${LAB_AGENT_GATE_MODELS:?}" "${PI_CODING_AGENT_DIR:?}" "${LAB_AGENT_GATE_CAMPAIGN:?}" "${LAB_AGENT_GATE_CAMPAIGN_DIR:?}"
# GC-agent's files in the image that aren't Python (deployment/Dockerfile): the
# extensions, and the agent's instructions (a link to lab-agent-gate's package data).
EXTENSIONS=/opt/gc-agent/packages/lab-agent-gate/pi-extensions
INSTRUCTIONS=/opt/gc-agent/agent-instructions

# Nothing the agent leaves in /scratch may change pi's instructions or load
# code into pi on the next start (safety doc §6). pi reads at startup (1.1.0 and 1.5.2
# docs: configuration.md "Context files", extensions.md, settings.md):
# - AGENTS.md / CLAUDE.md from the working dir and its parents, where an
#   AGENTS.override.md replaces AGENTS.md, whatever the project trust;
# - everything in its config dir: settings, SYSTEM.md, mcp.json, skills, and every
#   extension in extensions/, with no trust check;
# - the working dir's .pi/ and .agents/, if the project is trusted.
# So: the config dir is rebuilt from the image on every start, the files that
# would override the instructions are deleted, and project trust is "never"
# (it only holds because trust.json, in the config dir, is rebuilt too).
rm -rf "$PI_CODING_AGENT_DIR" /scratch/AGENTS.override.md /scratch/CLAUDE.md \
       /scratch/.pi /scratch/.agents /scratch/AGENTS.md /scratch/INCIDENTS.md /scratch/tools
mkdir -p "$PI_CODING_AGENT_DIR/extensions" /scratch/sessions "$LAB_AGENT_GATE_CAMPAIGN_DIR" /scratch/tools \
         /scratch/hints/proposed
cp -r "$EXTENSIONS"/lab-* "$PI_CODING_AGENT_DIR/extensions/"
# The campaign's pi sessions: one folder, pi continues the most recent
# (pi_bridge/pi.py). Until 2026-10-09 a campaign had one file; move it in.
SESSIONS="/scratch/sessions/$LAB_AGENT_GATE_CAMPAIGN"
mkdir -p "$SESSIONS"
if [ -f "$SESSIONS.jsonl" ]; then mv "$SESSIONS.jsonl" "$SESSIONS/"; fi
# pi's settings.json and models.json: one provider, "lab" (the proxy), one
# model per name in models.toml, starting on its start model (the reasons
# for each setting: lab_agent_gate/pi_config.py). Every call names the campaign,
# so the proxy logs what it costs.
MODELS="$(lab-agent-gate pi-config "$PI_CODING_AGENT_DIR" --campaign "$LAB_AGENT_GATE_CAMPAIGN")"
cp "$INSTRUCTIONS/AGENTS.md" "$INSTRUCTIONS/INCIDENTS.md" /scratch/
cp "$INSTRUCTIONS"/tools/*.md /scratch/tools/

# The setup's own docs: one per type of device it has (a GC without MFCs
# gets no MFC doc), and the GC's description, which pi-bridge gives pi as
# its only skill. The setup's manifest says which (`lab-agent-gate
# setup-docs`, from /setups/<setup>, the setup's folder in the lab folder,
# bound read only); a setup that does not load stops here, since pi only warns
# about a missing skill path.
case "${LAB_AGENT_GATE_INSTRUMENT:?}" in
  *[!a-z0-9-]*) echo "LAB_AGENT_GATE_INSTRUMENT must be a setup's directory name, not '$LAB_AGENT_GATE_INSTRUMENT'" >&2; exit 1 ;;
esac
DOCS="$(lab-agent-gate setup-docs "$LAB_AGENT_GATE_INSTRUMENT" --setups-dir /setups)" || {
  echo "setup $LAB_AGENT_GATE_INSTRUMENT does not load from /setups (LAB_AGENT_GATE_INSTRUMENT)" >&2
  exit 1
}
# -I: Python must not import from the current folder, /scratch
python -I -c 'import json, sys; print("\n".join(json.load(sys.stdin)["docs"]))' <<<"$DOCS" \
  | while read -r doc; do cp "$doc" /scratch/tools/; done
if [ ! -f "/setups/$LAB_AGENT_GATE_INSTRUMENT/gc/SKILL.md" ]; then
  echo "no /setups/$LAB_AGENT_GATE_INSTRUMENT/gc/SKILL.md (LAB_AGENT_GATE_INSTRUMENT)" >&2
  exit 1
fi
if [ ! -f "$INSTRUCTIONS/skills/method-development/SKILL.md" ]; then
  echo "no method-development skill in the image" >&2
  exit 1
fi

echo "pi prepared: instrument $LAB_AGENT_GATE_INSTRUMENT, models $MODELS"
