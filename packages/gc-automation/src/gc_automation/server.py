"""FastAPI server exposing the GC over HTTP, to run on the ChemStation PC.

The Bluesky/ophyd-async side lives on a separate Linux box and talks to this
server over the LAN. The blocking cmd/reply file I/O (``GCController``) stays
local to this machine, behind the HTTP boundary.

Contract
--------
- ``GET  /health``               -> connectivity + live status when idle; while
                                    a run goes on its phase, and ``finishing``
                                    while the GC gets ready again after it
- ``GET  /dirs``                 -> ChemStation method/sequence/data dirs
- ``POST /run``                  -> start a run, returns a ``run_id`` immediately;
                                    on an autosampler GC (``GC_ALS_VIALS`` set)
                                    every run names its ``vial``, elsewhere a
                                    vial is refused
- ``GET  /runs/{run_id}``        -> state of that run (cached, no instrument hit)
- ``POST /runs/{run_id}/stop``   -> abort the run
- ``GET  /runs/{run_id}/data``   -> data path once the run is done
- ``GET  /limits``               -> the active hard limits for generated methods
- ``GET  /methods``              -> list methods in the library dir
- ``GET  /methods/{name}/parameters`` -> all editable groups: oven, column
                                    flows (+modes), inlet pressures (bar, key
                                    ``pressure_bar``), split ratios (null when
                                    not in split mode) and temperatures, valve
                                    events, each valve's initial state,
                                    gas-sampling valve LOAD/INJECT
                                    timing, the method's injection source
                                    and its autosampler injection volume (µL)
- ``POST /methods``              -> create a new method from an existing one with
                                    modified oven program / column flow / inlet
                                    pressure / inlet split ratio / inlet
                                    temperature / AUX pressure / valve events
                                    (time, state, added or removed, on the
                                    template's valves) / gas-sampling valve
                                    LOAD/INJECT timing / autosampler injection
                                    volume (create-only, validated
                                    against the hard limits)
- ``POST /methods/archive``      -> an operator's action, never the agent's: every
                                    method but the ones named moves into one new
                                    subfolder, ``_archive_<label>``, which the
                                    method list does not show (a fresh start)

Only ONE run executes at a time (one GC). A second ``/run`` while busy → 409.

A run is ``done`` as soon as its acquisition ended (``AcqStatus$`` left
``RUN``) and its ``.D`` files are complete; its ``/result`` is there from then
on. The server stays busy until the GC is ready again (the oven cooling down,
the idle reads that confirm it), so the next run is never sent to a GC that is
not ready: ChemStation sees the same commands as before 0.7.

The ``/methods`` endpoints are pure file I/O on the method library directory —
they never touch the ChemStation bridge, so they are safe to call mid-run.

Concurrency rule: during a run, only the background run thread touches the
bridge. ``/runs/{id}`` returns the in-memory run state, so status polling never
races the run thread over the cmd/reply files. Live instrument queries
(``/health`` when idle) are guarded by a lock.
"""

from __future__ import annotations

import ntpath
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable, Optional, Union

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .backend import ChemStationBridge
from .controller import GCController
from .methods import (
    GCMethod,
    LimitViolation,
    MethodError,
    MethodLimits,
    OvenProgram,
    ProgramRamp,
    RampedProgram,
    TempRamp,
    ValveEvent,
    load_limits,
)


def parse_vials(text: str) -> list[int]:
    """Parse ``GC_ALS_VIALS``: comma-separated vial numbers and ranges,
    e.g. ``"1,2,3"`` or ``"1-3,7"``. Raises ValueError on anything else, so a
    typo stops the server from starting instead of allowing the wrong vials."""
    vials: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        lo, sep, hi = part.partition("-")
        first, last = int(lo), int(hi) if sep else int(lo)
        if first < 1 or last < first:
            raise ValueError(f"bad vial range {part!r} in GC_ALS_VIALS")
        vials.update(range(first, last + 1))
    if not vials:
        raise ValueError("GC_ALS_VIALS is set but lists no vials")
    return sorted(vials)


class PathMap:
    """ChemStation's names for folders, and the server's, when the server is not
    on the GC PC (GC_PATH_MAP).

    Each entry pairs a folder as ChemStation names it (``D:\\Work\\Data``, sent
    in ``RunMethod``/``LoadMethod``) with the same folder as this server reaches
    it, e.g. a mounted share (``/mnt/gc/data``). Clients and settings keep
    using ChemStation's names; only the server's own file access is mapped.
    With no entries the server runs on the GC PC and both names are the same.
    """

    def __init__(self, entries: Optional[list[tuple[str, str]]] = None) -> None:
        self.entries = entries or []

    def join(self, directory: str, name: str) -> str:
        """A path inside ``directory``, as ChemStation names it."""
        return ntpath.join(directory, name) if self.entries else os.path.join(directory, name)

    def local(self, path: str) -> str:
        """The server's name for ChemStation's ``path``.

        :raises ValueError: if ``path`` is in none of the mapped folders: the
            server could not see what ChemStation writes there.
        """
        if not self.entries:
            return path
        # normpath resolves "..", so a path cannot climb out of a mapped folder.
        norm = ntpath.normpath(path)
        for chemstation_root, local_root in self.entries:
            root = ntpath.normpath(chemstation_root).rstrip("\\")
            if norm.lower() == root.lower():
                return local_root
            if norm.lower().startswith(root.lower() + "\\"):
                rest = norm[len(root) + 1 :].split("\\")
                return os.path.join(local_root, *rest)
        raise ValueError(f"{path!r} is in none of the folders in GC_PATH_MAP")


