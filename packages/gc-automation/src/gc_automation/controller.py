"""High-level GC ChemStation control built on the file bridge.

Loads pre-validated methods *by name* (never edits registers — see AGENTS.md
§3), starts runs, waits for completion, and reports where the data landed. Does
not parse ``.D`` traces (out of scope; a downstream parser handles that).

All ChemStation paths are Windows paths on the target machine; this module
passes them through verbatim.
"""

from __future__ import annotations

import ntpath
import time
from dataclasses import dataclass
from typing import Optional

from .backend import BridgeError, ChemStationBridge
from .status import AvailStatus, ErrorStatus, RunningStatus, Status, str_to_status


class MethodSwitchError(Exception):
    """``LoadMethod`` did not actually switch to the requested method.

    ChemStation does not raise a Command Processor error for a method name
    that doesn't exist in the given directory -- it silently keeps whatever
    method was already loaded (confirmed by a 2026-08 incident: a mistyped
    name produced a normal-looking run using the stale method, no error
    surfaced anywhere in the bridge or the run result). So ``switch_method``
    always reads ``_MethFile$`` back and raises this if it doesn't match.
    """


class VialError(Exception):
    """ChemStation did not take the requested autosampler vial number.

    Raised when ``_ALSBOTTLE1`` does not read back as the vial just set:
    otherwise the run would silently inject from whatever vial the register
    still held (the same silent-failure pattern as :class:`MethodSwitchError`).
    """


def _as_dir(path: str) -> str:
    """Ensure a Windows directory path ends in a separator.

    ``LoadMethod "<dir>", "<name>.M"`` concatenates its two arguments as-is,
    so a directory without a trailing separator silently resolves to nothing.
    """
    return path if path.endswith(("\\", "/")) else path + "\\"


def _same_method(loaded: str, requested: str) -> bool:
    """Compare ``_MethFile$`` (e.g. ``PRES_2_5.M`` or a full Windows path) to a
    requested method name (no ``.M``, no directory)."""
    name = ntpath.basename(loaded.strip())
    if name.lower().endswith(".m"):
        name = name[:-2]
    return name.lower() == requested.lower()


@dataclass(frozen=True)
class ChemStationDirs:
    """The method / sequence / data directories ChemStation is configured with."""

    method_dir: str
    sequence_dir: str
    data_dirs: list[str]


