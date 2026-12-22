"""The runner, end to end, for the plans and the gas in their configs -- with no instrument.

ReplayGCClient + in-process Tiled + soft MFCs. The rig is
injected (``rig_factory``), so these tests exercise the real guard, the real
check before each injection, the real plans and the real log/sidecar writing
-- everything except the two transports and the gas hardware. The setups are
``testrig`` (GC + the MFCs N2_mfc [0, 200] and CH4_mfc [0, 50]) and
``testgc`` (GC only).
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from datetime import datetime

import httpx
import pytest

from lab_agent_gate.instrument.plan_configs import PlanError, load_config
from lab_agent_gate.instrument.runner import run_plan
from lab_agent_gate.instrument.runs import RunStatus, next_tag
from lab_agent_gate.plans import config_model
from lab_agent_gate.safety.guard import Refused

from fakes import (HOLD, SETTLE_60, assert_aborted_in_settle, body, config, methods,
                   on_injection_check, setpoints, sidecar, when_n2_turns_on, with_gas)

# A runner is up for both setups (its lock is held), so the API takes requests.
pytestmark = pytest.mark.usefixtures("runners_up")

PULSE = HOLD | {"off_after_s": 0.01}


def log_text(svc, tag="t_001") -> str:
    return (svc.cfg.exchange_dir / "runs" / "C1" / f"{tag}.log").read_text()


PLANS = ["injections"]


# ---- configs ---------------------------------------------------------------------


@pytest.mark.parametrize("plan", PLANS)
def test_each_plan_has_a_config_that_loads(tmp_path, svc, plan):
    cfg = config(svc, tmp_path, plan)
    assert cfg.campaign == "C1" and cfg.label == "t"


def test_gas_is_per_injection_entry(tmp_path, svc):
    cfg = config(svc, tmp_path, "injections", injections=methods("M_A", "M_B", gas=PULSE))
    assert cfg.injections[0].gas.flows == {"N2_mfc": 10.0, "CH4_mfc": 5.0}
    assert cfg.injections[1].gas is None


@pytest.mark.parametrize("gas", [
    "untouched", "off",                                       # the old modes
    {"flows": {"N2_mfc": 10.0}, "settle_s": 0.0},             # off_after_s must be written out
    HOLD | {"flows": {}},                                     # gas sets something
    HOLD | {"off_after_s": 0}, HOLD | {"off_after_s": -5}, HOLD | {"settle_s": -1},
    HOLD | {"off_after_s": float("inf")}, HOLD | {"settle_s": float("inf")},   # no end
    {"mfc": {"N2_mfc": 10.0}, "settle_s": 0.0, "off_after_s": None},   # the old key
])
def test_bad_gas_is_refused(tmp_path, svc, gas):
    with pytest.raises(PlanError) as e:
        config(svc, tmp_path, "injections", injections=methods("M_A", gas=gas))
    assert e.value.code == "invalid_config"


@pytest.mark.parametrize("plan, over", [
    ("injections", {"injections": methods("../other/M")}),
    ("injections", {"injections": methods(".hidden")}),
    ("injections", {"injections": methods("M_A", "a/b")}),
    ("injections", {"campaign": ".."}),
    ("injections", {"label": ""}),
    ("injections", {"label": "x" * 25}),
    ("injections", {"tag": "t1"}),              # the gateway assigns tags
    ("injections", {"injections": []}),
    ("injections", {"injections": [{"method": "M_A", "vial": 0}]}),
])
def test_bad_names_and_values_are_refused(tmp_path, svc, plan, over):
    with pytest.raises(PlanError) as e:
        config(svc, tmp_path, plan, **over)
    assert e.value.code == "invalid_config"


def test_a_plan_the_setup_does_not_offer_is_refused(tmp_path, svc):
    svc.cfg = replace(svc.cfg, setup=replace(svc.cfg.setup, plans=()))
    with pytest.raises(PlanError) as e:
        config_model("injections", svc.cfg)
    assert e.value.code == "no_such_plan"
    with pytest.raises(PlanError) as e:
        config_model("blank", svc.cfg)
    assert e.value.code == "no_such_plan"


# ---- the guard ------------------------------------------------------------------------


@pytest.mark.parametrize("plan", PLANS)
def test_kill_switch_refuses_before_anything_runs(tmp_path, svc, rig_factory, plan):
    svc.kill.engage("tester")
    with pytest.raises(Refused) as e:
        run_plan(plan, config(svc, tmp_path, plan, **with_gas(plan)), svc,
                 rig_factory=rig_factory)
    assert e.value.code == "kill_switch"
    assert rig_factory.made == {}                        # no rig, no gas, no injection
    assert not (svc.cfg.exchange_dir / "runs" / "C1").exists()     # no run, no log


def test_a_gateway_without_a_setup_runs_no_plan(tmp_path, svc, cfg, rig_factory):
    """`lab-agent-gate serve` (development, from the env file) has no setup."""
    from lab_agent_gate.server import build_services

    plan_cfg = config(svc, tmp_path, "injections")
    with pytest.raises(PlanError) as e:
        run_plan("injections", plan_cfg, build_services(cfg), rig_factory=rig_factory)
    assert e.value.code == "not_configured" and rig_factory.made == {}


def test_the_duration_is_measured(tmp_path, svc, rig_factory, monkeypatch):
    from lab_agent_gate.instrument import runner

    now = [0.0]

    def clock():                  # every reading is 1000 s later: each injection takes 1000 s
        now[0] += 1000
        return now[0]

    monkeypatch.setattr(runner, "clock", clock)
    run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert [row["duration_s"] for row in sidecar(svc)["injections"]] == [1000, 1000]
    assert "injection took 1000.0 s" in log_text(svc)


# ---- stopping: the kill switch and `plan stop`, both before the next injection ----------


@pytest.mark.parametrize("plan", PLANS)
def test_plan_stop_ends_the_run_before_the_next_injection(tmp_path, svc, rig_factory, tiled,
                                                          plan):
    status = RunStatus(svc.cfg.plan_status_file)
    on_injection_check(svc, 1, lambda: status.request_stop("agent"))
    with pytest.raises(Refused) as e:
        run_plan(plan, config(svc, tmp_path, plan, **with_gas(plan)), svc,
                 rig_factory=rig_factory)
    assert e.value.code == "stopped" and "requested by agent" in e.value.detail
    record = sidecar(svc)
    assert len(record["injections"]) == 1 and record["error"].startswith("stopped")
    assert setpoints(rig_factory)[-1] == 0 and setpoints(rig_factory, "CH4_mfc")[-1] == 0
    stop = tiled[record["uid"]].metadata["stop"]
    assert stop["exit_status"] == "abort" and "stop requested by agent" in stop["reason"]
    assert status.read()["running"] is False


def test_a_stop_during_the_settle_ends_the_run_there(tmp_path, svc, rig_factory, tiled):
    status = RunStatus(svc.cfg.plan_status_file)
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=when_n2_turns_on(rig_factory, lambda s: status.request_stop("walker")))
    assert e.value.code == "stopped" and time.monotonic() - started < 10     # not the 60 s
    record = sidecar(svc)
    assert record["injections"] == [] and setpoints(rig_factory) == [10.0, 0]
    stop = tiled[record["uid"]].metadata["stop"]
    assert stop["exit_status"] == "abort" and "stop requested by walker" in stop["reason"]


def test_a_stop_during_an_injection_sets_no_gas_for_the_next(tmp_path, svc, rig_factory):
    """It ends once the injection is done, before the next one's gas and settle."""
    status = RunStatus(svc.cfg.plan_status_file)

    def factory(plan, cfg, s):
        rig = rig_factory(plan, cfg, s)
        trigger = rig.gc.trigger

        def trigger_then_stop():
            status.request_stop("agent")
            return trigger()

        rig.gc.trigger = trigger_then_stop
        return rig

    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("M_A", "M_B", gas=HOLD, every=True)),
                 svc, rig_factory=factory)
    assert e.value.code == "stopped" and len(sidecar(svc)["injections"]) == 1
    assert setpoints(rig_factory) == [10.0, 0]            # set once, for the first


