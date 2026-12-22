# Limits and method checks

The agent writes its own GC methods and chooses its own gas flows, so what it
may never do has to be enforced outside it, by code that refuses. This page
explains the layers that refuse, how to choose the numbers for your GC and
who signs them, the molsieve window rule as the worked example of a check
that only one instrument needs, and how a new check is added. Every key of
the limits file is listed in [limits.json](../reference/limits.md).

!!! note "The principle"
    Limits are numbers a person sets and signs; the agent can read them,
    never change them. Code that enforces them **refuses by default**: a file
    that doesn't load, a value that can't be read, or a check that can't run
    is a refusal, never a pass. Nothing on the safety path has a fallback
    that proceeds. Questions to the operator, budgets and the agent's own
    instructions are not safety controls
    ([The safety model](../concepts/safety.md)).

## The layers

| Layer | Where it lives | What it refuses | When |
|---|---|---|---|
| **Device limits** | each gas device's file (`limits:`), mirroring the gas control software | a flow outside the device's range, first in ophyd, then in the vendor software | before a run moves anything, and on every write |
| **The GC server's limits** | the setup's `limits.json` | a new method with any value outside its bounds | every method the server writes |
| **The setup's checks** | `checks:` in `setup.yaml`; the code ships with GC-agent; the numbers are in `limits.json` | a method that breaks an instrument-specific rule (today: `molsieve_window`) | before a method is created, before a run starts, before each injection |
| **The plan's own rules** | the plan's code (`lab_agent_gate/plans/`) | a config that doesn't fit: an unknown key, too many injections, a device the setup lacks, a vial the GC doesn't offer | before the run starts |
| **The emergency stop** | a file per setup, set from the page or the lab PC | every new run; a running one is aborted and its gas set safe | at any time |

How they sit on the agent's two paths to the instrument:

```mermaid
flowchart TD
    MC["The agent: method create"] --> K1{"the setup's checks,<br/>on the method as it will be"}
    K1 -- "fails" --> X1["rejected, never sent"]
    K1 -- "passes" --> L{"GC server: limits.json,<br/>on the values written"}
    L -- "fails" --> X2["422 with the violations,<br/>nothing written"]
    L -- "passes" --> M["a new method, AG_..."]
    PR["The agent: run a plan"] --> K2{"the plan's config, the methods exist,<br/>the vials, every flow in its device's limits,<br/>the setup's checks on every method named"}
    K2 -- "fails" --> X3["refused, nothing moved"]
    K2 -- "passes" --> RUN["the run"]
    RUN --> K3{"before each injection: a stop asked for,<br/>the emergency stop,<br/>the setup's checks on the method now"}
    K3 -- "fails" --> X4["run aborted,<br/>gas back to safe values"]
    K3 -- "passes" --> HW["devices set: ophyd limits,<br/>then the vendor software"]
```

### Device limits

