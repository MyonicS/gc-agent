# ADR-0014: The on-line GC's molsieve window: a signed CO₂-front table, enforced by the GC server and by GC-agent

Accepted 2026-10-21. GC-agent's own check: 2026-11-12. **The example setup of
the on-line GC (`setups/bran/`, "Bran" below) doesn't name it** (2026-11-18): its operator wants to copy a method into
the library and have the agent run it at once. The GC server's layer stays on
every method it writes. The simulated GC (`setups/sim-gc/`) names it.

## Decision

1. **A measured table, signed by the operator.** The agent measures the CO₂
   front in bypass mode (V3 ON throughout, always allowed): one isothermal,
   isobaric run per pair of oven temperature and inlet 1 pressure, the front
   being when CO₂ starts to leave Plot-Q. It drafts the rows; the operator
   signs them, with the margin, the split ratio, the gas and the window's
   flow gain. The table belongs to the setup and is reused across campaigns
   after a sentinel. It holds only for gases with at most the CO₂ fraction
   it was measured with, and only for its split ratio. Rows grow with each
   campaign: the best methods rarely sit on a row, so a candidate's start
   gets a bypass run of its own and the operator signs it as a new row.
2. **It lives in the setup's limits file, written by the operator's hand
   only:** a `molsieve` block in `setups/<setup>/limits.json`, committed with
   git:

   ```json
   "molsieve": {
     "valve": 3, "inlet": 1, "split_ratio": 3.0, "margin_min": 0.15,
     "window_flow_gain": 0.2,
     "co2_front": [
       {"oven_c": 35, "inlet_bar": 1.6, "front_min": 2.40}
     ]
   }
   ```

   `method limits` (the GC server's `GET /limits`) shows it, so the operator
   and the agent can check what was loaded. Without the block, the rule
   doesn't apply.
3. **The rule** (`validate_molsieve_window`, `gc_automation/methods/limits.py`),
   on the whole method, not only on the valve events: an oven or pressure
   edit moves the bound of a window the template already has.
   - Every method starts with V3 ON.
   - An empty `co2_front`: V3 may only be ON.
   - A method that switches V3 OFF has one window (one OFF, then one ON);
     holds the oven's initial temperature T₀ and inlet 1's initial pressure
     P₀ at least until the window closes (`t_close`); has the signed split
     ratio; and has `inject_time` at least `t_close`, except a blank with
     `inject_time` 0 where the block says `zero_inject_blank`.
   - **The bound.** The front only comes earlier as the oven or the
     pressure rises, so every signed row at least as hot and at least as high
     in pressure as (T₀, P₀) bounds it; the rule takes the latest of those
     fronts. `t_close` must be at most that front, minus the margin, minus
     the window's shift, `window_flow_gain` × (`t_close` − `t_open`). No
     such row: refused. A table signed `"exact_only": true` (the front was
     not monotone) needs (T₀, P₀) to match a row.
   - A refusal names the row used and the bound. Values are compared at the
     method XML's resolution, never with a wider tolerance.
4. **Two layers enforce it, both refusing by default.**
   - **The GC server**, on every method it writes (`POST /methods`), for
     every client. It reads the limits file again for each method; a file
     that doesn't load refuses every method.
   - **GC-agent**, as the setup's check `molsieve_window` (`checks:` in
     `setup.yaml`, `instrument/checks.py`), calling the same
     `validate_molsieve_window`:
     - before a method is created: on the method as it will be, the
       requested changes laid over the template's read-back; a failing
       method is `rejected` and never sent;
     - in step 7 of a run, on every method the plan names, a library method
       run by name included;
     - before each injection, on the method as the GC server reports it
       then. A failure closes the run as aborted.

     The read-back carries the valves' initial state (the GC server's API
     0.5). A check that can't run refuses: no `molsieve` block, or a
     read-back without a value the rule needs.
   - Both read the same file: our GC servers run on the lab PC and get it
     mounted read-only (ADR-0011).
5. **Nothing on the safety path is predicted.** Every number in the rule is
   measured, or, for the flow gain until it is measured, a conservative
   value the operator signs. The campaign's retention model never feeds
   the rule.

## Why

- **CO₂ or water on the molsieve costs at least a night.** The bake-out is
  done by hand, overnight, by the operator, never automatically. On Bran,
  V3 OFF sends Plot-Q's outflow onto the CP-Molsieve 5Å.
- **The agent places the window itself,** so the window must be safe
  whatever it proposes. Safety rests on one inequality:
  `t_close ≤ t_front − margin`. The front depends on the oven, the inlet 1
  pressure, the split ratio and the gas, and nothing predicts it well
  enough to rest safety on: hence a measured, signed table.
- **The GC server is the layer closest to the instrument** and covers every
  client (ADR-0013's reasoning).
- **GC-agent's layer covers what the server can't:** the server checks only
  methods it writes. A library method run by name went to ChemStation
  unchecked: on 2026-10-21, 42 of the 612 methods in Bran's library
  switched V3 OFF, and the agent could run any of them. GC-agent reads every
  method before a run and before each injection anyway, so the check
  closes that gap for GC-agent. A lab whose GC server runs elsewhere still
  has this layer.
- **The bypass table is on the safe side.** Twins measured 2026-10-21 show
  CO₂ arriving later with the window open than in bypass mode, never
  earlier.

## Costs

- **Other clients** (a notebook) can still run a library method with an
  unsafe window by name: the GC server doesn't check `/run`, so as not to
  refuse the existing molsieve methods in the library for every client.
- **The rule constrains the method before `t_close`:** no oven or inlet 1
  ramp until the window closes. After it, the usual limits apply.
- **A table holds for its gas and split ratio only.** A new gas, a new split,
  a sentinel whose front moved, or a measured flow gain above the signed one
  means re-signing: the operator edits the file, and both layers read it
  again for the next method.
- **The limits file holds a measurement, not only configured limits.** It is
  reviewed like the rest, but changes with every signing.
- **Bran's real templates would have to keep the rule** before Bran names
  the check. The simulator's do.
- **Until Bran names it**, the agent can run a library method that switches
  V3 OFF by name; after a fresh start the library holds only
  the setup's templates and what is copied in by hand.

## Not chosen

- **Fixed prefixes designed by the operator:** the operator designs the
  window and the agent only what follows. It moves the hardest part of the
  method to the operator and keeps the molsieve out of the optimisation.
- **A bound predicted from the campaign's retention model:** a fitted model,
  written by the agent, on the safety path.
- **Checking at the GC server's `/run`:** it would close the gap for every
  client, but also refuse every existing molsieve method in the library.
- **The rule only in the gateway:** the gateway is the agent's route only;
  the server writes methods for every client.
- **A sentence in the skill alone:** the agent's discipline is not a safety
  control.
- **A page for signing rows:** postponed. Editing the file by hand is fine
  for one setup; a second lab with measured safety tables would give two
  real cases to design it from.