def test_a_refused_injection_closes_its_run_as_aborted(tmp_path, svc, rig_factory, tiled):
    original = svc.guard.check

    def check(action, **kw):
        if action.name == "injection":
            svc.kill.engage("tester")
        return original(action, **kw)

    svc.guard.check = check
    with pytest.raises(Refused):
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("M_A", gas=PULSE)),
                 svc, rig_factory=rig_factory)
    stop = tiled[sidecar(svc)["uid"]].metadata["stop"]
    assert stop["exit_status"] == "abort" and "kill switch" in stop["reason"]
    assert setpoints(rig_factory) == [10.0, 0]        # set before the check; safe at the end


def test_a_run_records_the_code_and_the_settings_it_ran_on(tmp_path, svc, rig_factory, tiled, monkeypatch):
    # from the image (GC_AGENT_IMAGE_CODE) and
    # the copy of the settings it loaded (settings.stamps; test_settings_in_effect.py)
    monkeypatch.setenv("GC_AGENT_IMAGE_CODE", "c0de" * 10)
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "copy.json").write_text(json.dumps({"settings": "5e77" * 10, "commit": "5e77" * 10,
                                                "uncommitted": []}))
    svc.cfg = replace(svc.cfg, settings_copy=copy)
    run_plan("injections", config(svc, tmp_path, "injections", injections=methods("M_A")),
             svc, rig_factory=rig_factory)
    record = sidecar(svc)
    start = tiled[record["uid"]].metadata["start"]
    for where in (start, record):
        assert where["gc_agent_code"] == "c0de" * 10 and where["gc_agent_settings"] == "5e77" * 10
        assert "gc_agent_dev" not in where


