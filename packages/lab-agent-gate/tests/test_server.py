import threading
import time

import httpx
import pytest
from starlette.testclient import TestClient

from lab_agent_gate.client import GatewayClient, GatewayError
from lab_agent_gate.config import GatewayConfig
from lab_agent_gate.server import build_app, build_services


@pytest.mark.parametrize("method, path", [
    ("POST", "/kill"), ("DELETE", "/kill"), ("POST", "/watchdog"), ("POST", "/notify/test"),
])
def test_the_gateway_has_no_operator_routes(agent, method, path):
    """The operator's commands run on the host (operator_actions.py), not here."""
    assert agent.health()["role"] == "agent"
    with pytest.raises(GatewayError) as e:
        agent._call(method, path, json={"by": "me", "campaign": "c1"})
    assert e.value.status in (404, 405)


@pytest.mark.parametrize("method, path", [
    ("POST", "/ask"), ("GET", "/questions"), ("POST", "/answer"),
    ("GET", "/budget"), ("POST", "/budget"), ("POST", "/budget/reset"),
])
def test_questions_and_budget_routes_are_gone(agent, method, path):
    """Removed 2026-09-22: questions live in pi, the budget is the agent's."""
    with pytest.raises(GatewayError) as e:
        agent._call(method, path, json={})
    assert e.value.status in (404, 405)


def test_status_journal_kill(agent, services):
    from lab_agent_gate import operator_actions

    st = agent.status("c1")
    assert st["kill_switch"]["engaged"] is False and st["plan"] == {"running": False}
    assert st["usage"] == {"first_plan_at": None, "elapsed_h": 0.0, "instrument_h": 0.0,
                           "runs": 0, "injections": 0}

    agent.journal_append("c1", "agent", "Phase 1 complete; operator said go.")
    assert agent.status("c1")["journal_tail"][-1]["author"] == "agent"

    operator_actions.engage(services.cfg.state_dir, by="alice")
    assert agent.kill_status()["engaged"] and agent.health()["kill_switch"]
    operator_actions.clear(services.cfg, by="alice")
    assert not agent.kill_status()["engaged"]

    events = [l["event"] for l in agent.audit(20)]
    assert {"journal.append", "kill.engage", "kill.clear"} <= set(events)
    assert services.audit.verify() is None


def _client(svc):
    return GatewayClient.from_http_client(TestClient(build_app(svc), base_url="http://gateway"))


def test_devices_show_each_devices_type_limits_and_safe_value(svc, gc_svc):
    assert _client(svc).devices() == {
        "gc": {"type": "GCDetector", "limits": None, "safe": None},
        "N2_mfc": {"type": "MassFlowController", "limits": [0.0, 200.0], "safe": 0.0},
        "CH4_mfc": {"type": "MassFlowController", "limits": [0.0, 50.0], "safe": 0.0}}
    assert list(_client(gc_svc).devices()) == ["gc"]


def test_plan_list_is_the_setups_plans(svc):
    from dataclasses import replace

    listed = _client(svc).plan_list()
    assert [p["name"] for p in listed] == ["injections"]
    assert listed[0]["summary"].startswith("One injection per entry")
    svc.cfg = replace(svc.cfg, setup=replace(svc.cfg.setup, plans=()))
    assert _client(svc).plan_list() == []


def test_plan_describe_is_the_plans_schema(svc, gc_svc):
    from lab_agent_gate.plans import config_model

    for s in (svc, gc_svc):
        d = _client(s).plan_describe("injections")
        model = config_model("injections", s.cfg)
        assert d["schema"] == model.model_json_schema()
        assert d["doc"].startswith("One injection per entry")
        for example in d["examples"]:
            model.model_validate(example)            # the examples fit this setup
    with pytest.raises(GatewayError) as e:
        _client(svc).plan_describe("blank")
    assert e.value.status == 404 and e.value.code == "no_such_plan"


def test_status_refuses_a_campaign_that_could_become_a_path(agent):
    with pytest.raises(GatewayError) as e:
        agent.status("../other")
    assert e.value.status == 422 and e.value.code == "bad_campaign"


