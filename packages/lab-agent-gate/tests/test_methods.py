"""The method tool: list, show and create methods from a template.

Method creation needs a setup (its checks, ``test_checks.py``): the tests
create on ``testrig``, which names none.

Creation from flat ``set`` targets runs the real MethodSpace encoding +
read-back check against the replay GC server; the GC server's limits are
simulated with ``reject_if``. Creation from whole programs runs against the
real gc-automation GC server (in process, the workspace member) over its
instrument method fixtures, so its limits and editor are the real ones.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from lab_agent_gate.instrument import methods
from lab_agent_gate.instrument.methods import (
    MethodCreateConfig,
    create_methods,
    list_methods,
    method_limits,
    show_method,
)
from lab_agent_gate.instrument.plan_configs import PlanError, load_config
from lab_agent_gate.safety.guard import Refused

from fakes import TEMPLATE, replay_client

OVEN = {"kind": "oven_isothermal_temp", "args": {"hold_min": 5.0}}
INLET1 = {"kind": "inlet_pressure_initial", "args": {"inlet": 1}}


def body(**over) -> dict:
    return {"campaign": "C1", "template": TEMPLATE, "methods": [
        {"name": "T120_P20", "set": [{"target": OVEN, "value": 120}, {"target": INLET1, "value": 2.0}]},
        {"name": "T160_P20", "set": [{"target": OVEN, "value": 160}, {"target": INLET1, "value": 2.0}]},
    ]} | over


def config(tmp_path, **over) -> MethodCreateConfig:
    path = tmp_path / "methods.json"
    path.write_text(json.dumps(body(**over)))
    return load_config(path, MethodCreateConfig)


# ---- create -------------------------------------------------------------------


def test_create_writes_prefixed_methods_with_the_values_asked_for(tmp_path, svc):
    client = replay_client()
    results = create_methods(config(tmp_path), client, svc)
    assert [(r["name"], r["status"]) for r in results] == [("AG_T120_P20", "created"),
                                                            ("AG_T160_P20", "created")]
    made = client.get_method_parameters("AG_T160_P20")
    assert made["oven"]["initial_temp"] == 160
    assert made["inlets"][0]["pressure_bar"]["initial_value"] == 2.0


def test_a_limit_rejection_is_reported_per_method(tmp_path, svc):
    def limits(body):
        return "oven_temp_max: 160 > 150" if body["oven"]["initial_temp"] > 150 else None

    results = create_methods(config(tmp_path), replay_client(reject_if=limits), svc)
    assert [r["status"] for r in results] == ["created", "rejected"]
    assert results[1]["violations"] == ["oven_temp_max: 160 > 150"]


def test_a_target_the_template_lacks_is_rejected_and_the_others_are_made(tmp_path, svc):
    lacking = {"name": "R5", "set": [{"target": {"kind": "oven_ramp_rate", "args": {"index": 5}}, "value": 10}]}
    results = create_methods(config(tmp_path, methods=[*body()["methods"], lacking]), replay_client(), svc)
    assert [r["status"] for r in results] == ["created", "created", "rejected"]
    assert "ramp 5" in results[2]["violations"][0]


def test_an_existing_name_is_reported_not_overwritten(tmp_path, svc):
    client = replay_client()
    create_methods(config(tmp_path), client, svc)
    again = create_methods(config(tmp_path), client, svc)
    assert [r["status"] for r in again] == ["exists", "exists"]


def test_the_kill_switch_refuses_method_creation(tmp_path, svc):
    svc.kill.engage("tester")
    client = replay_client()
    with pytest.raises(Refused):
        create_methods(config(tmp_path), client, svc)
    assert client.get_method_parameters("AG_T120_P20") is None


def test_every_create_is_audited(tmp_path, svc):
    create_methods(config(tmp_path), replay_client(), svc)
    creates = [e for e in svc.audit.tail(20) if e["event"] == "method.create"]
    assert [e["args"]["name"] for e in creates] == ["AG_T120_P20", "AG_T160_P20"]


def test_a_missing_template_is_refused_before_anything_is_made(tmp_path, svc):
    with pytest.raises(PlanError) as e:
        create_methods(config(tmp_path, template="NOPE"), replay_client(), svc)
    assert e.value.code == "no_such_method"


RAMPS = {"initial_temp": 35, "initial_hold": 1.3,
         "ramps": [{"rate": 15, "final_temp": 100, "hold_time": 1}]}
PROGRAM = {"initial_value": 2.0, "initial_hold": 0, "ramps": []}


@pytest.mark.parametrize("over", [
    {"methods": [{"name": "X", "set": [{"target": OVEN, "value": 100},
                                       {"target": OVEN, "value": 110}]}]},   # same target twice
    {"methods": [{"name": "../X", "set": [{"target": OVEN, "value": 100}]}]},
    {"methods": [{"name": "X", "set": []}]},
    {"methods": [{"name": "X", "set": [{"target": {"kind": "inlet_pressure_initial",   # finding B
                                                   "args": {"inlet": 1, "scale": 1.2e6}},
                                        "value": 2.0}]}]},
    {"methods": [{"name": "X"}]},                                          # nothing to change
    {"methods": [{"name": "X", "set": [{"target": OVEN, "value": 100}], "oven": RAMPS}]},
    {"methods": [{"name": "X", "oven": {**RAMPS, "initial_temp": float("nan")}}]},
    {"methods": [{"name": "X", "valve_events": [{"time": 1, "position": 3, "value": 2}]}]},
    {"methods": [{"name": "X", "valve_events": [{"time": 1, "value": 1}]}]},   # no valve
    {"methods": [{"name": "X", "inlet_pressures": [{"inlet": 1, "program": PROGRAM},
                                                   {"inlet": 1, "program": PROGRAM}]}]},
    {"methods": [{"name": "X", "inlet_pressures": [
        {"inlet": 1, "program": {"initial_value": 2.0, "initial_hold": 0}}]}]},  # ramps unsaid
    {"methods": [{"name": "X", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 5},
                                                      {"inlet": 1, "split_ratio": 4}]}]},
    {"methods": [{"name": "X", "aux_pressures": [{"aux": 3, "program": PROGRAM},
                                                 {"aux": 3, "program": PROGRAM}]}]},
    {"methods": [{"name": "X", "aux_pressures": [{"aux": 0, "program": PROGRAM}]}]},
    {"template": "../T"},
    {"campaign": "c" * 129},                    # longer than a campaign's name can be
    {"methods": []},
])
def test_bad_create_configs_are_refused(tmp_path, over):
    with pytest.raises(PlanError):
        config(tmp_path, **over)


# ---- whole programs, against the real GC server ------------------------------

GC_FIXTURES = Path(__file__).resolve().parents[2] / "gc-automation" / "tests" / "method_files"


@pytest.fixture
def gc_server(tmp_path):
    """The GC server's method routes, in process, as the gateway's HTTP client sees them.

    PRES_TEMPLATE is pressure-controlled (both inlets ramped) and switches
    valve 3 at 0.8/1.5/2 min; FLOW_TEMPLATE is flow-controlled (column 2 ramped);
    LIQUID_TEMPLATE is the liquid GC's, which injects with the autosampler.
    """
    from gc_automation.methods import load_limits

    return _gc_server(tmp_path, load_limits())


def _gc_server(tmp_path, limits):
    from fastapi.testclient import TestClient
    from gc_automation import ChemStationBridge, GCController
    from gc_automation.server import create_app
    from gc_ophyd.gc_client import HTTPGCClient

    library = tmp_path / "library"
    library.mkdir(parents=True)
    shutil.copytree(GC_FIXTURES / "BASE_PRES.M", library / "PRES_TEMPLATE.M")
    shutil.copy(GC_FIXTURES / "TESTMETHOD_working.amx", library / "FLOW_TEMPLATE.amx")
    shutil.copytree(GC_FIXTURES / "LIQUID_ALS.M", library / "LIQUID_TEMPLATE.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits=limits, method_dir=str(library))
    client = HTTPGCClient("http://gc", method="PRES_TEMPLATE", data_dir="D", experiment_name="E")
    client._http = TestClient(app, base_url="http://gc")
    return client


def programs(tmp_path, *new_methods, template="PRES_TEMPLATE") -> MethodCreateConfig:
    path = tmp_path / "programs.json"
    path.write_text(json.dumps({"campaign": "C1", "template": template,
                                "methods": list(new_methods)}))
    return load_config(path, MethodCreateConfig)


TWO_RAMPS = {"initial_temp": 35, "initial_hold": 1.3, "ramps": [
    {"rate": 15, "final_temp": 100, "hold_time": 1},
    {"rate": 30, "final_temp": 150, "hold_time": 2}]}
PRESSURE_BAR = {"initial_value": 1.6, "initial_hold": 2, "ramps": [
    {"rate": 1, "final_value": 2.5, "hold_time": 3},
    {"rate": 0.5, "final_value": 2.0, "hold_time": 0}]}     # steps back down: allowed
FOUR_EVENTS = [{"time": 0.5, "position": 3, "value": 1}, {"time": 1.5, "position": 3, "value": 0},
               {"time": 2.5, "position": 3, "value": 1}, {"time": 4.0, "position": 3, "value": 0}]
CUT = {"load_time": 0.2, "inject_time": 3.0}


def test_whole_programs_are_created_as_asked(tmp_path, svc, gc_server):
    results = create_methods(programs(tmp_path, {
        "name": "CUT3", "oven": TWO_RAMPS,
        "inlet_pressures": [{"inlet": 1, "program": PRESSURE_BAR}],
        "valve_events": FOUR_EVENTS, "gas_sampling_valve": CUT}), gc_server, svc)
    assert results == [{"name": "AG_CUT3", "status": "created"}]

    made = show_method(gc_server, "AG_CUT3")["parameters"]
    assert made["oven"] == TWO_RAMPS
    assert made["inlets"][0]["pressure_bar"] == PRESSURE_BAR
    assert made["valve_events"] == FOUR_EVENTS
    assert made["gas_sampling_valve"] == CUT
    # what was not asked for is the template's
    template = show_method(gc_server, "PRES_TEMPLATE")["parameters"]
    assert made["inlets"][1] == template["inlets"][1]


def test_a_column_flow_program_on_a_flow_template(tmp_path, svc, gc_server):
    flow = {"initial_value": 3, "initial_hold": 0, "ramps": [
        {"rate": 20, "final_value": 12, "hold_time": 0.5},
        {"rate": 10, "final_value": 17, "hold_time": 0}]}
    results = create_methods(programs(tmp_path, {
        "name": "FLOW", "column_flows": [{"column": 2, "program": flow}],
        # the template's own split, 28, is too much for the inlet at 17 mL/min
        "inlet_split_ratios": [{"inlet": 1, "split_ratio": 4}]},
        template="FLOW_TEMPLATE"), gc_server, svc)
    assert [r["status"] for r in results] == ["created"]
    assert show_method(gc_server, "AG_FLOW")["parameters"]["columns"][1]["flow"] == flow


def test_a_split_ratio_is_created_or_refused_with_its_range(tmp_path, svc, gc_server):
    results = create_methods(programs(
        tmp_path,
        {"name": "S5", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 5}]},
        {"name": "S6", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 6}]}),
        gc_server, svc)
    assert [r["status"] for r in results] == ["created", "rejected"]
    assert show_method(gc_server, "AG_S5")["parameters"]["inlets"][0]["split_ratio"] == 5
    assert "split_ratio <=" in results[1]["violations"][0]


def test_an_aux_pressure_is_created_where_the_limits_allow_it(tmp_path, svc):
    from dataclasses import replace

    from gc_automation.methods import load_limits

    # AUX 3 only, as on Bran; PRES_TEMPLATE has AUX 1 (1.5 bar) and AUX 3 (0.8 bar).
    server = _gc_server(tmp_path, replace(load_limits(), aux_pressure_range=[None, None, [0.5, 1.5]]))
    aux = {"initial_value": 1.2, "initial_hold": 0, "ramps": []}
    results = create_methods(programs(
        tmp_path,
        {"name": "A3", "aux_pressures": [{"aux": 3, "program": aux}]},
        {"name": "A1", "aux_pressures": [{"aux": 1, "program": aux}]}),
        server, svc)
    assert [r["status"] for r in results] == ["created", "rejected"]
    made = show_method(server, "AG_A3")["parameters"]["aux_pressures"]
    assert made[2] == {"aux": 3, "pressure_bar": aux}
    assert "AUX 1 pressure cannot be edited" in results[1]["violations"][0]


def test_valve_events_can_all_be_removed(tmp_path, svc, gc_server):
    results = create_methods(programs(tmp_path, {"name": "NOV", "valve_events": []}),
                             gc_server, svc)
    assert [r["status"] for r in results] == ["created"]
    assert show_method(gc_server, "AG_NOV")["parameters"]["valve_events"] == []


def test_the_gc_servers_refusals_come_back_per_method(tmp_path, svc, gc_server):
    three = {**TWO_RAMPS, "ramps": TWO_RAMPS["ramps"]
             + [{"rate": 30, "final_temp": 200, "hold_time": 0}]}
    down = {**TWO_RAMPS, "ramps": [TWO_RAMPS["ramps"][1], TWO_RAMPS["ramps"][0]]}
    results = create_methods(programs(
        tmp_path,
        {"name": "THREE", "oven": three},                                    # max_ramps is 2
        {"name": "DOWN", "oven": down},                                      # 150 -> 100 degC
        {"name": "V2", "valve_events": [{"time": 1, "position": 2, "value": 1}]},
        {"name": "OK", "gas_sampling_valve": CUT}), gc_server, svc)
    assert [r["status"] for r in results] == ["rejected", "rejected", "rejected", "created"]
    assert "ramp count 3" in results[0]["violations"][0]
    assert "must not go down" in results[1]["violations"][0]
    assert "only switches valve(s) [3]" in results[2]["violations"][0]


def test_the_injection_volume_on_the_liquid_gc(tmp_path, svc):
    """With the liquid GC's own limits file: 0.1-2 uL is created and read
    back, more is the GC server's refusal; without a range, any volume is."""
    from dataclasses import replace

    from gc_automation.methods import load_limits

    limits = load_limits(Path(__file__).resolve().parent / "setups/liquid-gc/limits.json")
    liquid = _gc_server(tmp_path / "liquid", limits)
    results = create_methods(programs(
        tmp_path, {"name": "V2", "injection_volume": 2}, {"name": "V5", "injection_volume": 5},
        template="LIQUID_TEMPLATE"), liquid, svc)
    assert [r["status"] for r in results] == ["created", "rejected"]
    assert show_method(liquid, "AG_V2")["parameters"]["injection_volume"] == 2
    assert "injection_volume=5.0 µL outside [0.1, 2]" in results[1]["violations"][0]

    no_range = _gc_server(tmp_path / "no_range", replace(limits, injection_volume_range=None))
    refused = create_methods(programs(
        tmp_path, {"name": "V1", "injection_volume": 1}, template="LIQUID_TEMPLATE"), no_range, svc)
    assert refused[0]["status"] == "rejected"
    assert "no injection_volume_range" in refused[0]["violations"][0]