def test_a_stop_request_does_not_outlive_its_run(tmp_path, svc, rig_factory):
    status = RunStatus(svc.cfg.plan_status_file)
    on_injection_check(svc, 1, lambda: status.request_stop("agent"))
    one = {"injections": methods("M_A")}
    run_plan("injections", config(svc, tmp_path, "injections", **one), svc,
             rig_factory=rig_factory)                                # past its check
    run_plan("injections", config(svc, tmp_path, "injections", **one), svc,
             rig_factory=rig_factory)
    assert sidecar(svc, "t_002")["error"] is None


# ---- usage: what the campaign has used, for the agent's own budgeting --------------------


def test_usage_counts_from_the_first_plan(tmp_path, svc, rig_factory, monkeypatch):
    from lab_agent_gate.instrument import runs

    campaign_dir = svc.cfg.exchange_dir / "runs" / "C1"
    assert runs.usage(campaign_dir) == {"first_plan_at": None, "elapsed_h": 0.0,
                                        "instrument_h": 0.0, "runs": 0, "injections": 0}
    run_plan("injections", config(svc, tmp_path, "injections", injections=methods("M_A")),
             svc, rig_factory=rig_factory)
    first = json.loads((campaign_dir / "campaign.json").read_text())
    run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert json.loads((campaign_dir / "campaign.json").read_text()) == first   # written once

    monkeypatch.setattr(runs, "now_ts", lambda: first["first_plan_ts"] + 5400)
    used = runs.usage(campaign_dir)
    assert {k: used[k] for k in ("first_plan_at", "elapsed_h", "runs", "injections")} == {
        "first_plan_at": first["first_plan_at"], "elapsed_h": 1.5, "runs": 2, "injections": 3}


def test_usage_counts_instrument_time_on_the_gcs_clock(tmp_path):
    """From the first injection to the last, as the GC stamped them: on the
    simulated GC (gc-sim) its clock runs as Bran's would, while wall time is ~0."""
    from lab_agent_gate.instrument import runs

    (tmp_path / "a_001.json").write_text(json.dumps({"injections": [
        {"row_key": 1, "injection_time": "2026-10-23T10:00:00"},
        {"row_key": 2, "injection_time": "2026-10-23T10:12:00"}]}))
    (tmp_path / "b_002.json").write_text(json.dumps({"injections": [
        {"row_key": 1, "injection_time": "2026-10-23T11:30:00"},
        {"row_key": 2, "injection_time": None}]}))   # a sidecar from before the field
    assert runs.usage(tmp_path)["instrument_h"] == 1.5
    assert runs.usage(tmp_path / "none")["instrument_h"] == 0.0


# ---- the kill switch aborts at once (KillWatcher), e.g. in a long settle -----------------


def test_kill_switch_aborts_a_run_in_its_settle(tmp_path, svc, rig_factory, tiled,
                                                fast_kill_poll):
    """bo_009: a kill during a long settle ends the run then, not after the settle."""
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=when_n2_turns_on(rig_factory, lambda s: s.kill.engage("tester")))
    assert e.value.code == "kill_switch"
    assert_aborted_in_settle(svc, rig_factory, tiled, started, "kill_switch")
    assert "kill switch" in tiled[sidecar(svc)["uid"]].metadata["stop"]["reason"]


