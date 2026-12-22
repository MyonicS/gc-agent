"""The device classes a setup may name, and the setup's safe state.

A device file (``setups/<setup>/devices/*.yaml``) names its class with
``type:``. Only the classes in ``DEVICE_CLASSES`` can be named; each entry
says which function builds it and whether it can be set. There is no import
path in a file, so a device file cannot make GC-agent load other code. Every
device GC-agent builds is built by ``load_device``, through this list: the
run's GC and MFCs, the safe state of the kill switch and of the runner. The
setup's loader (``manifest.py``) refuses a file whose class is not on it.

A device's limits are in its file and mirror the hardware's own; the device
refuses a value outside them, and the HTE Control PC refuses again. The
manifest's ``safe_state`` is where each device that can be set goes at the
end of a run (if the run set it) and when the kill switch is engaged.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

# How long each device has to confirm its safe value. MassFlowController.set
# also waits for its readback, up to its own timeout.
SAFE_TIMEOUT_S = 30.0

GC_DETECTOR = "GCDetector"
MASS_FLOW_CONTROLLER = "MassFlowController"


class DeviceError(Exception):
    pass


def _build_gc(path: Path, **overrides):
    from gc_ophyd.config import load_device

    return load_device(str(path), **overrides)


def _build_mfc(path: Path):
    from ophyd_opc_devices.config import load_device

    return load_device(str(path))


@dataclass(frozen=True)
class DeviceClass:
    build: Callable[..., object]   # (device file, **overrides) -> the device
    settable: bool                 # only a device that can be set has a safe value


DEVICE_CLASSES: dict[str, DeviceClass] = {
    GC_DETECTOR: DeviceClass(_build_gc, settable=False),
    MASS_FLOW_CONTROLLER: DeviceClass(_build_mfc, settable=True),
}


def device_class(type_name) -> DeviceClass:
    """The entry for a device file's ``type:``; refused if it is not on the list."""
    if type_name not in DEVICE_CLASSES:
        raise DeviceError(f"type {type_name!r} is not an allowed device class; "
                          f"allowed: {sorted(DEVICE_CLASSES)}")
    return DEVICE_CLASSES[type_name]


def load_device(path, **overrides):
    """One device, built from its file by its class's function (tests replace this).

    The file is read again here, so a class that is not on the list is
    refused even if the file changed after the setup was loaded.
    """
    raw = yaml.safe_load(Path(path).read_text())
    type_name = raw.get("type") if isinstance(raw, dict) else None
    return device_class(type_name).build(Path(path), **overrides)


def load_devices(setup) -> dict:
    """Every device of the setup but the GC, by name, built fresh."""
    return {name: load_device(setup.devices[name].file) for name in setup.safe_state}


def make_safe(devices: dict, safe_state: dict[str, float]) -> dict[str, str]:
    """Set each device to its safe value and wait until it confirms.

    Every device is set first, then each is waited for, so one that fails
    does not hold up the others. Never raises: returns ``{name: error}`` for
    each device that did not confirm.
    """
    started, failed = {}, {}
    for name, device in devices.items():
        try:
            started[name] = device.set(safe_state[name])
        except Exception as e:  # noqa: BLE001 -- one device's failure must not stop the others
            failed[name] = f"{type(e).__name__}: {e}"
    for name, status in started.items():
        try:
            status.wait(timeout=SAFE_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 -- includes ophyd's WaitTimeoutError
            failed[name] = f"{type(e).__name__}: {e}"
    return failed


def set_safe_state(setup_dir: Path) -> tuple[list[str], dict[str, str]]:
    """The safe path: every device of the setup's ``safe_state`` to its safe value.

    Reads only ``devices`` and ``safe_state`` from ``setup.yaml``, and the
    files of those devices (``manifest.load_safe_state``), never the plans,
    the checks or ``limits.json``: a setup whose other parts are broken
    refuses every run and still has its gas closed. A device that fails to
    load or to confirm does not stop the others. Returns the devices set
    and ``{name: error}`` for the others; raises ``ManifestError`` only when
    ``setup.yaml`` or those two keys cannot be read.
    """
    from ..manifest import load_safe_state

    safe, failed = load_safe_state(setup_dir)
    devices = {}
    for name, entry in safe.items():
        try:
            devices[name] = load_device(entry.file)
        except Exception as e:  # noqa: BLE001 -- one device must not stop the others
            failed[name] = f"{type(e).__name__}: {e}"
    failed |= make_safe(devices, {name: entry.value for name, entry in safe.items()})
    return sorted(set(devices) - set(failed)), failed
