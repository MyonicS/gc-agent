"""Acceptance tests for GC method editing (ADR-0003, method_formats.md).

The regression fixtures in ``tests/method_files/`` were validated on the real
instrument software: given the working method and the documented parameter
change, our output must be byte-identical to them. A formatting-mangling
implementation fails these tests.
"""

from __future__ import annotations

import re
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from gc_automation.methods import (
    GasSamplingValve,
    GCMethod,
    LimitViolation,
    MethodError,
    OvenProgram,
    ProgramRamp,
    RampedProgram,
    TempRamp,
    ValveEvent,
    load_limits,
    read_oven_program,
    validate_oven,
    write_method,
)
from gc_automation.methods.amx import verify as amx_verify

FIXTURES = Path(__file__).parent / "method_files"
WORKING_AMX = FIXTURES / "TESTMETHOD_working.amx"
EDITED_AMX = FIXTURES / "TESTMETHOD_edited.amx"
WORKING_M = FIXTURES / "old_method_format.M"
EDITED_M = FIXTURES / "old_method_format_edited.M"

# The packaged placeholder limits comfortably admit the fixture programs.
LIMITS = load_limits()

# Instrument-GUI carrier fixture (NEW_GC.md §7): BASE_PRES.M is a clean pressure
# template saved from the method editor; carrier_expected/*.xml are that
# template's MethodXML after one ramp edit made and saved in the GUI (only the
# MethodXML meaningfully differs, so the expected outputs are stored as bare
# XML rather than whole method dirs). Its pressures belong to a different
# instrument method outside the packaged-limits envelope, so the byte-fidelity
# tests below use wide limits (fidelity, not safety). The flow path shares the
# same _replace_ramped code and clean-integer values can't expose the
# non-canonical-float trap, so pressure alone is the byte-regression fixture.
BASE_PRES_M = FIXTURES / "BASE_PRES.M"
CARRIER_EXPECTED = FIXTURES / "carrier_expected"
METHOD_XML = "Agilent/GC78901.RapidControl.MethodXML.xml"
WIDE_LIMITS = replace(
    LIMITS,
    flow_min=0,
    flow_max=1000,
    max_ramps=10,
    ramp_rate_max=1e9,
    hold_time_max=1000,
    oven_temp_max=1000,
    max_runtime=1e9,
    pressure_min=0,
    pressure_max=1000,  # bar
    pressure_ramp_rate_max=1000,  # bar/min
    total_flow_min=0,
    inlet_total_flow_max=[None, None],  # no total-flow check on pressure edits
)


def amx_parts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def dir_files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
    }


# -- 1. round-trip, no-op ------------------------------------------------------


def test_roundtrip_noop_amx(tmp_path: Path) -> None:
    out = tmp_path / "copy.amx"
    write_method(WORKING_AMX, out, read_oven_program(WORKING_AMX), LIMITS)
    assert amx_parts(out) == amx_parts(WORKING_AMX)


def test_roundtrip_noop_m(tmp_path: Path) -> None:
    out = tmp_path / "copy.M"
    write_method(WORKING_M, out, read_oven_program(WORKING_M), LIMITS)
    assert dir_files(out) == dir_files(WORKING_M)


# -- 2./3. regression against instrument-validated fixtures ---------------------


def test_regression_amx(tmp_path: Path) -> None:
    program = read_oven_program(WORKING_AMX)
    program.ramps[0] = replace(program.ramps[0], final_temp=170)
    out = tmp_path / "edited.amx"
    write_method(WORKING_AMX, out, program, LIMITS)
    assert amx_parts(out) == amx_parts(EDITED_AMX)
    amx_verify(out)  # exits non-zero on a bad .chk / layout


def test_regression_m(tmp_path: Path) -> None:
    program = read_oven_program(WORKING_M)
    program.ramps[0] = replace(program.ramps[0], rate=10)
    out = tmp_path / "edited.M"
    write_method(WORKING_M, out, program, LIMITS)
    assert dir_files(out) == dir_files(EDITED_M)


# -- 4. read-back ----------------------------------------------------------------


def test_readback(tmp_path: Path) -> None:
    amx_program = OvenProgram(
        initial_temp=90, initial_hold=2, ramps=[TempRamp(rate=20, final_temp=160, hold_time=1.5)]
    )
    out_amx = tmp_path / "new.amx"
    write_method(WORKING_AMX, out_amx, amx_program, LIMITS)
    assert read_oven_program(out_amx) == amx_program

    m_program = OvenProgram(
        initial_temp=40, initial_hold=0.5, ramps=[TempRamp(rate=12.5, final_temp=145, hold_time=3)]
    )
    out_m = tmp_path / "new.M"
    write_method(WORKING_M, out_m, m_program, LIMITS)
    assert read_oven_program(out_m) == m_program


def test_fixture_programs_read_as_documented() -> None:
    assert read_oven_program(WORKING_AMX) == OvenProgram(
        initial_temp=80, initial_hold=1.4, ramps=[TempRamp(rate=35, final_temp=165, hold_time=0)]
    )
    assert read_oven_program(WORKING_M) == OvenProgram(
        initial_temp=35, initial_hold=1.3, ramps=[TempRamp(rate=15, final_temp=150, hold_time=2.5)]
    )


# -- 5. encoding guard -------------------------------------------------------------


def test_m_output_keeps_utf16_bom(tmp_path: Path) -> None:
    program = read_oven_program(WORKING_M)
    program.ramps[0] = replace(program.ramps[0], rate=10)
    out = tmp_path / "encoded.M"
    write_method(WORKING_M, out, program, LIMITS)
    raw = (out / "Agilent" / "GC78901.RapidControl.MethodXML.xml").read_bytes()
    assert raw[:2] == b"\xff\xfe"
    assert "<GCContextualMethod" in raw.decode("utf-16")


# -- 6. error paths ------------------------------------------------------------------