def test_kill_switch_aborts_a_plan_that_triggers_the_gc_itself(tmp_path, svc, rig_factory,
                                                               monkeypatch, fast_kill_poll):
    """A plan that skips ``ctx.inject`` skips the check before each injection,
    not the kill switch: the KillWatcher aborts it."""
    import bluesky.plan_stubs as bps

    from lab_agent_gate import plans
    from lab_agent_gate.plans.injections import Injections

    class Rogue(Injections):
        name = "rogue"

        def run(self, ctx, cfg):
            uid = yield from bps.open_run()
            ctx.rig.gc.set_campaign(uid)
            yield from bps.mv(ctx.rig.devices["N2_mfc"], 10.0)
            yield from bps.sleep(60)
            ctx.rig.gc.set_method("M_A")
            yield from bps.trigger(ctx.rig.gc, wait=True)
            yield from bps.close_run()

    real = plans.registry()
    monkeypatch.setattr(plans, "registry", lambda: {**real, "rogue": Rogue})
    svc.cfg = replace(svc.cfg, setup=replace(svc.cfg.setup, plans=("injections", "rogue")))
    path = tmp_path / "rogue.json"
    path.write_text(json.dumps(body("injections")))
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("rogue", load_config(path, config_model("rogue", svc.cfg)), svc,
                 rig_factory=when_n2_turns_on(rig_factory, lambda s: s.kill.engage("tester")))
    assert e.value.code == "kill_switch" and time.monotonic() - started < 10
    assert sidecar(svc)["injections"] == [] and setpoints(rig_factory) == [10.0, 0]


def test_one_file_error_does_not_end_the_watch_on_the_kill_switch(
        tmp_path, svc, rig_factory, monkeypatch, fast_kill_poll):
    real, failed = svc.kill.is_engaged, []

    def is_engaged():
        if threading.current_thread().name == "kill-watcher" and not failed:
            failed.append(1)
            raise OSError("Too many open files")
        return real()

    monkeypatch.setattr(svc.kill, "is_engaged", is_engaged)
    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=when_n2_turns_on(rig_factory, lambda s: s.kill.engage("tester")))
    assert failed and e.value.code == "kill_switch" and time.monotonic() - started < 10
    assert setpoints(rig_factory) == [10.0, 0]


def test_kill_switch_engaged_before_the_run_engine_starts_still_aborts(
        tmp_path, svc, rig_factory, fast_kill_poll):
    """Engaged after the start check, while the rig is built: the watcher waits for
    the RunEngine. Whether the plan's run opened before the abort depends on the
    watcher's timing, so only what must hold either way is checked: refused,
    no injection, gas back at 0 if it was set."""
    def kill_while_building(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        svc.kill.engage("tester")
        return rig

    started = time.monotonic()
    with pytest.raises(Refused) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **SETTLE_60), svc,
                 rig_factory=kill_while_building)
    assert e.value.code == "kill_switch" and time.monotonic() - started < 10
    record = sidecar(svc)
    assert record["injections"] == [] and record["error"].startswith("kill_switch")
    assert setpoints(rig_factory) in ([], [10.0, 0])


# ---- gas: the five ways an `injections` run can have it (plan §4.5) -------------------------


