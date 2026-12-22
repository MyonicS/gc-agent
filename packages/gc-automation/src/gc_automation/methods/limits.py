"""Hard safety limits for generated GC methods.

Limits come from a JSON config file, read again at every ``POST /methods`` and
``GET /limits``, and are enforced inside :meth:`gc_automation.methods.editor.GCMethod.save_as` — every
write path goes through them, HTTP or not, and no API call can loosen them.
Changing a limit is a deliberate edit of that file.

The packaged ``limits.json`` defaults are pinned to the envelope of values
used by the current, instrument-validated methods — by default a generated
method cannot move outside already-proven territory. Widening a bound is a
deliberate per-instrument decision: copy the file, edit it, and point
``GC_LIMITS_FILE`` at it.

An optional ``molsieve`` block holds Bran's signed CO2-front table: a method
may switch the molsieve valve OFF only inside it (ADR-0014). Without the
block, nothing changes.
"""

from __future__ import annotations

import json
from dataclasses import MISSING, dataclass, fields
from importlib import resources
from pathlib import Path
from typing import Optional, Union

from .model import GasSamplingValve, OvenProgram, RampedProgram, ValveEvent


class LimitViolation(ValueError):
    """A requested method violates the configured hard limits."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__("; ".join(violations))


@dataclass(frozen=True)
class CO2Front:
    """One signed point of the CO2-front table: in bypass mode, with the oven
    at ``oven_c`` (degC) and the inlet at ``inlet_bar`` (bar), both held, CO2
    began to leave Plot-Q at ``front_min`` minutes, the earliest over the
    replicates."""

    oven_c: float
    inlet_bar: float
    front_min: float


@dataclass(frozen=True)
class MolsieveRule:
    """The molsieve window rule (ADR-0014).

    ``valve`` OFF puts the molsieve in Plot-Q's path; ``inlet`` drives Plot-Q.
    The operator signs ``co2_front`` together with the split ratio, the
    margin and the window's flow gain (min of shift per min of window). An
    empty table allows ``valve`` only ON. ``exact_only``: the front was not
    monotone, so a method's initial oven temperature and inlet pressure must
    match a signed point. ``zero_inject_blank``: an ``inject_time`` of exactly
    0 (a blank: V1 never injects) is exempt from "``inject_time`` at least
    ``t_close``"; signed only where V1 is known to stay in LOAD at 0 (the
    simulator, 2026-11-02).
    """

    valve: int
    inlet: int
    split_ratio: float
    margin_min: float
    window_flow_gain: float
    co2_front: tuple[CO2Front, ...]
    exact_only: bool = False
    zero_inject_blank: bool = False


@dataclass(frozen=True)
class MethodLimits:
    """Hard bounds a generated method's editable programs must satisfy.

    ``hold_time_min``/``hold_time_max`` apply to every initial hold and ramp
    hold (oven, flow, and pressure programs alike). ``max_runtime`` bounds the
    oven program's total runtime in minutes; ``max_ramps`` bounds the ramp
    count of any program. Flows in mL/min; pressures in bar and pressure
    ramp rates in bar/min, the same units as the programs.

    ``inlet_total_flow_max`` has one entry per inlet (inlet 1 first): the
    most total flow that inlet may be asked for. ``None`` means its limits are
    unknown, so its split ratio cannot be changed.

    ``inlet_temp_min``/``inlet_temp_max`` (degC) bound an edited inlet
    temperature, on any inlet.

    ``aux_pressure_range`` has one entry per AUX pressure channel (AUX 1
    first): the ``[min, max]`` bar an edited program may use, or None (also
    for a channel past the end of the list) when that AUX cannot be edited.
    ``aux_pressure_ramp_rate_max`` (bar/min) caps its ramps.

    ``injection_volume_range`` is the ``[min, max]`` µL an edited
    autosampler injection volume may take; None (the default, and on every GC
    without an autosampler) means the volume cannot be edited.

    ``molsieve`` is the optional window rule; None on every GC without a
    molsieve valve.
    """

    oven_temp_min: float
    oven_temp_max: float
    ramp_rate_min: float
    ramp_rate_max: float
    hold_time_min: float
    hold_time_max: float
    max_runtime: float
    max_ramps: int
    flow_min: float
    flow_max: float
    flow_ramp_rate_max: float
    pressure_min: float
    pressure_max: float
    pressure_ramp_rate_max: float
    valve_time_min: float
    valve_time_max: float
    gsv_time_min: float
    gsv_time_max: float
    split_ratio_min: float
    split_ratio_max: float
    total_flow_min: float
    inlet_total_flow_max: list[Optional[float]]
    inlet_temp_min: float
    inlet_temp_max: float
    aux_pressure_range: list[Optional[list[float]]]
    aux_pressure_ramp_rate_max: float
    injection_volume_range: Optional[list[float]] = None
    molsieve: Optional[MolsieveRule] = None


def _check_keys(data: dict, cls: type, source: str) -> dict:
    """``data`` without its ``_`` keys (JSON has no comments), refused when a
    field of ``cls`` without a default is missing or a key is unknown."""
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    required = {f.name for f in fields(cls) if f.default is MISSING}
    missing = required - data.keys()
    unknown = data.keys() - {f.name for f in fields(cls)}
    if missing or unknown:
        raise ValueError(
            f"bad limits file {source}: "
            + (f"missing keys {sorted(missing)} " if missing else "")
            + (f"unknown keys {sorted(unknown)}" if unknown else "")
        )
    return data


def _load_molsieve(block: dict, source: str) -> MolsieveRule:
    where = f"{source}, molsieve block"
    block = _check_keys(block, MolsieveRule, where)
    points = tuple(
        CO2Front(**_check_keys(point, CO2Front, f"{where}, co2_front[{i}]"))
        for i, point in enumerate(block["co2_front"])
    )
    return MolsieveRule(**{**block, "co2_front": points})


def load_limits(path: Optional[Union[str, Path]] = None) -> MethodLimits:
    """Load limits from a JSON file, or the packaged placeholder defaults.

    Keys starting with ``_`` are ignored (JSON has no comments). Missing or
    unknown keys are an error — a typo must not silently relax a bound.
    """
    if path is None:
        text = (
            resources.files("gc_automation.methods").joinpath("limits.json").read_text()
        )
        source = "packaged limits.json"
    else:
        text = Path(path).read_text()
        source = str(path)
    data = _check_keys(json.loads(text), MethodLimits, source)
    if data.get("molsieve") is not None:
        data["molsieve"] = _load_molsieve(data["molsieve"], source)
    return MethodLimits(**data)


def validate_oven(program: OvenProgram, limits: MethodLimits) -> None:
    """Check an oven program against the limits.

    Besides the configured bounds, oven ramps must never go down (a ramp's
    final temperature below the previous one): the runtime formula assumes
    heating ramps and would count a cooling ramp as negative minutes. A flat
    ramp (isothermal oven) is fine.

    :raises LimitViolation: naming every violated bound.
    """
    v: list[str] = []

    def check(name: str, value: float, lo: float, hi: float) -> None:
        if not lo <= value <= hi:
            v.append(f"{name}={value} outside [{lo}, {hi}]")

    check("initial_temp", program.initial_temp, limits.oven_temp_min, limits.oven_temp_max)
    check("initial_hold", program.initial_hold, limits.hold_time_min, limits.hold_time_max)
    if not 1 <= len(program.ramps) <= limits.max_ramps:
        v.append(f"ramp count {len(program.ramps)} outside [1, {limits.max_ramps}]")
    previous = program.initial_temp
    for i, ramp in enumerate(program.ramps):
        check(f"ramps[{i}].rate", ramp.rate, limits.ramp_rate_min, limits.ramp_rate_max)
        check(
            f"ramps[{i}].final_temp", ramp.final_temp, limits.oven_temp_min, limits.oven_temp_max
        )
        check(f"ramps[{i}].hold_time", ramp.hold_time, limits.hold_time_min, limits.hold_time_max)
        if ramp.final_temp < previous:
            v.append(
                f"ramps[{i}].final_temp={ramp.final_temp} is below the previous temperature "
                f"{previous}: oven ramps must not go down"
            )
        previous = ramp.final_temp
    # Runtime needs valid rates to be computable; per-ramp checks above already
    # flagged any bad rate (ramp_rate_min > 0 in any sane config).
    if not v and all(r.rate > 0 for r in program.ramps):
        runtime = program.runtime_minutes()
        if runtime > limits.max_runtime:
            v.append(f"runtime {runtime} min exceeds max_runtime {limits.max_runtime}")
    if v:
        raise LimitViolation(v)


def validate_program(program: RampedProgram, kind: str, limits: MethodLimits) -> None:
    """Check a flow or pressure program against the limits.

    :param kind: ``"flow"`` or ``"pressure"`` — selects the bounds.
    :raises LimitViolation: naming every violated bound, in its unit
        (flows mL/min, pressures bar).
    """
    if kind == "flow":
        lo, hi, rate_max = limits.flow_min, limits.flow_max, limits.flow_ramp_rate_max
        unit = "mL/min"
    elif kind == "pressure":
        lo, hi, rate_max = limits.pressure_min, limits.pressure_max, limits.pressure_ramp_rate_max
        unit = "bar"
    else:
        raise ValueError(f"unknown program kind {kind!r}")
    v = _program_violations(program, kind, lo, hi, rate_max, unit, limits)
    if v:
        raise LimitViolation(v)


def validate_aux_pressure(aux: int, program: RampedProgram, limits: MethodLimits) -> None:
    """Check an edited AUX pressure program (bar, ramps bar/min) against its
    channel's range: an AUX without one cannot be edited.

    :raises LimitViolation: naming every violated bound.
    """
    ranges = limits.aux_pressure_range
    allowed = ranges[aux - 1] if aux <= len(ranges) else None
    if allowed is None:
        raise LimitViolation(
            [f"AUX {aux} pressure cannot be edited: aux_pressure_range has no range for it"]
        )
    lo, hi = allowed
    v = _program_violations(
        program, f"AUX {aux} pressure", lo, hi, limits.aux_pressure_ramp_rate_max, "bar", limits
    )
    if v:
        raise LimitViolation(v)


def _program_violations(
    program: RampedProgram,
    label: str,
    lo: float,
    hi: float,
    rate_max: float,
    unit: str,
    limits: MethodLimits,
) -> list[str]:
    """Every bound a flow or pressure program violates; ``label`` starts each message."""
    v: list[str] = []

    def check(name: str, value: float, low: float, high: float, suffix: str = "") -> None:
        if not low <= value <= high:
            v.append(f"{label} {name}={value}{suffix} outside [{low}, {high}]")

    check("initial_value", program.initial_value, lo, hi, f" {unit}")
    check("initial_hold", program.initial_hold, limits.hold_time_min, limits.hold_time_max)
    if len(program.ramps) > limits.max_ramps:
        v.append(f"{label} ramp count {len(program.ramps)} exceeds max_ramps {limits.max_ramps}")
    for i, ramp in enumerate(program.ramps):
        if not 0 < ramp.rate <= rate_max:
            v.append(f"{label} ramps[{i}].rate={ramp.rate} {unit}/min outside (0, {rate_max}]")
        check(f"ramps[{i}].final_value", ramp.final_value, lo, hi, f" {unit}")
        check(f"ramps[{i}].hold_time", ramp.hold_time, limits.hold_time_min, limits.hold_time_max)
    return v


def validate_valve_events(
    events: list[ValveEvent], limits: MethodLimits, runtime: float
) -> None:
    """Check valve actuation times against the limits and the method runtime.

    :param runtime: the oven program's runtime in minutes — an event scheduled
        after the run ends would never fire.
    :raises LimitViolation: naming every violated bound.
    """
    v: list[str] = []
    for i, event in enumerate(events):
        if not limits.valve_time_min <= event.time <= limits.valve_time_max:
            v.append(
                f"valve_events[{i}].time={event.time} outside "
                f"[{limits.valve_time_min}, {limits.valve_time_max}]"
            )
        elif event.time > runtime:
            v.append(
                f"valve_events[{i}].time={event.time} is beyond the method runtime "
                f"({runtime} min) — the event would never fire"
            )
    if v:
        raise LimitViolation(v)


def validate_molsieve_window(
    rule: MolsieveRule,
    initial_state: str,
    events: list[ValveEvent],
    oven: OvenProgram,
    pressure: RampedProgram,
    split_ratio: Optional[float],
    gsv: GasSamplingValve,
) -> None:
    """Check a whole method against the molsieve window rule (ADR-0014).

    The window is the time the rule's valve is OFF, from ``t_open`` to
    ``t_close``. It must close before CO2 leaves Plot-Q:

        t_close <= front_min - margin - window_flow_gain x (t_close - t_open)

    where ``front_min`` is the largest over the signed points at least as hot
    and at least as high in pressure as the method's initial oven temperature
    and inlet pressure (the front only moves earlier as either rises).

    :param initial_state: the rule's valve's ``InitialState``.
    :param events: all run-time valve events, in document order.
    :param pressure: the rule's inlet's pressure program, in bar.
    :param split_ratio: the rule's inlet's split ratio (None: not in split mode).
    :raises LimitViolation: naming the signed point used and the bound.
    """
    valve, inlet = rule.valve, rule.inlet
    if initial_state != "ON":
        raise LimitViolation(
            [f"valve {valve} InitialState={initial_state}: it must start ON, "
             "the molsieve out of Plot-Q's path"]
        )
    switches = [e for e in events if e.position == valve]
    for prev, event in zip(switches, switches[1:]):
        if event.time <= prev.time:
            raise LimitViolation(
                [f"valve {valve} events are not in time order ({prev.time} then {event.time})"]
            )
    offs = [i for i, e in enumerate(switches) if e.value == 0]
    if not offs:
        return
    t_open = switches[offs[0]].time
    if not rule.co2_front:
        raise LimitViolation(
            [f"valve {valve} switches OFF at {t_open}, but there is no signed CO2-front "
             f"table: valve {valve} may only be ON"]
        )
    if len(offs) > 1:
        raise LimitViolation([f"valve {valve} switches OFF {len(offs)} times: more than one window"])
    if offs[0] == len(switches) - 1:
        raise LimitViolation(
            [f"valve {valve} switches OFF at {t_open} and never switches back ON"]
        )
    t_close = switches[offs[0] + 1].time

    # Not checked: load_time. V1 injects at load_time, so the CO2 front moves
    # with it on the run clock, and a table holds for the load_time it was
    # measured with. A change of load_time needs a new table.
    v: list[str] = []
    if oven.initial_hold < t_close:
        v.append(
            f"oven initial_hold={oven.initial_hold} min: the initial temperature must be "
            f"held until t_close={t_close}"
        )
    if pressure.ramps and pressure.initial_hold < t_close:
        v.append(
            f"inlet {inlet} pressure initial_hold={pressure.initial_hold} min: the initial "
            f"pressure must be held until t_close={t_close}"
        )
    if split_ratio is None:
        v.append(f"inlet {inlet} is not in split mode: a window needs the signed split ratio")
    elif split_ratio != rule.split_ratio:
        v.append(f"inlet {inlet} split_ratio={split_ratio} is not the signed {rule.split_ratio}")
    blank = rule.zero_inject_blank and gsv.inject_time == 0
    if gsv.inject_time < t_close and not blank:
        v.append(
            f"gas_sampling_valve.inject_time={gsv.inject_time} ends before t_close={t_close}: "
            "V1 must not switch while the window is open"
        )

    t0, p0 = oven.initial_temp, pressure.initial_value
    if rule.exact_only:
        points = [p for p in rule.co2_front if p.oven_c == t0 and p.inlet_bar == p0]
        how = "at exactly"
    else:
        points = [p for p in rule.co2_front if p.oven_c >= t0 and p.inlet_bar >= p0]
        how = "at least as hot and as high in pressure as"
    if not points:
        v.append(f"no signed point {how} oven {t0} degC, inlet {inlet} {p0} bar")
    else:
        point = max(points, key=lambda p: p.front_min)
        length = t_close - t_open
        latest = point.front_min - rule.margin_min - rule.window_flow_gain * length
        if t_close > latest:
            v.append(
                f"t_close={t_close} is too late: at most {latest:g}, from the signed point "
                f"oven_c={point.oven_c}, inlet_bar={point.inlet_bar}, "
                f"front_min={point.front_min}, minus the margin {rule.margin_min} and the "
                f"window's shift {rule.window_flow_gain} x {length:g} min"
            )
    if v:
        raise LimitViolation(v)


def validate_split_ratio(inlet: int, split_ratio: float, limits: MethodLimits) -> None:
    """Check an edited split ratio against its bounds and the inlet's
    configuration.

    :raises LimitViolation: naming every violated bound.
    """
    v: list[str] = []
    if not limits.split_ratio_min <= split_ratio <= limits.split_ratio_max:
        v.append(
            f"inlet {inlet} split_ratio={split_ratio} outside "
            f"[{limits.split_ratio_min}, {limits.split_ratio_max}]"
        )
    if inlet_total_flow_max(inlet, limits) is None:
        v.append(
            f"inlet {inlet} has no inlet_total_flow_max configured, so its split ratio "
            "cannot be changed"
        )
    if v:
        raise LimitViolation(v)


def inlet_total_flow_max(inlet: int, limits: MethodLimits) -> Optional[float]:
    """The configured total-flow maximum of ``inlet`` (1-based), or None."""
    caps = limits.inlet_total_flow_max
    return caps[inlet - 1] if inlet <= len(caps) else None


def validate_inlet_total_flow(
    inlet: int,
    split_ratio: float,
    septum_purge: float,
    column_flow_max: float,
    column_flow_min: float,
    limits: MethodLimits,
) -> None:
    """Check the total flow a split-mode inlet will be asked for.

    The inlet delivers ``(split_ratio + 1) * column flow + septum purge``
    (``flows.py``). Checked at the method's highest column flow against the
    inlet's maximum and at its lowest against ``total_flow_min``. A
    violation states the split-ratio range that would pass.

    :raises LimitViolation: naming every violated bound.
    """
    v: list[str] = []
    cap = inlet_total_flow_max(inlet, limits)
    if cap is not None:
        highest = (split_ratio + 1) * column_flow_max + septum_purge
        if highest > cap:
            v.append(
                f"inlet {inlet} split_ratio={split_ratio} needs {highest:.1f} mL/min total flow "
                f"at the method's highest column flow ({column_flow_max:.2f} mL/min); "
                f"inlet_total_flow_max is {cap}, so split_ratio <= "
                f"{(cap - septum_purge) / column_flow_max - 1:.2f}"
            )
    lowest = (split_ratio + 1) * column_flow_min + septum_purge
    if lowest < limits.total_flow_min:
        v.append(
            f"inlet {inlet} split_ratio={split_ratio} gives only {lowest:.1f} mL/min total flow "
            f"at the method's lowest column flow ({column_flow_min:.2f} mL/min); "
            f"total_flow_min is {limits.total_flow_min}, so split_ratio >= "
            f"{(limits.total_flow_min - septum_purge) / column_flow_min - 1:.2f}"
        )
    if v:
        raise LimitViolation(v)


def validate_inlet_temperature(inlet: int, temperature: float, limits: MethodLimits) -> None:
    """Check an edited inlet temperature against its bounds.

    :raises LimitViolation: if it is outside them.
    """
    if not limits.inlet_temp_min <= temperature <= limits.inlet_temp_max:
        raise LimitViolation(
            [
                f"inlet {inlet} temperature={temperature} degC outside "
                f"[{limits.inlet_temp_min}, {limits.inlet_temp_max}]"
            ]
        )


def validate_injection_volume(volume_ul: float, limits: MethodLimits) -> None:
    """Check an edited autosampler injection volume (µL) against its range: a
    GC without one cannot have its volume edited.

    :raises LimitViolation: if there is no range or the volume is outside it.
    """
    allowed = limits.injection_volume_range
    if allowed is None:
        raise LimitViolation(
            ["the injection volume cannot be edited: the limits have no injection_volume_range"]
        )
    lo, hi = allowed
    if not lo <= volume_ul <= hi:
        raise LimitViolation([f"injection_volume={volume_ul} µL outside [{lo}, {hi}]"])


def validate_gas_sampling_valve(gsv: GasSamplingValve, limits: MethodLimits) -> None:
    """Check the gas-sampling valve's LOAD/INJECT times against the limits.

    :raises LimitViolation: naming every violated bound.
    """
    v: list[str] = []
    if not limits.gsv_time_min <= gsv.load_time <= limits.gsv_time_max:
        v.append(
            f"gas_sampling_valve.load_time={gsv.load_time} outside "
            f"[{limits.gsv_time_min}, {limits.gsv_time_max}]"
        )
    if not limits.gsv_time_min <= gsv.inject_time <= limits.gsv_time_max:
        v.append(
            f"gas_sampling_valve.inject_time={gsv.inject_time} outside "
            f"[{limits.gsv_time_min}, {limits.gsv_time_max}]"
        )
    if v:
        raise LimitViolation(v)
