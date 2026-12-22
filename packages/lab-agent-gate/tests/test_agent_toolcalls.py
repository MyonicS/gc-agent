"""scripts/agent_toolcalls.py against a session file in pi's format."""

import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "agent_toolcalls.py"
spec = importlib.util.spec_from_file_location("agent_toolcalls", SCRIPT)
at = importlib.util.module_from_spec(spec)
spec.loader.exec_module(at)


def session(tmp_path) -> Path:
    """Two tool calls (one failing) and one still waiting for its result."""
    entries = [
        {"type": "session", "version": 3, "id": "s1", "timestamp": "2026-09-22T09:00:00.000Z"},
        {"type": "message", "id": "a1", "timestamp": "2026-09-22T09:00:01.000Z",
         "message": {"role": "user", "content": "plot the last chromatogram"}},
        {"type": "message", "id": "a2", "timestamp": "2026-09-22T09:00:02.000Z",
         "message": {"role": "assistant", "content": [
             {"type": "text", "text": "Checking."},
             {"type": "toolCall", "id": "c1", "name": "bash",
              "arguments": {"command": "lab-agent-gate journal append --text 'a; b'"}},
             {"type": "toolCall", "id": "c2", "name": "write",
              "arguments": {"path": "/repo/x.txt", "content": "x"}}]}},
        {"type": "message", "id": "a3", "timestamp": "2026-09-22T09:00:03.000Z",
         "message": {"role": "toolResult", "toolCallId": "c1", "toolName": "bash",
                     "content": [{"type": "text", "text": "{\"seq\": 3}"}], "isError": False}},
        {"type": "message", "id": "a4", "timestamp": "2026-09-22T09:00:04.000Z",
         "message": {"role": "toolResult", "toolCallId": "c2", "toolName": "write",
                     "content": [{"type": "text", "text": "EROFS: read-only file system"}],
                     "isError": True}},
        {"type": "message", "id": "a5", "timestamp": "2026-09-22T09:00:05.000Z",
         "message": {"role": "assistant", "content": [
             {"type": "toolCall", "id": "c3", "name": "bash",
              "arguments": {"command": "lab-agent-gate plan wait"}}]}},
    ]
    path = tmp_path / "2026-09-22T09-00-00-000Z_s1.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\nnot json\n")
    return path


def test_calls_are_paired_with_their_results(tmp_path):
    calls = at.tool_calls(session(tmp_path))
    assert [(c["tool"], c["error"]) for c in calls] == [("bash", False), ("write", True),
                                                          ("bash", None)]
    assert calls[1]["output"] == "EROFS: read-only file system"


def test_lines_show_time_tool_state_and_the_command(tmp_path):
    lines = [at.format_call(c, 120, False) for c in at.tool_calls(session(tmp_path))]
    assert lines[0] == "09:00:02  bash   ok   lab-agent-gate journal append --text 'a; b'"
    assert lines[1].startswith("09:00:02  write  ERR  /repo/x.txt")
    assert " …  " in lines[2]                       # no result yet


def test_filters(tmp_path, capsys):
    path = session(tmp_path)
    assert at.main([str(path), "--errors"]) == 0
    out = capsys.readouterr().out
    assert "1 call(s)" in out and "/repo/x.txt" in out
    at.main([str(path), "--grep", "plan wait", "--output"])
    out = capsys.readouterr().out
    assert "1 call(s)" in out and "plan wait" in out


def test_long_values_are_cut(tmp_path):
    assert at.short("x" * 300, 50) == "x" * 49 + "…"