def test_validation_errors_are_4xx(agent):
    with pytest.raises(GatewayError) as e:
        agent.journal_append("c", "robot", "x")
    assert e.value.status == 422


def test_plan_stop_without_a_running_plan_is_refused(agent):
    with pytest.raises(GatewayError) as e:
        agent.plan_stop()
    assert (e.value.status, e.value.code) == (409, "no_plan_running")


def test_plan_stop_marks_the_running_plan(agent, services):
    from lab_agent_gate._files import write_json

    write_json(services.cfg.plan_status_file, {"running": True, "campaign": "C1", "tag": "t_001"})
    r = agent.plan_stop()
    assert r["stop_requested"] is True and r["tag"] == "t_001"
    assert agent.plan_status()["stop_requested"]["by"] == "agent"
    assert services.audit.tail(1)[0]["event"] == "plan.stop_requested"


def test_over_unix_socket(services, tmp_path):
    """One real uvicorn process per role, on unix sockets, as deployed."""
    import uvicorn

    from lab_agent_gate.server import build_app

    sock = tmp_path / "agent.sock"
    config = uvicorn.Config(build_app(services), uds=str(sock), log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.05)
    try:
        c = GatewayClient(str(sock))
        assert c.health()["role"] == "agent"
        with pytest.raises(GatewayError):
            c._call("POST", "/kill", json={"by": "me"})
        c.close()
    finally:
        server.should_exit = True
        t.join(timeout=5)


# ---- plan routes -----------------------------------------------------------


def test_plan_status_is_idle_before_anything_runs(agent):
    assert agent.plan_status() == {"running": False}


def with_scratch(services, tmp_path):
    """A setup (``testrig``) and its scratch dir, as `gc-agent serve` gives them."""
    from dataclasses import replace

    from fakes import gateway_config, make_setups

    cfg = gateway_config(make_setups(tmp_path), "testrig")
    services.cfg = replace(cfg, scratch_dir=cfg.scratch_dir)
    return cfg.scratch_dir


# one injection, gas left as it is: a valid `injections` config
INJECTIONS = {"campaign": "C1", "label": "t", "injections": [{"method": "M"}]}


def test_an_unknown_plan_is_refused(agent, services, tmp_path):
    with_scratch(services, tmp_path)
    with pytest.raises(GatewayError) as e:
        agent.plan_run("rm-rf", "p.json")
    assert e.value.status == 404 and e.value.code == "no_such_plan"


def test_plan_run_refuses_a_config_outside_the_scratch_dir(agent, services, tmp_path):
    with_scratch(services, tmp_path)
    for path in ("/etc/shadow", "../../etc/passwd"):
        with pytest.raises(GatewayError) as e:
            agent.plan_run("injections", path)
        assert e.value.code == "outside_scratch"


def test_plan_run_without_a_setup_is_not_configured(agent):
    """The single-setup layout (from_env) has no setup: refused before the
    scratch folder is looked at (plans/__init__.py)."""
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "p.json")
    assert e.value.status == 503 and e.value.code == "not_configured"


def test_plan_run_validates_against_the_plans_own_config(agent, services, tmp_path):
    import json as _json

    scratch = with_scratch(services, tmp_path)
    # the old `blank` config is not a valid `injections` config
    (scratch / "p.json").write_text(_json.dumps({"campaign": "C1", "label": "t", "method": "M"}))
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "p.json")
    assert e.value.status == 422 and e.value.code == "invalid_config"


def test_plan_run_refuses_an_oversized_config(agent, services, tmp_path):
    from lab_agent_gate.instrument.plan_configs import MAX_CONFIG_BYTES

    scratch = with_scratch(services, tmp_path)
    (scratch / "big.json").write_text(" " * (MAX_CONFIG_BYTES + 1))
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "big.json")
    assert e.value.status == 422 and e.value.code == "config_too_large"


def test_plan_run_refuses_a_fifo_instead_of_blocking_on_it(agent, services, tmp_path):
    import os

    scratch = with_scratch(services, tmp_path)
    os.mkfifo(scratch / "pipe.json")
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "pipe.json")
    assert e.value.code == "unreadable_config"


