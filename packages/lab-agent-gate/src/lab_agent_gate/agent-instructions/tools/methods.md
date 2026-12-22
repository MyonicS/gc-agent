# methods — make GC methods up front, then run them

The `injections` plan only takes method **names**. You make the methods
first, from a template, with this tool. It spends no instrument time.

```
lab-agent-gate method list                      -> names in the GC server's library
lab-agent-gate method show <name>               -> its oven / carrier / valve parameters
lab-agent-gate method limits                    -> the GC server's limits: what create refuses
lab-agent-gate method create --config $LAB_AGENT_GATE_CAMPAIGN_DIR/methods/<batch>.json
    -> one result per method: {name, status, set?, checks?, violations?, problems?}
```

## Workflow

1. `method list`, pick a template (a validated method the human pointed you at).
2. `method show <template>`: read what it contains. An edit changes only what it
   names; everything else is kept from the template.
3. `method limits`: the ranges every method must stay inside (oven
   temperatures and ramp rates, holds, the runtime cap, pressures, flows,
   split ratios). Design inside them instead of finding them by refusal. When
   a limit rules out what you wanted, say so as a limit, in the journal and
   the report; never present it as a design choice.
4. Write a batch config and `method create` it.
5. Check each result's `status`. Use the `created` names in a plan.

Units everywhere, `show` included: degC, min, mL/min, **bar**; ramp rates per
minute (degC/min, bar/min, mL/min per min).

## The config

Each method either sets flat values (`set`) or gives whole programs. Not both.

```json
{
  "campaign": "C1",
  "template": "TEMPLATE_ISO_001",
  "methods": [
    {"name": "T100_P20", "set": [
      {"target": {"kind": "oven_isothermal_temp", "args": {"hold_min": 5.0}}, "value": 100},
      {"target": {"kind": "inlet_pressure_initial", "args": {"inlet": 1}}, "value": 2.0}]},
    {"name": "RAMP2_CUT3",
     "oven": {"initial_temp": 35, "initial_hold": 1.3, "ramps": [
       {"rate": 15, "final_temp": 100, "hold_time": 1},
       {"rate": 30, "final_temp": 150, "hold_time": 2}]},
     "inlet_pressures": [{"inlet": 1, "program": {"initial_value": 1.6, "initial_hold": 2, "ramps": [
       {"rate": 1, "final_value": 2.5, "hold_time": 3}]}}],
     "valve_events": [
       {"time": 0.5, "position": 3, "value": 1},
       {"time": 1.5, "position": 3, "value": 0},
       {"time": 2.5, "position": 3, "value": 1}],
     "gas_sampling_valve": {"load_time": 0.2, "inject_time": 3.0}}
  ]
}
```

- **Every name gets the prefix `AG_`**: the methods above become `AG_T100_P20`
  and `AG_RAMP2_CUT3`. Do not add it yourself. Names: letters, digits, `-_.`,
  not starting with `.`.
- Up to 100 methods per batch.

### Flat values: `set`

- `oven_isothermal_temp` (degC): the whole oven at this temperature (the
  initial and every ramp's final temperature); `args.hold_min` is the hold on
  the first ramp, or `null` to keep the template's. Write it out.
- `oven_initial_temp` (degC): the program's initial temperature only; the
  ramps are kept. (Until 2026-10-08 this name meant the isothermal oven.)
- `oven_ramp_rate` (degC/min) and `oven_ramp_final_temp` (degC): one ramp,
  `args.index` (0-based, required).
- `oven_initial_hold` (min): how long the oven stays at its initial
  temperature before the first ramp.
- `inlet_pressure_initial` (bar): flat head pressure; `args.inlet` (1-based).
- `inlet_pressure_start` (bar): the pressure program's initial value only;
  its ramps are kept. `args.inlet`.
- `inlet_pressure_ramp_rate` (bar/min) and `inlet_pressure_ramp_final` (bar):
  one pressure ramp, `args.inlet` and `args.index` (0-based, required).
- `aux_pressure_initial` (bar): flat pressure on one AUX channel, its
  initial value and every ramp's final value; `args.aux` (1-based, default
  3). Which AUX may be edited, and in what range, is the GC server's
  `aux_pressure_range` (`method limits`).
- `valve_event_time` (min): time of the template's valve event
  `args.index` (0-based, required).