def parse_path_map(text: str) -> PathMap:
    """Parse ``GC_PATH_MAP``: ``<ChemStation folder>=<local folder>`` entries
    separated by ``;``. Raises ValueError on anything else, so a typo stops
    the server from starting."""
    entries = []
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        chemstation_root, sep, local_root = part.partition("=")
        if not sep or not chemstation_root.strip() or not local_root.strip():
            raise ValueError(f"bad entry {part!r} in GC_PATH_MAP (want <ChemStation folder>=<local folder>)")
        entries.append((chemstation_root.strip(), local_root.strip()))
    if not entries:
        raise ValueError("GC_PATH_MAP is set but has no entries")
    return PathMap(entries)


# A method's name, and an archive's label: one plain folder or file name, never
# a path, so nothing in an archive subfolder can be named (POST /methods/archive).
PLAIN_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
ARCHIVE_PREFIX = "_archive_"


def plain_name(name: str) -> bool:
    return bool(PLAIN_NAME.fullmatch(name)) and name not in (".", "..")


def macro_safe(text: str) -> bool:
    """Whether ``text`` fits between the quotes of a macro command."""
    return '"' not in text and text.isprintable()


def sanitize_name(name: str) -> str:
    """Reduce a free-text name to a filesystem/ChemStation-safe token."""
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-")


def d_folders(directory: str) -> list[Path]:
    """All ``.D`` folders directly inside ``directory`` (empty if it doesn't exist).

    ChemStation reports data-file names that don't match what it writes to disk
    (it strips dashes, and _DATAPath$ omits our experiment subdir), so we discover
    the run's ``.D`` on the filesystem instead of trusting registers.
    """
    root = Path(directory)
    if not root.is_dir():
        return []
    return [p for p in root.glob("*.[dD]") if p.is_dir()]


def data_files(folder: Path) -> dict[str, tuple[int, float]]:
    """Each file in a run's ``.D`` folder (subfolders too): its size and modification time."""
    files = {}
    for path in folder.rglob("*"):
        if path.is_file():
            stat = path.stat()
            files[str(path.relative_to(folder))] = (stat.st_size, stat.st_mtime)
    return files


def data_written(files: dict[str, tuple[int, float]]) -> bool:
    """At least one file, and no empty ``.ch`` (a signal file).

    Seen from the lab PC over SMB, a ``.ch`` stays at 0 bytes for the whole
    acquisition and is complete at once at its end (liquid GC, 2026-11-23).
    """
    return bool(files) and all(
        size > 0 for name, (size, _) in files.items() if name.lower().endswith(".ch")
    )


