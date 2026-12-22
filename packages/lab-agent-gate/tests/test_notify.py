import dataclasses

import httpx
import pytest

from lab_agent_gate._files import read_jsonl
from lab_agent_gate.notify import (MattermostBackend, Message, Notifier, NullBackend, Option,
                                  Question, RateLimiter, alert_message, question_message)

Q = Question("timed", "Next phase", "Screen oven temperatures next,\nor pressures?",
             (Option("Temperatures", "the bigger lever"), Option("Pressures")), recommended=1)


def test_question_message_is_a_card():
    msg = question_message("c1", Q, 900.0)
    assert msg == Message(
        title="[lab-agent-gate] question (timed) · campaign `c1`",
        heading="Next phase",
        text=(":alarm_clock: Without an answer in pi by **00:15 UTC** "
              "the agent takes option **1**.\n\n"
              "Screen oven temperatures next,\nor pressures?\n\n"
              "1. **Temperatures** _(recommended)_ — the bigger lever\n"
              "2. **Pressures**"),
        color="#2F81F7")
    blocking = question_message("c1", dataclasses.replace(Q, mode="blocking", recommended=None),
                                None)
    assert blocking.color == "#E8A317"
    assert blocking.text.startswith(
        ":hourglass_flowing_sand: The agent waits in pi until you answer.\n\n")


@pytest.mark.parametrize("change, problem", [
    ({"header": "x" * 25}, "header is longer than 24"),
    ({"question": "x" * 1001}, "question is longer than 1000"),
    ({"question": " "}, "question is empty"),
    ({"options": (Option("a"),)}, "2 to 4 options"),
    ({"options": (Option("a"), Option(""))}, "option 2 has no label"),
    ({"options": (Option("a"), Option("x" * 61))}, "option 2 label is longer than 60"),
    ({"options": (Option("a"), Option("b", "x" * 201))}, "description is longer than 200"),
    ({"question": "run ```rm```"}, "contains a backtick"),
    ({"question": "see https://example.org"}, "contains a link"),
    ({"options": (Option("a"), Option("b", "WWW.example.org"))}, "contains a link"),
    ({"question": "hidden\u202eevil"}, "control character"),     # right-to-left override
    ({"question": "tab\there"}, "control character"),
    ({"header": "two\nlines"}, "control character"),            # newlines only in the question
    ({"recommended": 3}, "recommended must be"),
    ({"recommended": None}, "timed question needs recommended"),
    ({"mode": "urgent"}, "mode must be"),
])
def test_question_limits(change, problem):
    assert Q.problem() is None
    assert problem in dataclasses.replace(Q, **change).problem()


def test_null_backend_and_log(tmp_path):
    n = Notifier(NullBackend(), tmp_path / "notify.jsonl")
    assert n.question("c1", Q, 0.0) is None          # sent: no reason
    assert n.alert("kill_switch", "engaged by alice")
    log = read_jsonl(tmp_path / "notify.jsonl")
    assert [l["outcome"] for l in log] == ["sent", "sent"]
    assert log[0]["mode"] == "timed" and log[0]["campaign"] == "c1"
    assert "Screen oven temperatures" in log[0]["message"]   # what left the lab


def test_rate_limit_drops_and_logs(tmp_path):
    clock = [0.0]
    n = Notifier(NullBackend(), tmp_path / "notify.jsonl", question_rate_per_hour=2,
                 clock=lambda: clock[0])
    assert n.question("c1", Q) is None and n.question("c1", Q) is None
    assert "rate limit" in n.question("c1", Q)
    assert read_jsonl(tmp_path / "notify.jsonl")[-1]["outcome"] == "dropped"
    clock[0] += 1800  # half an hour refills one token at 2/h
    assert n.question("c1", Q) is None


def test_rate_limiter_refill():
    clock = [0.0]
    rl = RateLimiter(60, clock=lambda: clock[0])
    for _ in range(60):
        assert rl.allow()
    assert not rl.allow()
    clock[0] += 60
    assert rl.allow()


