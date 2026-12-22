# plan errors — what each code means and what to do

A refused plan call, and a run that ends badly, come with a code and a
sentence. The plan call answers with both; `plan status` and `plan wait`
give them as `error_code` and `error`. The sentence names the cause: read
it too. None of them is something to work around (AGENTS.md §2).

## Your config: fix it

`invalid_config` (names the field), `no_such_config`, `unreadable_config`,
`config_too_large`, `no_such_plan`, `outside_scratch`,
`no_such_method`, `method_unreadable` (`method show NAME` tells you why),
`vial_required`, `no_such_vial`, `no_autosampler`, `no_such_device`,
`campaign_of_other_setup` (another setup has runs under that campaign
name: pick another). Nothing was started.

## A limit or a check: design inside it, or ask

- `limit`: a gas flow outside its device's limits (`tools/mfc.md`).
  Nothing was started.
- `method_check`: a method fails one of the setup's checks
  (`tools/methods.md`); the sentence names the method, the check and what
  is wrong. Refused before an injection, the run was closed as aborted and
  the gas went back to its safe values. A method that passed when the run
  started and fails before an injection was changed on the GC during the
  run: ask your operator (blocking) before you use it again.

## The state says no

- `plan_running`: one run at a time. Wait for it (`plan wait`).
- `no_plan_running`: `plan stop` with no run going. Nothing to do.
- `stopped`: you asked for `plan stop`. The run ended before its next
  injection.
- `kill_switch`: the kill switch is engaged. Only a human clears it; ask
  your operator (blocking).
- `runner_not_running`: no runner is up for your setup, so no run can
  start. Nothing was started. Ask your operator (blocking) to start it
  (`gc-agent runner <setup>`); call `plan` again once they say it is up.
- `runner_restarted`: the runner restarted before it started your run.
  Nothing was done. **Call `plan` again**, with the same config: the only
  code where that is the answer.

## The setup is broken, nothing moved: ask your operator (blocking)

- `not_configured`: the gateway serves no setup.
- `setup_unloadable`: the run could not load the setup's files.
- `device_unloadable`: a device of the setup did not load.
- `run_not_started`: the runner could not start the run's process.
- `bad_request`: the run's request was missing or broken; a fault in
  GC-agent.

## The run was cut off: ask your operator (blocking)

Every device the run set went back to its safe value, unless the sentence
says otherwise.

- `terminated`: the run was told to stop (by your operator, or a shutdown).
- `runner_gone`: the runner died during the run, so the run aborted.
- `interrupted`: the run's process died before it finished; the runner set
  the safe values. An incident (`INCIDENTS.md`).
- `gc_not_ready`: before an injection, the GC stayed busy longer than its
  run timeout (normally it is ready again within minutes of its last run).
  The run was closed as aborted before that injection.
- `device_not_safe`: a device did not reach its safe value. An incident
  (`INCIDENTS.md`); do not retry.

## The data or a service failed

- `raw_rows_missing`: the run ended, but the GC's raw data for an
  injection did not arrive, or the run was stopped before it did; the
  sentence says which. That run's data are incomplete: journal it and tell
  your operator (timed); do not use that injection's rows, even if they
  show up in Tiled later.
- `upstream_error`, `upstream_unreachable`: the GC server (or Tiled)
  failed or could not be reached; the sentence names the request. Ask your
  operator (blocking).
- `run_failed`: anything else. The traceback is in the run's log
  (`log_path`). Ask your operator (blocking).
