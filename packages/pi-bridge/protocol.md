# The bridge's protocol

What a client of `pi-bridge` sends and gets. Two clients follow it:
`pi-bridge chat` (TypeScript) and the lab page's backend (Python,
`pi_bridge.client`). Protocol version 1, against pi 1.5.2 (built
against 1.1.0; pi's RPC commands, dialogs and events are the same in both). Why it
is this way: ADR-0020.

## The connection

A unix socket, `/run/pi-bridge/bridge.sock`, on the named volume
`bridge_sock`. With `PI_BRIDGE_CLIENT_GID` set (compose sets 1100, the
image's group `bridge-clients`), the folder is `0750 root:1100` and the
socket `0660 root:1100`: root in the agent container and the lab page's
backend (`gc-agent-web`, which mounts the same volume with `group_add:
[1100]`) can open it. Without it, the folder is `0700 root` and the socket
`0600`: root alone. The bridge refuses to start if it can't make them so.
No user of the image is in the group, and pi starts with the agent user's
groups, so the agent can't open the socket either way (the acceptance check
`bridge_unreachable`).

Records are JSON objects, one per line, split on LF only (`\n`; a CR before
it is dropped). `U+2028` and `U+2029` are valid inside strings and are not
line ends (pi's `docs/rpc.md`, "Framing"). A line may be up to 32 MB; a
longer one is dropped.

## What a client gets first: `hello`

```json
{"type": "hello",
 "bridge": {"state": "running", "campaign": "camp-1", "protocol": 1, "working": false},
 "session": {"sessionFile": "/scratch/sessions/camp-1/....jsonl", "sessionId": "...", "sessionName": "..."},
 "queue": {"steering": [], "followUp": []},
 "dialogs": [{"request": {"type": "extension_ui_request", "id": "...", "method": "select", ...},
              "tool": {"type": "tool_execution_start", "toolCallId": "...", "toolName": "ask_operator", "args": {...}}}],
 "tools": [{"type": "tool_execution_start", ...}],
 "turn": [{"type": "message_start", ...}, {"type": "message_update", ...}]}
```

- `bridge.state`: `starting`, `running` (pi runs and has answered),
  `restarting` (pi exited and is started again), or `no_campaign` (no
  active campaign: no pi runs).
- `bridge.campaign`: the active campaign pi runs for, or `null`.
- `bridge.working`: pi is in a run (between `agent_start` and
  `agent_settled`) or compacting; `false` is part of the setup being quiet.
- `bridge.compacting`: pi is compacting (between `compaction_start` and
  `compaction_end`), so a client opened meanwhile can say so.
- `session`: pi's current session, from its `get_state`; `null` before pi
  first answers.
- `dialogs`: the open questions, in the order they were asked, each with the
  tool call it belongs to (`null` for a dialog that isn't `ask_operator`'s).
- `queue`: pi's last `queue_update`, `{"steering": [...], "followUp": [...]}`:
  the messages sent while pi works that it hasn't read yet, so a client
  opened meanwhile can show them waiting. Empty when pi starts. Live, every
  `queue_update` follows as pi sends it; it is not kept in `turn`.
- `tools`: the `tool_execution_start` of every tool call still running.
- `turn`: pi's events since the last `message_end`: the message being
  written. Everything before it comes from `get_entries`.

After `hello`, every live record in the order the bridge got it, on the
same stream. Nothing live comes before `hello`, and nothing falls between.

## What a client may send

**To pi** (an allowlist): `prompt`, `steer`, `follow_up`, `abort`,
`new_session`, `switch_session`, `get_state`, `get_entries`,
`get_messages`, `get_session_stats`, `get_available_models`, `set_model`,
`set_thinking_level`, `compact`, `set_session_name`, as in pi's
`docs/rpc-commands.md`. Anything else, `bash` among them, is refused and
never reaches pi. Rules on top of pi's:

- `switch_session`: `sessionPath` must be a regular file `*.jsonl` directly
  in the campaign's session folder (as `sessions` lists them).
- `new_session`: no `parentSession`.
- `new_session` and `switch_session` with a question open are refused,
  unless the record says `"end_open_questions": true`. The bridge then
  cancels each open dialog (every client gets `dialog_closed`, reason
  `cancelled`) before passing the command on.

The reply is pi's `response`, with the client's own `id`; each client sees
only its own replies. While pi isn't running, a command gets
`{"type": "response", "success": false, "error": "pi is not running (restarting)"}`.
When pi exits, every command still waiting gets a failed response whose
`error` holds the end of pi's stderr.

**An answer to an open question:**

```json
{"type": "extension_ui_response", "id": "<the dialog's id>", "value": "..."}
```

with exactly one of `value` (a string), `confirmed` (true or false) or
`cancelled: true`. The first answer is passed to pi and every client gets
`dialog_closed` (reason `answered`); a later one is refused ("already
answered").

**The bridge's own:**

| Send | Get |
|---|---|
| `{"type": "ping", "id": ...}` | `{"type": "pong", "id": ..., "state": "running"}` |
| `{"type": "sessions", "id": ...}` | `{"type": "sessions", "id": ..., "sessions": [{"path", "modified", "first_message"}]}`, newest first; `[]` with no campaign |
| `{"type": "switch_campaign", "id": ...}` | `{"type": "response", "id": ..., "command": "switch_campaign", "success": true, "data": {"campaign": "..."}}`, or `refused` |

## The active campaign

pi runs for the campaign in `/run/gc-agent-active/campaign.json`
(`{"campaign", "since", "by"}`), the setup's `state/active/` folder mounted
read only; the page writes it (`lab_agent_gate.campaigns`). The bridge reads
it when it starts and at `switch_campaign`, never at a crash restart. A
missing, unreadable or malformed file, or a campaign that isn't one folder
name, is no campaign: the state is `no_campaign`, no pi is started, and
every record but `ping`, `get_state`, `sessions` and `switch_campaign` is
refused with `"reason": "no active campaign"` (`get_state` gets pi's "not
running" response).

**`switch_campaign`**: read the active campaign again and start pi on it.
- Refused unless the setup is quiet: no open question, pi not in a run
  (`agent_start` without its `agent_settled`), not compacting. The bridge
  doesn't know about plans; the page refuses while one runs.
- Refused if the file names no campaign, or a switch is under way.
- The same campaign again: `success`, nothing restarted.
- Otherwise: pi is stopped as at SIGTERM (its input closed, its group
  killed after 10 s); every process of the agent's user in the agent's
  container is killed (what the agent left running belongs to the old
  campaign); the reply comes; every client gets `campaign_changed`, then
  `bridge_state` `running` and `session_changed` once pi has started on the
  new campaign's last session (or a new one).

## The bridge's own events

| Record | When |
|---|---|
| `{"type": "bridge_state", "state": "running"}` | pi started and answered |
| `{"type": "bridge_state", "state": "starting"}` | pi is being started on another campaign (a switch) |
| `{"type": "bridge_state", "state": "no_campaign"}` | no active campaign; no pi |
| `{"type": "bridge_state", "state": "restarting", "retry_in_s": 10}` | pi exited; started again after the wait (2 s, 10 s, 30 s, then every 2 min) |
| `{"type": "dialog_closed", "id", "reason", "toolCallId", "answer"}` | a question closed; `reason`: `answered`, `tool_ended` (its tool call ended: an abort, or the extension's clock), `cancelled` (a chat switch), `timeout` (a dialog's own `timeout`), `pi_exited`. `answer` only with `answered`, and never for a hold (below): `{"chose": 2, "by": "Anna"}`, `{"wrote": "...", "by"}`, `{"dismissed": true, "by"}`; `{"label": "..."}` for a plain label, `{"dismissed": true}` for `cancelled: true`, `{"confirmed": ...}` for a confirmation |
| `{"type": "campaign_changed", "campaign": "..."}` | after a `switch_campaign` from any client: pi is starting on that campaign |
| `{"type": "session_changed", "session": {...}}` | pi is on another session: after `new_session` or `switch_session` from any client, or a restart on another file |
| `{"type": "refused", "id", "command", "reason"}` | a record the bridge did not pass on; `id` is the record's (the dialog's for an answer), `command` its type (`null` if it had none) |

Every other record is pi's own, passed on unchanged: its events
(`docs/json.md`) and its `extension_ui_request`s (`docs/rpc-extension-ui.md`).

A client that falls 10 000 records behind is dropped (its connection
closed); pi is never held up by a client.

## `ask_operator`'s question (lab-agent-ask)

The card is drawn from the tool call's arguments (`tool_execution_start`,
`toolName: "ask_operator"`, in `hello`'s `dialogs[].tool` or live): `mode`,
`header`, `question`, `options` (`label`, `description`), `recommended`
(1-based).

The dialog is a `select` whose `title` is JSON:

```json
{"ask_operator": "<toolCallId>", "deadline": 1763071200000}
```

`deadline` in epoch ms, or `null` for a blocking question or a clock
stopped. The `options` are the labels, then `"Type something."`.

The answer is a `value` that is a JSON string:

| `value` | Means |
|---|---|
| `{"chose": 2, "by": "Anna"}` | option 2 (1-based) |
| `{"wrote": "...", "by": "Anna"}` | free text, at most 4000 characters |
| `{"dismissed": true, "by": "Anna"}` | closed without an answer |
| `{"hold": true, "by": "Anna"}` | stop the clock; the extension opens the dialog again with `deadline: null` (a new dialog id, the same `toolCallId`) |

`by` is who answered, a short name (letters, digits, `.-_ `, at most 40);
the bridge refuses an answer whose `by` isn't one. A plain option label as
`value` is that choice; `cancelled: true` is a dismissal. An answer the
extension can't read (an option out of range, empty or too long text) opens
the dialog again with the same deadline. The model reads who answered:
"The operator (Anna) chose: 2. ...".

The question ends when its tool call ends (`tool_execution_end`), whose
result says how; the bridge then sends `dialog_closed`.