def test_dst_exists_refused(tmp_path: Path) -> None:
    program = read_oven_program(WORKING_AMX)
    out = tmp_path / "dup.amx"
    write_method(WORKING_AMX, out, program, LIMITS)
    with pytest.raises(MethodError, match="already exists"):
        write_method(WORKING_AMX, out, program, LIMITS)


def test_amx_without_device_settings_part_refused(tmp_path: Path) -> None:
    broken = tmp_path / "broken.amx"
    with zipfile.ZipFile(WORKING_AMX) as src, zipfile.ZipFile(broken, "w") as dst:
        for name in src.namelist():
            if not name.startswith("DeviceMethodSettings/"):
                dst.writestr(name, src.read(name))
    with pytest.raises(MethodError, match="DeviceMethodSettings"):
        GCMethod.load(broken)


def test_no_partial_dst_on_failed_write(tmp_path: Path) -> None:
    too_hot = OvenProgram(
        initial_temp=80, initial_hold=1.4, ramps=[TempRamp(rate=35, final_temp=900, hold_time=0)]
    )
    for src, name in ((WORKING_AMX, "hot.amx"), (WORKING_M, "hot.M")):
        dst = tmp_path / name
        with pytest.raises(LimitViolation):
            write_method(src, dst, too_hot, LIMITS)
        assert not dst.exists()
        assert list(tmp_path.iterdir()) == []  # no temp leftovers either


def test_load_rejects_wrong_paths(tmp_path: Path) -> None:
    with pytest.raises(MethodError):
        GCMethod.load(tmp_path / "missing.amx")
    with pytest.raises(MethodError):
        GCMethod.load(tmp_path / "not_a_method.txt")


def test_dst_must_keep_source_format(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_AMX)
    with pytest.raises(MethodError, match="format"):
        method.save_as(tmp_path / "wrong.M", LIMITS)


# -- limits ------------------------------------------------------------------------


def test_limit_violations_name_every_bound() -> None:
    # Derived from LIMITS, never literals: limits.json is retuned per instrument,
    # and a hardcoded "500" quietly stops violating once a bound widens past it.
    program = OvenProgram(
        initial_temp=LIMITS.oven_temp_max + 100,
        initial_hold=1,
        ramps=[
            TempRamp(
                rate=LIMITS.ramp_rate_max + 10,
                final_temp=LIMITS.oven_temp_max + 50,
                hold_time=0,
            )
        ],
    )
    with pytest.raises(LimitViolation) as exc:
        validate_oven(program, LIMITS)
    text = str(exc.value)
    assert "initial_temp" in text
    assert "ramps[0].rate" in text
    assert "ramps[0].final_temp" in text


def test_limit_boundaries_pass() -> None:
    at_max = OvenProgram(
        initial_temp=LIMITS.oven_temp_min,
        initial_hold=LIMITS.hold_time_min,
        ramps=[
            TempRamp(
                rate=LIMITS.ramp_rate_max,
                final_temp=LIMITS.oven_temp_max,
                hold_time=LIMITS.hold_time_min,
            )
        ],
    )
    validate_oven(at_max, LIMITS)  # must not raise
    just_over = replace(at_max, initial_temp=LIMITS.oven_temp_max + 0.1)
    with pytest.raises(LimitViolation):
        validate_oven(just_over, LIMITS)


def test_runtime_limit() -> None:
    # Every individual value is in bounds; only the total runtime is not.
    crawl = OvenProgram(
        initial_temp=35, initial_hold=10, ramps=[TempRamp(rate=10, final_temp=100, hold_time=10)]
    )
    with pytest.raises(LimitViolation, match="max_runtime"):
        validate_oven(crawl, LIMITS)


def test_ramp_count_limit() -> None:
    ramp = TempRamp(rate=10, final_temp=100, hold_time=0)
    with pytest.raises(LimitViolation, match="ramp count"):
        validate_oven(OvenProgram(initial_temp=50, initial_hold=1, ramps=[]), LIMITS)
    too_many = OvenProgram(initial_temp=50, initial_hold=1, ramps=[ramp] * (LIMITS.max_ramps + 1))
    with pytest.raises(LimitViolation, match="ramp count"):
        validate_oven(too_many, LIMITS)


def test_oven_ramps_must_not_go_down() -> None:
    # The runtime formula assumes heating ramps: a ramp to a lower temperature
    # would count as negative minutes and slip under max_runtime.
    down = OvenProgram(
        initial_temp=100,
        initial_hold=1,
        ramps=[TempRamp(rate=10, final_temp=150, hold_time=0), TempRamp(rate=10, final_temp=120, hold_time=0)],
    )
    with pytest.raises(LimitViolation, match=r"ramps\[1\]\.final_temp=120 is below .* 150"):
        validate_oven(down, LIMITS)
    below_start = OvenProgram(
        initial_temp=100, initial_hold=1, ramps=[TempRamp(rate=10, final_temp=90, hold_time=0)]
    )
    with pytest.raises(LimitViolation, match="must not go down"):
        validate_oven(below_start, LIMITS)
    # A flat ramp (isothermal oven, final == previous) is allowed.
    flat = OvenProgram(
        initial_temp=100, initial_hold=1, ramps=[TempRamp(rate=10, final_temp=100, hold_time=5)]
    )
    validate_oven(flat, LIMITS)


def test_write_method_requires_limits_check(tmp_path: Path) -> None:
    """The gate is inside save_as — an over-limit program never reaches disk."""
    method = GCMethod.load(WORKING_M)
    program = method.oven_program
    program.ramps[0] = replace(program.ramps[0], rate=LIMITS.ramp_rate_max + 1)
    method.set_oven_program(program)
    dst = tmp_path / "blocked.M"
    with pytest.raises(LimitViolation):
        method.save_as(dst, LIMITS)
    assert not dst.exists()


# -- multi-ramp extensibility --------------------------------------------------------


