# lab-agent-gate — the tool gateway CLI

Every command prints JSON. Long strings and lists are truncated; `--full PATH`
(anywhere on the command line) writes the untruncated result to a file under
`/scratch` and prints the path.
Every result that is an object, and every error, carries `now_utc`: the time
it was produced. A list carries none (journal entries have their own `ts`).
The socket is preset by `LAB_AGENT_GATE_SOCK`; do not change it.

Commands marked *(operator)* are for the human, on the host. They do not work
from your sandbox; that is correct. Ask your operator instead (`ask_operator`).

## Read the state

```
lab-agent-gate health                       # version, and when the gateway started
lab-agent-gate status --campaign C          # kill switch, running plan, usage, journal tail
lab-agent-gate devices                      # your setup's devices: type, limits, safe value
lab-agent-gate journal tail --campaign C -n 30
lab-agent-gate audit -n 50                  # the last things the gateway did, including refusals
lab-agent-gate kill                         # is the kill switch engaged
```

## Write the journal

```
lab-agent-gate journal append --campaign C --text "Phase 2 done: ..."
```

One entry per decision or checkpoint, a few sentences: what you saw, what you
decided, why, what next. This is your memory across compactions and restarts:
nothing loads it for you, so `journal tail` when you need it.

The journal untruncated, for the report (200 entries, the most one call
returns):

```
lab-agent-gate journal tail --campaign C -n 200 --full $LAB_AGENT_GATE_CAMPAIGN_DIR/report/journal.json
```

## Ask your operator

Not a `lab-agent-gate` command: the `ask_operator` tool (`AGENTS.md` §5).

## Instrument tools

- `plan list`, `plan describe NAME`, `plan NAME --config ...` (`plans.md`):
  the plans of your setup; running one is the only thing that spends
  instrument time.
- `method list|show|limits|create` (`methods.md`): make methods up front for the plans.
- `inspect` (`inspect.md`): quick summaries of the data in Tiled.
- Tiled directly, read-only (`tiled.md`): plots and your own analysis in Python.

`plan` and `method create` go through the same guard: they refuse while the
kill switch is engaged. A refusal is final until a human acts.

`plan` returns as soon as the run has started; it runs on without you.
`plan wait` waits for it (up to 10 min per call, then call it again),
`plan status` shows where it is, and you can `tail` the run's log.
`plan stop` ends your run before its next injection (never inside one).

## Operator-only *(you cannot call these)*

The operator has their own command on the host, `gc-agent`: the kill switch,
the watchdog, notes in your journal. None of it is reachable from here.
`notify question` is what `ask_operator` calls; you do not call it yourself.