def make_run_id(label: Optional[str]) -> str:
    """Build a human-readable, unique run id from an optional label.

    ``label="RWGS_350C"`` -> ``"RWGS_350C-20260701-143022"``. Without a label,
    ``"run-20260701-143022-a1b2c3"``. The run id is also used as the ``.D`` file
    name, so it is always sanitized and unique (timestamp to the second; runs are
    minutes apart and serialized).
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if label:
        safe = sanitize_name(label)
        if safe:
            return f"{safe}-{stamp}"
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


class RunPhase(str, Enum):
    STARTING = "starting"  # command sent, waiting for acquisition to begin
    RUNNING = "running"  # acquiring
    DONE = "done"  # acquisition over, data complete, data_path available
    ERROR = "error"  # failed; see message
    STOPPED = "stopped"  # aborted via /stop


_ACTIVE = {RunPhase.STARTING, RunPhase.RUNNING}

STOP_POLL_S = 1.0    # how often a run's thread looks for a stop, between its status reads
STOP_WAIT_S = 25.0   # how long POST /stop waits for it (the client's HTTP timeout is 30 s)


@dataclass
class RunState:
    run_id: str
    method: str
    data_dir: str
    experiment_name: str
    vial: Optional[int] = None
    phase: RunPhase = RunPhase.STARTING
    data_path: Optional[str] = None  # as ChemStation names it
    local_data_path: Optional[str] = None  # as this server reaches it
    message: Optional[str] = None
    started_at: float = field(default_factory=time.time)
    # Done, but the GC is not ready again yet (the oven cooling down): the
    # server stays busy until it is.
    settling: bool = False
    stop_asked: bool = False   # POST /stop: only the run's own thread acts on it


class RunRequest(BaseModel):
    method: str
    data_dir: str
    experiment_name: str  # campaign/experiment -> a subdirectory grouping injections
    label: Optional[str] = None  # readable tag used to build the run_id (= .D file name)
    timeout_s: float = 1800.0
    method_dir: Optional[str] = None
    # Autosampler vial (front injector). Required on a GC with GC_ALS_VIALS,
    # refused on one without (a gas-sampling-valve GC has no vials).
    vial: Optional[int] = None


class TempRampModel(BaseModel):
    rate: float  # °C/min
    final_temp: float  # °C
    hold_time: float  # min


class OvenProgramModel(BaseModel):
    initial_temp: float  # °C
    initial_hold: float  # min
    ramps: list[TempRampModel]

    def to_program(self) -> OvenProgram:
        return OvenProgram(
            initial_temp=self.initial_temp,
            initial_hold=self.initial_hold,
            ramps=[
                TempRamp(rate=r.rate, final_temp=r.final_temp, hold_time=r.hold_time)
                for r in self.ramps
            ],
        )


class ProgramRampModel(BaseModel):
    rate: float  # units/min
    final_value: float
    hold_time: float  # min


class RampedProgramModel(BaseModel):
    """A column flow (mL/min) or inlet pressure (bar, ramps bar/min) program.

    Since API 0.2 pressures are bar here and in the read-back (key
    ``pressure_bar``); the method XML's bar × 1e6 never leaves the editor.
    """

    initial_value: float
    initial_hold: float  # min
    ramps: list[ProgramRampModel] = []

    def to_program(self) -> RampedProgram:
        return RampedProgram(
            initial_value=self.initial_value,
            initial_hold=self.initial_hold,
            ramps=[
                ProgramRamp(rate=r.rate, final_value=r.final_value, hold_time=r.hold_time)
                for r in self.ramps
            ],
        )


class ColumnFlowEdit(BaseModel):
    column: int  # 1-based, as listed by GET /methods/{name}/parameters
    program: RampedProgramModel


class InletPressureEdit(BaseModel):
    inlet: int  # 1-based
    program: RampedProgramModel  # bar, bar/min


class AuxPressureEdit(BaseModel):
    aux: int  # 1-based AUX channel, as listed by GET /methods/{name}/parameters
    program: RampedProgramModel  # bar, bar/min


class InletSplitRatioEdit(BaseModel):
    inlet: int  # 1-based
    split_ratio: float  # split vent flow / column flow


class InletTemperatureEdit(BaseModel):
    inlet: int  # 1-based
    temperature: float  # degC


class ValveEventEdit(BaseModel):
    time: float  # min into the run
    value: int  # 0 = off, 1 = on
    # Valve number; None keeps the valve of the template's event at this index
    # (clients from before events could be added send only time + value).
    position: Optional[int] = None


class GasSamplingValveEdit(BaseModel):
    load_time: float  # min held in LOAD before switching to INJECT
    inject_time: float  # min held in INJECT before switching back to LOAD


class CreateMethodRequest(BaseModel):
    source: str  # existing method name (no suffix) to use as the template
    new_name: str  # name for the created method (sanitized; same format as source)
    oven: Optional[OvenProgramModel] = None
    column_flows: list[ColumnFlowEdit] = []
    inlet_pressures: list[InletPressureEdit] = []
    inlet_split_ratios: list[InletSplitRatioEdit] = []
    inlet_temperatures: list[InletTemperatureEdit] = []
    aux_pressures: list[AuxPressureEdit] = []
    valve_events: Optional[list[ValveEventEdit]] = None  # the whole run-time valve table
    gas_sampling_valve: Optional[GasSamplingValveEdit] = None
    injection_volume: Optional[float] = None  # µL, autosampler GC only
    method_dir: Optional[str] = None  # defaults to the server's GC_METHOD_DIR
    source_format: Optional[str] = None  # "M" or "amx", if the source name is ambiguous


class ArchiveMethodsRequest(BaseModel):
    keep: list[str]  # the methods that stay (names without suffix): the setup's templates
    label: str  # names the subfolder, _archive_<label>; e.g. 2026-11-17-pub-1
    method_dir: Optional[str] = None  # defaults to the server's GC_METHOD_DIR


def method_parameters(method: GCMethod) -> dict[str, object]:
    """Read-back of every editable parameter group in a method."""
    return {
        "oven": asdict(method.oven_program),
        "columns": [
            {"column": n, "mode": method.column_mode(n), "flow": asdict(method.column_flow(n))}
            for n in range(1, method.n_columns + 1)
        ],
        "inlets": [
            {
                "inlet": n,
                "pressure_bar": asdict(method.inlet_pressure(n)),
                "split_ratio": method.split_ratio(n),
                "temperature": method.inlet_temperature(n),
            }
            for n in range(1, method.n_inlets + 1)
        ],
        "aux_pressures": [
            {"aux": n, "pressure_bar": asdict(method.aux_pressure(n))}
            for n in method.aux_numbers
        ],
        "valves": [
            {"valve": n, "initial_state": method.valve_initial_state(n)}
            for n in range(1, method.n_valves + 1)
        ],
        "valve_events": [asdict(e) for e in method.valve_events],
        "gas_sampling_valve": asdict(method.gas_sampling_valve),
        "injection_source": method.injection_source,
        "injection_volume": method.injection_volume,  # µL; None without an autosampler
    }


def valve_events_from(method: GCMethod, edits: list[ValveEventEdit]) -> list[ValveEvent]:
    """The requested valve table, with a missing ``position`` taken from the
    template's event at the same index."""
    template = method.valve_events
    events = []
    for i, edit in enumerate(edits):
        position = edit.position
        if position is None:
            if i >= len(template):
                raise MethodError(
                    f"valve_events[{i}]: position is required for an event the template "
                    f"does not have (it has {len(template)})"
                )
            position = template[i].position
        events.append(ValveEvent(time=edit.time, position=position, value=edit.value))
    return events


