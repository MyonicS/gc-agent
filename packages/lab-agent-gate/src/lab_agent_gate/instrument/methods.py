"""`method`: list, read and create GC methods -- the agent's method skill.

The fixed plans only take method names, so the agent makes its methods up
front, from a template, with this tool, in one of two ways per method:

- ``set``: flat values through the existing ``MethodSpace.create_method``
  (isothermal oven, flat pressure, valve-event time);
- whole programs: oven, inlet pressure and column flow programs with any
  number of ramps, inlet split ratios, the whole run-time valve table, the
  gas-sampling valve's LOAD/INJECT times, the autosampler's injection
  volume. Sent as they are to the GC server, then read back and
  compared value by value.

Before anything is sent, the setup's checks (``checks.py``, e.g.
``molsieve_window``) run on the method as it will be: the requested changes
laid over the template's read-back. A method that fails one is
``rejected`` and never reaches the GC server. Then the GC server's
``POST /methods`` writes the method, and its own ``limits.json`` accepts or
rejects the values actually written. No limit is checked here otherwise.

Units are the GC server's: degC, min, mL/min and bar (pressure ramps in
bar/min), injection volume µL. Nothing here converts anything.

Every name the agent creates is prefixed ``AG_`` so agent-made methods are
recognisable in the GC PC's library. Creation is create-only: an existing
name is reported, never overwritten.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Annotated, Literal

import httpx
from pydantic import Field, field_validator, model_validator

from ..safety.guard import Action
from .plan_configs import PlanError, TargetSpec, _Strict, plain_name

logger = logging.getLogger("lab_agent_gate.methods")

AGENT_PREFIX = "AG_"

UNITS = ("temperatures degC, times min, flows mL/min, pressures bar, ramp rates per min, "
         "injection volume µL")


# ---- the config the agent writes ---------------------------------------------


class Setting(_Strict):
    target: TargetSpec
    value: float

    @field_validator("value")
    @classmethod
    def _finite(cls, v):
        if not math.isfinite(v):
            raise ValueError("value must be finite")
        return v


Finite = Annotated[float, Field(allow_inf_nan=False)]


class OvenRamp(_Strict):
    rate: Finite          # degC/min
    final_temp: Finite    # degC
    hold_time: Finite     # min


class OvenProgram(_Strict):
    initial_temp: Finite
    initial_hold: Finite
    ramps: list[OvenRamp]


class ProgramRamp(_Strict):
    rate: Finite          # bar/min or mL/min per min
    final_value: Finite   # bar or mL/min
    hold_time: Finite     # min


class Program(_Strict):
    """An inlet pressure (bar) or column flow (mL/min) program. ``ramps`` must
    be written out: ``[]`` is a constant program."""

    initial_value: Finite
    initial_hold: Finite
    ramps: list[ProgramRamp]


class InletPressure(_Strict):
    inlet: int = Field(ge=1)
    program: Program


class AuxPressure(_Strict):
    aux: int = Field(ge=1)  # the AUX channel, as `method show` lists it
    program: Program        # bar, bar/min


class InletSplitRatio(_Strict):
    inlet: int = Field(ge=1)
    split_ratio: Finite     # split vent flow / column flow


class ColumnFlow(_Strict):
    column: int = Field(ge=1)
    program: Program


class ValveEvent(_Strict):
    time: Finite            # min into the run
    position: int = Field(ge=1)   # the valve's number
    value: Literal[0, 1]    # 0 = off, 1 = on


class GasSamplingValve(_Strict):
    load_time: Finite       # min in LOAD before the valve switches to INJECT
    inject_time: Finite     # min in INJECT before it switches back to LOAD


class NewMethod(_Strict):
    """One method: flat ``set`` targets, or whole programs, not both.

    ``valve_events`` is the whole run-time valve table: ``null`` keeps the
    template's, ``[]`` removes every event.
    """

    name: str
    set: list[Setting] = Field(default_factory=list)
    oven: OvenProgram | None = None
    inlet_pressures: list[InletPressure] = Field(default_factory=list)
    inlet_split_ratios: list[InletSplitRatio] = Field(default_factory=list)
    column_flows: list[ColumnFlow] = Field(default_factory=list)
    aux_pressures: list[AuxPressure] = Field(default_factory=list)
    valve_events: list[ValveEvent] | None = None
    gas_sampling_valve: GasSamplingValve | None = None
    injection_volume: Finite | None = None   # µL, the autosampler's

    @field_validator("name")
    @classmethod
    def _plain(cls, v):
        return plain_name(v)

    def programs(self) -> dict:
        """The whole-program edits, in the agent's units, keyed as in ``POST /methods``."""
        edits = {}
        if self.oven is not None:
            edits["oven"] = self.oven.model_dump()
        if self.inlet_pressures:
            edits["inlet_pressures"] = [e.model_dump() for e in self.inlet_pressures]
        if self.inlet_split_ratios:
            edits["inlet_split_ratios"] = [e.model_dump() for e in self.inlet_split_ratios]
        if self.column_flows:
            edits["column_flows"] = [e.model_dump() for e in self.column_flows]
        if self.aux_pressures:
            edits["aux_pressures"] = [e.model_dump() for e in self.aux_pressures]
        if self.valve_events is not None:
            edits["valve_events"] = [e.model_dump() for e in self.valve_events]
        if self.gas_sampling_valve is not None:
            edits["gas_sampling_valve"] = self.gas_sampling_valve.model_dump()
        if self.injection_volume is not None:
            edits["injection_volume"] = self.injection_volume
        return edits

    @model_validator(mode="after")
    def _one_kind_of_edit(self):
        if self.set and self.programs():
            raise ValueError(f"method {self.name}: use set or whole programs, not both")
        if not self.set and not self.programs():
            raise ValueError(f"method {self.name}: nothing to change")
        return self

    @model_validator(mode="after")
    def _one_value_per_target(self):
        targets = [f"{s.target.kind} {sorted(s.target.args.items())}" for s in self.set]
        if len(set(targets)) != len(targets):
            raise ValueError(f"method {self.name}: the same target is set twice")
        inlets = [e.inlet for e in self.inlet_pressures]
        splits = [e.inlet for e in self.inlet_split_ratios]
        columns = [e.column for e in self.column_flows]
        auxes = [e.aux for e in self.aux_pressures]
        if (len(set(inlets)) != len(inlets) or len(set(splits)) != len(splits)
                or len(set(columns)) != len(columns) or len(set(auxes)) != len(auxes)):
            raise ValueError(f"method {self.name}: the same inlet, column or AUX is set twice")
        return self


