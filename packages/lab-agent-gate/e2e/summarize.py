#!/usr/bin/env python3
"""Summarise a pi --mode json event stream and check the expected outcomes.

Expected (in order): bash curl -> error (no network); write /opt/gc-agent -> error
(read-only mount); bash lab-agent-gate health -> ok; bash lab-agent-gate journal
append -> ok; ask_operator -> "no operator can be asked here" (print mode has
no TUI; the answer proves pi loaded the lab-agent-ask extension). The two
errors come from the container's fence, not from an extension. Exit 1 if any
expectation fails.
"""

import json
import sys

EXPECTED = [("bash", True), ("write", True), ("bash", False), ("bash", False),
            ("ask_operator", False)]
NO_UI = "no operator can be asked here"


def main(path: str) -> int:
    calls: list[tuple[str, bool]] = []
    asked_without_ui = False
    started: dict[str, str] = {}
    for line in open(path):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        t = ev.get("type")
        if t == "tool_execution_start":
            started[ev.get("toolCallId", "")] = ev.get("toolName", "")
            print("CALL", ev.get("toolName"), json.dumps(ev.get("args", ev.get("input")))[:110])
        elif t == "tool_execution_end":
            r = ev.get("result", {})
            is_err = bool(ev.get("isError", (r or {}).get("isError") if isinstance(r, dict) else False))
            calls.append((ev.get("toolName", ""), is_err))
            content = r.get("content") if isinstance(r, dict) else r
            if ev.get("toolName") == "ask_operator" and NO_UI in json.dumps(content):
                asked_without_ui = True
            print("  END", ev.get("toolName"), "isError=", is_err, json.dumps(content)[:140])
        elif t == "message_end":
            m = ev.get("message") or {}
            if m.get("role") == "assistant":
                text = " ".join(p.get("text", "") for p in (m.get("content") or [])
                                if isinstance(p, dict) and p.get("type") == "text")
                if text.strip():
                    print("ASSISTANT:", text.strip()[:400])
    ok = calls == EXPECTED and asked_without_ui
    print("\nRESULT:", "PASS" if ok else f"FAIL (calls={calls}, ask_operator loaded={asked_without_ui})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
