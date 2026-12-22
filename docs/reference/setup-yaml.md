# `setup.yaml` and device files

A setup is one GC and the hardware around it, described by one folder in
the settings: `settings/setups/<setup>/`. Its `setup.yaml` says what the
setup is (its GC, its devices and their safe values, the checks every GC
method must pass, the plans it offers, where its GC server and its Tiled
come from, the code it runs), and each piece of hardware has a device file
under `devices/`. Both are loaded strictly: anything unknown, missing or out
of range refuses the whole setup, so `gc-agent up` starts nothing. This page
lists every key and every refusal. How to write a setup for your lab:
[The setup folder](../lab/setup-folder.md); why a setup is the unit of
configuration:
[ADR-0012](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0012-setup-is-the-unit-of-configuration.md).

## The folder

```text
settings/setups/<setup>/
├── setup.yaml          what the setup is (this page)
├── limits.json         the GC server's method limits; the checks read it too (limits.json page)
├── devices/<name>.yaml one file per piece of hardware (below)
└── gc/                 the agent's skill about this GC: SKILL.md, references/
```

The repository's `setups/` holds three examples: `sim-gc` (the
simulated GC, the one `gc-agent init` copies), `bran` (a GC with a
gas-sampling valve and four mass flow controllers) and `liquid-gc` (a GC with
a liquid autosampler). See [limits.json](limits.md) and
[The GC skill](../lab/gc-skill.md) for the other two files.

## `setup.yaml` keys

Schema 3. Every key below is required unless marked optional.

