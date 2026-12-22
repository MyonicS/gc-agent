#!/usr/bin/env python3
"""List the agent's tool calls from pi's session files, one line per call.

    uv run python scripts/agent_toolcalls.py                 # newest session
    uv run python scripts/agent_toolcalls.py --all --errors  # every session, failures only
    uv run python scripts/agent_toolcalls.py SESSION.jsonl --grep journal --output

pi writes every tool call and its result into the session file
(`docs/session-format.md` in the pi package): an assistant message holds
``toolCall`` blocks, a ``toolResult`` message answers each by
``toolCallId``. The sessions live in the agent's scratch directory, so the
agent can edit them: this is a convenience view, not a record. The gateway
audit (`lab-agent-gate audit`) is the record of what reached the instrument.

Only stdlib, so it also runs inside the agent container.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path



def tool_calls(path: Path) -> list[dict]:
    """Every tool call in one session file, in order, with its result if any."""
    calls: dict[str, dict] = {}
    for line in path.read_text().splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "message":
            continue
        message = entry.get("message") or {}
        if message.get("role") == "assistant":
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "toolCall":
                    calls[block["id"]] = {"ts": entry.get("timestamp", ""),
                                          "tool": block.get("name", ""),
                                          "args": block.get("arguments", {}),
                                          "error": None, "output": ""}
        elif message.get("role") == "toolResult" and message.get("toolCallId") in calls:
            call = calls[message["toolCallId"]]
            call["error"] = bool(message.get("isError"))
            call["output"] = " ".join(block.get("text", "") for block in message.get("content") or []
                                      if isinstance(block, dict) and block.get("type") == "text")
    return list(calls.values())


def short(value, width: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 1] + "…"


def format_call(call: dict, width: int, output: bool) -> str:
    args = call["args"]
    shown = args.get("command") or args.get("path") if isinstance(args, dict) else None
    state = {None: "…", False: "ok", True: "ERR"}[call["error"]]
    line = f"{call['ts'][11:19]}  {call['tool']:<6} {state:<3}  {short(shown or args, width)}"
    if output and call["output"]:
        line += f"\n{'':20}-> {short(call['output'], width)}"
    return line


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("sessions", nargs="*", type=Path, help="session files (default: the newest in --dir)")
    p.add_argument("--dir", type=Path, help="a folder of session files, e.g. <scratch>/sessions")
    p.add_argument("--all", action="store_true", help="every session in --dir")
    p.add_argument("--errors", action="store_true", help="only calls that failed")
    p.add_argument("--grep", help="only calls whose arguments contain this text")
    p.add_argument("--output", action="store_true", help="also show the start of each result")
    p.add_argument("--width", type=int, default=120)
    args = p.parse_args(argv)

    if not args.sessions and args.dir is None:
        p.error("name the session files, or a folder of them with --dir")
    paths = args.sessions or sorted(args.dir.glob("*.jsonl"), key=lambda f: f.stat().st_mtime)
    if not paths:
        print(f"no session files in {args.dir}", file=sys.stderr)
        return 1
    if not args.sessions and not args.all:
        paths = paths[-1:]   # the one written to last
    for path in paths:
        calls = tool_calls(path)
        if args.errors:
            calls = [c for c in calls if c["error"]]
        if args.grep:
            calls = [c for c in calls if args.grep in json.dumps(c["args"])]
        print(f"== {path.name}: {len(calls)} call(s)")
        for call in calls:
            print(format_call(call, args.width, args.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
