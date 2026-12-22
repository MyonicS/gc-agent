"""Mass flow controller ophyd Device backed by OPC-DA."""

import math
import threading
import time

from ophyd import Component, Device, FormattedComponent as FCpt
from ophyd.status import DeviceStatus
from ophyd.utils.errors import LimitError

from ophyd_opc_devices.opc import OpcSignal, OpcSignalRO


class MassFlowController(Device):
    """OPC-DA mass flow controller.

    Parameters
    ----------
    prefix:
        OPC tag prefix (use ``""`` when tag names are fully specified via
        *setpoint_tag* and *readback_tag*).
    setpoint_tag / readback_tag:
        Full OPC-DA tag names for the setpoint and readback signals.
    gateway_host / gateway_port / opc_server:
        OpenOPC2 gateway connection parameters.
    rtol:
        A flow is reached when the readback is within ``rtol`` times it.
    zero_tol:
        How far from 0 the readback may rest with the gas off, in ``egu``. On
        purpose 0 unless the device's file sets it: "off" is what the safe
        state waits for, so a lab allows an offset knowingly, per MFC. The MFCs
        this was built on (Bran's) read exactly 0.
    """

    setpoint = FCpt(OpcSignal, "{self.setpoint_tag}")
    readback = FCpt(OpcSignalRO, "{self.readback_tag}")

    def __init__(
        self,
        prefix: str = "",
        *,
        name: str,
        setpoint_tag: str,
        readback_tag: str,
        limits: tuple[float, float] = (0, 200),
        rtol: float = 0.05,
        zero_tol: float = 0.0,
        timeout: float = 15,
        egu: str = "ml/min",
        gateway_host: str,   # required: there is no default OPC gateway
        gateway_port: int,
        opc_server: str,     # required too: its name is the vendor's
        **kwargs,
    ) -> None:
        # Set before super().__init__ so FormattedComponent can resolve these.
        self.setpoint_tag = setpoint_tag
        self.readback_tag = readback_tag
        self.limits = limits
        self.rtol = rtol
        if type(zero_tol) not in (int, float) or not 0 <= zero_tol < math.inf:
            raise ValueError(f"{name}: zero_tol must be a number of at least 0, not {zero_tol!r}")
        self.zero_tol = zero_tol
        self.timeout = timeout
        self.egu = egu
        self.gateway_host = gateway_host
        self.gateway_port = gateway_port
        self.opc_server = opc_server
        self._moving = False
        self._stop_event = threading.Event()
        self._status: DeviceStatus | None = None
        self.target: float | None = None    # the last setpoint set() accepted
        super().__init__(prefix, name=name, **kwargs)

    @property
    def hints(self):
        return {"fields": [f"{self.name}_readback"]}

    @property
    def position(self) -> float | None:
        return self.readback.get()

    @property
    def moving(self) -> bool:
        return self._moving

    def stop(self, *, success: bool = False) -> None:
        """Set flow to zero and cancel any in-flight set()."""
        self._stop_event.set()
        self.setpoint.put(0.0)
        if self._status is not None and not self._status.done:
            self._status.set_exception(
                RuntimeError(f"{self.name}: stop() called, flow set to zero")
            )

    def check_value(self, value) -> None:
        """Raise ``LimitError`` if *value* is outside ``limits``; nothing is written.

        Bluesky's ``Checkable``: a plan can check its setpoints before it
        moves anything (``bluesky.simulators.check_limits``).
        """
        low, high = self.limits
        if not (low <= value <= high):
            raise LimitError(f"{self.name}: {value} outside [{low}, {high}]")

    def set(self, value, *, timeout: float | None = None) -> DeviceStatus:
        """
        Write the setpoint and wait until readback is within self.rtol (at 0:
        within self.zero_tol), or raise TimeoutError.
        Presently this only waits until its reached, it does not verify that it remains there for
        a specified time. A value the OPC server refuses fails the status at once
        (``OpcWriteRefused``).
        """
        self.check_value(value)
        self.target = value

        self._stop_event.clear()
        st = DeviceStatus(self)
        self._status = st
        self._moving = True
        tolerance = self.zero_tol if value == 0 else self.rtol * abs(value)
        _timeout = timeout if timeout is not None else self.timeout # in case we override the timeout in set

        def poll():
            rb = None
            try:
                self.setpoint.put(value)
                deadline = time.monotonic() + _timeout
                while time.monotonic() < deadline:
                    if self._stop_event.is_set():
                        return
                    rb = self.readback.get()
                    if rb is not None:
                        self._run_subs(sub_type=self.SUB_READBACK, value=rb, timestamp=time.time())
                        if abs(rb - value) <= tolerance:
                            st.set_finished()
                            return
                    time.sleep(0.5)
                st.set_exception(TimeoutError(
                    f"{self.name} did not reach {value} within {_timeout} s (reads {rb})"))
            except Exception as exc:
                if not st.done:
                    st.set_exception(exc)
            finally:
                self._moving = False

        threading.Thread(target=poll, daemon=True).start()
        return st

    SUB_READBACK = "readback"
    _default_sub = SUB_READBACK