class MethodCreateConfig(_Strict):
    campaign: str = Field(max_length=128)      # as campaigns.CAMPAIGN_NAME: it is a folder's name
    template: str
    methods: list[NewMethod] = Field(min_length=1, max_length=100)

    @field_validator("campaign", "template")
    @classmethod
    def _plain(cls, v):
        return plain_name(v)


# ---- talking to the GC server ------------------------------------------------


def gc_device_config(gcfg) -> dict:
    """The operator's GC device YAML (base_url, method, data_dir, ...)."""
    import yaml

    if not gcfg.gc_device_file:
        raise PlanError("not_configured", "LAB_AGENT_GATE_GC_DEVICE_FILE is not set")
    return yaml.safe_load(Path(gcfg.gc_device_file).read_text())


def method_client(gcfg):
    """An HTTP client for the GC server's method library, from the device YAML."""
    from gc_ophyd.gc_client import HTTPGCClient

    cfg = gc_device_config(gcfg)
    return HTTPGCClient(base_url=cfg["base_url"], method=cfg["method"],
                        data_dir=cfg["data_dir"],
                        # runs are not started through this client; a setup's
                        # device file has no experiment_name (the campaign's)
                        experiment_name=cfg.get("experiment_name", ""),
                        method_dir=cfg.get("method_dir"))