class _DropsPosition:
    """A GC server from before valve events could be added: it ignores ``position``."""

    def get_method_parameters(self, name):
        return {"valve_events": [{"time": 0.8, "position": 3, "value": 1}]}

    def create_method(self, body):
        return {"parameters": {"valve_events": [
            {"time": e["time"], "position": 3, "value": e["value"]} for e in body["valve_events"]]}}


def test_a_read_back_that_differs_is_verify_failed(tmp_path, svc):
    results = create_methods(programs(tmp_path, {
        "name": "V", "valve_events": [{"time": 0.8, "position": 1, "value": 1}]}),
        _DropsPosition(), svc)
    assert results[0]["status"] == "verify_failed"
    assert results[0]["problems"] == ["valve_events[0].position: 3 != 1"]


# ---- list and show ------------------------------------------------------------


def test_show_returns_parameters_or_refuses(svc):
    client = replay_client()
    shown = show_method(client, "M_A")
    assert shown["parameters"]["oven"]["initial_temp"] == 40.0
    assert shown["parameters"]["inlets"][0]["pressure_bar"]["initial_value"] == 2.0
    with pytest.raises(PlanError) as e:
        show_method(client, "NOPE")
    assert e.value.code == "no_such_method"


def test_list_reads_the_gc_servers_library(cfg, tmp_path):
    device = tmp_path / "gc.yaml"
    device.write_text("base_url: http://gc\nmethod: M\ndata_dir: D\nexperiment_name: E\n"
                      "method_dir: C:/methods\n")
    gcfg = replace(cfg, gc_device_file=device)

    def handler(request):
        assert request.url.path == "/methods"
        assert request.url.params["method_dir"] == "C:/methods"
        return httpx.Response(200, json=[{"name": "M_B"}, {"name": "M_A"}])

    assert list_methods(gcfg, transport=httpx.MockTransport(handler)) == ["M_A", "M_B"]


