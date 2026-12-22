"""The tools every campaign shares (docs/agentic_GC_model_guided.md §4).

- ``injections()`` and ``trace()``: the campaign's injections as one table (§4.1).
- ``check_peaks()``, ``check_assignments()`` and ``processing_hash()``: the
  fixed formats of ``peaks.csv`` and ``assignments.csv``, and the check that
  refuses a file that breaks them (§4.2).

**The injection table.** One row per injection and channel: the run and its plan, the plan's entry
(method, vial, gas, injection type), the method's parameters as the GC
server read them back, and the trace, cached as ``.npz``. Peaks, scores and
anything else that needs judgement are not here: they are the campaign's own
processing.

Reads only Tiled, through ``read_only_client()``, so the same code runs in
the agent's sandbox and on the operator's host (the companion). Tiled's data
never change after a run, so the cache never goes stale: a call reads only
the runs that are new or were still going at the last call.

Where each column comes from:

- the run's start document (TiledWriter keeps it in ``client[uid].metadata``):
  ``tag``, ``plan`` and, for the ``injections`` plan, its entries;
- its stop document: ``run_exit`` (empty while the run goes on);
- its ``primary`` stream, one event per injection, stamped by the gateway's
  wall clock: ``end_utc``, when the injection was read, and ``duration_s``,
  the time since the previous injection's end or the run's start (gas
  settling included). ``injection_time`` is the GC's own clock; on the
  simulated GC that clock runs as the real one would while the runs are
  instant, so compare the wall-clock columns with the journal, not it;
- each trace's metadata in ``gc_raw/<uid>/<channel>`` (``gc_ophyd.reading``):
  ``injection_time``, ``method_id``, ``signal_unit`` and the method's
  parameters, one column each, with dotted names (``oven.initial_temp``).

Entry *i* of a plan is its *i*-th injection: a refusal ends the run, so the
injections that ran are always the first entries.

**Off the box**: with ``$LAB_AGENT_GATE_DATA`` naming a
campaign's ``data.h5`` (`gc-agent export`; campaign_data.py),
``injections()`` reads the table from it and ``trace()`` the traces: no
Tiled, and no cache written. A campaign's scripts then run unchanged on a
computer that has only the export.

**The assignment.** ``peaks.csv`` says which compounds there are: one row per
compound and channel, with its role (target, system, other), its path, its
retention time in the reference runs, the evidence and a confidence.
``assignments.csv`` says where each compound is in each injection: one row per
compound, injection and channel, written by the campaign's own processing,
with the hash of that processing. It links the campaign's own code to what
reads its results (the model, the criteria, the figure, the companion), which
read only checked files.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
from tiled.queries import Key

from gc_ophyd.reading import get_trace, get_trace_metadata

from .instrument.inspect import RAW_ROOT, _safe, primary_table, row_keys

TABLE = "injections.csv"
DATA = "LAB_AGENT_GATE_DATA"          # a campaign's data.h5, read instead of Tiled
COLUMNS = ["run_uid", "row", "channel", "tag", "plan", "entry", "injection_time",
           "end_utc", "duration_s", "injection_type", "method_id", "vial", "run_exit",
           "signal_unit", "trace_path"]
TEXT_COLUMNS = ["run_uid", "channel", "tag", "plan", "injection_type", "method_id",
                "run_exit", "signal_unit", "trace_path"]


def injections(campaign: str | None = None, *, campaign_dir: str | Path | None = None,
               setup: str | None = None, client=None) -> pd.DataFrame:
    """Every injection of ``campaign``, one row per injection and channel, oldest first.

    ``campaign`` and ``campaign_dir`` default to ``$LAB_AGENT_GATE_CAMPAIGN``
    and ``$LAB_AGENT_GATE_CAMPAIGN_DIR``; on the operator's host, pass them.
    The cache is ``<campaign_dir>/cache/<campaign>/``; ``trace_path`` points
    into it. ``setup`` is needed only if two setups ran a campaign of the
    same name. With ``$LAB_AGENT_GATE_DATA``, the table comes from that
    ``data.h5`` (refused if it is another campaign's), and ``trace_path``
    is each trace's key in it.
    """
    data = os.environ.get(DATA)
    if data:
        from .campaign_data import read_injections
        return read_injections(Path(data), campaign or os.environ.get("LAB_AGENT_GATE_CAMPAIGN"),
                               setup)
    campaign = campaign or _env("LAB_AGENT_GATE_CAMPAIGN")
    campaign_dir = Path(campaign_dir or _env("LAB_AGENT_GATE_CAMPAIGN_DIR"))
    cache = Path("cache") / _safe(campaign)
    if client is None:
        from .tiled_ro import read_only_client
        client = read_only_client()

    cached = _load(campaign_dir / cache / TABLE)
    # Only a run that succeeded is known to be whole: after an abort the GC still
    # ends its injection, and that row reaches Tiled after the run's stop document.
    finished = set(cached.loc[cached["run_exit"] == "success", "run_uid"])
    read, fresh = set(), []
    for uid, start, stop in campaign_runs(client, campaign, setup):
        if uid not in finished:
            read.add(uid)
            fresh.extend(_rows(client, uid, start, stop, campaign_dir, cache))

    parts = [df for df in (cached[~cached["run_uid"].isin(read)], pd.DataFrame(fresh))
             if not df.empty]
    table = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)
    table = table[COLUMNS + [c for c in table.columns if c not in COLUMNS]]
    table = table.sort_values(["injection_time", "run_uid", "row", "channel"],
                              na_position="last", ignore_index=True)
    _save(table, campaign_dir / cache / TABLE)
    table = _load(campaign_dir / cache / TABLE)   # the same types, fresh or from the cache
    table["trace_path"] = [str(campaign_dir / p) for p in table["trace_path"]]
    return table


def trace(row) -> tuple[np.ndarray, np.ndarray]:
    """One row's trace from the cache, or from ``$LAB_AGENT_GATE_DATA``'s
    data.h5: (retention time in min, signal)."""
    data = os.environ.get(DATA)
    if data:
        from .campaign_data import read_trace
        return read_trace(Path(data), row["trace_path"])
    with np.load(row["trace_path"]) as d:
        return d["retention_time"], d["signal"]


# ---- reading Tiled --------------------------------------------------------------


def campaign_runs(client, campaign: str, setup: str | None):
    """(uid, start, stop) of every run of the campaign in Tiled."""
    query = client.search(Key("start.gc_agent_gate_campaign") == campaign)
    if setup is not None:
        query = query.search(Key("start.setup") == setup)
    runs = [(uid, node.metadata.get("start") or {}, node.metadata.get("stop") or {})
            for uid, node in query.items()]
    setups = {start.get("setup") for _, start, _ in runs}
    if len(setups) > 1:
        raise ValueError(f"campaign {campaign!r} has runs from several setups "
                         f"({sorted(map(str, setups))}); pass setup=")
    return runs


def _rows(client, uid: str, start: dict, stop: dict, campaign_dir: Path, cache: Path) -> list[dict]:
    """One run's rows; caches each trace that is not cached yet."""
    try:
        raw = client[RAW_ROOT][uid]
    except KeyError:
        return []                       # it ended before its first injection
    entries = start.get("injections") or []     # only the injections plan has entries
    ends = _ends(client, uid)
    durations, previous = {}, start.get("time")
    for row in sorted(ends):
        durations[row] = None if previous is None else round(ends[row] - previous, 1)
        previous = ends[row]
    rows = []
    for channel in raw.keys():
        for entry, row in enumerate(row_keys(raw, channel)):
            if entries and entry >= len(entries):
                raise RuntimeError(f"run {uid}: {channel} has more injections than the plan "
                                   f"has entries ({len(entries)})")
            spec = entries[entry] if entries else {}
            meta = get_trace_metadata(raw, channel, row)
            path = cache / "traces" / uid / f"{_safe(channel)}_{row:05d}.npz"
            if not (campaign_dir / path).exists():
                _save_trace(campaign_dir / path, *get_trace(raw, channel, row))
            params = meta.get("method_parameters")
            if isinstance(params, str):
                params = json.loads(params)
            rows.append({
                "run_uid": uid, "row": row, "channel": channel,
                "tag": start.get("tag"), "plan": start.get("plan_name"), "entry": entry,
                "injection_time": _utc(meta.get("injection_time")),
                "end_utc": None if row not in ends else pd.Timestamp(ends[row], unit="s", tz="UTC"),
                "duration_s": durations.get(row),
                "injection_type": spec.get("injection_type"),
                "method_id": meta.get("method_id"), "vial": spec.get("vial"),
                "run_exit": stop.get("exit_status"), "signal_unit": meta.get("signal_unit"),
                "trace_path": str(path),
                **_flatten(spec.get("gas"), "gas."),
                **_flatten(params),
            })
    return rows


def _ends(client, uid: str) -> dict[int, float]:
    """Each injection's end by the wall clock (s since the epoch), by row key:
    the time of its ``primary`` event. Empty before the first event."""
    try:
        events = primary_table(client[uid])
    except KeyError:
        return {}
    keys = [c for c in events.columns if c.endswith("_row_key") and not c.startswith("ts_")]
    if len(keys) != 1:
        raise RuntimeError(f"run {uid}: expected one *_row_key column in primary, found {keys}")
    return {int(row): float(t) for row, t in zip(events[keys[0]], events["time"])}


def _flatten(value, prefix: str = "") -> dict:
    """Nested dicts and lists as one flat dict with dotted keys: ``{"oven.ramps.0.rate": 10}``."""
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = enumerate(value)
    else:
        return {prefix[:-1]: value} if prefix else {}
    out = {}
    for key, inner in items:
        out.update(_flatten(inner, f"{prefix}{key}."))
    return out


def _utc(ns) -> pd.Timestamp | None:
    """The trace's injection time (ns since the epoch) in UTC."""
    return None if ns is None else pd.Timestamp(int(ns), unit="ns", tz="UTC")


# ---- the cache ------------------------------------------------------------------


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set; pass it as an argument")
    return value


def _load(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    table = pd.read_csv(path, dtype={c: str for c in TEXT_COLUMNS})
    for column in ("injection_time", "end_utc"):
        table[column] = pd.to_datetime(table[column], utc=True, format="ISO8601")
    return table


def _save(table: pd.DataFrame, path: Path) -> None:
    """Written whole, then renamed: a reader never sees half a table."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    table.to_csv(tmp, index=False)
    os.replace(tmp, path)


def _save_trace(path: Path, retention_time, signal) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        np.savez(f, retention_time=np.asarray(retention_time, float),
                 signal=np.asarray(signal, float))
    os.replace(tmp, path)


# ---- the assignment (§4.2) ------------------------------------------------------

PEAK_COLUMNS = ["compound", "channel", "role", "path", "t_ref_min", "evidence", "confidence"]
ROLES = ("target", "system", "other")
CONFIDENCES = ("high", "medium", "low")
ASSIGNMENT_COLUMNS = ["run_uid", "row", "channel", "compound", "t_min", "width_min",
                      "tailing", "area", "t_pred_min", "status", "processing"]
MEASURED = ["t_min", "width_min", "tailing", "area", "t_pred_min"]
STATUSES = ("found", "missed", "ambiguous")
PROCESSING_FILES = ("processing.py", "processing.json")
UNKNOWN = re.compile(r"^unknown_\d+$")
# A CheckError's message lists at most this many problems, then "... and N more",
# so a file broken on every row does not flood the agent's context. All of them
# stay in its `problems`.
SHOWN = 20


class CheckError(ValueError):
    """A file that breaks its format. ``problems`` holds every one found."""

    def __init__(self, path: Path, problems: list[str]):
        self.problems = problems
        lines = problems[:SHOWN]
        if len(problems) > SHOWN:
            lines.append(f"... and {len(problems) - SHOWN} more")
        super().__init__(f"{path}: {len(problems)} problem(s)\n  " + "\n  ".join(lines))


def processing_hash(campaign_dir: str | Path | None = None) -> str:
    """The processing's hash: the first 8 hex digits of the SHA-256 of
    ``processing.py`` and, if there is one, ``processing.json``, so a changed
    setting changes it too. Every row of ``assignments.csv`` carries it."""
    folder = _campaign_dir(campaign_dir)
    if not (folder / "processing.py").is_file():
        raise FileNotFoundError(f"{folder / 'processing.py'}: no processing yet")
    digest = hashlib.sha256()
    for name in PROCESSING_FILES:
        path = folder / name
        if path.is_file():
            digest.update(name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:8]


def check_peaks(campaign_dir: str | Path | None = None) -> pd.DataFrame:
    """``peaks.csv``, checked: one row per compound and channel.

    Columns: ``compound``, ``channel``, ``role`` (target, system or other),
    ``path`` (the column or path on a setup with several, else empty),
    ``t_ref_min`` (its retention time in the reference runs), ``evidence``,
    ``confidence`` (high, medium or low). Raises CheckError listing every
    problem; returns the table with ``t_ref_min`` as numbers.
    """
    path = _campaign_dir(campaign_dir) / "peaks.csv"
    peaks = _read_checked(path, PEAK_COLUMNS)
    problems = []
    for line, p in _lines(peaks):
        if not p["compound"] or not p["channel"]:
            problems.append(f"line {line}: compound and channel are required")
        elif UNKNOWN.match(p["compound"]):
            problems.append(f"line {line}: {p['compound']} is a name for assignments.csv; "
                            "a compound in peaks.csv has a name")
        if p["role"] not in ROLES:
            problems.append(f"line {line}: role {p['role']!r} is not one of {ROLES}")
        if p["confidence"] not in CONFIDENCES:
            problems.append(f"line {line}: confidence {p['confidence']!r} is not one of "
                            f"{CONFIDENCES}")
        if not _is_number(p["t_ref_min"]):
            problems.append(f"line {line}: t_ref_min {p['t_ref_min']!r} is not a number")
    for compound, channel in _duplicates(peaks, ["compound", "channel"]):
        problems.append(f"{compound} on {channel} is listed more than once")
    if not (peaks["role"] == "target").any():
        problems.append("no compound has the role target")
    if problems:
        raise CheckError(path, problems)
    peaks["t_ref_min"] = pd.to_numeric(peaks["t_ref_min"].replace("", None))
    return peaks


def check_assignments(campaign_dir: str | Path | None = None, *,
                      table: pd.DataFrame | None = None) -> pd.DataFrame:
    """``assignments.csv``, checked against ``peaks.csv`` and the processing.

    Columns: ``run_uid``, ``row``, ``channel`` (the key of the injection
    table), ``compound`` (a name from ``peaks.csv`` on that channel, or
    ``unknown_N``), ``t_min``, ``width_min``, ``tailing``, ``area`` (measured;
    empty where they could not be), ``t_pred_min`` (where the model expected
    it; empty before the model), ``status`` (found, missed or ambiguous),
    ``processing`` (``processing_hash()`` of the processing that wrote it).

    Refuses (CheckError, listing every problem): a missing column, an unknown
    compound, a bad status or number, a ``found`` row without ``t_min``, a row
    twice, an injection without a row for each of its channel's targets (a
    target not found is ``missed``, not left out), a row written by another
    processing than the current one (re-extract), and with ``table`` (the
    injection table) a row that is not an injection of the campaign. Returns
    the table with ``row`` and the measured columns as numbers.
    """
    folder = _campaign_dir(campaign_dir)
    peaks = check_peaks(folder)
    path = folder / "assignments.csv"
    rows = _read_checked(path, ASSIGNMENT_COLUMNS)
    current = processing_hash(folder)
    named = set(zip(peaks["compound"], peaks["channel"]))
    problems = []
    for line, a in _lines(rows):
        if not a["row"].isdigit():
            problems.append(f"line {line}: row {a['row']!r} is not a row key")
        if (a["compound"], a["channel"]) not in named and not UNKNOWN.match(a["compound"]):
            problems.append(f"line {line}: {a['compound']!r} on {a['channel']!r} is not in "
                            "peaks.csv (an unnamed peak is unknown_N)")
        if a["status"] not in STATUSES:
            problems.append(f"line {line}: status {a['status']!r} is not one of {STATUSES}")
        for column in MEASURED:
            if not _is_number(a[column]):
                problems.append(f"line {line}: {column} {a[column]!r} is not a number")
        if a["status"] == "found" and not a["t_min"]:
            problems.append(f"line {line}: found, but no t_min")
    stale = rows[rows["processing"] != current]
    if not stale.empty:
        problems.append(f"{len(stale)} row(s) were written by processing "
                        f"{sorted(set(stale['processing']))}, the processing is now {current}: "
                        "re-extract them")
    for key in _duplicates(rows, ["run_uid", "row", "channel", "compound"]):
        problems.append(f"{key} has more than one row")
    targets = peaks[peaks["role"] == "target"].groupby("channel")["compound"].apply(set)
    for (uid, row, channel), group in rows.groupby(["run_uid", "row", "channel"]):
        absent = targets.get(channel, set()) - set(group["compound"])
        if absent:
            problems.append(f"{uid} row {row} {channel}: no row for the target(s) "
                            f"{sorted(absent)} (write them as missed)")
    if table is not None:
        known = set(zip(table["run_uid"], table["row"].astype(str), table["channel"]))
        for uid, row, channel in sorted(set(zip(rows["run_uid"], rows["row"], rows["channel"]))
                                        - known):
            problems.append(f"{uid} row {row} {channel} is not an injection of this campaign")
    if problems:
        raise CheckError(path, problems)
    rows["row"] = rows["row"].astype(int)
    for column in MEASURED:
        rows[column] = pd.to_numeric(rows[column].replace("", None))
    return rows


def _campaign_dir(campaign_dir) -> Path:
    return Path(campaign_dir or _env("LAB_AGENT_GATE_CAMPAIGN_DIR"))


def _read_checked(path: Path, columns: list[str]) -> pd.DataFrame:
    """The CSV as text, empty cells as ''; refuses a missing file or column."""
    if not path.is_file():
        raise CheckError(path, ["no such file"])
    data = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in columns if c not in data.columns]
    if missing:
        raise CheckError(path, [f"missing column(s): {missing}"])
    return data


def _lines(data: pd.DataFrame):
    """(line number in the file, row): the header is line 1."""
    for i, row in data.iterrows():
        yield i + 2, row


def _duplicates(data: pd.DataFrame, key: list[str]) -> list[tuple]:
    dup = data[data.duplicated(key, keep="first")]
    return sorted(set(map(tuple, dup[key].itertuples(index=False))))


def _is_number(text: str) -> bool:
    """Empty, or a finite number."""
    if text == "":
        return True
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False
