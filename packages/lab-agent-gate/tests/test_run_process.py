"""The API, the runner and the run together, with real processes and real
signals.

The API is the real app, in this process. The runner is the real one in a
process of its own (``children/runner_child.py``), and it starts the real
run code with the fake devices (``children/run_child.py``): the replayed GC,
writing to this test's Tiled, and MFCs that write each setpoint to a file.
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

from lab_agent_gate.instrument.runs import RunStatus

from fakes import break_everything_but_the_devices, config, gateway_client, last_setpoints

CHILDREN = Path(__file__).parent / "children"
SETTLE = {"campaign": "C1", "label": "t", "injections": [
    {"method": "M_A", "gas": {"flows": {"N2_mfc": 10.0, "CH4_mfc": 5.0}, "settle_s": 60.0,
                              "off_after_s": None}}]}
TWO = {"campaign": "C1", "label": "t", "injections": [
    {"method": "M_A", "gas": {"flows": {"N2_mfc": 10.0, "CH4_mfc": 5.0}, "settle_s": 0.0,
                              "off_after_s": None}},
    {"method": "M_B"}]}


@pytest.fixture
def lab(tmp_path, setups, svc, tiled):
    """A runner process for ``testrig``; yields (svc, setpoints file, runner process)."""
    key_file = tmp_path / "tiled_key"
    key_file.write_text(f"TILED_API_KEY={tiled.context.api_key}\n")
    uri = str(tiled.context.api_uri).removesuffix("/")
    setpoints = tmp_path / "setpoints.txt"
    args = [str(setups.root), "testrig", str(setpoints), uri, str(key_file), "0.5"]
    runner = subprocess.Popen([sys.executable, str(CHILDREN / "runner_child.py"), *args])
    deadline = time.monotonic() + 30
    from lab_agent_gate.instrument.runner_loop import runner_is_up

    while not runner_is_up(svc.cfg.runner_lock_file):
        assert runner.poll() is None, "the runner ended at its start"
        assert time.monotonic() < deadline, "the runner did not start"
        time.sleep(0.1)
    yield svc, setpoints, runner
    if runner.poll() is None:
        runner.kill()
        runner.wait()
    run_pid = RunStatus(svc.cfg.plan_status_file).read().get("pid")
    if run_pid:
        try:
            os.kill(run_pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def start(svc, body) -> dict:
    (svc.cfg.scratch_dir / "p.json").write_text(json.dumps(body))
    return gateway_client(svc).plan_run("injections", "p.json")


def state(svc) -> dict:
    return RunStatus(svc.cfg.plan_status_file).read()


def wait_for(test, timeout=60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if test():
            return
        time.sleep(0.1)
    raise AssertionError("not reached in time")


def in_settle(svc, setpoints):
    """The run is in its settle: the gas is on."""
    wait_for(lambda: last_setpoints(setpoints).get("N2_mfc") == 10.0)
    assert state(svc)["phase"] == "running"


def audit_events(svc) -> list[str]:
    return [json.loads(line)["event"] for line in svc.cfg.audit_file.read_text().splitlines()]


def test_a_plan_with_gas_runs_from_request_to_sidecar(lab):
    svc, setpoints, runner = lab
    answer = start(svc, TWO)
    assert answer["started"] is True and answer["tag"] == "t_001"
    wait_for(lambda: state(svc)["running"] is False)
    final = state(svc)
    assert final["error"] is None and final["result"]["n_injections"] == 2
    sidecar = json.loads(Path(answer["sidecar_path"]).read_text())
    assert sidecar["error"] is None and len(sidecar["injections"]) == 2
    assert last_setpoints(setpoints) == {"N2_mfc": 0.0, "CH4_mfc": 0.0}
    assert runner.poll() is None                          # the runner stays up


def test_sigterm_to_the_run_during_a_settle_ends_it_with_the_gas_closed(lab):
    svc, setpoints, runner = lab
    start(svc, SETTLE)
    in_settle(svc, setpoints)
    os.kill(state(svc)["pid"], signal.SIGTERM)
    wait_for(lambda: state(svc)["running"] is False, timeout=20)
    final = state(svc)
    assert final["error_code"] == "terminated" and "gas_safe_at" in final
    assert last_setpoints(setpoints) == {"N2_mfc": 0.0, "CH4_mfc": 0.0}
    assert "plan.interrupted" not in audit_events(svc)    # the run did it, not the runner


def test_sigkill_to_the_run_has_the_runner_close_the_gas(lab):
    svc, setpoints, runner = lab
    start(svc, SETTLE)
    in_settle(svc, setpoints)
    os.kill(state(svc)["pid"], signal.SIGKILL)
    wait_for(lambda: state(svc)["running"] is False, timeout=20)
    final = state(svc)
    assert final["error_code"] == "interrupted"
    assert last_setpoints(setpoints) == {"N2_mfc": 0.0, "CH4_mfc": 0.0}
    # the runner writes the audit line just after it marks the run as ended
    wait_for(lambda: "plan.interrupted" in audit_events(svc), timeout=20)
    assert runner.poll() is None


def test_sigterm_to_the_runner_aborts_the_run_and_both_end(lab):
    svc, setpoints, runner = lab
    start(svc, SETTLE)
    in_settle(svc, setpoints)
    run_pid = state(svc)["pid"]
    runner.send_signal(signal.SIGTERM)
    assert runner.wait(timeout=30) == 0
    final = state(svc)
    assert final["running"] is False and final["error_code"] == "terminated"
    assert last_setpoints(setpoints) == {"N2_mfc": 0.0, "CH4_mfc": 0.0}
    with pytest.raises(ProcessLookupError):
        os.kill(run_pid, 0)


def test_the_runs_entry_point_refuses_a_setup_that_does_not_load(tmp_path, setups, svc,
                                                                  runners_up):
    """The real entry point (`python -m lab_agent_gate.instrument.run`): a setup
    broken after the request ends the waiting run as refused, not as died."""
    from lab_agent_gate.instrument.runner import request_plan

    request_plan("injections", config(svc, tmp_path, "injections"), svc)
    break_everything_but_the_devices(setups.setup_dir("testrig"))
    done = subprocess.run(
        [sys.executable, "-m", "lab_agent_gate.instrument.run", "testrig", "--lab", str(setups.root)],
        timeout=60)
    assert done.returncode == 1
    final = state(svc)
    assert final["running"] is False and final["error_code"] == "setup_unloadable"


def test_gc_agent_runner_starts_runs_with_folders_only(monkeypatch, tmp_path):
    from lab_agent_gate import gc_agent

    assert gc_agent.build_parser().parse_args(["runner", "sim-gc"]).cmd == "runner"
    monkeypatch.setenv("GC_AGENT_LAB", str(tmp_path / "lab"))
    assert gc_agent.run_command("sim-gc") == [
        sys.executable, "-m", "lab_agent_gate.instrument.run", "sim-gc", "--lab", str(tmp_path / "lab")]
