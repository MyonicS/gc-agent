"""Flat params -> ChemStation edits: MethodSpace over the Replay + HTTP transports.

Offline. The Replay twin registers created methods (template + edits) so the
no-hardware optimization loop can then ``set_method`` them; the HTTP path is
exercised through ``httpx.MockTransport`` for the 409/422 mapping.
"""

from __future__ import annotations

import copy
from pathlib import Path

import httpx
import pytest

from gc_ophyd.gc_client import (
    HTTPGCClient,
    MethodCreateRejected,
    MethodExists,
    ReplayGCClient,
)
from gc_ophyd.method_factory import (
    AuxPressureInitial,
    InletPressureInitial,
    InletPressureRampFinal,
    InletPressureRampRate,
    InletPressureStart,
    MethodParameter,
    MethodSpace,
    MethodVerifyError,
    OvenInitialHold,
    OvenIsothermalTemp,
    OvenRampFinalTemp,
    OvenRampRate,
    OvenStartTemp,
    ValveEventTime,
)

DUMMY_D = Path(__file__).parent.parent / "dummy_data" / "264547.D"
TEMPLATE = "BRAN_TEMPLATE"

TEMPLATE_PARAMS = {
    "oven": {
        "initial_temp": 40.0,
        "ramps": [{"final_temp": 40.0, "rate": 10.0, "hold_time": 2.0}],
    },
    "inlets": [
        {"inlet": 1, "pressure_bar": {
            "initial_value": 2.0,
            "ramps": [{"final_value": 2.0, "rate": 0.0, "hold_time": 0.0}],
        }},
        {"inlet": 2, "pressure_bar": {"initial_value": 1.5, "ramps": []}},
    ],
    "valve_events": [
        {"time": 0.50, "value": 1, "position": "A"},
        {"time": 2.00, "value": 2, "position": "B"},
    ],
}

OVEN_PARAM = MethodParameter("oven_initial_temp_C", (60.0, 150.0), "degC", OvenIsothermalTemp(hold_min=5.0))
PRESSURE_PARAM = MethodParameter("inlet_pressure_bar", (1.5, 3.0), "bar",
                                 InletPressureInitial(inlet=1))


def _replay(**kw):
    return ReplayGCClient(
        DUMMY_D, run_seconds=0.0,
        known_methods={TEMPLATE},
        method_parameters={TEMPLATE: copy.deepcopy(TEMPLATE_PARAMS)},
        **kw,
    )


def _space(client, parameters=(OVEN_PARAM, PRESSURE_PARAM), **kw):
    return MethodSpace(client, TEMPLATE, list(parameters), **kw)


