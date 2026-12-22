"""A minimal stand-in for ``gc_talk.mac`` so the bridge can be tested on Linux.

Runs a background thread that mimics the ChemStation macro: watches the ``cmd``
file, evaluates a tiny subset of Command Processor syntax against an in-memory
register map, and writes UTF-16 replies in the real reply format.

Supported "commands":
- ``response$ = <register>``     -> looks up a string register
- ``response_num = <register>``  -> looks up a numeric register
- ``last_cmd_no = 0``            -> counter reset (acknowledged, no response line)
- ``LoadMethod <dir>, "<name>.M"`` -> see ``known_methods`` below
- ``_<name> = <number>``         -> sets a numeric register (e.g. the vial,
                                    ``_ALSBOTTLE1 = 3``), unless it is in
                                    ``frozen_registers``
- anything else                  -> acknowledged with empty response
- ``Exit``                       -> stops the thread
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

_ASSIGN_RE = re.compile(r"^(_\w+) = (-?\d+(?:\.\d+)?)$")


class FakeMacro:
    def __init__(
        self,
        comm_dir: Path,
        string_registers: Dict[str, str],
        numeric_registers: Dict[str, float],
        poll: float = 0.005,
        run_duration: float = 0.0,
        idle_status: str = "PRERUN",
        running_status: str = "RUN",
        pre_run: Sequence[Tuple[str, float]] = (),
        post_run: Sequence[Tuple[str, float]] = (),
        known_methods: Optional[Set[str]] = None,
        frozen_registers: Optional[Set[str]] = None,
        local_path: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.cmd_file = comm_dir / "cmd"
        self.reply_file = comm_dir / "reply"
        self.string_registers = string_registers
        self.numeric_registers = numeric_registers
        self.poll = poll
        # When run_duration > 0, a "RunMethod ..." command flips AcqStatus$ to
        # running_status for run_duration seconds, then back to idle_status —
        # so the full trigger/wait lifecycle can be exercised off-instrument.
        self.run_duration = run_duration
        self.idle_status = idle_status
        self.running_status = running_status
        # (status, seconds) shown in order after RunMethod, before
        # running_status: a liquid GC's oven cool-down and syringe washes.
        self.pre_run = pre_run
        # (status, seconds) shown in order after running_status, before
        # idle_status: the oven's cool-down after the run (NOTREADY).
        self.post_run = post_run
        # LoadMethod for a name not in known_methods is a no-op (_MethFile$
        # keeps its previous value) -- this is real, confirmed ChemStation
        # behavior (see controller.MethodSwitchError), not a test artifact.
        # None means "accept any name" (most tests don't care about this).
        self.known_methods = known_methods
        # Assignments to these numeric registers are acknowledged but have no
        # effect, to exercise read-back checks (controller.VialError).
        self.frozen_registers = frozen_registers or set()
        # Where a RunMethod data dir (ChemStation's name) is on this machine:
        # for a server that reaches the GC PC's folders through a share.
        self.local_path = local_path or (lambda path: path)
        self.commands: List[str] = []  # every command seen, in order
        self._run_started_at: float = 0.0
        self.last_run_cmd: str = ""  # the most recent RunMethod command seen
        # The run's signal file: empty while the GC acquires, written at the
        # end of the run, as the lab PC sees ChemStation's over SMB.
        self.signal_file: Optional[Path] = None
        self.cmd_file.touch()
        self.reply_file.touch()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _acq_status(self) -> str:
        if self.run_duration > 0.0 and self._run_started_at > 0.0:
            elapsed = time.time() - self._run_started_at
            for status, seconds in self.pre_run:
                if elapsed < seconds:
                    return status
                elapsed -= seconds
            if elapsed < self.run_duration:
                return self.running_status
            self._write_signal()
            elapsed -= self.run_duration
            for status, seconds in self.post_run:
                if elapsed < seconds:
                    return status
                elapsed -= seconds
        return self.string_registers.get("AcqStatus$", self.idle_status)

    def _write_signal(self) -> None:
        if self.signal_file is not None and self.signal_file.stat().st_size == 0:
            self.signal_file.write_bytes(b"signal")

    def __enter__(self) -> "FakeMacro":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _write_reply(self, cmd_no: int, string_val: str, num_val: float) -> None:
        body = (
            f"{cmd_no} ACK\n"
            f"{cmd_no} String Responses: {string_val} "
            f"Numerical Responses: {num_val}\n"
            f"{cmd_no} DONE\n"
        )
        self.reply_file.write_text(body, encoding="utf-16")

    def _loop(self) -> None:
        last_no = 0
        while not self._stop.is_set():
            time.sleep(self.poll)
            try:
                raw = self.cmd_file.read_text(encoding="utf-8")
            except OSError:
                continue
            parts = raw.split(" ", 1)
            if len(parts) != 2:
                continue
            try:
                cmd_no = int(parts[0])
            except ValueError:
                continue
            if cmd_no <= last_no:
                continue
            last_no = cmd_no
            cmd = parts[1].strip()
            self.commands.append(cmd)

            if cmd == "Exit":
                self._stop.set()
                return

            # The real macro Evaluates "last_cmd_no = 0" to reset its own
            # counter; emulate that so the bridge's reset_cmd_counter works.
            if cmd.startswith("last_cmd_no = "):
                try:
                    last_no = int(cmd.split("=", 1)[1])
                except ValueError:
                    last_no = 0
                self._write_reply(cmd_no, "", 0.0)
                continue

            # LoadMethod "<dir>", "<name>.M" -- real ChemStation silently keeps
            # the previous _MethFile$ if <name> doesn't exist in <dir>; mimic
            # that here via known_methods so callers can exercise both cases.
            if cmd.startswith("LoadMethod"):
                quoted = cmd.split('"')
                # The method name is always the last quoted segment, whether
                # method_dir was given (2 quoted args) or defaulted to
                # _MethPath$ (1 quoted arg).
                last = quoted[-2] if len(quoted) >= 2 else ""
                name = last[:-2] if last.lower().endswith(".m") else None
                if name and (self.known_methods is None or name in self.known_methods):
                    self.string_registers["_MethFile$"] = f"{name}.M"
                self._write_reply(cmd_no, "", 0.0)
                continue

            # A run command kicks off the simulated acquisition clock and, like
            # ChemStation, creates the .D data folder: RunMethod "<dir>",, "<file>"
            if cmd.startswith("RunMethod"):
                self.last_run_cmd = cmd
                self._run_started_at = time.time()
                quoted = cmd.split('"')
                if len(quoted) >= 4:
                    data_dir, data_file = quoted[1], quoted[3]
                    folder = Path(self.local_path(data_dir)) / f"{data_file}.D"
                    folder.mkdir(parents=True, exist_ok=True)
                    self.signal_file = folder / "FID1A.ch"
                    self.signal_file.touch()
                    if self.run_duration <= 0.0:
                        self._write_signal()
                self._write_reply(cmd_no, "", 0.0)
                continue

            assign = _ASSIGN_RE.match(cmd)
            if assign:
                if assign.group(1) not in self.frozen_registers:
                    self.numeric_registers[assign.group(1)] = float(assign.group(2))
                self._write_reply(cmd_no, "", 0.0)
                continue

            string_val, num_val = "", 0.0
            if cmd.startswith("response$ = "):
                reg = cmd[len("response$ = ") :].strip()
                if reg == "AcqStatus$":
                    string_val = self._acq_status()
                else:
                    string_val = self.string_registers.get(reg, "")
            elif cmd.startswith("response_num = "):
                reg = cmd[len("response_num = ") :].strip()
                num_val = self.numeric_registers.get(reg, 0.0)
            self._write_reply(cmd_no, string_val, num_val)
