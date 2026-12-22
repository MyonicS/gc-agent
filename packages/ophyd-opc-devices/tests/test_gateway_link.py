"""The link to the OpenOPC2 gateway, over a real Pyro5 connection.

``FakeGateway`` serves ``OpcDaClient`` on this machine, as the gateway does:
the same three calls, and its errors in the form OpenOPC2 sends them (a dict
with the class name ``exceptions.OPCError``).
"""

from __future__ import annotations

import threading
import time

import pytest
import Pyro5.api
import Pyro5.errors
from Pyro5 import config as pyro_config

from ophyd_opc_devices.devices import MassFlowController
from ophyd_opc_devices.opc import OpcConnectionManager, OpcGatewayError


class OPCError(Exception):
    """Stands in for the gateway's own class of this name."""


Pyro5.api.register_class_to_dict(
    OPCError, lambda e: {"__class__": "exceptions.OPCError", "custom_message": str(e)})


@Pyro5.api.expose
@Pyro5.api.behavior(instance_mode="single")
class FakeGateway:
    answers = threading.Event()        # clear it: the gateway goes silent, every call hangs

    def __init__(self):
        self.values = {"SP": 12.0}

    def connect(self, server):
        self.answers.wait()
        return True

    def read(self, tag):
        self.answers.wait()
        if tag not in self.values:
            raise OPCError(f"read failed: no tag {tag}")
        return self.values[tag], "Good", "2026-12-22 10:00:00"

    def write(self, pairs):
        self.answers.wait()
        self.values.update(dict(pairs))
        return [(tag, "Success") for tag, _ in pairs]


@pytest.fixture
def gateway(monkeypatch):
    """A gateway on this machine; yields its (host, port)."""
    monkeypatch.setattr(OpcConnectionManager, "_registry", {})
    FakeGateway.answers.set()
    with Pyro5.api.Daemon(host="127.0.0.1", port=0) as daemon:
        daemon.register(FakeGateway, "OpcDaClient")
        thread = threading.Thread(target=daemon.requestLoop, daemon=True)
        thread.start()
        host, port = daemon.locationStr.split(":")
        yield host, int(port)
        FakeGateway.answers.set()
        daemon.shutdown()
        thread.join(timeout=5)


def test_read_and_write_over_a_real_connection(gateway):
    link = OpcConnectionManager.get_instance(*gateway, "server")
    assert list(link.read("SP"))[:2] == [12.0, "Good"]
    link.write("SP", 0.0)
    assert link.read("SP")[0] == 0.0


def test_the_gateways_own_error_keeps_its_message(gateway):
    link = OpcConnectionManager.get_instance(*gateway, "server")
    with pytest.raises(OpcGatewayError, match="read failed: no tag NOPE"):
        link.read("NOPE")
    assert link.read("SP")[0] == 12.0                       # the link still works


def test_no_call_waits_for_ever():
    from ophyd_opc_devices.opc.signal import OPC_TIMEOUT_S

    assert pyro_config.COMMTIMEOUT == OPC_TIMEOUT_S == 5.0


def test_a_silent_gateway_does_not_hold_up_the_safe_value(gateway, monkeypatch):
    """The HTE PC goes silent during a read: the write of 0 fails in a
    bounded time instead of waiting behind the read, and works once the
    gateway answers again."""
    monkeypatch.setattr(pyro_config, "COMMTIMEOUT", 0.3)
    host, port = gateway

    def mfc():      # a new one for each attempt, as the safe path builds them
        return MassFlowController(name="N2_mfc", setpoint_tag="SP", readback_tag="SP", timeout=1,
                                  limits=(0, 50), gateway_host=host, gateway_port=port, opc_server="srv")

    device = mfc()
    FakeGateway.answers.clear()
    reading = threading.Thread(target=lambda: pytest.raises(Exception, device.readback.get),
                               daemon=True)
    started = time.monotonic()
    reading.start()
    time.sleep(0.05)                                        # the read holds the connection
    with pytest.raises(Pyro5.errors.CommunicationError):
        device.set(0).wait(timeout=5)
    assert time.monotonic() - started < 3                   # both calls: a few timeouts of 0.3 s
    reading.join(timeout=5)

    FakeGateway.answers.set()
    again = mfc()
    again.set(0).wait(timeout=5)
    assert again.readback.get() == 0