class GCController:
    """Drive a GC method run end-to-end over the bridge.

    :param bridge: a connected :class:`ChemStationBridge`.
    :param settle_checks: how many consecutive "not running" reads confirm a run
        is truly finished (guards against transient idle states mid-run).
    :param settle_interval: seconds between those confirming reads.
    :param start_timeout: seconds to wait for a run to start acquiring. On a
        GC with an autosampler this covers the oven cooling down and the
        syringe washes before the injection.
    """

    def __init__(
        self,
        bridge: ChemStationBridge,
        *,
        settle_checks: int = 3,
        settle_interval: float = 10.0,
        done_poll: float = 10.0,
        start_timeout: float = 60.0,
    ) -> None:
        self.bridge = bridge
        self.settle_checks = settle_checks
        self.settle_interval = settle_interval
        self.done_poll = done_poll
        self.start_timeout = start_timeout

    # -- status --------------------------------------------------------------

    def status(self) -> Status:
        """Current acquisition status (mapped from ``AcqStatus$``)."""
        try:
            raw = self.bridge.get_text("AcqStatus$")
        except BridgeError:
            return ErrorStatus.NORESPONSE
        try:
            return str_to_status(raw)
        except KeyError:
            # Unknown GC status string — surface it (status enums are provisional).
            return ErrorStatus.MALFORMED

    def is_available(self) -> bool:
        """True when ChemStation is idle/ready (safe to read data back)."""
        return isinstance(self.status(), AvailStatus)

    def acquisition_over(self) -> bool:
        """True when the GC reports a status other than ``RUN``.

        An error status (``NORESPONSE``, ``MALFORMED``, ``ERROR``, ...) is not
        an answer about the run, so it never counts as its end. On the liquid
        GC ``RUN`` is followed by ``NOTREADY`` while the oven cools, then
        ``PRERUN`` (measured 2026-11-23).
        """
        status = self.status()
        return status is not RunningStatus.RUN and not isinstance(status, ErrorStatus)

    def _confirm(self, check, checks: int) -> bool:
        """Require ``checks`` consecutive true reads, ``settle_interval`` apart."""
        for i in range(checks):
            if not check():
                return False
            if i < checks - 1:
                time.sleep(self.settle_interval)
        return True

    def _confirm_finished(self) -> bool:
        """Require several consecutive available reads before declaring done."""
        return self._confirm(self.is_available, self.settle_checks)

    # -- method & run --------------------------------------------------------

    def switch_method(self, name: str, method_dir: Optional[str] = None) -> None:
        """Load an existing ``.M`` method by name.

        :param name: method name without the ``.M`` suffix.
        :param method_dir: directory holding the method; defaults to
            ChemStation's configured method path (``_MethPath$``). A trailing
            separator is added if missing -- ChemStation concatenates the two
            arguments verbatim, so ``"...\\Automation"`` + ``"X.M"`` looks for
            ``...\\AutomationX.M`` and quietly finds nothing (2026-08).
        :raises MethodSwitchError: if ``name`` doesn't exist in ``method_dir``
            (or ``_MethPath$``) -- see :class:`MethodSwitchError` for why this
            check exists.
        """
        if method_dir is None:
            self.bridge.execute("LoadMethod _MethPath$, " + f'"{name}.M"')
        else:
            self.bridge.execute(f'LoadMethod "{_as_dir(method_dir)}", "{name}.M"')
        loaded = self.current_method()
        if not _same_method(loaded, name):
            raise MethodSwitchError(
                f"LoadMethod did not switch to {name!r} -- ChemStation still "
                f"reports {loaded!r} loaded. Check the name and method_dir="
                f"{method_dir!r} (a wrong/missing method_dir is a common cause: "
                "generated methods often live in a subdirectory, not "
                "_MethPath$'s root)."
            )

    def set_vial(self, vial: int) -> None:
        """Select the front autosampler's vial for the next ``RunMethod``.

        ``RunMethod`` builds the run's sample information from ChemStation's
        global Command Processor variables, among them ``_ALSBOTTLE1`` as the
        front injector's ``VialNumber`` (Agilent's own comment and code in
        ChemStation's ``BlastMacroandExec.mac``, ``BFW_RunMethod``).
        So the vial is set there just before the run. Confirmed on the liquid GC
        (2026-10-07, ``NEW_GC.md`` §8): the injector then draws from this
        vial.

        :raises VialError: if ``_ALSBOTTLE1`` does not read back as ``vial``.
        """
        self.bridge.execute(f"_ALSBOTTLE1 = {int(vial)}")
        actual = self.bridge.get_number("_ALSBOTTLE1")
        if actual != vial:
            raise VialError(
                f"set _ALSBOTTLE1 = {vial}, but ChemStation reads back {actual}"
            )

    def current_method(self) -> str:
        """Name of the currently loaded method (``_MethFile$``)."""
        return self.bridge.get_text("_MethFile$")

    def start_run(self, data_dir: str, data_file_name: str) -> None:
        """Start acquiring the current method into ``data_dir``.

        Writes a ``.D`` folder named ``data_file_name`` inside ``data_dir``.
        Blocks only until ChemStation confirms the ``RunMethod`` command ran
        (``RunMethod`` returns once the run has started, not when it finishes).
        Use :meth:`wait_until_done` to await completion.
        """
        self.bridge.execute(f'RunMethod "{data_dir}",, "{data_file_name}"')

    def stop_run(self) -> None:
        """Abort the current run."""
        self.bridge.execute("StopMethod")

    def last_error(self) -> str:
        """ChemStation's most recent error message (``_ERRMSG$``), for diagnostics."""
        try:
            return self.bridge.get_text("_ERRMSG$")
        except BridgeError:
            return ""

    def wait_until_started(self, timeout: Optional[float] = None) -> bool:
        """Block until the GC is acquiring (``AcqStatus$`` is ``RUN``).

        Only ``RUN`` counts. On a GC with an autosampler other states come
        first: ``NOTREADY`` while the oven cools, then ``PRERUN`` again during
        the syringe washes (``NEW_GC.md`` §5). Counting those as started would let
        :meth:`wait_until_done` take the washes for the end of the run.

        :param timeout: seconds; defaults to ``start_timeout``.
        """
        limit = self.start_timeout if timeout is None else timeout
        deadline = time.time() + limit
        while time.time() < deadline:
            if self.status() is RunningStatus.RUN:
                return True
            time.sleep(self.bridge.poll_interval)
        return False

    def wait_until_acquired(self, timeout: float, poll: Optional[float] = None) -> bool:
        """Block until the GC has stopped acquiring, or ``timeout`` (seconds) elapses.

        Two reads ``settle_interval`` apart must both show a status other
        than ``RUN`` (:meth:`acquisition_over`). The oven may still be cooling
        down: :meth:`wait_until_done` waits for the GC to be ready again.

        :param poll: seconds between checks; defaults to ``done_poll``.
        :return: True once acquisition ended, False on timeout.
        """
        interval = self.done_poll if poll is None else poll
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._confirm(self.acquisition_over, 2):
                return True
            time.sleep(interval)
        return False

    def wait_until_done(self, timeout: float, poll: Optional[float] = None) -> bool:
        """Block until the GC is ready again (idle) or ``timeout`` (seconds) elapses.

        :param poll: seconds between completion checks; defaults to ``done_poll``.
        :return: True if the run completed, False on timeout.
        """
        interval = self.done_poll if poll is None else poll
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._confirm_finished():
                return True
            time.sleep(interval)
        return False

    # -- data location -------------------------------------------------------

    def current_data_dir(self) -> str:
        """Directory of the most recent / current run (``_DATAPath$``)."""
        return self.bridge.get_text("_DATAPath$")

    def current_data_file(self) -> str:
        """Data file (``.D``) of the most recent / current run (``_DATAFILE1$``)."""
        return self.bridge.get_text("_DATAFILE1$")

    def last_data_path(self) -> str:
        """Full path to the most recent run's ``.D`` folder.

        Joins ``_DATAPath$`` and ``_DATAFILE1$`` with a backslash (Windows
        target). This is the handoff point to the downstream ``.D`` parser.
        """
        directory = self.current_data_dir()
        data_file = self.current_data_file()
        return _win_join(directory, data_file)

    def chemstation_dirs(self) -> ChemStationDirs:
        """Read ChemStation's configured method / sequence / data directories."""
        method_dir = self.bridge.get_text("_METHPATH$")
        sequence_dir = self.bridge.get_text("_SEQUENCEPATHS$")
        data_dirs = [d for d in self.bridge.get_text("_DATAPATHS$").split("|") if d]
        return ChemStationDirs(
            method_dir=method_dir,
            sequence_dir=sequence_dir,
            data_dirs=data_dirs,
        )

    # -- orchestration -------------------------------------------------------

    def run_method(
        self,
        name: str,
        data_dir: str,
        experiment_name: str,
        *,
        timeout: float,
        method_dir: Optional[str] = None,
        vial: Optional[int] = None,
    ) -> str:
        """Load a method, run it, wait for completion, return the data path.

        :param vial: autosampler vial to inject from (liquid GC); None for a
            gas-sampling-valve GC.
        :raises BridgeError: if the run never starts or never completes.
        :raises VialError: if ChemStation does not take ``vial``.
        """
        self.switch_method(name, method_dir)
        if vial is not None:
            self.set_vial(vial)
        self.start_run(data_dir, experiment_name)
        if not self.wait_until_started():
            # It may still start later (GC not ready yet, or still washing):
            # stop it, so that no run goes on unwatched.
            self.stop_run()
            raise BridgeError(f"run did not start for method {name!r}")
        if not self.wait_until_done(timeout=timeout):
            raise BridgeError(f"run did not finish within {timeout}s for {name!r}")
        return self.last_data_path()


def _win_join(directory: str, name: str) -> str:
    """Join a Windows directory and file name with a single backslash."""
    return directory.rstrip("\\/") + "\\" + name