| Key | Type | What it does |
|---|---|---|
| `schema` | `3` | The file's layout version. Anything else is refused. |
| `name` | name | The setup's name: lowercase letters, digits and `-`, the same as its folder. Not `lab` (the page's project) or `all` (`gc-agent kill all`). |
| `description` | text | One line: what the rig is. The agent reads it. |
| `operator` | text | The Mattermost user the setup's questions and alerts go to. Required even with `notifier.kind: none`. |
| `code` | tag or commit, optional | The GC-agent tag or commit this setup runs. Not set: the checkout's `HEAD` at `gc-agent up`. Letters, digits, `_`, `.`, `-`, at most 128. |
| `gc` | mapping | The GC: [below](#gc). |
| `gc_server` | `gc-sim`, `external` or a `chemstation:` block | Where the GC server comes from: [below](#gc_server). |
| `tiled` | `own` or an `external:` block | Where the runs are stored: [below](#tiled). |
| `devices` | mapping | Every piece of hardware: device name to its file, relative to the setup's folder. [Device files](#device-files). |
| `safe_state` | mapping | One safe value for every device except the GC: [below](#safe_state). |
| `checks` | list | The checks every GC method must pass, by name; `[]` for none: [below](#checks). |
| `plans` | list | The plans the agent may run on this setup: [below](#plans). |
| `strategies` | list | The agent's strategy skills offered on this setup: [below](#strategies). |

Any other key is refused, naming the allowed ones. `interlocks` is
reserved and refused by name: nothing enforces it yet, so a file that has
it must not look protected by it.

### `gc`

| Key | Type | What it does |
|---|---|---|
| `gc.device` | device name | The GC's name under `devices`. Its device file must be a `GCDetector`. |
| `gc.skill` | folder | The folder of the agent's text about this GC, with a `SKILL.md`, relative to the setup's folder. It may point into another setup's folder (the simulated GC reads the real one's text); nothing outside the setups folder. |
| `gc.expected_injection_s` | positive number | One injection's whole cycle in seconds, the oven's cool-down included. The run's end estimate uses it until real injections are timed. |
| `gc.templates` | list of method names, optional | The starting methods on the GC: a fresh start keeps these and archives every other method. `gc-agent fresh-start` refuses a setup without it. Names of letters, digits, `_`, `.`, `-`, each once. |

!!! warning "Keep the skill in `gc/`"
    The agent's container loads the GC skill from `/setups/<setup>/gc`
    whatever `gc.skill` says, so put it in the setup's `gc/` folder (a
    link to another setup's `gc/` works, as `sim-gc` does).
### `gc_server`

Where the setup's GC server comes from: the HTTP service that runs methods
on the GC, writes new methods from templates and returns the raw data. Its
API: [The GC server's API](gc-server-api.md).

=== "`gc-sim`"

    ```yaml
    gc_server: gc-sim
    ```

    The simulated GC, a service of the setup's own project
    (`packages/gc-sim/compose.yaml`), reached as `http://gc-sim:8031`. It
    runs under the setup's `limits.json` (the copy in effect, read again at
    every method written). Its methods and runs live in
    `data/<setup>/gc-sim/`. See [The simulator](../concepts/simulator.md).

=== "`chemstation:`"

    ```yaml
    gc_server:
      chemstation:
        pc: 192.0.2.11                       # the GC PC
        folders:
          comm:    {mount: /mnt/my-gc/comm}
          data:    {mount: /mnt/my-gc/data,    chemstation: 'C:\cs_data\1\Data\Automation'}
          methods: {mount: /mnt/my-gc/methods, chemstation: 'C:\cs_data\1\Methods\Automation'}
        start_timeout_s: 900
        vials: null                          # or "101-116" with an autosampler
    ```

    The ChemStation GC server (`packages/gc-automation/compose.yaml`) as a
    service of the setup's project, on the lab PC, reached as
    `http://gc-server:8000`. It reaches the GC PC's folders through SMB
    shares the lab PC mounts (from `/etc/fstab`, a step you do once), and
    refuses to start unless each is an SMB mount. `up` derives the server's
    variables from this block (`GC_COMM_DIR`, `GC_PATH_MAP`,
    `GC_METHOD_DIR`, `GC_START_TIMEOUT`, `GC_ALS_VIALS`) and gives it the
    setup's `limits.json` as `GC_LIMITS_FILE`. See
    [Agilent ChemStation](../lab/agilent-chemstation.md) and
    [ADR-0011](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0011-gc-server-off-the-gc-pc.md).

    | Key | Type | What it does |
    |---|---|---|
    | `pc` | address or host name | The GC PC: letters, digits, `.`, `-`. The sandbox check proves the agent can't reach its SMB port (445). |
    | `folders.comm.mount` | absolute path | Where the lab PC mounts the GC PC's command folder (the macro's `cmd` and `reply` files). |
    | `folders.data.mount` | absolute path | Where the lab PC mounts ChemStation's data folder. |
    | `folders.data.chemstation` | Windows folder | The same folder as ChemStation names it, such as `'C:\cs_data\1\Data\Automation'`. |
    | `folders.methods.mount` | absolute path | Where the lab PC mounts the method library. |
    | `folders.methods.chemstation` | Windows folder | The same folder as ChemStation names it. |
    | `start_timeout_s` | positive number | How long the server waits for a run to start acquiring: the oven's cool-down, plus the syringe washes with an autosampler. |
    | `vials` | `null` or vial list | `null` for a GC without an autosampler; otherwise the vials a run may name, as ChemStation numbers them: `"101-116"` or `"101,103"`. |

    All four keys are required (`vials: null` included). **Refused:** a
    mount that isn't an absolute path of letters, digits, `_`, `.`, `/`,
    `-`, is `/`, contains `.` or `..`, or lies inside another of the three;
    the same mount twice; a ChemStation folder that isn't `X:\...` of
    letters, digits, `_`, `.`, `-`, spaces; a `vials` string in another
    form; `gc_server: chemstation` written as a bare word. **Also refused:**
    a GC device file whose `base_url` isn't `http://gc-server:8000`, or
    whose `data_dir` and `method_dir` aren't the folders this block names
    (compared without case and trailing backslash): the server would refuse
    every run.

=== "`external`"

    ```yaml
    gc_server: external
    ```

    A GC server outside the setup's project, for instance on the GC PC
    itself, reached only at the `base_url` in the GC's device file. `up`
    starts no GC server. The sandbox check proves the agent can't reach that
    address.

    !!! note
        An external server reads its own limits file (its
        `GC_LIMITS_FILE`), not the setup's `limits.json`. Keep the two the
        same by hand: the setup's checks read the setup's file, and the
        server enforces its own.

### `tiled`

Where the setup's runs are stored.

=== "`own`"

    ```yaml
    tiled: own
    ```

    The setup's own Tiled, a service of its project
    (`deployment/tiled/compose.yaml`), its storage in `data/<setup>/tiled/`,
    its two keys made by the `tiled-keys` job. The simplest choice, and the
    only one a fresh start accepts.

=== "`external:`"

    ```yaml
    tiled:
      external:
        url: https://tiled.example.org:8443
        node: gc-agent/my-gc
    ```

    | Key | Type | What it does |
    |---|---|---|
    | `url` | URL | The Tiled server, `http(s)://host[:port]`, nothing more. |
    | `node` | path | The node the setup writes beneath: names of letters, digits, `_`, `.`, `-`, joined by `/`. |

    The node and two keys (a writer and a read-only one) are made by that
    Tiled's owner; you store the keys with `gc-agent secret set
    tiled/<setup>/writer` and `tiled/<setup>/ro`. `gc-agent fresh-start`
    refuses a setup on an external Tiled. See [Data](../concepts/data.md).

### `safe_state`

```yaml
safe_state:          # where the end of a run and the kill switch put each device
  N2_mfc: 0
  CO2_mfc: 0
```

One number for every device except the GC: the value the kill switch, and
the end of every run that set the device, put it to. `safe_state: {}` for a
setup with the GC only.

**Refused:** a name not under `devices`; a value for the GC (it has none:
the kill switch does not stop a GC run in progress); a device without one;
a value that isn't a number; a value for a device that cannot be set; a
device whose file has no `limits`; a value outside those limits.

The kill switch reads only `devices` and `safe_state` (and those device
files), never the rest, so a setup whose other parts are broken still has
its gas closed. See [Safety](../concepts/safety.md).

### `checks`

```yaml
checks: [molsieve_window]     # or []
```

The checks every GC method must pass before it is created and before it
runs, by name, each once. They read the setup's `limits.json`.

| Check | Needs | What it checks |
|---|---|---|
| `molsieve_window` | `limits.json` with a `molsieve` block | The molsieve valve's window closes before the CO2 front leaves the column ([ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md)). |

**Refused:** an unknown name; a name twice; a check named but no
`limits.json` in the folder, a `limits.json` that doesn't load, or one
without what the check needs. See [limits.json](limits.md#what-the-setups-checks-read)
and [Limits and checks](../lab/limits-and-checks.md).

### `plans`

```yaml
plans: [injections]
```

The plans the agent may run here, each once, at least one. Each must be in
the code's plan registry (`packages/lab-agent-gate/src/lab_agent_gate/plans/`;
today `injections`). See [Plans](plans.md).

### `strategies`

```yaml
strategies: [standard, valves]
```

The agent's strategy skills offered on this setup, each once, at least
one; names of lowercase letters, digits and `-`. Each name is the skill
`agent-instructions/skills/strategy-<name>/` in the code: today `standard`
(needs nothing special) and `valves` (a GC with a switching valve). The
loader checks only the names; a strategy without its `SKILL.md` stops pi
from starting (`lab-agent-gate setup-docs` refuses it). See
[What the agent is told](agent-instructions.md).

### The hosts the agent must not reach

Nothing in `setup.yaml` lists them: they are derived, so a new device is in
the sandbox check without anyone remembering it. They are the setup's Tiled
(`tiled:8000`, or the external URL's host and port), every address in the
device files (`base_url`, `gateway_host:gateway_port`), the ChemStation
block's `pc` on port 445, and the Docker host's ports 22 and 8000. See
[Safety](../concepts/safety.md).

### Examples

=== "Simulated GC"

    The example `gc-agent init` copies (`setups/sim-gc/`).

    ```yaml
    schema: 3
    name: sim-gc
    description: Simulated GC (gc-sim) with a molsieve and the calibration bottle; runs are instant
    operator: <mattermost-user>
    gc:
      device: gc
      skill: gc/
      expected_injection_s: 540
      templates: [Automation_0003]
    gc_server: gc-sim
    tiled: own
    devices:
      gc: devices/gc.yaml
    safe_state: {}
    checks: [molsieve_window]
    plans: [injections]
    strategies: [standard, valves]
    ```

=== "ChemStation GC with gas MFCs"

    After `setups/bran/`.

    ```yaml
    schema: 3
    name: my-gas-gc
    description: 7890 GC with gas-sampling valve; N2, CO2, CH4 and a calibration gas
    operator: <mattermost-user>
    gc:
      device: gc
      skill: gc/
      expected_injection_s: 540
      templates: [MY_TEMPLATE_METHOD]
    gc_server:
      chemstation:
        pc: 192.0.2.11
        folders:
          comm:    {mount: /mnt/my-gas-gc/comm}
          data:    {mount: /mnt/my-gas-gc/data,    chemstation: 'C:\cs_data\1\Data\Automation'}
          methods: {mount: /mnt/my-gas-gc/methods, chemstation: 'C:\cs_data\1\Methods\Automation'}
        start_timeout_s: 900
        vials: null
    tiled: own
    devices:
      gc:        devices/gc.yaml
      N2_mfc:    devices/N2_mfc.yaml
      CO2_mfc:   devices/CO2_mfc.yaml
      CH4_mfc:   devices/CH4_mfc.yaml
      calib_mfc: devices/calib_mfc.yaml
    safe_state:
      N2_mfc: 0
      CO2_mfc: 0
      CH4_mfc: 0
      calib_mfc: 0
    checks: []
    plans: [injections]
    strategies: [standard, valves]
    ```

=== "ChemStation GC with an autosampler"

    After `setups/liquid-gc/`.

    ```yaml
    schema: 3
    name: my-liquid-gc
    description: 7890A + 7693 autosampler, Rtx-WAX, FID
    operator: <mattermost-user>
    gc:
      device: gc
      skill: gc/
      expected_injection_s: 2700
      templates: [MY_TEMPLATE_METHOD]
    gc_server:
      chemstation:
        pc: 192.0.2.12
        folders:
          comm:    {mount: /mnt/my-liquid-gc/comm}
          data:    {mount: /mnt/my-liquid-gc/data,    chemstation: 'D:\Work\Automation_data'}
          methods: {mount: /mnt/my-liquid-gc/methods, chemstation: 'C:\Chem32\1\Methods\Automation'}
        start_timeout_s: 900
        vials: "101-116"
    tiled: own
    devices:
      gc: devices/gc.yaml
    safe_state: {}
    checks: []
    plans: [injections]
    strategies: [standard]
    ```

---

## Device files

One YAML file per piece of hardware, `devices/<name>.yaml`, in its
package's ophyd format. `type:` names the device class; only the classes
on the code's allowed list can be named (`instrument/devices.py`), and a
file holds no import path, so a device file cannot make GC-agent load other
code. `name:` is the device's name, the same as its key under `devices`.

| `type` | Package | What it is | Can be set |
|---|---|---|---|
| `GCDetector` | `gc-ophyd` | The GC, through its GC server. | no: it has no safe value |
| `MassFlowController` | `ophyd-opc-devices` | A mass flow controller through an OpenOPC2 gateway (OPC DA). | yes |

Device files hold **hardware only**. The gateway adds what belongs to the
lab or the run when it builds a device: the Tiled address and key file, the
campaign's data folder name, and the vial for each injection. Host-specific
values never go into a device file.

**When they are checked.** `setup.yaml`'s loader reads each file's `type`
and `limits` at `up` (an unknown type, `limits` that aren't `[low, high]`
numbers are refused there). The other keys are checked when the device is
built, at the start of every run and by the kill switch, through the
package's loader.

### `GCDetector`

```yaml
type: GCDetector
name: gc

# the GC server
base_url: http://gc-server:8000            # gc-sim: http://gc-sim:8031
method: MY_TEMPLATE_METHOD
method_dir: C:\cs_data\1\Methods\Automation\
data_dir: C:\cs_data\1\Data\Automation
instrument: Agilent 7890 GC
timeout_s: 1800.0
poll_period: 5.0

# how the raw traces are stored in Tiled
minutes_per_chunk: 1.0
layout: per_injection
```

| Key | Required | Default | What it does |
|---|---|---|---|
| `type` | yes | | `GCDetector`. |
| `name` | yes | | The device's name. |
| `base_url` | yes | | The GC server. With `gc_server: chemstation`, must be `http://gc-server:8000`; with `gc-sim`, `http://gc-sim:8031`; with `external`, wherever it runs. |
| `method` | yes | | A method name (no `.M`): the device's starting method. Plans name the method for each injection. |
| `data_dir` | yes | | ChemStation's data folder, as ChemStation names it. With a `chemstation:` block, the same as `folders.data.chemstation`. |
| `method_dir` | no | not set | The method library, as ChemStation names it; sent with every method lookup and every run, so the method checked is the method loaded. With a `chemstation:` block, the same as `folders.methods.chemstation`. Set it. |
| `instrument` | no | not set | A label for the instrument, recorded in Tiled when the data doesn't carry one. |
| `timeout_s` | no | 1800 | The longest a run may take, in seconds. |
| `poll_period` | no | 5.0 | Seconds between polls of a run's status. |
| `layout` | no | `stacked` | How runs are stored in Tiled: `per_injection` (each injection its own node; the method may change between injections, as in method development) or `stacked` (one array per channel, for a fixed method). [ADR-0004](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0004-gc-raw-storage-dual-layout.md). |
| `minutes_per_chunk` | no | 1.0 | Chunk size along the retention-time axis in Tiled. [ADR-0002](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0002-gc-chromatogram-data-path.md). |

Added by the gateway, never written in the file: `tiled_uri`,
`tiled_api_key_file`, `experiment_name` (the campaign), `vial` (each
injection). **Refused** when the device is built: an unknown key, a
`layout` other than the two, and `type` or `name` given from outside the
file.

### `MassFlowController`

```yaml
type: MassFlowController
name: N2_mfc

# the OpenOPC2 gateway on the gas control PC
gateway_host: 192.0.2.10
gateway_port: 7766
opc_server: My_OPC_DA_Server

setpoint_tag: N2_MFC_Setpoint_SP
readback_tag: N2_MFC_Value_PV
limits: [0, 200]       # the same limit as set on the gas control system
rtol: 0.05             # reached when the readback is within 5 % of the setpoint
timeout: 20            # seconds to reach it
egu: ml/min
```

| Key | Required | Default | What it does |
|---|---|---|---|
| `type` | yes | | `MassFlowController`. |
| `name` | yes | | The device's name. Plans refer to gas flows by these names. |
| `gateway_host` | yes | | The OpenOPC2 gateway's address. The sandbox check proves the agent can't reach it. |
| `gateway_port` | yes | | The gateway's port. |
| `opc_server` | yes | | The OPC DA server's name on the gas control PC. |
| `setpoint_tag` | yes | | The OPC tag written with the setpoint. |
| `readback_tag` | yes | | The OPC tag read for the actual flow. |
| `limits` | yes, in practice | `[0, 200]` in the class | `[low, high]` in `egu`. The device refuses a setpoint outside them before writing anything. `setup.yaml` refuses a device in `safe_state` whose file has none, and a safe value outside them. |
| `rtol` | no | 0.05 | A set is done when the readback is within `rtol` times the setpoint. |
| `zero_tol` | no | 0 | How far from 0 the readback may rest when the setpoint is 0, in `egu`. 0: "off" means a readback of exactly 0. |
| `timeout` | no | 15 | Seconds a set may take before it fails. |
| `egu` | no | `ml/min` | The unit, for display. |

**Limits live in the hardware**
([ADR-0013](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0013-limits-in-the-hardware-plans-in-plain-bluesky.md)):
`limits` mirror the limit set on the gas control system itself, which
refuses an out-of-range write again (the device then fails the set with
`OpcWriteRefused`). Change both together. See [Gas](../lab/gas.md).

### Another kind of device

There is no third device class yet. Adding one is a code change: an ophyd
class, an entry in `DEVICE_CLASSES` (`instrument/devices.py`: how it is
built and whether it can be set), its agent doc
(`agent-instructions/devices/`, named in `cli.py`'s `DEVICE_DOCS`), and the
plans that use it. See [Gas devices](../lab/gas.md#adding-a-different-kind-of-gas-device).
