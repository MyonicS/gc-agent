# Bringing up a new GC

A checklist for connecting another Agilent GC with ChemStation, as was done
for Bran (7890, gas-sampling valve) and the liquid GC (7890A, 7693
autosampler). Do the steps in order; write down every value you read or
type. Confirmed facts about our two GCs are in [`AGENTS.md`](AGENTS.md).

## 1. Confirm the software

The bridge needs **ChemStation Edition** (macros and the Command Processor),
not OpenLab CDS 2.x. Help → About must say "ChemStation Edition". Then, on
the Command Processor line at the bottom of the Run Control window:

```
Print _AutoPath$        ! where macro files must live
Print _MethPath$        ! the method folder
Print _DATAPATHS$       ! the configured data folders
Print AcqStatus$        ! the idle status (Bran and the liquid GC: PRERUN)
```

## 2. Install the bridge macro

1. Copy `macros/gc_talk.mac` and `macros/user.mac` into the `_AutoPath$`
   folder (it needs admin rights). If a `user.mac` is already there, append
   our lines to it instead of replacing it.
2. Make a command folder, e.g. `C:\GC_bluesky`, and set it in
   `gc_talk.mac`'s `GCTalk_Loop` (`MonitorFile "<folder>\cmd",
   "<folder>\reply"`).
3. Restart ChemStation (`user.mac` starts the loop), or type `macro
   "gc_talk.mac"` and `GCTalk_Run`. `GCTalk_Stop` stops it.
4. Data folder: add the folder the server will write to in ChemStation's
   Preferences, with unique folder creation on, and restart ChemStation
   (until then `RunMethod` into it fails).

## 3. Decide where the server runs

- **On the lab host (preferred, ADR-0011).** Share the GC PC's command,
  data and method folders over SMB to one account and mount them on the
  host (fstab; GC-agent's `deployment/README.md`, "Our ChemStation server:
  the GC PC's shares"). In GC-agent the server is then a service of the
  setup's project: `gc_server: chemstation:` in `setup.yaml` names the
  mounts and ChemStation's names for them, and `gc-agent up` derives
  `GC_PATH_MAP` and the rest; the server refuses to start without the
  mounts.

The server's settings: [`SERVER.md`](SERVER.md), "Settings".

## 4. Read-only checks

```bash
curl http://127.0.0.1:<port>/health     # {"ok": true, "busy": false, "status": "PRERUN", ...}
curl http://127.0.0.1:<port>/dirs
curl http://127.0.0.1:<port>/methods
```

In GC-agent the server has no port on the host: `gc-agent doctor <setup>`
asks `/health` and `/methods` from the setup's gateway container, and the
same requests go through it: `gc-agent compose <setup> exec gateway python -c
"import urllib.request; print(urllib.request.urlopen('http://gc-server:8000/dirs').read().decode())"`.

`status` `MALFORMED` means an `AcqStatus$` string the server does not know:
add it to `src/gc_automation/status.py` in the right category.

`status` `NORESPONSE` means the macro didn't answer the server's counter
reset: the server then trusts no reply until it does. Look at the command
folder on the GC PC: the macro prints `Executing: <command>` for each command
it runs and rewrites `reply` at once. If `cmd` changes and `reply` doesn't,
the macro can't write `reply` (seen on the liquid GC, 2026-11-18, as
`... caused Error # 41064` in the old reply): `GCTalk_Stop`, rename `reply`
away, `GCTalk_Run`; the macro makes a new one at its start.

## 5. Statuses during a run

Start one run from a settled GC and one while the oven cools from the
previous run, and write down `AcqStatus$` throughout. A run counts as
started only at `RUN`; everything before it (`NOTREADY` while the oven
cools, `PRERUN` during autosampler washes) must fit in `GC_START_TIMEOUT`.
On the liquid GC that is 900 s.

On the liquid GC (2026-11-23, `AG_B2D_C90`, the statuses read from the
bridge's files and the `.D` listed every 5 s during one run): `NOTREADY`,
`PRERUN` for the washes (about 1.5 min), `RUN` (8 min), then `NOTREADY`
while the oven cools (3 min 19 s), then `PRERUN`. No `POSTRUN`. Over SMB the `.ch` stays at 0 bytes during
`RUN` and every file of the `.D` is complete within 2 s of its end. The
server's `done` needs a status other than `RUN` after the run, and its data
files unchanged (`SERVER.md`); check both on a new GC.

## 6. The limits file

Copy the packaged `src/gc_automation/methods/limits.json` to
`limits/<gc>.json` and go through every key with the operator: which are
safety limits for this instrument (oven maximum of the weakest column in the
oven, pressures, valve times) and which only keep to tested ground. Write
the reasons into its `_comment`. Point `GC_LIMITS_FILE` at it. The server
reads it again at every method creation.

## 7. Method editing, per parameter group

For each parameter group the agent will edit (oven,
pressure or flow, split ratio, inlet temperature, valve events, the
gas-sampling valve, AUX pressures):

1. **Round trip.** Create a method with one change (`POST /methods`), and
   check that only that attribute changed in the method file, and that the
   method loads in ChemStation and shows the value.
2. **GUI diff** where a group is new: make the same change in the
   ChemStation GUI, save under another name, and diff the two files. Derived
   values the GC recalculates on load (e.g. the inlet's total flow) may
   differ; anything else is a bug in the editor.
3. **Run one** on the instrument, under inert conditions. For valve events,
   check that the valve switches at the new time, and once with a state the
   template does not have.
4. **Split ratio:** read the column flow and total flow the GUI shows for a
   pressure and split, and compare with the server's model; try one above the
   inlet's maximum total flow and write down what the GC does.

## 8. Autosampler (if any)

- After `LoadMethod`, `_ALSBOTTLE1 = <n>` on the command line chooses the
  vial; ChemStation numbers turret position n as `100 + n`.
- Set `GC_ALS_VIALS` to the sample positions only, never wash or waste
  positions.
- `timeout_s` of a run must cover the run plus the washes.

## 9. First run end to end

```bash
curl -X POST http://127.0.0.1:<port>/run -H 'Content-Type: application/json' \
  -d '{"method": "<template>", "data_dir": "<ChemStation data folder>", "experiment_name": "bringup", "label": "first", "timeout_s": 3600}'
curl http://127.0.0.1:<port>/runs/<run_id>            # starting -> running -> done
curl -o first.h5 http://127.0.0.1:<port>/runs/<run_id>/result
```

The HDF5 must parse with ChromStream and hold every detector channel over
the whole run. On the GC PC, `scripts/smoke_test.py` does the same through
the bridge directly, without the server.

## 10. The setup

Make `setups/<setup>/` (`setups/README.md`): the manifest, the GC's device
file (`base_url`, `method_dir`, `data_dir`, `layout: per_injection`), and the
`gc/` skill for the agent: the plumbing, columns and detectors, what each
method parameter does on this GC, and an "Unconfirmed" list. Then one
injection through the device file and the RunEngine into Tiled, and one
`injections` run through the gateway, before the agent runs on it.
