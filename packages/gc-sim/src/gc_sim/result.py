"""A simulated run as Bran's server returns a real one: a ChromStream
``Experiment`` with one chromatogram per channel, as HDF5."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import chromstream as cs
import numpy as np
import pandas as pd

from gc_automation.parsing import experiment_to_hdf5_bytes

from .config import SimConfig
from .method import Conditions
from .traces import CHANNELS, Simulated, simulate

INSTRUMENT = "Simulated on-line GC (gc-sim)"


def experiment(sim: Simulated, name: str, method: str, injected: pd.Timestamp) -> cs.Experiment:
    """The ChromStream ``Experiment`` of one simulated injection, laid out like
    one parsed from an Agilent ``.D`` (columns ``Time`` and ``Signal``)."""
    exp = cs.Experiment(name=name)
    for channel, unit in CHANNELS.items():
        exp.add_chromatogram(cs.Chromatogram(
            data=pd.DataFrame({"Time": sim.time, "Signal": sim.signals[channel]}),
            injection_time=injected,
            metadata={"time_unit": "min", "Signal Unit": unit, "Method Name": method,
                      "Instrument": INSTRUMENT},
            channel=channel,
            path=None,
        ))
    return exp


def write_run(folder: Path, name: str, method: str, cond: Conditions, cfg: SimConfig,
              rng: np.random.Generator, injected: pd.Timestamp) -> Simulated:
    """Simulate one injection and write ``result.h5`` and ``truth.json`` into ``folder``."""
    sim = simulate(cond, cfg, rng)
    folder.mkdir(parents=True)
    (folder / "result.h5").write_bytes(experiment_to_hdf5_bytes(experiment(sim, name, method, injected)))
    truth = {"method": method, "run_length_min": cond.run_length,
             "peaks": [asdict(p) for p in sim.peaks]}
    (folder / "truth.json").write_text(json.dumps(truth, indent=1))
    return sim