@pytest.mark.parametrize("chunked", [False, True])
def test_an_oversized_request_body_is_refused(services, chunked):
    from lab_agent_gate.server import MAX_BODY_BYTES

    body = b"x" * (MAX_BODY_BYTES + 1)
    content = (body[i:i + 65536] for i in range(0, len(body), 65536)) if chunked else body
    c = TestClient(build_app(services), base_url="http://gateway")
    r = c.post("/journal", content=content, headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json()["detail"]["error"] == "body_too_large"


def test_plan_run_passes_the_summary_through(agent, services, tmp_path, monkeypatch):
    import json as _json

    from lab_agent_gate.instrument import runner

    scratch = with_scratch(services, tmp_path)
    (scratch / "p.json").write_text(_json.dumps(INJECTIONS))
    seen = {}

    def fake_start(name, cfg, svc):
        seen["name"], seen["method"] = name, cfg.injections[0].method
        return {"started": True, "tag": "t_001", "sidecar_path": "/x/t.json",
                "log_path": "/x/t.log"}

    monkeypatch.setattr(runner, "start_plan", fake_start)
    assert agent.plan_run("injections", "p.json")["tag"] == "t_001"
    assert seen == {"name": "injections", "method": "M"}


def test_plan_run_maps_a_refusal_to_409(agent, services, tmp_path, monkeypatch):
    import json as _json

    from lab_agent_gate.instrument import runner
    from lab_agent_gate.safety.guard import Refused

    scratch = with_scratch(services, tmp_path)
    (scratch / "p.json").write_text(_json.dumps(INJECTIONS))

    def refuse(name, cfg, svc):
        raise Refused("kill_switch", "kill switch is engaged")

    monkeypatch.setattr(runner, "start_plan", refuse)
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "p.json")
    assert e.value.status == 409 and e.value.code == "kill_switch"


@pytest.mark.parametrize("error, status, code", [
    (httpx.HTTPStatusError("x", request=httpx.Request("GET", "http://gc/methods/X/parameters"),
                           response=httpx.Response(500, text="boom")), 502, "upstream_error"),
    (httpx.ConnectError("refused", request=httpx.Request("GET", "http://gc/methods")),
     503, "upstream_unreachable"),
])
def test_gc_server_failures_are_named_not_a_bare_500(agent, services, tmp_path, monkeypatch,
                                                     error, status, code):
    import json as _json

    from lab_agent_gate.instrument import runner

    scratch = with_scratch(services, tmp_path)
    (scratch / "p.json").write_text(_json.dumps(INJECTIONS))

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(runner, "start_plan", fail)
    with pytest.raises(GatewayError) as e:
        agent.plan_run("injections", "p.json")
    assert (e.value.status, e.value.code) == (status, code)
    assert "http://gc/" in e.value.detail


def test_inspect_without_the_ro_key_file_is_not_configured(tmp_path):
    cfg = GatewayConfig.from_env({
        "LAB_AGENT_GATE_STATE_DIR": str(tmp_path / "state"),
        "LAB_AGENT_GATE_SECRETS_DIR": str(tmp_path / "secrets"),
        "LAB_AGENT_GATE_TILED_URI": "http://localhost:8000",
    })
    assert cfg.tiled_ro_key_file == tmp_path / "secrets" / "tiled_ro_key"
    services = build_services(cfg)
    agent = GatewayClient.from_http_client(
        TestClient(build_app(services), base_url="http://gateway"))
    with pytest.raises(GatewayError) as e:
        agent.inspect_runs()
    assert e.value.status == 503 and e.value.code == "tiled_not_configured"


# ---- the question notification (ask_operator in pi) -------------------------------------


QUESTION = {"header": "Next phase", "question": "Temperatures or pressures?",
            "options": [{"label": "Temperatures", "description": "bigger lever"},
                        {"label": "Pressures"}],
            "recommended": 1}