def list_methods(gcfg, *, transport: httpx.BaseTransport | None = None) -> list[str]:
    """Names in the GC server's method library (``GET /methods``)."""
    cfg = gc_device_config(gcfg)
    params = {"method_dir": cfg["method_dir"]} if cfg.get("method_dir") else {}
    with httpx.Client(base_url=cfg["base_url"], transport=transport, timeout=30) as http:
        r = http.get("/methods", params=params)
        r.raise_for_status()
        return sorted(m["name"] for m in r.json())


def method_limits(gcfg, *, transport: httpx.BaseTransport | None = None) -> dict:
    """The GC server's method limits (``GET /limits``), read-only: what
    ``method create`` refuses outside, so a design can start inside them."""
    cfg = gc_device_config(gcfg)
    with httpx.Client(base_url=cfg["base_url"], transport=transport, timeout=30) as http:
        r = http.get("/limits")
        r.raise_for_status()
        return r.json()


def read_parameters(client, name: str) -> dict | None:
    """``name``'s parameters from the GC server, or None if it has no such method.

    The GC server answers 500 "cannot read method" for a method it finds but
    cannot parse (older ChemStation methods without
    ``RapidControl.MethodXML.xml``). Plans cannot use such a method: the
    detector reads these same parameters to record them with every injection
    (``GCDetector.set_method``). That case becomes ``method_unreadable``; any
    other HTTP error propagates.
    """
    try:
        return client.get_method_parameters(name)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 500 and "cannot read method" in e.response.text:
            raise PlanError("method_unreadable",
                            f"the GC server cannot read the parameters of {name!r}, so plans "
                            f"cannot use it ({e.response.text[:200]})") from None
        raise


def show_method(client, name: str) -> dict:
    params = read_parameters(client, plain_name(name))
    if params is None:
        raise PlanError("no_such_method", f"{name!r} is not in the GC server's library")
    return {"name": name, "units": UNITS, "parameters": params}


# ---- creating ----------------------------------------------------------------


def _settings_space(client, template: str, settings: list[Setting]):
    """The ``MethodSpace`` that writes ``settings``, and its values."""
    from gc_ophyd.method_factory import MethodParameter, MethodSpace

    # One MethodParameter per setting. The value is fixed, so its "bounds"
    # are the value itself; MethodSpace only uses them for its own
    # belt-and-braces check.
    params = [MethodParameter(f"{s.target.kind}_{i}", (s.value, s.value), "",
                              s.target.build()) for i, s in enumerate(settings)]
    values = {p.name: s.value for p, s in zip(params, settings)}
    return MethodSpace(client, template, params), values


def _mismatches(label: str, actual, expected) -> list[str]:
    """Where the read-back ``actual`` differs from the requested ``expected``."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{label}: missing from the read-back"]
        return [p for key in expected
                for p in _mismatches(f"{label}.{key}", actual.get(key), expected[key])]
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            n = len(actual) if isinstance(actual, list) else "no"
            return [f"{label}: {n} entries, asked for {len(expected)}"]
        return [p for i, (a, e) in enumerate(zip(actual, expected))
                for p in _mismatches(f"{label}[{i}]", a, e)]
    if not isinstance(actual, (int, float)) or not math.isclose(
            actual, expected, rel_tol=1e-9, abs_tol=1e-9):
        return [f"{label}: {actual} != {expected}"]
    return []


def _find(items: list, key: str, n: int, group: str):
    for item in items:
        if item.get(key) == n:
            return item.get(group)
    return None


def _verify(edits: dict, readback: dict) -> list[str]:
    """Every requested value against the created method's read-back."""
    problems = []
    if "oven" in edits:
        problems += _mismatches("oven", readback.get("oven"), edits["oven"])
    for e in edits.get("inlet_pressures", []):
        actual = _find(readback.get("inlets", []), "inlet", e["inlet"], "pressure_bar")
        problems += _mismatches(f"inlet {e['inlet']} pressure", actual, e["program"])
    for e in edits.get("inlet_split_ratios", []):
        actual = _find(readback.get("inlets", []), "inlet", e["inlet"], "split_ratio")
        problems += _mismatches(f"inlet {e['inlet']} split ratio", actual, e["split_ratio"])
    for e in edits.get("column_flows", []):
        actual = _find(readback.get("columns", []), "column", e["column"], "flow")
        problems += _mismatches(f"column {e['column']} flow", actual, e["program"])
    for e in edits.get("aux_pressures", []):
        actual = _find(readback.get("aux_pressures", []), "aux", e["aux"], "pressure_bar")
        problems += _mismatches(f"AUX {e['aux']} pressure", actual, e["program"])
    for group in ("valve_events", "gas_sampling_valve", "injection_volume"):
        if group in edits:
            problems += _mismatches(group, readback.get(group), edits[group])
    return problems