def test_ramp_count_can_grow(tmp_path: Path) -> None:
    program = read_oven_program(WORKING_M)
    program.ramps = [
        TempRamp(rate=15, final_temp=100, hold_time=1),
        TempRamp(rate=10, final_temp=150, hold_time=2),
    ]
    out = tmp_path / "two_ramps.M"
    write_method(WORKING_M, out, program, LIMITS)
    assert read_oven_program(out) == program


# -- carrier: column flow / inlet pressure (no instrument fixtures yet; -------
# -- byte-regression tests follow the GUI validation, NEW_GC.md §7) -------------


def test_column_flow_edit_amx(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_AMX)
    assert method.column_mode(2) == "RAMPED_FLOW"
    program = method.column_flow(2)
    program.ramps[0] = replace(program.ramps[0], final_value=16)
    method.set_column_flow(2, program)
    out = tmp_path / "flow.amx"
    with pytest.raises(LimitViolation, match="needs 496.0 mL/min"):     # its split is 28
        method.save_as(out, LIMITS)
    method.save_as(out, replace(LIMITS, inlet_total_flow_max=[500, None]))
    assert GCMethod.load(out).column_flow(2) == program
    # the oven program is untouched
    assert read_oven_program(out) == read_oven_program(WORKING_AMX)


def test_constant_flow_edit_amx(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_AMX)
    assert method.column_mode(1) == "CONSTANT_FLOW"
    method.set_column_flow(1, RampedProgram(initial_value=4, initial_hold=23))
    out = tmp_path / "constflow.amx"
    method.save_as(out, LIMITS)
    assert GCMethod.load(out).column_flow(1).initial_value == 4


def test_flow_edit_refused_on_pressure_column() -> None:
    method = GCMethod.load(WORKING_AMX)
    assert method.column_mode(3) == "CONSTANT_PRESSURE"
    with pytest.raises(MethodError, match="derived"):
        method.set_column_flow(3, RampedProgram(initial_value=5, initial_hold=0))


def test_constant_flow_refuses_ramps() -> None:
    method = GCMethod.load(WORKING_AMX)
    program = RampedProgram(
        initial_value=4, initial_hold=23, ramps=[ProgramRamp(rate=10, final_value=8, hold_time=0)]
    )
    with pytest.raises(MethodError, match="CONSTANT_FLOW"):
        method.set_column_flow(1, program)