def test_backend_error_never_propagates(tmp_path):
    class Boom(NullBackend):
        def post(self, msg):
            raise ConnectionError("down")

    n = Notifier(Boom(), tmp_path / "notify.jsonl")
    assert n.alert("test", "x") is False
    assert n.question("c1", Q) == "ConnectionError: down"   # the agent is told why
    assert read_jsonl(tmp_path / "notify.jsonl")[-1]["outcome"] == "failed"


def mattermost(status=None):
    """A MattermostBackend on a mock transport; returns (backend, requests seen)."""
    seen = []
    ids = {"/api/v4/users/me": "bot1", "/api/v4/users/username/anna": "user1",
           "/api/v4/channels/direct": "dm1", "/api/v4/posts": "post1"}

    def handler(request):
        seen.append(request)
        code = (status or {}).get(request.url.path, 201 if request.method == "POST" else 200)
        return httpx.Response(code, json={"id": ids[request.url.path]})

    b = MattermostBackend("https://mm.example.org:8065/", "anna", "tok",
                          transport=httpx.MockTransport(handler))
    return b, seen


def test_mattermost_opens_the_dm_once_then_posts():
    import json

    b, seen = mattermost()
    msg = Message(title="T", text="B", color="#D24B4E", heading="H")
    assert b.post(msg) and b.post(msg)
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/api/v4/users/me"), ("GET", "/api/v4/users/username/anna"),
        ("POST", "/api/v4/channels/direct"), ("POST", "/api/v4/posts"),
        ("POST", "/api/v4/posts")]
    assert all(r.headers["authorization"] == "Bearer tok" for r in seen)
    assert seen[0].url.host == "mm.example.org" and seen[0].url.port == 8065
    assert json.loads(seen[2].content) == ["bot1", "user1"]
    assert json.loads(seen[3].content) == {
        "channel_id": "dm1", "message": "**T**",
        "props": {"attachments": [{"fallback": "T", "color": "#D24B4E", "title": "H",
                                   "text": "B"}]}}


@pytest.mark.parametrize("path", ["/api/v4/users/username/anna", "/api/v4/posts"])
def test_mattermost_failure_is_logged_not_raised(tmp_path, path):
    b, _ = mattermost({path: 404 if "username" in path else 403})
    n = Notifier(b, tmp_path / "notify.jsonl")
    assert n.alert("test", "x") is False
    (entry,) = read_jsonl(tmp_path / "notify.jsonl")
    assert entry["outcome"] == "failed" and "tok" not in entry["error"]


def test_build_notifier_backend_from_config(tmp_path):
    from lab_agent_gate.config import GatewayConfig
    from lab_agent_gate.notify import build_notifier_backend

    secrets = tmp_path / "s"
    secrets.mkdir()

    def cfg(**env):
        return GatewayConfig.from_env({"LAB_AGENT_GATE_SECRETS_DIR": str(secrets),
                                       "LAB_AGENT_GATE_STATE_DIR": str(tmp_path / "state"), **env})

    mm = {"LAB_AGENT_GATE_NOTIFIER": "mattermost",
          "LAB_AGENT_GATE_MATTERMOST_URL": "https://mm:8065",
          "LAB_AGENT_GATE_MATTERMOST_USER": "anna"}
    assert build_notifier_backend(cfg()).name == "null"
    with pytest.raises(ValueError, match="unknown notifier"):
        build_notifier_backend(cfg(LAB_AGENT_GATE_NOTIFIER="email"))
    with pytest.raises(ValueError):                       # no token yet
        build_notifier_backend(cfg(**mm))
    (secrets / "mattermost_bot_token").write_text("tok\n")
    for missing in ("LAB_AGENT_GATE_MATTERMOST_URL", "LAB_AGENT_GATE_MATTERMOST_USER"):
        with pytest.raises(ValueError):
            build_notifier_backend(cfg(**{k: v for k, v in mm.items() if k != missing}))
    b = build_notifier_backend(cfg(**mm))
    assert (b.name, b.url, b.username) == ("mattermost", "https://mm:8065", "anna")


