# `limits.json`

Each setup has one limits file, `settings/setups/<setup>/limits.json`: the
hard limits on every GC method that may be written for this instrument.
The GC server refuses to write a method outside them, whoever asks, and
the setup's checks read the same file. Only a person changes it, by a
commit; the agent can read it (`lab-agent-gate method limits`) and never
write it. This page lists every key, its unit, what it bounds and when it
is checked, the `molsieve` block, and what the checks read. Choosing the
values for your GC: [Limits and checks](../lab/limits-and-checks.md).

## Who reads it

```mermaid
flowchart LR
    F["settings/setups/SETUP/limits.json<br/>(the copy in effect)"]
    S["GC server<br/>GC_LIMITS_FILE"]
    C["the setup's checks<br/>(checks: in setup.yaml)"]
    A["the agent<br/>lab-agent-gate method limits"]
    F -->|read at every POST /methods and GET /limits| S
    F -->|read at every check| C
    S -->|GET /limits| A
```

| Reader | When | What happens if the file doesn't load |
|---|---|---|
| The GC server (`gc-sim` or the `chemstation:` server in the setup's project) | At every `POST /methods` (a new method) and `GET /limits`. `up` gives it the setup's file in the copy of the settings in effect as `GC_LIMITS_FILE`. | It refuses (HTTP 503). It never falls back to the file it read before. |
| The setup's checks (`checks:` in `setup.yaml`) | Before a method is created, when a run starts (on every method it names) and before each injection. | The check fails, never passes. `setup.yaml` with a check named and a file that doesn't load is refused at `up`. |
| The agent | `lab-agent-gate method limits` asks the GC server's `GET /limits`, so a design can start inside them. | |

An edit takes effect at `gc-agent up`, which puts the new copy into effect;
the server then reads it at its next method. A server outside the setup's
project (`gc_server: external`) reads its own `GC_LIMITS_FILE`: keep it the
same as the setup's file by hand. Without any `GC_LIMITS_FILE`, the
ChemStation server uses the packaged file
`packages/gc-automation/src/gc_automation/methods/limits.json`, pinned to
the values of the methods validated on the instrument.

## The rules of the file

- **Every key below is required**, except `injection_volume_range` and
  `molsieve`. A missing or unknown key refuses the file: a typo must never
  quietly relax a bound.
- **Keys starting with `_` are ignored**: JSON has no comments, so
  `_comment` holds the reasons. This works inside the `molsieve` block and
  its points too.
- **Units:** temperatures in °C; times in minutes; flows in mL/min; flow
  ramp rates in mL/min per minute; pressures in **bar** and pressure ramp
  rates in bar/min (the method files store pressure in another unit; only
  the method editor converts:
  [ADR-0010](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0010-pressure-in-bar-above-the-method-xml.md));
  injection volume in µL.
- **Every key is a hard limit**: the server refuses a method outside it.
  Keep the file to what must never be written to this instrument; advice
  (what has worked, the vendor's recommended values) belongs in the GC's
  skill, `gc/`.
- The loader checks the keys, not the values: keep numbers numbers and
  each minimum at or below its maximum. A wrong value refuses methods; it
  never lets one through.

## When each key is checked

The server checks a new method when it writes it (`POST /methods`, on the
values actually written). The oven program is always checked; every other
group is checked only when the request changes it, since an unchanged
group is the validated template's. The `molsieve` rule, when the block is
there, is checked on the whole method every time.

### Oven

| Key | Unit | Bounds |
|---|---|---|
| `oven_temp_min`, `oven_temp_max` | °C | The initial temperature and every ramp's final temperature. |
| `ramp_rate_min`, `ramp_rate_max` | °C/min | Every oven ramp's rate. |
| `hold_time_min`, `hold_time_max` | min | Every initial hold and every ramp's hold, in the oven, flow, pressure and AUX pressure programs alike. |
| `max_runtime` | min | The oven program's total run time. |
| `max_ramps` | count | The number of ramps in any program. An oven program needs 1 to `max_ramps`; a flow or pressure program 0 to `max_ramps`. |

Not a key, always enforced: an oven ramp never goes down (its final
temperature below the one before). A flat ramp is fine.

### Carrier gas (column flow and inlet pressure programs)

| Key | Unit | Bounds |
|---|---|---|
| `flow_min`, `flow_max` | mL/min | An edited column flow program's initial and final values. |
| `flow_ramp_rate_max` | mL/min per min | Its ramps' rates, which must also be above 0. |
| `pressure_min`, `pressure_max` | bar | An edited inlet pressure program's initial and final values. |
| `pressure_ramp_rate_max` | bar/min | Its ramps' rates, which must also be above 0. |

An edit stays within the template's control mode: a flow-controlled
template gets flow programs, a pressure-controlled one pressure programs
([ADR-0005](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0005-gc-carrier-template-family.md)).

### Inlets

| Key | Unit | Bounds |
|---|---|---|
| `split_ratio_min`, `split_ratio_max` | ratio | An edited split ratio. |
| `inlet_total_flow_max` | list, mL/min | One entry per inlet, inlet 1 first: the most total flow that inlet may be asked for, `(split ratio + 1) × the method's highest column flow + septum purge`. `null` (or no entry): that inlet's split ratio cannot be changed. |
| `total_flow_min` | mL/min | The least total flow, at the method's lowest column flow. |
| `inlet_temp_min`, `inlet_temp_max` | °C | An edited inlet temperature, any inlet. Equal values pin it. |

The two total-flow keys are checked after every edit that can change a
split-mode inlet's total flow: its split ratio, its pressure program, its
column's flow program, and the oven program if the column is
pressure-controlled (the same pressure gives more flow in a colder oven).
Except for the split ratio itself, only on an inlet that has an
`inlet_total_flow_max`. A template that is already above the maximum is
refused at its next such edit, unless the edit brings it below. On a
pressure-controlled column the carrier must be one the GC server has
viscosity data for (H₂ today).

A refused split names the range of split ratios that would pass.

### Valves

| Key | Unit | Bounds |
|---|---|---|
| `valve_time_min`, `valve_time_max` | min | Every run-time valve event's time, when the valve table is edited. An event after the oven program ends is refused too: it would never fire. |
| `gsv_time_min`, `gsv_time_max` | min | The gas-sampling valve's LOAD and INJECT times, when edited. |

### AUX pressures

| Key | Unit | Bounds |
|---|---|---|
| `aux_pressure_range` | list of `[min, max]` bar or `null` | One entry per AUX pressure channel, AUX 1 first. `null`, or no entry: that channel cannot be edited. `[]`: none can. |
| `aux_pressure_ramp_rate_max` | bar/min | The ramps of an edited AUX pressure program. |

### Autosampler

| Key | Unit | Bounds |
|---|---|---|
| `injection_volume_range` | `[min, max]` µL, optional | An edited injection volume. Absent or `null`: the volume cannot be edited (every GC without an autosampler). The editor also refuses a volume that isn't a whole percent of the syringe. |

## The `molsieve` block

Optional, for a GC whose molsieve column can be switched into the sample's
path by a valve and must never see CO2: the molsieve window rule
([ADR-0014](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0014-molsieve-window-rule.md)). Without
the block nothing about it is checked, and the `molsieve_window` check
cannot be named.

```json
"molsieve": {
  "_comment": "Signed by <who>, <when>.",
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

| Key | Type | Required | What it is |
|---|---|---|---|
| `valve` | valve number | yes | The valve that switches the molsieve: OFF puts it in the column's path, ON keeps it out. |
| `inlet` | inlet number | yes | The inlet that drives that column. |
| `split_ratio` | number | yes | The split ratio the table was measured at; a method with a window must use exactly this one. |
| `margin_min` | min | yes | Safety margin before the CO2 front. |
| `window_flow_gain` | min per min | yes | How much earlier the front comes per minute of open window. |
| `co2_front` | list of points | yes | The signed table: for each point, with the oven at `oven_c` (°C) and the inlet at `inlet_bar` (bar), both held, CO2 began to leave the column at `front_min` minutes (the earliest of the repeats). An empty list allows the valve only ON. |
| `exact_only` | bool | no, default `false` | The front was not monotone: a method's initial oven temperature and inlet pressure must match a point exactly. |
| `zero_inject_blank` | bool | no, default `false` | An `inject_time` of exactly 0 (a blank: the sampling valve never injects) is exempt from "`inject_time` at least `t_close`". Set only where the sampling valve is known to stay in LOAD at 0. |

**The rule**, on the whole method:

1. The valve starts ON. Its events are in time order.
2. No OFF event: the method passes.
3. One window only: one OFF, followed by an ON. OFF with an empty table,
   two OFFs, or an OFF never switched back are refused.
4. With `t_open` the OFF time and `t_close` the ON time: the oven's initial
   hold lasts until at least `t_close`; so does the inlet pressure's, if
   its program has ramps; the inlet is in split mode at exactly
   `split_ratio`; the sampling valve stays in INJECT until at least
   `t_close` (`inject_time` ≥ `t_close`), unless it's a zero-inject blank.
5. The point used: among the table's points at least as hot and at least as
   high in pressure as the method's initial oven temperature and inlet
   pressure (or exactly equal, with `exact_only`), the one with the latest
   `front_min`. No such point: refused.
6. `t_close ≤ front_min − margin_min − window_flow_gain × (t_close − t_open)`.

The table's rows are measured on the instrument (the agent can do it) and
signed by the operator, who then adds them to the file by a commit.

## What the setup's checks read

GC-agent's checks are a second layer on top of the server's own rule, run
on the method as the server reports it (its read-back) rather than on the
request. They read the setup's `limits.json` again at every check and need
the whole file to load.

| Check | Reads from `limits.json` | Reads from the method |
|---|---|---|
| `molsieve_window` | the `molsieve` block | the valve's initial state, the valve events, the oven program, the inlet's pressure program and split ratio, the sampling valve's times |

The check calls the same function the server uses (one implementation). A
read-back without a value the check needs fails the check. See
[`setup.yaml`'s `checks`](setup-yaml.md#checks).

## The example files

The values in the repository's files, for comparison. Each file's
`_comment` and `setups/limits.md` give the reasons.

| Key | packaged default | `sim-gc` | `bran` | `liquid-gc` |
|---|---|---|---|---|
| `oven_temp_min`, `_max` | 35, 251 | 35, 200 | 35, 200 | 35, 250 |
| `ramp_rate_min`, `_max` | 5, 100 | 0.5, 100 | 0.5, 100 | 1, 30 |
| `hold_time_min`, `_max` | 0, 25 | 0, 25 | 0, 25 | 0, 30 |
| `max_runtime` | 25 | 25 | 25 | 60 |
| `max_ramps` | 2 | 3 | 3 | 3 |
| `flow_min`, `_max` | 3, 17 | 3, 17 | 3, 17 | 1, 5 |
| `flow_ramp_rate_max` | 20 | 20 | 20 | 5 |
| `pressure_min`, `_max` | 1.5, 3.15 | 1.0, 5 | 1.0, 5 | 0.3, 1.5 |
| `pressure_ramp_rate_max` | 1 | 1 | 1 | 1 |
| `valve_time_min`, `_max` | 0, 16 | 0, 16 | 0, 16 | 0, 16 |
| `gsv_time_min`, `_max` | 0.1, 16 | 0, 16 | 0, 16 | 0.1, 16 |
| `split_ratio_min`, `_max` | 2, 10 | 4, 4 | 2, 10 | 5, 50 |
| `total_flow_min` | 3 | 3 | 3 | 3 |
| `inlet_total_flow_max` | [95, null] | [95, null] | [95, null] | [200, null] |
| `inlet_temp_min`, `_max` | 250, 250 | 250, 250 | 250, 250 | 150, 280 |
| `aux_pressure_range` | [] | [null, null, [0.5, 1.5]] | [null, null, [0.5, 1.5]] | [] |
| `aux_pressure_ramp_rate_max` | 1 | 1 | 1 | 1 |
| `injection_volume_range` | absent | absent | absent | [0.1, 2] |
| `molsieve` | absent | 11 points, split 4 | 1 point, split 3 | absent |

Note the liquid GC: its pressure, valve and sampling-valve keys are unused
(the editor refuses those edits on that GC) but still required, so they
hold the packaged values.