def _timeline(rig_factory):
    """A rig factory that records, in order, each MFC set and each GC trigger."""
    events = []

    def factory(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        for name, device in rig.devices.items():
            def set(value, _set=device.set, _name=name, **kw):
                events.append(f"{_name}={value:g}")
                return _set(value, **kw)
            device.set = set
        trigger = rig.gc.trigger

        def trigger_logged():
            events.append("trigger")
            return trigger()

        rig.gc.trigger = trigger_logged
        return rig

    factory.events = events
    return factory


def _gas_stream(tiled, uid, device="N2_mfc") -> list:
    return list(tiled[uid]["gas"].base["internal"].read()[device])


def test_all_flows_off_first(tmp_path, svc, rig_factory, tiled):
    off = {"flows": {"N2_mfc": 0, "CH4_mfc": 0}, "settle_s": 0, "off_after_s": None}
    result = run_plan("injections", config(svc, tmp_path, "injections",
                                           injections=methods("M_A", "M_B", gas=off)),
                      svc, rig_factory=rig_factory)
    assert setpoints(rig_factory) == [0, 0] and setpoints(rig_factory, "CH4_mfc") == [0, 0]
    assert _gas_stream(tiled, result["uid"]) == [0.0]


def test_hold_sets_once_and_ends_at_the_safe_value(tmp_path, svc, rig_factory, tiled):
    factory = _timeline(rig_factory)
    result = run_plan("injections", config(svc, tmp_path, "injections",
                                           injections=methods("M_A", "M_B", gas=HOLD)),
                      svc, rig_factory=factory)
    assert factory.events == ["N2_mfc=10", "CH4_mfc=5", "trigger", "trigger",
                              "N2_mfc=0", "CH4_mfc=0"]
    run = tiled[result["uid"]]
    assert _gas_stream(tiled, result["uid"]) == [10.0]
    # the extra `gas` stream must not break the one-event-per-injection join
    table = run["primary"].base["internal"].read()
    assert list(table["seq_num"]) == list(table["gc_row_key"]) == [1, 2]


def test_pulse_switches_off_while_the_gc_runs(tmp_path, svc, rig_factory):
    pulse = {"flows": {"N2_mfc": 10.0}, "settle_s": 0.0, "off_after_s": 0.01}
    factory = _timeline(rig_factory)
    run_plan("injections", config(svc, tmp_path, "injections",
                                  injections=methods("M_A", "M_B", gas=pulse, every=True)),
             svc, rig_factory=factory)
    assert factory.events == ["N2_mfc=10", "trigger", "N2_mfc=0",
                              "N2_mfc=10", "trigger", "N2_mfc=0",
                              "N2_mfc=0"]                     # the end of the run


def test_a_flow_series_sets_each_entrys_flows(tmp_path, svc, rig_factory, tiled):
    def n2(value):
        return {"flows": {"N2_mfc": value}, "settle_s": 0, "off_after_s": None}

    injections = [{"method": "M_A", "gas": n2(10)}, {"method": "M_A", "gas": n2(20)}]
    result = run_plan("injections", config(svc, tmp_path, "injections", injections=injections),
                      svc, rig_factory=rig_factory)
    assert setpoints(rig_factory) == [10, 20, 0]
    assert setpoints(rig_factory, "CH4_mfc") == []             # never set, never touched
    assert _gas_stream(tiled, result["uid"]) == [10.0, 20.0]
    assert _gas_stream(tiled, result["uid"], "CH4_mfc") == [0.0, 0.0]   # every MFC is read


@pytest.mark.parametrize("plan", PLANS)
def test_a_flow_outside_a_devices_limits_refuses_before_anything_moves(
        tmp_path, svc, rig_factory, plan):
    too_much = HOLD | {"flows": {"N2_mfc": 10.0, "CH4_mfc": 500.0}}
    with pytest.raises(PlanError) as e:
        run_plan(plan, config(svc, tmp_path, plan, **with_gas(plan, too_much)), svc,
                 rig_factory=rig_factory)
    assert e.value.code == "limit" and "CH4_mfc: 500.0 outside [0, 50]" in e.value.detail
    assert setpoints(rig_factory) == [] and setpoints(rig_factory, "CH4_mfc") == []
    assert sidecar(svc)["error"].startswith("limit")


def test_a_later_entrys_bad_flow_refuses_before_the_first_injection(tmp_path, svc, rig_factory):
    injections = methods("M_A", gas=HOLD) + methods("M_B", gas=HOLD | {"flows": {"N2_mfc": 999}})
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", injections=injections), svc,
                 rig_factory=rig_factory)
    assert e.value.code == "limit" and setpoints(rig_factory) == []


@pytest.mark.parametrize("s, flows", [("svc", {"H2_mfc": 5.0}), ("gc_svc", {"N2_mfc": 5.0})])
def test_a_device_the_setup_lacks_is_refused(tmp_path, request, rig_factory, s, flows):
    s = request.getfixturevalue(s)
    gas = {"flows": flows, "settle_s": 0, "off_after_s": None}
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(s, tmp_path, "injections",
                                      injections=methods("M_A", gas=gas)),
                 s, rig_factory=rig_factory)
    assert e.value.code == "no_such_device" and list(flows)[0] in e.value.detail


