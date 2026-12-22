"""``data.h5``: one campaign's measurements in one HDF5 file.

`gc-agent export` writes it (export.py); ``injections()`` and ``trace()``
read it when ``$LAB_AGENT_GATE_DATA`` names it (analysis.py), so a
campaign's own scripts run on it, off the box. The layout::

    /                               attrs: format, campaign, title, setup, tiled_uri,
                                    tiled_node, exported_at, code
    /injections/<column>            the injection table, one 1-D dataset per column
    /traces/<uid>/<channel>/<row>/  retention_time, signal (float64, shuffle + gzip 9, one chunk);
                                    attrs: the trace's metadata
    /runs/<uid>                     attrs: start, stop (the Bluesky documents, JSON text)
    /runs/<uid>/<stream>/<column>   each event stream's table
    /results/peaks/<column>         peaks.csv and assignments.csv, as checked
    /results/assignments/<column>

**A table** is a group with one dataset per column, so MATLAB and R read it
as well as Python. The group's ``columns`` attr gives their order; each
dataset's ``kind`` how to read it back:
- ``number``: the numbers as they are (missing ones NaN);
- ``text``: UTF-8 strings, a missing value as the empty string;
- ``time``: ISO 8601 text in UTC, a missing value as the empty string.

Read back, an empty text is missing (NaN, NaT), as an empty cell is in the
CSV cache the table comes from.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

FORMAT = "gc-agent campaign 1"
TEXT = h5py.string_dtype("utf-8")


class DataFileError(ValueError):
    pass


# ---- tables -------------------------------------------------------------------------------------

def write_table(group: h5py.Group, table: pd.DataFrame) -> None:
    """``table`` into ``group``, one dataset per column (layout above)."""
    names = [str(c) for c in table.columns]
    bad = [n for n in names if "/" in n or n in ("", ".", "..")]
    if bad:
        raise DataFileError(f"column name(s) that can't be a dataset's name: {bad}")
    group.attrs["columns"] = json.dumps(names)
    for name, column in zip(names, table.columns):
        values = table[column]
        if isinstance(values.dtype, pd.DatetimeTZDtype) or pd.api.types.is_datetime64_dtype(values):
            utc = pd.to_datetime(values, utc=True)
            data = np.array(["" if pd.isna(t) else t.isoformat() for t in utc], dtype=object)
            group.create_dataset(name, data=data, dtype=TEXT).attrs["kind"] = "time"
        elif pd.api.types.is_bool_dtype(values) or pd.api.types.is_numeric_dtype(values):
            group.create_dataset(name, data=values.to_numpy()).attrs["kind"] = "number"
        else:
            data = np.array([_text(v) for v in values], dtype=object)
            group.create_dataset(name, data=data, dtype=TEXT).attrs["kind"] = "text"


def _text(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, np.ndarray):
        value = value.tolist()
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, default=str)
    return str(value)


def read_table(group: h5py.Group) -> pd.DataFrame:
    """A table written by ``write_table``, in its column order."""
    names = json.loads(group.attrs["columns"])
    columns = {}
    for name in names:
        dataset = group[name]
        kind = dataset.attrs["kind"]
        if kind == "number":
            columns[name] = dataset[()]
        else:
            text = pd.Series([v if v else np.nan for v in dataset.asstr()[()]], dtype=object)
            columns[name] = (pd.to_datetime(text, utc=True, format="ISO8601") if kind == "time"
                             else text)
    return pd.DataFrame(columns, columns=names)


# ---- traces -------------------------------------------------------------------------------------

def trace_key(uid: str, channel: str, row: int) -> str:
    """A trace's group in the file: ``traces/<uid>/<channel>/<row:05d>``."""
    return f"traces/{uid}/{channel}/{int(row):05d}"


def write_trace(f: h5py.File, uid: str, channel: str, row: int, retention_time, signal,
                metadata: dict) -> None:
    group = f.create_group(trace_key(uid, channel, row))
    _write_compressed(group, "retention_time", np.asarray(retention_time, float))
    _write_compressed(group, "signal", np.asarray(signal, float))
    for key, value in metadata.items():
        if isinstance(value, np.generic):
            value = value.item()
        if value is not None:
            group.attrs[key] = value if isinstance(value, (int, float, str)) else _text(value)


def _write_compressed(group: h5py.Group, name: str, data: np.ndarray) -> None:
    """``data`` losslessly compressed: shuffle then gzip level 9, the filters
    every HDF5 reader has (MATLAB, R, h5py without plugins). One chunk for
    the whole trace compresses best: retention times about 2.3x smaller
    than with h5py's own chunks. An empty trace can't be chunked."""
    if data.size == 0:
        group.create_dataset(name, data=data)
        return
    group.create_dataset(name, data=data, chunks=data.shape, compression="gzip",
                         compression_opts=9, shuffle=True)


def read_trace(path: Path, key: str) -> tuple[np.ndarray, np.ndarray]:
    with h5py.File(path, "r") as f:
        group = f[key]
        return group["retention_time"][()], group["signal"][()]


# ---- the whole file ------------------------------------------------------------------------------

def open_checked(path: Path) -> h5py.File:
    """The file, read-only; refused if it isn't a campaign's data.h5."""
    f = h5py.File(path, "r")
    if f.attrs.get("format") != FORMAT:
        f.close()
        raise DataFileError(f"{path}: not a campaign's data.h5 (format {FORMAT!r})")
    return f


def read_injections(path: Path, campaign: str | None, setup: str | None) -> pd.DataFrame:
    """The injection table as ``injections()`` gives it; ``trace_path`` is
    each trace's key in the file. Refused when the file is another campaign's
    or another setup's."""
    with open_checked(path) as f:
        has, on = f.attrs["campaign"], f.attrs["setup"]
        if campaign is not None and campaign != has:
            raise DataFileError(f"{path} is campaign {has!r}, not {campaign!r}")
        if setup is not None and setup != on:
            raise DataFileError(f"{path} is from setup {on!r}, not {setup!r}")
        return read_table(f["injections"])
