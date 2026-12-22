"""gas.json: the runner reads the gas devices, read only."""

import json
import threading
from pathlib import Path

import pytest
from ophyd import Signal

from lab_agent_gate.instrument import devices as instrument_devices
from lab_agent_gate.instrument.gas import GasReader

from fakes import make_setups


class ReadMFC:
    """An MFC as MassFlowController reads: a setpoint and a readback signal,
    and a unit. Its set() would be a write, and fails the test."""

    def __init__(self, name, setpoint=20.0, readback=19.9):
        self.name, self.egu = name, "ml/min"
        self.setpoint = Signal(name=f"{name}_sp", value=setpoint)
        self.readback = Signal(name=f"{name}_pv", value=readback)

    def set(self, *args, **kwargs):
        raise AssertionError("gas.json must never write to a device")


class DeadMFC(ReadMFC):
    def __init__(self, name):
        super().__init__(name)
        self.readback = None

    @property
    def readback(self):
        raise TimeoutError("no answer from the OPC gateway")

    @readback.setter
    def readback(self, value):
        pass


@pytest.fixture
def setups(tmp_path):
    return make_setups(tmp_path)


def loader(monkeypatch, kinds):
    built = []

    def load(path):
        name = Path(path).stem
        built.append(name)
        return kinds.get(name, ReadMFC)(name)

    monkeypatch.setattr(instrument_devices, "load_device", load)
    return built


def test_each_gas_device_with_its_setpoint_readback_and_safe_value(setups, tmp_path, monkeypatch):
    loader(monkeypatch, {})
    out = tmp_path / "gas.json"
    reading = GasReader(setups.setups_dir / "testrig", out).read_once()
    assert reading == json.loads(out.read_text())
    assert reading["read_at"]
    assert reading["devices"] == {
        "CH4_mfc": {"setpoint": 20.0, "readback": 19.9, "unit": "ml/min", "safe_value": 0.0, "max": 50.0, "error": None},
        "N2_mfc": {"setpoint": 20.0, "readback": 19.9, "unit": "ml/min", "safe_value": 0.0, "max": 200.0, "error": None}}


def test_a_device_that_does_not_answer_does_not_stop_the_others(setups, tmp_path, monkeypatch):
    built = loader(monkeypatch, {"N2_mfc": DeadMFC})
    reader = GasReader(setups.setups_dir / "testrig", tmp_path / "gas.json")
    reading = reader.read_once()
    n2, ch4 = reading["devices"]["N2_mfc"], reading["devices"]["CH4_mfc"]
    assert n2["setpoint"] is None and n2["readback"] is None and "no answer" in n2["error"]
    assert n2["safe_value"] == 0.0
    assert ch4["readback"] == 19.9 and ch4["error"] is None
    reader.read_once()
    # the failed device is built again, the good one is kept
    assert sorted(built) == ["CH4_mfc", "N2_mfc", "N2_mfc"]


def test_a_device_that_fails_to_load_is_an_error_too(setups, tmp_path, monkeypatch):
    def broken(name):
        raise RuntimeError("device file unreadable")
    loader(monkeypatch, {"CH4_mfc": broken})
    reading = GasReader(setups.setups_dir / "testrig", tmp_path / "gas.json").read_once()
    assert "unreadable" in reading["devices"]["CH4_mfc"]["error"]
    assert reading["devices"]["N2_mfc"]["error"] is None


def test_no_gas_devices_is_written_once(setups, tmp_path, monkeypatch):
    built = loader(monkeypatch, {})
    out = tmp_path / "gas.json"
    reader = GasReader(setups.setups_dir / "testgc", out)
    stop = threading.Event()
    thread = threading.Thread(target=reader.loop, args=(stop, 0.01))
    thread.start()
    thread.join(5)
    assert not thread.is_alive()       # it ended by itself
    assert json.loads(out.read_text())["devices"] == {} and built == []


def test_the_loop_reads_again_until_stopped(setups, tmp_path, monkeypatch):
    built = loader(monkeypatch, {"N2_mfc": DeadMFC})
    stop = threading.Event()
    thread = GasReader(setups.setups_dir / "testrig", tmp_path / "gas.json").start(stop, every=0.01)
    try:
        for _ in range(500):
            if built.count("N2_mfc") >= 3:
                break
            threading.Event().wait(0.01)
    finally:
        stop.set()
        thread.join(5)
    assert built.count("N2_mfc") >= 3 and not thread.is_alive()


def test_an_unreadable_setup_is_said_in_the_file(tmp_path, monkeypatch):
    loader(monkeypatch, {})
    reading = GasReader(tmp_path / "nowhere", tmp_path / "gas.json").read_once()
    assert reading["devices"] == {} and "setup.yaml" in reading["error"]
