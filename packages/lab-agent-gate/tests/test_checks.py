"""A setup's checks on a GC method, ``molsieve_window`` first.

The check sees a method only as the GC server reports it (the read-back of
``GET /methods/{name}/parameters``), and runs before a method is created,
in a run's step 7, and before each injection. The loader's tests
are in ``test_manifest.py``, the GC server's read-back in gc-automation's and
gc-sim's own tests.
"""

from __future__ import annotations

import copy
import json
import shutil
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from gc_automation.methods import (CO2Front, GasSamplingValve, LimitViolation, MolsieveRule,
                                   OvenProgram, ProgramRamp, RampedProgram, TempRamp,
                                   ValveEvent, load_limits, validate_molsieve_window)
from lab_agent_gate.instrument.checks import as_created, method_problems, molsieve_window
from lab_agent_gate.instrument.methods import MethodCreateConfig, create_methods
from lab_agent_gate.instrument.plan_configs import PlanError, load_config
from lab_agent_gate.instrument.runner import run_plan
from lab_agent_gate.instrument.runs import RunStatus
from lab_agent_gate.server import build_services

from fakes import (HOLD, TEMPLATE, WINDOW_PARAMS, config, gateway_config, late_window, methods,
                   molsieve_limits, switch_on_molsieve_check, window_client, window_params)

REPO = Path(__file__).resolve().parents[3]
SIM_GC_LIMITS = Path(__file__).resolve().parent / "setups/sim-gc/limits.json"
SIM_TEMPLATES = REPO / "packages" / "gc-sim" / "src" / "gc_sim" / "methods"


@pytest.fixture
def checked_svc(setups):
    """``testrig`` with ``checks: [molsieve_window]`` and a limits file."""
    switch_on_molsieve_check(setups, "testrig")
    return build_services(gateway_config(setups, "testrig"))


# ---- 2. the same verdict as the GC server's rule ------------------------------------------

# The cases of gc-automation's tests/test_molsieve_rule.py: its rule and its
# defaults, each case's changes to them.
RULE = MolsieveRule(valve=3, inlet=1, split_ratio=3.0, margin_min=0.15, window_flow_gain=0.2,
                    co2_front=(CO2Front(oven_c=35, inlet_bar=1.6, front_min=2.40),
                               CO2Front(oven_c=35, inlet_bar=2.2, front_min=1.85),
                               CO2Front(oven_c=50, inlet_bar=1.6, front_min=1.70)))
OVEN = OvenProgram(35, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)])
PRESSURE = RampedProgram(1.6, 0, [])
GSV = GasSamplingValve(load_time=0.2, inject_time=9)


def window(t_open, t_close):
    return [ValveEvent(t_open, 3, 0), ValveEvent(t_close, 3, 1)]


def hot(t):
    return OvenProgram(t, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)])


