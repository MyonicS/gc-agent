"""What a plan is: its name, its config, and its Bluesky plan.

A plan is ordinary Bluesky code (ADR-0013). It gets a ``RunContext`` and
yields messages: it opens its run, sets what it sets (gas: ``plans/_gas.py``),
injects with ``ctx.inject`` and closes its run. The runner
(``instrument/runner.py``) does everything around it: the checks before the
run, the kill switch while it runs (``KillWatcher``), the devices back to
their safe values afterwards, and the records.

**Inject only through ``ctx.inject``.** It is where the runner's check before
each injection runs (``plan stop``, the kill switch, the audit). A plan that
triggers the GC itself skips that check; the kill switch still aborts it.

Adding a plan for the agent: one module in this package with one ``Plan``
subclass, and its name in the ``plans:`` list of each setup that offers it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar

import bluesky.plan_stubs as bps

from ..instrument.plan_configs import PlanError, _RunConfig
from ..safety.guard import Refused

logger = logging.getLogger("lab_agent_gate.plans")

GC_READY_POLL_S = 10.0   # how often a plan waiting for the GC asks again; tests shorten it
STOP_POLL_S = 1.0        # how often a plan that waits before an injection looks for a stop


class PlanConfig(_RunConfig):
    """A plan's own keys; ``campaign`` and ``label`` are every run's."""


@dataclass
class RunContext:
    """What a plan runs with: the built rig, its run's metadata, its records.

    ``rig`` holds the devices: ``rig.gc``, and ``rig.devices`` (the setup's
    other devices, by name). ``safe_state`` is each of those devices' safe
    value. ``md`` goes into the start document of the plan's run. ``run``
    collects what the sidecar records. ``before_injection`` is the runner's
    check before each injection; it raises ``Refused``, as does
    ``refuse_if_stopped`` when a stop was asked for. ``check_method(name,
    parameters)`` is the setup's checks on the method the GC device read for
    that injection; it raises ``PlanError``. ``gc_wait_s`` is how long
    ``wait_for_gc`` waits at most: twice the GC server's run timeout plus a
    minute, as the GC device's own backstop.
    """

    rig: Any
    md: dict
    run: Any
    expected_injection_s: float
    safe_state: dict[str, float]
    before_injection: Callable[[str], None]     # given the injection's method
    refuse_if_stopped: Callable[[], None]
    check_method: Callable[[str, dict], None]
    gc_wait_s: float = 1860.0

    def open_run(self, md: dict | None = None):
        """Open the plan's run, with the runner's metadata."""
        uid = yield from bps.open_run({**self.md, **(md or {})})
        self.rig.gc.set_campaign(uid)
        return uid

    def close_run(self):
        return (yield from bps.close_run())

    def wait(self, seconds: float):
        """Wait before an injection (the gas settling, the GC cooling down). A
        stop (``plan stop``) ends the plan here: nothing was injected yet."""
        deadline = time.monotonic() + seconds
        while True:
            try:
                self.refuse_if_stopped()
            except Refused as refusal:
                yield from bps.close_run(exit_status="abort", reason=str(refusal))
                raise
            left = deadline - time.monotonic()
            if left <= 0:
                return
            yield from bps.sleep(min(left, STOP_POLL_S))

    def wait_for_gc(self):
        """Wait until the GC can take an injection: its server is not busy.

        A GC run is done once its data is out, while the GC may still get
        ready again (the oven cooling down, up to minutes). Call this before
        an injection's gas, so that ``settle_s`` and ``off_after_s`` count
        from a GC that injects at once. The kill switch and a stop end the
        waits at once. After ``gc_wait_s`` the run is closed as
        aborted (``gc_not_ready``).
        """
        gc = self.rig.gc
        if gc.ready():
            return
        logger.info("waiting for the GC to be ready (its last run's oven cooling down)")
        deadline = time.monotonic() + self.gc_wait_s
        while not gc.ready():
            if time.monotonic() > deadline:
                refusal = PlanError("gc_not_ready",
                                    f"the GC server was still busy after {self.gc_wait_s:.0f} s")
                yield from bps.close_run(exit_status="abort", reason=str(refusal))
                raise refusal
            yield from self.wait(GC_READY_POLL_S)
        logger.info("the GC is ready")

    def inject(self, method: str, *, vial: int | None = None, during=None):
        """One injection of ``method`` (from ``vial``, on a GC with an
        autosampler) -> one ``primary`` event.

        First the runner's check, then the setup's checks on the method as
        the GC device read it for this injection; a refusal closes the run
        as aborted and ends the plan. Then the GC is triggered, ``during`` (a
        Bluesky plan, e.g. gas off after 120 s) runs while the GC runs, and
        the injection is read once the GC is done. It waits for the GC first
        (``wait_for_gc``); a plan that sets gas calls that before its gas.
        """
        gc = self.rig.gc
        yield from self.wait_for_gc()
        try:
            self.before_injection(method)
            gc.set_vial(vial)
            gc.set_method(method)          # reads the method's parameters from the GC server
            self.check_method(method, gc.method_parameters)
        except (Refused, PlanError) as refusal:
            yield from bps.close_run(exit_status="abort", reason=str(refusal))
            raise
        n = len(self.run.injections) + 1
        logger.info("injection %d: method %s%s", n, method, f", vial {vial}" if vial else "")
        status = yield from bps.trigger(gc, group=f"inject-{n}")
        # After an abort, the run waits on this before it ends: the GC
        # finishes its method and its worker writes the raw rows (runner.py).
        self.run.last_trigger = (n, status)
        if during is not None:
            yield from during
        yield from bps.wait(group=f"inject-{n}")
        yield from bps.create("primary")
        reading = yield from bps.read(gc)
        yield from bps.save()
        logger.info("injection %d done: row_key=%s run_id=%s", n,
                    _value(reading, gc, "row_key"), _value(reading, gc, "run_id"))


def _value(reading: dict, gc, key: str):
    entry = (reading or {}).get(f"{gc.name}_{key}")
    return entry["value"] if entry else None


class Plan:
    """One plan the agent can choose. Subclass it in a module of its own.

    The class docstring is what the agent reads (``plan describe``); its
    first line is the one-line summary (``plan list``).
    """

    name: ClassVar[str]
    Config: ClassVar[type[PlanConfig]]
    # Valid configs, for the docs and the tests.
    examples: ClassVar[list[dict]]

    def methods(self, cfg) -> list[str]:
        """Every GC method the run uses; checked on the GC server before it starts."""
        raise NotImplementedError

    def vials(self, cfg) -> list[int | None]:
        """The vial of each injection (None: no vial); checked against the GC server's."""
        raise NotImplementedError

    def settles(self, cfg) -> list[float]:
        """How long the plan waits before each injection (its gas settling), in
        seconds; only the run card's estimate of the end uses it. No wait by default."""
        return [0.0] * len(self.methods(cfg))

    def check(self, cfg, svc) -> None:
        """Refuse (``PlanError``) what the config and the gateway's records can
        tell, before anything is built."""

    def check_rig(self, rig, cfg) -> None:
        """Refuse what only the built rig can tell. Nothing has moved yet: call
        each setpoint's ``device.check_value(value)`` here, and the run is
        refused (``limit``) before anything moves."""

    def run(self, ctx: RunContext, cfg):
        """The Bluesky plan: open a run, inject, close it."""
        raise NotImplementedError

    def summary(self, ctx: RunContext, cfg) -> dict:
        """Extra keys for the result the agent gets (and the sidecar)."""
        return {}

    def record(self, ctx: RunContext, cfg) -> dict:
        """Extra keys for the sidecar only."""
        return {}