def _format_of(path: Path) -> str:
    return "M" if path.suffix.lower() == ".m" else "amx"


def resolve_method(library: Path, name: str, fmt: Optional[str]) -> Path:
    """Find ``name`` in the library as a ``.M`` dir or ``.amx`` file.

    :raises HTTPException: 404 if absent, 409 if it exists in both formats and
        ``fmt`` doesn't disambiguate, 422 on an unknown ``fmt`` or a name that
        isn't a plain name (a path would reach into an archive subfolder).
    """
    if not plain_name(name):
        raise HTTPException(422, f"method name {name!r} is not a plain name")
    candidates = [
        p
        for p in (library / f"{name}.M", library / f"{name}.amx")
        if (p.is_dir() if p.suffix == ".M" else p.is_file())
    ]
    if fmt is not None:
        want = fmt.lower().lstrip(".")
        if want not in ("m", "amx"):
            raise HTTPException(422, f"unknown method format {fmt!r} (use 'M' or 'amx')")
        candidates = [p for p in candidates if _format_of(p).lower() == want]
    if not candidates:
        raise HTTPException(404, f"method {name!r} not found in {library}")
    if len(candidates) > 1:
        raise HTTPException(
            409, f"method {name!r} exists as both .M and .amx; pass format to disambiguate"
        )
    return candidates[0]


