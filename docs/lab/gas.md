# Gas devices (MFCs)

A setup can let the agent set gas flows, for example a calibration gas or
the feed of a reactor whose outlet the GC samples. This page explains how a
mass flow controller (MFC) plugs into GC-agent, the OPC route the paper used,
how its limits and safe value work, what happens to the gas at the end of a
run and on the emergency stop, and how to add a different kind of gas
device. A GC without gas lines (a liquid-injection GC, say) needs none of
this: skip to [Write the setup folder](setup-folder.md).

!!! warning "Safety-critical hardware stays under its own control software"
    GC-agent never drives gas hardware directly. The MFCs stay under the
    vendor's validated control software, with its own limits and interlocks;
    GC-agent asks that software for a setpoint, and the software can refuse.
    The physical emergency stop and the control system's interlocks stay in
    human hands. GC-agent's kill switch covers only the gas GC-agent set.

## What a gas device is

A **gas device** is an [ophyd](https://blueskyproject.io/ophyd/) device:
the Python object Bluesky plans use to set and read a piece of hardware.
Each one is described by one YAML file in the setup's `devices/` folder,
which names its class from a short list of allowed classes and gives its
settings. A file can't name arbitrary code: the loader knows the class
names in `lab_agent_gate/instrument/devices.py` and refuses any other
([ADR-0012](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0012-setup-is-the-unit-of-configuration.md)).

Today there is one gas device class, `MassFlowController`, from the package
`ophyd-opc-devices`. It reaches the MFCs over OPC-DA.

## The OPC route (used in the paper)

OPC-DA is an older Windows standard for reading and writing values ("tags")
of industrial control software. The paper's reactor is run by a commercial
control system on its own Windows PC, the **gas control PC**, which exposes
each MFC's setpoint and readback as OPC-DA tags. OPC-DA works only on
Windows, so a small gateway, **OpenOPC2**, runs on the gas control PC and
offers those tags over the network (Pyro5, TCP port 7766). The
`MassFlowController` device on the lab PC talks to that gateway.

```mermaid
flowchart LR
    subgraph lab["Lab PC"]
        run["a run<br/>(runner container, Bluesky)"]
        dev["MassFlowController<br/>(ophyd-opc-devices)"]
        run --> dev
    end
    subgraph gaspc["Gas control PC (Windows)"]
        gw["OpenOPC2 gateway<br/>port 7766"]
        opc["vendor's OPC-DA server"]
        sw["vendor control software<br/>limits and interlocks"]
        gw -- "DCOM" --> opc --> sw
    end
    dev -- "Pyro5 over TCP" --> gw
    sw --> mfc["MFCs"]
```

What you need on the gas control PC:

- the vendor's control software with its OPC-DA server, running;
- the OpenOPC2 gateway, installed and running as a service
  ([OpenOPC2](https://github.com/iterativ/openopc2));
- in the vendor software: a **limit for each MFC** the agent may set (below).

!!! warning "The OPC gateway has no login"
    Anything that can reach port 7766 on the gas control PC can read and
    write its tags. Allow that port from the lab PC only (a firewall rule on
    the gas control PC). The agent can't reach it: its sandbox has no route
    there, and the sandbox checks prove it for every address in the setup's
    device files.

## The device file

One file per MFC, in the setup's `devices/` folder. An example
(`devices/N2_mfc.yaml`):

```yaml
type: MassFlowController
name: N2_mfc                       # the name plans and the page use

gateway_host: 192.0.2.10           # the gas control PC
gateway_port: 7766                 # OpenOPC2's port
opc_server: <the vendor's OPC-DA server name>

setpoint_tag: <the MFC's setpoint tag>
readback_tag: <the MFC's measured-value tag>
limits: [0, 200]                   # = the limit set in the vendor software, mL/min
rtol: 0.05                         # "reached" means within 5 % of the setpoint
# zero_tol: 0.05                   # only if the MFC rests a little off 0 with the gas off
timeout: 20                        # seconds to reach it before the set fails
egu: ml/min                        # the unit shown on the page
```

- **Check what the MFC reads with its gas off.** "Off" means a readback of
  exactly 0. If yours rests a little off, at 0.02 mL/min, say, set `zero_tol`
  just above that. Without it, every run's end and the Emergency stop report
  the MFC as not safe, although its gas is off.
- **Tag names are copied exactly as the OPC server spells them, spaces
  included.** Some control systems put spaces in tag names.
- `gateway_host` is required; there is no default gateway.
- Each device is listed in `setup.yaml` under `devices:` and has a safe
  value under `safe_state:` ([Write the setup folder](setup-folder.md)).
  Every key: [setup.yaml and device files](../reference/setup-yaml.md).

## Limits live in the hardware

An MFC's limits are set **in the vendor's control software**, by the person
responsible for the gas system, and the device file's `limits` mirror them
([ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md)).
Two layers refuse a value outside them:

1. **The ophyd device**, before anything is written: `check_value` raises
   `LimitError`. A plan checks every flow this way before anything moves,
   so a bad flow refuses the whole run up front.
2. **The vendor software**, on every write: it answers a value outside its
   limit with an error and keeps the old setpoint. The device reads that
   answer and fails at once (`OpcWriteRefused`); a refusal is never retried.
   On the paper's rig this was tested by writing outside the limit: the
   control software refused and the setpoint stayed.

**Change both together.** Until the limits can be read from the hardware,
the device file is a copy kept by hand. There is no limit on the total flow
in software; if you need one, it belongs in the hardware.

## The safe value

Every device that can be set has a **safe value** in `setup.yaml`'s
`safe_state:` (0 for an MFC). It must lie inside the device's limits; the
setup doesn't load otherwise. The GC has none.

| When | What happens to the gas |
|---|---|
| A run ends, however it ends (done, failed, stopped by the agent, the emergency stop) | every device **that run set** goes back to its safe value; a device it never set is not touched. Each must confirm within its timeout; one that doesn't is alerted (`device_not_safe`) and must be checked by hand; the runner also tries again, below. |
| The emergency stop (the page's button, or `gc-agent kill <setup> --engage`) | the runner sets **every** device of `safe_state` at once, with or without a plan running, so gas left on by an earlier run or set by hand is closed too. A running plan is also aborted within about a second and sets the devices it set back to safe; if it hasn't within 15 s, the runner ends it and sets the safe values again. `gc-agent kill` on the lab PC also sets **every** device of `safe_state` itself, from its own process, so it works even when the runner and the run hang. |
| The run's process dies (killed, out of memory) | the runner sees it and sets every device of `safe_state`, marks the run interrupted and alerts "check the gas flows". |
| A device doesn't confirm its safe value (the gas control PC doesn't answer, say) | an alert at once (`device_not_safe`: check it by hand); the runner tries again every 10 s until every device confirms, then alerts that too (`device_safe`). It stops trying when you clear the emergency stop or a new run starts. |
| The lab PC loses power or reboots | **nothing sets the MFCs**: they hold their last setpoint until the runner starts again and finds the unfinished run. The vendor software's own interlocks are what protect you here. |

A running GC method is not stopped by the emergency stop: it finishes with
the gas off ([The safety model](../concepts/safety.md)).

## Which plans set gas

Only plans set hardware, and a plan sets gas only where its config says so.
In the `injections` plan each entry may carry a `gas` block
([Plans](../reference/plans.md)):

```json
{"method": "MY_TEMPLATE",
 "gas": {"flows": {"N2_mfc": 10}, "settle_s": 60, "off_after_s": 120}}
```

- `flows`: mL/min, by device name;
- `settle_s`: how long to wait after setting the flows, before injecting;
- `off_after_s`: `null` keeps the gas flowing; a number puts these devices
  back to their safe value that many seconds after the injection starts,
  while the GC runs.

The plan code is plain Bluesky, in
`packages/lab-agent-gate/src/lab_agent_gate/plans/_gas.py` (`check_flows`,
`set_flows`, `read_flows`, `off_after`) and `plans/injections.py`. Before
each injection with gas, the flows are read into the run's `gas` stream in
Tiled. While the setup runs, the runner reads every gas device every 5 s,
read only, for the page's flow bars.

## Check the gas devices

```bash
gc-agent doctor mysetup
```

`doctor` reads each gas device once (nothing is written) and checks that
each safe value is inside its limits. Then, with the gas system's
responsible person present, one run that sets a flow, and one emergency
stop during it: [First checks](first-checks.md).

## Adding a different kind of gas device

The direction GC-agent takes is to keep everything above the devices (the
plans, the gateway, the emergency stop, the page, the agent) unaware of how
a device is driven, and to put each new backend **below ophyd**, never in a
framework of our own.

!!! note "The EPICS route is not built yet"
    The planned route for gas devices is a small EPICS IOC on a PC next to
    the MFCs, so that each MFC becomes a pair of process variables that
    ophyd's own EPICS classes drive, with the limits held in the IOC's
    records. It is decided but not built: today, a new kind of gas device
    means a new ophyd device class.

What GC-agent uses from a gas device, read from the code:

| Used by | What it calls |
|---|---|
| a plan, before anything moves | `check_value(value)`, raising `ophyd.utils.errors.LimitError` outside the limits |
| a plan, to set a flow; the safe path | `set(value)`, returning an ophyd status that finishes when the readback has reached the setpoint, or fails |
| the end of a run | `target`: the last setpoint `set` accepted, `None` until then (only devices with a target are set back) |
| the page's flow bars | `setpoint.get()`, `readback.get()`, `egu` |
| `doctor` | `position` (one read) |
| the setup's loader | `limits: [low, high]` in the device file |

To add a class:

1. **Write the device** as an ophyd `Device`, in its own package or in
   `ophyd-opc-devices`, with a loader that builds it from its YAML file.
   Test it offline against a fake backend, as
   `packages/ophyd-opc-devices/tests/` does for OPC. A value the hardware
   refuses must fail the status, never be retried or ignored.
2. **Allow it** in `DEVICE_CLASSES`, in
   `packages/lab-agent-gate/src/lab_agent_gate/instrument/devices.py`: its
   type name, the function that builds it, and `settable=True`. Nothing
   else can name it.
3. **Tell the sandbox checks its address.** `device_addresses` in
   `lab_agent_gate/lab.py` reads `base_url`, `gateway_host` and
   `gateway_port` from device files; if your device file names its address
   under another key, add it there, so the checks prove the agent can't
   reach it.
4. **Tell the agent how to use it.** `DEVICE_DOCS` in
   `lab_agent_gate/cli.py` maps a device type to its text in
   `agent-instructions/devices/`; the agent reads one per type its setup
   has.
5. **Test it on the hardware** with the gas system's responsible person
   there: a set inside the limits, a set outside them (refused by both
   layers), the end of a run, and the emergency stop.

Safety code in GC-agent refuses by default and never gains a fallback that
proceeds (the rules in `AGENTS.md` at the repository's root): a device that
can't confirm its safe value is reported, never assumed safe. A conformance
test for device classes is planned and not built yet.

Next: [Write the setup folder](setup-folder.md).