def test_a_question_notification_carries_the_question(agent, services, monkeypatch):
    from lab_agent_gate import server

    monkeypatch.setattr(server, "now_ts", lambda: 0.0)
    assert agent.notify_question("c1", "timed", QUESTION) == {"sent": True}   # nothing about where
    msg = services.notifier.backend.sent[-1]
    assert msg.title == "[lab-agent-gate] question (timed) · campaign `c1`"
    assert "by **00:15 UTC** the agent takes option **1**" in msg.text   # due computed here
    assert msg.heading == "Next phase"
    assert "\n\nTemperatures or pressures?\n\n" in msg.text
    entry = services.audit.tail(1)[0]
    assert entry["event"] == "notify.question" and entry["args"]["options"] == 2


def test_notify_question_says_why_it_was_not_sent(agent, services):
    def down(msg):
        raise ConnectionError("mattermost unreachable")

    services.notifier.backend.post = down
    assert agent.notify_question("c1", "timed", QUESTION) == {
        "sent": False, "reason": "ConnectionError: mattermost unreachable"}


@pytest.mark.parametrize("campaign, mode, question, code", [
    ("../x", "blocking", QUESTION, "bad_campaign"),
    ("c1", "urgent", QUESTION, "bad_mode"),
    ("c1", "timed", {**QUESTION, "recommended": None}, "bad_question"),
    ("c1", "blocking", {**QUESTION, "question": "x" * 1001}, "bad_question"),
    ("c1", "blocking", {**QUESTION, "question": "see http://evil.org"}, "bad_question"),
    ("c1", "blocking", {**QUESTION, "header": "`x`"}, "bad_question"),
])
def test_a_question_notification_over_a_limit_is_refused(agent, services, campaign, mode,
                                                         question, code):
    with pytest.raises(GatewayError) as e:
        agent.notify_question(campaign, mode, question)
    assert e.value.status == 422 and e.value.code == code
    assert services.notifier.backend.sent == []           # refused, not truncated


# ---- the API asks the runner for a run and waits for the run's answer ----


def _write_config(svc, body=None):
    import json as _json

    (svc.cfg.scratch_dir / "p.json").write_text(_json.dumps(body or {
        "campaign": "C1", "label": "t", "injections": [{"method": "M_A"}]}))
    return "p.json"


def _fake_run(svc, then, timeout=10.0):
    """A thread standing in for the run: once the request is in ``plan.json``,
    it calls ``then(status)``."""
    from lab_agent_gate.instrument.runs import RunStatus

    status = RunStatus(svc.cfg.plan_status_file)

    def run():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if status.read().get("phase") == "requested":
                then(status)
                return
            time.sleep(0.02)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def _runs_then_ends(status):
    status.running()
    status.finish({"n_injections": 1}, None)


@pytest.mark.usefixtures("runners_up")
@pytest.mark.parametrize("then", [lambda s: s.running(), _runs_then_ends],
                         ids=["running", "ran-and-ended-before-the-api-looked"])
def test_plan_run_answers_started_once_the_run_is_running(svc, then):
    _fake_run(svc, then)
    answer = _client(svc).plan_run("injections", _write_config(svc))
    assert answer["started"] is True and answer["tag"] == "t_001"
    assert answer["plan"] == "injections" and answer["campaign"] == "C1"
    assert answer["log_path"].endswith("C1/t_001.log")
    assert answer["sidecar_path"].endswith("C1/t_001.json")


@pytest.mark.usefixtures("runners_up")
def test_plan_run_answers_still_starting_after_its_wait(svc, monkeypatch):
    from lab_agent_gate.instrument import runner

    monkeypatch.setattr(runner, "START_WAIT_S", 0.3)
    answer = _client(svc).plan_run("injections", _write_config(svc))
    assert answer["started"] is False and answer["starting"] is True
    assert answer["tag"] == "t_001" and "plan status" in answer["detail"]


@pytest.mark.usefixtures("runners_up")
@pytest.mark.parametrize("code, http", [("no_such_method", 409), ("limit", 409),
                                        ("kill_switch", 409), ("device_unloadable", 409),
                                        ("upstream_unreachable", 503), ("run_failed", 500)])
