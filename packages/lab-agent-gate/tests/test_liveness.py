import json
import os
from datetime import datetime, timezone

from lab_agent_gate import operator_actions
from lab_agent_gate._files import read_jsonl
from lab_agent_gate.liveness import Watchdog
from lab_agent_gate.notify import NullBackend


def kinds(findings):
    return [f["kind"] for f in findings]


def test_the_agent_socket_has_no_watchdog(agent):
    import pytest

    from lab_agent_gate.client import GatewayError

    with pytest.raises(GatewayError) as e:
        agent._call("POST", "/watchdog", json={"campaign": "c1"})
    assert e.value.code == "not_on_this_socket"


def test_quiet_when_nothing_is_wrong(services):
    assert operator_actions.watchdog(services.cfg, "c1") == {"findings": []}
    assert read_jsonl(services.cfg.notify_file) == []
    assert services.audit.tail(1)[0]["event"] == "watchdog.sweep"


def test_llm_down_flag(services):
    services.cfg.llm_flag_file.parent.mkdir(parents=True, exist_ok=True)
    services.cfg.llm_flag_file.write_text("3 consecutive failures: HTTP 503\n")
    f = operator_actions.watchdog(services.cfg, "c1")["findings"]
    assert kinds(f) == ["llm_down"] and "503" in f[0]["detail"]
    sent = read_jsonl(services.cfg.notify_file)
    assert sent[-1]["alert"] == "llm_down" and sent[-1]["outcome"] == "sent"


def test_llm_down_alerts_once_per_outage(services):
    flag = services.cfg.llm_flag_file
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("3 consecutive failures: HTTP 500\n")
    operator_actions.watchdog(services.cfg, "c1")
    operator_actions.watchdog(services.cfg, "c1")      # same outage: found, not sent again
    assert [n["alert"] for n in read_jsonl(services.cfg.notify_file)] == ["llm_down"]
    flag.unlink()
    operator_actions.watchdog(services.cfg, "c1")
    flag.write_text("3 consecutive failures: HTTP 502\n")
    operator_actions.watchdog(services.cfg, "c1")      # a new outage alerts again
    assert [n["alert"] for n in read_jsonl(services.cfg.notify_file)] == ["llm_down", "llm_down"]


def test_a_growing_count_is_the_same_outage_and_a_second_backend_is_news(services):
    flag = services.cfg.llm_flag_file
    flag.parent.mkdir(parents=True, exist_ok=True)
    institute = "2026-12-22T01:00:00+00:00 institute: {} consecutive failures: {}\n"
    openrouter = "2026-12-22T01:20:00+00:00 openrouter: 1 consecutive failures: HTTP 402 (no credit left)\n"

    def alerts(text):
        flag.write_text(text)
        operator_actions.watchdog(services.cfg, "c1")
        return len(read_jsonl(services.cfg.notify_file))

    assert alerts(institute.format(3, "HTTP 503")) == 1
    assert alerts(institute.format(7, "ConnectError")) == 1
    assert alerts(institute.format(9, "HTTP 503") + openrouter) == 2
    assert alerts(openrouter) == 2                    # one is back: nothing new is down
    assert alerts(openrouter + institute.replace("T01:00", "T02:00").format(3, "HTTP 503")) == 3   # down again


def test_an_alert_that_wasnt_sent_is_tried_again(services, monkeypatch):
    flag = services.cfg.llm_flag_file
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("3 consecutive failures: HTTP 500\n")
    with monkeypatch.context() as m:
        m.setattr(NullBackend, "post", lambda self, msg: False)      # the notifier is down
        operator_actions.watchdog(services.cfg, "c1")
    operator_actions.watchdog(services.cfg, "c1")
    operator_actions.watchdog(services.cfg, "c1")
    assert [n["outcome"] for n in read_jsonl(services.cfg.notify_file)] == ["failed", "sent"]


# --- agent_idle: from pi's session file --------------------------------------

T0 = datetime(2026, 10, 10, 11, 0, tzinfo=timezone.utc).timestamp()


