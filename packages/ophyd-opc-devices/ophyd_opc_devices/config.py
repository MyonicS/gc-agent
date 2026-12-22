"""Load ophyd devices from YAML config files."""

import yaml
from ophyd import Device

from ophyd_opc_devices.devices import MassFlowController

_DEVICE_TYPES: dict[str, type[Device]] = {
    "MassFlowController": MassFlowController,
}


def load_device(path: str) -> Device:
    """Instantiate a device from a YAML config file."""
    with open(path) as f:
        cfg = yaml.safe_load(f)

    device_type = cfg.pop("type")
    name = cfg.pop("name")
    cls = _DEVICE_TYPES[device_type]
    return cls(name=name, **cfg)
