"""Round-trip test for the HDF5 serialization we own (real ChromStream).

The `.D` parsing itself is ChromStream's responsibility (tested there); here we
only verify `experiment_to_hdf5_bytes` produces bytes that ChromStream's reader
loads back with the traces intact.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from gc_automation.parsing import experiment_to_hdf5_bytes

cs = pytest.importorskip("chromstream")


def _synthetic_experiment(name: str):  # type: ignore[no-untyped-def]
    import numpy as np
    import pandas as pd

    df = pd.DataFrame({"time": np.linspace(0, 1, 16), "signal": np.arange(16.0)})
    chrom = cs.Chromatogram(
        df,
        pd.Timestamp("2026-07-02T10:00:00"),
        {"channel": "FID", "time_unit": "min", "Signal Unit": "pA"},
        "FID",
        None,
    )
    exp = cs.Experiment(name=name)
    exp.add_chromatogram(chrom)
    return exp


def test_experiment_to_hdf5_bytes_roundtrips() -> None:
    exp = _synthetic_experiment("rt-run")
    payload = experiment_to_hdf5_bytes(exp)
    assert isinstance(payload, bytes) and len(payload) > 0

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "out.h5"
        p.write_bytes(payload)
        reloaded = cs.parse_experiment_hdf5(p)

    assert reloaded.name == "rt-run"
    assert reloaded.channel_names == ["FID"]
    assert len(reloaded.channels["FID"].chromatograms[0].data) == 16
