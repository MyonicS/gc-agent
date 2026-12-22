# ophyd-opc-devices (`ophyd_opc_devices`)

ophyd devices for hardware that only speaks OPC-DA, for Bluesky plans that
run on Linux. Older control software often offers OPC-DA only, and OPC-DA
is Windows-only: the devices reach the OPC server through an
[OpenOPC2](https://github.com/iterativ/openopc2) gateway on the Windows PC.

| Module | What |
|---|---|
| `opc/signal.py` | `OpcSignalRO` and `OpcSignal` (like ophyd's `EpicsSignalRO` and `EpicsSignal`), `OpcConnectionManager`, `OpcWriteRefused` |
| `devices/mfc.py` | `MassFlowController`, the one device so far |
| `config.py` | `load_device`: a device from its YAML file |

```bash
uv run pytest packages/ophyd-opc-devices/tests   # from the repo's root; a fake gateway, no hardware
```

How to describe a device and how to add a type: [`AGENTS.md`](AGENTS.md).