Two targets that write the same field are refused (`oven_isothermal_temp`
writes every oven temperature, so it does not combine with another oven
temperature target; `inlet_pressure_initial` writes every pressure of its
inlet, so it does not combine with `inlet_pressure_start` or a pressure
ramp's final value). A method that names a ramp, inlet or valve event the
template does not have is `rejected`; the others are made. A ramp may end up
going down (its final temperature below the one before): the GC server
refuses that method (`rejected`).

### Whole programs

Give only the groups you change; each group you give replaces the template's
whole group. The shapes are those `method show` prints.

- `oven`: `initial_temp`, `initial_hold` and `ramps`, each ramp `rate`,
  `final_temp`, `hold_time`. One to `max_ramps` ramps (an isothermal
  oven is one flat ramp).
  **A ramp never goes down**: its `final_temp` is at least the previous
  temperature (equal is a flat ramp, an isothermal stretch).
- `inlet_pressures`: `[{inlet, program}]`, program `initial_value`,
  `initial_hold`, `ramps` (each `rate`, `final_value`, `hold_time`), in bar
  (`method show` prints each inlet's program under `pressure_bar`).
  Pressure ramps may go down. Write `ramps` out; `[]` is a constant pressure.
- `inlet_split_ratios`: `[{inlet, split_ratio}]` (split vent flow / column
  flow; `method show` prints each inlet's `split_ratio`, `null` when the inlet
  does not split). The GC asks the inlet for (split ratio + 1) × column flow,
  and the column flow rises with pressure, so **the highest allowed split
  ratio depends on the inlet's pressure program**. A pressure edit is checked
  against the template's split ratio too. A refusal names the split-ratio
  range that would pass for that program.
- `column_flows`: `[{column, program}]`, the same program shape, in mL/min.
- `aux_pressures`: `[{aux, program}]`, the same program shape, in bar
  (`method show` prints each AUX under `aux_pressures`). Only an AUX with a
  range in `method limits` (`aux_pressure_range`, one entry per AUX, AUX 1
  first) can be edited.
- Carrier control stays the template's: edit pressure on a pressure-controlled
  template and flow only on a column whose `mode` (in `method show`) is
  `CONSTANT_FLOW` or `RAMPED_FLOW`. A constant program cannot gain ramps. To get
  another control mode, pick another template; ask your operator which.
- `valve_events`: the whole run-time valve table, in time order. Each event:
  `time` (min), `position` (the valve's number), `value` (1 on, 0 off). You may
  move, switch, add and remove events, but only on valves the template
  already switches (`method show` lists them). `[]` removes every event;
  leave the key out to keep the template's.
- `gas_sampling_valve`: `load_time` (min in LOAD before the injection) and
  `inject_time` (min in INJECT before the valve returns to LOAD). What that
  does on this GC (a pre-column cut, for example): the `gc-instrument` skill.
  The data ends with the oven program, even when `load_time + inject_time`
  is longer. But the GC is not ready for the next injection until the valve
  cycle has ended too: then the next run starts later, by how much the cycle
  outlasts the oven program and its cooling. An inlet pressure program
  longer than the oven program changes neither.
- `injection_volume`: the autosampler's injection volume, in µL (`method
  show` prints it, `null` on a GC that injects with a valve). Only on a GC
  with a range for it in `method limits` (`injection_volume_range`), and in
  steps of 1 % of the syringe (0.1 µL with a 10 µL syringe). What a larger
  volume does on this GC: the `gc-instrument` skill.

## The setup's checks

Besides the GC server's limits, a setup can name checks that GC-agent runs
on every method itself (`checks:` in its `setup.yaml`, set by your
operator). In the repo's setups, `sim-gc` runs `molsieve_window`; Bran and
the liquid GC run none. A check reads the same limits file as the GC server:
`method limits` shows it.

- At `method create`, a method that fails a check is `rejected`, with
  `checks` (the checks it fails) and `violations` (each line starts with the
  check's name). It is never sent to the GC server.
- A run checks every method it names again, when it starts and before each
  injection (`method_check`, `tools/plans.md`).

`molsieve_window` is the valve window rule (a `molsieve` block in `method
limits`) that the `strategy-valves` skill explains under "The table: what
the server allows". The GC server checks every method it writes against
the same rule, whatever you edit, so a method outside it comes back
`rejected` either way. One detail the skill leaves out: where the block has
`zero_inject_blank`, a blank (`inject_time` 0) need not last until
`t_close`.

## Results

- `created`: the method exists and its read-back matched what you asked for.
- `rejected`: the GC server refused it, or one of the setup's checks did
  (then `checks` names them, and nothing was sent); `violations` says which
  value or why (a limit, a valve the template does not switch, a ramp that
  goes down, a valve window...). Only a human changes the limits. Do not
  retry the same value.
- `exists`: the name is taken (create-only, nothing is overwritten). Pick a new
  name, or use the existing method after `method show` confirms it is what you
  want.
- `verify_failed`: the server wrote something other than what you asked for
  (`problems` lists each difference). Do not use that method; this is an
  incident (`INCIDENTS.md`).

A template that is not in the library refuses the whole batch
(`no_such_method`), and so does a gateway that serves no setup
(`not_configured`): its checks are not known. Creation goes through the
same guard as the plans (the kill switch), and every method is audited.
