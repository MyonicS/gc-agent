# setups — what each lab setup is made of

One directory per setup (ADR-0012, ADR-0013), changed only by reviewed
commits:

```
<setup>/
  setup.yaml          manifest: the GC, the devices, their safe values, the checks
                      every GC method must pass, the plans offered, the agent's
                      strategies
  limits.json         the GC server's method limits (GC_LIMITS_FILE), which the
                      setup's checks read too (limits.md)
  devices/<name>.yaml one per piece of hardware, in its package's ophyd format
  gc/                 the agent's gc-instrument skill: plumbing, parts, and
                      what each setting does on this GC
```

Device files hold hardware only: the gateway adds the Tiled access, the
campaign's data folder and the vial when it loads a device. The lab
folder's paths, the keys and the campaign belong to the lab folder (`lab.yaml`,
`secrets/`; `deployment/README.md`) or the gateway, never here.
`lab_agent_gate.manifest.load_setup` refuses a manifest with an unknown key,
a missing file, a device without a safe value, or a safe value outside its
device's limits.

**Limits live in the hardware** (ADR-0013). An MFC's `limits` in its device
file mirror the limit set on the HTE Control PC (myHTE); the device refuses
a setpoint outside them, and the HTE refuses again. Change both together.
`safe_state` is where each device goes at the end of every run that set it
and when the kill switch is engaged.

| Setup | Devices | Instruments |
|---|---|---|
| `bran/` | GC, 4 MFCs | `gc/`: Agilent 7890, V1 pre-column + Plot-Q + molsieve (V3) + RTX-WAX, TCD → FID (no working Polyarc); MFCs N2, CO2, CH4, calibration gas |
| `liquid-gc/` | GC | `gc/`: Agilent 7890A with 7693 autosampler (liquid injection), Rtx-WAX → Polyarc → FID |
| `sim-gc/` | GC (simulated) | `gc/` links to Bran's; `packages/gc-sim`: Plot-Q and the molsieve with the calibration bottle, split ratio 4 only, runs instant (ADR-0015) |

## The GC agent reads `<setup>/gc/`

`<setup>/gc/` is a [pi skill](https://agentskills.io/specification)
(`SKILL.md`), loaded into the setup's agent as `gc-instrument`
(`deployment/prepare_pi.sh`). Nothing else in the setup's directory
reaches the agent as a skill; the agent gets one doc per type of device the
setup has (`lab-agent-gate setup-docs <setup>`).

## Adding a setup

1. **The directory.** `setups/<setup>/` (lowercase letters, digits,
   hyphens; not `all`) with `setup.yaml`; copy `liquid-gc/setup.yaml` (GC
   only) or `bran/setup.yaml` (GC and MFCs) and change it. `operator` is the
   Mattermost user who gets the setup's questions and alerts.
2. **Devices.** One file per piece of hardware under `devices/`, in its
   package's ophyd format, hardware keys only (no Tiled, no
   `experiment_name`, no vial). `gc:` names the GC's device.
3. **Checks and limits.** `limits.json`, the GC server's limits for this GC
   (`limits.md`). `checks:` names the checks every method must pass before it
   is created and run (`molsieve_window` on a GC with Bran's molsieve, which
   reads the file's `molsieve` block), or `checks: []`.
4. **Safe state** (if the setup has MFCs): one value per device but the GC
   under `safe_state:` (0 for an MFC), inside its device file's `limits`;
   `safe_state: {}` for a GC only.
5. **The GC's skill**, `gc/`: below.
6. **Plans and strategies**: the `plans:` list names the plans this setup
   offers (`packages/lab-agent-gate/src/lab_agent_gate/plans/`);
   `strategies:` the campaign strategies the agent may use on it
   (`lab_agent_gate/agent-instructions/skills/strategy-<name>/`; `standard` needs nothing
   special, `valves` a switching valve).
7. Check it loads: `uv run lab-agent-gate setup-docs <setup>`. Then commit
   it in the lab folder, start it (`gc-agent up <setup>`) and check its links
   (`gc-agent doctor <setup>`; `deployment/README.md`).

### The GC's skill

1. Copy `bran/gc/` to `<setup>/gc/`.
2. Keep the frontmatter `name: gc-instrument` (the agent's instructions name
   the skill, not the GC) and rewrite the description's first sentence.
3. Keep the section headings of `SKILL.md`: Channels and detectors, Columns,
   Sample path, Method parameters on this GC, Couplings and risks,
   Unconfirmed. Fill them from the method's ConfigXML (`GCMethod` in
   `packages/gc-automation` reads the programs; the instrument configuration
   lists inlet types and column wiring) and the vendor's valve sheet.
4. What you have not checked on the instrument goes under **Unconfirmed**.
5. Put the port-by-port trace in `references/plumbing.md` and the valve sheet
   in `references/`.

A lesson from a campaign's hints (`/scratch/hints/`) that holds for the
instrument in general belongs here, by a reviewed commit.
