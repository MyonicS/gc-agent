# ADR-0020: pi in RPC mode behind pi-bridge, and every chat a client of it

Accepted 2026-11-13, built and checked on the simulated setup 2026-11-16. Point 3
(the socket's folder, now `0750 root:1100`, the web interface a client) and the cost
of switching campaigns (no restart any more) amended by ADR-0021, 2026-11-16.

## Decision

1. **`pi-bridge` is the agent container's main process** (`packages/pi-bridge`,
   Python, standard library only). It runs as root, with `SETUID` and
   `SETGID` only, and starts pi as the agent (uid 1000) in RPC mode, on the
   campaign's most recent session (`-c`). It prepares pi before every start
   (`prepare_pi.sh` and `lab-agent-gate setup-docs`, as the agent).
2. **pi's input and output are a socketpair the bridge holds.** The agent's
   commands run as pi's uid and can open `/proc/<pi>/fd/0`; for a pipe that
   would be a second writer into pi, and the agent could answer its own
   question. A socket can't be opened through `/proc` (`ENXIO`).
3. **Clients connect to a unix socket in a folder only root opens**,
   `/run/pi-bridge/bridge.sock` on the named volume `bridge_sock` (folder
   `0700`, socket `0600`), mounted into the agent's container alone; step
   3's page mounts it too. The bridge refuses to start if it can't make the
   folder its own.
4. **A client may send only an allowlist of pi's commands**: `prompt`,
   `steer`, `follow_up`, `abort`, `new_session`, `switch_session`,
   `get_state`, `get_entries`, `get_messages`, `get_session_stats`,
   `get_available_models`, `set_model`, `set_thinking_level`, `compact`,
   `set_session_name`, and an answer to an open question. Everything else,
   `bash` among it, is refused and never reaches pi. Adding a command is a
   line and a test.
5. **pi doesn't care who is watching.** Every event goes to every client; a
   client that connects late gets the open questions with their tool calls
   and the turn in progress first (`hello`), then live events; one that
   falls 10 000 records behind is dropped, never pi.
6. **A question to the operator lives inside pi**, as a `select` dialog of
   `ask_operator` with its own clock (`lab-agent-ask`). The bridge keeps it
   open for every client; the first answer wins, and every client sees it
   close. An answer carries who gave it (`by`, a short name), which the
   model reads. Switching chats with a question open is refused unless the
   client says to end it; the bridge then cancels it first.
7. **The terminal is a client like the browser.** `pi-bridge chat` (from
   pi's `examples/rpc-extension-ui.ts`, on pi's own `pi-tui`) runs as root
   in the agent's container, in `/`, with `HOME` on a new empty folder and
   only the terminal's variables, and strips every control character and
   escape sequence from what pi sends before drawing it. `/quit` leaves pi
   running. pi's own TUI has no part on the lab PC.
8. **pi is started again by the bridge** when it exits, on the same
   session: after 2 s, 10 s, 30 s, then every 2 min, never giving up.
   Before it starts again, what pi left running in its process group is
   killed, as the agent: root here has no `CAP_KILL`. On SIGTERM the bridge
   closes pi's input (pi's orderly shutdown) and kills its group after
   10 s; the container's `stop_grace_period` is 20 s.
9. **The fence is checked in the container** (`sandbox_acceptance.py`, run
   as the agent): `bridge_unreachable` (the folder can't be listed, the
   socket can't be opened) and `pi_input_unreachable` (fds 0 and 1 of every
   child of `pi-bridge serve`, pi among them, can't be opened for writing).
   tmux is not in the image.

## Why

- **A question can be answered from the browser and the terminal at once**,
  which the operator asked for. With pi's TUI that needs a second way into
  pi, one the agent could use too; with one owner of pi's input and any
  number of clients it is the normal case.
- **The fence gets simpler.** Who can type into pi was root's tmux server,
  its socket folder, and the TUI's keys; now it is one socket folder, one
  allowlist and one socketpair, each tested (`pi_bridge` tests with a fake
  pi; `test_real_pi.py` against pi 1.1.0 with a scripted model; the two
  acceptance checks, each proven to fail against an open set-up).
- **Nothing depends on a person being attached.** pi runs, asks, times out
  and restarts the same whether no client or five are connected; a chat
  closed by mistake changes nothing.
- **pi's RPC mode was made for this** (`docs/rpc.md`): JSON lines in and
  out, every event, the extension dialogs, `get_entries` with a cursor for
  a client that reconnects. The session files are written the same, so the
  watchdog reads them unchanged.
- **Nobody has built it.** Eight projects named pi-web and pi's own client
  were read (2026-11-13): none has the allowlist, the unix socket with pi
  under another uid, or the restart on the same session; the closest
  cancel every dialog or pass `bash` through. Four of their ideas are
  borrowed, named in the code (khangkontum/pi-web, jmfederico/pi-web).

## Costs

- **The terminal chat has less than pi's TUI**: it draws with pi's own
  exported components, and has question cards, steer, abort, `/new`,
  `/resume`, `/model` and `/quit`.
- **A root process draws the agent's text.** The escape stripping is safety
  code in the chat's logic (`chat/logic.ts`, tested), and must stay in
  front of anything that draws, pi's components included.
- **The bridge follows pi's RPC protocol** (1.5.2 now), and finds pi's process as its child, since pi renames itself
  (`process.title`).
- **`ptrace` of pi stays open**, as before: the agent's uid can attach to
  pi (`kernel.yama.ptrace_scope` is 0 on this PC). No wider than with tmux;
  the safety doc lists it.
- **Switching campaigns needed a restart of the agent's container** until
  ADR-0021.
- **One more service holds pi's history in memory**: the open questions and
  the turn in progress are lost if the bridge itself crashes. The
  container's restart rule starts both again, and pi's session file keeps
  the rest.

## Not chosen

- **pi in root's tmux, with a terminal in the browser.**
  A question answered in two places at once would need a second way into
  pi; a browser terminal to root's tmux is a terminal to root.
- **A handover between pi's TUI and RPC mode** (decided 2026-11-12, never
  built): only one place at a time, a handover only between turns, and a
  read-only view and a way back to build. pi's TUI can't attach to a
  running pi at all.
- **Questions through the gateway**, as a queue the page and the terminal
  read: a second channel next to pi's own dialogs, and the agent's process
  waiting on the gateway with no clock of its own.
- **pi in-process in the page's backend** (pi's SDK, as jmfederico/pi-web
  does): pi would run in a trusted service, with the agent's tools, next to
  the page's credentials.
- **pipes for pi's input and output**: the hole of point 2.
- **The bridge in TypeScript** (pi ships an `RpcClient`): a second language
  on the trusted side, tests outside the normal pytest run, and no client
  library for the page's Python backend.