def test_failure_to_return_to_the_safe_value_is_alerted_not_swallowed(
        tmp_path, svc, rig_factory, monkeypatch):
    alerts = []
    monkeypatch.setattr(svc.notifier, "alert",
                        lambda kind, reason, **kw: alerts.append((kind, reason)) or True)
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=lambda p, c, s: rig_factory(p, c, s, fail_zero=True))
    assert e.value.code == "device_not_safe"
    assert alerts and alerts[0][0] == "device_not_safe"
    assert alerts[0][1].startswith("check the gas flows: ['CH4_mfc', 'N2_mfc']")
    assert "DEVICES NOT AT THEIR SAFE VALUES" in log_text(svc)


def test_a_device_that_fails_to_set_leaves_the_others_safe(tmp_path, svc, rig_factory):
    def ch4_breaks(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        ch4 = rig.devices["CH4_mfc"]
        real = ch4.set

        def set(value, **kw):
            if value > 0:
                raise RuntimeError("CH4_mfc: comms lost")
            return real(value, **kw)

        ch4.set = set
        return rig

    with pytest.raises(Exception):
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=ch4_breaks)
    assert setpoints(rig_factory) == [10.0, 0]
    assert sidecar(svc)["injections"] == []


def test_a_setpoint_the_hardware_refuses_ends_the_run_with_its_answer(tmp_path, svc, rig_factory):
    """The HTE Control PC refuses a value outside its own limits; the device
    fails its status with the OPC answer (``OpcWriteRefused``)."""
    from ophyd.status import DeviceStatus

    from ophyd_opc_devices.opc import OpcWriteRefused

    def hte_refuses_n2(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        n2 = rig.devices["N2_mfc"]
        real = n2.set

        def set(value, **kw):
            if value == 0:
                return real(value, **kw)
            n2.target = value
            status = DeviceStatus(n2)
            status.set_exception(OpcWriteRefused("PLS_05FIC130_Setpoint_SP", value, "Error"))
            return status

        n2.set = set
        return rig

    with pytest.raises(Exception):
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=hte_refuses_n2)
    error = sidecar(svc)["error"]
    assert error.startswith("FailedStatus") and "refused PLS_05FIC130_Setpoint_SP = 10.0: Error" in error
    assert sidecar(svc)["injections"] == [] and setpoints(rig_factory) == [0]


# ---- methods must exist before any gas -------------------------------------------------


def test_a_missing_method_refuses_before_any_gas(tmp_path, svc, rig_factory):
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("M_A", "NOT_THERE", gas=HOLD)),
                 svc, rig_factory=rig_factory)
    assert e.value.code == "no_such_method" and "NOT_THERE" in e.value.detail
    assert setpoints(rig_factory) == []


def test_an_unreadable_method_refuses_before_any_gas(tmp_path, svc, rig_factory, monkeypatch):
    def make(p, c, s):
        rig = rig_factory(p, c, s)
        real = rig.methods.get_method_parameters

        def params(name):
            if name == "M_A":
                request = httpx.Request("GET", f"http://gc/methods/{name}/parameters")
                httpx.Response(500, request=request,
                               text='{"detail":"cannot read method: x"}').raise_for_status()
            return real(name)

        monkeypatch.setattr(rig.methods, "get_method_parameters", params)
        return rig

    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=make)
    assert e.value.code == "method_unreadable" and "M_A" in e.value.detail
    assert setpoints(rig_factory) == []


def test_the_same_method_may_repeat(tmp_path, svc, rig_factory, tiled):
    result = run_plan("injections", config(svc, tmp_path, "injections",
                                           injections=methods("M_A", "M_A")),
                      svc, rig_factory=rig_factory)
    table = tiled[result["uid"]]["primary"].base["internal"].read()
    assert list(table["gc_method_id"]) == ["M_A", "M_A"]
    # no gas in the config: no device touched, nothing recorded about gas
    assert setpoints(rig_factory) == [] and setpoints(rig_factory, "CH4_mfc") == []
    assert "gas" not in tiled[result["uid"]]


# ---- vials: the GC server's autosampler ------------------------------------------


def _vials(rig_factory, allowed):
    return lambda p, c, s: rig_factory(p, c, s, als_vials=allowed)


def test_each_injection_uses_its_vial(tmp_path, gc_svc, rig_factory, tiled):
    injections = [{"method": "M_A", "vial": 101}, {"method": "M_B", "vial": 103}]
    result = run_plan("injections", config(gc_svc, tmp_path, "injections", injections=injections),
                      gc_svc, rig_factory=_vials(rig_factory, [101, 102, 103]))
    table = tiled[result["uid"]]["primary"].base["internal"].read()
    assert list(table["gc_vial"]) == [101, 103]
    assert rig_factory.made["rig"].devices == {}             # a GC only: nothing else to build