def test_plan_run_returns_the_runs_refusal(svc, code, http):
    _fake_run(svc, lambda s: s.finish(None, f"{code}: what the run said", code=code))
    with pytest.raises(GatewayError) as e:
        _client(svc).plan_run("injections", _write_config(svc))
    assert (e.value.status, e.value.code) == (http, code)
    assert e.value.detail == "what the run said"


def test_plan_run_without_a_runner_is_refused_at_once(svc):
    started = time.monotonic()
    with pytest.raises(GatewayError) as e:
        _client(svc).plan_run("injections", _write_config(svc))
    assert (e.value.status, e.value.code) == (503, "runner_not_running")
    assert time.monotonic() - started < 5
    assert not svc.cfg.plan_request_file.exists()
    from lab_agent_gate.instrument.runs import RunStatus

    assert RunStatus(svc.cfg.plan_status_file).read().get("running") is not True
    assert not (svc.cfg.exchange_dir / "runs" / "C1").exists()     # no tag used up
    assert _last_audit(svc)["event"] == "plan.refused"
    assert _last_audit(svc)["result"]["code"] == "runner_not_running"


def _last_audit(svc) -> dict:
    return svc.audit.tail(1)[0]


@pytest.mark.usefixtures("runners_up")
@pytest.mark.parametrize("refuse, status, code", [
    ("kill", 409, "kill_switch"),
    ("running", 409, "plan_running"),
    ("other_setup", 422, "campaign_of_other_setup"),
    ("no_plan", 404, "no_such_plan"),
])
def test_refusals_before_the_request_write_no_request(svc, gc_svc, refuse, status, code):
    from dataclasses import replace

    from lab_agent_gate._files import write_json

    if refuse == "kill":
        svc.kill.engage("tester")
    elif refuse == "running":
        write_json(svc.cfg.plan_status_file, {"running": True, "phase": "running",
                                              "plan": "injections", "tag": "x_001",
                                              "campaign": "C0"})
    elif refuse == "other_setup":
        (gc_svc.cfg.exchange_dir / "runs" / "C1").mkdir(parents=True)
    else:
        svc.cfg = replace(svc.cfg, setup=replace(svc.cfg.setup, plans=()))
    with pytest.raises(GatewayError) as e:
        _client(svc).plan_run("injections", _write_config(svc))
    assert (e.value.status, e.value.code) == (status, code)
    assert not svc.cfg.plan_request_file.exists()
    # A refusal never leaves the guard's "allowed" as the last word: the kill
    # switch is the guard's own refusal; an unknown plan is refused by the
    # route before the guard is asked; the rest are audited as the plan's.
    last = svc.audit.tail(1)[0] if svc.audit.tail(1) else {"event": None}
    if refuse == "kill":
        assert last["event"] == "guard.refused"
    elif refuse == "no_plan":
        assert last["event"] is None
    else:
        assert last["event"] == "plan.refused"
        assert last["result"]["code"] == code
        assert last["args"] == {"plan": "injections", "label": "t"}


def test_building_the_gateway_again_during_a_run_changes_nothing(svc, monkeypatch):
    """`gc-agent serve` stopped and started during a run: the run's files stay as they are."""
    import json as _json

    import uvicorn

    from lab_agent_gate import cli
    from lab_agent_gate._files import write_json

    write_json(svc.cfg.plan_status_file, {
        "running": True, "phase": "running", "plan": "injections", "campaign": "C1",
        "tag": "t_001", "pid": 4242, "pid_start": 123, "started": "2026-11-13T10:00:00+00:00"})
    write_json(svc.cfg.plan_request_file, {"plan": "injections", "tag": "t_001", "config": {}})
    before = (svc.cfg.plan_status_file.read_bytes(), svc.cfg.plan_request_file.read_bytes())

    again = build_services(svc.cfg)
    client = _client(again)
    assert client.health()["ok"] and client.plan_status()["phase"] == "running"
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, **kw: None)
    cli.serve_gateway(svc.cfg)
    assert (svc.cfg.plan_status_file.read_bytes(),
            svc.cfg.plan_request_file.read_bytes()) == before
    assert _json.loads(before[0])["running"] is True
