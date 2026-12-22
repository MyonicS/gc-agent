"""Bridge + controller tests, runnable on Linux against the FakeMacro stub."""

from __future__ import annotations

from pathlib import Path

import pytest

from gc_automation import (
    AvailStatus,
    ChemStationBridge,
    GCController,
    MethodSwitchError,
    RunningStatus,
    str_to_status,
)
from gc_automation.controller import _as_dir, _win_join

from fake_macro import FakeMacro


def make_bridge(comm_dir: Path) -> ChemStationBridge:
    return ChemStationBridge(comm_dir, poll_interval=0.005, receive_attempts=400)


def test_get_text_roundtrip(tmp_path: Path) -> None:
    regs = {"_DATAPath$": r"C:\Chem32\1\Data\Run01.D"}
    with FakeMacro(tmp_path, regs, {}):
        bridge = make_bridge(tmp_path)
        assert bridge.get_text("_DATAPath$") == r"C:\Chem32\1\Data\Run01.D"


def test_get_number_roundtrip(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {}, {"_SEQCURRLINE1": 3.0}):
        bridge = make_bridge(tmp_path)
        assert bridge.get_number("_SEQCURRLINE1") == 3.0


def test_missing_comm_dir_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        ChemStationBridge(tmp_path / "nope")


def test_controller_status_mapping(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {"AcqStatus$": "PRERUN"}, {}):
        gc = GCController(make_bridge(tmp_path))
        assert gc.status() is AvailStatus.PRERUN
        assert gc.is_available() is True


def test_controller_last_data_path(tmp_path: Path) -> None:
    regs = {"_DATAPath$": r"C:\Chem32\1\Data", "_DATAFILE1$": "Run01.D"}
    with FakeMacro(tmp_path, regs, {}):
        gc = GCController(make_bridge(tmp_path))
        assert gc.last_data_path() == r"C:\Chem32\1\Data\Run01.D"


def test_unknown_status_is_malformed(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {"AcqStatus$": "WAT"}, {}):
        gc = GCController(make_bridge(tmp_path))
        assert gc.status().value == "MALFORMED"


def test_str_to_status() -> None:
    assert str_to_status("run") is RunningStatus.RUN
    assert str_to_status(" PRERUN ") is AvailStatus.PRERUN
    with pytest.raises(KeyError):
        str_to_status("definitely-not-a-status")


def test_win_join() -> None:
    assert _win_join(r"C:\a\b", "c.D") == r"C:\a\b\c.D"
    assert _win_join("C:\\a\\b\\", "c.D") == r"C:\a\b\c.D"


def test_switch_method_succeeds_when_method_exists(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {}, {}, known_methods={"PRES_2_5"}):
        gc = GCController(make_bridge(tmp_path))
        gc.switch_method("PRES_2_5")
        assert gc.current_method() == "PRES_2_5.M"


def test_switch_method_with_explicit_dir(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {}, {}, known_methods={"PRES_2_5"}):
        gc = GCController(make_bridge(tmp_path))
        gc.switch_method("PRES_2_5", method_dir=r"C:\cs_data\1\Methods\Automation")
        assert gc.current_method() == "PRES_2_5.M"


def test_as_dir_adds_missing_trailing_separator() -> None:
    """LoadMethod concatenates its two arguments verbatim, so a directory

    without a trailing separator resolves to '...\\AutomationX.M' and finds
    nothing -- with no error (2026-08 GC PC finding).
    """
    assert _as_dir(r"C:\cs_data\1\Methods\Automation") == "C:\\cs_data\\1\\Methods\\Automation\\"
    assert _as_dir("C:\\cs_data\\1\\Methods\\Automation\\") == "C:\\cs_data\\1\\Methods\\Automation\\"
    assert _as_dir("C:/cs_data/1/Methods/Automation/") == "C:/cs_data/1/Methods/Automation/"


def test_switch_method_raises_when_chemstation_silently_ignores_it(
    tmp_path: Path,
) -> None:
    """Regression for the 2026-08 incident: gc.set_method('PRES_2_5') was sent

    while the method on disk was actually named 'PRES_2_5_144247' (methods
    created via POST /methods get a timestamp suffix). ChemStation's
    LoadMethod raised no error and the run went ahead using the stale,
    previously-loaded method -- silently wrong data, no failure anywhere.
    known_methods={} simulates "PRES_2_5" not existing on disk: the fake
    leaves _MethFile$ at its previous value, exactly like real ChemStation.
    """
    regs = {"_MethFile$": "OLD_METHOD.M"}
    with FakeMacro(tmp_path, regs, {}, known_methods=set()):
        gc = GCController(make_bridge(tmp_path))
        with pytest.raises(MethodSwitchError, match="PRES_2_5"):
            gc.switch_method("PRES_2_5")
        # And crucially: the stale method is still what's loaded, unchanged.
        assert gc.current_method() == "OLD_METHOD.M"


# ---- an answer from before is never taken for this one ----------

STALE = "2 ACK\n2 String Responses:  NOTREADY Numerical Responses:  0\n2 DONE\n"


def test_without_a_macro_a_stale_reply_is_never_read_as_the_status(tmp_path: Path) -> None:
    # a reply file left from before, with the number this server's command 2 would have
    (tmp_path / "reply").write_text(STALE, encoding="utf-16")
    bridge = ChemStationBridge(tmp_path, poll_interval=0.001, receive_attempts=20)
    assert bridge.synced is False
    gc = GCController(bridge)
    assert gc.status().value == "NORESPONSE"          # never NOTREADY from the old file
    assert gc.status().value == "NORESPONSE"


def test_the_reset_empties_an_old_reply_first(tmp_path: Path) -> None:
    (tmp_path / "reply").write_text(STALE, encoding="utf-16")
    ChemStationBridge(tmp_path, poll_interval=0.001, receive_attempts=5)
    assert (tmp_path / "reply").read_bytes() == b""


def test_a_macro_started_later_is_synced_at_the_next_command(tmp_path: Path) -> None:
    bridge = ChemStationBridge(tmp_path, poll_interval=0.005, receive_attempts=20)
    assert bridge.synced is False
    with FakeMacro(tmp_path, {"AcqStatus$": "PRERUN"}, {}):
        gc = GCController(bridge)
        assert gc.status() is AvailStatus.PRERUN
        assert bridge.synced is True


def test_with_the_macro_running_the_bridge_is_synced_at_its_start(tmp_path: Path) -> None:
    with FakeMacro(tmp_path, {"AcqStatus$": "PRERUN"}, {}):
        assert make_bridge(tmp_path).synced is True


def test_poweroff_is_an_error_status_not_malformed(tmp_path: Path) -> None:
    # Bran's ChemStation, 2026-11-18
    with FakeMacro(tmp_path, {"AcqStatus$": "POWEROFF"}, {}):
        gc = GCController(make_bridge(tmp_path))
        assert gc.status().value == "POWEROFF" and gc.is_available() is False


def test_a_half_written_reply_is_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The macro is still writing: UTF-16 cut within a character."""
    real, cut = Path.read_text, []

    def read_text(self, *args, **kwargs):
        if self.name == "reply" and len(cut) % 2 == 0:      # every second read, both read loops
            cut.append(1)
            return b"\xff\xfe1\x00 ".decode("utf-16")
        cut.append(0)
        return real(self, *args, **kwargs)

    with FakeMacro(tmp_path, {"AcqStatus$": "RUN"}, {}):
        bridge = make_bridge(tmp_path)
        monkeypatch.setattr(Path, "read_text", read_text)
        bridge.execute("StopMethod")
        assert bridge.get_text("AcqStatus$") == "RUN"
    assert cut