class RunManager:
    """Owns the single in-flight run and the exclusive bridge access."""

    def __init__(
        self,
        controller: GCController,
        als_vials: Optional[list[int]] = None,
        paths: Optional[PathMap] = None,
        data_settle_s: float = 5.0,
    ) -> None:
        self.gc = controller
        self.paths = paths or PathMap()
        # How long a run's .D files must stay unchanged to count as complete.
        self.data_settle_s = data_settle_s
        # The autosampler vials runs may name; None = this GC has no autosampler.
        self.als_vials = als_vials
        self._lock = threading.Lock()  # guards bridge access + current run slot
        self._current: Optional[RunState] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def busy(self) -> bool:
        """A run goes on, or its data is done and the GC is not ready again yet."""
        current = self._current
        return current is not None and (current.phase in _ACTIVE or current.settling)

    def live_status(self) -> str:
        """Query the instrument for its current status (only safe when idle)."""
        with self._lock:
            if self.busy:
                if self._current is None:
                    return "unknown"
                return "finishing" if self._current.settling else self._current.phase.value
            return str(self.gc.status().value)

    def dirs(self) -> dict[str, object]:
        with self._lock:
            if self.busy:
                raise HTTPException(409, "instrument busy; cannot query dirs mid-run")
            d = self.gc.chemstation_dirs()
            return {
                "method_dir": d.method_dir,
                "sequence_dir": d.sequence_dir,
                "data_dirs": d.data_dirs,
            }

    def check_vial(self, vial: Optional[int]) -> None:
        """Refuse a run whose vial does not fit this GC (422)."""
        if self.als_vials is None:
            if vial is not None:
                raise HTTPException(
                    422, "this GC has no autosampler configured (GC_ALS_VIALS); runs cannot name a vial"
                )
            return
        if vial is None:
            # Without one, ChemStation would inject from whatever vial its
            # register still holds from the last run.
            raise HTTPException(
                422, f"this GC injects from the autosampler: name a vial ({self.als_vials})"
            )
        if vial not in self.als_vials:
            raise HTTPException(422, f"vial {vial} is not one of GC_ALS_VIALS {self.als_vials}")

    def start(self, req: RunRequest) -> RunState:
        self.check_vial(req.vial)
        for key in ("method", "method_dir", "data_dir"):
            if not macro_safe(getattr(req, key) or ""):
                raise HTTPException(422, f"{key} may not hold a quote or a control character")
        try:
            self.paths.local(req.data_dir)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        with self._lock:
            if self.busy:
                raise HTTPException(409, "a run is already in progress")
            state = RunState(
                run_id=make_run_id(req.label),
                method=req.method,
                data_dir=req.data_dir,
                experiment_name=req.experiment_name,
                vial=req.vial,
            )
            self._current = state
            self._thread = threading.Thread(
                target=self._execute, args=(state, req), daemon=True
            )
            self._thread.start()
            return state

    def _execute(self, state: RunState, req: RunRequest) -> None:
        try:
            # Layout: <data_dir>/<experiment_name>/<run_id>.D
            # The experiment name groups a campaign's injections into one folder;
            # each injection is a .D named by the unique run_id. We create the
            # folder ourselves rather than relying on ChemStation to make a
            # missing DataPath. exp_dir is ChemStation's name for it, local_exp_dir
            # the server's (the same unless GC_PATH_MAP is set).
            exp_dir = self.paths.join(req.data_dir, sanitize_name(req.experiment_name))
            local_exp_dir = self.paths.local(exp_dir)
            os.makedirs(local_exp_dir, exist_ok=True)
            # Snapshot existing .D folders so we can identify the one this run
            # creates (the experiment folder accumulates one .D per injection).
            before = {str(p) for p in d_folders(local_exp_dir)}
            self.gc.switch_method(req.method, req.method_dir)
            if req.vial is not None:
                # After LoadMethod, so loading cannot reset it; read back by set_vial.
                self.gc.set_vial(req.vial)
            if state.stop_asked:
                self._stopped(state)   # nothing was started
                return
            self.gc.start_run(exp_dir, state.run_id)
            started = self._wait(state, self.gc.wait_until_started, self.gc.start_timeout)
            if state.stop_asked:
                self.gc.stop_run()
                self._stopped(state)
                return
            if not started:
                err = self.gc.last_error()
                # It may still start later (GC not ready yet, or still
                # washing): stop it, so that no run goes on unwatched.
                self.gc.stop_run()
                state.phase = RunPhase.ERROR
                state.message = (
                    f"run did not start acquiring within {self.gc.start_timeout}s; sent StopMethod"
                    + (f" (ChemStation _ERRMSG$: {err})" if err else "")
                )
                return
            state.phase = RunPhase.RUNNING
            deadline = time.time() + req.timeout_s
            acquired = self._wait(state, self.gc.wait_until_acquired, req.timeout_s)
            if state.stop_asked:
                self.gc.stop_run()
                self._stopped(state)
                return
            if not acquired:
                state.phase = RunPhase.ERROR
                state.message = f"run did not finish within {req.timeout_s}s"
                return
            # Resolve the .D on disk rather than trusting names: ChemStation
            # drops our experiment subdir from _DATAPath$ and writes a mangled
            # file name (strips dashes) while _DATAFILE1$ reports the requested
            # name. So take the .D folder that *appeared* during this run.
            created = [p for p in d_folders(local_exp_dir) if str(p) not in before]
            if not created:
                state.phase = RunPhase.ERROR
                state.message = f"run finished but no new .D folder in {exp_dir}"
                return
            # >1 only if something raced; newest wins as a tiebreak.
            data_path = max(created, key=lambda p: p.stat().st_mtime)
            if not self._wait_for_data(data_path, deadline):
                state.phase = RunPhase.ERROR
                state.message = (f"run finished but its data in {data_path.name} was not "
                                 f"complete within {req.timeout_s}s")
                return
            state.local_data_path = str(data_path)
            state.data_path = self.paths.join(exp_dir, data_path.name)
            state.settling = True
            state.phase = RunPhase.DONE
            # The data is out; the GC gets ready again (the oven cooling
            # down). The server stays busy until it is, within the run's time.
            if not self.gc.wait_until_done(timeout=max(deadline - time.time(), 0.0)):
                state.message = f"the GC was not ready again within {req.timeout_s}s of the run's start"
        except Exception as exc:  # surface any bridge/controller failure
            if state.phase is RunPhase.DONE:
                state.message = f"while waiting for the GC to be ready again: {type(exc).__name__}: {exc}"
            else:
                state.phase = RunPhase.ERROR
                state.message = f"{type(exc).__name__}: {exc}"
        finally:
            state.settling = False

    def _wait(self, state: RunState, wait: Callable[..., bool], timeout: float) -> bool:
        """``wait`` (one of the controller's) in short pieces, so that a stop is seen."""
        deadline = time.time() + timeout
        while not state.stop_asked:
            left = deadline - time.time()
            if wait(timeout=max(0.0, min(left, STOP_POLL_S))):
                return True
            if left <= 0:
                break
        return False

    def _stopped(self, state: RunState) -> None:
        state.message = "aborted via /stop"
        state.phase = RunPhase.STOPPED

    def _wait_for_data(self, folder: Path, deadline: float) -> bool:
        """Wait until the run's files are written and stay unchanged for ``data_settle_s``."""
        previous = data_files(folder)
        while time.time() < deadline:
            time.sleep(self.data_settle_s)
            current = data_files(folder)
            if current == previous and data_written(current):
                return True
            previous = current
        return False

    def get(self, run_id: str) -> RunState:
        if self._current is None or self._current.run_id != run_id:
            raise HTTPException(404, f"unknown run_id {run_id}")
        return self._current

    def stop(self, run_id: str) -> RunState:
        """Ask the run's thread to stop it, and wait until it has.

        Only that thread talks to the GC during a run, so a stop can't cross
        its start or its end. A run that ended first stays as it ended. After
        ``STOP_WAIT_S`` the answer is the phase so far: the stop still comes.
        """
        state = self.get(run_id)
        if state.phase in _ACTIVE:
            state.stop_asked = True
            deadline = time.time() + STOP_WAIT_S
            while state.phase in _ACTIVE and time.time() < deadline:
                time.sleep(0.02)
            if state.phase is RunPhase.ERROR:
                raise HTTPException(502, f"the run was not stopped cleanly: {state.message}")
        return state


