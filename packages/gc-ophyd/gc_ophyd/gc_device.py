"""GC detector -- control + raw persistence (area-detector pattern, ADR-0002).

A lean, Bluesky-readable "detector" that emits **scalars only**. On ``trigger()``
it starts one injection through its transport client (``gc_client``); when the
run completes it fetches the ChromStream HDF5 payload, parses it, and **writes
the raw chromatogram rows to Tiled itself** (via ``ChromatogramStore``) --
*before* the trigger status finishes, hence before any event references them.
``read()`` then reports conditions plus a ``data_ref`` string -- the catalog
path where the raw rows live -- so every table row points at its raw data
explicitly.

Reduction (peak integration) deliberately does NOT happen here; whoever does it
dereferences ``locator()`` and reads the rows back from Tiled.

Swap the client to switch between the real GC (``HTTPGCClient``) and instant
replay for testing (``ReplayGCClient``) -- the device code is identical.

This duck-types the Bluesky reader/triggerable interface directly rather than
pulling in EPICS machinery.
"""

from __future__ import annotations

import json
import threading
import time as _time

import pandas as pd
from ophyd.status import Status

from .parsing import ChannelData, load_experiment_hdf5
from .store import STORE_CLASSES, ChromatogramStore

# Terminal phases of the gc-automation run lifecycle.
_FAILED_PHASES = {"error", "stopped"}


class MethodNotFoundError(Exception):
    """``set_method()`` was given a name the GC server doesn't have.

    ChemStation's ``LoadMethod`` doesn't error on a missing name -- it
    silently keeps the previously loaded method (2026-08 incident: a mistyped
    name produced a normal-looking run using the stale method, no error
    surfaced anywhere). Checking existence up front, before the name is even
    committed to ``self._client.method``, catches this at the plan-authoring
    mistake, not after a wasted ~10-15 min injection.
    """


