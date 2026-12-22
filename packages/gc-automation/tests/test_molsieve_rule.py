"""The molsieve window rule (ADR-0014, docs/agentic_GC_molsieve.md §5).

On Bran, valve 3 OFF sends Plot-Q's outflow onto the molsieve, and CO2 must
never get there. A method may switch V3 OFF only inside the signed CO2-front
table in the limits file's ``molsieve`` block. Refusal by default.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gc_automation import ChemStationBridge, GCController
from gc_automation.methods import (
    CO2Front,
    GasSamplingValve,
    GCMethod,
    LimitViolation,
    MolsieveRule,
    OvenProgram,
    ProgramRamp,
    RampedProgram,
    TempRamp,
    ValveEvent,
    load_limits,
    validate_molsieve_window,
)
from gc_automation.server import create_app

FIXTURES = Path(__file__).parent / "method_files"
REFERENCE_M = FIXTURES / "old_method_format.M"  # V3 OFF at 0.8, ON at 1.5
BRAN_FILE = Path(__file__).parent / "limits" / "bran_gc.json"
BRAN_LIMITS = load_limits(BRAN_FILE)
# Bran's limits before any CO2-front row is signed. The operator keeps signing
# rows into the real file, so a test that needs a known table builds it from
# this, never from the file's current rows.
BRAN_UNSIGNED = replace(BRAN_LIMITS, molsieve=replace(BRAN_LIMITS.molsieve, co2_front=()))

# The plan's illustrative table (§5).
RULE = MolsieveRule(
    valve=3,
    inlet=1,
    split_ratio=3.0,
    margin_min=0.15,
    window_flow_gain=0.2,
    co2_front=(
        CO2Front(oven_c=35, inlet_bar=1.6, front_min=2.40),
        CO2Front(oven_c=35, inlet_bar=2.2, front_min=1.85),
        CO2Front(oven_c=50, inlet_bar=1.6, front_min=1.70),
    ),
)


def window(t_open: float, t_close: float) -> list[ValveEvent]:
    return [ValveEvent(time=t_open, position=3, value=0), ValveEvent(time=t_close, position=3, value=1)]


def check(
    events: list[ValveEvent],
    rule: MolsieveRule = RULE,
    initial_state: str = "ON",
    oven: OvenProgram = OvenProgram(35, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)]),
    pressure: RampedProgram = RampedProgram(1.6, 0, []),
    split_ratio: float | None = 3.0,
    gsv: GasSamplingValve = GasSamplingValve(load_time=0.2, inject_time=9),
) -> None:
    validate_molsieve_window(rule, initial_state, events, oven, pressure, split_ratio, gsv)


def refused(match: str, events: list[ValveEvent], **kwargs: object) -> None:
    with pytest.raises(LimitViolation, match=match):
        check(events, **kwargs)


# -- V3's starting state and the table -------------------------------------------


def test_v3_only_on_is_allowed_even_with_an_empty_table() -> None:
    empty = replace(RULE, co2_front=())
    check([], rule=empty)
    check([ValveEvent(0.0, 3, 1), ValveEvent(0.8, 3, 1)], rule=empty)
    # other valves are not this rule's business
    check([ValveEvent(0.5, 2, 0)], rule=empty)


@pytest.mark.parametrize("state", ["OFF", "UNKNOWN"])
def test_v3_must_start_on(state: str) -> None:
    refused(rf"valve 3 InitialState={state}", [], initial_state=state)


def test_an_empty_table_refuses_any_window() -> None:
    refused("no signed CO2-front table", window(0.5, 1.0), rule=replace(RULE, co2_front=()))


# -- the window's shape ----------------------------------------------------------


def test_two_windows_are_refused() -> None:
    refused("more than one", window(0.5, 0.8) + window(1.0, 1.2))


def test_a_window_that_never_closes_is_refused() -> None:
    refused("never switches back ON", [ValveEvent(0.5, 3, 0)])


def test_v3_events_out_of_time_order_are_refused() -> None:
    refused("time order", [ValveEvent(0.5, 3, 0), ValveEvent(1.0, 3, 1), ValveEvent(0.9, 3, 1)])


def test_redundant_on_events_around_the_window_are_allowed() -> None:
    check([ValveEvent(0.0, 3, 1)] + window(0.5, 1.5) + [ValveEvent(5.0, 3, 1)])


# -- what must hold until the window closes ----------------------------------------


def test_oven_must_hold_its_initial_temperature_until_t_close() -> None:
    oven = OvenProgram(35, 1.0, [TempRamp(rate=20, final_temp=200, hold_time=1)])
    refused(r"oven initial_hold=1.0 .* t_close=1.5", window(0.5, 1.5), oven=oven)


def test_inlet_pressure_must_hold_until_t_close() -> None:
    ramped = RampedProgram(1.6, 1.0, [ProgramRamp(rate=0.5, final_value=2.5, hold_time=0)])
    refused(r"inlet 1 pressure initial_hold=1.0 .* t_close=1.5", window(0.5, 1.5), pressure=ramped)
    # a constant pressure is held for the whole run
    check(window(0.5, 1.5), pressure=RampedProgram(1.6, 0, []))


def test_the_signed_split_ratio_only() -> None:
    refused(r"inlet 1 split_ratio=4.0 .* signed 3.0", window(0.5, 1.5), split_ratio=4.0)
    refused("not in split mode", window(0.5, 1.5), split_ratio=None)


def test_inject_time_at_least_t_close() -> None:
    gsv = GasSamplingValve(load_time=0.2, inject_time=1.0)
    refused(r"inject_time=1.0 .* t_close=1.5", window(0.5, 1.5), gsv=gsv)


def test_a_zero_inject_blank_needs_the_signed_exemption() -> None:
    blank = GasSamplingValve(load_time=0.2, inject_time=0)
    refused(r"inject_time=0 .* t_close=1.5", window(0.5, 1.5), gsv=blank)
    exempt = replace(RULE, zero_inject_blank=True)
    check(window(0.5, 1.5), rule=exempt, gsv=blank)
    # Only exactly 0: a short injection still switches V1 in the window.
    short = GasSamplingValve(load_time=0.2, inject_time=0.01)
    refused(r"inject_time=0.01 .* t_close=1.5", window(0.5, 1.5), rule=exempt, gsv=short)
    # The other window checks still apply to a blank.
    refused(r"split_ratio=4.0", window(0.5, 1.5), rule=exempt, gsv=blank, split_ratio=4.0)


# -- the bound ---------------------------------------------------------------------


def test_the_largest_bound_over_the_dominating_points() -> None:
    # (35, 1.6) is dominated by all three points; 2.40 is the largest bound:
    # 2.40 - 0.15 - 0.2 x 1.0 = 2.05. (50, 1.6) alone would give 1.35.
    check(window(0.5, 1.5))


def test_exactly_at_the_bound_is_allowed_one_step_late_is_refused() -> None:
    # 2.40 - 0.15 - 0.2 x (2.0 - 0.75) = 2.0, exactly.
    check(window(0.75, 2.0))
    refused(r"t_close=2.01 .* at most 1.998", window(0.75, 2.01))


def test_between_grid_points_the_bound_comes_from_the_point_above() -> None:
    oven = OvenProgram(40, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)])
    # Only (50, 1.6) is at least as hot: 1.70 - 0.15 - 0.2 x 0.7 = 1.41.
    check(window(0.5, 1.2), oven=oven)
    refused(r"oven_c=50, inlet_bar=1.6, front_min=1.7", window(0.5, 1.45), oven=oven)
    # Between the pressures: only (35, 2.2) is at least as high.
    refused(r"inlet_bar=2.2, front_min=1.85", window(0.5, 1.6), pressure=RampedProgram(1.9, 0, []))


def test_above_the_grid_is_refused() -> None:
    hot = OvenProgram(55, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)])
    refused(r"no signed point at least as hot and as high .*55.*1.6", window(0.5, 1.0), oven=hot)
    refused("no signed point", window(0.5, 1.0), pressure=RampedProgram(2.5, 0, []))


def test_a_long_window_that_only_the_flow_gain_makes_late() -> None:
    # Without the gain: 2.40 - 0.15 = 2.25 >= 2.0. With it: 2.25 - 0.2 x 1.8 = 1.89.
    check(window(0.2, 2.0), rule=replace(RULE, window_flow_gain=0.0))
    refused(r"t_close=2.0 .* at most 1.89", window(0.2, 2.0))


def test_exact_only_needs_a_signed_point_at_t0_and_p0() -> None:
    exact = replace(RULE, exact_only=True)
    check(window(0.5, 1.5), rule=exact)
    oven = OvenProgram(40, 3, [TempRamp(rate=20, final_temp=200, hold_time=1)])
    refused(r"no signed point at exactly", window(0.5, 1.2), rule=exact, oven=oven)


# -- the limits file -----------------------------------------------------------------


def test_no_block_no_rule() -> None:
    assert load_limits().molsieve is None


def write_with_block(tmp_path: Path, block: dict) -> Path:
    data = json.loads(BRAN_FILE.read_text())
    data["molsieve"] = block
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(data))
    return path


def test_the_block_loads_points_and_ignores_comments(tmp_path: Path) -> None:
    block = {**asdict(RULE), "_comment": "signed 2026-10-21", "exact_only": True}
    limits = load_limits(write_with_block(tmp_path, block))
    assert limits.molsieve == replace(RULE, exact_only=True)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"margin": 0.15}, "unknown keys"),
        ({"split_ratio": None}, "missing keys"),
        ({"co2_front": [{"oven_c": 35, "inlet_bar": 1.6}]}, "missing keys"),
        ({"co2_front": [{"oven_c": 35, "inlet_bar": 1.6, "front_min": 2.4, "n": 3}]}, "unknown keys"),
    ],
)
def test_a_bad_block_is_refused(tmp_path: Path, change: dict, message: str) -> None:
    block = {**asdict(RULE), **change}
    block = {k: v for k, v in block.items() if v is not None}
    with pytest.raises(ValueError, match=message):
        load_limits(write_with_block(tmp_path, block))


# -- save_as: the whole method, at every save -------------------------------------------


def test_brans_limits_unsigned_refuse_the_reference_methods_window(tmp_path: Path) -> None:
    with pytest.raises(LimitViolation, match="no signed CO2-front table"):
        GCMethod.load(REFERENCE_M).save_as(tmp_path / "same.M", BRAN_UNSIGNED)
    assert not (tmp_path / "same.M").exists()
    # the same method with V3 ON throughout saves
    bypass = GCMethod.load(REFERENCE_M)
    bypass.set_valve_events([ValveEvent(0.8, 3, 1), ValveEvent(1.5, 3, 1)])
    bypass.save_as(tmp_path / "bypass.M", BRAN_UNSIGNED)


def test_an_oven_edit_alone_is_checked_against_the_templates_window(tmp_path: Path) -> None:
    # The reference method: V3 OFF 0.8-1.5, oven 35 degC held 1.3 min, inlet 1
    # at 1.5 bar held 2.6 min, split 4, inject_time 9.
    rule = replace(
        RULE, split_ratio=4.0, co2_front=(CO2Front(oven_c=35, inlet_bar=1.5, front_min=3.0),)
    )
    limits = replace(BRAN_LIMITS, molsieve=rule)
    with pytest.raises(LimitViolation, match=r"oven initial_hold=1.3"):
        GCMethod.load(REFERENCE_M).save_as(tmp_path / "same.M", limits)
    held = GCMethod.load(REFERENCE_M)
    program = held.oven_program
    held.set_oven_program(replace(program, initial_hold=2.0))
    held.save_as(tmp_path / "held.M", limits)


# -- the server ---------------------------------------------------------------------------


def make_bran_client(tmp_path: Path, limits=BRAN_UNSIGNED) -> TestClient:
    library = tmp_path / "methods"
    library.mkdir()
    shutil.copytree(REFERENCE_M, library / "REF.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits=limits, method_dir=str(library))
    return TestClient(app)


def test_get_limits_shows_the_block(tmp_path: Path) -> None:
    # The real file, with whatever rows are signed in it today.
    resp = make_bran_client(tmp_path, limits=BRAN_LIMITS).get("/limits")
    assert resp.status_code == 200
    in_file = json.loads(BRAN_FILE.read_text())["molsieve"]
    expected = {k: v for k, v in in_file.items() if not k.startswith("_")}
    assert resp.json()["molsieve"] == {"exact_only": False, "zero_inject_blank": False, **expected}


def test_post_methods_refuses_a_v3_off_event(tmp_path: Path) -> None:
    client = make_bran_client(tmp_path)
    off = {"source": "REF", "new_name": "WIN", "valve_events": [{"time": 0.8, "value": 0}, {"time": 1.5, "value": 1}]}
    resp = client.post("/methods", json=off)
    assert resp.status_code == 422
    assert any("no signed CO2-front table" in v for v in resp.json()["detail"]["limit_violations"])
    on = {"source": "REF", "new_name": "BYPASS", "valve_events": [{"time": 0.8, "value": 1}, {"time": 1.5, "value": 1}]}
    assert client.post("/methods", json=on).status_code == 200


# -- signing without a restart ------------------------------------------------------------

# The reference method's window, with the oven held until it closes.
HELD_WINDOW = {
    "source": "REF",
    "oven": {"initial_temp": 35, "initial_hold": 2.0,
             "ramps": [{"rate": 15, "final_temp": 150, "hold_time": 2.5}]},
    "valve_events": [{"time": 0.8, "value": 0}, {"time": 1.5, "value": 1}],
}
SIGNED_ROW = {"oven_c": 35, "inlet_bar": 1.5, "front_min": 3.0}


def make_file_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    """A server that reads Bran's limits from a file of its own (empty table,
    split 4 to match the reference method)."""
    data = json.loads(BRAN_FILE.read_text())
    data["molsieve"]["co2_front"] = []
    data["molsieve"]["split_ratio"] = 4.0
    limits_file = tmp_path / "limits.json"
    limits_file.write_text(json.dumps(data))
    library = tmp_path / "methods"
    library.mkdir()
    shutil.copytree(REFERENCE_M, library / "REF.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits_file=limits_file, method_dir=str(library))
    return TestClient(app), limits_file, library


def sign(limits_file: Path, row: dict) -> None:
    data = json.loads(limits_file.read_text())
    data["molsieve"]["co2_front"].append(row)
    limits_file.write_text(json.dumps(data))


def test_a_signed_row_takes_effect_without_a_restart(tmp_path: Path) -> None:
    client, limits_file, _ = make_file_client(tmp_path)
    assert client.post("/methods", json={**HELD_WINDOW, "new_name": "W1"}).status_code == 422

    sign(limits_file, SIGNED_ROW)

    assert client.get("/limits").json()["molsieve"]["co2_front"] == [SIGNED_ROW]
    resp = client.post("/methods", json={**HELD_WINDOW, "new_name": "W2"})
    assert resp.status_code == 200, resp.text


def test_a_removed_row_is_refused_again_without_a_restart(tmp_path: Path) -> None:
    client, limits_file, _ = make_file_client(tmp_path)
    sign(limits_file, SIGNED_ROW)
    assert client.post("/methods", json={**HELD_WINDOW, "new_name": "W1"}).status_code == 200

    data = json.loads(limits_file.read_text())
    data["molsieve"]["co2_front"] = []
    limits_file.write_text(json.dumps(data))

    assert client.post("/methods", json={**HELD_WINDOW, "new_name": "W2"}).status_code == 422


@pytest.mark.parametrize(
    "break_it",
    [
        lambda f: f.write_text("{ not json"),
        lambda f: f.write_text(json.dumps({"oven_temp_max": 230})),
        lambda f: f.unlink(),
    ],
    ids=["not json", "missing keys", "file gone"],
)
def test_a_limits_file_that_does_not_load_refuses_everything(tmp_path: Path, break_it) -> None:
    client, limits_file, library = make_file_client(tmp_path)
    sign(limits_file, SIGNED_ROW)
    break_it(limits_file)

    bypass = {"source": "REF", "new_name": "BYPASS",
              "valve_events": [{"time": 0.8, "value": 1}, {"time": 1.5, "value": 1}]}
    resp = client.post("/methods", json=bypass)
    assert resp.status_code == 503
    assert "limits file" in resp.json()["detail"]
    assert not (library / "BYPASS.M").exists()
    assert client.get("/limits").status_code == 503


def test_a_bad_limits_file_still_stops_the_server_at_start(tmp_path: Path) -> None:
    limits_file = tmp_path / "limits.json"
    limits_file.write_text("{ not json")
    bridge = ChemStationBridge(tmp_path, poll_interval=0.001, receive_attempts=1)
    with pytest.raises(ValueError):
        create_app(GCController(bridge), limits_file=limits_file, method_dir=str(tmp_path))
