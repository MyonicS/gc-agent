# Limits files

One file per setup, `setups/<setup>/limits.json`. Two readers use the same
file:

- **The GC server** (`packages/gc-automation`), given it as `GC_LIMITS_FILE`
  where the server runs (`gc-sim serve --limits` for the simulated on-line GC). The server checks every method it writes
against it, on the value actually written (`POST /methods`), and reads it
again at every `POST /methods` and `GET /limits`: an edit takes effect
without a restart, and a file that does not load refuses (503), never
falling back to what was read before.
- **GC-agent's checks** (`checks:` in `setup.yaml`,
  `lab_agent_gate/instrument/checks.py`), which read it again at every
  check: before a method is created, in a run's step 7 and before each
  injection. A setup that names a check needs this file, and the block the
  check reads (`molsieve` for `molsieve_window`), or it does not load.

The files hold **safety limits only**: what must never be written to this
instrument. Operational guidance (what has been tried, what Agilent
recommends) belongs in the GC's skill for the agent, `setups/<setup>/gc/`.
Only a human changes a limits file, by a reviewed commit; the agent can only
read it (`lab-agent-gate method limits`). Each file's `_comment` says which
keys are safety limits.

## `packages/gc-automation/src/gc_automation/methods/limits.json` (the packaged default)

Pinned to the envelope of the values the instrument-validated methods use:
by default nothing can move outside proven ground. A setup gets its own copy,
widened deliberately.

Split ratio (checked on Bran, 2026-10-07):
- `split_ratio_min` 2 keeps the inlet able to hold its pressure: a readiness
  sweep at 1.5 and 2.5 bar, in the most restrictive valve state, showed the
  real column train takes less than 1.5 × the GC's computed column flow, so
  `k − 1` plus a margin.
- `inlet_total_flow_max` per inlet, inlet 1 first, in mL/min: Agilent's
  maximum minus 5 % (Bran's volatiles interface: 100 → 95). `null`: that
  inlet's split cannot be changed.
- `total_flow_min` 3: the inlet's hardware minimum in the GUI. Agilent's
  recommended 20 mL/min is guidance for the agent, not a limit.
- Why the usable split depends on the pressure: `method_formats.md`, "Split
  ratio".

Inlet temperature: pinned to the 250 °C both validated methods use, i.e. not
editable until widened.

## `bran/limits.json`

Bran (7890, gas-sampling valve). Reviewed with the operator on 2026-10-21;
the reasons per key are in its `_comment` and here:
- `oven_temp_max` 200: the RTX-WAX shares the oven;
- `pressure_max` 5 and `pressure_ramp_rate_max` 1: no particle trap on the
  Plot-Q;
- AUX 3 0.5–1.5 bar, ramps at most 1 bar/min;
- the `molsieve` block: the window rule (ADR-0014). `co2_front` rows are
  measured by the agent and signed by the operator; with no row, valve 3 may
  only be ON.

## `sim-gc/limits.json`

The simulated on-line GC (`packages/gc-sim`, ADR-0015): Bran's limits, except
- `split_ratio_min` and `split_ratio_max` are both 4 (the operator,
  2026-12-19): the simulator runs at no other split ratio;
- the `molsieve` block holds Bran's 11 rows signed at split 4, and allows the zero-inject blank.

## `liquid-gc/limits.json`

The liquid-injection GC (7890A, 7693 autosampler). Reviewed by the operator
on 2026-10-07. Unlike the packaged file, these values are not the envelope
of validated methods (there is one template); they come from the hardware
configuration:
- oven 35–250 °C (the column's maximum on the schematic, and the configured
  oven maximum); runtime ≤ 60 min;
- column 1 flow 1–5 mL/min. 5 is not a Polyarc specification: check the
  Polyarc's maximum column flow before widening it;
- split 5–50, with `inlet_total_flow_max` 200 mL/min on inlet 1 and `null`
  on inlet 2. Agilent allows 1,250 mL/min of H₂ on this inlet; the
  limit is set well below that;
- `total_flow_min` 3 mL/min: the GUI's hardware minimum, as on Bran;
- inlet temperature 150–280 °C;
- `injection_volume_range` 0.1–2 µL (the operator, 2026-11-26): up to twice
  the template's 1 µL, from the 10 µL syringe's smallest step. A larger
  water injection risks backflash in the liner at a 230 °C inlet. The key is
  optional: without it (every other setup) the volume cannot be edited;
- the pressure, valve and gas-sampling-valve keys are unused (the editor
  refuses those edits on this GC) but required by the loader: values copied
  from the packaged file.
