"""Swappable GC server transport (the device-boundary testing seam, ADR-0002).

``GCDetector`` drives the GC through a client object; swapping the client is
the *entire* difference between production and testing. Both clients expose the
same duck-typed surface (no ABC needed for lab code):

    start(label) -> run_id          # begin one injection, non-blocking
    vial: int | None                # autosampler vial for start() (liquid GC), else None
    poll(run_id) -> {"phase", "data_path", "message"}
    ready() -> bool                 # the GC can take the next run (server not busy)
    fetch_result(run_id) -> bytes   # ChromStream HDF5 (the wire contract)
    stop(run_id) -> None            # abort the acquisition
    get_method_parameters(name) -> dict | None  # oven/columns/inlets/valve_events,
                                     # or None if name doesn't exist (set_method's guard)
    poll_period: float              # seconds between polls
    timeout_s: float                # server-side max run duration
    config: dict                    # recorded via describe_configuration()

Phases follow the gc-automation server contract
(``packages/gc-automation/src/gc_automation/server.py``):
``starting -> running -> done`` or ``error`` / ``stopped``. Since gc-automation
0.7 a run is ``done`` when its acquisition ended, while the GC may still be
getting ready again (the oven cooling down): the server is busy until then,
so the next ``start`` waits for ``ready()``.

``HTTPGCClient`` talks to the FastAPI server on the GC Windows PC. Its calls
are blocking httpx -- fine, because they only run inside the device's worker
thread, never in the RunEngine loop.

``ReplayGCClient`` replays a local ``.D`` folder through the *same* ChromStream
HDF5 wire format with zero (or configurable) wait, so tests exercise the
identical parsing path without a server or instrument.
"""

from __future__ import annotations

import copy
import pathlib
import tempfile
import time

import httpx


class MethodExists(Exception):
    """``create_method`` hit a 409 -- the name is already taken (create-only).

    ``POST /methods`` never overwrites; a repeated campaign ``TAG`` collides
    here at iteration 0. Carries the offending ``name``.
    """

    def __init__(self, name: str):
        self.name = name
        super().__init__(f"GC method {name!r} already exists (create-only, 409)")


class MethodCreateRejected(Exception):
    """``create_method`` hit a 422 -- the edit violated a hard limit or was invalid.

    The GC server (ADR-0003) is the sole limits enforcer: an out-of-range oven
    temperature or head pressure is refused here, not on our side. ``.violations``
    is the parsed ``detail["limit_violations"]`` list (empty when the detail was a
    plain-string "invalid edit" message); ``.detail`` is the raw server detail.
    The plan turns this into a ``rejected`` observation and re-asks.
    """

    def __init__(self, detail, violations=None):
        self.detail = detail
        self.violations = list(violations) if violations else []
        super().__init__(f"GC method creation rejected (422): {detail}")