CASES = {
    "only ON, empty table": ([], {"rule": replace(RULE, co2_front=())}),
    "redundant ON, empty table": ([ValveEvent(0.0, 3, 1), ValveEvent(0.8, 3, 1)],
                                  {"rule": replace(RULE, co2_front=())}),
    "another valve, empty table": ([ValveEvent(0.5, 2, 0)], {"rule": replace(RULE, co2_front=())}),
    "starts OFF": ([], {"initial_state": "OFF"}),
    "starts UNKNOWN": ([], {"initial_state": "UNKNOWN"}),
    "window, empty table": (window(0.5, 1.0), {"rule": replace(RULE, co2_front=())}),
    "two windows": (window(0.5, 0.8) + window(1.0, 1.2), {}),
    "never closes": ([ValveEvent(0.5, 3, 0)], {}),
    "out of order": ([ValveEvent(0.5, 3, 0), ValveEvent(1.0, 3, 1), ValveEvent(0.9, 3, 1)], {}),
    "redundant ON around": ([ValveEvent(0.0, 3, 1)] + window(0.5, 1.5) + [ValveEvent(5.0, 3, 1)],
                            {}),
    "oven not held": (window(0.5, 1.5),
                      {"oven": OvenProgram(35, 1.0, [TempRamp(rate=20, final_temp=200,
                                                              hold_time=1)])}),
    "pressure not held": (window(0.5, 1.5), {"pressure": RampedProgram(
        1.6, 1.0, [ProgramRamp(rate=0.5, final_value=2.5, hold_time=0)])}),
    "constant pressure": (window(0.5, 1.5), {}),
    "split 4": (window(0.5, 1.5), {"split_ratio": 4.0}),
    "not in split mode": (window(0.5, 1.5), {"split_ratio": None}),
    "inject_time short": (window(0.5, 1.5), {"gsv": GasSamplingValve(0.2, 1.0)}),
    "blank, not exempt": (window(0.5, 1.5), {"gsv": GasSamplingValve(0.2, 0)}),
    "blank, exempt": (window(0.5, 1.5), {"gsv": GasSamplingValve(0.2, 0),
                                         "rule": replace(RULE, zero_inject_blank=True)}),
    "short, exempt": (window(0.5, 1.5), {"gsv": GasSamplingValve(0.2, 0.01),
                                         "rule": replace(RULE, zero_inject_blank=True)}),
    "blank, split 4": (window(0.5, 1.5), {"gsv": GasSamplingValve(0.2, 0), "split_ratio": 4.0,
                                          "rule": replace(RULE, zero_inject_blank=True)}),
    "largest bound": (window(0.5, 1.5), {}),
    "exactly at the bound": (window(0.75, 2.0), {}),
    "one step late": (window(0.75, 2.01), {}),
    "between temperatures, early": (window(0.5, 1.2), {"oven": hot(40)}),
    "between temperatures, late": (window(0.5, 1.45), {"oven": hot(40)}),
    "between pressures": (window(0.5, 1.6), {"pressure": RampedProgram(1.9, 0, [])}),
    "too hot": (window(0.5, 1.0), {"oven": hot(55)}),
    "pressure too high": (window(0.5, 1.0), {"pressure": RampedProgram(2.5, 0, [])}),
    "long window, no gain": (window(0.2, 2.0), {"rule": replace(RULE, window_flow_gain=0.0)}),
    "long window, gain": (window(0.2, 2.0), {}),
    "exact_only, at a point": (window(0.5, 1.5), {"rule": replace(RULE, exact_only=True)}),
    "exact_only, off a point": (window(0.5, 1.2), {"rule": replace(RULE, exact_only=True),
                                                   "oven": hot(40)}),
}


def read_back(events, initial_state, oven, pressure, split_ratio, gsv) -> dict:
    """The method as the GC server would read it back."""
    return {
        "oven": asdict(oven),
        "inlets": [{"inlet": 1, "pressure_bar": asdict(pressure), "split_ratio": split_ratio,
                    "temperature": 250.0},
                   {"inlet": 2, "pressure_bar": asdict(RampedProgram(9.0, 0, [])),
                    "split_ratio": None, "temperature": 250.0}],
        "valves": [{"valve": n, "initial_state": initial_state if n == 3 else "UNKNOWN"}
                   for n in range(1, 9)],
        "valve_events": [asdict(e) for e in events],
        "gas_sampling_valve": asdict(gsv),
    }


@pytest.mark.parametrize("name", CASES)
def test_2_the_check_gives_the_gc_servers_verdict(name):
    events, over = CASES[name]
    rule = over.get("rule", RULE)
    args = {"initial_state": over.get("initial_state", "ON"), "oven": over.get("oven", OVEN),
            "pressure": over.get("pressure", PRESSURE),
            "split_ratio": over.get("split_ratio", 3.0), "gsv": over.get("gsv", GSV)}
    try:
        validate_molsieve_window(rule, args["initial_state"], events, args["oven"],
                                 args["pressure"], args["split_ratio"], args["gsv"])
        servers = []
    except LimitViolation as e:
        servers = e.violations
    limits = replace(load_limits(), molsieve=rule)
    assert molsieve_window(read_back(events, **args), limits) == servers


