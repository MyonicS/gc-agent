"""The simulated GC behind the GC server: what ``GCController`` does for the
real one, with each run computed instead of measured (ADR-0015).

``gc_automation.server.RunManager`` drives a controller through a handful
of calls (load a method, start, wait, find the data). This class answers
each of them at once: a run is computed in ``start_run`` and written as
``<data_dir>/<run id>.D/``, which is where the run manager looks for it.

The simulator keeps its own clock: each injection is stamped with it, and
it moves on by the run and the cool-down after it, as Bran's would. So a
campaign's instrument time (the gateway's ``instrument_h``) is what it
would have taken on Bran, though each run returns at once. With a clock
file, the clock is saved after each run and a restart carries on from it
(never earlier than now), so a campaign's clock never goes back.

What a run folder holds:
  result.h5   the ChromStream HDF5 that ``GET /runs/{id}/result`` returns
  truth.json  the model's peaks (true apex, width, area per compound), for a
              benchmark; nothing on the agent's side reads it
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from gc_automation.controller import ChemStationDirs, MethodSwitchError, VialError
from gc_automation.server import PathMap
from gc_automation.status import AvailStatus, Status

from .config import SimConfig
from .method import SplitNotSimulated, conditions, read_parameters
from .result import write_run


class SimController:
    """Stands in for ``GCController``: the same calls, answered by the model.

    :param method_dir: the method library (the server's ``GC_METHOD_DIR``).
    :param cfg: the model's settings.
    :param seed: the first run's seed; run ``n`` since start uses ``(seed, n)``,
        so a fresh server replays a campaign's chromatograms exactly.
    :param clock_file: where the clock is kept across restarts; None: it
        starts at now.
    :param paths: the server's ``PathMap``: requests name folders as Bran's
        ChemStation does, this maps them to the simulator's own.
    """

    start_timeout = 0.0  # a simulated run starts at once

    def __init__(self, method_dir: str, cfg: SimConfig, seed: Optional[int] = None,
                 paths: Optional[PathMap] = None, clock_file: Optional[Path] = None) -> None:
        self.method_dir = method_dir
        self.cfg = cfg
        self.seed = cfg.seed if seed is None else seed
        self.paths = paths or PathMap()
        self.runs_started = 0
        self.clock = pd.Timestamp.now(tz="UTC").tz_localize(None).floor("s")
        self.clock_file = clock_file
        if clock_file is not None and clock_file.exists():
            self.clock = max(self.clock, pd.Timestamp(clock_file.read_text().strip()))
        self._name: Optional[str] = None
        self._parameters: Optional[dict] = None

    def status(self) -> Status:
        return AvailStatus.PRERUN

    def chemstation_dirs(self) -> ChemStationDirs:
        return ChemStationDirs(method_dir=self.method_dir, sequence_dir="", data_dirs=[])

    def switch_method(self, name: str, method_dir: Optional[str] = None) -> None:
        """Load a method from the library; refuses one the simulator cannot run.

        :raises MethodSwitchError: the method is not in the library (as the real GC),
            or has no length.
        :raises ValvesNotSimulated: V3 opens more than one window, or never closes it.
        :raises SplitNotSimulated: inlet 1's split ratio is not ``cfg.split_ratio``.
            The limits file refuses an edit to another one, but not a library
            method that already has it.
        """
        try:
            library = self.paths.local(method_dir) if method_dir else self.method_dir
            parameters = read_parameters(library, name)
        except (FileNotFoundError, ValueError) as exc:
            raise MethodSwitchError(str(exc)) from exc
        cond = conditions(parameters)  # refuses valves it cannot simulate before the run starts
        if cond.split_ratio != self.cfg.split_ratio:
            raise SplitNotSimulated(
                f"method {name!r} has split ratio {cond.split_ratio:g} on inlet 1: the simulated on-line GC "
                f"runs at {self.cfg.split_ratio:g} only. Create it again with split ratio {self.cfg.split_ratio:g}.")
        if cond.run_length <= 0:
            raise MethodSwitchError(f"method {name!r} ends at 0 min: its oven program has no length")
        self._name, self._parameters = name, parameters

    def set_vial(self, vial: int) -> None:
        raise VialError("the simulated on-line GC injects with its gas-sampling valve; it has no vials")

    def current_method(self) -> str:
        return self._name or ""

    def start_run(self, data_dir: str, data_file_name: str) -> None:
        """Compute the run and write it, before returning."""
        if self._parameters is None:
            raise MethodSwitchError("no method loaded")
        rng = np.random.default_rng([self.seed, self.runs_started])
        self.runs_started += 1
        cond = conditions(self._parameters)
        folder = Path(self.paths.local(data_dir)) / f"{data_file_name}.D"
        write_run(folder, data_file_name, self._name, cond, self.cfg, rng, self.clock)
        end_temp = float(cond.oven.at(np.array([cond.run_length]))[0])
        cooling = self.cfg.cycle.base_min + self.cfg.cycle.per_c_min * max(end_temp - cond.oven.initial, 0.0)
        # Ready again once the oven has cooled and the valve cycle has ended.
        busy = max(cond.run_length + cooling, cond.valve_cycle)
        self.clock += pd.Timedelta(minutes=busy)
        if self.clock_file is not None:
            self.clock_file.write_text(self.clock.isoformat() + "\n")

    def stop_run(self) -> None:
        pass  # a simulated run is over before it could be stopped

    def last_error(self) -> str:
        return ""

    def wait_until_started(self, timeout: Optional[float] = None) -> bool:
        return True

    def wait_until_acquired(self, timeout: float, poll: Optional[float] = None) -> bool:
        return True

    def wait_until_done(self, timeout: float, poll: Optional[float] = None) -> bool:
        return True


def result_bytes(data_path: str, name: str) -> bytes:
    """The ``/result`` payload of a simulated run (``create_app``'s ``to_hdf5``)."""
    return (Path(data_path) / "result.h5").read_bytes()