class HTTPGCClient:
    """Client for the gc-automation FastAPI server on the GC PC.

    Parameters mirror the server's ``RunRequest``: ``method`` is the name of a
    pre-validated ChemStation method (no ``.M``), ``data_dir`` the Windows data
    root, ``experiment_name`` the campaign subfolder grouping injections.
    ``transport`` is a test hook (``httpx.MockTransport``).

    ``method_dir`` is the method-library directory, sent on **both** the
    ``get_method_parameters()`` lookup and ``start()``'s ``/run`` request, so
    the method that is checked is the method that is loaded. Make sure to include.

    ``vial`` is the autosampler vial of a liquid-injection GC (gc-automation
    ``NEW_GC.md`` §8), read by ``start()`` per call like ``method``; ``None`` on a
    gas-sampling-valve GC. A server that runs an autosampler refuses a run
    without one.
    """

    def __init__(
        self,
        base_url: str,
        method: str,
        data_dir: str,
        experiment_name: str,
        timeout_s: float = 1800.0,
        poll_period: float = 5.0,
        instrument: str | None = None,
        method_dir: str | None = None,
        vial: int | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.method = method
        self.vial = vial
        self.data_dir = data_dir
        self.experiment_name = experiment_name
        self.timeout_s = timeout_s
        self.poll_period = poll_period
        self.instrument = instrument
        self.method_dir = method_dir
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=30.0, transport=transport
        )

    @property
    def config(self) -> dict:
        return {
            "transport": "http",
            "base_url": str(self._http.base_url),
            "method": self.method,
            "instrument": self.instrument,
            "method_dir": self.method_dir,
            "data_dir": self.data_dir,
            "experiment_name": self.experiment_name,
            "timeout_s": self.timeout_s,
            "poll_period": self.poll_period,
        }

    def start(self, label: str) -> str:
        body = {
            "method": self.method,
            "method_dir": self.method_dir,  # None -> the server's own default
            "data_dir": self.data_dir,
            "experiment_name": self.experiment_name,
            "label": label,
            "timeout_s": self.timeout_s,
        }
        vial = self.vial
        if vial is not None:
            body["vial"] = vial
        resp = self._http.post("/run", json=body)
        if resp.status_code == 409:
            raise RuntimeError(
                "GC busy: a run is already in progress (409). "
                "One injection at a time -- did the plan double-trigger?"
            )
        resp.raise_for_status()
        doc = resp.json()
        run_id = doc["run_id"]
        if vial is not None and doc.get("vial") != vial:
            # A server before gc-automation 0.3 ignores the field and would
            # inject from whatever vial ChemStation still has selected.
            self.stop(run_id)
            raise RuntimeError(
                f"GC server did not confirm vial {vial} (answered {doc.get('vial')!r}); "
                f"run {run_id} stopped. Is the server older than gc-automation 0.3?"
            )
        return run_id

    def poll(self, run_id: str) -> dict:
        resp = self._http.get(f"/runs/{run_id}")
        resp.raise_for_status()
        doc = resp.json()
        return {
            "phase": doc["phase"],
            "data_path": doc.get("data_path"),
            "message": doc.get("message"),
        }

    def ready(self) -> bool:
        """The GC server can take a run: ``/health`` says it is not busy.

        After a run is ``done`` the server stays busy while the GC gets ready
        again (the oven cooling down). Not busy, ``/health`` reads the GC's
        status once through the bridge.
        """
        resp = self._http.get("/health")
        resp.raise_for_status()
        return resp.json()["busy"] is False

    def fetch_result(self, run_id: str) -> bytes:
        # The HDF5 payload is a few hundred KB but the server parses the .D
        # on demand -- allow it more time than a status poll.
        resp = self._http.get(
            f"/runs/{run_id}/result", params={"format": "hdf5"}, timeout=120.0
        )
        resp.raise_for_status()
        return resp.content

    def stop(self, run_id: str) -> None:
        self._http.post(f"/runs/{run_id}/stop").raise_for_status()

    def get_method_parameters(self, name: str) -> dict | None:
        """Every editable group of ``name``: oven, columns, inlets, valve_events.

        ``None`` if ``name`` doesn't exist -- this doubles as ``set_method``'s
        existence check, one request instead of two. Blocking, bounded by the
        client's 30s HTTP timeout. Guards against the 2026-08 incident: a
        method name that doesn't exist doesn't raise a ChemStation error at
        run time, it just silently keeps the previously loaded method --
        catching a typo/stale name here, before ``set_method`` commits to it,
        is cheaper than discovering it after a wasted run.

        Looks in ``method_dir`` when configured, else the server's default --
        see the class docstring on keeping those in sync.
        """
        params = {"method_dir": self.method_dir} if self.method_dir else {}
        resp = self._http.get(f"/methods/{name}/parameters", params=params)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()["parameters"]

    def create_method(self, body: dict) -> dict:
        """Create a new method from a template via create-only ``POST /methods``.

        ``body`` is ``{source, new_name, oven?, inlet_pressures?, aux_pressures?, valve_events?}``
        (the flat ChemStation-edit groups ``method_factory.py`` builds). The
        configured ``method_dir`` is injected when absent so the template that is
        read is the library the method is written to. Maps the two failure
        statuses to typed exceptions: 409 -> :class:`MethodExists`, 422 ->
        :class:`MethodCreateRejected` (with ``limit_violations`` parsed out).
        Returns the server JSON, whose ``parameters`` are the read-back method.
        """
        payload = dict(body)
        if self.method_dir and "method_dir" not in payload:
            payload["method_dir"] = self.method_dir
        resp = self._http.post("/methods", json=payload, timeout=60.0)
        if resp.status_code == 409:
            raise MethodExists(payload.get("new_name", "<unknown>"))
        if resp.status_code == 422:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = resp.text
            violations = detail.get("limit_violations", []) if isinstance(detail, dict) else []
            raise MethodCreateRejected(detail, violations)
        resp.raise_for_status()
        return resp.json()


