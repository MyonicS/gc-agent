import json

import pytest

from lab_agent_gate import cli


@pytest.fixture
def run_cli(agent, monkeypatch, capsys):
    """Run `lab-agent-gate ...`: socket requests go to the in-process app."""
    monkeypatch.setattr(cli, "GatewayClient", lambda sock, **kw: agent)
    # the fixture's close() would close the shared TestClient; keep it open
    monkeypatch.setattr(type(agent), "close", lambda self: None)

    def run(*argv):
        rc = cli.main(["--sock", "ag", *argv])
        out = capsys.readouterr()
        return rc, out.out, out.err

    return run


def result(out: str) -> dict:
    """An object result without its time stamp, to compare whole."""
    value = json.loads(out)
    value.pop("now_utc")
    return value


def test_the_agent_reads_the_kill_switch_and_cannot_set_it(run_cli, services):
    rc, out, _ = run_cli("health")
    assert rc == 0 and json.loads(out)["role"] == "agent"
    services.kill.engage("operator")
    rc, out, _ = run_cli("kill")                        # read through the gateway
    assert rc == 0 and json.loads(out)["engaged"]


@pytest.mark.parametrize("cmd", [["kill", "--engage"], ["kill", "--clear"], ["watchdog"],
                                 ["notify-test"],
                                 ["journal", "append", "--campaign", "c", "--author", "human",
                                  "--text", "x"]])
def test_the_operators_commands_are_gc_agents(cmd):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(cmd)


@pytest.mark.parametrize("cmd", [["ask"], ["answer"], ["questions"], ["budget", "show"]])
def test_questions_and_budget_commands_are_gone(cmd):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(cmd)


def test_plan_stop_parses_and_reports_no_running_plan(run_cli):
    rc, _, err = run_cli("plan", "stop")
    assert rc == 2 and json.loads(err)["error"] == "no_plan_running"


def test_object_results_and_errors_carry_the_time_lists_do_not(run_cli):
    rc, out, _ = run_cli("health")
    assert rc == 0 and json.loads(out)["now_utc"].endswith("+00:00")
    rc, _, err = run_cli("plan", "stop")
    assert rc == 2 and "now_utc" in json.loads(err)
    run_cli("journal", "append", "--campaign", "c1", "--text", "x")
    rc, out, _ = run_cli("journal", "tail", "--campaign", "c1")
    assert rc == 0 and isinstance(json.loads(out), list)   # each entry has its own ts


def test_output_caps_and_full(run_cli, tmp_path):
    long_text = "x" * 2000
    run_cli("journal", "append", "--campaign", "c1", "--text", long_text)
    rc, out, _ = run_cli("journal", "tail", "--campaign", "c1")
    text = json.loads(out)[0]["text"]
    assert len(text) < 600 and text.endswith("...<truncated; use --full>")
    full = tmp_path / "full.json"
    rc, out, _ = run_cli("--full", str(full), "journal", "tail", "--campaign", "c1")
    assert json.loads(out)["written"] == str(full)
    assert json.loads(full.read_text())[0]["text"] == long_text


def test_full_also_works_after_the_subcommand(run_cli, tmp_path):
    run_cli("journal", "append", "--campaign", "c1", "--text", "x" * 2000)
    full = tmp_path / "full.json"
    rc, out, _ = run_cli("journal", "tail", "--campaign", "c1", "--full", str(full))
    assert rc == 0 and result(out) == {"written": str(full)}
    assert len(json.loads(full.read_text())[0]["text"]) == 2000


def test_journal_authors(run_cli, agent):
    run_cli("journal", "append", "--campaign", "c1", "--text", "from the agent")
    rc, out, _ = run_cli("journal", "tail", "--campaign", "c1")
    assert [e["author"] for e in json.loads(out)] == ["agent"]
    with pytest.raises(Exception) as e:                  # the socket never takes "human"
        agent.journal_append("c1", "human", "signed as a human")
    assert e.value.code == "bad_entry"


def test_health_says_when_the_gateway_started(run_cli):
    rc, out, _ = run_cli("health")
    assert rc == 0 and json.loads(out)["started"].startswith("20")


def test_cap_truncates_long_lists():
    capped = cli.cap(list(range(500)))
    assert len(capped) == cli.MAX_ITEMS + 1 and "truncated" in capped[-1]


def test_unreachable_socket_exit_code(monkeypatch, capsys):
    rc = cli.main(["--sock", "/nonexistent/gateway.sock", "health"])
    assert rc == 3 and "gateway_unreachable" in capsys.readouterr().err


