# pi extensions for the agent container

| Directory | Registers | Purpose |
|---|---|---|
| `lab-agent-ask/` | tool `ask_operator` | The agent asks its operator one question in pi's TUI: blocking, or timed (15 min, then the agent's recommendation; the first key stops the clock). Sends the question to the operator through `lab-agent-gate notify question`. |
| `lab-subagents/` | one tool per kind of subagent: `analyze` and `review` | Each kind is one file, `agent-instructions/roles/<name>.md`, and one tool; its model is the one `[roles]` in `models.toml` names (`LAB_AGENT_GATE_MODELS`), and a kind without a model is not registered; a chat on `models.toml`'s `test` model runs its subagents on `test` too, decided at each call from the chat's model then (`subagentModelFor`). The display shows what each subagent used (turns, tokens, model); while they run, at most one update a second, each worker's progress without its messages (`progressOf`: pi-bridge keeps a turn's updates, and full ones filled the agent's memory in step 4b's check). `analyze` (`analyst.md`): 1-4 independent tasks on existing data and files (analyses, searches), all at once, each by an analyst (its own `pi -p`, read/grep/find/ls/bash only, no extensions so no questions), 20 min each; only the summaries come back. `review` (`reviewer.md`): an adversarial review of a result before the operator sees it, one per call, 20 min, its objections kept in `review/` as it goes. Adapted from pi's `examples/extensions/subagent`. |

`index.ts` is what pi loads; `logic.ts` (`engine.ts` for the subagents)
holds the logic with no pi imports, so it can be tested without pi.

A kind of subagent is a file in the format of pi's agent files
(`examples/extensions/subagent/agents/*.md`): a YAML header, then the
instructions it gets as its system prompt. `name` (the file's name),
`description` and `tools` are as in pi; the rest is ours: `tool` (the pi
tool's name), `snippet`, `guidelines` (for the calling agent), `task` (one
task's description), `work` ("analyses"), `max_tasks` (per call, all
running at once), `timeout_minutes`, `sessions` (its folder under `/scratch/sessions/`) and
`files_hint`. `{max_tasks}` and `{timeout_minutes}` in
the texts become the numbers. There is no `model`: the operator names it
under `[roles]`. A field missing, unknown or wrong stops the extension. A new
kind is its file and a line under `[roles]`; the files come from the
image's read-only repo, so the agent cannot add one. `deployment/prepare_pi.sh` copies `lab-*` into
pi's extensions directory (pi loads `extensions/*/index.ts`). How questions work:
[`docs/agent/overview.md`](../../../docs/agent/overview.md), "How the operator and
the agent talk". Verified against pi
**0.85.1** (`docs/extensions.md`; the dialog follows its
`examples/extensions/question.ts`), again for **1.1.0** (2026-10-09: the
types they use, and both load in RPC mode with the container's settings),
and for **1.5.2** (2026-11-16: the same types and flags; both load into
pi 1.5.2 with the repo's role files, and in the container).

Not a safety control (`docs/agent/safety.md` §7). The question's text
leaves the container as a message to the operator, so `invalid()` applies the
gateway's limits: header ≤ 24, question ≤ 1000, label ≤ 60, description ≤ 200
characters; no control characters (newlines only in the question), no
backticks, no links. The gateway enforces the same (`notify.py`); keep the two
in step.

`LAB_AGENT_ASK_TEST_WAIT_MS` shortens a timed question's wait, for
pi-bridge's trial against the real pi only: where pi talks to the gateway
(`LAB_AGENT_GATE_SOCK` set, as in the agent's container) it, or a malformed
value, makes every question an error instead (`logic.ts`, `timedWait`).

## Tests

```bash
cd packages/lab-agent-gate/pi-extensions
node --test test/*.test.ts
```

`ask_operator`'s RPC dialog is checked against the real pi with a scripted
model (`packages/pi-bridge/tests/test_real_pi.py`, `-m slow`) and in
compose by hand; its TUI dialog, for
`dev/local_agent.sh`, by hand. `deployment/e2e.sh` checks that pi loads the
extension. `analyze` was checked with pi 0.85.1
against a fake OpenAI server, and again with 1.1.0 on
2026-11-03 (the analyst on its role's model and thinking level, the tool
absent without a `[roles]` line, the kind read from its file, the usage
shown); in the container, by hand. With 1.5.2, how a subagent is stopped
(an abort, also one before it started; SIGKILL after the grace period) is
tested with real processes (`subagents.test.ts`); an abort in the
container was not tried. A test parses the repo's role files with
pi's own `parseFrontmatter`, from the pi installed on the host
(`PI_PACKAGE` names another; skipped without pi).
