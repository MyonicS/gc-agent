"""Typed views of the editable GC method parameter groups.

Only the parameters exposed here can be changed programmatically; everything
else in a method stays exactly as in the source template (see ``editor.py``).
Future editable groups (inlet, detector, ...) become sibling dataclasses.

Units: temperatures in °C, times in minutes, ramp rates per minute, flows in
mL/min, pressures in bar (pressure ramps in bar/min). The method XML stores
pressure as bar × 1e6; the editor converts where it reads and writes the XML
(``editor.PRESSURE_XML_PER_BAR``), so nothing above it sees that unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TempRamp:
    """One oven temperature ramp segment (``<Ramp>`` in the method XML)."""

    rate: float  # °C/min ("Rate")
    final_temp: float  # °C ("Next")
    hold_time: float  # min ("HoldTime")


@dataclass
class OvenProgram:
    """The oven temperature program (``<Temperature>`` under ``<Oven>``)."""

    initial_temp: float  # °C ("InitialValue")
    initial_hold: float  # min ("InitialHoldTime")
    ramps: list[TempRamp] = field(default_factory=list)

    def runtime_minutes(self) -> float:
        """Total method runtime implied by this program.

        Same formula (and float evaluation order) as the instrument software:
        ``initial_hold + Σ((final − prev)/rate + hold)`` with ``prev`` starting
        at ``initial_temp``.
        """
        total = self.initial_hold
        prev = self.initial_temp
        for ramp in self.ramps:
            total += (ramp.final_temp - prev) / ramp.rate + ramp.hold_time
            prev = ramp.final_temp
        return total


@dataclass
class ProgramRamp:
    """One ramp segment of a generic Setpoints program (``<Ramp>``)."""

    rate: float  # units/min ("Rate")
    final_value: float  # ("Next")
    hold_time: float  # min ("HoldTime")


@dataclass
class RampedProgram:
    """A generic Setpoints program: column ``<Flow>`` or inlet ``<Pressure>``.

    Same XML schema as the oven's ``<Temperature>``. Which of the flow/pressure
    pair is the real setpoint (vs. a software-derived value) depends on the
    column's control mode — see ``method_formats.md``. Constant-mode programs
    have no ramps.
    """

    initial_value: float  # mL/min for Flow, bar for Pressure ("InitialValue")
    initial_hold: float  # min ("InitialHoldTime")
    ramps: list[ProgramRamp] = field(default_factory=list)


@dataclass
class ValveEvent:
    """One run-time valve actuation (``<PersistentRuntimeEvents Type="RTE_VALVE">``)."""

    time: float  # min into the run ("RunTime")
    position: int  # valve number ("Position")
    value: int  # 0 = off, 1 = on ("Value")


@dataclass
class GasSamplingValve:
    """The gas-sampling valve's LOAD/INJECT cycle (``<GasSamplingValve>``).

    A repeating two-phase cycle, not a single actuation: the valve holds LOAD
    (loop flushed by the sample stream) for ``load_time``, switches to INJECT
    (loop swept onto the column — this is the injection) for ``inject_time``,
    then returns to LOAD.
    """

    load_time: float  # min held in LOAD before switching to INJECT ("LoadTime")
    inject_time: float  # min held in INJECT before switching back to LOAD ("InjectTime")
