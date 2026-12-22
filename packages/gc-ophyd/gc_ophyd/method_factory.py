"""Turn flat named parameters into a real ChemStation method.

This is the method factory: given a point such as
``{"oven_initial_temp_C": 98.0, "inlet_pressure_bar": 2.5}`` it produces a
created, read-back-verified ChemStation method on the GC server.

The caller only ever passes flat named scalars; all the ChemStation structure
lives here -- 1-based inlet indices, isothermal-oven overlay, and valve-event
ordering. Pressures are bar on both sides (the GC server converts to the method
XML's unit itself, API 0.2). This is the client side of the
trust split (ADR-0003): the caller proposes flat numbers, this module
encodes them into a method, and ``POST /methods`` on the GC server enforces the
hard limits.

A **target descriptor** owns the encoding of one physical knob: how a flat value
becomes an edit on the template read-back (``apply``), how to check the
created method really carries it (``expected``), which fields of the method it
writes (``writes``; two targets of one space may not write the same field) and
whether a template can take it at all (``check``, e.g. a ramp it does not have). A :class:`MethodParameter` binds
a flat name + bounds + unit to a target. :class:`MethodSpace` owns the template,
builds the ``POST /methods`` body by deep-copy overlay creates the method, and
read-back-verifies it.

Verification tolerances: 0.01 degC on oven
temperatures, 0.001 bar on pressures.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass

OVEN_TOL_C = 0.01
OVEN_RATE_TOL = 0.01      # degC/min
PRESSURE_TOL_BAR = 0.001
PRESSURE_RATE_TOL = 0.001  # bar/min
HOLD_TOL_MIN = 0.01
VALVE_TOL_MIN = 1e-6

# A field a target writes: (section, index, key). ``index`` is a ramp or
# event number, "*" for every one of them, or None where there is no list.
EVERY = "*"


def _overlap(a: tuple, b: tuple) -> bool:
    (sa, ia, ka), (sb, ib, kb) = a, b
    return sa == sb and ka == kb and (ia == ib or EVERY in (ia, ib))


def check_overlaps(parameters) -> None:
    """Refuse two parameters whose targets write the same field of the method:
    the second would silently overwrite the first, and the read-back check
    would then fail on every method, mid-campaign."""
    for i, a in enumerate(parameters):
        for b in parameters[i + 1:]:
            for fa in a.target.writes():
                for fb in b.target.writes():
                    if _overlap(fa, fb):
                        raise ValueError(f"parameters {a.name!r} and {b.name!r} both write "
                                         f"{_field_name(fa)}")


def _field_name(field: tuple) -> str:
    section, index, key = field
    return f"{section}[{index}].{key}" if index is not None else f"{section}.{key}"


class MethodVerifyError(Exception):
    """A created method's read-back did not match the requested edits."""

    def __init__(self, name: str, problems: list[str]):
        self.name = name
        self.problems = problems
        super().__init__(
            f"method {name!r} read-back does not match the request: "
            + "; ".join(problems)
        )


def _find_inlet(params: dict, inlet: int) -> dict:
    for item in params.get("inlets", []):
        if item.get("inlet") == inlet:
            return item
    raise ValueError(f"template has no inlet {inlet}")


def _find_aux(params: dict, aux: int) -> dict:
    for item in params.get("aux_pressures", []):
        if item.get("aux") == aux:
            return item
    raise ValueError(f"template has no AUX {aux} pressure")


def _pressure_ramp_problem(template: dict, inlet: int, index: int) -> str | None:
    try:
        program = _find_inlet(template, inlet)["pressure_bar"]
    except ValueError as e:
        return str(e)
    n = len(program.get("ramps", []))
    if not 0 <= index < n:
        return (f"inlet {inlet} pressure ramp {index} does not exist "
                f"(the template has {n} ramps, 0-based)")
    return None


def _ramp_problem(oven: dict, index: int) -> str | None:
    n = len(oven.get("ramps", []))
    if not 0 <= index < n:
        return f"oven ramp {index} does not exist (the template has {n} ramps, 0-based)"
    return None


