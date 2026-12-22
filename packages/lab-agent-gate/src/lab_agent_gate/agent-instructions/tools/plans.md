# plans — the only tools that spend instrument time

Your setup offers a few plans. Pick the cheapest one that answers your
question. What each plan does and the exact config it takes come from the
gateway itself, for your setup, so they are always current:

```
lab-agent-gate plan list                     -> [{name, summary}]: the plans of your setup
lab-agent-gate plan describe <name>          -> {doc, schema, examples}: what it does,
                                                the JSON schema of its config, examples
```

Write the config as JSON in the campaign folder and start the run:

```
lab-agent-gate plan <name> --config $LAB_AGENT_GATE_CAMPAIGN_DIR/runs/<name>.json
    -> {started: true, plan, campaign, tag, log_path, sidecar_path}
       or, not running yet after about 100 s:
       {started: false, starting: true, plan, campaign, tag, log_path, sidecar_path, detail}

lab-agent-gate plan wait [--timeout-s 600]
    -> {running, phase, plan, tag, iteration, ends_at, ends_rough, error, error_code,
        result: {uid, n_injections, ...}}
       ends_at: when the run should end (UTC), from each method's run length and the
       time between injections measured so far; ends_rough: true until one is measured

lab-agent-gate plan status
    -> the same, without waiting

lab-agent-gate plan stop
    -> {stop_requested: true, tag}: the run ends before its next injection
```

A plan call checks everything (the kill switch, the methods and vials, the
setup's checks on each method, each gas flow against its device's limits)
and returns as soon as the run has started; a refusal comes back right
away. The run then takes minutes for one injection, hours for a series.
Wait for it with `plan wait`: it returns when the run ends, or after
`--timeout-s` with `running: true`, and then you call it again. When
`running` is false, `error` is null for a run that finished and `result`
holds the summary (`uid`, `n_injections`, `sidecar_path`, `log_path`). One
run at a time.

- **No runner.** A process on the host, the setup's runner, starts every
  run; your operator starts it (`gc-agent runner <setup>`). Without it the
  plan call is refused at once with `runner_not_running`, and nothing is
  started. Ask your operator (blocking) to start it; call `plan` again once
  they say it is up.
- **Still starting.** If the run is not running after about 100 s, the
  answer is `started: false, starting: true`, with the run's tag, its
  `log_path`, `sidecar_path` and a `detail`. The run was asked for; do not
  call `plan` again. `plan status` tells whether it runs (`phase: running`)
  or why it was refused (`running: false`, with `error` and `error_code`).

## Choosing

- **`injections`**: one injection per entry, each a method you made up front
  (`tools/methods.md`). One entry is a blank or a single check; several are a
  screen or a series; repeats are fine. Give every entry its
  `injection_type` (`sample`, `blank`, `sentinel` or `standard`); it changes
  nothing on the instrument and goes into the injection table (`tiled.md`).

## Rules for every plan

- `campaign` and `label`: letters, digits and `-_.`, not starting with `.`;
  `label` at most 24 characters, optional (default `run`). The gateway names
  the run `<label>_<NNN>`, NNN being the campaign's next run number, and
  returns that **tag**: it names the run's log and sidecar, is in the run's
  Tiled metadata, and is how you refer to the run in the journal.
- Gas is set only where a config says so: per entry in `injections`
  (`tools/mfc.md`, on a setup with gas lines). A
  `vial` on a GC with an autosampler (`tools/gc.md`). `plan describe` shows
  every key.
- Before **every** injection the gateway checks the kill switch and whether
  you asked to stop (`plan stop`). Either ends the run there, between
  injections, never inside one; the run is recorded as aborted with the
  reason. Each injection's measured time is in the sidecar (`duration_s`):
  from the check to its data, the GC's oven cooling after it not included.
- **Waiting for the GC.** An injection's data comes back as soon as the GC
  has measured it; the GC then needs a few minutes to be ready again (its
  oven cooling down, and the valve cycle ending where `load_time +
  inject_time` outlasts that, `tools/methods.md`). Each entry waits for that
  first, before its gas, so
  `settle_s` counts from a ready GC. A run's time is still its injections
  plus those waits: use `expected_injection_s`, not `duration_s` alone, for
  estimates. A GC that never gets ready ends the run with `gc_not_ready`.
- **The setup's checks** (`tools/methods.md`) run on every method the run
  names, a library method too: before anything moves, and again before each
  injection, on the method as the GC server reports it then. A method that
  fails one is refused with `method_check`; the detail names the method, the
  check and what is wrong. Refused before an injection, the run is closed as
  aborted and the gas goes back to its safe values. A method that passed
  when the run started and fails before an injection was changed on the GC
  during the run: ask your operator (blocking) before you use it again.

## Afterwards: log, sidecar, data

- `log_path` (`runs/<campaign>/<tag>.log` in the exchange directory): what
  happened, with times -- gas on/off, each injection, the end of the run, and
  on failure the full traceback. You can `tail` it **while the run is going**
  (`plan status` gives the path).
- `sidecar_path` (`.json` next to it): the config, the Bluesky `uid`, one row
  per injection (`method_id`, `row_key`, `run_id`, `duration_s`), the error
  if any.
- The chromatograms are in Tiled under `uid`: `inspect trace --run <uid>`
  (`tools/inspect.md`), then your own Python.

Journal the run when it ends: tag, what you were testing, what came out, what
you concluded. That entry is what you (or a later session) read back.

## Errors

A refusal, or a run that ends badly, comes with a code. **When you get one,
read `tools/plan-errors.md` before you act**: what each code means and what
to do. None of them is something to work around.
