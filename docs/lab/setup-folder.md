# Write the setup folder

A **setup** is one instrument as GC-agent knows it: one GC, the gas devices
the agent may set, the GC's method limits, the checks every method must
pass, the plans the agent may run, and the text that describes the GC to the
agent. It is a folder of a few files in the lab folder's settings. This page
walks you through making one from an example, section by section, and
through what refuses it when something is wrong. Every key is listed in
[setup.yaml and device files](../reference/setup-yaml.md).

## Where it lives

The setups are in the lab folder, in its settings, which are a git
repository of their own ([The lab folder](../reference/lab-folder.md)):

```text
/srv/gc-agent/settings/
  lab.yaml, models.toml
  setups/
    sim-gc/            the simulated GC, made by gc-agent init
    mygc/              yours
      setup.yaml       what the setup is
      devices/         one file per piece of hardware
        gc.yaml
        N2_mfc.yaml    (only with gas lines)
      limits.json      the GC's method limits
      gc/              the GC's description for the agent
        SKILL.md
        references/
```

The repository's `setups/` folder holds the examples. Your own setups live
only in the lab folder, so an update of GC-agent never touches them
([ADR-0012](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0012-setup-is-the-unit-of-configuration.md)).

**What goes in a setup, and what doesn't.** A setup holds the hardware and
its numbers. Anything that depends on the lab PC (paths of the lab folder,
keys, the current campaign) is never in it: keys are in `secrets/`, the
campaign is chosen on the page, and the gateway adds the Tiled access, the
campaign's name and the vial to a device when it loads it.

## Which file is read by what

```mermaid
flowchart LR
    subgraph s["settings/setups/mygc/"]
        sy["setup.yaml"]
        dv["devices/*.yaml"]
        lj["limits.json"]
        gcs["gc/ (SKILL.md, references/)"]
    end
    up["gc-agent up<br/>loads, checks, starts"]
    gw["gateway and runner<br/>plans, checks, end of run"]
    ks["emergency stop<br/>gc-agent kill, the runner"]
    srv["GC server<br/>ChemStation's or the simulator"]
    ag["the agent<br/>reads only"]
    dr["gc-agent doctor"]
    sy --> up
    sy --> gw
    sy -- "devices and safe_state only" --> ks
    dv --> gw
    dv --> ks
    dv --> dr
    lj -- "every method it writes" --> srv
    lj -- "the setup's checks" --> gw
    gcs -- "as the skill gc-instrument" --> ag
```

The services never read the files you edit. `gc-agent up` puts a copy of the
committed settings into effect, and every service reads that copy; an edit
changes nothing until you commit it and run `gc-agent up <setup>` again
([ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md)).
The emergency stop reads only the devices and their safe values, so a setup
whose other parts are broken still has its gas closed.

## Step 1: Copy an example

| Example | What it is | Start from it for |
|---|---|---|
| `sim-gc` | the simulated on-line GC, no hardware | trying GC-agent; `gc-agent init` puts it in your lab folder |
| `liquid-gc` | an Agilent 7890A with an autosampler, through ChemStation; no gas lines | **a GC only** |
| `bran` | an Agilent 7890 with valves, through ChemStation, and four MFCs over OPC | **a GC with gas lines** |

```bash
cd /srv/gc-agent/settings
cp -rL ~/gc-agent/setups/liquid-gc setups/mygc     # or setups/bran; ~/gc-agent is your checkout
```

`-L` copies the files a link points to, not the link (`sim-gc/gc` is a
link to `bran/gc` in the repository). The folder's name is the setup's
name: lowercase letters, digits and `-`, not `lab` and not `all`.

Then go through the files in this order: `setup.yaml`, `devices/`,
`limits.json`, `gc/`.

## Step 2: `setup.yaml`, section by section

### Who it is

```yaml
schema: 3                      # the manifest's version; always 3 for now
name: mygc                     # the same as the folder's name
description: Agilent 7890A with autosampler, one wax column, FID
operator: alice                # who gets the setup's questions and alerts (the notifier's user name)
```

### The GC

```yaml
gc:
  device: gc                   # its name under devices:
  skill: gc/                   # the agent's description of the GC (a folder with SKILL.md)
  expected_injection_s: 2700   # one injection's whole cycle, in seconds
  templates: [MY_TEMPLATE]     # the starting methods a fresh start keeps
```

- `expected_injection_s` feeds the agent's time estimates. Measure it: from
  one injection's start to the next one's, with the oven's cool-down and
  the autosampler's washes, not only the oven program.
