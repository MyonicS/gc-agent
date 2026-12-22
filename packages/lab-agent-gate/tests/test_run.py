"""The run: steps 6 to 10 of a plan, as its own process does them.

Called in-process with the fake devices, as ``test_runner.py`` does: the
real ``GCDetector`` over ``ReplayGCClient``, the soft MFCs, the in-process
Tiled. ``run_plan`` is the API's steps 1-5 (the request) followed by the
run's steps 6-10 (``execute``), in one process. A runner is "up" for both
setups (``runners_up``), so the API takes the request.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from lab_agent_gate.instrument.devices import DeviceError
from lab_agent_gate.instrument.plan_configs import PlanError
from lab_agent_gate.instrument.runner import execute, request_plan, run_plan
from lab_agent_gate.instrument.runs import RunStatus
from lab_agent_gate.safety.guard import Refused

from fakes import (HOLD, SETTLE_60, assert_aborted_in_settle, config, methods, never_ending_client,
                   on_injection_check, replay_client, setpoints, sidecar, when_n2_turns_on, with_gas)

pytestmark = pytest.mark.usefixtures("runners_up")


def plan_state(svc) -> dict:
    return RunStatus(svc.cfg.plan_status_file).read()


def first(states: list[dict], test) -> int:
    """The index of the first state for which ``test`` is true."""
    return next(i for i, state in enumerate(states) if test(state))


def slow_gc(rig_factory, client):
    """A rig factory whose GC is ``client``; ``made["gc_stops"]`` counts ``gc.stop()`` calls."""
    def factory(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc, client=client)
        rig_factory.made["gc_stops"] = 0
        real_stop = rig.gc.stop

        def stop():
            rig_factory.made["gc_stops"] += 1
            real_stop()

        rig.gc.stop = stop
        return rig

    return factory


def raw_rows(tiled, uid, channel="TCD1A") -> list[str]:
    """The keys of the raw rows the GC device wrote for run ``uid``."""
    if "gc_raw" not in tiled or uid not in tiled["gc_raw"]:
        return []
    campaign = tiled["gc_raw"][uid]
    return list(campaign[channel]) if channel in campaign else []


# ---- 1. `running` only after steps 6 and 7 ------------------------------------------------


def test_running_is_written_only_after_steps_6_and_7(tmp_path, svc, rig_factory):
    seen = {}

    def factory(plan, cfg, s):
        seen["while_building"] = plan_state(s).get("phase")
        return rig_factory(plan, cfg, s)

    on_injection_check(svc, 1, lambda: seen.setdefault("injecting", plan_state(svc).get("phase")))
    run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=factory)
    assert seen == {"while_building": "requested", "injecting": "running"}
    final = plan_state(svc)
    assert final["running"] is False and "phase" not in final and final["error"] is None


def _device_file_does_not_load(rig_factory):
    def factory(plan, cfg, svc):
        raise DeviceError("type 'Pump' is not an allowed device class")
    return factory


@pytest.mark.parametrize("injections, make, code", [
    (methods("M_A", "NOT_THERE", gas=HOLD), None, "no_such_method"),
    (methods("M_A", gas=HOLD | {"flows": {"CH4_mfc": 500.0}}), None, "limit"),
    (methods("M_A", gas=HOLD), _device_file_does_not_load, "device_unloadable"),
])
def test_a_refusal_in_steps_6_and_7_is_written_with_its_code(tmp_path, svc, rig_factory,
                                                             plan_history, injections, make,
                                                             code):
    factory = make(rig_factory) if make else rig_factory
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", injections=injections), svc,
                 rig_factory=factory)
    assert e.value.code == code
    assert not any(state.get("phase") == "running" for state in plan_history.states)
    final = plan_state(svc)
    assert final["running"] is False and final["error_code"] == code
    assert final["error"].startswith(code)
    assert "gas_safe_at" in final                        # nothing moved: safe at once
    run_plan("injections", config(svc, tmp_path, "injections"), svc,
             rig_factory=rig_factory)                    # the lock was released


# ---- 2. an abort in a long settle, for each of its three reasons ---------------------------


@pytest.mark.parametrize("reason, code", [("kill", "kill_switch"), ("terminate", "terminated"),
                                          ("parent", "runner_gone")])
def test_an_abort_in_a_long_settle_closes_the_gas_before_the_run_ends(
        tmp_path, svc, rig_factory, tiled, plan_history, fast_kill_poll, reason, code):
    terminate = threading.Event()
    parent = {"alive": True}
    act = {"kill": lambda s: s.kill.engage("tester"),
           "terminate": lambda s: terminate.set(),
           "parent": lambda s: parent.update(alive=False)}[reason]
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=when_n2_turns_on(rig_factory, act), terminate=terminate,
                 parent_alive=lambda: parent["alive"])
    assert e.value.code == code
    assert_aborted_in_settle(svc, rig_factory, tiled, started, code)
    states = plan_history.states
    gas_safe = first(states, lambda s: "gas_safe_at" in s)
    ended = first(states, lambda s: s.get("running") is False)
    assert gas_safe < ended
    assert states[-1]["error_code"] == code


# ---- 3. a GC-only setup: gas safe at once ------------------------------------------------


def test_an_abort_on_a_gc_only_setup_is_gas_safe_at_once(tmp_path, gc_svc, rig_factory,
                                                         plan_history, fast_kill_poll):
    on_injection_check(gc_svc, 1, lambda: gc_svc.kill.engage("tester"))
    with pytest.raises(Refused):
        run_plan("injections", config(gc_svc, tmp_path, "injections",
                                      injections=methods("M_A")),
                 gc_svc, rig_factory=slow_gc(rig_factory, replay_client(run_seconds=2.0)))
    states = plan_history.states
    finishing = first(states, lambda s: s.get("phase") == "gc_finishing")
    assert "gas_safe_at" in states[finishing]           # before the GC's wait, not after it


# ---- 4. the kill switch during an injection: the GC finishes, its rows reach Tiled ---------


def test_the_kill_switch_during_an_injection_waits_for_the_gcs_raw_rows(
        tmp_path, svc, rig_factory, tiled, plan_history, fast_kill_poll):
    on_injection_check(svc, 1, lambda: svc.kill.engage("tester"))
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("M_A", gas=HOLD)),
                 svc, rig_factory=slow_gc(rig_factory, replay_client(run_seconds=1.0)))
    assert e.value.code == "kill_switch"
    states = plan_history.states
    finishing = first(states, lambda s: s.get("phase") == "gc_finishing")
    assert "gas_safe_at" in states[finishing]
    assert states[finishing]["running"] is True          # the lock is held while the GC finishes
    assert setpoints(rig_factory)[-1] == 0 and setpoints(rig_factory, "CH4_mfc")[-1] == 0
    record = sidecar(svc)
    assert raw_rows(tiled, record["uid"])                # the run ended after its rows were written
    assert record["raw_rows_missing"] is None
    assert rig_factory.made["gc_stops"] == 0             # nothing calls the GC's stop()
    stop = tiled[record["uid"]].metadata["stop"]
    assert stop["exit_status"] == "abort"


# ---- 5. a GC that never finishes: the wait ends at its bound -----------------------------


def test_a_gc_that_never_finishes_ends_the_wait_and_names_the_missing_rows(
        tmp_path, svc, rig_factory, tiled, fast_kill_poll, monkeypatch):
    from lab_agent_gate.instrument import runner

    monkeypatch.setattr(runner, "GC_WAIT_EXTRA_S", 0.3)    # the client's own timeout is 0.3 s
    client = never_ending_client()
    on_injection_check(svc, 1, lambda: svc.kill.engage("tester"))
    started = time.monotonic()
    try:
        with pytest.raises(Refused):
            run_plan("injections", config(svc, tmp_path, "injections",
                                          injections=methods("M_A", gas=HOLD)),
                     svc, rig_factory=slow_gc(rig_factory, client))
    finally:
        client.release()
    assert time.monotonic() - started < 10
    record = sidecar(svc)
    assert "injection 1" in record["raw_rows_missing"]
    assert "injection 1" in record["error"] and "raw rows" in record["error"]
    assert "injection 1" in plan_state(svc)["error"]
    assert raw_rows(tiled, record["uid"]) == []


# ---- 6. the terminate flag while the GC finishes: no wait ---------------------------------


def test_the_terminate_flag_during_gc_finishing_ends_the_run_without_waiting(
        tmp_path, svc, rig_factory, tiled, plan_history, fast_kill_poll):
    terminate = threading.Event()
    plan_history.on_phase["gc_finishing"] = terminate.set
    on_injection_check(svc, 1, lambda: svc.kill.engage("tester"))
    started = time.monotonic()
    with pytest.raises(Refused):
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("M_A", gas=HOLD)),
                 svc, rig_factory=slow_gc(rig_factory, replay_client(run_seconds=5.0)),
                 terminate=terminate)
    assert time.monotonic() - started < 4                # not the GC's 5 s
    record = sidecar(svc)
    assert "injection 1" in record["raw_rows_missing"]
    # The worker may still write them before the process ends: the note must
    # not claim they are absent from Tiled, only that they do not count.
    assert "may still reach Tiled" in record["raw_rows_missing"]
    assert "gas_safe_at" in plan_state(svc)


# ---- 7. a device that does not confirm its safe value -------------------------------------


def test_a_device_that_does_not_confirm_leaves_no_gas_safe_and_is_alerted(
        tmp_path, svc, rig_factory, monkeypatch):

    alerts = []
    monkeypatch.setattr(svc.notifier, "alert",
                        lambda kind, reason, **kw: alerts.append((kind, reason)) or True)
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=lambda p, c, s: rig_factory(p, c, s, fail_zero=True))
    assert e.value.code == "device_not_safe"
    assert "gas_safe_at" not in plan_state(svc)
    assert alerts and alerts[0][1].startswith("check the gas flows")


# ---- 8. the kill switch or the terminate flag during steps 6 and 7 -------------------------


@pytest.mark.parametrize("reason, code", [("kill", "kill_switch"), ("terminate", "terminated")])
def test_an_abort_during_steps_6_and_7_refuses_before_the_run_engine(
        tmp_path, svc, rig_factory, monkeypatch, reason, code):
    import bluesky

    def no_run_engine(*args, **kwargs):
        raise AssertionError("the RunEngine was built")

    monkeypatch.setattr(bluesky, "RunEngine", no_run_engine)
    terminate = threading.Event()

    def factory(plan, cfg, s):
        rig = rig_factory(plan, cfg, s)
        if reason == "kill":
            s.kill.engage("tester")
        else:
            terminate.set()
        return rig

    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=factory, terminate=terminate)
    assert e.value.code == code
    assert setpoints(rig_factory) == [] and setpoints(rig_factory, "CH4_mfc") == []
    final = plan_state(svc)
    assert final["running"] is False and final["error_code"] == code
    assert "gas_safe_at" in final


# ---- 10. the run reads its request, not the agent's file ---------------------------------


def test_the_run_uses_the_request_not_the_agents_config_file(tmp_path, svc, rig_factory):
    cfg = config(svc, tmp_path, "injections", injections=methods("M_A", "M_B"))
    request_plan("injections", cfg, svc)
    (tmp_path / "injections.json").write_text(json.dumps(
        {"campaign": "C1", "label": "t", "injections": [{"method": "M_C"}] * 5}))
    execute(svc, rig_factory=rig_factory)
    record = sidecar(svc, "t_001")
    assert [i["method_id"] for i in record["injections"]] == ["M_A", "M_B"]
    assert record["tag"] == "t_001" and plan_state(svc)["tag"] == "t_001"


@pytest.mark.parametrize("change", [
    lambda r: r["config"].update(extra="x"),                      # strict: unknown key
    lambda r: r["config"]["injections"][0].update(method="../M"),  # validated again
    lambda r: r.update(tag="other_009"),                           # not the run plan.json names
])
def test_a_request_that_does_not_validate_is_refused_before_anything_is_built(
        tmp_path, svc, rig_factory, change):
    request_plan("injections", config(svc, tmp_path, "injections"), svc)
    path = svc.cfg.plan_request_file
    request = json.loads(path.read_text())
    change(request)
    path.write_text(json.dumps(request))
    with pytest.raises(PlanError) as e:
        execute(svc, rig_factory=rig_factory)
    assert e.value.code == "bad_request"
    assert rig_factory.made == {}
    final = plan_state(svc)
    assert final["running"] is False and final["error_code"] == "bad_request"


# ---- the GC getting ready again after a run (gc-automation 0.7) ---------------------------


@pytest.fixture
def fast_gc_ready_poll(monkeypatch):
    """A plan waiting for the GC asks again every 0.05 s."""
    from lab_agent_gate.plans import base

    monkeypatch.setattr(base, "GC_READY_POLL_S", 0.05)


def test_each_entrys_gas_waits_for_the_gc_to_be_ready(tmp_path, svc, rig_factory,
                                                      fast_gc_ready_poll):
    """A run's data is out while the oven still cools: the next entry sets its
    gas only once the GC is ready, so its settle_s counts from there."""
    client = replay_client(settle_seconds=0.5)
    seen = []

    def factory(plan, cfg, s):
        rig = rig_factory(plan, cfg, s, client=client)
        n2 = rig.devices["N2_mfc"]
        set_n2 = n2.set

        def set(value, **kw):
            if value > 0:
                seen.append(client.ready())
            return set_n2(value, **kw)

        n2.set = set
        return rig

    started = time.monotonic()
    run_plan("injections", config(svc, tmp_path, "injections",
                                  injections=methods("M_A", "M_B", gas=HOLD, every=True)),
             svc, rig_factory=factory)
    assert seen == [True, True]
    assert time.monotonic() - started >= 0.5            # the second entry waited
    assert len(sidecar(svc)["injections"]) == 2


def test_a_gc_that_stays_busy_ends_the_run_as_not_ready(tmp_path, gc_svc, rig_factory, tiled,
                                                        fast_gc_ready_poll, monkeypatch):
    from fakes import busy_client
    from lab_agent_gate.instrument import runner

    monkeypatch.setattr(runner, "GC_WAIT_EXTRA_S", 0.2)   # with the client's 0.2 s: 0.4 s
    started = time.monotonic()
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(gc_svc, tmp_path, "injections", injections=methods("M_A")),
                 gc_svc, rig_factory=lambda p, c, s: rig_factory(p, c, s, client=busy_client()))
    assert e.value.code == "gc_not_ready"
    assert time.monotonic() - started < 10
    record = sidecar(gc_svc)
    assert record["injections"] == [] and "gc_not_ready" in record["error"]
    assert tiled[record["uid"]].metadata["stop"]["exit_status"] == "abort"


def test_the_kill_switch_ends_the_wait_for_the_gc_at_once(tmp_path, gc_svc, rig_factory,
                                                          fast_kill_poll, fast_gc_ready_poll):
    from fakes import busy_client

    threading.Timer(0.3, lambda: gc_svc.kill.engage("tester")).start()
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(gc_svc, tmp_path, "injections", injections=methods("M_A")),
                 gc_svc, rig_factory=lambda p, c, s: rig_factory(p, c, s,
                                                                  client=busy_client(timeout_s=600)))
    assert e.value.code == "kill_switch"
    assert time.monotonic() - started < 10               # not the GC's 600 s
    assert sidecar(gc_svc)["injections"] == []
