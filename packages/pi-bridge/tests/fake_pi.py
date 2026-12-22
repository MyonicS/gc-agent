"""A stand-in for `pi --mode rpc`, for the bridge's tests.

Usage: fake_pi.py <log> [args...]. It appends every line it receives to
<log> (one JSON record per line, `{"got": ...}`), and `{"started": argv}`
when it starts, so a test can see exactly what reached pi and how often pi
was started. Every command with an id gets a success response, except the
prompts below, which act out a piece of pi's behaviour:

  ask      a tool call to ask_operator (t<n>), with its select dialog (d<n>);
           the dialog's answer ends the tool call
  end      ends the last tool call without an answer (the extension's clock)
  stream   the start of an assistant message, two text deltas, no end
  finish   the end of that message
  flood    20 000 events at once
  odd      records in shapes pi never sends
  slow     no response at all
  die      a line on stderr, then exit 3
  child    a `sleep` left running in pi's process group, its pid logged
           (`{"child": pid}`), as a command the agent started
  linger   pi no longer exits when its input closes (a pi that hangs on
           shutdown)
  busy     agent_start: a run begins, and doesn't settle
  settle   agent_end, then agent_settled: the run is over

Records are written with ensure_ascii=False, so a U+2028 inside a string
goes out raw, as pi writes it.
"""

import json
import os
import subprocess
import sys
import time

log_path = sys.argv[1]
session = {"sessionFile": "/sessions/one.jsonl", "sessionId": "one"}
dialogs = {}      # dialog id -> tool call id
tools = []        # tool call ids still running
counter = 0
linger = False


def log(record):
    with open(log_path, "a") as f:
        f.write(json.dumps(record) + "\n")


def out(record):
    sys.stdout.buffer.write(json.dumps(record, ensure_ascii=False).encode() + b"\n")
    sys.stdout.buffer.flush()


def respond(cmd, data=None):
    if "id" in cmd:
        out({"id": cmd["id"], "type": "response", "command": cmd["type"], "success": True, "data": data})


def end_tool(call, result):
    tools.remove(call)
    out({"type": "tool_execution_end", "toolCallId": call, "toolName": "ask_operator",
         "result": {"content": [{"type": "text", "text": result}]}, "isError": False})


def prompt(cmd):
    global counter, linger
    message = cmd.get("message", "")
    if message == "slow":
        return
    if message == "die":
        sys.stderr.write("boom: the fake pi dies\n")
        sys.stderr.flush()
        sys.exit(3)
    respond(cmd, {"disposition": "started"})
    if message == "ask":
        counter += 1
        call, dialog = f"t{counter}", f"d{counter}"
        tools.append(call)
        dialogs[dialog] = call
        out({"type": "tool_execution_start", "toolCallId": call, "toolName": "ask_operator",
             "args": {"mode": "blocking", "header": "Next", "question": "Which?",
                      "options": [{"label": "A"}, {"label": "B"}]}})
        out({"type": "extension_ui_request", "id": dialog, "method": "select",
             "title": json.dumps({"ask_operator": call, "deadline": None}),
             "options": ["A", "B", "Type something."]})
    elif message == "end":
        call = tools[-1]
        for d in [d for d, c in dialogs.items() if c == call]:
            del dialogs[d]
        end_tool(call, "No answer within 15 minutes.")
    elif message == "stream":
        out({"type": "message_start", "message": {"role": "assistant", "content": []}})
        for delta in ("Hel", "lo"):
            out({"type": "message_update", "assistantMessageEvent":
                 {"type": "text_delta", "contentIndex": 0, "delta": delta}})
    elif message == "finish":
        out({"type": "message_end", "message": {"role": "assistant",
                                                "content": [{"type": "text", "text": "Hello"}]}})
    elif message == "flood":
        for i in range(20_000):
            out({"type": "message_update", "assistantMessageEvent":
                 {"type": "text_delta", "contentIndex": 0, "delta": f"{i:>100}"}})
    elif message == "updates":
        # two tool calls that report their progress, as `analyze` does: each update the whole of it
        for call in ("u1", "u2"):
            out({"type": "tool_execution_start", "toolCallId": call, "toolName": "analyze", "args": {}})
        for i in range(1, 51):
            for call in ("u1", "u2"):
                out({"type": "tool_execution_update", "toolCallId": call, "toolName": "analyze", "args": {},
                     "partialResult": {"content": [{"type": "text", "text": f"{call} {i}/50"}]}})
    elif message == "child":
        child = subprocess.Popen(["sleep", "300"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        log({"child": child.pid})
    elif message == "linger":
        linger = True
    elif message == "queue":
        out({"type": "queue_update", "steering": ["look at m07 again"], "followUp": []})
    elif message == "unqueue":
        out({"type": "queue_update", "steering": [], "followUp": []})
    elif message == "odd":
        out({"type": "tool_execution_start", "toolCallId": ["a", "list"], "toolName": "bash"})
        out({"type": "response", "command": "get_state", "id": {"not": "text"}, "data": [1]})
        out({"type": "queue_update", "steering": {"a": 1}, "followUp": 3})
        sys.stdout.buffer.write(b"[" * 200_000 + b"\n")      # JSON too deep to read
        sys.stdout.buffer.flush()
    elif message == "busy":
        out({"type": "agent_start"})
    elif message == "settle":
        out({"type": "agent_end", "messages": [], "willRetry": False})
        out({"type": "agent_settled", "aborted": False})


def handle(cmd):
    t = cmd.get("type")
    if t == "extension_ui_response":
        call = dialogs.pop(cmd.get("id"), None)
        if call is not None:
            end_tool(call, json.dumps(cmd))
    elif t == "prompt":
        prompt(cmd)
    elif t == "get_state":
        respond(cmd, dict(session))
    elif t == "switch_session":
        session.update(sessionFile=cmd["sessionPath"], sessionId=cmd["sessionPath"])
        respond(cmd, {"cancelled": False})
    elif t == "new_session":
        session.update(sessionFile="/sessions/new.jsonl", sessionId="new")
        respond(cmd, {"cancelled": False})
    else:
        respond(cmd, {"echo": cmd})


log({"started": sys.argv, "campaign": os.environ.get("LAB_AGENT_GATE_CAMPAIGN")})
for raw in sys.stdin.buffer:
    line = raw.rstrip(b"\n")
    log({"got": line.decode()})
    handle(json.loads(line))
if linger:
    time.sleep(300)