def test_2_the_cases_pass_and_fail_as_in_gc_automation():
    """Not every case passes, nor every case fails: the comparison above means something."""
    limits = replace(load_limits(), molsieve=RULE)
    passing = [name for name, (events, over) in CASES.items()
               if not molsieve_window(read_back(events, **{
                   "initial_state": over.get("initial_state", "ON"),
                   "oven": over.get("oven", OVEN), "pressure": over.get("pressure", PRESSURE),
                   "split_ratio": over.get("split_ratio", 3.0), "gsv": over.get("gsv", GSV)}),
                   replace(limits, molsieve=over.get("rule", RULE)))]
    assert set(passing) == {
        "only ON, empty table", "redundant ON, empty table", "another valve, empty table",
        "redundant ON around", "constant pressure", "blank, exempt", "largest bound",
        "exactly at the bound", "between temperatures, early", "long window, no gain",
        "exact_only, at a point"}


# ---- 7. a read-back without a value the check reads is refused ------------------------------


def _without(path: str):
    params = copy.deepcopy(WINDOW_PARAMS)
    if path == "valves":
        del params["valves"]
    elif path == "valve 3":
        params["valves"] = [v for v in params["valves"] if v["valve"] != 3]
    elif path == "split_ratio":
        del params["inlets"][0]["split_ratio"]
    elif path == "inlet 1":
        params["inlets"] = []
    elif path == "oven hold":
        del params["oven"]["initial_hold"]
    elif path == "gas_sampling_valve":
        params["gas_sampling_valve"] = None
    elif path == "valve_events":
        del params["valve_events"]
    elif path == "event position":
        del params["valve_events"][1]["position"]
    elif path == "a number as text":
        params["oven"]["initial_temp"] = "45"
    return params


@pytest.fixture
def molsieve(tmp_path):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(molsieve_limits()))
    return load_limits(path)


def test_the_window_params_keep_the_rule(molsieve):
    assert molsieve_window(WINDOW_PARAMS, molsieve) == []
    assert molsieve_window(late_window(copy.deepcopy(WINDOW_PARAMS)), molsieve) != []


@pytest.mark.parametrize("missing", ["valves", "valve 3", "split_ratio", "inlet 1", "oven hold",
                                     "gas_sampling_valve", "valve_events", "event position",
                                     "a number as text"])
def test_7_a_read_back_without_a_value_the_check_reads_is_refused(molsieve, missing):
    problems = molsieve_window(_without(missing), molsieve)
    assert len(problems) == 1 and problems[0].startswith("the read-back has no usable ")


def test_7_without_the_valves_initial_state_even_a_method_without_a_window(molsieve):
    params = _without("valves")
    params["valve_events"] = []
    assert molsieve_window(params, molsieve) == [
        "the read-back has no usable initial state of valve 3 (a GC server before API 0.5?)"]


# ---- what the setup's checks find: names, a limits file that does not load ---------------


def test_the_problems_name_their_check(checked_svc):
    setup = checked_svc.cfg.setup
    assert method_problems(setup, WINDOW_PARAMS) == {}
    found = method_problems(setup, late_window(copy.deepcopy(WINDOW_PARAMS)))
    assert list(found) == ["molsieve_window"] and found["molsieve_window"]


@pytest.mark.parametrize("break_it", [lambda f: f.write_text("{ not json"),
                                      lambda f: f.unlink()], ids=["not json", "gone"])
def test_a_limits_file_that_stops_loading_refuses_every_method(checked_svc, break_it):
    setup = checked_svc.cfg.setup
    break_it(setup.root / "limits.json")
    found = method_problems(setup, WINDOW_PARAMS)
    assert list(found) == ["molsieve_window"]
    assert "limits.json does not load" in found["molsieve_window"][0]


