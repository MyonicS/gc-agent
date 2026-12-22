# AGENTS.md: rules for coding agents working on this repository

For any coding agent (Claude Code, Codex, pi, others) that changes
GC-agent's code, or adapts it to a new lab. The instructions for the LLM
agent that *runs* campaigns are a different set of files
(`packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/`); don't
confuse the two.

**Adapting GC-agent to a new lab** (a new GC, gas devices, a setup): read
`docs/lab/agent-brief.md` first. It names the extension points, the order
of the work, and what to hand back to the person.

**The documentation** is in `docs/` (a Zensical site:
`uv run --group docs zensical serve`). How it works:
`docs/concepts/`. Decisions that are hard to reverse:
`docs/architecture/adr/`; read the relevant ADR before proposing a change
that touches one.

## This code drives real lab hardware

- **Never run anything that can reach a real instrument or a running
  service without the person's explicit go-ahead for that action**: a GC
  server against a real GC, `gc-agent up`/`down`/`doctor`/`kill` on a lab
  setup, a method created in a real method library, any run, any write to a
  gas device. Reading the code and running the offline tests needs no
  go-ahead.
- **Safety code refuses by default.** The kill switch, the device limits,
  the method limits, a setup's checks and the sandbox never gain a fallback
  that proceeds. Never weaken a limit, a check or a test to make something
  pass; report the refusal instead. The agent runtime's own permissions are
  not a safety control.
- **Limits and safe values are the person's to set**, never yours.
- **Secrets never enter the repo or the agent's container.** Never read or
  print a key. Tiled: write with the writer key, read with read-only keys,
  never the admin login in code.

## Rules

- **Bluesky, ophyd and Tiled are niche libraries: verify their APIs against
  the docs, don't trust memory.**
  - Bluesky: https://blueskyproject.io/bluesky/
  - ophyd: https://blueskyproject.io/ophyd/
  - Tiled: https://blueskyproject.io/tiled/
- **Straightforward, readable code.** This is lab code that scientists
  maintain. Match the surrounding style; no clever tricks.
- **ADRs for decisions that are hard to reverse** (`docs/architecture/adr/`).
- **uv only** (`uv sync --all-packages`, `uv run`, `uv lock`), no pip.
  **Python 3.13.**
- **Tests:** `uv run pytest` from the root runs every suite in 8 processes
  (about 30 s); add `-n0` for one file or `--pdb`. `uv run pytest -m slow`
  runs the tests that start a real server (a multi-user Tiled), and
  `-m browser` the lab page in a browser (Playwright); both are skipped by
  default. The tests need no configuration: they use setups of their own
  (`packages/lab-agent-gate/tests/setups/`), so `setups/` may change freely.
  The compose tests render `docker compose config` without the
  daemon; that is not running Docker.
- **Never commit without asking.**