def test_limits_are_the_gc_servers(cfg, tmp_path):
    device = tmp_path / "gc.yaml"
    device.write_text("base_url: http://gc\nmethod: M\ndata_dir: D\n")
    gcfg = replace(cfg, gc_device_file=device)

    def handler(request):
        assert request.method == "GET" and request.url.path == "/limits"
        return httpx.Response(200, json={"ramp_rate_min": 5.0, "max_runtime": 25.0})

    assert method_limits(gcfg, transport=httpx.MockTransport(handler)) == {
        "ramp_rate_min": 5.0, "max_runtime": 25.0}


def test_list_without_a_gc_device_is_not_configured(cfg):
    with pytest.raises(PlanError) as e:
        list_methods(cfg)
    assert e.value.code == "not_configured"


# ---- through the agent socket -------------------------------------------------------


def test_create_through_the_agent_socket(svc, tmp_path, monkeypatch):
    from starlette.testclient import TestClient

    from lab_agent_gate.client import GatewayClient
    from lab_agent_gate.server import build_app

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    svc.cfg = replace(svc.cfg, scratch_dir=scratch)
    agent = GatewayClient.from_http_client(TestClient(build_app(svc), base_url="http://gateway"))
    (scratch / "m.json").write_text(json.dumps(body()))
    client = replay_client()
    monkeypatch.setattr(methods, "method_client", lambda gcfg: client)

    results = agent.method_create("m.json")
    assert [r["status"] for r in results] == ["created", "created"]
    assert agent.method_show("AG_T120_P20")["parameters"]["oven"]["initial_temp"] == 120


