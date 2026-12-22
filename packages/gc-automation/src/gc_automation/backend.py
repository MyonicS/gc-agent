"""Pure-Python client for the file-based ChemStation command/reply bridge.

Mirrors the protocol in ``macros/gc_talk.mac`` (a GC port of pychemstation's
``hplc_talk.mac``). This layer knows only how to ship a Command Processor
command string across the filesystem and read the reply back — it has no GC
domain knowledge (that lives in ``controller.py``).

Protocol
--------
- Python writes ``"<cmd_no> <command>"`` (UTF-8) into the ``cmd`` file.
- The ChemStation macro ``Evaluate``\\s the command and appends to the ``reply``
  file (UTF-16)::

      <cmd_no> ACK
      <cmd_no> String Responses: <response$> Numerical Responses: <response_num>
      <cmd_no> DONE

- A reply is valid only when its leading integer equals the sent ``cmd_no``.
- ``cmd_no`` is a monotonic counter wrapping at ``MAX_CMD_NO`` (matching the
  macro's integer handling).

The encodings (UTF-8 out, UTF-16 in) are not symmetric — ChemStation writes the
reply file as UTF-16. Do not "simplify" them to match.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union


class BridgeError(RuntimeError):
    """Raised when the bridge cannot send a command or parse a reply."""


@dataclass(frozen=True)
class Response:
    """A parsed reply from ChemStation."""

    string: str
    number: float


# Markers the macro writes into the reply line.
_STR_PREFIX = "String Responses:"
_NUM_PREFIX = "Numerical Responses:"


class ChemStationBridge:
    """File-based command/reply client for ChemStation.

    :param comm_dir: directory shared with the macro (the path baked into
        ``GCTalk_Loop`` in ``gc_talk.mac``). On the target this is a Windows
        path; it must already exist.
    :param cmd_file: command file name inside ``comm_dir`` (must match the macro).
    :param reply_file: reply file name inside ``comm_dir`` (must match the macro).
    :param poll_interval: seconds between filesystem reads while waiting.
    :param send_attempts: write retries before giving up.
    :param receive_attempts: read retries before giving up.
    """

    MAX_CMD_NO = 255

    def __init__(
        self,
        comm_dir: Union[str, Path],
        cmd_file: str = "cmd",
        reply_file: str = "reply",
        *,
        poll_interval: float = 0.5,
        send_attempts: int = 5,
        receive_attempts: int = 100,
    ) -> None:
        comm_path = Path(comm_dir)
        if not comm_path.is_dir():
            raise FileNotFoundError(f"comm_dir not found: {comm_path}")
        self.cmd_file = comm_path / cmd_file
        self.reply_file = comm_path / reply_file
        self.poll_interval = poll_interval
        self.send_attempts = send_attempts
        self.receive_attempts = receive_attempts
        self.cmd_no = 0
        # True once the macro answered a counter reset. Until then no reply is
        # trusted: a reply file from before (a dead macro, an earlier server)
        # may hold the same command number.
        self.synced = False

        # Ensure both files exist so the first read/write never races the macro.
        self.cmd_file.touch(exist_ok=True)
        self.reply_file.touch(exist_ok=True)
        self.reset_cmd_counter()

    # -- low-level I/O -------------------------------------------------------

    def _write_cmd(self, cmd: str, cmd_no: int) -> None:
        err: Optional[OSError] = None
        for _ in range(self.send_attempts):
            time.sleep(self.poll_interval)
            try:
                self.cmd_file.write_text(f"{cmd_no} {cmd}", encoding="utf-8")
                return
            except OSError as e:  # file may be momentarily locked by the macro
                err = e
        raise BridgeError(f"failed to send command #{cmd_no}: {cmd}") from err

    def _read_reply(self, cmd_no: int) -> str:
        err: Optional[Exception] = None
        for _ in range(self.receive_attempts):
            time.sleep(self.poll_interval)
            try:
                text = self.reply_file.read_text(encoding="utf-16")
            except (OSError, UnicodeError) as e:  # locked, or half written
                err = e
                continue
            lines = text.splitlines()
            if not lines:
                continue
            try:
                reply_no = int(lines[0].split()[0])
            except (IndexError, ValueError) as e:
                err = e
                continue
            if reply_no == cmd_no:
                return text
        raise BridgeError(f"no valid reply to command #{cmd_no}") from err

    # -- protocol ------------------------------------------------------------

    def reset_cmd_counter(self) -> bool:
        """Reset both sides' command counter to 0; True if the macro answered.

        The reply file is emptied first, so no answer from before can be taken
        for this one. Without an answer (the macro not running, or unable to
        write its reply file) the bridge stays unsynced, and the next command
        tries the reset again before it is sent (``_next_cmd_no``).
        """
        try:
            self.reply_file.write_bytes(b"")
        except OSError:
            pass  # the macro empties it too, at its start and at every command
        self._write_cmd("last_cmd_no = 0", cmd_no=self.MAX_CMD_NO + 1)
        try:
            self._read_reply(self.MAX_CMD_NO + 1)
            self.synced = True
        except BridgeError:
            self.synced = False
        self.cmd_no = 0
        return self.synced

    def _next_cmd_no(self) -> int:
        """The next command's number, after a reset when one is needed. Raises
        BridgeError while the macro doesn't answer a reset."""
        if not self.synced or self.cmd_no >= self.MAX_CMD_NO:
            if not self.reset_cmd_counter():
                raise BridgeError("the macro doesn't answer (no reply to the counter reset): "
                                  "is GCTalk_Run running in ChemStation, and can it write its "
                                  "reply file?")
        self.cmd_no += 1
        return self.cmd_no

    def send(self, cmd: str) -> None:
        """Send a raw command WITHOUT waiting (fire-and-forget).

        Only safe for the very last command (e.g. ``Exit``): the cmd file is
        overwritten, so a following ``send``/``execute`` before the macro's next
        poll would clobber this one. For anything that must actually run, use
        :meth:`execute`.
        """
        self._write_cmd(cmd, self._next_cmd_no())

    def execute(self, cmd: str, wait_attempts: Optional[int] = None) -> None:
        """Send a command and block until the macro confirms it ran (``DONE``).

        Serializes command traffic: because the cmd file is overwritten rather
        than appended, the next command must not be written until this one has
        been picked up and completed. Raises :class:`BridgeError` if ChemStation
        reports an error for this command, or if no confirmation arrives.

        :param wait_attempts: reply-poll attempts (defaults to receive_attempts).
        """
        attempts = self.receive_attempts if wait_attempts is None else wait_attempts
        token = str(self._next_cmd_no())
        self._write_cmd(cmd, self.cmd_no)
        for _ in range(attempts):
            time.sleep(self.poll_interval)
            try:
                text = self.reply_file.read_text(encoding="utf-16")
            except (OSError, UnicodeError):  # locked, or half written
                continue
            for line in text.splitlines():
                parts = line.split()
                if not parts:
                    continue
                # Error line: "ERROR: <cmd_no> <cmd> caused Error # <n>"
                if parts[0] == "ERROR:" and len(parts) >= 2 and parts[1] == token:
                    raise BridgeError(
                        f"ChemStation error running {cmd!r}: {line.strip()}"
                    )
                # Completion line: "<cmd_no> DONE"
                if parts[0] == token and len(parts) >= 2 and parts[1] == "DONE":
                    return
        raise BridgeError(f"no DONE confirmation for {cmd!r} (#{self.cmd_no})")

    def receive(self) -> Response:
        """Read and parse the reply to the most recently sent command."""
        text = self._read_reply(self.cmd_no)
        for line in text.splitlines():
            if _STR_PREFIX in line and _NUM_PREFIX in line:
                str_part, _, num_part = line.partition(_NUM_PREFIX)
                _, _, string_val = str_part.partition(_STR_PREFIX)
                try:
                    number = float(num_part.strip())
                except ValueError:
                    number = float("nan")
                return Response(string=string_val.strip(), number=number)
        raise BridgeError(f"reply to #{self.cmd_no} had no parseable response line")

    # -- convenience accessors ----------------------------------------------

    def get_text(self, register_expr: str, tries: int = 5) -> str:
        """Evaluate a string register expression and return ``response$``.

        Example: ``get_text("_DATAPath$")``.
        """
        last: Optional[BridgeError] = None
        for _ in range(tries):
            self.send(f"response$ = {register_expr}")
            try:
                return self.receive().string
            except BridgeError as e:
                last = e
        raise BridgeError(f"failed to read text value: {register_expr}") from last

    def get_number(self, register_expr: str, tries: int = 10) -> float:
        """Evaluate a numeric register expression and return ``response_num``."""
        last: Optional[BridgeError] = None
        for _ in range(tries):
            self.send(f"response_num = {register_expr}")
            try:
                return self.receive().number
            except BridgeError as e:
                last = e
        raise BridgeError(f"failed to read numeric value: {register_expr}") from last

    def close(self) -> None:
        """Tell the macro loop to exit (sends ``Exit``)."""
        self.send("Exit")
