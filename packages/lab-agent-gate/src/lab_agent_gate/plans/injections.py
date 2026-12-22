"""`injections`: one injection per entry, in order, each with its own gas if it says so."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from ..instrument.plan_configs import _Strict, plain_name
from ._gas import Gas, check_flows, off_after, read_flows, set_flows
from .base import Plan, PlanConfig, RunContext


class Injection(_Strict):
    method: str
    vial: int | None = Field(None, ge=1, description="autosampler vial; only on a GC that has one")
    gas: Gas | None = Field(None, description="flows to set before this injection; without "
                                              "it, the gas stays as it is")
    injection_type: Literal["sample", "blank", "sentinel", "standard"] | None = Field(
        None, description="what this injection is: sample, blank, sentinel (a repeat that "
                          "checks for drift) or standard; recorded with the run")

    @field_validator("method")
    @classmethod
    def _plain(cls, v):
        return plain_name(v)


class Injections(Plan):
    """One injection per entry, in order.

    Each entry names a method that already exists on the GC server and, on a
    GC with an autosampler, the vial to inject from. Repeats are fine; up to
    500 entries. One injection is a blank or a single check; several are a
    screen or a series.

    Each entry first waits until the GC is ready: its previous run's data
    comes back as soon as that run's acquisition ends, while the oven may
    still cool down for minutes.

    An entry with `gas` sets those flows (by device name, inside each
    device's limits: `lab-agent-gate devices`), waits `settle_s`, records the
    flows, then injects. `off_after_s` switches those flows back to their
    safe value that long after the trigger, while the GC runs; null keeps
    them flowing into the next entries. An entry without `gas` changes
    nothing. At the end of the run every device the run set goes back to
    its safe value.

    `injection_type` (sample, blank, sentinel, standard) changes nothing on
    the instrument; it is recorded with the run, for the injection table.
    """

    name = "injections"

    class Config(PlanConfig):
        injections: list[Injection] = Field(min_length=1, max_length=500)

    # Without gas, so they fit every setup; gas examples are in devices/mfc.md.
    examples = [
        {"campaign": "C1", "label": "blank",
         "injections": [{"method": "M_A", "injection_type": "blank"}]},
        {"campaign": "C1", "label": "screen",
         "injections": [{"method": "M_A", "injection_type": "sample"},
                        {"method": "M_B", "injection_type": "sample"},
                        {"method": "M_A", "injection_type": "sentinel"}]},
    ]

    def methods(self, cfg) -> list[str]:
        return [i.method for i in cfg.injections]

    def vials(self, cfg) -> list[int | None]:
        return [i.vial for i in cfg.injections]

    def settles(self, cfg) -> list[float]:
        return [i.gas.settle_s if i.gas is not None else 0.0 for i in cfg.injections]

    def check_rig(self, rig, cfg) -> None:
        for entry in cfg.injections:
            if entry.gas is not None:
                check_flows(entry.gas, rig.devices)

    def run(self, ctx: RunContext, cfg):
        uid = yield from ctx.open_run({
            "plan_name": self.name,
            "injections": [i.model_dump() for i in cfg.injections]})
        for entry in cfg.injections:
            # Before the gas: settle_s and off_after_s count from a ready GC.
            yield from ctx.wait_for_gc()
            during = None
            if entry.gas is not None:
                yield from set_flows(ctx, entry.gas)
                yield from read_flows(ctx)
                if entry.gas.off_after_s is not None:
                    during = off_after(ctx, entry.gas)
            yield from ctx.inject(entry.method, vial=entry.vial, during=during)
        yield from ctx.close_run()
        return uid
