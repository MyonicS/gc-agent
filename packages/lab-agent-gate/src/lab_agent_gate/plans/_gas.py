"""Gas in a plan's own code: set flows and settle, record them, switch them off.

``Gas`` is the config a plan takes; the functions are Bluesky plans a plan
yields from. Limits are the devices' own: ``check_flows`` asks each device
(``check_value``) before anything moves, and the device refuses again on
every ``set``. The runner sets every device the run set back to its safe
value at the end of the run, however it ended.
"""

from __future__ import annotations

import logging

import bluesky.plan_stubs as bps
from pydantic import Field, field_validator

from ..instrument.plan_configs import PlanError, _Strict

logger = logging.getLogger("lab_agent_gate.plans")


class Gas(_Strict):
    """Flows to set, how long to let them settle, and when to switch them off."""

    flows: dict[str, float] = Field(
        min_length=1, description="mL/min by device name (`lab-agent-gate devices`)")
    settle_s: float = Field(ge=0, description="wait this long after setting, before injecting")
    off_after_s: float | None = Field(
        description="null: keep flowing; a number: back to the safe value that many seconds "
                    "after the trigger, while the GC runs")

    @field_validator("off_after_s")
    @classmethod
    def _positive(cls, v):
        if v is not None and not v > 0:
            raise ValueError("off_after_s must be > 0, or null to keep the gas flowing")
        return v


def check_flows(gas: Gas, devices: dict) -> None:
    """Refuse a flow for a device the setup lacks; the device's ``check_value``
    refuses one outside its limits (``LimitError``). Writes nothing."""
    for name, value in gas.flows.items():
        if name not in devices:
            raise PlanError("no_such_device", f"{name!r} is not a device of this setup; "
                                              f"devices: {sorted(devices)}")
        devices[name].check_value(value)


def set_flows(ctx, gas: Gas):
    """Set the flows, then wait ``settle_s``; not once a stop was asked for."""
    yield from ctx.wait(0)
    logger.info("gas: %s mL/min; settling %.0f s",
                ", ".join(f"{name}={value:g}" for name, value in gas.flows.items()), gas.settle_s)
    moves = []
    for name, value in gas.flows.items():
        moves += [ctx.rig.devices[name], value]
    yield from bps.mv(*moves)
    if gas.settle_s:
        yield from ctx.wait(gas.settle_s)


def read_flows(ctx):
    """Read every device of the setup into the run's ``gas`` stream (inside an open run)."""
    yield from bps.trigger_and_read(list(ctx.rig.devices.values()), name="gas")


def off_after(ctx, gas: Gas):
    """Wait ``off_after_s``, then set the flows' devices to their safe values.
    Meant as ``ctx.inject(..., during=off_after(ctx, gas))``."""
    yield from bps.sleep(gas.off_after_s)
    logger.info("gas off: %s", ", ".join(gas.flows))
    moves = []
    for name in gas.flows:
        moves += [ctx.rig.devices[name], ctx.safe_state[name]]
    yield from bps.mv(*moves)