@dataclass(frozen=True)
class OvenIsothermalTemp:
    """Isothermal oven at a flat temperature (degC).

    Sets ``initial_temp`` and every ramp's ``final_temp`` to the value (flat =
    isothermal), and the first ramp's hold to ``hold_min`` (``None``: the
    template's hold is kept) -- the same trick as the DOE's ``build_edits``.
    Called ``OvenInitialTemp`` before 2026-10-08, which it is not.
    """

    hold_min: float | None
    groups: tuple[str, ...] = ("oven",)

    def writes(self) -> set[tuple]:
        out = {("oven", None, "initial_temp"), ("oven.ramps", EVERY, "final_temp")}
        if self.hold_min is not None:
            out.add(("oven.ramps", 0, "hold_time"))
        return out

    def check(self, template: dict) -> str | None:
        if self.hold_min is not None and not template["oven"].get("ramps"):
            return "the template's oven has no ramp to hold on"
        return None

    def apply(self, working: dict, value: float) -> None:
        oven = working["oven"]
        oven["initial_temp"] = value
        for ramp in oven.get("ramps", []):
            ramp["final_temp"] = value
        if self.hold_min is not None and oven.get("ramps"):
            oven["ramps"][0]["hold_time"] = self.hold_min

    def expected(self, readback: dict, value: float) -> list[tuple]:
        oven = readback["oven"]
        temps = [oven["initial_temp"]] + [r["final_temp"] for r in oven.get("ramps", [])]
        return [(f"oven_temp[{i}]", float(t), float(value), OVEN_TOL_C)
                for i, t in enumerate(temps)]


