# ophyd-opc-devices

Collection of ophyd devices for OPC-DA hardware, connected via the OpenOPC2 gateway running on Windows.

## Structure

```
ophyd_opc_devices/
  opc/signal.py     # OpcSignalRO, OpcSignal, OpcConnectionManager, OpcWriteRefused
  devices/mfc.py    # MassFlowController
  config.py         # load_device(): a device from its YAML file
tests/
```

`opc/` is the reusable base layer. `devices/` holds one file per device type.

## Architecture

```
Linux (Python/ophyd) → Pyro5 → TCP 7766 → OpenOPC2 gateway (Windows) → DCOM → OPC-DA server → hardware
```

Gateway host: set per device file (`gateway_host`, required; no default), port `7766`, OPC server: `opc_server`, required too.

## A device file

One YAML per physical device, in the setup's folder
(`setups/<setup>/devices/`):

```yaml
gateway_host: 192.0.2.10   # example address
gateway_port: 7766
opc_server: My_OPC_DA_Server   # the name your gas control PC gives it

type: MassFlowController
name: mfc_n2
setpoint_tag: N2_MFC_Flow_SP
readback_tag: N2_MFC_Flow_PV
limits: [0, 500]
egu: sccm
```

Tag names are copied exactly as the OPC server has them, spaces included.

```python
from ophyd_opc_devices.config import load_device
mfc_n2 = load_device("setups/<setup>/devices/mfc_n2.yaml")
```

## Adding a new device type

1. Create `ophyd_opc_devices/devices/mydevice.py`
2. Import `OpcSignal` / `OpcSignalRO` from `opc`, use `FormattedComponent` for tag names
3. Accept `*_tag` args and set them before `super().__init__()` so `FormattedComponent` can resolve them
4. Add a `set()` with settling logic if the device needs to be awaited by bluesky plans
5. Export from `devices/__init__.py`
6. Register the class in `config.py` `_DEVICE_TYPES`
7. Allow it in GC-agent: `DEVICE_CLASSES` in `lab_agent_gate/instrument/devices.py`

## Key design decisions

- `OpcConnectionManager` is a singleton per gateway — all signals share one Pyro5 TCP connection
- Connection params flow: explicit kwarg → parent device attribute → class-level default
- `OpcSignal.set()` is fire-and-forget (marks done immediately after the write)
- Device-level `set()` (e.g. `MassFlowController.set()`) adds readback polling and limit checking — put settling logic here, not on the signal
- `LimitError` is raised synchronously in `set()` before the status object is created
- A call the gateway doesn't answer fails after `OPC_TIMEOUT_S` (5 s; Pyro5's own default is to wait for ever), then counts as a lost connection
- `OpcConnectionManager.write()` raises `OpcWriteRefused` unless the OPC server answers 'Success'.
  The HTE Control PC refuses a value outside its own limits with 'Error' and keeps the old value
  (tested on Bran 2026-10-08); a refusal is never retried, a lost connection is, once.
- `MassFlowController.check_value()` is the limit check on its own (Bluesky's `Checkable`);
  `target` is the last setpoint `set()` accepted, `None` until then.
- Tests: `uv run pytest packages/ophyd-opc-devices/tests` from the repo's root (a fake OpenOPC2 proxy, no gateway)
