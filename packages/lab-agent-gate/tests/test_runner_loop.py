"""The runner: one per setup, it starts each run as a process and closes the gas
when a run cannot.

The runner is driven one look at a time by the test. Its runs are small
scripted processes (``children/scripted_run.py``) that write ``plan.json``
as a run would and touch no device. The safe values go through the real
safe path (``devices.set_safe_state``), with the device loader replaced by
soft MFCs, as in ``test_operator_actions.py``.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from lab_agent_gate._files import write_json
from lab_agent_gate.instrument import devices as instrument_devices
from lab_agent_gate.instrument import runner_loop
from lab_agent_gate.instrument.runner import request_plan
from lab_agent_gate.instrument.runner_loop import Runner, RunnerError, process_start_time
from lab_agent_gate.instrument.runs import RunStatus

from fakes import FakeMFC, StuckMFC, break_everything_but_the_devices, config

SCRIPTED = Path(__file__).parent / "children" / "scripted_run.py"


class UnloadableMFC:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("device file unreadable")


@pytest.fixture
def devices(monkeypatch):
    """Replace the device loader; returns (setpoints by device, kinds by device).
    ``setpoints[name]`` collects every setpoint any built copy of that device got."""
    setpoints: dict[str, list] = {}
    kinds: dict[str, type] = {}

    def load(path):
        name = Path(path).stem
        device = kinds.get(name, FakeMFC)(name=name, value=10.0)
        device.setpoints = setpoints.setdefault(name, [])
        return device

    monkeypatch.setattr(instrument_devices, "load_device", load)
    monkeypatch.setattr(instrument_devices, "SAFE_TIMEOUT_S", 0.1)
    return setpoints, kinds


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(runner_loop, "KILL_DEADLINE_S", 0.5)
    monkeypatch.setattr(runner_loop, "END_GRACE_S", 0.3)


@pytest.fixture
def make_runner(svc, setups):
    """``make_runner(behaviour)``: a started runner for ``testrig`` whose runs
    are the scripted child ``behaviour``. Ends every runner and child at the end."""
    made: list[Runner] = []
    setups_dir = setups.setups_dir

    def make(behaviour="hang", start=True):
        command = [sys.executable, str(SCRIPTED), behaviour, str(svc.cfg.state_dir)]
        r = Runner(svc, setups_dir / "testrig", command=lambda: command)
        made.append(r)
        if start:
            r.start()
        return r

    yield make
    for r in made:
        if r.child is not None and r.child.poll() is None:
            r.child.kill()
            r.child.wait()
        r.close()


def state(svc) -> dict:
    return RunStatus(svc.cfg.plan_status_file).read()


def audit_events(svc) -> list[str]:
    path = svc.cfg.audit_file
    return [json.loads(line)["event"] for line in path.read_text().splitlines()] \
        if path.exists() else []


def alerts(svc) -> list[str]:
    return [m.text for m in svc.notifier.backend.sent if "alert" in m.title]


def look_until(runner, test, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        runner.look()
        if test():
            return
        time.sleep(0.05)
    raise AssertionError("not reached in time")


def ask(svc, tmp_path):
    request_plan("injections", config(svc, tmp_path, "injections"), svc)


def started_child(runner, svc):
    """Look once: the runner starts the requested run; wait until it is running."""
    runner.look()
    look_until(runner, lambda: state(svc).get("phase") in ("running", "gc_finishing")
               or not state(svc).get("running"))
    return runner.child


def is_alive(pid: int) -> bool:
    return process_start_time(pid) is not None


def assert_made_safe_and_interrupted(svc, setpoints):
    final = state(svc)
    assert final["running"] is False and final["error"].startswith("interrupted")
    assert final["error_code"] == "interrupted"
    assert setpoints["N2_mfc"][-1] == 0 and setpoints["CH4_mfc"][-1] == 0
    assert "plan.interrupted" in audit_events(svc)
    assert any("run_interrupted" in text and "check the gas flows" in text
               for text in alerts(svc))


# ---- 16, 17, 18: a request, a run that ends, a run that is killed ----------------------------


def test_a_request_starts_exactly_one_process_with_its_id_and_start_time(svc, tmp_path,
                                                                        make_runner, devices):
    runner = make_runner("hang")
    calls = []
    command = runner.command
    runner.command = lambda: calls.append(1) or command()
    ask(svc, tmp_path)
    runner.look()
    pid = runner.child.pid
    s = state(svc)
    assert s["phase"] == "starting" or s["phase"] == "running"
    assert s["pid"] == pid and s["pid_start"] == process_start_time(pid)
    for _ in range(5):
        runner.look()
    assert len(calls) == 1 and runner.child.pid == pid


def test_a_run_that_ends_normally_needs_nothing_more(svc, tmp_path, make_runner, devices):
    setpoints, _ = devices
    runner = make_runner("finish")
    ask(svc, tmp_path)
    runner.look()
    look_until(runner, lambda: runner.child is None)
    assert state(svc)["running"] is False and state(svc)["error"] is None
    assert setpoints == {} and alerts(svc) == []
    assert "plan.interrupted" not in audit_events(svc)


def test_a_run_that_is_killed_is_made_safe_marked_audited_and_alerted(svc, tmp_path,
                                                                     make_runner, devices):
    setpoints, _ = devices
    runner = make_runner("hang")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    os.kill(child.pid, signal.SIGKILL)
    look_until(runner, lambda: runner.child is None)
    assert_made_safe_and_interrupted(svc, setpoints)
    ask(svc, tmp_path)                                   # the lock was released
    assert state(svc)["phase"] == "requested"


# ---- 19. one device fails to load, one to confirm: the others are still set -------------


def test_the_safe_values_go_on_past_a_device_that_fails(svc, tmp_path, setups, make_runner,
                                                        devices):
    setpoints, kinds = devices
    root = setups.setups_dir / "testrig"
    (root / "devices" / "Ar_mfc.yaml").write_text("type: MassFlowController\nlimits: [0, 100]\n")
    manifest = yaml.safe_load((root / "setup.yaml").read_text())
    manifest["devices"]["Ar_mfc"] = "devices/Ar_mfc.yaml"
    manifest["safe_state"]["Ar_mfc"] = 0
    (root / "setup.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
    kinds.update(N2_mfc=UnloadableMFC, CH4_mfc=StuckMFC)

    runner = make_runner("hang")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    os.kill(child.pid, signal.SIGKILL)
    look_until(runner, lambda: runner.child is None)
    assert setpoints["Ar_mfc"] == [0]
    alert = next(text for text in alerts(svc) if "check the gas flows" in text)
    assert "N2_mfc" in alert and "CH4_mfc" in alert


# ---- 20. the runner starts and finds an unfinished run ----------------------------------


def _leftover(svc, phase, pid=None, pid_start=None):
    entry = {"running": True, "phase": phase, "plan": "injections", "campaign": "C1",
             "tag": "t_001", "started": "2026-11-13T10:00:00+00:00"}
    if pid is not None:
        entry |= {"pid": pid, "pid_start": pid_start}
    write_json(svc.cfg.plan_status_file, entry)
    write_json(svc.cfg.plan_request_file, {"plan": "injections", "tag": "t_001", "config": {}})


def test_a_request_left_by_the_last_runner_is_withdrawn(svc, make_runner, devices):
    setpoints, _ = devices
    _leftover(svc, "requested")
    runner = make_runner("hang", start=False)
    runner.command = lambda: pytest.fail("a run was started")
    runner.start()
    runner.look()
    final = state(svc)
    assert final["running"] is False and final["error_code"] == "runner_restarted"
    assert "plan.withdrawn" in audit_events(svc)
    assert setpoints == {} and alerts(svc) == []


def _dead_pid() -> int:
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


@pytest.mark.parametrize("phase", ["starting", "running", "gc_finishing"])
def test_a_run_left_without_its_process_is_made_safe_and_never_started_again(
        svc, make_runner, devices, phase):
    setpoints, _ = devices
    _leftover(svc, phase, pid=_dead_pid(), pid_start=12345)
    runner = make_runner("hang", start=False)
    runner.command = lambda: pytest.fail("a plan was run again")
    runner.start()
    for _ in range(3):
        runner.look()
    assert_made_safe_and_interrupted(svc, setpoints)
    assert runner.child is None


def test_a_run_left_alive_is_ended_first(svc, make_runner, devices, fast):
    setpoints, _ = devices
    orphan = subprocess.Popen(["sleep", "60"])
    try:
        _leftover(svc, "running", pid=orphan.pid, pid_start=process_start_time(orphan.pid))
        make_runner("hang")
        assert orphan.wait(timeout=5) is not None          # ended by the runner
        assert_made_safe_and_interrupted(svc, setpoints)
    finally:
        orphan.kill()
        orphan.wait()


def test_an_id_that_now_belongs_to_another_process_is_not_signalled(svc, make_runner, devices,
                                                                    fast):
    setpoints, _ = devices
    other = subprocess.Popen(["sleep", "60"])
    try:
        _leftover(svc, "running", pid=other.pid, pid_start=process_start_time(other.pid) + 1)
        make_runner("hang")
        time.sleep(0.5)
        assert other.poll() is None                          # left alone
        assert_made_safe_and_interrupted(svc, setpoints)     # the run counts as dead
    finally:
        other.kill()
        other.wait()


# ---- 21. `KILL` with no plan: once per engagement ----------------------------------------


def _engage_again(svc):
    """Clear and engage the switch again: a new engagement, a new time stamp."""
    svc.kill.clear("tester")
    svc.kill.engage("tester")
    later = time.time_ns() + 2_000_000_000
    os.utime(svc.cfg.kill_file, ns=(later, later))


def test_kill_with_no_plan_sets_the_safe_values_once_per_engagement(svc, make_runner, devices):
    setpoints, _ = devices
    runner = make_runner()
    svc.kill.engage("tester")
    runner.look()
    assert setpoints == {"N2_mfc": [0], "CH4_mfc": [0]}
    for _ in range(3):
        runner.look()
    assert setpoints == {"N2_mfc": [0], "CH4_mfc": [0]}           # not at every look
    runner.close()

    again = make_runner()                                         # a restart, still engaged
    again.look()
    again.look()
    assert setpoints == {"N2_mfc": [0, 0], "CH4_mfc": [0, 0]}

    _engage_again(svc)
    again.look()
    assert setpoints == {"N2_mfc": [0, 0, 0], "CH4_mfc": [0, 0, 0]}
    assert "runner.safe_state" in audit_events(svc)


# ---- 22. `KILL` with a plan, per phase ---------------------------------------------------


def test_kill_with_a_request_withdraws_it_and_sets_the_safe_values(svc, tmp_path, make_runner,
                                                                    devices):
    setpoints, _ = devices
    runner = make_runner("hang")
    runner.command = lambda: pytest.fail("a run was started")
    ask(svc, tmp_path)
    svc.kill.engage("tester")
    runner.look()
    final = state(svc)
    assert final["running"] is False and final["error_code"] == "kill_switch"
    assert setpoints == {"N2_mfc": [0], "CH4_mfc": [0]}


def test_kill_with_a_run_that_reports_gas_safe_is_left_alone(svc, tmp_path, make_runner,
                                                              devices, fast, monkeypatch):
    monkeypatch.setattr(runner_loop, "KILL_DEADLINE_S", 1.5)   # the run must report within it
    setpoints, _ = devices
    runner = make_runner("gas_safe_on_kill")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    svc.kill.engage("tester")
    look_until(runner, lambda: state(svc).get("phase") == "gc_finishing")
    deadline = time.monotonic() + 2.5                    # well past the deadline
    while time.monotonic() < deadline:
        runner.look()
        time.sleep(0.05)
    assert child.poll() is None                          # still waiting for its GC
    # every gas device, once: also one that this run never set
    assert setpoints == {"N2_mfc": [0], "CH4_mfc": [0]}
    assert state(svc)["running"] is True


def test_kill_with_a_run_that_hangs_is_ended_at_the_deadline(svc, tmp_path, make_runner,
                                                             devices, fast):
    setpoints, _ = devices
    runner = make_runner("ignore_term")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    svc.kill.engage("tester")
    started = time.monotonic()
    look_until(runner, lambda: runner.child is None)
    assert time.monotonic() - started >= 0.5             # not before the deadline
    assert child.poll() is not None
    assert_made_safe_and_interrupted(svc, setpoints)


# ---- 23. SIGTERM to the runner (its handler calls shut_down) -------------------------------


@pytest.mark.parametrize("behaviour", ["safe_on_term", "finishing_on_term"])
def test_shutting_down_passes_sigterm_and_waits_for_the_run(svc, tmp_path, make_runner,
                                                            devices, behaviour):
    setpoints, _ = devices
    runner = make_runner(behaviour)
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    runner.shut_down()
    assert child.poll() is not None                      # the runner returns once the run has
    final = state(svc)
    assert final["running"] is False and final["error_code"] == "terminated"
    assert setpoints == {} and "plan.interrupted" not in audit_events(svc)


def test_shutting_down_with_a_run_that_hangs_ends_it_at_the_deadline(svc, tmp_path, make_runner,
                                                                     devices, fast):
    setpoints, _ = devices
    runner = make_runner("ignore_term")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    runner.shut_down()
    assert child.poll() is not None
    assert_made_safe_and_interrupted(svc, setpoints)


# ---- 24. one runner per setup -----------------------------------------------------------


def test_a_second_runner_for_the_same_setup_refuses_to_start(make_runner, devices,
                                                              monkeypatch):
    monkeypatch.setattr(runner_loop, "LOCK_WAIT_S", 0.1)  # the second one waits this long
    make_runner()
    with pytest.raises(RunnerError) as e:
        make_runner()
    assert "already" in str(e.value)


# ---- 25. a setup that breaks during a run still has its gas closed ------------------------


def test_a_setup_that_breaks_during_a_run_still_has_its_gas_closed(svc, tmp_path, setups,
                                                                   make_runner, devices):
    setpoints, _ = devices
    runner = make_runner("hang")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    break_everything_but_the_devices(setups.setups_dir / "testrig")
    os.kill(child.pid, signal.SIGKILL)
    look_until(runner, lambda: runner.child is None)
    assert_made_safe_and_interrupted(svc, setpoints)


# ---- 26. a device that doesn't confirm is tried again until it does --------------------


@pytest.fixture
def retry_soon(monkeypatch):
    monkeypatch.setattr(runner_loop, "SAFE_RETRY_S", 0.2)


def kill_with_a_silent_device(svc, make_runner, kinds):
    kinds["N2_mfc"] = UnloadableMFC                       # its gateway doesn't answer
    runner = make_runner()
    svc.kill.engage("tester")
    runner.look()
    assert [a for a in alerts(svc) if "device_not_safe" in a and "N2_mfc" in a]
    return runner


def test_a_device_that_did_not_confirm_is_tried_again_until_it_does(svc, make_runner, devices,
                                                                    retry_soon):
    setpoints, kinds = devices
    started = time.monotonic()
    runner = kill_with_a_silent_device(svc, make_runner, kinds)
    look_until(runner, lambda: len(setpoints["CH4_mfc"]) >= 4)
    assert time.monotonic() - started >= 3 * 0.2          # every 0.2 s, not at every look
    assert len(alerts(svc)) == 1 and "N2_mfc" not in setpoints

    kinds.clear()                                         # the gateway answers again
    look_until(runner, lambda: "N2_mfc" in setpoints)
    assert setpoints["N2_mfc"] == [0]
    assert len(alerts(svc)) == 2 and "device_safe" in alerts(svc)[1]
    time.sleep(0.3)
    runner.look()
    assert setpoints["N2_mfc"] == [0]                     # confirmed: no more tries


def test_clearing_the_switch_ends_the_tries(svc, make_runner, devices, retry_soon):
    setpoints, kinds = devices
    runner = kill_with_a_silent_device(svc, make_runner, kinds)
    svc.kill.clear("tester")
    kinds.clear()
    time.sleep(0.3)
    for _ in range(3):
        runner.look()
    assert "N2_mfc" not in setpoints and runner.not_safe is None


def test_a_new_run_ends_the_tries_of_a_run_that_died(svc, tmp_path, make_runner, devices,
                                                     retry_soon):
    setpoints, kinds = devices
    kinds["N2_mfc"] = UnloadableMFC
    runner = make_runner("hang")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    os.kill(child.pid, signal.SIGKILL)
    look_until(runner, lambda: runner.child is None)
    assert runner.not_safe is not None
    time.sleep(0.3)
    ask(svc, tmp_path)
    kinds.clear()
    started_child(runner, svc)
    time.sleep(0.3)
    runner.look()
    assert runner.child is not None and "N2_mfc" not in setpoints     # the new run's flows are its own


def test_a_run_that_ended_without_its_gas_safe_is_taken_over(svc, tmp_path, make_runner, devices,
                                                             retry_soon):
    """It has set ``device_not_safe`` and alerted; the link was down for a moment."""
    setpoints, _ = devices
    runner = make_runner("end_not_safe")
    ask(svc, tmp_path)
    runner.look()
    look_until(runner, lambda: runner.child is None)
    look_until(runner, lambda: setpoints.get("N2_mfc") == [0])
    assert any("device_safe" in a for a in alerts(svc)) and runner.not_safe is None


# ---- 27. the kill switch and a run's process that hangs after its end -------------------


def test_kill_with_a_finished_run_whose_process_hangs(svc, tmp_path, make_runner, devices, fast):
    setpoints, _ = devices
    runner = make_runner("finish_and_hang")
    ask(svc, tmp_path)
    runner.look()
    look_until(runner, lambda: not state(svc).get("running"))
    child = runner.child
    assert child is not None and child.poll() is None
    svc.kill.engage("tester")
    runner.look()
    assert setpoints == {"N2_mfc": [0], "CH4_mfc": [0]}      # at once, not after the deadline
    look_until(runner, lambda: runner.child is None)
    assert child.poll() is not None
    assert "plan.interrupted" not in audit_events(svc)       # the run had finished


# ---- 28. a damaged plan.json ---------------------------------------------------------


@pytest.mark.parametrize("content", [b"", b'{"running": true, "pha', b"null", b"\xff\xfe\x00"])
@pytest.mark.parametrize("killed", [False, True])
def test_a_damaged_plan_json_is_an_interrupted_run(svc, tmp_path, make_runner, devices, content,
                                                   killed):
    setpoints, _ = devices
    svc.cfg.plan_status_file.write_bytes(content)
    if killed:
        svc.kill.engage("tester")
    runner = make_runner("hang")
    runner.look()
    assert_made_safe_and_interrupted(svc, setpoints)
    kept = list(svc.cfg.state_dir.glob("plan.json.damaged-*"))
    assert len(kept) == 1 and kept[0].read_bytes() == content
    if killed:
        assert setpoints["N2_mfc"] == [0, 0]                 # and once for the switch
    else:
        ask(svc, tmp_path)                                   # new runs may start
        assert started_child(runner, svc) is not None


def test_plan_json_damaged_during_a_run_ends_the_run(svc, tmp_path, make_runner, devices, fast):
    setpoints, _ = devices
    runner = make_runner("hang")
    ask(svc, tmp_path)
    child = started_child(runner, svc)
    svc.cfg.plan_status_file.write_text("")
    runner.look()
    assert child.poll() is not None and runner.child is None
    assert_made_safe_and_interrupted(svc, setpoints)