# -- edit encoding -----------------------------------------------------------
def test_oven_and_pressure_edits_land_flat():
    client = _replay()
    space = _space(client)
    space.create_method({"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5},
                        "OPT_x_000")

    readback = client.get_method_parameters("OPT_x_000")
    oven = readback["oven"]
    assert oven["initial_temp"] == 98.0
    assert all(r["final_temp"] == 98.0 for r in oven["ramps"])
    prog = next(i for i in readback["inlets"] if i["inlet"] == 1)["pressure_bar"]
    assert prog["initial_value"] == 2.5
    assert all(r["final_value"] == 2.5 for r in prog["ramps"])


def test_pressure_target_has_no_unit_factor():
    """A `scale` argument made a nominal 2.5 bar write 3.0 bar
    while 2.5 was recorded. Pressures are bar end to end; there is no factor."""
    with pytest.raises(TypeError):
        InletPressureInitial(inlet=1, scale=1.2e6)


def test_untouched_inlet_is_preserved():
    client = _replay()
    _space(client).create_method(
        {"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5}, "OPT_x_001")
    readback = client.get_method_parameters("OPT_x_001")
    inlet2 = next(i for i in readback["inlets"] if i["inlet"] == 2)
    assert inlet2["pressure_bar"]["initial_value"] == 1.5


def test_valve_overlay_sends_only_time_and_value_preserving_order():
    """Designed-now valve target: all template events pass through, position dropped."""
    valve_param = MethodParameter("valve_1_on_min", (0.1, 1.5), "min", ValveEventTime(index=0))
    sent = {}

    def spy_create(body):
        sent.update(body)
        # register so verify can read back
        rb = copy.deepcopy(TEMPLATE_PARAMS)
        rb["valve_events"] = [dict(e) for e in body["valve_events"]]
        return {"parameters": rb}

    client = _replay()
    client.create_method = spy_create  # capture the body
    _space(client, parameters=(valve_param,), verify=False).create_method(
        {"valve_1_on_min": 0.8}, "OPT_valve_000")

    events = sent["valve_events"]
    assert [e["time"] for e in events] == [0.8, 2.00]  # index 0 tuned, order kept
    assert all(set(e) == {"time", "value"} for e in events)  # position dropped
    assert [e["value"] for e in events] == [1, 2]


def test_template_fetched_once_and_cached():
    calls = {"n": 0}
    client = _replay()
    original = client.get_method_parameters

    def counting(name):
        calls["n"] += 1
        return original(name)

    client.get_method_parameters = counting
    space = _space(client)
    space.create_method({"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5}, "OPT_x_010")
    space.create_method({"oven_initial_temp_C": 99.0, "inlet_pressure_bar": 2.6}, "OPT_x_011")
    assert calls["n"] == 1  # template read-back cached across creates


# -- guards ------------------------------------------------------------------
def test_out_of_bounds_fails_before_any_http():
    client = _replay()
    created = []
    client.create_method = lambda body: created.append(body) or {"parameters": {}}
    with pytest.raises(ValueError, match="outside bounds"):
        _space(client).create_method(
            {"oven_initial_temp_C": 300.0, "inlet_pressure_bar": 2.5}, "OPT_bad")
    assert created == []  # never reached the transport


def test_reject_if_maps_to_method_create_rejected():
    client = _replay(reject_if=lambda body: "pressure 2.9 bar > pressure_max 2.8")
    with pytest.raises(MethodCreateRejected) as exc:
        _space(client).create_method(
            {"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.9}, "OPT_rej")
    assert exc.value.violations == ["pressure 2.9 bar > pressure_max 2.8"]


def test_verify_mismatch_raises():
    """A transport that lies about the read-back is caught by verify."""
    client = _replay()

    def wrong_readback(body):
        rb = copy.deepcopy(TEMPLATE_PARAMS)  # unchanged -> does not match request
        return {"parameters": rb}

    client.create_method = wrong_readback
    with pytest.raises(MethodVerifyError, match="oven_temp"):
        _space(client).create_method(
            {"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5}, "OPT_verify")


def test_missing_template_raises():
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={"OTHER"},
                            method_parameters={})
    with pytest.raises(ValueError, match="not found"):
        _space(client).create_method(
            {"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5}, "OPT_z")


# -- HTTPGCClient.create_method mapping (MockTransport) -----------------------
def _http_client(handler, method_dir="C:/methods"):
    return HTTPGCClient(
        "http://gc", method="m", data_dir="d", experiment_name="e",
        method_dir=method_dir, transport=httpx.MockTransport(handler),
    )


def test_http_create_injects_method_dir_and_returns_params():
    seen = {}

    def handler(request):
        import json
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"parameters": {"oven": {"initial_temp": 98.0}}})

    client = _http_client(handler)
    result = client.create_method({"source": TEMPLATE, "new_name": "OPT_a", "oven": {}})
    assert seen["method_dir"] == "C:/methods"  # injected
    assert result["parameters"]["oven"]["initial_temp"] == 98.0


def test_http_create_409_maps_to_method_exists():
    client = _http_client(lambda r: httpx.Response(409, json={"detail": "name taken"}))
    with pytest.raises(MethodExists):
        client.create_method({"source": TEMPLATE, "new_name": "OPT_dup"})


def test_http_create_422_parses_limit_violations():
    detail = {"limit_violations": ["pressure 3.9 bar > pressure_max 3.5"]}
    client = _http_client(lambda r: httpx.Response(422, json={"detail": detail}))
    with pytest.raises(MethodCreateRejected) as exc:
        client.create_method({"source": TEMPLATE, "new_name": "OPT_hi"})
    assert exc.value.violations == ["pressure 3.9 bar > pressure_max 3.5"]


# -- the oven targets -------------------------------------------

RAMPED = copy.deepcopy(TEMPLATE_PARAMS)
RAMPED["oven"] = {"initial_temp": 40.0, "ramps": [
    {"final_temp": 100.0, "rate": 10.0, "hold_time": 1.0},
    {"final_temp": 200.0, "rate": 20.0, "hold_time": 2.0}]}


def _ramped():
    return ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={TEMPLATE},
                          method_parameters={TEMPLATE: copy.deepcopy(RAMPED)})


def _p(name, target, bounds=(0.0, 300.0)):
    return MethodParameter(name, bounds, "", target)


def test_start_temp_keeps_the_ramps():
    client = _ramped()
    _space(client, [_p("t0", OvenStartTemp())]).create_method({"t0": 60.0}, "OPT_s")
    oven = client.get_method_parameters("OPT_s")["oven"]
    assert oven["initial_temp"] == 60.0 and oven["ramps"] == RAMPED["oven"]["ramps"]


def test_ramp_rate_and_final_temp_edit_one_ramp():
    client = _ramped()
    _space(client, [_p("rate1", OvenRampRate(index=1)), _p("t1", OvenRampFinalTemp(index=1)),
                    _p("t0", OvenStartTemp())]).create_method(
        {"rate1": 35.0, "t1": 220.0, "t0": 50.0}, "OPT_r")
    oven = client.get_method_parameters("OPT_r")["oven"]
    assert oven["initial_temp"] == 50.0
    assert oven["ramps"][0] == RAMPED["oven"]["ramps"][0]
    assert oven["ramps"][1] == {"final_temp": 220.0, "rate": 35.0, "hold_time": 2.0}


def test_a_pressure_ramp_and_a_step_program_are_searchable():
    """The families a refinement may need (rwgs-calib's AG_PR7: an oven step
    with a hold, and a rising pressure ramp)."""
    client = _ramped()
    _space(client, [_p("hold0", OvenInitialHold()), _p("p0", InletPressureStart(inlet=1)),
                    _p("p_rate", InletPressureRampRate(index=0, inlet=1)),
                    _p("p1", InletPressureRampFinal(index=0, inlet=1))]).create_method(
        {"hold0": 2.0, "p0": 2.0, "p_rate": 0.13, "p1": 3.15}, "OPT_pr")
    made = client.get_method_parameters("OPT_pr")
    assert made["oven"]["initial_hold"] == 2.0
    assert made["oven"]["ramps"] == RAMPED["oven"]["ramps"]
    program = made["inlets"][0]["pressure_bar"]
    assert program["initial_value"] == 2.0
    assert program["ramps"][0] == {"final_value": 3.15, "rate": 0.13, "hold_time": 0.0}
    assert made["inlets"][1] == RAMPED["inlets"][1]


def test_isothermal_temp_takes_its_hold_explicitly():
    with pytest.raises(TypeError):
        OvenIsothermalTemp()                   # no default hold: write it out, or None
    client = _ramped()
    _space(client, [_p("t", OvenIsothermalTemp(hold_min=None))]).create_method({"t": 90.0}, "OPT_i")
    oven = client.get_method_parameters("OPT_i")["oven"]
    assert [r["final_temp"] for r in oven["ramps"]] == [90.0, 90.0]
    assert oven["ramps"][0]["hold_time"] == 1.0           # the template's, kept


@pytest.mark.parametrize("a, b", [
    (OvenIsothermalTemp(hold_min=None), OvenStartTemp()),
    (OvenIsothermalTemp(hold_min=None), OvenRampFinalTemp(index=1)),
    (OvenRampRate(index=0), OvenRampRate(index=0)),
    (InletPressureInitial(inlet=1), InletPressureInitial(inlet=1)),
    (ValveEventTime(index=1), ValveEventTime(index=1)),
    (InletPressureInitial(inlet=1), InletPressureStart(inlet=1)),
    (InletPressureInitial(inlet=1), InletPressureRampFinal(index=0, inlet=1)),
])
def test_two_targets_writing_one_field_are_refused(a, b):
    with pytest.raises(ValueError, match="both write"):
        _space(_ramped(), [_p("a", a), _p("b", b)])


def test_targets_on_different_fields_combine():
    _space(_ramped(), [_p("a", OvenRampRate(index=0)), _p("b", OvenRampRate(index=1)),
                       _p("c", OvenRampFinalTemp(index=0)), _p("d", OvenStartTemp()),
                       _p("e", InletPressureInitial(inlet=1)), _p("f", InletPressureInitial(inlet=2))])


@pytest.mark.parametrize("target, message", [
    (OvenRampRate(index=2), "oven ramp 2 does not exist"),
    (OvenRampFinalTemp(index=-1), "oven ramp -1 does not exist"),
    (InletPressureInitial(inlet=3), "no inlet 3"),
    (ValveEventTime(index=5), "valve event 5 does not exist"),
    (InletPressureRampRate(index=0, inlet=2), "inlet 2 pressure ramp 0 does not exist"),
    (InletPressureRampFinal(index=0, inlet=3), "no inlet 3"),
])
def test_a_target_the_template_cannot_take_is_refused_before_any_method(target, message):
    client = _ramped()
    space = _space(client, [_p("x", target)])
    with pytest.raises(ValueError, match=message):
        space.check_template()
    with pytest.raises(ValueError, match=message):
        space.create_method({"x": 1.0}, "OPT_no")
    assert client.get_method_parameters("OPT_no") is None


# -- AUX pressure ------------------------------
AUX_TEMPLATE = {
    **copy.deepcopy(TEMPLATE_PARAMS),
    "aux_pressures": [
        {"aux": 1, "pressure_bar": {"initial_value": 1.5, "initial_hold": 0.0, "ramps": []}},
        {"aux": 3, "pressure_bar": {"initial_value": 0.8, "initial_hold": 0.0, "ramps": []}},
    ],
}


def _aux_replay(**kw):
    return ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={TEMPLATE},
                          method_parameters={TEMPLATE: copy.deepcopy(AUX_TEMPLATE)}, **kw)


def test_aux_pressure_sends_only_its_aux_and_lands_flat():
    bodies = []
    client = _aux_replay(reject_if=lambda body: bodies.append(body))
    _space(client, [_p("aux3", AuxPressureInitial(aux=3))]).create_method({"aux3": 1.2}, "OPT_aux")
    assert [a["aux"] for a in bodies[0]["aux_pressures"]] == [3]
    assert "inlet_pressures" not in bodies[0] and "oven" not in bodies[0]
    aux = {a["aux"]: a["pressure_bar"] for a in client.get_method_parameters("OPT_aux")["aux_pressures"]}
    assert aux[3]["initial_value"] == 1.2
    assert aux[1]["initial_value"] == 1.5


def test_aux_pressure_sets_every_ramp_final_too():
    template = copy.deepcopy(AUX_TEMPLATE)
    template["aux_pressures"][1]["pressure_bar"]["ramps"] = [
        {"rate": 0.5, "final_value": 1.0, "hold_time": 2.0}]
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={TEMPLATE},
                            method_parameters={TEMPLATE: template})
    _space(client, [_p("aux3", AuxPressureInitial(aux=3))]).create_method({"aux3": 1.1}, "OPT_r")
    prog = client.get_method_parameters("OPT_r")["aux_pressures"][1]["pressure_bar"]
    assert prog["initial_value"] == 1.1 and prog["ramps"][0]["final_value"] == 1.1


def test_aux_pressure_overlaps_and_combinations():
    with pytest.raises(ValueError, match="both write"):
        _space(_aux_replay(), [_p("a", AuxPressureInitial(aux=3)), _p("b", AuxPressureInitial(aux=3))])
    _space(_aux_replay(), [_p("a", AuxPressureInitial(aux=3)), _p("b", InletPressureInitial(inlet=1)),
                           _p("c", AuxPressureInitial(aux=1))])


@pytest.mark.parametrize("params, message", [
    (AUX_TEMPLATE, "no AUX 2"),
    (TEMPLATE_PARAMS, "no AUX 3"),
])
def test_an_aux_the_template_lacks_is_refused(params, message):
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={TEMPLATE},
                            method_parameters={TEMPLATE: copy.deepcopy(params)})
    aux = 2 if params is AUX_TEMPLATE else 3
    with pytest.raises(ValueError, match=message):
        _space(client, [_p("x", AuxPressureInitial(aux=aux))]).check_template()