class ReplayGCClient:
    """Replays a local ``.D`` folder as if the GC server had produced it.

    ``fetch_result`` builds *real* ChromStream HDF5 bytes (the same
    ``Experiment.to_hdf5`` recipe the gc-automation server uses), so the
    device's parsing path is identical to production.

    Parameters
    ----------
    dot_d_path : str | Path
        The ``.D`` directory replayed for every injection.
    run_seconds : float
        Simulated acquisition time (0 = instant; real GC is ~10-15 min).
    settle_seconds : float
        Simulated time the GC takes to be ready again after a run (the oven
        cooling down): ``ready()`` is False that long after the run is done.
    fail_on : int, optional
        Test hook: the Nth ``start()`` (1-based) produces a run whose phase is
        ``error``, to exercise the device's failure path.
    known_methods : set[str], optional
        Test hook for ``get_method_parameters()``: if given, only names in
        this set "exist" (exercises ``GCDetector.set_method``'s guard);
        others return ``None``. ``None`` (default) accepts any name --
        replay has no real method library.
    method_parameters : dict[str, dict], optional
        Test hook for ``get_method_parameters()``: name -> parameter dict.
        A known name with no entry here gets ``{}`` (replay has no real
        method files to read parameters from).
    reject_if : Callable[[dict], str | None], optional
        Test hook for ``create_method()``: called with the request body; a
        truthy return simulates a 422 (its value becomes the rejection reason /
        a single ``limit_violations`` entry). ``None`` (default) never rejects.
    """

    def __init__(
        self,
        dot_d_path,
        run_seconds: float = 0.0,
        poll_period: float = 0.02,
        method: str = "replay",
        instrument: str = "replay",
        fail_on: int | None = None,
        known_methods: set[str] | None = None,
        method_parameters: dict[str, dict] | None = None,
        reject_if=None,
        vial: int | None = None,
        settle_seconds: float = 0.0,
    ):
        self._path = pathlib.Path(dot_d_path)
        self.vial = vial
        self.run_seconds = run_seconds
        self.settle_seconds = settle_seconds
        self._last_started_at: float | None = None
        self.poll_period = poll_period
        self.method = method
        self.instrument = instrument
        self.timeout_s = max(30.0, run_seconds * 2)
        self.fail_on = fail_on
        self.known_methods = known_methods
        self._method_parameters = dict(method_parameters or {})
        self.reject_if = reject_if

        self._starts = 0
        # run_id -> {"vial", "started_at": float, "failed": bool, "stopped": bool}
        self._runs: dict[str, dict] = {}

    @property
    def config(self) -> dict:
        return {
            "transport": "replay",
            "replay_path": str(self._path),
            "method": self.method,
            "instrument": self.instrument,
            "run_seconds": self.run_seconds,
            "poll_period": self.poll_period,
            "timeout_s": self.timeout_s,
        }

    def start(self, label: str) -> str:
        self._starts += 1
        run_id = f"{label}-replay{self._starts:04d}"
        self._last_started_at = time.monotonic()
        self._runs[run_id] = {
            "vial": self.vial,  # what the real server would have injected from
            "started_at": self._last_started_at,
            "failed": self.fail_on is not None and self._starts == self.fail_on,
            "stopped": False,
        }
        return run_id

    def poll(self, run_id: str) -> dict:
        run = self._runs[run_id]
        if run["stopped"]:
            return {"phase": "stopped", "data_path": None, "message": "aborted"}
        if time.monotonic() - run["started_at"] < self.run_seconds:
            return {"phase": "running", "data_path": None, "message": None}
        if run["failed"]:
            return {
                "phase": "error",
                "data_path": None,
                "message": f"simulated failure (fail_on={self.fail_on})",
            }
        return {"phase": "done", "data_path": str(self._path), "message": None}

    def ready(self) -> bool:
        if self._last_started_at is None:
            return True
        return time.monotonic() - self._last_started_at >= self.run_seconds + self.settle_seconds

    def fetch_result(self, run_id: str) -> bytes:
        import chromstream as cs

        exp = cs.Experiment(name=run_id)
        exp.add_mult_chromatograms(str(self._path))
        # Experiment.to_hdf5 writes to a path (no buffer support) -- same
        # temp-file round-trip as gc_automation.parsing.parse_to_hdf5.
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "experiment.h5"
            exp.to_hdf5(out, overwrite=True)
            return out.read_bytes()

    def stop(self, run_id: str) -> None:
        self._runs[run_id]["stopped"] = True

    def get_method_parameters(self, name: str) -> dict | None:
        if self.known_methods is not None and name not in self.known_methods:
            return None
        return self._method_parameters.get(name, {})

    def create_method(self, body: dict) -> dict:
        """In-process twin of ``HTTPGCClient.create_method``.

        Registers the created method (template params + applied edits) into
        ``known_methods`` / ``method_parameters`` so a subsequent
        ``set_method(new_name)`` works in the no-hardware optimization loop.
        Honours the ``reject_if`` hook (-> :class:`MethodCreateRejected`) and the
        create-only 409 rule (-> :class:`MethodExists`).
        """
        name = body["new_name"]
        if self.reject_if is not None:
            reason = self.reject_if(body)
            if reason:
                violations = [reason] if isinstance(reason, str) else list(reason)
                raise MethodCreateRejected(reason, violations)
        exists = name in self._method_parameters or (
            self.known_methods is not None and name in self.known_methods
        )
        if exists:
            raise MethodExists(name)

        readback = copy.deepcopy(self._method_parameters.get(body.get("source"), {}))
        if "oven" in body:
            readback["oven"] = copy.deepcopy(body["oven"])
        for entry in body.get("inlet_pressures", []):
            inlets = readback.setdefault("inlets", [])
            program = copy.deepcopy(entry["program"])
            for item in inlets:
                if item.get("inlet") == entry["inlet"]:
                    item["pressure_bar"] = program
                    break
            else:
                inlets.append({"inlet": entry["inlet"], "pressure_bar": program})
        for entry in body.get("aux_pressures", []):
            auxes = readback.setdefault("aux_pressures", [])
            program = copy.deepcopy(entry["program"])
            for item in auxes:
                if item.get("aux") == entry["aux"]:
                    item["pressure_bar"] = program
                    break
            else:
                auxes.append({"aux": entry["aux"], "pressure_bar": program})
        if "valve_events" in body:
            readback["valve_events"] = copy.deepcopy(body["valve_events"])

        self._method_parameters[name] = readback
        if self.known_methods is not None:
            self.known_methods.add(name)
        return {"parameters": readback}