class _UnreadableClient:
    """A GC server that finds the method but cannot parse it (old ChemStation format)."""

    def get_method_parameters(self, name):
        request = httpx.Request("GET", f"http://gc/methods/{name}/parameters")
        response = httpx.Response(500, request=request,
                                  json={"detail": "cannot read method: no RapidControl.MethodXML.xml"})
        response.raise_for_status()


def test_show_names_a_method_the_gc_server_cannot_read(svc):
    with pytest.raises(PlanError) as e:
        show_method(_UnreadableClient(), "LoadTest")
    assert e.value.code == "method_unreadable"
    assert "LoadTest" in e.value.detail and "RapidControl" in e.value.detail


def test_other_gc_server_errors_propagate():
    class Broken:
        def get_method_parameters(self, name):
            request = httpx.Request("GET", "http://gc/methods/X/parameters")
            httpx.Response(503, request=request, text="busy").raise_for_status()

    with pytest.raises(httpx.HTTPStatusError):
        methods.read_parameters(Broken(), "X")


def test_every_target_kind_is_one_the_agent_can_name_and_builds():
    from typing import get_args

    from lab_agent_gate.instrument.plan_configs import TARGET_KINDS, TargetSpec

    assert set(get_args(TargetSpec.model_fields["kind"].annotation)) == set(TARGET_KINDS)
    args = {"oven_isothermal_temp": {"hold_min": None}, "oven_ramp_rate": {"index": 0},
            "oven_ramp_final_temp": {"index": 0}, "valve_event_time": {"index": 0},
            "inlet_pressure_ramp_rate": {"index": 0}, "inlet_pressure_ramp_final": {"index": 0}}
    for kind in TARGET_KINDS:
        TargetSpec(kind=kind, args=args.get(kind, {})).build()
