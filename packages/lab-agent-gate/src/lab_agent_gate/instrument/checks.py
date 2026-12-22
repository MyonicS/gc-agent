"""A setup's checks on a GC method.

A check ships with GC-agent: a function that takes a method as the GC
server reports it (the read-back of ``GET /methods/{name}/parameters``) and
the setup's ``limits.json``, and returns what is wrong with the method. A
setup switches checks on by name, ``checks:`` in its ``setup.yaml``. They
run three times:

- before a method is created, on the method as it will be
  (``as_created``): a method that fails is never sent to the GC server
  (``methods.py``);
- in a run's step 7, on every method the plan names, a library method
  included (``gc.check_gc``);
- before each injection, on the values the GC device read for it
  (``RunContext.inject``), so a method changed during a run is caught.

The GC server keeps its own rule on what it writes (``limits.json`` given
as ``GC_LIMITS_FILE``); these checks are GC-agent's own layer on top.

**A check that cannot run refuses.** ``limits.json`` is read again at every
check; a file that does not load, a check without what it needs in it, or
a read-back without a value the check reads is a problem with the method,
never a pass.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from gc_automation.methods.limits import (LimitViolation, MethodLimits, load_limits,
                                          validate_molsieve_window)
from gc_automation.methods.model import (GasSamplingValve, OvenProgram, ProgramRamp,
                                         RampedProgram, TempRamp, ValveEvent)

LIMITS_FILE = "limits.json"   # in the setup's folder


class Unreadable(Exception):
    """The read-back lacks a value the check reads, or it is not a number."""


# ---- molsieve_window ------------------------------------------------------------------------


def _number(value, what: str) -> float:
    """``value`` if it is a number, as it is (so a message shows it as the GC
    server's own rule would); ``Unreadable(what)`` otherwise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Unreadable(what)
    return value


def oven_program(method: dict) -> OvenProgram:
    """The oven program of a read-back; ``Unreadable`` when a value is not a number."""
    oven = method["oven"]
    return OvenProgram(
        initial_temp=_number(oven["initial_temp"], "oven"),
        initial_hold=_number(oven["initial_hold"], "oven"),
        ramps=[TempRamp(rate=_number(r["rate"], "oven"),
                        final_temp=_number(r["final_temp"], "oven"),
                        hold_time=_number(r["hold_time"], "oven")) for r in oven["ramps"]])


def _inlet(method: dict, n: int) -> dict:
    for inlet in method["inlets"]:
        if inlet["inlet"] == n:
            return inlet
    raise Unreadable(f"inlet {n}")


def _pressure(inlet: dict) -> RampedProgram:
    p = inlet["pressure_bar"]
    return RampedProgram(
        initial_value=_number(p["initial_value"], "inlet pressure"),
        initial_hold=_number(p["initial_hold"], "inlet pressure"),
        ramps=[ProgramRamp(rate=_number(r["rate"], "inlet pressure"),
                           final_value=_number(r["final_value"], "inlet pressure"),
                           hold_time=_number(r["hold_time"], "inlet pressure"))
               for r in p["ramps"]])


def _split_ratio(inlet: dict) -> float | None:
    ratio = inlet["split_ratio"]          # None: the inlet is not in split mode
    return None if ratio is None else _number(ratio, "split ratio")


def _initial_state(method: dict, valve: int) -> str:
    for entry in method["valves"]:
        if entry["valve"] == valve:
            state = entry["initial_state"]
            if not isinstance(state, str):
                raise Unreadable(f"initial state of valve {valve}")
            return state
    raise Unreadable(f"initial state of valve {valve}")


def _events(method: dict) -> list[ValveEvent]:
    events = []
    for e in method["valve_events"]:
        if isinstance(e["position"], bool) or not isinstance(e["position"], int):
            raise Unreadable("valve events")
        if e["value"] not in (0, 1):
            raise Unreadable("valve events")
        events.append(ValveEvent(time=_number(e["time"], "valve events"),
                                 position=e["position"], value=e["value"]))
    return events


def _gas_sampling_valve(method: dict) -> GasSamplingValve:
    gsv = method["gas_sampling_valve"]
    return GasSamplingValve(load_time=_number(gsv["load_time"], "gas-sampling valve"),
                            inject_time=_number(gsv["inject_time"], "gas-sampling valve"))


def _read(what: str, read):
    """``read()``, or ``Unreadable(what)`` when the read-back lacks it."""
    try:
        return read()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise Unreadable(what) from None


def molsieve_window(method: dict, limits: MethodLimits) -> list[str]:
    """The molsieve window rule (ADR-0014) on a method's read-back.

    Turns the read-back into the arguments of gc-automation's
    ``validate_molsieve_window``, the rule the GC server applies, and calls
    it: one implementation. Returns its violations, or why the read-back
    cannot be checked; ``[]`` when the method keeps the rule.
    """
    rule = limits.molsieve
    if rule is None:
        return ["limits.json has no molsieve block"]
    try:
        state = _read(f"initial state of valve {rule.valve}",
                      lambda: _initial_state(method, rule.valve))
        events = _read("valve events", lambda: _events(method))
        oven = _read("oven", lambda: oven_program(method))
        inlet = _read(f"inlet {rule.inlet}", lambda: _inlet(method, rule.inlet))
        pressure = _read(f"inlet {rule.inlet} pressure", lambda: _pressure(inlet))
        split_ratio = _read(f"inlet {rule.inlet} split ratio", lambda: _split_ratio(inlet))
        gsv = _read("gas-sampling valve", lambda: _gas_sampling_valve(method))
    except Unreadable as e:
        hint = " (a GC server before API 0.5?)" if str(e).startswith("initial state") else ""
        return [f"the read-back has no usable {e}{hint}"]
    try:
        validate_molsieve_window(rule, state, events, oven, pressure, split_ratio, gsv)
    except LimitViolation as e:
        return list(e.violations)
    return []


def _needs_molsieve_block(limits: MethodLimits) -> str | None:
    return None if limits.molsieve is not None else "limits.json has no molsieve block"


# ---- the list of checks ----------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    run: Callable[[dict, MethodLimits], list[str]]    # what is wrong with a read-back
    needs: Callable[[MethodLimits], str | None]       # what limits.json lacks for it


CHECKS = {
    "molsieve_window": Check(run=molsieve_window, needs=_needs_molsieve_block),
}


def setup_problem(checks: tuple[str, ...], root: Path) -> str | None:
    """Why a setup that names ``checks`` cannot run them, or None.

    For the setup's loader: an unknown name, a missing ``limits.json``, a file
    that does not load or lacks what a check needs.
    """
    unknown = [name for name in checks if name not in CHECKS]
    if unknown:
        return f"unknown check {unknown[0]!r}; known: {sorted(CHECKS)}"
    if not checks:
        return None
    path = root / LIMITS_FILE
    if not path.is_file():
        return f"{checks[0]} needs {LIMITS_FILE} in {root}"
    try:
        limits = load_limits(path)
    except (OSError, ValueError, TypeError) as e:
        return f"{LIMITS_FILE} does not load: {e}"
    for name in checks:
        lack = CHECKS[name].needs(limits)
        if lack:
            return f"{name}: {lack}"
    return None


def method_problems(setup, method: dict) -> dict[str, list[str]]:
    """What the setup's checks find wrong with ``method`` (a read-back), by
    check; ``{}`` when it keeps them all, or when the setup names none. Reads
    ``limits.json`` again. Never raises: a check that cannot run is a
    problem, never a pass."""
    if not setup.checks:
        return {}
    try:
        limits = load_limits(setup.root / LIMITS_FILE)
    except (OSError, ValueError, TypeError) as e:
        return {name: [f"{LIMITS_FILE} does not load, so the check cannot run: {e}"]
                for name in setup.checks}
    found = {}
    for name in setup.checks:
        check = CHECKS.get(name)
        if check is None:
            found[name] = ["not a known check"]
            continue
        lack = check.needs(limits)
        problems = [lack] if lack else check.run(method, limits)
        if problems:
            found[name] = problems
    return found


def describe(found: dict[str, list[str]]) -> list[str]:
    """``method_problems``' answer as lines, each starting with its check's name."""
    return [f"{name}: {problem}" for name, problems in found.items() for problem in problems]


# ---- the method as it will be ----------------------------------------------------------------


def as_created(template: dict, body: dict) -> dict:
    """The method ``POST /methods`` will write from ``body``, as its read-back
    will show it, for what the checks read: the requested changes laid over
    the template's read-back (the oven, the inlets' pressures and split
    ratios, the valve table, the gas-sampling valve, the injection volume).

    A valve event without ``position`` takes the template's event at the same
    index, as the GC server does; past the template's events it is ``None``,
    which the check cannot read. The valves' initial states cannot be
    changed through the API, so they are always the template's.
    """
    method = copy.deepcopy(template)
    if "oven" in body:
        method["oven"] = copy.deepcopy(body["oven"])
    for edit in body.get("inlet_pressures", []):
        _entry(method, "inlets", "inlet", edit["inlet"])["pressure_bar"] = copy.deepcopy(
            edit["program"])
    for edit in body.get("inlet_split_ratios", []):
        _entry(method, "inlets", "inlet", edit["inlet"])["split_ratio"] = edit["split_ratio"]
    if "valve_events" in body:
        template_events = template.get("valve_events") or []
        method["valve_events"] = []
        for i, edit in enumerate(body["valve_events"]):
            position = edit.get("position")
            if position is None and i < len(template_events):
                position = template_events[i]["position"]
            method["valve_events"].append(
                {"time": edit["time"], "position": position, "value": edit["value"]})
    if "gas_sampling_valve" in body:
        method["gas_sampling_valve"] = copy.deepcopy(body["gas_sampling_valve"])
    if "injection_volume" in body:
        method["injection_volume"] = body["injection_volume"]
    return method


def _entry(method: dict, group: str, key: str, n: int) -> dict:
    """The entry of ``method[group]`` whose ``key`` is ``n``; a new one if
    there is none (the GC server would refuse such an edit anyway)."""
    entries = method.setdefault(group, [])
    for entry in entries:
        if entry.get(key) == n:
            return entry
    entries.append({key: n})
    return entries[-1]