BLANK = json.dumps({"campaign": "C1", "label": "t1", "injections": [{"method": "M_A"}]})


def with_scratch(services, tmp_path, monkeypatch):
    """Two views of one scratch dir, as in the container: the agent's
    (LAB_AGENT_GATE_SCRATCH, the CLI's cwd) and the gateway's (scratch_dir)."""
    from dataclasses import replace

    from fakes import gateway_config, make_setups

    cfg = gateway_config(make_setups(tmp_path), "testrig")   # a setup, as `gc-agent serve` has
    scratch = cfg.scratch_dir
    (scratch / "runs").mkdir(parents=True)
    agent_view = tmp_path / "agent_view"
    agent_view.symlink_to(scratch)
    services.cfg = cfg
    (scratch / "runs" / "p1.json").write_text(BLANK)
    monkeypatch.setenv("LAB_AGENT_GATE_SCRATCH", str(agent_view))
    monkeypatch.chdir(agent_view / "runs")
    return scratch


def test_plan_status_and_run(run_cli, services, tmp_path, monkeypatch):
    from lab_agent_gate.instrument import runner

    rc, out, _ = run_cli("plan", "status")
    assert rc == 0 and result(out) == {"running": False}

    with_scratch(services, tmp_path, monkeypatch)
    monkeypatch.setattr(runner, "start_plan",
                        lambda name, cfg, svc, **kw: {"uid": "u1", "n_injections": 1, "plan": name})
    rc, out, _ = run_cli("plan", "injections", "--config", "p1.json")
    assert rc == 0 and result(out) == {"uid": "u1", "n_injections": 1, "plan": "injections"}


def test_config_paths_work_from_any_directory_and_either_spelling(
        run_cli, services, tmp_path, monkeypatch):
    # relative to the cwd, or absolute in the agent's view of scratch: both
    # reach the gateway as "runs/p1.json", which it resolves in its own view
    from lab_agent_gate.instrument import runner

    with_scratch(services, tmp_path, monkeypatch)
    seen = []

    def fake_run_plan(name, cfg, svc, **kw):
        seen.append(cfg.label)
        return {}

    monkeypatch.setattr(runner, "start_plan", fake_run_plan)
    import os
    agent_scratch = os.environ["LAB_AGENT_GATE_SCRATCH"]
    for spelling in ("p1.json", "../runs/p1.json", f"{agent_scratch}/runs/p1.json"):
        rc, _, err = run_cli("plan", "injections", "--config", spelling)
        assert rc == 0, err
    assert seen == ["t1", "t1", "t1"]


def test_a_config_outside_scratch_is_refused_before_the_gateway(
        run_cli, services, tmp_path, monkeypatch):
    with_scratch(services, tmp_path, monkeypatch)
    (tmp_path / "elsewhere.json").write_text(BLANK)
    rc, _, err = run_cli("plan", "injections", "--config", str(tmp_path / "elsewhere.json"))
    assert rc == 2 and json.loads(err)["error"] == "outside_scratch"


def test_plan_run_reports_a_refusal_on_stderr(run_cli, services, tmp_path, monkeypatch):
    from lab_agent_gate.instrument import runner
    from lab_agent_gate.safety.guard import Refused

    with_scratch(services, tmp_path, monkeypatch)

    def refuse(name, cfg, svc, **kw):
        raise Refused("kill_switch", "run aborted: the kill switch was engaged")

    monkeypatch.setattr(runner, "start_plan", refuse)
    rc, _, err = run_cli("plan", "injections", "--config", "p1.json")
    assert rc == 2 and json.loads(err)["error"] == "kill_switch"


def test_serve_locks_the_socket_directory(tmp_path, monkeypatch):
    import stat

    import uvicorn

    monkeypatch.setenv("LAB_AGENT_GATE_ENV_FILE", str(tmp_path / "no-env-file"))
    monkeypatch.setenv("LAB_AGENT_GATE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("LAB_AGENT_GATE_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, **kw: None)
    (tmp_path / "state").mkdir(mode=0o755)
    cli.main(["serve"])
    sock_dir = tmp_path / "state" / "agent-socket"
    assert stat.S_IMODE(sock_dir.stat().st_mode) == 0o700


