"""The GC: its device, its method library and its autosampler vials.

The device file in the setup holds hardware only; the Tiled access (the
instance), the data folder (the campaign) and the vial (each injection) are
applied here and by ``RunContext.inject``. The GC server is the authority
on vials (``GC_ALS_VIALS``, reported by ``/health``). The kill switch does
not stop a GC run in progress, so the GC has no safe value.
"""

from __future__ import annotations

import logging

from .plan_configs import PlanError

logger = logging.getLogger("lab_agent_gate.runner")


def server_vials(base_url: str, *, transport=None) -> list[int] | None:
    """The vials the GC server accepts (``/health``'s ``als_vials``); None: no autosampler."""
    import httpx

    with httpx.Client(base_url=base_url, transport=transport, timeout=30) as http:
        r = http.get("/health")
    r.raise_for_status()
    return r.json().get("als_vials")


def load_gc(gcfg, campaign: str):
    """The GC device of the setup, writing to the instance's Tiled under ``campaign``."""
    from .devices import load_device

    if not gcfg.tiled_uri or gcfg.tiled_writer_key_file is None:
        raise PlanError("not_configured", "the instance needs LAB_AGENT_GATE_TILED_URI and "
                                          "LAB_AGENT_GATE_TILED_WRITER_KEY_FILE")
    return load_device(gcfg.gc_device_file, tiled_uri=gcfg.tiled_uri,
                       tiled_api_key_file=str(gcfg.tiled_writer_key_file),
                       experiment_name=campaign)


def check_gc(plan, cfg, rig, setup) -> dict[str, dict]:
    """Every method the run names exists on the GC server and passes the
    setup's checks; each vial is one of the GC server's vials. Returns each
    method's parameters (its read-back), by name."""
    read_backs = _check_methods_exist(plan.methods(cfg), rig)
    for name, method in read_backs.items():
        check_method(setup, name, method)
    _check_vials(plan.vials(cfg), rig.als_vials)
    return read_backs


def run_seconds(method: dict) -> float | None:
    """A method's run length from its oven program (ChemStation's own
    formula), in seconds; None when the read-back has no readable program.
    Only the run card's estimate uses it (``eta.py``)."""
    from .checks import Unreadable, oven_program

    try:
        return oven_program(method).runtime_minutes() * 60
    except (KeyError, TypeError, Unreadable, ZeroDivisionError):
        return None


def check_method(setup, name: str, method: dict) -> None:
    """Refuse (``method_check``) a method that fails one of the setup's checks
    (``checks.py``): in step 7, and before each injection on the values the
    GC device read for it."""
    from .checks import describe, method_problems

    failed = method_problems(setup, method)
    if failed:
        raise PlanError("method_check", f"method {name!r} fails the setup's checks: "
                                        + "; ".join(describe(failed)))


def _check_methods_exist(methods: list[str], rig) -> dict[str, dict]:
    """Every method the plan names exists and its parameters can be read;
    returns each one's parameters (its read-back).

    The same request the detector makes before each injection, so a method
    that passes here also passes there.
    """
    from .methods import read_parameters

    names = sorted(set(methods))
    missing, unreadable = [], []
    read_backs = {}
    for name in names:
        try:
            method = read_parameters(rig.methods, name)
        except PlanError:
            unreadable.append(name)
            continue
        if method is None:
            missing.append(name)
        else:
            read_backs[name] = method
    if missing:
        raise PlanError("no_such_method", f"not in the GC server's library: {missing}")
    if unreadable:
        raise PlanError("method_unreadable",
                        f"the GC server cannot read the parameters of {unreadable}, so "
                        "plans cannot use them; `method show NAME` tells which methods work")
    logger.info("methods present on the GC server: %s", ", ".join(names))
    return read_backs


def _check_vials(vials: list[int | None], allowed: list[int] | None) -> None:
    """Each injection's vial against the GC server's."""
    named = sorted({v for v in vials if v is not None})
    if allowed is None:
        if named:
            raise PlanError("no_autosampler",
                            f"this GC has no autosampler; remove the vials {named}")
        return
    if any(v is None for v in vials):
        raise PlanError("vial_required",
                        f"this GC injects from its autosampler: name a vial for every "
                        f"injection, one of {allowed}")
    outside = [v for v in named if v not in allowed]
    if outside:
        raise PlanError("no_such_vial", f"vials {outside} are not among the GC's {allowed}")