def _line(i, minutes, role, stop=None):
    ts = datetime.fromtimestamp(T0 + minutes * 60, timezone.utc).isoformat().replace("+00:00", "Z")
    msg = {"role": role, "content": [{"type": "text", "text": "anything the agent wrote"}]}
    if stop:
        msg["stopReason"] = stop
    return json.dumps({"type": "message", "id": f"m{i}", "timestamp": ts, "message": msg})


def _session(tmp_path, lines):
    d = tmp_path / "sessions" / "c1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-10-10T11-00-00-000Z_x.jsonl").write_text("\n".join(lines) + "\n")
    return d


def _dog(services, tmp_path, d, now_min):
    return Watchdog(services.notifier, services.audit, llm_flag=services.cfg.llm_flag_file,
                    state_file=tmp_path / "watchdog.json", session_dir=d,
                    clock=lambda: T0 + now_min * 60)


def test_a_long_turn_that_ended_is_reported_once(services, tmp_path):
    d = _session(tmp_path, [_line(1, 0, "user"), _line(2, 5, "assistant", "toolUse"),
                            _line(3, 6, "toolResult"), _line(4, 240, "assistant", "stop")])
    assert _dog(services, tmp_path, d, 250).sweep("c1") == []          # idle 10 min: not yet
    f = _dog(services, tmp_path, d, 260).sweep("c1")
    assert kinds(f) == ["agent_idle"] and "4.0 h turn" in f[0]["detail"]
    _dog(services, tmp_path, d, 400).sweep("c1")                         # same turn: not sent again
    sent = read_jsonl(services.cfg.notify_file)
    assert [n["alert"] for n in sent] == ["agent_idle"]
    assert "anything the agent wrote" not in json.dumps(sent)


def test_a_pipe_or_a_dangling_link_among_the_sessions_is_passed_over(services, tmp_path):
    d = _session(tmp_path, [_line(1, 0, "user"), _line(4, 240, "assistant", "stop")])
    os.mkfifo(d / "z.jsonl")
    (d / "zz.jsonl").symlink_to(d / "gone.jsonl")
    assert kinds(_dog(services, tmp_path, d, 260).sweep("c1")) == ["agent_idle"]


def test_a_chat_reply_or_a_pending_question_is_not_idle(services, tmp_path):
    chat = _session(tmp_path, [_line(1, 0, "user"), _line(2, 3, "assistant", "stop")])
    assert _dog(services, tmp_path, chat, 120).sweep("c1") == []
    waiting = _session(tmp_path, [_line(1, 0, "user"), _line(2, 60, "assistant", "toolUse")])
    assert _dog(services, tmp_path, waiting, 600).sweep("c1") == []
    assert read_jsonl(services.cfg.notify_file) == []


# --- what the page reads: watchdog.json's findings ---------------------------

def test_the_state_file_says_what_was_found_and_since_when(services, tmp_path):
    d = _session(tmp_path, [_line(1, 0, "user"), _line(2, 240, "assistant", "stop")])
    _dog(services, tmp_path, d, 260).sweep("c1")
    state = json.loads((tmp_path / "watchdog.json").read_text())
    assert state["sent"] == {"agent_idle": "m2"}
    [found] = state["findings"]
    assert found["kind"] == "agent_idle" and "idle 20 min" in found["detail"]
    assert found["since"] == datetime.fromtimestamp(T0 + 240 * 60, timezone.utc).isoformat(timespec="seconds")
    assert "anything the agent wrote" not in json.dumps(state)


def test_the_findings_go_when_the_fault_does(services, tmp_path):
    flag = services.cfg.llm_flag_file
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("3 consecutive failures: HTTP 503\n")
    dog = Watchdog(services.notifier, services.audit, llm_flag=flag, state_file=tmp_path / "watchdog.json")
    dog.sweep("c1")
    state = json.loads((tmp_path / "watchdog.json").read_text())
    assert [f["kind"] for f in state["findings"]] == ["llm_down"] and state["findings"][0]["since"]
    flag.unlink()
    dog.sweep("c1")
    state = json.loads((tmp_path / "watchdog.json").read_text())
    assert state["findings"] == [] and state["sent"] == {}

