# mfc — the mass-flow controllers of your setup

Your setup has gas lines, each with a mass-flow controller (MFC).
`lab-agent-gate devices` lists them: each one's name, its limits in
mL/min, and its safe value (0).

A run sets gas only where its config says so. In `injections` that is per
entry.

```json
"gas": {"flows": {"N2_mfc": 10, "CO2_mfc": 10}, "settle_s": 60, "off_after_s": null}
```

- `flows`: mL/min, by device name.
- `settle_s`: how long to wait after setting the flows, before the
  injection.
- `off_after_s`:
  - `null` keeps the gas flowing;
  - a number switches these flows back to their safe value that many
    seconds after the trigger, while the GC run goes on (sampling is done
    by then, and it saves bottle gas).

  It must always be written out.

What you want, written as `injections` entries:

| You want | Write |
|---|---|
| leave the gas as it is | no `gas` in any entry |
| every line off before the first injection | first entry: `"gas": {"flows": {every MFC: 0}, "settle_s": 0, "off_after_s": null}` |
| **hold**: set once, purge, keep it for the run | first entry: `"gas": {"flows": {"calib_mfc": 10}, "settle_s": 1800, "off_after_s": null}` |
| **pulse**: on before each injection, off during it | every entry: `"gas": {"flows": {"calib_mfc": 10}, "settle_s": 60, "off_after_s": 120}` |
| a flow series | each entry its own `flows` |

```json
{"campaign": "C1", "label": "pulse", "injections": [
  {"method": "M_A", "gas": {"flows": {"calib_mfc": 10}, "settle_s": 60, "off_after_s": 120}},
  {"method": "M_A", "gas": {"flows": {"calib_mfc": 10}, "settle_s": 60, "off_after_s": 120}}]}
```

- **Limits are the hardware's.** The MFCs' limits are set on the rig's
  control PC, and each device refuses a flow outside them.
  - A flow outside a device's limits refuses the whole run before anything
    moves (`limit`).
  - A device name the setup does not have is refused too
    (`no_such_device`).
  - If the control PC itself refuses a setpoint, the run ends with its
    answer in the error. Do not retry: it is a question for the operator.
- Each entry with `gas` takes `settle_s` longer.
- An entry with `gas` reads every MFC just before its injection, into the
  run's `gas` stream in Tiled.
- At the end of every run, **every MFC the run set goes back to its safe
  value, however the run ends.** An MFC the run never set is not touched.
  `device_not_safe` is an incident (`INCIDENTS.md`): report it, do not
  retry.