@pytest.mark.parametrize("injections, allowed, code", [
    ([{"method": "M_A", "vial": 101}, {"method": "M_B"}], [101], "vial_required"),
    ([{"method": "M_A", "vial": 105}], [101, 102], "no_such_vial"),
    ([{"method": "M_A", "vial": 101}], None, "no_autosampler"),
])
def test_vials_are_checked_against_the_gc_server(tmp_path, gc_svc, rig_factory,
                                                 injections, allowed, code):
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(gc_svc, tmp_path, "injections", injections=injections),
                 gc_svc, rig_factory=_vials(rig_factory, allowed))
    assert e.value.code == code


# ---- one run at a time, one record per tag ---------------------------------------------------


def test_a_second_run_cannot_start_while_one_runs(tmp_path, svc, rig_factory):
    first = config(svc, tmp_path, "injections")
    RunStatus(svc.cfg.plan_status_file).request("injections", first, tmp_path / "runs",
                                                svc.cfg.plan_request_file)
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections", label="second"), svc,
                 rig_factory=rig_factory)
    assert e.value.code == "plan_running"
    assert rig_factory.made == {}
    still = RunStatus(svc.cfg.plan_status_file).read()
    assert still["running"] is True and still["tag"] == "t_001"


def test_runs_are_numbered_per_campaign_across_labels(tmp_path, svc, rig_factory):
    tags = []
    for label in ("blank", "blank", "screen"):
        tags.append(run_plan("injections", config(svc, tmp_path, "injections", label=label,
                                                  injections=methods("M_A")),
                             svc, rig_factory=rig_factory)["log_path"].rsplit("/", 1)[1])
    assert tags == ["blank_001.log", "blank_002.log", "screen_003.log"]
    assert "tag blank_001" in log_text(svc, "blank_001")          # each run logs only itself
    assert "tag blank_002" not in log_text(svc, "blank_001")
    assert "tag blank_001" not in log_text(svc, "screen_003")


def test_a_run_that_fails_before_injecting_keeps_its_number(tmp_path, svc, rig_factory):
    with pytest.raises(PlanError):
        run_plan("injections", config(svc, tmp_path, "injections",
                                      injections=methods("NOT_THERE")),
                 svc, rig_factory=rig_factory)
    assert sidecar(svc, "t_001")["error"].startswith("no_such_method")
    run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert sidecar(svc, "t_002")["error"] is None


def test_a_refusal_before_the_lock_takes_no_number(tmp_path, svc, rig_factory):
    svc.kill.engage("test")
    with pytest.raises(Refused):
        run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert not (svc.cfg.exchange_dir / "runs" / "C1").exists()


def test_next_tag_counts_only_run_numbers(tmp_path):
    for name in ("inj_bran_02.log", "a_7.json", "b_012.log", "notes.txt", "c_d.log"):
        (tmp_path / name).write_text("")
    assert next_tag(tmp_path, "x") == "x_013"
    assert next_tag(tmp_path / "missing", "x") == "x_001"


def test_status_follows_the_run(tmp_path, svc, rig_factory):
    status = RunStatus(svc.cfg.plan_status_file)
    assert status.read() == {"running": False}
    seen = []
    original = svc.guard.check

    def check(action, **kw):
        if action.name == "injection":
            seen.append(dict(status.read()))
        return original(action, **kw)

    svc.guard.check = check
    run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert [s["iteration"] for s in seen] == [0, 1]
    assert seen[0]["plan"] == "injections" and seen[0]["log_path"].endswith("C1/t_001.log")
    # the page's run card: "1 of 2, M_A"
    assert [(s["injections_planned"], s["method_id"]) for s in seen] == [(2, "M_A"), (2, "M_B")]
    # when it should end (eta.py): rough until a gap between two injections is measured
    assert all(datetime.fromisoformat(s["ends_at"]) for s in seen)
    assert seen[0]["ends_rough"] is True
    final = status.read()
    assert final["running"] is False and final["error"] is None
    assert final["result"]["n_injections"] == 2


