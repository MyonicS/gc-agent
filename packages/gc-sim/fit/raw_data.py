"""Read the raw data, ``data/gc-sim-fit-data.h5`` (its layout: ``data/README.md``)."""

from __future__ import annotations

import json

import h5py
import numpy as np
import pandas as pd

from paths import RAW


def table(name: str) -> pd.DataFrame:
    """A table of the file, e.g. ``december/injections``."""
    with h5py.File(RAW) as f:
        group = f[name]
        columns = {}
        for column in json.loads(group.attrs["columns"]):
            values = group[column]
            columns[column] = (values[()] if values.attrs["kind"] == "number"
                               else [v or np.nan for v in values.asstr()[()]])
    return pd.DataFrame(columns)


def trace(period: str, uid: str, row: int, channel: str) -> tuple[np.ndarray, np.ndarray]:
    """One injection's chromatogram: its retention times (min) and signal."""
    with h5py.File(RAW) as f:
        group = f[f"{period}/traces/{uid}/{channel}/{int(row):05d}"]
        return group["retention_time"][()], group["signal"][()]