def create_app(
    controller: GCController,
    allowed_ips: Optional[set[str]] = None,
    *,
    limits: Optional[MethodLimits] = None,
    limits_file: Optional[Union[str, Path]] = None,
    method_dir: Optional[str] = None,
    als_vials: Optional[list[int]] = None,
    paths: Optional[PathMap] = None,
    to_hdf5: Optional[Callable[[str, str], bytes]] = None,
    data_settle_s: float = 5.0,
) -> FastAPI:
    """Build the FastAPI app around an existing controller (injectable for tests).

    :param allowed_ips: if given, only these client IPs may connect; all others
        get 403. This is defense-in-depth — the primary restriction should be a
        Windows Firewall rule scoped to the Bluesky server's IP.
    :param limits: hard limits for generated methods; defaults to the packaged
        placeholder ``limits.json`` (adjust via ``GC_LIMITS_FILE`` on the GC PC).
    :param limits_file: a limits file (``GC_LIMITS_FILE``), read at start and
        again at every ``POST /methods`` and ``GET /limits``, so an operator's
        edit (a signed molsieve row) takes effect without a restart. A file
        that does not load refuses (503); the server never falls back to the
        limits it read before.
    :param method_dir: default method library directory for the ``/methods``
        endpoints; each request may override it.
    :param als_vials: the autosampler vials a run may name (``GC_ALS_VIALS``);
        None for a GC without an autosampler, which then refuses any vial.
    :param paths: ChemStation's folders and the server's names for them
        (``GC_PATH_MAP``), for a server that is not on the GC PC.
    :param to_hdf5: turns a finished run's data folder (the server's path, and
        the run id) into the ``/result`` payload. Default: ``parse_to_hdf5``,
        which reads an Agilent ``.D``. The simulated GC (``packages/gc-sim``)
        passes its own, along with its own controller (ADR-0015).
    :param data_settle_s: how long a finished run's ``.D`` files must stay
        unchanged before the run is ``done`` (``GC_DATA_SETTLE``).
    """
    # 0.2 (2026-09-25): pressures in bar on the API (read-back key pressure_bar),
    # valve events added/removed. Clients from 0.1 fail loudly, not silently.
    # 0.3 (2026-10-06): run "vial" (autosampler GC), inlet temperatures,
    # injection_source in the read-back. Additive; an autosampler GC refuses
    # a run without a vial (422).
    # 0.4 (2026-10-21): AUX pressures (edit and read-back), and the molsieve
    # window rule and AUX ranges in GET /limits. Additive.
    # 0.5 (2026-11-13): each valve's initial state in the read-back ("valves"),
    # for GC-agent's molsieve check. Additive.
    # 0.6 (2026-11-17): POST /methods/archive, an optional part of the API that
    # a fresh start calls; a method name that isn't a plain name is 422. Additive.
    # 0.7 (2026-11-23): a run is done when its acquisition ended and its data
    # is complete, no longer once the GC is ready again; the server stays busy
    # until then (/health: busy, status "finishing"). A client that starts its
    # next run at once gets 409: it waits for /health's busy to be false.
    # 0.8 (2026-11-26): the autosampler's injection volume (µL; edit and
    # read-back, None on a GC without one), injection_volume_range in GET
    # /limits. Additive.
    app = FastAPI(title="GC ChemStation bridge", version="0.8.0")
    manager = RunManager(controller, als_vials, paths, data_settle_s)
    # Loaded once here even with a limits file: a bad file stops the start.
    active_limits = limits if limits is not None else load_limits(limits_file)

    def current_limits() -> MethodLimits:
        if limits_file is None:
            return active_limits
        try:
            return load_limits(limits_file)
        except (OSError, ValueError, TypeError) as exc:
            raise HTTPException(503, f"limits file does not load, nothing is written: {exc}")

    def method_library(override: Optional[str]) -> Path:
        raw = override or method_dir
        if not raw:
            raise HTTPException(400, "no method_dir in the request and no GC_METHOD_DIR configured")
        try:
            library = Path(manager.paths.local(raw))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not library.is_dir():
            raise HTTPException(400, f"method dir not found: {library}")
        return library

    @app.exception_handler(OSError)
    async def folder_unreadable(request: Request, exc: OSError) -> JSONResponse:
        # A folder the server can't read or write, most often a GC PC share
        # whose SMB mount is down ("Key has expired": the share account's
        # password expired on the GC PC; deployment/README.md). Said as it
        # is, instead of a bare 500, so the agent and the page show why.
        return JSONResponse(
            status_code=503,
            content={"detail": f"a GC PC folder can't be read or written "
                               f"(is its share mounted?): {exc}"},
        )

    if allowed_ips:

        @app.middleware("http")
        async def restrict_ip(
            request: Request, call_next: Callable[[Request], Awaitable[Response]]
        ) -> Response:
            client = request.client.host if request.client else None
            if client not in allowed_ips:
                return JSONResponse(
                    status_code=403, content={"detail": f"IP {client} not allowed"}
                )
            return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "ok": True,
            "busy": manager.busy,
            "status": manager.live_status(),
            "als_vials": manager.als_vials,
        }

    @app.get("/dirs")
    def dirs() -> dict[str, object]:
        return manager.dirs()

    @app.post("/run")
    def run(req: RunRequest) -> dict[str, object]:
        state = manager.start(req)
        # The vial is echoed so a client can tell a server that ignored it
        # (before 0.3) from one that set it.
        return {"run_id": state.run_id, "phase": state.phase.value, "vial": state.vial}

    @app.get("/runs/{run_id}")
    def run_status(run_id: str) -> dict[str, object]:
        s = manager.get(run_id)
        return {
            "run_id": s.run_id,
            "phase": s.phase.value,
            "method": s.method,
            "vial": s.vial,
            "data_path": s.data_path,
            "message": s.message,
        }

    @app.post("/runs/{run_id}/stop")
    def run_stop(run_id: str) -> dict[str, object]:
        s = manager.stop(run_id)
        return {"run_id": s.run_id, "phase": s.phase.value}

    @app.get("/runs/{run_id}/data")
    def run_data(run_id: str) -> dict[str, Optional[str]]:
        s = manager.get(run_id)
        if s.phase != RunPhase.DONE:
            raise HTTPException(409, f"run not done (phase={s.phase.value})")
        return {"run_id": s.run_id, "data_path": s.data_path}

    @app.get("/runs/{run_id}/result")
    def run_result(run_id: str, format: str = "hdf5") -> Response:
        s = manager.get(run_id)
        if s.phase != RunPhase.DONE:
            raise HTTPException(409, f"run not done (phase={s.phase.value})")
        if s.data_path is None:
            raise HTTPException(409, "run done but no data_path recorded")
        if format != "hdf5":
            raise HTTPException(501, f"format {format!r} not supported (use hdf5)")
        convert = to_hdf5
        if convert is None:
            from .parsing import parse_to_hdf5 as convert

        try:
            payload = convert(s.local_data_path, s.run_id)
        except Exception as exc:
            raise HTTPException(500, f"failed to parse {s.data_path}: {exc}")
        return Response(
            content=payload,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{s.run_id}.h5"'},
        )

    # -- method creation/editing (pure file I/O; never touches the bridge) ----

    @app.get("/limits")
    def limits_() -> dict[str, object]:
        return asdict(current_limits())

    @app.get("/methods")
    def list_methods(method_dir: Optional[str] = None) -> list[dict[str, str]]:
        library = method_library(method_dir)
        found = []
        for p in sorted(library.iterdir()):
            if p.suffix.lower() == ".m" and p.is_dir():
                found.append({"name": p.stem, "format": "M"})
            elif p.suffix.lower() == ".amx" and p.is_file():
                found.append({"name": p.stem, "format": "amx"})
        return found

    @app.get("/methods/{name}/parameters")
    def method_params(
        name: str, method_dir: Optional[str] = None, format: Optional[str] = None
    ) -> dict[str, object]:
        library = method_library(method_dir)
        path = resolve_method(library, name, format)
        try:
            params = method_parameters(GCMethod.load(path))
        except MethodError as exc:
            raise HTTPException(500, f"cannot read method: {exc}")
        return {"name": name, "format": _format_of(path), "parameters": params}

    @app.post("/methods")
    def create_method(req: CreateMethodRequest) -> dict[str, object]:
        limits_now = current_limits()
        library = method_library(req.method_dir)
        src = resolve_method(library, req.source, req.source_format)
        new_name = sanitize_name(req.new_name)
        if not new_name:
            raise HTTPException(422, f"new_name {req.new_name!r} contains no usable characters")
        dst = library / f"{new_name}{src.suffix}"
        if dst.exists():
            raise HTTPException(
                409, f"method {dst.name!r} already exists; methods are create-only"
            )
        try:
            method = GCMethod.load(src)
        except MethodError as exc:
            raise HTTPException(500, f"cannot load method template: {exc}")
        try:
            # A structurally impossible edit (bad index, wrong valve count,
            # pressure-mode column, ...) is the client's mistake -> 422.
            if req.oven is not None:
                method.set_oven_program(req.oven.to_program())
            for cf in req.column_flows:
                method.set_column_flow(cf.column, cf.program.to_program())
            for ip in req.inlet_pressures:
                method.set_inlet_pressure(ip.inlet, ip.program.to_program())
            for sr in req.inlet_split_ratios:
                method.set_split_ratio(sr.inlet, sr.split_ratio)
            for it in req.inlet_temperatures:
                method.set_inlet_temperature(it.inlet, it.temperature)
            for ap in req.aux_pressures:
                method.set_aux_pressure(ap.aux, ap.program.to_program())
            if req.valve_events is not None:
                method.set_valve_events(valve_events_from(method, req.valve_events))
            if req.gas_sampling_valve is not None:
                method.set_gas_sampling_valve(
                    req.gas_sampling_valve.load_time, req.gas_sampling_valve.inject_time
                )
            if req.injection_volume is not None:
                method.set_injection_volume(req.injection_volume)
        except MethodError as exc:
            raise HTTPException(422, f"invalid edit: {exc}")
        try:
            method.save_as(dst, limits_now)
        except LimitViolation as exc:
            raise HTTPException(422, detail={"limit_violations": exc.violations})
        except MethodError as exc:
            raise HTTPException(500, f"method edit failed: {exc}")
        # Read back from the file actually written, as the ground truth.
        return {
            "name": new_name,
            "format": _format_of(dst),
            "parameters": method_parameters(GCMethod.load(dst)),
        }

    @app.post("/methods/archive")
    def archive_methods(req: ArchiveMethodsRequest) -> dict[str, object]:
        """Every method but ``keep`` into one new subfolder, ``_archive_<label>``.

        A fresh start's step (GC-agent's ``gc-agent fresh-start``): the method
        list shows the top level only, so the agent sees the kept ones alone.
        Nothing is deleted. Refused, with nothing moved: while a run goes (it
        may be using a method), an empty ``keep``, a name or label that isn't
        plain, a kept method that isn't in the library, a subfolder that exists.
        """
        library = method_library(req.method_dir)
        if manager.busy:
            raise HTTPException(409, "a run is going: methods are archived only between runs")
        if not req.keep:
            raise HTTPException(422, "keep names no method: archiving every method is refused")
        bad = [n for n in [*req.keep, req.label] if not plain_name(n)]
        if bad:
            raise HTTPException(422, f"not plain names: {bad}")
        methods = [p for p in sorted(library.iterdir())
                   if (p.suffix.lower() == ".m" and p.is_dir())
                   or (p.suffix.lower() == ".amx" and p.is_file())]
        missing = sorted(set(req.keep) - {p.stem for p in methods})
        if missing:
            raise HTTPException(422, f"not in the library, so nothing was archived: {missing}")
        folder = library / f"{ARCHIVE_PREFIX}{req.label}"
        if folder.exists():
            raise HTTPException(409, f"{folder.name} exists already; nothing was archived")
        folder.mkdir()
        moved: list[str] = []
        for p in methods:
            if p.stem in req.keep:
                continue
            try:
                p.rename(folder / p.name)
            except OSError as exc:
                raise HTTPException(500, {"error": f"{p.name} could not be moved: {exc}",
                                          "archived": moved, "folder": folder.name})
            moved.append(p.name)
        return {"folder": folder.name, "archived": moved,
                "kept": [p.name for p in methods if p.stem in req.keep]}

    return app