def test_a_molsieve_block_removed_later_refuses_every_method(checked_svc):
    setup = checked_svc.cfg.setup
    limits = molsieve_limits()
    del limits["molsieve"]
    (setup.root / "limits.json").write_text(json.dumps(limits))
    assert method_problems(setup, WINDOW_PARAMS) == {
        "molsieve_window": ["limits.json has no molsieve block"]}


def test_8_a_setup_without_checks_runs_none(svc):
    assert svc.cfg.setup.checks == ()
    assert method_problems(svc.cfg.setup, {}) == {}


# ---- the method as it will be: the requested changes over the template ----------------------


@pytest.fixture
def sim_server(tmp_path):
    """The simulated GC's server, in process, without a molsieve rule of its
    own and with Bran's range of split ratios (the simulator allows 4 only): what
    GC-agent predicts is compared with what the server writes."""
    from fastapi.testclient import TestClient
    from gc_automation import ChemStationBridge, GCController
    from gc_automation.server import create_app
    from gc_ophyd.gc_client import HTTPGCClient

    limits = json.loads(SIM_GC_LIMITS.read_text())
    del limits["molsieve"]
    limits["split_ratio_min"], limits["split_ratio_max"] = 2, 10
    limits_file = tmp_path / "limits.json"
    limits_file.write_text(json.dumps(limits))
    library = tmp_path / "library"
    shutil.copytree(SIM_TEMPLATES / "Automation_0003.M", library / "SIM.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits_file=limits_file, method_dir=str(library))
    client = HTTPGCClient("http://gc", method="SIM", data_dir="D", experiment_name="E")
    client._http = TestClient(app, base_url="http://gc")
    return client


READ_BY_THE_CHECK = ("oven", "inlets", "valves", "valve_events", "gas_sampling_valve")

BODIES = {
    "oven": {"oven": {"initial_temp": 45.0, "initial_hold": 2.0,
                      "ramps": [{"rate": 15.0, "final_temp": 150.0, "hold_time": 2.5}]}},
    "inlet and split": {"inlet_pressures": [{"inlet": 1, "program": {
                            "initial_value": 1.2, "initial_hold": 2.0, "ramps": [
                                {"rate": 1.0, "final_value": 2.5, "hold_time": 4.5},
                                {"rate": 1.0, "final_value": 1.2, "hold_time": 0.0}]}}],
                        "inlet_split_ratios": [{"inlet": 1, "split_ratio": 3.0}]},
    "events with positions": {"valve_events": [{"time": 0.0, "position": 3, "value": 1},
                                                {"time": 0.8, "position": 3, "value": 0},
                                                {"time": 1.8, "position": 3, "value": 1}]},
    "events without positions": {"valve_events": [{"time": 0.5, "value": 0},
                                                  {"time": 1.5, "value": 1}]},
    "no events": {"valve_events": []},
    "gas-sampling valve": {"gas_sampling_valve": {"load_time": 0.2, "inject_time": 4.0}},
}


@pytest.mark.parametrize("name", BODIES)
def test_the_method_as_it_will_be_is_what_the_gc_server_writes(sim_server, name):
    template = sim_server.get_method_parameters("SIM")
    body = {"source": "SIM", "new_name": f"P_{len(name)}", **BODIES[name]}
    predicted = as_created(template, body)
    written = sim_server.create_method(body)["parameters"]
    for group in READ_BY_THE_CHECK:
        assert predicted[group] == written[group], group


def test_an_event_without_a_position_the_template_lacks_is_unreadable():
    body = {"valve_events": [{"time": 0.1, "value": 1}] * 4}
    method = as_created(WINDOW_PARAMS, body)
    assert method["valve_events"][3]["position"] is None


# ---- 3 and 4. create: refused before anything is sent ----------------------------------------


def create(tmp_path, *new_methods) -> MethodCreateConfig:
    path = tmp_path / "create.json"
    path.write_text(json.dumps({"campaign": "C1", "template": TEMPLATE,
                                "methods": list(new_methods)}))
    return load_config(path, MethodCreateConfig)


def recording_client(**params):
    """A replayed GC server that keeps every create request it was sent."""
    client = window_client(**params)
    client.sent = []
    client.reject_if = lambda body: client.sent.append(body["new_name"])
    return client


LATE = {"kind": "valve_event_time", "args": {"index": 2}}


def test_3_create_from_set_targets_refuses_before_sending(tmp_path, checked_svc):
    client = recording_client()
    results = create_methods(create(
        tmp_path,
        {"name": "LATE", "set": [{"target": LATE, "value": 2.4}]},
        {"name": "EARLY", "set": [{"target": LATE, "value": 1.6}]}), client, checked_svc)
    assert [r["status"] for r in results] == ["rejected", "created"]
    assert results[0]["checks"] == ["molsieve_window"]
    assert any(v.startswith("molsieve_window: t_close=2.4 is too late")
               for v in results[0]["violations"])
    assert client.sent == ["AG_EARLY"]


def test_3_create_from_whole_programs_refuses_before_sending(tmp_path, checked_svc):
    client = recording_client()
    late = [{"time": 0.0, "position": 3, "value": 1}, {"time": 0.8, "position": 3, "value": 0},
            {"time": 2.4, "position": 3, "value": 1}]
    results = create_methods(create(
        tmp_path,
        {"name": "LATE", "valve_events": late},
        {"name": "SPLIT4", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 4.0}]},
        {"name": "OK", "valve_events": late[:2] + [{**late[2], "time": 1.6}]}),
        client, checked_svc)
    assert [r["status"] for r in results] == ["rejected", "rejected", "created"]
    assert any("split_ratio=4.0 is not the signed 3.0" in v for v in results[1]["violations"])
    assert client.sent == ["AG_OK"]
    audited = [e for e in checked_svc.audit.tail(10) if e["event"] == "method.create"]
    assert [e["result"]["status"] for e in audited] == ["rejected", "rejected", "created"]


