# Connect an Agilent GC through ChemStation

This is the route both GCs in the paper used: the GC PC runs Agilent
ChemStation and a small bridge macro, and GC-agent's GC server for
ChemStation (`gc-automation`) runs on the lab PC and reaches the GC PC's
folders over the network. After this page you have the macro installed, the
folders shared and mounted, the `gc_server` block of your `setup.yaml`
filled in, the read-only checks green, and one run from start to data,
before the agent goes near the instrument.

!!! note "Two words first"
    - **The GC server** is a small web service that drives one GC: it
      starts runs, reports their status, writes new methods within limits,
      and hands back the raw traces. GC-agent only ever talks to a GC
      through it ([the GC server's API](../reference/gc-server-api.md)).
    - **The bridge macro**, `gc_talk.mac`, runs inside ChemStation. It
      watches a command file, runs each command it finds there and writes
      the answer to a reply file. That file exchange is the whole link
      between the GC server and ChemStation.

## How the pieces fit

The GC PC runs only ChemStation and the macro. It shares three folders with
the lab PC over SMB (Windows file sharing): the **command folder** (the
command and reply files), the **data folder** (where ChemStation writes each
run's `.D` folder) and the **methods folder** (the method library the agent
works in). The lab PC mounts them, and the GC server runs as a container of
the setup, `gc-server`, with those mounts bound in
(`packages/gc-automation/compose.yaml`;
[ADR-0011](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0011-gc-server-off-the-gc-pc.md)).

```mermaid
flowchart LR
    subgraph labpc["Lab PC (Linux)"]
        gw["gateway and runner<br/>(the setup's containers)"]
        srv["gc-server container<br/>(gc-automation)"]
        mnt["/mnt/mygc/comm, data, methods<br/>(SMB mounts, fstab)"]
        gw -- "HTTP, http://gc-server:8000" --> srv
        srv -- "files" --> mnt
    end
    subgraph gcpc["GC PC (Windows)"]
        sh["three shared folders"]
        mac["gc_talk.mac<br/>in ChemStation"]
        cs["ChemStation"]
        sh <--> mac --> cs
    end
    mnt <-- "SMB (port 445)" --> sh
    cs <-- "LAN" --> gc["GC"]
```

One command, start to finish:

```mermaid
sequenceDiagram
    participant S as GC server (lab PC)
    participant F as Command folder (GC PC)
    participant M as gc_talk.mac in ChemStation
    participant G as GC
    S->>F: writes "7 LoadMethod ..." to cmd (UTF-8)
    M->>F: reads cmd every 0.5 s, sees a new number
    M->>F: writes "7 ACK" to reply
    M->>M: runs the command
    M->>F: appends the response and "7 DONE" (UTF-16)
    S->>F: reads reply, accepts it only with the number 7
    S->>F: "8 RunMethod ..."
    M->>G: ChemStation starts the method
    G-->>M: signals during the run
    M->>F: ChemStation writes the run's .D folder to the data folder
    S->>F: asks AcqStatus$ until the run is over
    S->>S: waits until the .D files stop changing
    S->>S: parses the .D (ChromStream) into HDF5 for GET /runs/{id}/result
```

The bridge macro is adapted from `hplctalk.mac` in the Cronin Group's
[AnalyticalLabware](https://github.com/croningp/analyticallabware), through
the Hein Group's
[pychemstation](https://gitlab.com/heingroup/device-api/pychemstation),
changed only in names, paths and comments.

!!! warning "The macro is for non-commercial use"
    `gc_talk.mac` is under **CC BY-NC 4.0**, the licence of the macro it is
    adapted from, not under GC-agent's MIT licence: it may be used, shared
    and adapted for non-commercial purposes only, with attribution
    (`THIRD_PARTY_NOTICES.md`). The rest of GC-agent, including the GC
    server's side of the protocol, is MIT. For commercial use, write your
    own macro for the protocol, or use another GC server
    ([Connect another GC](other-gc.md)).

## What is supported

| | Known to work | Not supported |
|---|---|---|
| Software | **Agilent OpenLab CDS ChemStation Edition**, the edition with macros and the Command Processor. The paper's GCs ran C.01.10 (the on-line GC) and LTS 01.11 (the liquid-injection GC). | OpenLab CDS 2.x (no macros), and any other vendor's software: [Connect another GC](other-gc.md) |
| GC | Agilent 7890 and 7890A, one with a gas-sampling valve, one with a 7693 autosampler | |
| Method format to **run** | `.M` method folders: a run loads `<name>.M` | `.amx` can't be run through the macro |
| Method format to **edit** | `.M` (both GCs in production) and `.amx` (OpenLab packages; the editor handles them, one edited package was accepted by OpenLab) | |
| Carrier gas | any for runs; for the split ratio check on a pressure-controlled column, **H₂ only** (see the table of [parameter groups](#step-9-method-editing-one-parameter-group-at-a-time)) | |

Help, About must say "ChemStation Edition". The version number shown next to
the framework is not the ChemStation revision, so don't read "2.x" there as
OpenLab CDS 2.x.

## Step 1: Look at ChemStation

On the GC PC, in ChemStation's Run Control window, the **command line** at
the bottom is ChemStation's Command Processor. Type these and write down each
answer:

```text
Print _AutoPath$        ! the folder ChemStation loads macros from
Print _MethPath$        ! the method folder
Print _DATAPATHS$       ! the configured data folders
Print AcqStatus$        ! the status while idle (PRERUN on both of the paper's GCs)
```

Decide the three folders now:

| Folder | Example (ChemStation's name) | What it holds | The GC server |
|---|---|---|---|
| Command folder | `C:\cs_data\GC_bluesky` | the files `cmd` and `reply` | reads and writes |
| Data folder | `C:\cs_data\1\Data\Automation` | one subfolder per campaign, one `.D` per injection | creates folders, reads |
| Methods folder | `C:\cs_data\1\Methods\Automation` | the starting methods and every method the agent creates | creates methods, reads |

A subfolder of ChemStation's own method and data folders, used only for
automation, keeps the agent's library small: the agent sees only the
methods folder you name here.

## Step 2: Install the bridge macro

The macro and its loader are in the repository, `packages/gc-automation/macros/`.

1. Copy `gc_talk.mac` and `user.mac` into the `_AutoPath$` folder. It is
   under Program Files and needs administrator rights. **If a `user.mac` is
   already there, don't replace it:** add our two lines to its end.
2. Make the command folder, e.g. `C:\cs_data\GC_bluesky`. It must exist
   and be writable; not under Program Files.
3. Set that folder in `gc_talk.mac`, in the `GCTalk_Loop` macro. Keep the
   file names `cmd` and `reply`; the GC server expects them:

    ```text
    Name GCTalk_Loop
        MonitorFile "C:\cs_data\GC_bluesky\cmd", "C:\cs_data\GC_bluesky\reply"
    EndMacro
    ```

4. Start it: restart ChemStation (`user.mac` loads the macro and starts the
   loop), or type on the command line:

    ```text
    macro "gc_talk.mac"
    GCTalk_Run
    ```

    `GCTalk_Stop` stops it. The loop runs in a Command Processor thread of
    its own, so ChemStation's window stays usable.

5. **The data folder:** add it to ChemStation's data folders in its
   Preferences, with unique folder creation on, and restart ChemStation.
   Until then a run into that folder fails.

!!! warning "Auto-start doesn't always fire"
    ChemStation sometimes doesn't run `user.mac` at start. After every
    restart of ChemStation, check that the loop runs (the macro prints
    `Executing: <command>` for each command it gets; `gc-agent doctor`
    shows it as the GC's status) and type the two lines above if not.

## Step 3: Share the three folders

Make **one local Windows account** on the GC PC for the shares, with rights
on those three folders only, and share each folder to it with read and
write rights. Below it is called `gcshare`; any name works.

**The account's password must never expire.** Windows' default is 42 days;
when it runs out, all three shares stop at once and every run fails. This
happened on one of the paper's GCs, 42 days after the account was made. In a
command prompt run as administrator (`*` asks for the password without
showing it):

```bat
net user gcshare * /add
wmic useraccount where name="gcshare" set PasswordExpires=false
```

Or in Computer Management, Local Users and Groups, the account's
Properties: "Password never expires" ticked, "User must change password at
next logon" not ticked. Use this route where `wmic` is not available.

**Limit who can reach the shares.** A firewall rule on the GC PC that admits
SMB (port 445) from the lab PC only keeps the rest of the network out. The
agent itself can never reach the GC PC: its sandbox has no route there, and
the sandbox checks prove it for the GC PC's port 445
([ADR-0011](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0011-gc-server-off-the-gc-pc.md)).

## Step 4: Mount the folders on the lab PC

The mounts are set up by hand on the lab PC, one line per share in
`/etc/fstab`. GC-agent never mounts anything itself: every GC PC is a little
different, and the mounts stay visible on the host, so you can back up the
method library from there (for example `rsync -a /mnt/mygc/methods/
<backup>/`).

```bash
sudo apt install cifs-utils                 # the SMB client (Debian, Ubuntu)
sudo mkdir -p /mnt/mygc/comm /mnt/mygc/data /mnt/mygc/methods
sudo nano /etc/mygc.cred                    # the share account, below
sudo chmod 600 /etc/mygc.cred               # root's only
```

The credentials file:

```text
username=gcshare
password=<the share account's password>
```

The three lines in `/etc/fstab` (the GC PC at 192.0.2.11, shares named
`gc_comm`, `gc_data`, `gc_methods`):

```text
//192.0.2.11/gc_comm     /mnt/mygc/comm     cifs  credentials=/etc/mygc.cred,vers=3.1.1,cache=none,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount  0 0
//192.0.2.11/gc_data     /mnt/mygc/data     cifs  credentials=/etc/mygc.cred,vers=3.1.1,cache=none,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount  0 0
//192.0.2.11/gc_methods  /mnt/mygc/methods  cifs  credentials=/etc/mygc.cred,vers=3.1.1,cache=none,uid=1000,gid=1000,_netdev,nofail,x-systemd.automount  0 0
```

Then:

```bash
sudo systemctl daemon-reload
ls /mnt/mygc/comm /mnt/mygc/data /mnt/mygc/methods    # the first look mounts each share
findmnt -t cifs                                        # three lines
```

| Option | Why |
|---|---|
| `credentials=` | the account and password, in a file only root can read, never in `fstab` |
| `vers=3.1.1` | the SMB version for Windows 10 and later; **`vers=2.1` for Windows 7** |
| `cache=none` | no caching on the lab PC: the server reads the reply file and the run's data as the GC PC wrote them, not an older copy |
| `uid=1000,gid=1000` | who owns the files on the lab PC. The GC server's container runs as user 1000 (`compose.yaml`), so the mounts must belong to 1000; on the paper's lab PC that is the operator's account |
| `_netdev` | a network file system: mounted only once the network is up |
| `nofail` | the lab PC still boots when the GC PC is off. The price: a share that didn't mount is an **empty local folder**, which is why the GC server checks (below) |
| `x-systemd.automount` | the share is mounted when a folder is first opened, and again after the GC PC comes back |

**Why the server refuses to start without the mounts.** If a share didn't
mount, the folder is an empty folder on the lab PC's disk. A server writing
its commands there would wait for a macro that never sees them, and every
run would fail only after its start timeout. So the `gc-server` container
starts with `GC_REQUIRE_CIFS=1`: it first opens each folder (which mounts it
under automount), then refuses to start unless each one is an SMB mount
(`gc_automation/serve.py`, `mounts.py`), and prints the folder that isn't.
Its restart rule tries again, so once you mount the share, the server
starts.

**Why `rslave`.** Docker binds each folder into the container. With
automount, the real share appears on the host only when the folder is first
opened, after the container may have started. With Docker's default
(`rprivate`) the container would keep seeing the empty placeholder; with
`propagation: rslave` (in `compose.yaml`) mounts made on the host later show
up inside the container too.

## Step 5: The `gc_server` block in `setup.yaml`

The setup names its GC server in `setup.yaml`. For ChemStation it is a block
that says where the lab PC mounts each folder and what ChemStation calls the
data and methods folders. `gc-agent up` derives the server's settings from it
(the path map, the method folder, the start timeout, the vials) and adds the
`gc-server` container to the setup. The whole file:
[Write the setup folder](setup-folder.md); every key:
[setup.yaml reference](../reference/setup-yaml.md).

```yaml
gc_server:
  chemstation:
    pc: 192.0.2.11                    # the GC PC: an address or a host name
    folders:
      comm:    {mount: /mnt/mygc/comm}            # where the lab PC mounts the command folder
      data:    {mount: /mnt/mygc/data,    chemstation: 'C:\cs_data\1\Data\Automation'}
      methods: {mount: /mnt/mygc/methods, chemstation: 'C:\cs_data\1\Methods\Automation'}
    start_timeout_s: 900              # seconds for a run to reach RUN (below)
    vials: null                       # a GC with an autosampler: "101-116"
```

- `pc` is not used to mount anything (`fstab` does that). It tells the
  sandbox checks which address the agent must not reach.
- `comm` has no `chemstation:` name: ChemStation finds that folder through
  the path in `gc_talk.mac`, and only the server touches it.
- `chemstation:` names are Windows folders (`C:\...`): letters, digits,
  `_`, `.`, `-` and spaces. Single quotes keep YAML from reading the
  backslashes.
- The three mounts must be three different folders, none inside another.

The GC's device file, `devices/gc.yaml`, must agree with the block; the
loader refuses the setup otherwise:

```yaml
type: GCDetector
name: gc
base_url: http://gc-server:8000                 # always this: the server in the setup's project
method: MY_TEMPLATE                             # a method that exists in the methods folder
method_dir: C:\cs_data\1\Methods\Automation    # the same as folders.methods.chemstation
data_dir: C:\cs_data\1\Data\Automation         # the same as folders.data.chemstation
instrument: Agilent 7890A GC
timeout_s: 1800.0           # the longest one run may take, washes included
poll_period: 5.0            # seconds between status polls
minutes_per_chunk: 1.0
layout: per_injection       # the method changes from one injection to the next
```

ChemStation's folder names travel unchanged in the requests and the records;
only the server's own file access is mapped onto the mounts. A data folder
outside the mapped ones is refused (422).

!!! danger "One GC server per GC, ever"
    Never run a second GC server for the same GC (an older install on the
    GC PC, a test server on a laptop). Both would drive one ChemStation, and
    each one's "one run at a time" covers only its own runs.

Commit the setup in the lab folder's settings, then start it:

```bash
git -C /srv/gc-agent/settings add setups/mygc
git -C /srv/gc-agent/settings commit -m "mygc: the GC through ChemStation"
gc-agent up mygc
gc-agent doctor mygc
```

## Step 6: The read-only checks

`gc-agent doctor <setup>` prints one green or red line per link. For a
ChemStation setup, look for these:

| Line | Means |
|---|---|
| the GC PC's share at `/mnt/mygc/...` is mounted | one per folder |
| GC server at `http://gc-server:8000` answers; its method list has N methods | the server runs and its limits file loads |
| the GC answers through it: `PRERUN` | the macro answered, and the GC is idle |

The GC server has no port on the lab PC: it is reachable only from inside the
setup's containers. To ask it directly, run a short Python line in the
gateway's container. This shell function does it for any read-only route:

```bash
S=mygc
gc_get() {
  gc-agent compose "$S" exec -T gateway python -c \
    "import sys, urllib.request; print(urllib.request.urlopen('http://gc-server:8000' + sys.argv[1], timeout=70).read().decode())" "$1"
}
gc_get /health        # {"ok": true, "busy": false, "status": "PRERUN", "als_vials": null}
gc_get /dirs          # ChemStation's method, sequence and data folders
gc_get /methods       # the methods in your methods folder
gc_get /limits        # the limits it enforces: your setup's limits.json
gc_get /methods/MY_TEMPLATE/parameters    # one method as the server reads it
```

`/health` asks ChemStation for its status through the command folder, so
it can take up to about a minute when the macro doesn't answer. A status of
`NORESPONSE` or `MALFORMED` is the server's own word, not the GC's: see
[Troubleshooting](#troubleshooting).

## Step 7: Statuses during a run

ChemStation reports its state in `AcqStatus$`. The server sorts each value
into one of three groups (`gc_automation/status.py`):

| Group | Values | Meaning for the server |
|---|---|---|
| Running | `RUN`, `NOTREADY`, `PREPARING`, `INJECTING`, `POSTRUN`, `RAWDATA`, `INITIALIZING`, `NOMODULE` | busy |
| Available | `PRERUN`, `STANDBY`, `OFFLINE` | idle, ready |
| Error | `ERROR`, `BREAK`, `POWEROFF`, plus the server's own `NORESPONSE` and `MALFORMED` | no run can start, or no usable answer |

**A run counts as started only at `RUN`.** Everything before it must fit in
`start_timeout_s`: `NOTREADY` while the oven cools from the previous run,
`PRERUN` while an autosampler washes. If `RUN` doesn't come in time, the
server sends `StopMethod` and reports an error, so no run goes on unwatched.

**A run is done** when two status reads 10 s apart are no longer `RUN` (an
error status never counts) and the `.D` folder's files have stayed unchanged
for 5 s with no empty signal file. After that the server stays busy
(`/health` says `"status": "finishing"`) until the GC is ready again (the
oven cooling, a gas-sampling valve finishing its cycle), confirmed by three
idle reads 10 s apart. The next run waits for that, so ChemStation never
gets a run it isn't ready for. These timings are the server's defaults;
`setup.yaml` doesn't change them.

**On a new GC, watch one run from a settled GC and one started while the
oven still cools**, and write down the statuses throughout. What the paper's
liquid-injection GC showed for one run: `NOTREADY`, `PRERUN` during the
washes (about 1.5 min), `RUN` (8 min), `NOTREADY` while the oven cooled
(about 3 min), then `PRERUN`. No `POSTRUN`. Over SMB the signal file stayed
empty during `RUN`, and every file of the `.D` was complete within 2 s of
its end.

If your GC shows a status the server doesn't know, `/health` says
`MALFORMED`. Add the string to the right group in
`packages/gc-automation/src/gc_automation/status.py` (with a test) and build
again.

## Step 8: Start timeout and the autosampler

| Key in the `chemstation` block | Sets | How to choose it |
|---|---|---|
| `start_timeout_s` | `GC_START_TIMEOUT` | the longest time from the run command to `RUN`: oven cool-down plus autosampler washes, with a margin. Both of the paper's GCs use 900 s. |
| `vials` | `GC_ALS_VIALS` | `null` without an autosampler. With one: the sample positions a run may name, as ChemStation numbers them, e.g. `"101-116"` or `"101,103"` |

With an autosampler:

- ChemStation numbers turret position *n* as `100 + n`. The server sets the
  vial with `_ALSBOTTLE1` after loading the method and reads it back before
  it starts the run.
- List **sample positions only**, never the wash or waste positions.
- Every run on such a GC must name a vial; on a GC without `vials`, a run
  that names one is refused (422). The vial is chosen per injection in the
  plan, not in the method.
- `timeout_s` in `devices/gc.yaml` must cover the run plus the washes.

## Step 9: Method editing, one parameter group at a time

The agent makes new methods from your starting methods (templates) through
the server's `POST /methods`: create-only, never changing a template, every
value checked against the setup's `limits.json` as written
([Limits and method checks](limits-and-checks.md)). The editor changes only
the bytes of the setting it edits and leaves the rest of the method as the
template has it.

For **each parameter group the agent will edit on your GC**, do these four
checks once, with someone who knows the GC:

1. **Round trip.** Create a method with one change (`POST /methods`), check
   that only that value changed in the method file, and that the method
   loads in ChemStation and shows the value.
2. **Compare with ChemStation** where the group is new to you: make the same
   change in ChemStation's method editor, save under another name, and
   compare the two method files. Values the GC recalculates on load (an
   inlet's total flow, the displayed flow beside a pressure) may differ;
   anything else is a bug in the editor.
3. **Run one** on the instrument, under inert conditions.
4. **Write down** what you found, in the GC's description for the agent
   ([Describe your GC to the agent](gc-skill.md)).

| Group | Request key | The editor refuses | What to check on the instrument |
|---|---|---|---|
| Oven | `oven` | a ramp going down; anything outside the limits; the template's oven is checked too, edited or not | the new program in ChemStation, and the run length |
| Column flow | `column_flows` | a column not in a flow mode; ramps on a constant-flow column; a program that is switched off | the GUI's flow and pressure readouts |
| Inlet pressure | `inlet_pressures` (bar) | a pressure the GC derives from a flow-controlled column; a program that is switched off | the GUI's readouts; with a pressure ramp, that the run starts at the initial pressure |
| Split ratio | `inlet_split_ratios` | an inlet not in split mode; an inlet without `inlet_total_flow_max`; a total flow outside the limits; on a pressure-controlled column, a carrier other than H₂ | read the column flow and total flow ChemStation shows for one pressure and split and compare them with the server's numbers; try one above the inlet's maximum and write down what the GC does |
| Inlet temperature | `inlet_temperatures` | a value outside the range | the inlet reaches it before the run |
| AUX pressure | `aux_pressures` (bar) | an AUX channel without a range in the limits | the AUX readout |
| Valve events | `valve_events` (the whole table) | a valve the template doesn't switch; a time outside the limits or after the run ends | the valve switches at the new time; once with a state the template does not have |
| Gas-sampling valve | `gas_sampling_valve` (`load_time`, `inject_time`) | a method whose injection source is not the valve | the valve's LOAD and INJECT times |
| Injection volume | `injection_volume` (µL) | no `injection_volume_range` in the limits; an injection source that isn't the autosampler | the volume ChemStation shows; peak areas scale |

Carrier settings stay within the template's control mode: the editor never
switches a column between flow and pressure control
([ADR-0005](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0005-gc-carrier-template-family.md)). For a
ramped flow, give the agent a template that already has one. Pressures are
in bar everywhere above the method file
([ADR-0010](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0010-pressure-in-bar-above-the-method-xml.md)).
The formats themselves are described in
`packages/gc-automation/method_formats.md`.

!!! note "Helium or nitrogen carrier and the split ratio"
    Any carrier gas works for running methods. For editing them there is one
    exception: the split ratio, the pressure and the oven program of a method
    with a split inlet whose column is **pressure-controlled** (the oven and
    the pressure only if that inlet has an `inlet_total_flow_max`). There, the server must know the
    column flow the GC will compute, to check the total flow the inlet will
    be asked for, and it computes that flow from the carrier's viscosity.
    Only hydrogen's is in the code, because only hydrogen's was checked
    against flows the GC computed itself (within 2 %); any other gas is
    refused rather than estimated. On a **flow-controlled** column (constant
    or ramped flow) the server reads the column flow from the method, so the
    carrier doesn't matter.

    To add helium: put its viscosity at 25 °C and its temperature exponent
    into `VISCOSITY` in `packages/gc-automation/src/gc_automation/methods/flows.py`
    (helium is about 1.99e-5 Pa s at 25 °C), then check it the same way: a
    method of your GC with a pressure-controlled column, where ChemStation
    shows the column flow at a few pressures and oven temperatures, and
    `test_column_flow_matches_the_gc` within 2 %.

## Step 10: The first run, start to data

With someone at the instrument, start one run of a template directly on the
GC server. It bypasses GC-agent's plans and checks, so choose a starting
method you trust.

```bash
gc-agent compose mygc exec -T gateway python -c "
import json, urllib.request
body = {'method': 'MY_TEMPLATE',
        'method_dir': r'C:\cs_data\1\Methods\Automation',
        'data_dir': r'C:\cs_data\1\Data\Automation',
        'experiment_name': 'bringup', 'label': 'first', 'timeout_s': 3600}
# on a GC with an autosampler, name a sample position too: body['vial'] = 101
req = urllib.request.Request('http://gc-server:8000/run', data=json.dumps(body).encode(),
                             headers={'Content-Type': 'application/json'})
print(urllib.request.urlopen(req).read().decode())"
```

It answers at once with a `run_id` (`first-<date>-<time>`). Then follow it
with the `gc_get` function from step 6:

```bash
gc_get /runs/<run_id>        # phase: starting, then running, then done
gc_get /health               # busy, then "finishing", then idle again
ls /mnt/mygc/data/bringup/   # the run's .D folder, named after the run_id
```

`method_dir` matters: without it, ChemStation looks for the method in its own
default method folder, not in your automation folder.

Once the phase is `done`, `GET /runs/<run_id>/result` returns the raw traces
as an HDF5 file (ChromStream's layout). It must parse and hold every detector
channel over the whole run. The first injection through GC-agent itself (a
plan through the gateway, with the traces in Tiled) comes next, in
[First checks](first-checks.md).

On the GC PC, `packages/gc-automation/scripts/smoke_test.py` runs the same
cycle through the macro directly, without the server, if you need to tell a
macro problem from a server problem.

## The GC PC's clock

The injection time recorded with each chromatogram comes from the `.D`
files the GC PC writes, so from the GC PC's clock. On the paper's two GCs the
clocks were several minutes off the lab PC's, one ahead, one behind. Let the
GC PC set its clock from the same time server as the lab PC (Windows' time
service), and check it once in a while. GC-agent doesn't check it.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `doctor`: "the GC PC's share at `/mnt/...` is not mounted"; the `gc-server` container restarts with "not started: ... not mounted from the GC PC (SMB)" | The share didn't mount. Check the `fstab` line, the GC PC is on, then `sudo mount /mnt/mygc/<folder>`. The server starts by itself once all three are mounted. |
| `ls /mnt/mygc/methods` says `Key has expired`, for all three shares; the server answers 503 "a GC PC folder can't be read or written" | **The share account's password expired** on the GC PC. On the GC PC: `net user gcshare *`, then the `wmic` line above so it never expires again. On the lab PC: the new password in `/etc/mygc.cred`; `sudo umount /mnt/mygc/comm /mnt/mygc/data /mnt/mygc/methods`; `ls /mnt/mygc/methods`; `gc-agent doctor mygc`. If the server still doesn't see them, `gc-agent compose mygc restart gc-server`. |
| `doctor`: "the GC doesn't answer through its server"; `/health` status `NORESPONSE` | The macro didn't answer. Is ChemStation open, with the loop running (`GCTalk_Run`)? Look in the command folder: the macro rewrites `reply` for each command. If `cmd` changes and `reply` doesn't, and the old reply mentions `Error # 41064`, the macro can't write the file: `GCTalk_Stop`, rename `reply` away, `GCTalk_Run` (the macro makes a new one). |
| The macro stopped by itself, for example overnight | Seen once on the paper's on-line GC, cause not found. `doctor` shows it as above; restart the loop by hand. Nothing alerts you between campaigns yet. |
| `/health` status `MALFORMED` | ChemStation reported a status the server doesn't know: add it to `status.py`, in the right group. |
| `doctor`: "the GC reports `POWEROFF`" (or `ERROR`, `BREAK`) | The GC is off, or not connected in ChemStation's online session. |
| A run errors with "run did not start acquiring within ... s; sent StopMethod" | `start_timeout_s` is too short for the oven's cool-down or the autosampler's washes, or the GC wasn't ready. |
| A run stays `running` and never becomes `done` | The GC's "acquiring" status is in the wrong group in `status.py`, or a signal file stays empty. |
| A run fails at once when it writes into the data folder | The data folder isn't in ChemStation's Preferences (with unique folder creation), or ChemStation wasn't restarted after adding it. |
| "LoadMethod did not switch to ..." | The method isn't in the folder the request names, or `method_dir` was left out and ChemStation looked in its default folder. |
| `up` refuses: "base_url must be http://gc-server:8000" or "data_dir ... is not the folder gc_server.chemstation names" | `devices/gc.yaml` disagrees with the `gc_server` block: make them match. |
| 422 "... is in none of the folders in GC_PATH_MAP" | A request named a data or method folder that isn't the block's `chemstation:` name. |
| 409 "a run is already in progress" | One run at a time; or the GC is still `finishing` after the last run. |
| 422 about a vial | A vial outside `vials`, a vial on a GC without an autosampler, or no vial on a GC with one. |
| The macro doesn't start with ChemStation | `user.mac` wasn't run: type `macro "gc_talk.mac"` and `GCTalk_Run`. |

More on running the setup day to day: [Day to day](operating.md). The HTTP
routes and their answers: [the GC server's API](../reference/gc-server-api.md).