def build_default_app() -> FastAPI:
    """Entry point for uvicorn on the GC PC: builds the controller from env vars.

    Env:
      GC_COMM_DIR        comm directory (default C:\\cs_data\\GC_bluesky)
      GC_ALLOWED_IPS     comma-separated client IP allowlist (optional). e.g.
                         "192.0.2.30". Unset = allow any (rely on the firewall).
      GC_SETTLE_CHECKS   consecutive idle reads to confirm done (default 3)
      GC_SETTLE_INTERVAL seconds between those reads (default 10)
      GC_DONE_POLL       seconds between completion polls (default 10)
      GC_DATA_SETTLE     seconds a finished run's .D files must stay unchanged
                         before the run is done (default 5)
      GC_START_TIMEOUT   seconds for a run to start acquiring (default 60).
                         With an autosampler: oven cool-down plus the
                         syringe washes before the injection
      GC_LIMITS_FILE     JSON file with hard limits for generated methods
                         (default: the packaged limits.json, pinned to the
                         value envelope of the current validated methods —
                         widen deliberately via an instrument-specific copy).
                         Read again at every POST /methods and GET /limits:
                         an edit takes effect without a restart
      GC_METHOD_DIR      method library dir for the /methods endpoints
                         (default c:\\cs_data\\1\\Methods, i.e. _MethPath$)
      GC_PATH_MAP        only for a server that is not on the GC PC: each
                         folder ChemStation uses (data, methods) and where
                         this server reaches it, e.g.
                         "D:\\Data=/mnt/gc/data;C:\\Methods=/mnt/gc/methods".
                         Requests and the settings above keep ChemStation's
                         names; a data_dir outside these folders gets 422
      GC_ALS_VIALS       autosampler vials a run may name, in ChemStation's
                         numbering, e.g. "101-116" or "101,103" (a GC with a liquid autosampler only). Set:
                         every run must name one of them. Unset: no vials.

    The timing vars default to conservative values good for a real GC.
    Lower them for a fast dress rehearsal against scripts/fake_chemstation.py.
    """
    import os

    comm_dir = os.environ.get("GC_COMM_DIR", r"C:\cs_data\GC_bluesky")
    raw_ips = os.environ.get("GC_ALLOWED_IPS", "").strip()
    raw_vials = os.environ.get("GC_ALS_VIALS", "").strip()
    raw_paths = os.environ.get("GC_PATH_MAP", "").strip()
    allowed = {ip.strip() for ip in raw_ips.split(",") if ip.strip()} or None
    bridge = ChemStationBridge(comm_dir)
    controller = GCController(
        bridge,
        settle_checks=int(os.environ.get("GC_SETTLE_CHECKS", "3")),
        settle_interval=float(os.environ.get("GC_SETTLE_INTERVAL", "10")),
        done_poll=float(os.environ.get("GC_DONE_POLL", "10")),
        start_timeout=float(os.environ.get("GC_START_TIMEOUT", "60")),
    )
    return create_app(
        controller,
        allowed_ips=allowed,
        limits_file=os.environ.get("GC_LIMITS_FILE") or None,
        method_dir=os.environ.get("GC_METHOD_DIR", r"c:\cs_data\1\Methods"),
        als_vials=parse_vials(raw_vials) if raw_vials else None,
        paths=parse_path_map(raw_paths) if raw_paths else None,
        data_settle_s=float(os.environ.get("GC_DATA_SETTLE", "5")),
    )
