"""What the simulator needs from a method: its programs as functions of time.

Read from the method read-back (``GET /methods/{name}/parameters``, the same
dict the GC device stores with every trace in Tiled), so the simulator runs
exactly what the agent sees.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

V3 = 3  # the molsieve valve's position (setups/bran/gc/references/plumbing.md)
AUX3 = 3  # the AUX channel that sweeps the molsieve (or the bypass line, during the window)
# Read-backs from before the GC server listed the AUX pressures (Bran's
# round 2) ran on the templates' AUX 3, 0.8 bar.
AUX3_DEFAULT_BAR = 0.8


class ValvesNotSimulated(Exception):
    """The method switches V3 in a way the simulator does not model: at most
    one window (OFF, then ON again)."""


class SplitNotSimulated(Exception):
    """The method's split ratio is not the one the simulated GC runs at
    (``SimConfig.split_ratio``)."""


@dataclass(frozen=True)
class Program:
    """A setpoint program: an initial value and hold, then ramps with holds.

    The same shape for the oven (°C) and a pressure (bar); after its last
    segment it holds the final value.
    """

    initial: float
    initial_hold: float
    ramps: tuple[tuple[float, float, float], ...]  # (rate per min, final, hold min)

    def length(self) -> float:
        """Minutes until the last hold ends."""
        total, prev = self.initial_hold, self.initial
        for rate, final, hold in self.ramps:
            total += abs(final - prev) / rate + hold
            prev = final
        return total

    def at(self, t: np.ndarray) -> np.ndarray:
        """The setpoint at each time ``t`` (min)."""
        times, values = [0.0, self.initial_hold], [self.initial, self.initial]
        prev = self.initial
        for rate, final, hold in self.ramps:
            times.append(times[-1] + abs(final - prev) / rate)
            values.append(final)
            times.append(times[-1] + hold)
            values.append(final)
            prev = final
        return np.interp(t, times, values)


@dataclass(frozen=True)
class Conditions:
    """One method, as the simulator sees it."""

    oven: Program  # °C
    pressure: Program  # inlet 1, bar (gauge)
    split_ratio: float
    # The gas-sampling valve: LOAD before the run, INJECT from the run's start
    # (the injection) for inject_time, then back to LOAD, which backflushes
    # Col1 to vent. Bran's unretained peak (He) puts the injection at the run's
    # start, not at load_time (docs/model.md).
    load_time: float
    inject_time: float
    # AUX 3, bar (gauge): the molsieve's carrier while V3 is ON, the bypass
    # line's during the window
    aux: Program = Program(AUX3_DEFAULT_BAR, 0.0, ())
    # V3 OFF from the first time to the second (min): Plot-Q's outflow goes
    # onto the molsieve; None: bypass mode throughout
    window: tuple[float, float] | None = None

    @property
    def run_length(self) -> float:
        """The data ends with the oven program, even when the valve cycle is longer."""
        return self.oven.length()

    @property
    def valve_cycle(self) -> float:
        """The GC is not ready for the next run before this has ended (min)."""
        return self.load_time + self.inject_time


def _program(d: dict, initial: str, final: str) -> Program:
    return Program(
        initial=float(d[initial]),
        initial_hold=float(d["initial_hold"]),
        ramps=tuple((float(r["rate"]), float(r[final]), float(r["hold_time"])) for r in d["ramps"]),
    )


def _window(valve_events: list[dict]) -> tuple[float, float] | None:
    """V3's window: one OFF, then one ON. Before its first event V3 is in its
    initial state, taken as ON, as the GC server's window rule requires on
    Bran (the read-back lists it, as ``valves[].initial_state``; not read here)."""
    events = sorted((float(e["time"]), int(e["value"])) for e in valve_events if e["position"] == V3)
    flips, state = [], 1
    for t, value in events:
        if value != state:
            flips.append(t)
            state = value
    if not flips:
        return None
    if len(flips) != 2:
        raise ValvesNotSimulated(f"V3 switches at {flips} min: the simulator models one window "
                                 "(one OFF, then one ON)")
    return flips[0], flips[1]


def conditions(parameters: dict) -> Conditions:
    """The simulator's view of a method read-back.

    :raises ValvesNotSimulated: V3 opens more than one window, or never closes it.
    """
    inlet = parameters["inlets"][0]
    gsv = parameters["gas_sampling_valve"]
    aux = [a["pressure_bar"] for a in parameters.get("aux_pressures", []) if a["aux"] == AUX3]
    return Conditions(
        oven=_program(parameters["oven"], "initial_temp", "final_temp"),
        pressure=_program(inlet["pressure_bar"], "initial_value", "final_value"),
        split_ratio=float(inlet["split_ratio"]),
        load_time=float(gsv["load_time"]),
        inject_time=float(gsv["inject_time"]),
        aux=_program(aux[0], "initial_value", "final_value") if aux else Program(AUX3_DEFAULT_BAR, 0.0, ()),
        window=_window(parameters["valve_events"]),
    )


def read_parameters(method_dir: str | Path, name: str) -> dict:
    """The read-back of a method in the library, as ``GET /methods/{name}/parameters`` gives it."""
    from gc_automation.methods import GCMethod
    from gc_automation.server import method_parameters

    library = Path(method_dir)
    for path in (library / f"{name}.M", library / f"{name}.amx"):
        if path.exists():
            return method_parameters(GCMethod.load(path))
    raise FileNotFoundError(f"method {name!r} not found in {library}")