def test_serve_leaves_a_run_alone(tmp_path, monkeypatch):
    """The run is in a process of its own: a gateway that starts
    during a run does nothing about it; the setup's runner looks after it."""
    import uvicorn

    state = tmp_path / "state"
    state.mkdir()
    (state / "plan.json").write_text(json.dumps({"running": True, "plan": "blank", "tag": "t_001",
                                                 "campaign": "C1"}))
    monkeypatch.setenv("LAB_AGENT_GATE_ENV_FILE", str(tmp_path / "no-env-file"))
    monkeypatch.setenv("LAB_AGENT_GATE_STATE_DIR", str(state))
    monkeypatch.setenv("LAB_AGENT_GATE_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, **kw: None)
    before = (state / "plan.json").read_text()
    cli.main(["serve"])
    assert (state / "plan.json").read_text() == before


@pytest.mark.parametrize("plan", ["injections"])
def test_every_plan_is_a_subcommand(plan):
    args = cli.build_parser().parse_args(["plan", plan, "--config", "p.json"])
    assert args.pcmd == plan and args.config_path == "p.json"


class _Status:
    """A gateway whose plan finishes after a given number of status calls."""

    def __init__(self, running_for: int):
        self.calls, self.running_for = 0, running_for

    def plan_status(self):
        self.calls += 1
        running = self.calls <= self.running_for
        return {"running": running, "tag": "t1", "error": None if running else "x"}


def test_plan_wait_returns_when_the_plan_ends():
    now = [0.0]
    gw = _Status(running_for=2)
    state = cli.wait_for_plan(gw, 600, poll_s=10, clock=lambda: now[0],
                              sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert state["running"] is False and gw.calls == 3 and now[0] == 20


def test_plan_wait_gives_up_at_the_timeout_and_says_it_is_still_running():
    now = [0.0]
    gw = _Status(running_for=1000)
    state = cli.wait_for_plan(gw, 25, poll_s=10, clock=lambda: now[0],
                              sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert state["running"] is True and now[0] == 25


def test_plan_wait_defaults_to_ten_minutes():
    assert cli.build_parser().parse_args(["plan", "wait"]).timeout_s == 600


def test_method_commands_parse():
    parse = cli.build_parser().parse_args
    assert parse(["method", "list"]).mcmd == "list"
    assert parse(["method", "show", "M"]).name == "M"
    assert parse(["method", "show", "--name", "M"]).name_opt == "M"
    assert parse(["method", "create", "--config", "m.json"]).config_path == "m.json"


def test_tiled_ro_parses():
    args = cli.build_parser().parse_args(["tiled-ro", "--host", "0.0.0.0", "--port", "8080"])
    assert args.cmd == "tiled-ro" and args.host == "0.0.0.0" and args.port == 8080


def test_notify_question_parses():
    args = cli.build_parser().parse_args(["notify", "question", "--campaign", "c1", "--mode", "timed",
                                          "--json", '{"header": "H", "recommended": 1}'])
    assert (args.cmd, args.ncmd, args.campaign, args.mode) == ("notify", "question", "c1", "timed")
    assert args.question == {"header": "H", "recommended": 1}
    assert args.tool_call is None
    args = cli.build_parser().parse_args(["notify", "question", "--campaign", "c1", "--mode", "timed",
                                          "--json", "{}", "--tool-call", "call_1"])
    assert args.tool_call == "call_1"


def test_plan_list_and_describe_parse():
    assert cli.build_parser().parse_args(["plan", "list"]).pcmd == "list"
    args = cli.build_parser().parse_args(["plan", "describe", "injections"])
    assert (args.pcmd, args.name) == ("describe", "injections")


def test_setup_docs_name_the_docs_of_the_setups_device_types(capsys):
    from fakes import TEST_SETUPS

    assert cli.main(["setup-docs", "liquid-gc", "--setups-dir", str(TEST_SETUPS)]) == 0
    liquid = json.loads(capsys.readouterr().out)
    assert [d.rsplit("/", 1)[1] for d in liquid["docs"]] == ["gc.md"]
    assert liquid["skill"].endswith("setups/liquid-gc/gc")
    cli.main(["setup-docs", "bran", "--setups-dir", str(TEST_SETUPS)])
    bran = json.loads(capsys.readouterr().out)
    assert [d.rsplit("/", 1)[1] for d in bran["docs"]] == ["gc.md", "mfc.md"]
    from pathlib import Path
    assert all(Path(d).is_file() for d in bran["docs"])
    # one skill per strategy the manifest names
    assert [Path(s).name for s in bran["strategies"]] == ["strategy-standard", "strategy-valves"]
    assert all((Path(s) / "SKILL.md").is_file() for s in bran["strategies"])