def test_the_lock_is_released_when_the_rig_fails(tmp_path, svc):
    def broken(plan, cfg, svc):
        raise RuntimeError("GC device file missing")

    with pytest.raises(RuntimeError):
        run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=broken)
    state = RunStatus(svc.cfg.plan_status_file).read()
    assert state["running"] is False and "GC device file missing" in state["error"]


# ---- records: sidecar and log, in the agent-readable exchange dir ---------------------------


def test_summary_sidecar_and_log(tmp_path, svc, rig_factory, tiled):
    result = run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                      svc, rig_factory=rig_factory)
    assert result["sidecar_path"].startswith(str(svc.cfg.exchange_dir))
    assert result["log_path"].startswith(str(svc.cfg.exchange_dir))

    record = sidecar(svc)
    assert record["plan"] == "injections" and record["uid"] == result["uid"]
    assert record["setup"] == "testrig"
    assert [i["method_id"] for i in record["injections"]] == ["M_A", "M_B"]
    assert [i["row_key"] for i in record["injections"]] == [1, 2]
    assert record["error"] is None

    text = log_text(svc)
    for line in ("plan injections, setup testrig, campaign C1, tag t_001", "methods present",
                 "gas: N2_mfc=10, CH4_mfc=5", "injection 1: method M_A", "injection 2 done",
                 "back at their safe values: CH4_mfc, N2_mfc", "done: 2 injection(s)"):
        assert line in text, line

    start = tiled[result["uid"]].metadata["start"]
    assert start["gc_agent_gate_campaign"] == "C1" and start["tag"] == "t_001"
    assert start["setup"] == "testrig" and start["plan_name"] == "injections"

    events = [e["event"] for e in svc.audit.tail(50)]
    assert "plan.start" in events and "plan.done" in events and "plan.safe_state" in events
    assert events.count("guard.allowed") == 3            # the run + two injections, once each


def test_a_failed_run_logs_the_traceback(tmp_path, svc, rig_factory):
    def gc_went_away(name):
        raise RuntimeError("GC went away")

    def gc_breaks(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        rig.gc.set_method = gc_went_away
        return rig

    with pytest.raises(RuntimeError):
        run_plan("injections", config(svc, tmp_path, "injections", **with_gas("injections")),
                 svc, rig_factory=gc_breaks)
    text = log_text(svc)
    assert "run failed" in text and "Traceback" in text and "GC went away" in text
    assert "GC went away" in sidecar(svc)["error"]
    assert setpoints(rig_factory)[-1] == 0


# ---- the writer's Tiled client: the instance's Tiled and key, never a login ------


@pytest.mark.parametrize("uri, key", [(None, None), ("http://localhost:8000", None),
                                      ("http://localhost:8000", "/nonexistent/.env")])
def test_writer_client_refuses_without_a_key_file(svc, uri, key):
    from pathlib import Path

    from lab_agent_gate.instrument.runner import writer_tiled_client

    gcfg = replace(svc.cfg, tiled_uri=uri, tiled_writer_key_file=Path(key) if key else None)
    with pytest.raises(PlanError) as e:
        writer_tiled_client(gcfg)
    assert e.value.code == "not_configured"


def test_writer_client_uses_the_instances_key(svc, tmp_path, tiled):
    from lab_agent_gate.instrument.runner import writer_tiled_client

    key_file = tmp_path / ".env"
    key_file.write_text(f"TILED_API_KEY={tiled.context.api_key}\n")
    uri = str(tiled.context.api_uri).removesuffix("/")
    client = writer_tiled_client(replace(svc.cfg, tiled_uri=uri, tiled_writer_key_file=key_file))
    assert client.context.api_key == tiled.context.api_key


# ---- a campaign belongs to one setup ------------------------------------


def test_a_campaign_of_another_setup_is_refused(tmp_path, svc, gc_svc, rig_factory):
    run_plan("injections", config(gc_svc, tmp_path, "injections"), gc_svc,
             rig_factory=rig_factory)
    rig_factory.made.clear()
    with pytest.raises(PlanError) as e:
        run_plan("injections", config(svc, tmp_path, "injections"), svc, rig_factory=rig_factory)
    assert e.value.code == "campaign_of_other_setup" and "testgc" in e.value.detail
    assert rig_factory.made == {}                     # refused before anything was built
    run_plan("injections", config(svc, tmp_path, "injections", campaign="C2"), svc,
             rig_factory=rig_factory)
