"""The OPC write status and the MFC's limits, without a gateway.

``FakeProxy`` stands in for the Pyro5 proxy to OpenOPC2: it answers a
write the way the HTE Control PC does (``[(tag, 'Success')]``, or
``[(tag, 'Error')]`` for a value outside its limits; tested on Bran
2026-10-08) and remembers every write.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ophyd.utils.errors import LimitError

from ophyd_opc_devices.config import load_device
from ophyd_opc_devices.devices import MassFlowController
from ophyd_opc_devices.opc import OpcConnectionManager, OpcWriteRefused

SP, PV = "MFC_SP", "MFC_PV"


class FakeProxy:
    def __init__(self, hte_limit: float = 100.0):
        self.hte_limit = hte_limit
        self.values = {SP: 0.0, PV: 0.0}
        self.writes: list[tuple[str, float]] = []
        self.lose_connection = 0           # the next n calls raise, as a dropped Pyro link does
        self.follow = True                 # the readback follows the setpoint at once

    def _maybe_drop(self):
        if self.lose_connection:
            self.lose_connection -= 1
            raise ConnectionError("Pyro link lost")

    def write(self, pairs):
        self._maybe_drop()
        out = []
        for tag, value in pairs:
            self.writes.append((tag, value))
            if value > self.hte_limit:
                out.append((tag, "Error"))
                continue
            self.values[tag] = value
            if self.follow:
                self.values[PV] = value
            out.append((tag, "Success"))
        return out

    def read(self, tag):
        self._maybe_drop()
        return self.values[tag], "Good", "now"


@pytest.fixture
def proxy(monkeypatch):
    proxy = FakeProxy()
    connects = []

    def connect(self):
        connects.append(1)
        self._proxy = proxy

    monkeypatch.setattr(OpcConnectionManager, "_connect", connect)
    monkeypatch.setattr(OpcConnectionManager, "_registry", {})
    proxy.connects = connects
    return proxy


def mfc(timeout=1, **kw) -> MassFlowController:
    return MassFlowController(name="N2_mfc", setpoint_tag=SP, readback_tag=PV,
                              limits=(0, 200), timeout=timeout, gateway_host="gw.invalid",
                              gateway_port=7766, opc_server="srv", **kw)


# ---- D1: the write status ---------------------------------------------------


def test_a_write_the_server_refuses_raises_at_once(proxy):
    connection = OpcConnectionManager.get_instance("host", 1, "server")
    with pytest.raises(OpcWriteRefused) as e:
        connection.write(SP, 150.0)
    assert str(e.value) == "the OPC server refused MFC_SP = 150.0: Error"
    assert proxy.writes == [(SP, 150.0)]                 # never retried
    assert proxy.values[SP] == 0.0


def test_a_lost_connection_reconnects_and_retries_once(proxy):
    connection = OpcConnectionManager.get_instance("host", 1, "server")
    proxy.lose_connection = 1
    connection.write(SP, 50.0)
    assert proxy.values[SP] == 50.0 and len(proxy.connects) == 2
    proxy.lose_connection = 2
    with pytest.raises(ConnectionError):
        connection.write(SP, 60.0)


def test_a_refused_set_fails_its_status_with_the_servers_answer(proxy):
    device = mfc()
    status = device.set(150.0)                           # inside the device's limits, not the HTE's
    with pytest.raises(OpcWriteRefused, match="MFC_SP = 150.0: Error"):
        status.wait(timeout=1)


# ---- D2: the readback in the timeout, check_value, target -----------------------


def test_the_timeout_names_the_readback(proxy):
    proxy.follow = False
    proxy.values[PV] = 0.2
    with pytest.raises(TimeoutError, match=r"N2_mfc did not reach 40 within 0.1 s \(reads 0.2\)"):
        mfc(timeout=0.1).set(40).wait(timeout=5)


def test_off_means_a_readback_of_exactly_0_unless_zero_tol_says_otherwise(proxy):
    proxy.follow = False
    proxy.values[PV] = 0.02
    with pytest.raises(TimeoutError, match=r"did not reach 0 within 0.1 s \(reads 0.02\)"):
        mfc(timeout=0.1).set(0).wait(timeout=5)
    mfc(zero_tol=0.05).set(0).wait(timeout=1)
    assert set(proxy.writes) == {(SP, 0)}                # told to close either way
    proxy.values[PV] = -0.02                             # a zero offset can be negative
    mfc(zero_tol=0.05).set(0).wait(timeout=1)
    proxy.values[PV] = 0.06
    with pytest.raises(TimeoutError):
        mfc(timeout=0.1, zero_tol=0.05).set(0).wait(timeout=5)


def test_zero_tol_is_for_0_only(proxy):
    proxy.follow = False
    proxy.values[PV] = 0.0
    with pytest.raises(TimeoutError):
        mfc(timeout=0.1, zero_tol=0.05).set(0.04).wait(timeout=5)


@pytest.mark.parametrize("bad", [-0.1, float("nan"), float("inf"), "0.1", True, None])
def test_a_zero_tol_that_is_no_small_flow_is_refused(proxy, bad):
    with pytest.raises(ValueError, match="N2_mfc: zero_tol"):
        mfc(zero_tol=bad)


def test_check_value_refuses_without_writing(proxy):
    device = mfc()
    device.check_value(200)
    with pytest.raises(LimitError, match=r"N2_mfc: 250 outside \[0, 200\]"):
        device.check_value(250)
    with pytest.raises(LimitError):
        device.set(250)
    assert proxy.writes == [] and device.target is None


def test_target_is_the_last_accepted_setpoint(proxy):
    device = mfc()
    assert device.target is None
    device.set(30).wait(timeout=1)
    with pytest.raises(LimitError):
        device.set(-1)
    assert device.target == 30


def test_the_setups_mfc_device_files_load(proxy):
    setups = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"
    files = [path for path in setups.glob("*/devices/*.yaml")
             if "MassFlowController" in path.read_text()]
    assert files
    for path in files:
        assert load_device(str(path)).target is None


def test_there_is_no_default_opc_gateway(proxy, tmp_path):
    """A device file without the gateway is refused, never sent to a real PC."""
    with pytest.raises(TypeError, match="gateway_host"):
        MassFlowController(name="N2_mfc", setpoint_tag=SP, readback_tag=PV, gateway_port=7766)
    with pytest.raises(TypeError, match="gateway_port"):
        MassFlowController(name="N2_mfc", setpoint_tag=SP, readback_tag=PV, gateway_host="gw")
    with pytest.raises(TypeError, match="opc_server"):
        MassFlowController(name="N2_mfc", setpoint_tag=SP, readback_tag=PV,
                           gateway_host="gw", gateway_port=7766)
    path = tmp_path / "N2_mfc.yaml"
    path.write_text("type: MassFlowController\nname: N2_mfc\n"
                    f"setpoint_tag: {SP}\nreadback_tag: {PV}\n")
    with pytest.raises(TypeError, match="gateway_host"):
        load_device(str(path))
    assert proxy.connects == []
