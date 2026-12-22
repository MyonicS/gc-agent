"""OPC-DA signal classes for ophyd, analogous to EpicsSignalRO / EpicsSignal."""

import threading
import time

import Pyro5.client
from ophyd import Signal
from ophyd.status import DeviceStatus
from Pyro5 import config as pyro_config
from Pyro5.api import register_dict_to_class

# Pyro5 waits for ever by default, and every signal of a gateway shares one
# connection: one read that is never answered would hold up every later call,
# the write of a safe value too. A call that times out counts as a lost
# connection (one reconnect, one retry), so it fails after at most three waits.
OPC_TIMEOUT_S = 5.0
pyro_config.COMMTIMEOUT = OPC_TIMEOUT_S


class OpcGatewayError(Exception):
    """The OpenOPC2 gateway answered with an error of its own (its ``OPCError``)."""


# How the gateway's error arrives: Pyro5 sends it as a dict under this name, and
# refuses a name it doesn't know, which would hide the gateway's message.
register_dict_to_class("exceptions.OPCError",
                       lambda _name, d: OpcGatewayError(d.get("custom_message", "no message")))


class OpcWriteRefused(Exception):
    """The OPC server did not accept a write; the tag keeps its old value."""

    def __init__(self, tag: str, value, status) -> None:
        super().__init__(f"the OPC server refused {tag} = {value}: {status}")
        self.tag, self.value, self.status = tag, value, status


class OpcConnectionManager:
    """Shared, thread-safe Pyro5 connection to one OpenOPC2 gateway.

    Use ``get_instance`` so that multiple signals reuse a single connection.
    """

    _registry: dict = {}
    _lock = threading.Lock()

    def __init__(self, host: str, port: int, opc_server: str) -> None:
        self.host = host
        self.port = port
        self.opc_server = opc_server
        self._proxy = None
        self._io_lock = threading.RLock()
        self._connect()

    @classmethod
    def get_instance(cls, host: str, port: int, opc_server: str) -> "OpcConnectionManager":
        """Return the shared connection for this gateway, creating it if needed.

        Called on the class (not an instance) so the registry can be checked
        before any instance exists.
        """
        key = (host, port, opc_server)
        with cls._lock:
            if key not in cls._registry:
                cls._registry[key] = cls(host, port, opc_server)
            return cls._registry[key]

    def _connect(self) -> None:
        self._proxy = Pyro5.client.Proxy(f"PYRO:OpcDaClient@{self.host}:{self.port}")
        self._proxy.connect(self.opc_server)

    def read(self, tag: str) -> tuple:
        """Return ``(value, quality, timestamp)`` for *tag*, reconnecting on error."""
        with self._io_lock:
            try:
                return self._proxy.read(tag)
            except Exception:
                self._connect()
                return self._proxy.read(tag)

    def write(self, tag: str, value) -> None:
        """Write *value* to *tag*; raise ``OpcWriteRefused`` unless the server says 'Success'.

        A lost connection reconnects and retries once. A refusal is never
        retried: the HTE Control PC answers 'Error' to a value outside its
        limits and keeps the old one.
        """
        with self._io_lock:
            try:
                result = self._proxy.write([(tag, value)])
            except Exception:
                self._connect()
                result = self._proxy.write([(tag, value)])
        status = dict(result).get(tag)     # OpenOPC2 answers [(tag, status)]
        if status != "Success":
            raise OpcWriteRefused(tag, value, status)


class OpcSignalRO(Signal):
    """Read-only OPC-DA signal, analogous to ``EpicsSignalRO``.

    Parameters
    ----------
    opc_tag:
        OPC item path, e.g. ``"MFC_value_PV"``.
    gateway_host / gateway_port / opc_server:
        Connection parameters.  When used inside a ``Device``, these are
        inherited from the parent if not explicitly supplied.
    """

    # No defaults: host, port and server name come from __init__ or the parent,
    # so a device file without them is refused instead of reaching a real PC.
    gateway_host: str | None = None
    gateway_port: int | None = None
    opc_server: str | None = None

    def __init__(
        self,
        opc_tag: str,
        *,
        name: str,
        parent=None,
        gateway_host: str | None = None,
        gateway_port: int | None = None,
        opc_server: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(name=name, parent=parent, **kwargs)
        self.opc_tag = opc_tag
        host = gateway_host or getattr(parent, "gateway_host", self.gateway_host)
        port = gateway_port or getattr(parent, "gateway_port", self.gateway_port)
        server = opc_server or getattr(parent, "opc_server", self.opc_server)
        if not host or not port or not server:
            raise ValueError(f"{name}: no OPC gateway_host/gateway_port/opc_server given")
        self._opc = OpcConnectionManager.get_instance(host, port, server)

    @property
    def source_name(self) -> str:
        return f"OPC:{self.opc_tag}"

    def get(self):
        value, _quality, _timestamp = self._opc.read(self.opc_tag)
        self._readback = value
        self._metadata["timestamp"] = time.time()
        return value


class OpcSignal(OpcSignalRO):
    """Read-write OPC-DA signal, analogous to ``EpicsSignal``.

    Parameters
    ----------
    opc_tag:
        OPC item path used for reading (and writing when *write_opc_tag*
        is not given).
    write_opc_tag:
        OPC item path used for writing, when the read and write tags differ.
    """

    def __init__(
        self,
        opc_tag: str,
        write_opc_tag: str | None = None,
        *,
        name: str,
        **kwargs,
    ) -> None:
        super().__init__(opc_tag, name=name, **kwargs)
        self._write_tag = write_opc_tag or opc_tag

    def put(self, value, *, wait: bool = True, **kwargs) -> None:
        self._opc.write(self._write_tag, value)
        self._readback = value
        self._metadata["timestamp"] = time.time()
        self._run_subs(sub_type=self.SUB_VALUE, value=value, timestamp=self._metadata["timestamp"])

    def set(self, value) -> DeviceStatus:
        st = DeviceStatus(self)
        try:
            self.put(value)
            st.set_finished()
        except Exception as exc:
            st.set_exception(exc)
        return st