Covered in [Gas devices](gas.md#limits-live-in-the-hardware): the limits are
set in the gas control software and mirrored in the device file; the device
refuses first, the software refuses again. There is no total-flow limit in
software.

### The GC server's limits

The GC server checks **every method it writes** (`POST /methods`) against
the setup's `limits.json`, on the value actually written to the method file:

- A violation answers **422** with the list of every bound broken, and
  nothing is written. The agent sees that list.
- The file is **read again for every method** (and every `GET /limits`).
  A file that doesn't load refuses every method (**503**); the server never
  falls back to limits it read before. A file that doesn't load when the
  server starts stops the start.
- **A missing or unknown key refuses the file**, so a typo can't silently
  loosen a bound. Keys that start with `_` are comments; write the reasons
  in `_comment`.
- The **template's own oven program is checked too**, edited or not: a
  template outside the oven limits can't be the start of any new method.
- Oven ramps never go down: a rule in the code, not a key.
- Methods are **create-only**: a template is never changed, an existing
  name is refused, and every method the agent creates is named `AG_...`.

The server reads the copy of the settings **in effect**: an edit to
`limits.json` counts from the next `gc-agent up <setup>`, after you commit
it ([Write the setup folder](setup-folder.md#step-6-check-it-commit-it-start-it)).
The agent reads the limits in effect with `lab-agent-gate method limits`.

!!! warning "What the limits don't cover: methods already in the library"
    The server checks the methods it writes. A run names a method by name,
    and the server runs whatever is in the methods folder under that name,
    unchecked. So keep only methods you trust in the folder you give the
    agent. A fresh start before a blind campaign moves every method but the
    setup's `gc.templates` into an archive subfolder the agent doesn't see.
    The setup's checks (below) do run on library methods.

With your own GC server (`gc_server: external`), these limits are your
server's business ([Connect another GC](other-gc.md)); GC-agent's own layers
still apply.

### The setup's checks

A setup can switch on checks that GC-agent runs on **every method**, by name,
from a short list that ships with GC-agent: `checks: [molsieve_window]` in
`setup.yaml`. Each check reads its numbers from the setup's `limits.json`,
again at every check. A check runs three times:

1. **before a method is created**, on the method as it will be (the
   requested changes laid over the template): a method that fails is
   `rejected` and never reaches the GC server;
2. **before a run starts**, on every method the plan names, library methods
   included: the run is refused and nothing moves;
3. **before each injection**, on the method as the GC server reports it
   then: the run is closed as aborted and its gas goes back to its safe
   values.

A check that can't run refuses: no `limits.json`, not what the check needs
in it, or a method read-back without a value it reads. The setup's loader
already refuses a setup that names a check its `limits.json` can't feed.

### The plan's own rules

A plan's config is checked against its schema before anything happens:
unknown keys are refused, the `injections` plan takes 1 to 500 entries, a
method name must be a plain name, a vial must be one the GC server offers,
and every flow must be one its device accepts. The run checks all of this,
and the setup's checks on every method, **before anything moves**; a refusal
there has sent nothing to the hardware ([Plans](../reference/plans.md)).

## Choosing the numbers

**Start narrow, widen on purpose.** Copy `limits.json` from the example
closest to your GC (`setups/liquid-gc/` for an autosampler GC,
`setups/bran/` for one with valves), or the packaged default
(`packages/gc-automation/src/gc_automation/methods/limits.json`), which is
pinned to the values of the methods it was validated on, so that nothing can
move outside proven ground. Then go through **every key** with the person
who knows the GC: is it a safety limit for this instrument, and what is the
reason? Write the reason into `_comment`.

| Keys | Bound | How to choose |
|---|---|---|
| `oven_temp_min`, `oven_temp_max` | every oven temperature, initial and after each ramp | the maximum of the **weakest column in the oven** (every column shares it), and not above the oven limit configured on the GC |
| `ramp_rate_*`, `hold_time_*`, `max_ramps`, `max_runtime` | the oven program's shape and length (holds also apply to flow and pressure programs) | what the oven can follow; `max_runtime` also caps how long one injection can take |
| `flow_min`, `flow_max`, `flow_ramp_rate_max` | column flow, on a flow-controlled column | the column's and any downstream device's allowance |
| `pressure_min`, `pressure_max`, `pressure_ramp_rate_max` | inlet pressure, on a pressure-controlled column | what the columns and fittings take; on the paper's on-line GC, a PLOT column without a particle trap is why pressure and pressure ramps are kept low |
| `split_ratio_min`, `split_ratio_max`, `total_flow_min`, `inlet_total_flow_max` | split ratio, and the total flow it asks the inlet for | the lowest split at which the inlet still holds its pressure; per inlet, the vendor's maximum total flow minus a margin (the examples use 5 %), or `null` so that inlet's split can't be changed. Everything above the column flow leaves through the split vent: **with H₂ carrier, into the lab** |
| `inlet_temp_min`, `inlet_temp_max` | inlet temperature | min = max = the template's value forbids editing it |
| `aux_pressure_range`, `aux_pressure_ramp_rate_max` | each AUX channel | `null` (or the end of the list) for every channel the agent must not touch |
| `valve_time_*`, `gsv_time_*` | run-time valve events, the gas-sampling valve's times | within the run; a valve event after the run's end is refused anyway |
| `injection_volume_range` | the autosampler's volume, µL | leave it out to forbid editing; the paper's liquid-injection GC allows 0.1 to 2 µL, because a larger water injection risks overfilling the liner (backflash) |
| `molsieve` | the molsieve window rule | below |

**Limits hold what must never happen; advice goes elsewhere.** The vendor's
recommended minimum total flow, a split range nobody has tried, a flow that
gave poor peaks: these go into the GC's description for the agent
([Describe your GC to the agent](gc-skill.md)), so the agent knows them
without the server refusing them.

**Who signs.** Only a person changes a limits file, by a commit in the lab
folder's settings, and `gc-agent up <setup>` puts it into effect. The agent
can't write the settings: its container sees its setup read only. There is
no approval flow that widens a limit while a campaign runs.

The reasons behind the example files' numbers are in `setups/limits.md` in
the repository.

## Worked example: the molsieve window rule

This rule exists for one instrument, the paper's on-line GC, and shows how a
setup-specific safety rule is built: measured numbers, signed by a person,
enforced by code that ships with GC-agent
([ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md)).

**The hazard.** On that GC, a valve (V3) can send the outflow of a PLOT Q
column onto a molecular sieve column for a short window, so that the
permanent gases and methane are separated there; outside the window the
molsieve is bypassed. CO₂ and water must never reach the molsieve: they
stick to it, and the bake-out that follows takes a night, by hand. The agent
places the window itself, so the window has to be safe whatever it proposes.

**The measured table.** When CO₂ starts to leave the PLOT Q column (the CO₂
front) depends on the oven temperature, the inlet pressure, the split ratio
and the gas, and no model predicts it well enough to rest safety on. So it is
measured: in bypass mode (V3 on throughout, always allowed), one isothermal,
isobaric run per pair of start temperature and inlet pressure. The agent
measures and drafts the rows; the operator checks them and signs them, with
the margin, the split ratio and a flow allowance, by writing them into
`limits.json`. In the paper's campaign 2 the agent measured the front at 11
starts before opening any window, and the operator signed the table.

```json
"molsieve": {
  "valve": 3,
  "inlet": 1,
  "split_ratio": 4.0,
  "margin_min": 0.15,
  "window_flow_gain": 0.2,
  "co2_front": [
    {"oven_c": 35.0, "inlet_bar": 1.5, "front_min": 2.134},
    {"oven_c": 50.0, "inlet_bar": 2.0, "front_min": 1.389}
  ],
  "exact_only": false,
  "zero_inject_blank": false
}
```

**The rule**, on the whole method, every time:

- the valve starts on (molsieve bypassed); with an empty table it may only
  ever be on;
- a method that switches it off has **one window**: one off, then one on,
  in time order;
- the oven's initial temperature T₀ and the inlet's initial pressure P₀ are
  held at least until the window closes, the split ratio is the signed one,
  and the gas-sampling valve keeps injecting until the window has closed
  (an `inject_time` of 0, a blank, is allowed only where the block says
  `zero_inject_blank`);
- **the bound:** the front comes earlier as the oven or the pressure rises,
  so every signed row at least as hot and at least as high in pressure as
  (T₀, P₀) bounds the method, and the latest front among them is used. The
  window must close by

    *t*<sub>close</sub> ≤ front − margin − flow gain × (*t*<sub>close</sub> − *t*<sub>open</sub>)

  No such row: refused. With `"exact_only": true` (a table whose front was
  not monotone), (T₀, P₀) must match a row exactly.

A refusal names the row it used and the bound, so the agent can move the
window or measure a new row. The table holds only for its gas and its split
ratio: a new gas, a new split, a reference run whose front moved, or a
measured flow gain above the signed one means signing again. Nothing in the
rule is predicted: the campaign's own retention model never feeds it.

**Two layers, one implementation.** The rule is one function,
`validate_molsieve_window` in
`packages/gc-automation/src/gc_automation/methods/limits.py`:

- the **GC server** applies it to every method it writes whenever
  `limits.json` has a `molsieve` block, for every client;
- **GC-agent's check** `molsieve_window` (named in `checks:`) calls the same
  function before a method is created, before a run, and before each
  injection, so it also covers library methods run by name, which the server
  doesn't check.

In the repository's examples, `sim-gc` names the check, with the 11 rows
signed at split 4. `bran` has the block, so the server checks every method it
writes, but doesn't name the check: its operator wanted to copy a method into
the library and run it at once. On such a setup a library method that opens a
window runs unchecked; a fresh start leaves only the templates in the
library.

## Adding a new check

A check for your instrument (a valve that must never switch while a
detector is on, a column that must never see a temperature program above a
rate) is **code added to GC-agent**, reviewed and tested with it. The setup
only names it. The lab folder holds numbers and names, never code: the page
can write the settings, and a setting that could name code would be a way to
run any code.

Where the parts are:

| Part | File |
|---|---|
| the list of checks, and the existing one | `packages/lab-agent-gate/src/lab_agent_gate/instrument/checks.py` |
| the limits file's schema and loader | `packages/gc-automation/src/gc_automation/methods/limits.py` (`MethodLimits`, `load_limits`) |
| the server's check on every method it writes | `packages/gc-automation/src/gc_automation/methods/editor.py` (`GCMethod.save_as`) |
| where the checks run before a run and each injection | `packages/lab-agent-gate/src/lab_agent_gate/instrument/runner.py` |

The steps:

1. **Its numbers.** `limits.json` is loaded strictly and refuses unknown
   keys, so a new block is a new optional field of `MethodLimits`, `None` by
   default (as `molsieve` is), with its own strict loader. Other setups are
   then unaffected.
2. **The rule**, as one function that raises `LimitViolation` with every
   violation. If it should hold for every client of the GC server, call it
   from `save_as`, as the molsieve rule is.
3. **The check**: a function that takes a method's read-back (the shape of
   `GET /methods/<name>/parameters`) and the loaded limits, and returns the
   list of problems; plus a `needs` function that says what `limits.json`
   lacks for it. Register both under its name in `CHECKS`. If it reads a
   value that `as_created` doesn't yet lay over the template, extend that
   too, or the check before creation sees the template's value.
4. **Refuse by default.** A value the check can't read is a problem, never a
   pass; no default that lets a method through. The existing check shows the
   pattern (`Unreadable`).
5. **Tests**, for each refusal and for the method that passes; then name it
   in the setup's `checks:`, sign its numbers, and describe it in the GC's
   description so the agent knows why its methods may be refused.

A rule that is hard to reverse deserves a decision record
(`docs/architecture/adr/`), as the molsieve rule has.