def test_a_setups_messages_carry_its_name_and_go_to_its_operator(tmp_path):
    """Multi-setup I3: `[<setup>]` on every message; the recipient is the manifest's operator."""
    import shutil

    from fakes import TEST_SETUPS
    from lab_agent_gate.config import GatewayConfig
    from lab_agent_gate.lab import Lab
    from lab_agent_gate.notify import build_notifier, build_notifier_backend

    lab = Lab(tmp_path / "lab")
    shutil.copytree(TEST_SETUPS / "liquid-gc", lab.setup_dir("liquid-gc"))
    lab.secrets_dir.mkdir()
    (lab.secrets_dir / "mattermost_bot_token").write_text("tok\n")
    lab.lab_file.write_text("page: {url: 'http://localhost:8420', user: operator}\n"
                            "notifier: {kind: none}\n"
                            "rates: {questions_per_hour: 10, alerts_per_hour: 30}\n")
    cfg = GatewayConfig.for_setup("liquid-gc", lab)
    cfg.ensure_dirs()
    n = build_notifier(cfg)                       # the null backend: records what it sends
    n.alert("kill_switch", "engaged by me")
    n.question("c1", Q, 900.0)
    titles = [msg.title for msg in n.backend.sent]
    assert titles == ["[liquid-gc] alert", "[liquid-gc] question (timed) · campaign `c1`"]
    mm = dataclasses.replace(cfg, notifier="mattermost", mattermost_url="https://mm:8065")
    assert build_notifier_backend(mm).username == "anna"


# ---- the link to the question's card on the lab page ----

def test_a_questions_message_ends_with_a_link_to_its_card(tmp_path):
    n = Notifier(NullBackend(), tmp_path / "notify.jsonl", page_url="http://localhost:8420",
                 setup="sim-gc")
    q = Question("blocking", "Next", "Go on?", (Option("Yes"), Option("No")))
    assert n.question("2026-11-16-hexane", q, None, "call_abc123") is None
    msg = n.backend.sent[-1]
    assert msg.text.endswith(
        "[Answer in the web interface](http://localhost:8420/setups/sim-gc/campaigns/"
        "2026-11-16-hexane#q-call_abc123)")


@pytest.mark.parametrize("tool_call_id", [
    "functions.ask_operator:0", "a b", ")[x](http://evil.example", "\u0007", "é"])
def test_a_tool_call_id_never_breaks_out_of_the_link(tool_call_id):
    from lab_agent_gate.notify import question_link

    link = question_link("http://localhost:8420", "sim-gc", "c1", tool_call_id)
    if link is not None:
        prefix = "http://localhost:8420/setups/sim-gc/campaigns/c1#q-"
        assert link.startswith(prefix)
        assert all(c.isalnum() or c in "%-._~" for c in link[len(prefix):]), link


@pytest.mark.parametrize("page_url, setup, tool_call_id", [
    (None, "sim-gc", "t1"), ("http://localhost:8420", None, "t1"),
    ("http://localhost:8420", "sim-gc", None), ("http://localhost:8420", "sim-gc", "x" * 129)])
def test_no_link_without_every_part(tmp_path, page_url, setup, tool_call_id):
    n = Notifier(NullBackend(), tmp_path / "notify.jsonl", page_url=page_url, setup=setup)
    q = Question("blocking", "Next", "Go on?", (Option("Yes"), Option("No")))
    n.question("c1", q, None, tool_call_id)
    assert "web interface" not in n.backend.sent[-1].text


def test_an_alert_names_every_device_and_what_to_do():
    detail = ("check the gas flows: ['mfc_ar', 'mfc_c2h4', 'mfc_co', 'mfc_co2', 'mfc_h2', 'mfc_n2'] not back at "
              "their safe values after c_007: mfc_n2: no answer; close the valves by hand")
    assert alert_message("device_not_safe", detail).text == f"device_not_safe: {detail}"
    assert len(alert_message("test", "x" * 1000).text) == len("test: ") + 300
