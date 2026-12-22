# pi-bridge

The agent container's main process. It runs as root, starts pi as the agent
(uid 1000) in RPC mode with its input and output on a socketpair, and serves
any number of clients on a unix socket in a folder only root and the
group `bridge-clients` open (`/run/pi-bridge/bridge.sock`, `0750 root:1100`;
pi is never in the group). pi runs for the setup's active campaign, which
the web interface sets; `switch_campaign` moves it to another when the setup is
quiet. Python, the standard library only.

| Module | What it is |
|---|---|
| `pi.py` | pi's command line in the container, and the pi process |
| `server.py` | the bridge: the clients, the allowlist of commands, restarts |
| `dialogs.py` | the open questions, kept for every client |
| `client.py` | a Python client: the tests, `pi-bridge ping`, the web interface (`gc-agent-web`) |
| `chat.py` | `pi-bridge chat`: starts `chat/chat.ts` where it reads nothing the agent can write |
| `cli.py` | `pi-bridge serve`, `pi-bridge ping`, `pi-bridge chat` |

What a client sends and gets: [`protocol.md`](protocol.md). Why: ADR-0020
(`docs/architecture/adr/0020-pi-in-rpc-mode-behind-pi-bridge.md`);
the clients' group, the active campaign and the switch: ADR-0021.

## `pi-bridge chat`

A chat in the terminal, attached to the bridge as the web interface is;
any number can be open at once, and `/quit` leaves pi running. In the
agent's container: `gc-agent chat <setup>` (`pi-bridge chat --by <name>`).
It is TypeScript (`chat/`), adapted from pi 1.1.0's
`examples/rpc-extension-ui.ts`, run by the image's Node with no build step
(Node strips the types). The chat so far is drawn with pi's own components:
replies as Markdown with their thinking
(Ctrl+T shows or hides it), tool calls as pi draws them with bash output and
edit diffs (Ctrl+O opens or folds them), each subagent running, done or
failed, compaction summaries, and a footer with the context used, the model
and its thinking level. `/compact [instructions]` compacts the chat.

- `chat/logic.ts`: what is drawn and what is sent, with no terminal. Every
  string from the bridge is cleaned there first: no escape sequence or
  control character the agent wrote reaches pi's components or your
  terminal.
- `chat/draw.ts`: the chat's items as pi's components (pi 1.5.2's; their
  constructors are not a stable API).
- `chat/chat.ts`: the terminal, on pi-tui.

It runs as root in the agent's container, whose HOME is the agent's
`/scratch`, so `chat.py` starts it in `/`, with HOME on a new empty folder
and only `TERM`, `COLORTERM`, `LANG` and `LC_ALL` from your environment.
And since pi's code runs in it, Node's permission model fences it in: it
may read only its own files and pi's `node_modules`, write nothing and
start no process. Nothing in it asks pi to read either: pi's edit renderer
is never told a call's arguments are complete, so it reads no file for a
preview (the diff comes from the result), and images are not drawn.
`tests/test_chat_fence.py` shows both with canary files.

On the host, against a bridge of your own:
`pi-bridge --socket <path> chat --pi <pi's node_modules>/@earendil-works/pi-coding-agent`.

## Tests

```bash
uv run pytest packages/pi-bridge
cd packages/pi-bridge/chat && node --test test/*.test.ts
```

With a fake pi (`tests/fake_pi.py`). The fence test (`tests/test_chat_fence.py`)
draws a session with this PC's pi, at the image's version, and is skipped
without it. The trial against the real pi
(`tests/test_real_pi.py`) is `slow`: `uv run pytest -m
slow`. It runs this PC's pi, which must be the version the agent's image
locks (`deployment/pi/package-lock.json`; `PI_PACKAGE` to point at it), with
our `ask_operator` and a scripted model in the test: no real model is
called.
