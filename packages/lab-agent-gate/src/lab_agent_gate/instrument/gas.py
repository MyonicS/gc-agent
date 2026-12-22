"""`gas.json`: the flows right now, for the lab page.

The runner reads every gas device of the setup (the manifest's
``safe_state``: every device that can be set) every ``READ_EVERY_S``, read
only, and writes ``state/gas.json`` whole each time::

    {"read_at": "<ISO time>",
     "devices": {"N2_mfc": {"setpoint": 20.0, "readback": 19.9, "unit": "ml/min",
                            "safe_value": 0.0, "max": 50.0, "error": null}}}

``max`` is the top of the device's limits (its device file), so the page can
draw each flow as a bar of its range; ``null`` when not known.

A device that doesn't answer has ``error`` and no numbers; one failing
device doesn't stop the others. A setup with no gas devices writes
``{"devices": {}}`` once. No history: the file is overwritten.

Nothing here ever writes to a device: it reads the setpoint and readback
signals of devices built by ``devices.load_device`` (the same allowed
classes), never through a device's ``set``. The page shows the flows only
from this file, never from what a button did.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from .._files import now_iso, write_json
from . import devices as instrument_devices

logger = logging.getLogger("lab_agent_gate.runner_loop")

READ_EVERY_S = 5.0


def read_device(device) -> dict:
    """The setpoint and readback a device reports, and its unit; read only."""
    return {"setpoint": float(device.setpoint.get()), "readback": float(device.readback.get()),
            "unit": getattr(device, "egu", None)}


class GasReader:
    """Reads the setup's gas devices and writes ``gas.json``; the devices are
    built once and built again after a failure."""

    def __init__(self, setup_dir: Path, path: Path):
        self.setup_dir = Path(setup_dir)
        self.path = Path(path)
        self.devices: dict[str, object] = {}

    def read_once(self) -> dict:
        """One reading of every gas device, written to ``gas.json``; returns it."""
        from ..manifest import load_safe_state

        try:
            safe, failed = load_safe_state(self.setup_dir)
        except Exception as e:  # noqa: BLE001 -- setup.yaml unreadable: say so in the file
            reading = {"read_at": now_iso(), "devices": {}, "error": f"{type(e).__name__}: {e}"}
            write_json(self.path, reading)
            return reading
        found: dict[str, dict] = {}
        for name, error in failed.items():
            found[name] = {"setpoint": None, "readback": None, "unit": None, "safe_value": None,
                           "max": None, "error": error}
        for name, entry in safe.items():
            try:
                if name not in self.devices:
                    self.devices[name] = instrument_devices.load_device(entry.file)
                values = read_device(self.devices[name])
                found[name] = {**values, "safe_value": entry.value, "max": entry.high, "error": None}
            except Exception as e:  # noqa: BLE001 -- one device must not stop the others
                self.devices.pop(name, None)
                found[name] = {"setpoint": None, "readback": None, "unit": None,
                               "safe_value": entry.value, "max": entry.high, "error": f"{type(e).__name__}: {e}"}
        reading = {"read_at": now_iso(), "devices": dict(sorted(found.items()))}
        write_json(self.path, reading)
        return reading

    def loop(self, stop: threading.Event, every: float = READ_EVERY_S) -> None:
        """Read until ``stop``; a setup with no gas devices is read once."""
        while not stop.is_set():
            try:
                reading = self.read_once()
            except Exception as e:  # noqa: BLE001 -- gas.json unwritable: log, try again
                logger.error("gas.json not written: %s", e)
                reading = {"devices": None}
            if reading["devices"] == {} and "error" not in reading:
                return
            stop.wait(every)

    def start(self, stop: threading.Event, every: float = READ_EVERY_S) -> threading.Thread:
        """In a thread of its own, so a device that is slow to answer never
        holds up the runner's look at ``KILL``."""
        thread = threading.Thread(target=self.loop, args=(stop, every), name="gas.json", daemon=True)
        thread.start()
        return thread
