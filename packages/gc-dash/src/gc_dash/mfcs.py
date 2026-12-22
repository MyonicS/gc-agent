"""A setup's MFCs, read only: setpoint and readback over OPC.

Never through the device class (``MassFlowController`` can write): two
``OpcSignalRO`` per MFC, built from the tags in its device file.

A Pyro5 connection belongs to the thread that made it, and every MFC on one
gateway shares one connection (``OpcConnectionManager``): call ``read`` from
one thread only (the app keeps one for it). A gateway that does not answer
fails the read (``ophyd_opc_devices.opc.signal.OPC_TIMEOUT_S``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from lab_agent_gate.instrument.devices import MASS_FLOW_CONTROLLER
from ophyd_opc_devices.opc import OpcSignalRO


@dataclass(frozen=True)
class Mfc:
    """One MFC, as its device file describes it."""

    name: str
    gateway_host: str
    gateway_port: int
    opc_server: str
    setpoint_tag: str
    readback_tag: str
    limits: tuple[float, float]
    rtol: float     # the device's own threshold for "at setpoint"
    egu: str


@dataclass(frozen=True)
class Reading:
    mfc: Mfc
    setpoint: float
    readback: float

    @property
    def off(self) -> bool:
        """The readback differs from a non-zero setpoint by more than the device's rtol."""
        return self.setpoint > 0 and abs(self.readback - self.setpoint) > self.mfc.rtol * self.setpoint


def mfc_from_file(path: Path) -> Mfc:
    c = yaml.safe_load(Path(path).read_text())
    return Mfc(name=c["name"], gateway_host=c["gateway_host"], gateway_port=int(c["gateway_port"]),
               opc_server=c["opc_server"], setpoint_tag=c["setpoint_tag"],
               readback_tag=c["readback_tag"], limits=tuple(c["limits"]),
               rtol=float(c.get("rtol", 0.05)), egu=c.get("egu", ""))


def setup_mfcs(setup) -> list[Mfc]:
    """The MFCs of a loaded setup (``lab_agent_gate.manifest.Setup``), in manifest order."""
    return [mfc_from_file(d.file) for d in setup.devices.values() if d.type == MASS_FLOW_CONTROLLER]


class MfcReader:
    """Reads every MFC of a setup. The signals are made at the first read
    (making one connects to the gateway); if the gateway was down, the next
    read tries again, and a lost connection reconnects (``OpcConnectionManager``)."""

    def __init__(self, mfcs: list[Mfc], signal_class=OpcSignalRO):
        self.mfcs = mfcs
        self.signal_class = signal_class
        self._signals: dict[str, tuple] = {}

    def _signals_of(self, mfc: Mfc) -> tuple:
        if mfc.name not in self._signals:
            gateway = dict(gateway_host=mfc.gateway_host, gateway_port=mfc.gateway_port,
                           opc_server=mfc.opc_server)
            self._signals[mfc.name] = (
                self.signal_class(mfc.setpoint_tag, name=f"{mfc.name}_setpoint", **gateway),
                self.signal_class(mfc.readback_tag, name=f"{mfc.name}_readback", **gateway),
            )
        return self._signals[mfc.name]

    def read(self) -> list[Reading]:
        """Every MFC's setpoint and readback; raises if the gateway does not answer."""
        out = []
        for mfc in self.mfcs:
            setpoint, readback = self._signals_of(mfc)
            out.append(Reading(mfc, float(setpoint.get()), float(readback.get())))
        return out