class GCDetector:
    """Drive one GC injection per trigger through a gc_client transport.

    Parameters
    ----------
    client : HTTPGCClient | ReplayGCClient
        The transport (see ``gc_client``); its ``.config`` is recorded in the
        run's descriptor via ``describe_configuration()``.
    store : ChromatogramStore
        Door-2 raw store; rows are appended at trigger-completion.
    name : str
        Ophyd device name.
    """

    def __init__(self, client, store: ChromatogramStore, name="gc"):
        self.name = name
        self.parent = None
        self._client = client
        self._store = store

        self._seq = 0  # injection counter; matches Bluesky event seq_num (1-based)
        self._last: dict[str, ChannelData] | None = None
        self._last_method: str | None = None  # method that produced self._last
        self._last_method_parameters_json: str | None = None  # ditto, JSON-serialized
        self._last_vial: int | None = None  # autosampler vial of self._last
        self._method_parameters: dict | None = None  # set by set_method(); pinned per trigger
        self._data_ref: str | None = None  # "gc_raw/<uid>", set per run
        self._run_id: str | None = None  # server run id of the last injection
        self._data_path: str | None = None  # .D path on the GC PC (provenance)
        self._active_run_id: str | None = None  # in-flight run, for stop()

    # --- campaign lifecycle -------------------------------------------------
    def set_campaign(self, campaign_key: str, metadata: dict | None = None) -> str:
        """Open the raw store for this run; call right after ``open_run``."""
        self._data_ref = self._store.open_campaign(campaign_key, metadata)
        self._seq = 0
        self._last = None
        return self._data_ref

    def set_storage(self, layout: str) -> None:
        """Choose the raw-store layout for the next campaign (ADR-0004).

        Must be called before ``set_campaign()`` -- the layout is stamped on
        the Tiled container when the campaign opens and can't change once a
        row has landed there (a stacked campaign fed a variable-length trace
        fails loudly instead; see ``StackedChromatogramStore``). ``layout``
        is ``"stacked"`` (fixed-method campaigns) or ``"per_injection"``
        (the method varies per cycle, e.g. via ``set_method()``).
        """
        assert self._data_ref is None, "set_storage() must precede set_campaign()"
        try:
            store_cls = STORE_CLASSES[layout]
        except KeyError:
            raise ValueError(
                f"layout must be one of {sorted(STORE_CLASSES)}, got {layout!r}"
            ) from None
        self._store = store_cls(
            self._store.client, minutes_per_chunk=self._store.minutes_per_chunk
        )

    def set_method(self, name: str) -> None:
        """Select the GC method for subsequent triggers (closed-loop cycles).

        Fetches ``name``'s full parameters (oven, columns, inlets,
        valve_events) from the server first -- a blocking call bounded by the
        client's HTTP timeout -- and raises :class:`MethodNotFoundError` if
        it doesn't exist. This doubles as existence check and parameter
        capture (one request, not two): the *exact* settings that produced
        each injection go on record, not just the name. Only once confirmed
        does this become the instant local change it used to always be: both
        transport clients hold ``method`` as a plain attribute that
        ``start()`` reads per call, so the instrument only sees it when the
        next injection starts. Recorded per injection (``read()``'s
        ``method_id``/``method_parameters`` and, in the per-injection layout,
        on each raw-data node).
        """
        parameters = self._client.get_method_parameters(name)
        if parameters is None:
            raise MethodNotFoundError(
                f"GC method {name!r} not found on the server -- check the "
                "name (generated methods get a timestamp suffix, e.g. "
                f"{name}_144247)."
            )
        self._client.method = name
        self._method_parameters = parameters

    @property
    def method_parameters(self) -> dict | None:
        """The parameters ``set_method`` read for the next injection (None
        before it was called): what the gateway's checks look at before it
        triggers."""
        return self._method_parameters

    def set_vial(self, vial: int | None) -> None:
        """Select the autosampler vial for subsequent triggers (liquid GC).

        Like :meth:`set_method`, an instant local change the next injection
        picks up; recorded per injection as ``vial`` in ``read()``. ``None``
        for a gas-sampling-valve GC. Which vials exist is the GC server's
        decision (``GC_ALS_VIALS``): it refuses a vial it does not allow, and
        on an autosampler GC a run without one.
        """
        if vial is not None and (isinstance(vial, bool) or not isinstance(vial, int) or vial < 1):
            raise ValueError(f"vial must be a positive integer or None, got {vial!r}")
        self._client.vial = vial

    def locator(self) -> dict:
        """Where the latest injection's raw rows sit in Tiled.

        For whoever reads the rows: ``{"path": "gc_raw/<uid>",
        "row_key": n}``. Explicit ``row_key`` (not "latest row") keeps the
        lookup drift-proof.
        """
        assert self._seq > 0, "locator() called before trigger()"
        return {"path": self._data_ref, "row_key": self._seq}

    # --- triggerable --------------------------------------------------------
    def trigger(self) -> Status:
        """Start one injection; complete once the raw rows are safe in Tiled."""
        assert self._data_ref is not None, "set_campaign() called before trigger()"
        self._seq += 1
        row_key = self._seq
        status = Status()

        def _acquire():
            try:
                # Pin the method name (and its parameters) now: the plan may
                # set_method() for the NEXT cycle while this worker thread is
                # still finishing.
                method = self._client.method
                method_parameters = self._method_parameters
                vial = self._client.vial
                # None if set_method() was never called (constructor-default
                # method, no parameters fetch has happened) -- omit the field
                # entirely rather than record a "null" (a None-valued node
                # metadata attribute breaks Tiled's HDF5 export; see the
                # 2026-08 instrument-field incident).
                method_parameters_json = (
                    json.dumps(method_parameters) if method_parameters is not None else None
                )
                run_id = self._client.start(label=f"inj{row_key:04d}")
                self._active_run_id = run_id
                state = self._wait_for_run(run_id)
                payload = self._client.fetch_result(run_id)
                channels = load_experiment_hdf5(payload)
                # The HDF5 wire format drops the method name (see
                # load_experiment_hdf5); the device knows what it requested.
                # method_id is a per-injection fact now that set_method() can
                # change it between cycles; the invariant fill is kept for the
                # stacked layout's node metadata (where it cannot vary).
                for cd in channels.values():
                    cd.per_injection_meta["method_id"] = method
                    if method_parameters_json is not None:
                        cd.per_injection_meta["method_parameters"] = method_parameters_json
                    if not cd.invariant_meta.get("method_id"):
                        cd.invariant_meta["method_id"] = method
                    if not cd.invariant_meta.get("instrument"):
                        cd.invariant_meta["instrument"] = self._client.instrument
                # Raw-first ordering: rows land in Tiled before the status
                # completes, hence before any event references them.
                self._store.append(channels, row_key)
                self._last = channels
                self._last_method = method
                self._last_method_parameters_json = method_parameters_json
                self._last_vial = vial
                self._run_id = run_id
                self._data_path = state.get("data_path")
            except Exception as exc:
                status.set_exception(exc)
            else:
                status.set_finished()
            finally:
                self._active_run_id = None

        threading.Thread(target=_acquire, daemon=True).start()
        return status

    def _wait_for_run(self, run_id: str) -> dict:
        """Poll until the run reaches a terminal phase; return the final state."""
        # Backstop in case the server never reports a terminal phase (it has
        # its own timeout_s, so this should only fire if the server is gone).
        # The server's timeout counts from the run's start, after the oven's
        # cool-down and the washes, so the wait begins again there.
        backstop = self._client.timeout_s + 60.0
        deadline = _time.monotonic() + backstop
        running = False
        while True:
            state = self._client.poll(run_id)
            phase = state["phase"]
            if phase == "running" and not running:
                running = True
                deadline = _time.monotonic() + backstop
            if phase == "done":
                return state
            if phase in _FAILED_PHASES:
                raise RuntimeError(
                    f"GC run {run_id} ended as {phase!r}: {state.get('message')}"
                )
            if _time.monotonic() > deadline:
                raise TimeoutError(
                    f"GC run {run_id} reached no terminal phase within backstop"
                )
            _time.sleep(self._client.poll_period)

    def ready(self) -> bool:
        """The GC can take the next injection: its server is not busy.

        A trigger completes once the run's data is in Tiled, which can be
        while the GC still gets ready again (the oven cooling down); the plan
        waits for this before its next injection (``RunContext.wait_for_gc``).
        """
        return self._client.ready()

    def stop(self) -> None:
        """Abort the in-flight acquisition, if any (a method takes ~10-15 min)."""
        run_id = self._active_run_id
        if run_id is not None:
            self._client.stop(run_id)

    # --- readable -----------------------------------------------------------
    # Reactor conditions (T, flow, composition) are NOT reported here -- they
    # come from their own devices (OPC), read into the same event bundle by
    # the plan. This device reports only what the GC knows.
    def read(self) -> dict:
        assert self._last is not None, "read() called before trigger()"
        ts = _time.time()
        any_ch = next(iter(self._last.values()))
        inj_time = any_ch.per_injection_meta["injection_time"]
        sample_name = any_ch.per_injection_meta["sample_name"]

        out: dict[str, dict] = {}

        def put(key, value):
            out[f"{self.name}_{key}"] = {"value": value, "timestamp": ts}

        put("row_key", self._seq)
        put("data_ref", self._data_ref)
        put("run_id", self._run_id or "")
        put("data_path", self._data_path or "")  # .D on the GC PC (opaque)
        put("method_id", self._last_method or "")  # per-injection: see set_method()
        put("method_parameters", self._last_method_parameters_json or "")  # JSON; "" if never set
        put("vial", self._last_vial or 0)  # autosampler vial; 0 = none (valve injection)
        put("sample_name", sample_name or "")
        put("injection_time", pd.Timestamp(inj_time).isoformat())
        return out

    def describe(self) -> dict:
        src = f"gc://{self.name}"
        out: dict[str, dict] = {}

        def put(key, dtype, units=None, shape=None):
            d = {"source": src, "dtype": dtype, "shape": shape or []}
            if units is not None:
                d["units"] = units
            out[f"{self.name}_{key}"] = d

        put("row_key", "integer")
        put("data_ref", "string")  # Tiled catalog path of the raw rows
        put("run_id", "string")  # GC-server run id (== .D file name)
        put("data_path", "string")  # .D path on the GC PC
        put("method_id", "string")  # method that produced THIS injection
        put("method_parameters", "string")  # JSON dump: oven/columns/inlets/valve_events
        put("vial", "integer")  # autosampler vial of THIS injection; 0 = none
        put("sample_name", "string")
        put("injection_time", "string")  # ISO 8601, file-sourced
        return out

    # --- configuration: the instrument settings are recorded per run ---------
    def read_configuration(self) -> dict:
        ts = _time.time()
        return {
            f"{self.name}_{key}": {"value": value, "timestamp": ts}
            for key, value in self._client.config.items()
        }

    def describe_configuration(self) -> dict:
        out: dict[str, dict] = {}
        for key, value in self._client.config.items():
            dtype = "number" if isinstance(value, (int, float)) else "string"
            out[f"{self.name}_{key}"] = {
                "source": f"gc://{self.name}",
                "dtype": dtype,
                "shape": [],
            }
        return out

    @property
    def hints(self) -> dict:
        return {"fields": []}