def _create_from_programs(client, body: dict) -> None:
    from gc_ophyd.method_factory import MethodVerifyError

    result = client.create_method(body)
    edits = {k: v for k, v in body.items() if k not in ("source", "new_name")}
    name = body["new_name"]
    problems = _verify(edits, result["parameters"])
    if problems:
        raise MethodVerifyError(name, problems)


def create_methods(cfg: MethodCreateConfig, client, svc) -> list[dict]:
    """Create each method from the template; one result per method, in order.

    The guard runs first (the kill switch), then the template must exist. A
    method that fails one of the setup's checks is ``rejected`` (``checks``
    names them) and not sent. A rejection of one method does not stop the
    others: the agent gets every outcome and decides what to do.
    """
    from gc_ophyd.gc_client import MethodCreateRejected, MethodExists
    from gc_ophyd.method_factory import MethodVerifyError

    from .checks import as_created, describe, method_problems

    setup = svc.cfg.setup
    if setup is None:
        raise PlanError("not_configured", "this gateway serves no setup, so its checks are not "
                                          "known; start it with `gc-agent serve <setup>`")
    svc.guard.check(Action(campaign=cfg.campaign, name="method.create",
                           args={"template": cfg.template, "n": len(cfg.methods)}))
    template = read_parameters(client, cfg.template)
    if template is None:
        raise PlanError("no_such_method",
                        f"template {cfg.template!r} is not in the GC server's library")
    results = []
    for m in cfg.methods:
        name = AGENT_PREFIX + m.name
        result = {"name": name}
        if m.set:
            result["set"] = [s.model_dump() for s in m.set]
            try:
                space, values = _settings_space(client, cfg.template, m.set)
                body = space.build_body(values, name)
            except (ValueError, TypeError) as e:     # a ramp the template lacks, say
                result.update(status="rejected", violations=[str(e)])
                results.append(result)
                continue
        else:
            body = {"source": cfg.template, "new_name": name, **m.programs()}
        failed = method_problems(setup, as_created(template, body))
        if failed:                        # nothing is sent to the GC server
            result.update(status="rejected", checks=sorted(failed), violations=describe(failed))
        else:
            try:
                if m.set:
                    space.create_method(values, name)
                else:
                    _create_from_programs(client, body)
                result["status"] = "created"
            except MethodCreateRejected as e:
                result.update(status="rejected", violations=e.violations or [str(e.detail)])
            except MethodExists:
                result["status"] = "exists"
            except MethodVerifyError as e:
                result.update(status="verify_failed", problems=e.problems)
        logger.info("method %s from %s: %s", name, cfg.template, result["status"])
        svc.audit.append("method.create", role="agent", campaign=cfg.campaign,
                         args={"name": name, "template": cfg.template},
                         result={k: v for k, v in result.items() if k != "set"})
        results.append(result)
    return results