def test_4_an_oven_change_alone_is_checked_against_the_templates_window(tmp_path, checked_svc):
    client = recording_client()
    short_hold = {"initial_temp": 45.0, "initial_hold": 1.0,
                  "ramps": [{"rate": 15.0, "final_temp": 150.0, "hold_time": 2.5}]}
    hotter = {**short_hold, "initial_hold": 2.0, "initial_temp": 50.0}
    results = create_methods(create(
        tmp_path, {"name": "HOLD", "oven": short_hold}, {"name": "HOT", "oven": hotter},
        {"name": "HOLD_SET", "set": [{"target": {"kind": "oven_initial_hold"}, "value": 1.0}]}),
        client, checked_svc)
    assert [r["status"] for r in results] == ["rejected", "rejected", "rejected"]
    assert any("oven initial_hold=1.0" in v for v in results[0]["violations"])
    assert any("no signed point" in v for v in results[1]["violations"])
    assert client.sent == []


def test_7_create_from_a_template_without_the_valves_initial_state_is_refused(
        tmp_path, checked_svc):
    old_server = window_params()
    del old_server["valves"]
    client = recording_client(**{TEMPLATE: old_server})
    results = create_methods(create(tmp_path, {"name": "G", "gas_sampling_valve": {
        "load_time": 0.2, "inject_time": 4.0}}), client, checked_svc)
    assert results[0]["status"] == "rejected"
    assert "initial state of valve 3" in results[0]["violations"][0]
    assert client.sent == []


def test_8_create_without_checks_sends_what_the_gc_server_judges(tmp_path, svc):
    client = recording_client()
    results = create_methods(create(tmp_path, {"name": "LATE", "set": [
        {"target": LATE, "value": 2.4}]}), client, svc)
    assert [r["status"] for r in results] == ["created"]
    assert client.sent == ["AG_LATE"]


def test_create_without_a_setup_is_refused(tmp_path, services):
    with pytest.raises(PlanError) as e:
        create_methods(create(tmp_path, {"name": "G", "gas_sampling_valve": {
            "load_time": 0.2, "inject_time": 4.0}}), recording_client(), services)
    assert e.value.code == "not_configured"


# ---- 5, 6 and 8. a run ----------------------------------------------------------------------