- `templates` is optional, but a fresh start (which archives every other
  method before a blind campaign) refuses a setup without it.

### Where its GC server, Tiled and code come from

```yaml
gc_server:                     # gc-sim | external | a chemstation: block
  chemstation: { ... }         # see Connect an Agilent GC
tiled: own                     # its own database, in the setup's project
# code: v1.0.0                 # optional: the tag or commit this setup runs
```

| `gc_server` | Means | `devices/gc.yaml`'s `base_url` |
|---|---|---|
| `{chemstation: {...}}` | our ChemStation server runs as a container of the setup ([Connect an Agilent GC](agilent-chemstation.md#step-5-the-gc_server-block-in-setupyaml)) | `http://gc-server:8000`, nothing else |
| `gc-sim` | the simulated GC runs as a container of the setup ([The simulator](../concepts/simulator.md)) | `http://gc-sim:8031` |
| `external` | a GC server that runs elsewhere, reached at its address ([Connect another GC](other-gc.md)) | its address |

`tiled: own` gives the setup its own Tiled database. To write into a
larger, existing Tiled instead:
`tiled: {external: {url: https://tiled.example:8443, node: gc-agent/mygc}}`
([Data](../concepts/data.md)). Without `code:`, a setup runs the checkout's
current commit at `gc-agent up`.

### Devices and their safe values

```yaml
devices:                       # every piece of hardware, nothing else
  gc: devices/gc.yaml
  N2_mfc: devices/N2_mfc.yaml
safe_state:                    # one value for every device but the GC
  N2_mfc: 0
```

Every device that can be set needs a **safe value**, inside the limits in
its device file: where it goes at the end of every run that set it and on
the emergency stop ([Gas devices](gas.md#the-safe-value)). The GC has none.
A setup with only a GC writes `safe_state: {}`.

### Checks, plans and strategies

```yaml
checks: []                     # the checks every GC method must pass; [] for none
plans: [injections]            # the plans the agent may run on this setup
strategies: [standard]         # the agent's campaign strategies
```

- `checks` names setup-specific method checks that ship with GC-agent.
  There is one today, `molsieve_window`, for a GC with a molsieve column
  switched by a valve; it reads its numbers from `limits.json`
  ([Limits and method checks](limits-and-checks.md)).
- `plans` names plans from GC-agent's plan registry. There is one today,
  `injections`: one injection per entry, each with its method, its vial (on
  an autosampler) and optionally its gas ([Plans](../reference/plans.md)).
- `strategies` names the campaign strategies the agent may follow:
  `standard` (explore, identify the peaks, model, optimise, validate) works
  on every GC; `valves` is for a method in which a valve switches a second
  column in for part of the run.

### The whole file, a GC only

```yaml
schema: 3
name: mygc
description: Agilent 7890A + 7693 autosampler, wax column, FID
operator: alice
gc:
  device: gc
  skill: gc/
  expected_injection_s: 2700
  templates: [MY_TEMPLATE]
gc_server:
  chemstation:
    pc: 192.0.2.12
    folders:
      comm:    {mount: /mnt/mygc/comm}
      data:    {mount: /mnt/mygc/data,    chemstation: 'D:\Automation_data'}
      methods: {mount: /mnt/mygc/methods, chemstation: 'C:\Chem32\1\Methods\Automation'}
    start_timeout_s: 900             # the oven's cool-down plus the syringe washes
    vials: "101-116"                 # sample positions only, never wash or waste
tiled: own
devices:
  gc: devices/gc.yaml
safe_state: {}                       # no gas lines, nothing to make safe
checks: []
plans: [injections]
strategies: [standard]
```

### The whole file, a GC with gas lines

```yaml
schema: 3
name: myrig
description: Agilent 7890 with gas-sampling valve; N2, CO2 and a calibration gas
operator: alice
gc:
  device: gc
  skill: gc/
  expected_injection_s: 1100
  templates: [MY_REFERENCE_METHOD]
gc_server:
  chemstation:
    pc: 192.0.2.11
    folders:
      comm:    {mount: /mnt/myrig/comm}
      data:    {mount: /mnt/myrig/data,    chemstation: 'C:\cs_data\1\Data\Automation'}
      methods: {mount: /mnt/myrig/methods, chemstation: 'C:\cs_data\1\Methods\Automation'}
    start_timeout_s: 900
    vials: null                      # a gas-sampling valve, no autosampler
tiled: own
devices:
  gc:        devices/gc.yaml
  N2_mfc:    devices/N2_mfc.yaml
  CO2_mfc:   devices/CO2_mfc.yaml
  calib_mfc: devices/calib_mfc.yaml
safe_state:                          # where each gas line goes at the end of a run and on the emergency stop
  N2_mfc: 0
  CO2_mfc: 0
  calib_mfc: 0
checks: []                           # or [molsieve_window], with its block in limits.json
plans: [injections]
strategies: [standard, valves]
```

## Step 3: `devices/`

One YAML file per piece of hardware. Its `type:` names one of the allowed
classes (`GCDetector`, `MassFlowController`); the rest are that class's
settings, hardware only: no Tiled address, no keys, no campaign, no vial.

- **The GC**, `devices/gc.yaml`: the GC server's address, the default
  method, ChemStation's method and data folder names, the longest run, how
  often to poll. With `gc_server: chemstation`, the loader checks it
  against the `gc_server` block
  ([Connect an Agilent GC](agilent-chemstation.md#step-5-the-gc_server-block-in-setupyaml)).
- **Each MFC**: the OPC gateway, the two tags, the limits that mirror the
  gas control software ([Gas devices](gas.md#the-device-file)).

## Step 4: `limits.json`

The GC's method limits: the oven, pressures, flows, split ratio, valve
times, and the numbers of any check the setup names. The GC server checks
every method it writes against this file, and the setup's checks read it
too. Copy it from the example closest to your GC and go through **every
key** with the person who knows the GC:
[Limits and method checks](limits-and-checks.md), every key in
[limits.json](../reference/limits.md).

With `gc_server: external`, your own GC server enforces its own limits;
`limits.json` is then needed only if the setup names a check.

## Step 5: `gc/`

The agent's description of the GC: its channels and detectors, its
columns, the sample path, what each method parameter does on it, the risks,
and what isn't confirmed. Rewrite it for your GC:
[Describe your GC to the agent](gc-skill.md).

## Step 6: Check it, commit it, start it

```bash
cd /srv/gc-agent/settings
uv run --project ~/gc-agent lab-agent-gate setup-docs mygc   # loads the setup; prints what the agent will read
git add setups/mygc
git commit -m "mygc: a new setup"
gc-agent up mygc
gc-agent doctor mygc
```

- `lab-agent-gate setup-docs` loads `setup.yaml` and its files with the
  gateway's loader, and refuses them the same way, without starting
  anything. It doesn't read `lab.yaml` or `models.toml`; `gc-agent up` does.
- `gc-agent up` **refuses settings that aren't committed** and names the
  files; it records the commit each setup started with. `gc-agent up
  --dev mygc` starts the files as they are, marked "dev build", for trying
  things out.
- `gc-agent doctor` prints one green or red line per link: the files load,
  the safe values are inside their limits, the GC server answers, each gas
  device reads, Tiled's keys work. It blocks nothing.

From then on, any change to the setup is: edit, commit, `gc-agent up
<setup>`. `up` is refused while a plan runs. The page can show (and, if
`lab.yaml` allows it, edit) the settings, but it never commits them and
never puts them into effect
([ADR-0024](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md)).

## What the loader refuses

The setup is loaded strictly: a doubt refuses the whole setup, and its runs
with it, rather than starting it with less protection than it seems to
have. The message names the file and the key.

| Refused | Example |
|---|---|
| an unknown key, or a missing one | `interlock: ...` (a typo), or no `checks:` |
| a reserved key | `interlocks:`, refused by name until the code behind it exists |
| a missing file | `devices/gc.yaml` listed but not there; `gc/` without `SKILL.md` |
| a device class not on the list | `type: MyMFC` |
| a device that can be set without a safe value | `N2_mfc` under `devices:` but not under `safe_state:` |
| a safe value outside the device's limits | `N2_mfc: 300` with `limits: [0, 200]` |
| a safe value for the GC | the GC has none |
| a check not on the list, or one that can't run | `checks: [molsieve_window]` without a `molsieve` block in `limits.json` |
| a plan the registry doesn't have | `plans: [sweep]` |
| a name that doesn't match its folder, or a reserved one | `name: lab` |
| a GC device file that disagrees with the `chemstation` block | another `base_url`, or another `data_dir` |
| `schema` other than 3 | an old manifest |

The same loader runs in `gc-agent up`, in `setup-docs`, and in the gateway at
every start. The emergency stop uses a reader of its own that looks only at
the devices and their safe values, and goes on past a device it can't load.

Next: [Describe your GC to the agent](gc-skill.md).