def test_inlet_pressure_edit_m(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    program = method.inlet_pressure(1)
    assert program.initial_value == 1.5  # bar
    program.initial_value = 1.6
    program.ramps[0] = replace(program.ramps[0], final_value=2.6)
    method.set_inlet_pressure(1, program)
    out = tmp_path / "pressure.M"
    method.save_as(out, LIMITS)
    readback = GCMethod.load(out)
    assert readback.inlet_pressure(1) == program
    assert readback.inlet_pressure(2) == method.inlet_pressure(2)  # inlet 2 untouched
    # every file except the method XML is byte-identical to the source
    changed = {
        name
        for name in dir_files(out)
        if dir_files(out)[name] != dir_files(WORKING_M).get(name)
    }
    assert changed == {"Agilent/GC78901.RapidControl.MethodXML.xml"}


def test_flow_limit_violation(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_AMX)
    method.set_column_flow(1, RampedProgram(initial_value=500, initial_hold=23))
    dst = tmp_path / "toofast.amx"
    with pytest.raises(LimitViolation, match="flow initial_value"):
        method.save_as(dst, LIMITS)
    assert not dst.exists()


def test_untouched_derived_programs_not_validated(tmp_path: Path) -> None:
    """The .amx inlet pressures are derived (~0.83 bar) and never edited here;
    even limits that would reject them must not block an unrelated save."""
    tight = replace(LIMITS, pressure_max=0.1)  # bar — well under the derived value
    out = tmp_path / "ok.amx"
    write_method(WORKING_AMX, out, read_oven_program(WORKING_AMX), tight)
    assert out.exists()


# -- run-time valve events ------------------------------------------------------


def test_valve_events_read() -> None:
    events = GCMethod.load(WORKING_M).valve_events
    assert [(e.time, e.position, e.value) for e in events] == [(0.8, 3, 0), (1.5, 3, 1)]


def test_valve_times_edit(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_valve_events([ValveEvent(0.9, 3, 0), ValveEvent(1.6, 3, 1)])
    out = tmp_path / "valves.M"
    method.save_as(out, LIMITS)
    events = GCMethod.load(out).valve_events
    assert [(e.time, e.position, e.value) for e in events] == [(0.9, 3, 0), (1.6, 3, 1)]


def test_valve_values_edit(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    # times unchanged, states flipped
    method.set_valve_events([ValveEvent(0.8, 3, 1), ValveEvent(1.5, 3, 0)])
    out = tmp_path / "valve_states.M"
    method.save_as(out, LIMITS)
    events = GCMethod.load(out).valve_events
    assert [(e.time, e.position, e.value) for e in events] == [(0.8, 3, 1), (1.5, 3, 0)]


def _valve_block(xml: str) -> str:
    """The run-time valve lines of a method XML, from the first to the last."""
    lines = [line for line in xml.split("\r\n") if 'Type="RTE_VALVE"' in line]
    return "\r\n".join(lines)


def test_valve_event_added_like_the_gui(tmp_path: Path) -> None:
    """BASE_PRES.M was saved from the GUI with a third valve-3 event added to
    old_method_format.M's two (and both states flipped). Doing the same edit
    here must write the GUI's valve lines byte for byte, and nothing else."""
    method = GCMethod.load(WORKING_M)
    method.set_valve_events([ValveEvent(0.8, 3, 1), ValveEvent(1.5, 3, 0), ValveEvent(2, 3, 1)])
    out = tmp_path / "added.M"
    method.save_as(out, LIMITS)
    source = (WORKING_M / METHOD_XML).read_bytes().decode("utf-16")
    gui = (BASE_PRES_M / METHOD_XML).read_bytes().decode("utf-16")
    written = (out / METHOD_XML).read_bytes().decode("utf-16")
    assert written == source.replace(_valve_block(source), _valve_block(gui))


def test_valve_events_removed(tmp_path: Path) -> None:
    source = (WORKING_M / METHOD_XML).read_bytes().decode("utf-16")
    lines = source.split("\r\n")

    method = GCMethod.load(WORKING_M)
    method.set_valve_events([ValveEvent(1.5, 3, 1)])
    method.save_as(tmp_path / "one.M", LIMITS)
    written = (tmp_path / "one.M" / METHOD_XML).read_bytes().decode("utf-16")
    assert written == "\r\n".join(line for line in lines if 'RunTime="0.8"' not in line)

    method = GCMethod.load(WORKING_M)
    method.set_valve_events([])
    method.save_as(tmp_path / "none.M", LIMITS)
    written = (tmp_path / "none.M" / METHOD_XML).read_bytes().decode("utf-16")
    assert written == "\r\n".join(line for line in lines if "RTE_VALVE" not in line)
    assert GCMethod.load(tmp_path / "none.M").valve_events == []


def test_valve_events_only_on_the_templates_valves() -> None:
    method = GCMethod.load(WORKING_M)  # switches valve 3 only
    with pytest.raises(MethodError, match=r"valve_events\[1\]\.position=2: .* valve\(s\) \[3\]"):
        method.set_valve_events([ValveEvent(0.8, 3, 1), ValveEvent(1.5, 2, 0)])


def test_valve_events_must_be_in_time_order() -> None:
    method = GCMethod.load(WORKING_M)
    with pytest.raises(MethodError, match=r"valve_events\[1\]\.time=0\.5 .* time order"):
        method.set_valve_events([ValveEvent(0.8, 3, 1), ValveEvent(0.5, 3, 0)])


def test_valve_value_out_of_range() -> None:
    method = GCMethod.load(WORKING_M)
    with pytest.raises(MethodError, match=r"valve_events\[1\]\.value must be 0 or 1, got 2"):
        method.set_valve_events([ValveEvent(0.9, 3, 0), ValveEvent(1.6, 3, 2)])


def test_valve_time_beyond_runtime(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)  # oven runtime ~11.5 min
    # within valve_time_max, after run end
    method.set_valve_events([ValveEvent(0.9, 3, 0), ValveEvent(14, 3, 1)])
    with pytest.raises(LimitViolation, match="never fire"):
        method.save_as(tmp_path / "late.M", LIMITS)


def test_valve_time_out_of_bounds(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_valve_events([ValveEvent(-1, 3, 0), ValveEvent(1.5, 3, 1)])
    with pytest.raises(LimitViolation, match="valve_events"):
        method.save_as(tmp_path / "neg.M", LIMITS)


# -- gas-sampling valve (GSV) LOAD/INJECT cycle --------------------------------


def test_gsv_read() -> None:
    gsv = GCMethod.load(WORKING_M).gas_sampling_valve
    assert gsv == GasSamplingValve(load_time=0.2, inject_time=9)


def test_gsv_edit(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_gas_sampling_valve(load_time=0.3, inject_time=5.5)
    out = tmp_path / "gsv.M"
    method.save_as(out, LIMITS)
    gsv = GCMethod.load(out).gas_sampling_valve
    assert gsv == GasSamplingValve(load_time=0.3, inject_time=5.5)


def test_gsv_untouched_when_not_edited(tmp_path: Path) -> None:
    """Editing something else must not disturb the GSV timing."""
    method = GCMethod.load(WORKING_M)
    method.set_valve_events([ValveEvent(0.9, 3, 0), ValveEvent(1.6, 3, 1)])
    out = tmp_path / "other_edit.M"
    method.save_as(out, LIMITS)
    gsv = GCMethod.load(out).gas_sampling_valve
    assert gsv == GasSamplingValve(load_time=0.2, inject_time=9)


def test_gsv_out_of_bounds(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_gas_sampling_valve(load_time=0.2, inject_time=20)
    with pytest.raises(LimitViolation, match="gas_sampling_valve.inject_time"):
        method.save_as(tmp_path / "toolong.M", LIMITS)


def test_source_never_mutated(tmp_path: Path) -> None:
    before = dir_files(WORKING_M)
    src_copy = tmp_path / "src.M"
    shutil.copytree(WORKING_M, src_copy)
    program = read_oven_program(src_copy)
    program.ramps[0] = replace(program.ramps[0], rate=10)
    write_method(src_copy, tmp_path / "out.M", program, LIMITS)
    assert dir_files(src_copy) == before


# -- instrument-validated carrier ramp regression (NEW_GC.md §7 GUI validation) ------
#
# carrier_expected/*.xml is BASE_PRES's MethodXML after one inlet-pressure ramp
# edit made in the GC method editor GUI. Editing the template through GCMethod
# must reproduce the GUI's MethodXML byte-for-byte. (The GUI also rewrites
# Save-As bookkeeping — DAMETHOD.REG, MethodMetaData — but the instrument reads
# MethodXML; our editor leaves every other file verbatim.) Inlet 2's program is
# 2.3->2.5->2.3 bar (stored as bar x 1e6); the untouched non-canonical
# Rate="100000.00000000002" is the byte trap that plain readback tests miss
# (and, since the editor works in bar, the trap for the unit conversion too).
# val / add / del cover the three _replace_ramped paths (edit, grow, shrink).


def _pres_val(p: RampedProgram) -> None:
    p.ramps[0] = replace(p.ramps[0], final_value=2.4)  # peak 2.5 -> 2.4 bar


def _pres_add(p: RampedProgram) -> None:
    p.ramps.append(ProgramRamp(rate=1.0, final_value=2.4, hold_time=0))  # grow to 3


def _pres_del(p: RampedProgram) -> None:
    del p.ramps[1]  # 2.3->2.5->2.3  =>  2.3->2.5


@pytest.mark.parametrize(
    "expected, edit",
    [
        ("pres_val.xml", _pres_val),
        ("pres_add.xml", _pres_add),
        ("pres_del.xml", _pres_del),
    ],
)
def test_carrier_ramp_regression_m(expected: str, edit, tmp_path: Path) -> None:
    method = GCMethod.load(BASE_PRES_M)
    program = method.inlet_pressure(2)
    edit(program)
    method.set_inlet_pressure(2, program)
    out = tmp_path / "out.M"
    method.save_as(out, WIDE_LIMITS)
    # byte-identical to the instrument GUI's MethodXML ...
    assert (out / METHOD_XML).read_bytes() == (CARRIER_EXPECTED / expected).read_bytes()
    # ... and MethodXML is the only file changed from the template.
    changed = {
        name for name, data in dir_files(out).items() if data != dir_files(BASE_PRES_M).get(name)
    }
    assert changed == {METHOD_XML}


def _method_xml(method_dir: Path) -> str:
    return (method_dir / METHOD_XML).read_bytes().decode("utf-16")


def test_pressures_are_bar_in_the_api_and_bar_x_1e6_in_the_file(tmp_path: Path) -> None:
    method = GCMethod.load(BASE_PRES_M)
    program = method.inlet_pressure(1)
    assert (program.initial_value, program.ramps[0].rate) == (1.5, 1.0)  # bar, bar/min
    program.initial_value = 2.45
    # 1.00009 * 1e6 is 1000089.9999999999 in floating point: the file must get
    # the clean number, and read back the value that was asked for.
    program.ramps[0] = replace(program.ramps[0], rate=0.5, final_value=1.00009)
    method.set_inlet_pressure(1, program)
    out = tmp_path / "bar.M"
    method.save_as(out, WIDE_LIMITS)
    xml = _method_xml(out)
    assert '<Pressure State="ON" InitialHoldTime="2.6" InitialValue="2450000" ' in xml
    assert '<Ramp Rate="500000" Next="1000090" HoldTime="4.5" />' in xml
    assert GCMethod.load(out).inlet_pressure(1) == program


def test_unchanged_pressures_stay_byte_identical(tmp_path: Path) -> None:
    """A program read in bar and written back unchanged leaves the file as it
    was, including the GUI's non-canonical Rate="100000.00000000002", which
    does not survive bar x 1e6 / 1e6 exactly."""
    method = GCMethod.load(BASE_PRES_M)
    for inlet in (1, 2):
        method.set_inlet_pressure(inlet, method.inlet_pressure(inlet))
    out = tmp_path / "same.M"
    method.save_as(out, WIDE_LIMITS)
    assert dir_files(out) == dir_files(BASE_PRES_M)


def test_pressure_limits_compare_bar(tmp_path: Path) -> None:
    over = LIMITS.pressure_max + 1.0  # bar
    method = GCMethod.load(BASE_PRES_M)
    program = method.inlet_pressure(2)
    program.ramps[0] = replace(program.ramps[0], final_value=over)
    method.set_inlet_pressure(2, program)
    expected = (
        rf"{re.escape(str(over))} bar outside "
        rf"\[{re.escape(str(LIMITS.pressure_min))}, {re.escape(str(LIMITS.pressure_max))}\]"
    )
    with pytest.raises(LimitViolation, match=expected):
        method.save_as(tmp_path / "toohigh.M", LIMITS)

    ok = GCMethod.load(BASE_PRES_M)
    at_bound = ok.inlet_pressure(2)
    at_bound.ramps[0] = replace(at_bound.ramps[0], final_value=LIMITS.pressure_max)
    ok.set_inlet_pressure(2, at_bound)
    ok.save_as(tmp_path / "ok.M", LIMITS)


def test_pressure_ramp_rate_limit_is_bar_per_min(tmp_path: Path) -> None:
    method = GCMethod.load(BASE_PRES_M)
    program = method.inlet_pressure(2)
    program.ramps[0] = replace(program.ramps[0], rate=1.5)  # bar/min > 1
    method.set_inlet_pressure(2, program)
    with pytest.raises(LimitViolation, match=r"rate=1\.5 bar/min outside \(0, 1\]"):
        method.save_as(tmp_path / "fast.M", LIMITS)


def test_roundtrip_noop_carrier_m(tmp_path: Path) -> None:
    out = tmp_path / BASE_PRES_M.name
    GCMethod.load(BASE_PRES_M).save_as(out, WIDE_LIMITS)
    assert dir_files(out) == dir_files(BASE_PRES_M)


# -- split ratio (method_formats.md) ------------------------------------------------------
#
# WORKING_M is the reference method: front inlet (VI) split 4, 1.5 -> 2.5 bar,
# oven 35 -> 150 degC, H2. Bounds below come from the packaged limits, so a
# retuned limits.json can move them; the numbers in comments are for 95 mL/min.


def test_column_flow_matches_the_gc() -> None:
    """flows.column_flow reproduces the column flows the GC stored in the
    reference method (front 60 m at 1.5 bar, back 30 m at 2.5 bar, 35 degC)."""
    from gc_automation.methods.flows import column_flow

    method = GCMethod.load(WORKING_M)
    front = column_flow("H2", 60, 0.00032, 1.5, 35)
    back = column_flow("H2", 30, 0.00032, 2.5, 35)
    assert front == pytest.approx(method.column_flow(1).initial_value, rel=0.02)
    assert back == pytest.approx(method.column_flow(2).initial_value, rel=0.02)


def test_split_ratio_edit_changes_only_the_split_ratio(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    assert (method.split_ratio(1), method.split_ratio(2)) == (4, 10)
    method.set_split_ratio(1, 5)  # 6 x 15.2 = 91 mL/min at 2.5 bar, 35 degC
    out = tmp_path / "split.M"
    method.save_as(out, LIMITS)
    original = _method_xml(WORKING_M)
    first = original.index('SplitRatio="4"')
    expected = original[:first] + 'SplitRatio="5"' + original[first + len('SplitRatio="4"') :]
    assert _method_xml(out) == expected
    assert GCMethod.load(out).split_ratio(1) == 5


def test_split_ratio_above_the_inlet_maximum_is_refused(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_split_ratio(1, 6)  # 7 x 15.2 = 106 mL/min
    with pytest.raises(LimitViolation, match=r"split_ratio <= 5\.2"):
        method.save_as(tmp_path / "high.M", LIMITS)
    assert not (tmp_path / "high.M").exists()


def test_split_ratio_outside_its_bounds_is_refused(tmp_path: Path) -> None:
    method = GCMethod.load(WORKING_M)
    method.set_split_ratio(1, LIMITS.split_ratio_min - 1)
    with pytest.raises(LimitViolation, match="split_ratio=.* outside"):
        method.save_as(tmp_path / "low.M", LIMITS)


def test_pressure_edit_is_checked_against_the_split_ratio(tmp_path: Path) -> None:
    """At split 4, a higher pressure asks the VI for more than it delivers."""
    method = GCMethod.load(WORKING_M)
    program = method.inlet_pressure(1)
    program.initial_value = 3.1  # 5 x 21.4 = 107 mL/min at 35 degC
    program.ramps = [replace(r, final_value=min(r.final_value, 3.1)) for r in program.ramps]
    method.set_inlet_pressure(1, program)
    with pytest.raises(LimitViolation, match="inlet_total_flow_max"):
        method.save_as(tmp_path / "pressure.M", LIMITS)


def test_the_maximum_cannot_be_passed_in_two_steps(tmp_path: Path) -> None:
    """R3: a method just under it, then an edit of the flow or the oven alone."""
    # flow-controlled: 50 x 3.9 = 195 of 200 mL/min, then the flow alone to 5
    first = GCMethod.load(LIQUID_M)
    first.set_column_flow(1, RampedProgram(initial_value=3.9, initial_hold=0, ramps=[]))
    first.set_split_ratio(1, 49)
    first.save_as(tmp_path / "step1.M", LIQUID_LIMITS)
    second = GCMethod.load(tmp_path / "step1.M")
    second.set_column_flow(1, RampedProgram(initial_value=5, initial_hold=0, ramps=[]))
    with pytest.raises(LimitViolation, match=r"needs 25\d\.\d mL/min"):
        second.save_as(tmp_path / "step2.M", LIQUID_LIMITS)

    # pressure-controlled: the same pressure gives more flow in a colder oven
    hot = GCMethod.load(WORKING_M)
    program = hot.oven_program
    hot.set_oven_program(replace(program, initial_temp=140))
    hot.set_split_ratio(1, 7)      # 95 mL/min allows 5.2 at 35 degC, more at 140
    hot.save_as(tmp_path / "hot.M", LIMITS)
    cold = GCMethod.load(tmp_path / "hot.M")
    cold.set_oven_program(program)
    with pytest.raises(LimitViolation, match="inlet_total_flow_max is 95"):
        cold.save_as(tmp_path / "cold.M", LIMITS)


def test_an_oven_edit_does_not_change_a_controlled_flow(tmp_path: Path) -> None:
    """A flow-controlled column's flow stays, whatever the oven does: not checked."""
    method = GCMethod.load(LIQUID_M)
    method.set_oven_program(replace(method.oven_program, initial_hold=1))
    method.save_as(tmp_path / "oven.M", replace(LIQUID_LIMITS, inlet_total_flow_max=[1, None]))


def test_a_carrier_without_viscosity_data_is_refused_on_an_oven_edit(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("gc_automation.methods.editor.VISCOSITY", {})
    method = GCMethod.load(WORKING_M)
    method.set_oven_program(replace(method.oven_program, initial_hold=1))
    with pytest.raises(LimitViolation, match="Add the gas to VISCOSITY"):
        method.save_as(tmp_path / "gas.M", LIMITS)
    # an inlet with no maximum is not checked
    method.save_as(tmp_path / "gas.M", replace(LIMITS, inlet_total_flow_max=[None, None]))


def test_split_ratio_on_an_inlet_without_a_maximum_is_refused(tmp_path: Path) -> None:
    assert LIMITS.inlet_total_flow_max[1] is None  # the back inlet is out of scope
    method = GCMethod.load(WORKING_M)
    method.set_split_ratio(2, 8)
    with pytest.raises(LimitViolation, match="no inlet_total_flow_max"):
        method.save_as(tmp_path / "back.M", LIMITS)


def test_split_ratio_of_a_flow_controlled_column_uses_its_flow_program(tmp_path: Path) -> None:
    """The .amx front inlet (VI, split 28) feeds a column ramped to 17 mL/min:
    the GC would be asked for 29 x 17 + 3 (septum purge) = 496 mL/min."""
    method = GCMethod.load(WORKING_AMX)
    assert method.split_ratio(1) == 28
    method.set_split_ratio(1, 10)
    with pytest.raises(LimitViolation, match=r"needs 190\.0 mL/min"):
        method.save_as(tmp_path / "flow.amx", LIMITS)


# -- liquid-injection GC (NEW_GC.md) ----------------------------------------------
#
# LIQUID_ALS.M is the template from the second, liquid-injection GC: autosampler
# injection (INJECTOR.MTH "GC Injector"), front split/splitless inlet at 230 degC
# feeding a CONSTANT_FLOW column (3.74 mL/min H2), back inlet switched off.
# LIQUID_LIMITS is the draft limits file for that GC.

LIQUID_M = FIXTURES / "LIQUID_ALS.M"
LIQUID_LIMITS = load_limits(Path(__file__).parent / "limits" / "liquid_als_gc.json")


def test_liquid_template_roundtrips_byte_identically(tmp_path: Path) -> None:
    out = tmp_path / "same.M"
    GCMethod.load(LIQUID_M).save_as(out, LIQUID_LIMITS)
    assert dir_files(out) == dir_files(LIQUID_M)


def test_liquid_template_is_outside_the_packaged_limits(tmp_path: Path) -> None:
    """Its 40 min oven program must not pass Bran's limits: each GC needs its own file."""
    with pytest.raises(LimitViolation, match="max_runtime"):
        GCMethod.load(LIQUID_M).save_as(tmp_path / "x.M", LIMITS)


def test_injection_source_is_read_from_injector_mth() -> None:
    assert GCMethod.load(LIQUID_M).injection_source == "GC Injector"
    assert GCMethod.load(WORKING_M).injection_source == "GC Valve"
    assert GCMethod.load(WORKING_AMX).injection_source is None


def test_gas_sampling_valve_edit_is_refused_without_valve_injection() -> None:
    method = GCMethod.load(LIQUID_M)
    with pytest.raises(MethodError, match="injects with 'GC Injector'"):
        method.set_gas_sampling_valve(0.1, 0.5)


def test_injection_volume_is_read_in_microlitres() -> None:
    """Sample Volume="10" with a 10 uL syringe: 1 uL. None without the autosampler."""
    assert GCMethod.load(LIQUID_M).injection_volume == 1
    assert GCMethod.load(WORKING_M).injection_volume is None
    assert GCMethod.load(WORKING_AMX).injection_volume is None


# Saved in ChemStation from the liquid GC's template on 2026-11-26 (anonymized
# as LIQUID_ALS.M): the template with 2 uL, and with column 1 in ramped flow
# (one ramp, 5 mL/min/min to 5 mL/min) at 1 uL.
LIQUID_2UL_M = FIXTURES / "LIQUID_2UL.M"
LIQUID_RAMPFLOW_M = FIXTURES / "LIQUID_RAMPFLOW.M"
_HEATER_POWER_RE = re.compile(r'(<(?:Aux)?Heater ConfiguredForGC="true" Power=")[^"]*"')


def _method_xml(method_dir: Path) -> str:
    """The method XML, without the heaters' power readings (live values that
    change with every save in ChemStation)."""
    xml = next((method_dir / "Agilent").glob("*.RapidControl.MethodXML.xml")).read_bytes()
    return _HEATER_POWER_RE.sub(r'\1"', xml.decode("utf-16"))


def test_injection_volume_edit_is_what_chemstation_writes(tmp_path: Path) -> None:
    """The editor's 2 uL method holds the same method XML as the one saved in
    ChemStation: only the first <Sample> line changes, 10 -> 20."""
    method = GCMethod.load(LIQUID_M)
    method.set_injection_volume(2)
    out = tmp_path / "vol.M"
    method.save_as(out, LIQUID_LIMITS)
    assert _method_xml(out) == _method_xml(LIQUID_2UL_M)
    assert GCMethod.load(out).injection_volume == 2
    assert GCMethod.load(LIQUID_2UL_M).injection_volume == 2


def test_injection_volume_is_checked_against_its_range(tmp_path: Path) -> None:
    method = GCMethod.load(LIQUID_M)
    method.set_injection_volume(2.5)
    with pytest.raises(LimitViolation, match=r"injection_volume=2\.5 µL outside \[0\.1, 2\]"):
        method.save_as(tmp_path / "big.M", LIQUID_LIMITS)
    assert not (tmp_path / "big.M").exists()


def test_injection_volume_is_refused_without_a_range(tmp_path: Path) -> None:
    """Refused by default: limits without injection_volume_range (Bran's, the
    packaged ones) never let the volume change."""
    no_range = replace(LIQUID_LIMITS, injection_volume_range=None)
    method = GCMethod.load(LIQUID_M)
    method.set_injection_volume(1.5)
    with pytest.raises(LimitViolation, match="no injection_volume_range"):
        method.save_as(tmp_path / "x.M", no_range)


def test_injection_volume_edit_is_refused_where_it_cannot_apply() -> None:
    with pytest.raises(MethodError, match="injects with 'GC Valve', not the autosampler"):
        GCMethod.load(WORKING_M).set_injection_volume(1)
    with pytest.raises(MethodError, match="not a whole percent of the 10 µL syringe"):
        GCMethod.load(LIQUID_M).set_injection_volume(0.25)


def test_derived_inlet_pressure_cannot_be_edited() -> None:
    """Inlet 1's column is CONSTANT_FLOW and its pressure a constant: derived."""
    method = GCMethod.load(LIQUID_M)
    with pytest.raises(MethodError, match="derives from the column flow; edit column 1"):
        method.set_inlet_pressure(1, method.inlet_pressure(1))
    # Same on the .amx, whose front inlet feeds column 2 (RAMPED_FLOW).
    amx_method = GCMethod.load(WORKING_AMX)
    with pytest.raises(MethodError, match=r"column 2\) is in mode RAMPED_FLOW"):
        amx_method.set_inlet_pressure(1, amx_method.inlet_pressure(1))


def test_ramped_pressure_under_a_flow_mode_column_stays_editable() -> None:
    """The old .M anomaly: column 2 claims CONSTANT_FLOW, but inlet 2's ramped
    pressure is the live setpoint (method_formats.md)."""
    method = GCMethod.load(WORKING_M)
    assert method.column_mode(2) == "CONSTANT_FLOW"
    method.set_inlet_pressure(2, method.inlet_pressure(2))


def test_switched_off_programs_cannot_be_edited() -> None:
    method = GCMethod.load(LIQUID_M)
    with pytest.raises(MethodError, match=r"inlet 2 pressure is switched off \(State=OFF\)"):
        method.set_inlet_pressure(2, method.inlet_pressure(2))
    with pytest.raises(MethodError, match=r"inlet 2 temperature is switched off"):
        method.set_inlet_temperature(2, 200)


def test_liquid_column_flow_edit(tmp_path: Path) -> None:
    method = GCMethod.load(LIQUID_M)
    method.set_column_flow(1, RampedProgram(initial_value=2.5, initial_hold=0, ramps=[]))
    out = tmp_path / "flow.M"
    method.save_as(out, LIQUID_LIMITS)
    assert GCMethod.load(out).column_flow(1).initial_value == 2.5


def test_liquid_ramped_flow_on_a_ramped_flow_template(tmp_path: Path) -> None:
    template = LIQUID_RAMPFLOW_M
    method = GCMethod.load(template)
    assert method.column_mode(1) == "RAMPED_FLOW"
    assert method.column_flow(1).ramps == [ProgramRamp(rate=5, final_value=5, hold_time=0)]
    program = RampedProgram(
        initial_value=2,
        initial_hold=1,
        ramps=[ProgramRamp(rate=1, final_value=3, hold_time=5), ProgramRamp(rate=2, final_value=5, hold_time=0)],
    )
    method.set_column_flow(1, program)
    out = tmp_path / "ramped.M"
    method.save_as(out, LIQUID_LIMITS)
    assert GCMethod.load(out).column_flow(1) == program
    # The new ramp line copies ChemStation's: its layout, and nothing else changes.
    xml = _method_xml(out)
    assert '<Ramp Rate="1" Next="3" HoldTime="5" />\r\n            <Ramp Rate="2" Next="5" HoldTime="0" />' in xml
    assert xml.replace('InitialHoldTime="1" InitialValue="2" ', 'InitialHoldTime="0" InitialValue="3.738319092" ', 1).replace(
        '<Ramp Rate="1" Next="3" HoldTime="5" />\r\n            <Ramp Rate="2" Next="5" HoldTime="0" />',
        '<Ramp Rate="5" Next="5" HoldTime="0" />') == _method_xml(template)

    # The liquid GC's limits: ramps at most 5 mL/min/min, flow at most 5 mL/min.
    fast = GCMethod.load(template)
    fast.set_column_flow(1, RampedProgram(2, 0, [ProgramRamp(rate=10, final_value=5, hold_time=0)]))
    with pytest.raises(LimitViolation, match=r"rate=10"):
        fast.save_as(tmp_path / "fast.M", LIQUID_LIMITS)
    # The split check uses the program's highest flow: 46 x 5 = 230 mL/min.
    split = GCMethod.load(template)
    split.set_column_flow(1, RampedProgram(2, 0, [ProgramRamp(rate=1, final_value=5, hold_time=0)]))
    split.set_split_ratio(1, 45)
    with pytest.raises(LimitViolation, match=r"split_ratio <= 39\.00"):
        split.save_as(tmp_path / "split.M", LIQUID_LIMITS)


def test_liquid_constant_flow_template_refuses_ramps() -> None:
    """Ramps need the ramped-flow template: the editor never changes the mode (ADR-0005)."""
    method = GCMethod.load(LIQUID_M)
    with pytest.raises(MethodError, match="CONSTANT_FLOW mode; the program cannot have ramps"):
        method.set_column_flow(1, RampedProgram(2, 0, [ProgramRamp(rate=1, final_value=3, hold_time=0)]))


def test_liquid_split_ratio_is_checked_against_the_column_flow(tmp_path: Path) -> None:
    method = GCMethod.load(LIQUID_M)
    assert method.split_ratio(1) == 20
    method.set_split_ratio(1, 40)  # 41 x 3.74 = 153 mL/min, under 200
    method.save_as(tmp_path / "split.M", LIQUID_LIMITS)

    high = GCMethod.load(LIQUID_M)
    high.set_column_flow(1, RampedProgram(initial_value=5, initial_hold=0, ramps=[]))
    high.set_split_ratio(1, 45)  # 46 x 5 = 230 mL/min
    with pytest.raises(LimitViolation, match=r"split_ratio <= 39\.00"):
        high.save_as(tmp_path / "high.M", LIQUID_LIMITS)


def test_inlet_temperature_edit_changes_only_that_value(tmp_path: Path) -> None:
    method = GCMethod.load(LIQUID_M)
    assert method.inlet_temperature(1) == 230
    method.set_inlet_temperature(1, 250)
    out = tmp_path / "inlet.M"
    method.save_as(out, LIQUID_LIMITS)
    original = _method_xml(LIQUID_M)
    old = '<Temperature State="ON" InitialHoldTime="0" InitialValue="230" PostRunValue="250" />'
    assert original.count(old) == 1
    assert _method_xml(out) == original.replace(old, old.replace('"230"', '"250"'))
    assert GCMethod.load(out).inlet_temperature(1) == 250


def test_inlet_temperature_outside_the_limits_is_refused(tmp_path: Path) -> None:
    method = GCMethod.load(LIQUID_M)
    method.set_inlet_temperature(1, LIQUID_LIMITS.inlet_temp_max + 10)
    with pytest.raises(LimitViolation, match="inlet 1 temperature=.* outside"):
        method.save_as(tmp_path / "hot.M", LIQUID_LIMITS)
    # The packaged (Bran) limits pin the inlet temperature to 250 degC.
    bran = GCMethod.load(WORKING_M)
    bran.set_inlet_temperature(1, 240)
    with pytest.raises(LimitViolation, match=r"outside \[250, 250\]"):
        bran.save_as(tmp_path / "bran.M", LIMITS)


# -- Bran's own limits file (a copy of setups/bran/limits.json) -----------------
BRAN_LIMITS = load_limits(Path(__file__).parent / "limits" / "bran_gc.json")


def test_bran_reference_method_passes_brans_limits(tmp_path: Path) -> None:
    # Without the molsieve block: the reference method's V3 window is refused
    # until a table is signed (test_molsieve_rule.py).
    out = tmp_path / "same.M"
    GCMethod.load(WORKING_M).save_as(out, replace(BRAN_LIMITS, molsieve=None))
    assert dir_files(out) == dir_files(WORKING_M)