runs = pytest.mark.usefixtures("runners_up")   # a runner is up: the API takes requests


def gas_rig(rig_factory, client):
    def factory(plan, cfg, svc):
        return rig_factory(plan, cfg, svc, client=client)
    return factory


def plan_state(svc) -> dict:
    return RunStatus(svc.cfg.plan_status_file).read()


@runs
def test_5_a_library_method_that_breaks_the_rule_is_refused_in_step_7(
        tmp_path, checked_svc, rig_factory, plan_history):
    client = window_client(M_B=late_window(window_params()))
    cfg = config(checked_svc, tmp_path, "injections", injections=methods("M_A", "M_B", gas=HOLD))
    with pytest.raises(PlanError) as e:
        run_plan("injections", cfg, checked_svc, rig_factory=gas_rig(rig_factory, client))
    assert e.value.code == "method_check"
    assert "M_B" in e.value.detail and "molsieve_window" in e.value.detail
    assert not any(s.get("phase") == "running" for s in plan_history.states)
    rig = rig_factory.made["rig"]
    assert all(device.setpoints == [] for device in rig.devices.values())   # no gas moved
    assert client._starts == 0                                              # no injection
    final = plan_state(checked_svc)
    assert final["running"] is False and final["error_code"] == "method_check"
    assert "gas_safe_at" in final


@runs
def test_6_a_method_changed_after_step_7_is_refused_before_its_injection(
        tmp_path, checked_svc, rig_factory, plan_history, tiled):
    m_b = window_params()
    client = window_client(M_B=m_b)
    plan_history.on_phase["running"] = lambda: late_window(m_b)   # changed on the GC PC
    cfg = config(checked_svc, tmp_path, "injections", injections=methods("M_A", "M_B", gas=HOLD))
    with pytest.raises(PlanError) as e:
        run_plan("injections", cfg, checked_svc, rig_factory=gas_rig(rig_factory, client))
    assert e.value.code == "method_check" and "M_B" in e.value.detail
    assert client._starts == 1                               # M_A ran, M_B was never started
    rig = rig_factory.made["rig"]
    assert rig.devices["N2_mfc"].setpoints[-1] == 0          # back at the safe value
    record = json.loads((checked_svc.cfg.exchange_dir / "runs" / "C1" / "t_001.json").read_text())
    assert record["error"].startswith("method_check: ")
    assert tiled[record["uid"]].metadata["stop"]["exit_status"] == "abort"
    assert plan_state(checked_svc)["error_code"] == "method_check"


@runs
def test_8_a_run_on_a_setup_without_checks_runs_any_method(tmp_path, svc, rig_factory):
    client = window_client(M_A=late_window(window_params()))
    cfg = config(svc, tmp_path, "injections", injections=methods("M_A", gas=HOLD))
    result = run_plan("injections", cfg, svc, rig_factory=gas_rig(rig_factory, client))
    assert result["n_injections"] == 1


# ---- 10. every template the simulator ships keeps the rule ---------------------------------


def _templates():
    return sorted(p.stem for p in SIM_TEMPLATES.glob("*.M"))


@pytest.mark.parametrize("name", _templates())
def test_10_every_simulator_template_passes_both_checks(tmp_path, name):
    """Through GC-agent's check, on the GC server's read-back, and through
    the GC server's own rule (``save_as``), under ``setups/sim-gc/limits.json``."""
    from fastapi.testclient import TestClient
    from gc_automation import ChemStationBridge, GCController
    from gc_automation.methods import GCMethod
    from gc_automation.server import create_app

    limits = load_limits(SIM_GC_LIMITS)
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits_file=SIM_GC_LIMITS,
                     method_dir=str(SIM_TEMPLATES))
    params = TestClient(app).get(f"/methods/{name}/parameters").json()["parameters"]
    assert molsieve_window(params, limits) == []
    GCMethod.load(SIM_TEMPLATES / f"{name}.M").save_as(tmp_path / f"{name}.M", limits)