@dataclass(frozen=True)
class OvenStartTemp:
    """The oven program's initial temperature (degC); the ramps are kept.

    A ramp whose final temperature is now below the start goes down; the GC
    server refuses such a method and the search gets it back as ``rejected``
    (the search knows no relations between parameters).
    """

    groups: tuple[str, ...] = ("oven",)

    def writes(self) -> set[tuple]:
        return {("oven", None, "initial_temp")}

    def check(self, template: dict) -> str | None:
        return None

    def apply(self, working: dict, value: float) -> None:
        working["oven"]["initial_temp"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        return [("oven_initial_temp", float(readback["oven"]["initial_temp"]), float(value),
                 OVEN_TOL_C)]


@dataclass(frozen=True)
class OvenRampRate:
    """The rate of one oven ramp (degC/min), by 0-based index."""

    index: int
    groups: tuple[str, ...] = ("oven",)

    def writes(self) -> set[tuple]:
        return {("oven.ramps", self.index, "rate")}

    def check(self, template: dict) -> str | None:
        return _ramp_problem(template["oven"], self.index)

    def apply(self, working: dict, value: float) -> None:
        working["oven"]["ramps"][self.index]["rate"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        ramp = readback["oven"]["ramps"][self.index]
        return [(f"oven_ramp[{self.index}]_rate", float(ramp["rate"]), float(value),
                 OVEN_RATE_TOL)]


@dataclass(frozen=True)
class OvenRampFinalTemp:
    """The final temperature of one oven ramp (degC), by 0-based index."""

    index: int
    groups: tuple[str, ...] = ("oven",)

    def writes(self) -> set[tuple]:
        return {("oven.ramps", self.index, "final_temp")}

    def check(self, template: dict) -> str | None:
        return _ramp_problem(template["oven"], self.index)

    def apply(self, working: dict, value: float) -> None:
        working["oven"]["ramps"][self.index]["final_temp"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        ramp = readback["oven"]["ramps"][self.index]
        return [(f"oven_ramp[{self.index}]_final_temp", float(ramp["final_temp"]),
                 float(value), OVEN_TOL_C)]


@dataclass(frozen=True)
class InletPressureInitial:
    """Flat head pressure on one inlet (bar).

    Sets the inlet's ``initial_value`` and every pressure-ramp ``final_value`` to
    ``value`` (flat program).
    """

    inlet: int = 1
    flat: bool = True
    groups: tuple[str, ...] = ("inlet_pressures",)

    def writes(self) -> set[tuple]:
        section = f"inlet{self.inlet}.pressure"
        return {(section, None, "initial_value"), (f"{section}.ramps", EVERY, "final_value")}

    def check(self, template: dict) -> str | None:
        try:
            _find_inlet(template, self.inlet)
        except ValueError as e:
            return str(e)
        return None

    def apply(self, working: dict, value: float) -> None:
        prog = _find_inlet(working, self.inlet)["pressure_bar"]
        prog["initial_value"] = value
        for ramp in prog.get("ramps", []):
            ramp["final_value"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        prog = _find_inlet(readback, self.inlet)["pressure_bar"]
        pressures = [prog["initial_value"]] + [r["final_value"] for r in prog.get("ramps", [])]
        return [(f"inlet{self.inlet}_p[{i}]", float(p), float(value), PRESSURE_TOL_BAR)
                for i, p in enumerate(pressures)]


@dataclass(frozen=True)
class AuxPressureInitial:
    """Flat pressure on one AUX channel (bar); on Bran, AUX 3 drives the
    molsieve after the window (ADR-0014).

    Sets the channel's ``initial_value`` and every ramp's ``final_value`` to
    ``value``, like :class:`InletPressureInitial`. Which AUX may be edited,
    and in what range, is the GC server's ``aux_pressure_range``.
    """

    aux: int = 3
    groups: tuple[str, ...] = ("aux_pressures",)

    def writes(self) -> set[tuple]:
        section = f"aux{self.aux}.pressure"
        return {(section, None, "initial_value"), (f"{section}.ramps", EVERY, "final_value")}

    def check(self, template: dict) -> str | None:
        try:
            _find_aux(template, self.aux)
        except ValueError as e:
            return str(e)
        return None

    def apply(self, working: dict, value: float) -> None:
        prog = _find_aux(working, self.aux)["pressure_bar"]
        prog["initial_value"] = value
        for ramp in prog.get("ramps", []):
            ramp["final_value"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        prog = _find_aux(readback, self.aux)["pressure_bar"]
        pressures = [prog["initial_value"]] + [r["final_value"] for r in prog.get("ramps", [])]
        return [(f"aux{self.aux}_p[{i}]", float(p), float(value), PRESSURE_TOL_BAR)
                for i, p in enumerate(pressures)]


@dataclass(frozen=True)
class OvenInitialHold:
    """The oven's initial hold (min): how long it stays at its initial
    temperature before the first ramp. The temperatures are kept."""

    groups: tuple[str, ...] = ("oven",)

    def writes(self) -> set[tuple]:
        return {("oven", None, "initial_hold")}

    def check(self, template: dict) -> str | None:
        return None

    def apply(self, working: dict, value: float) -> None:
        working["oven"]["initial_hold"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        return [("oven_initial_hold", float(readback["oven"]["initial_hold"]), float(value),
                 HOLD_TOL_MIN)]


@dataclass(frozen=True)
class InletPressureStart:
    """One inlet's initial pressure (bar); its pressure ramps are kept.

    The pressure-program counterpart of :class:`OvenStartTemp`; a ramp whose
    final value ends up below the start goes down, which the GC server
    accepts (only an oven ramp may not go down).
    """

    inlet: int = 1
    groups: tuple[str, ...] = ("inlet_pressures",)

    def writes(self) -> set[tuple]:
        return {(f"inlet{self.inlet}.pressure", None, "initial_value")}

    def check(self, template: dict) -> str | None:
        try:
            _find_inlet(template, self.inlet)
        except ValueError as e:
            return str(e)
        return None

    def apply(self, working: dict, value: float) -> None:
        _find_inlet(working, self.inlet)["pressure_bar"]["initial_value"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        prog = _find_inlet(readback, self.inlet)["pressure_bar"]
        return [(f"inlet{self.inlet}_p_start", float(prog["initial_value"]), float(value),
                 PRESSURE_TOL_BAR)]


@dataclass(frozen=True)
class InletPressureRampRate:
    """The rate of one pressure ramp (bar/min) on one inlet, by 0-based index."""

    index: int
    inlet: int = 1
    groups: tuple[str, ...] = ("inlet_pressures",)

    def writes(self) -> set[tuple]:
        return {(f"inlet{self.inlet}.pressure.ramps", self.index, "rate")}

    def check(self, template: dict) -> str | None:
        return _pressure_ramp_problem(template, self.inlet, self.index)

    def apply(self, working: dict, value: float) -> None:
        _find_inlet(working, self.inlet)["pressure_bar"]["ramps"][self.index]["rate"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        ramp = _find_inlet(readback, self.inlet)["pressure_bar"]["ramps"][self.index]
        return [(f"inlet{self.inlet}_p_ramp[{self.index}]_rate", float(ramp["rate"]),
                 float(value), PRESSURE_RATE_TOL)]


@dataclass(frozen=True)
class InletPressureRampFinal:
    """The final pressure (bar) of one pressure ramp on one inlet, by 0-based index."""

    index: int
    inlet: int = 1
    groups: tuple[str, ...] = ("inlet_pressures",)

    def writes(self) -> set[tuple]:
        return {(f"inlet{self.inlet}.pressure.ramps", self.index, "final_value")}

    def check(self, template: dict) -> str | None:
        return _pressure_ramp_problem(template, self.inlet, self.index)

    def apply(self, working: dict, value: float) -> None:
        _find_inlet(working, self.inlet)["pressure_bar"]["ramps"][self.index]["final_value"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        ramp = _find_inlet(readback, self.inlet)["pressure_bar"]["ramps"][self.index]
        return [(f"inlet{self.inlet}_p_ramp[{self.index}]_final", float(ramp["final_value"]),
                 float(value), PRESSURE_TOL_BAR)]


@dataclass(frozen=True)
class ValveEventTime:
    """Timing (min) of one template valve event -- designed now, used later.

    Overlays ALL template valve events as ``{time, value}`` only (position is
    read-back-only, ``ValveEventEdit`` accepts just ``time``+``value``), then
    sets the ``index``-th event's ``time``. Untuned events pass through at their
    template values, so the created method keeps every switch, exactly one entry
    per template event, in document order.
    """

    index: int
    groups: tuple[str, ...] = ("valve_events",)

    def writes(self) -> set[tuple]:
        return {("valve_events", self.index, "time")}

    def check(self, template: dict) -> str | None:
        n = len(template.get("valve_events", []))
        if not 0 <= self.index < n:
            return f"valve event {self.index} does not exist (the template has {n}, 0-based)"
        return None

    def apply(self, working: dict, value: float) -> None:
        events = working.get("valve_events", [])
        if not 0 <= self.index < len(events):
            raise ValueError(
                f"valve event index {self.index} out of range "
                f"(template has {len(events)} events)"
            )
        events[self.index]["time"] = value

    def expected(self, readback: dict, value: float) -> list[tuple]:
        event = readback["valve_events"][self.index]
        return [(f"valve[{self.index}]_time", float(event["time"]), float(value),
                 VALVE_TOL_MIN)]


@dataclass(frozen=True)
class MethodParameter:
    """A flat campaign parameter bound to a ChemStation target descriptor."""

    name: str
    bounds: tuple[float, float]
    unit: str
    target: object
    description: str | None = None

    def contains(self, value) -> bool:
        """Whether ``value`` is a finite number inside ``bounds`` (a bool is not a number)."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        lo, hi = self.bounds
        return math.isfinite(value) and lo <= value <= hi


class MethodSpace:
    """The campaign search space + its ChemStation method-creation machinery.

    Parameters
    ----------
    client : HTTPGCClient | ReplayGCClient
        Transport with ``get_method_parameters`` + ``create_method``.
    template : str
        Name of the existing method every campaign method is derived from.
    parameters : list[MethodParameter]
        The flat tunable parameters and their target encodings.
    verify : bool
        Read-back-verify each created method (default ``True``).

    Two parameters whose targets write the same field are refused here
    (``ValueError``); a target the template cannot take, by ``check_template``.
    """

    def __init__(self, client, template: str, parameters: list[MethodParameter],
                 *, verify: bool = True):
        check_overlaps(list(parameters))
        self.client = client
        self.template = template
        self.parameters = list(parameters)
        self.verify = verify
        self._template_params: dict | None = None

    def template_parameters(self) -> dict:
        """The template's full read-back, fetched once and cached."""
        if self._template_params is None:
            params = self.client.get_method_parameters(self.template)
            if params is None:
                raise ValueError(
                    f"template method {self.template!r} not found on the GC server"
                )
            self._template_params = params
        return self._template_params

    def check_template(self) -> None:
        """Refuse (``ValueError``) a target the template cannot take, e.g. a
        ramp it does not have: before a campaign starts, not at its first point."""
        template = self.template_parameters()
        problems = [f"{p.name}: {problem}" for p in self.parameters
                    if (problem := p.target.check(template))]
        if problems:
            raise ValueError(f"template {self.template!r}: " + "; ".join(problems))

    def create_method(self, params: dict[str, float], name: str) -> str:
        """Create ``name`` from the template with ``params`` applied; return ``name``.

        ``build_body`` first (its bounds check raises ``ValueError`` before any
        HTTP), then ``client.create_method`` applies the body
        (``MethodCreateRejected`` / ``MethodExists`` propagate to the plan),
        and -- when ``verify`` -- the read-back is checked against every
        target's ``expected`` (``MethodVerifyError`` on mismatch).
        """
        result = self.client.create_method(self.build_body(params, name))

        if self.verify:
            readback = result["parameters"]
            problems: list[str] = []
            for p in self.parameters:
                for label, actual, expected, tol in p.target.expected(readback, params[p.name]):
                    if not math.isclose(actual, expected, abs_tol=tol):
                        problems.append(f"{label}: {actual} != {expected}")
            if problems:
                raise MethodVerifyError(name, problems)

        return name

    def build_body(self, params: dict[str, float], name: str) -> dict:
        """The ``POST /methods`` body that creates ``name`` with ``params``;
        nothing is sent. Own bounds check first (``ValueError``), then a
        deep-copy overlay of the cached template."""
        for p in self.parameters:
            if p.name not in params:
                raise ValueError(f"missing value for parameter {p.name!r}")
            if not p.contains(params[p.name]):
                raise ValueError(
                    f"{p.name}={params[p.name]!r} outside bounds {p.bounds}"
                )

        self.check_template()
        working = copy.deepcopy(self.template_parameters())
        touched: set[str] = set()
        for p in self.parameters:
            p.target.apply(working, params[p.name])
            touched.update(p.target.groups)

        body: dict = {"source": self.template, "new_name": name}
        if "oven" in touched:
            body["oven"] = working["oven"]
        if "inlet_pressures" in touched:
            inlets = sorted({
                p.target.inlet for p in self.parameters
                if "inlet_pressures" in p.target.groups
            })
            body["inlet_pressures"] = [
                {"inlet": i, "program": _find_inlet(working, i)["pressure_bar"]}
                for i in inlets
            ]
        if "aux_pressures" in touched:
            auxes = sorted({
                p.target.aux for p in self.parameters
                if "aux_pressures" in p.target.groups
            })
            body["aux_pressures"] = [
                {"aux": n, "program": _find_aux(working, n)["pressure_bar"]}
                for n in auxes
            ]
        if "valve_events" in touched:
            body["valve_events"] = [
                {"time": e["time"], "value": e["value"]}
                for e in working["valve_events"]
            ]
        return body


__all__ = [
    "MethodSpace",
    "MethodParameter",
    "OvenIsothermalTemp",
    "OvenStartTemp",
    "OvenRampRate",
    "OvenRampFinalTemp",
    "OvenInitialHold",
    "InletPressureInitial",
    "InletPressureStart",
    "InletPressureRampRate",
    "InletPressureRampFinal",
    "AuxPressureInitial",
    "ValveEventTime",
    "MethodVerifyError",
    "check_overlaps",
]
