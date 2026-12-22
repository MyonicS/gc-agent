# ADR-0018: Each run in its own process, started and watched by the setup's runner

Accepted 2026-11-12, the details 2026-11-13. The runner as a container of its
own: ADR-0019.

## Decision

1. **Three parts per setup, each with one job.**
   - **The API** (`gc-agent serve <setup>`): the gateway's HTTP server on the
     agent's socket. It checks a request (steps 1 to 5 of
     `instrument/runner.py`: the kill switch, the config, the plan offered,
     the plan's own checks, the one-run lock and the tag), writes it down,
     and holds no devices. Restarting it during a run does nothing to the
     run.
   - **The runner** (`gc-agent runner <setup>`): a small loop, always on. It
     starts each plan as a fresh Python process, watches it, and closes the
     gas when something goes wrong. It runs no plan itself.
   - **The run**: that process, one per plan. It builds the devices, checks
     the methods and the limits (steps 6 and 7), runs the plan (8), sets the
     safe values (9), writes the records (10), and ends.
2. **They talk only through files** in the setup's state folder: `plan.json`
   (which run is going on, and its `phase`: `requested`, `starting`,
   `running`, `gc_finishing`, or ended), `plan_request.json` (the checked
   config and the tag, validated again by the run), `KILL` (the kill
   switch) and `runner.lock`, which the runner holds while it is alive.
3. **The agent still hears about a refusal at once.** No runner up: 503
   `runner_not_running`, nothing written. Otherwise the API answers
   "started" only after the run reports `running`, or returns the run's
   refusal; after 100 s it answers "still starting", with the tag.
4. **The run closes the gas; the runner steps in only if it doesn't.**
   - `KILL` during a run: the run's `KillWatcher` aborts within a second,
     sets the safe values and writes `gas_safe_at`. If the run hasn't done
     so 15 s after the runner saw `KILL` (`KILL_DEADLINE_S`), the runner
     ends it and sets the safe values itself.
   - `KILL` with or without a run: the runner sets every device in
     `safe_state` at once, once per engagement (told by the file's time
     stamp). *Amended 2026-12-22; before, only with no run, so gas from an
     earlier run flowed on until the GC's method ended.*
   - A device that doesn't confirm: the runner tries again every 10 s until
     every device confirms, `KILL` is cleared or a new run starts. *Added
     2026-12-22.*
   - A run that dies without finishing: the runner sees its child end, sets
     the safe values, marks the run interrupted, audits and alerts "check
     the gas flows". A runner that starts and finds an unfinished run does
     the same, after ending that process if it is still alive. **A plan is
     never started again by itself.**
   - SIGTERM to the runner: it passes it to the run, which aborts as for
     `KILL`; the runner exits once the run has.
   - The runner dies while the run lives: the run sees each second that its
     parent isn't the process it was started by, and aborts as for `KILL`.
5. **After an abort, the GC finishes its method, and the run waits for its
   raw rows.** Nothing calls the GC's `stop()`. The run writes `gas_safe_at`
   and `phase: gc_finishing`, then waits on the GC trigger's `Status`
   (bounded by the device's own timeout), so the last injection's raw data
   reaches Tiled before the process ends (ADR-0002). A run that has written
   `gas_safe_at` is left alone, however long the GC takes.
6. **Signals.** The RunEngine is on the main thread of its own process. Our
   handler for SIGTERM and SIGINT is installed before the RunEngine is built
   and means "abort as the kill switch does". Bluesky's own Ctrl+C handling,
   which pauses a run and waits for a person, stays off.
7. **A process id is trusted only with its start time** (field 22 of
   `/proc/<pid>/stat`): after a reboot the same number can belong to another
   program.

## Why

- **The run lived exactly as long as the gateway's process.** SIGTERM,
  SIGKILL, running out of memory, a crash or a reboot ended the run at once:
  its cleanup never ran, and the MFCs kept their last setpoint. In Docker
  that becomes routine (`docker stop`, `compose up -d` recreating a
  container, an update, a restart rule), and no fix to the gateway could be
  deployed during a run of several hours.
- **The run's state was already in files** (`plan.json`, `KILL`, the log, the
  sidecar). Only a thread, a shutdown flag and a confirming server lived in
  memory, and those went.
- **The RunEngine on the main thread** of its own process, as Bluesky
  expects, with its own signal handling; and fewer threads to reason about.
- **A run keeps its code:** an update in the middle of a campaign doesn't
  change a run under way.
- **The run closes the gas first** because it holds the devices: on a
  healthy run that takes a second or two. The runner could close it at the
  same time, but two processes writing the same MFCs is more code for the
  rare case of a run that hangs while the OPC link doesn't.
- **The process split needs no Docker,** so it can be tested without it.

## Costs

- **One more process per setup to keep running.** No runner, no runs: the
  agent hears `runner_not_running` and asks the operator.
- **A run that hangs can let gas flow up to 15 s** before the runner steps
  in. When the OPC link itself hangs, neither can close the gas until it
  answers; since 2026-12-22 a call that isn't answered fails after 5 s and
  the runner keeps trying, so the gas is closed once the link is back.
- **SIGTERM to the runner during `gc_finishing`** ends the run without waiting
  for the GC: that injection's raw data is lost, and the sidecar says
  which rows are missing.
- **Recreating the runner by hand during a run aborts the plan:** the gas is
  closed, but the run is lost. `gc-agent up` refuses while a plan runs; only `gc-agent compose` by hand can do it.

## Not chosen

- **Bluesky's queue server:** it runs the RunEngine in a worker process with
  a queue and a history, but loads devices once instead of per run, needs
  Redis, and has its own permission model. The runner reuses what we have.
- **A new container per plan,** started by a service that holds the Docker
  socket: it would give the agent a path, through the gateway, to root on
  the PC, and a run that dies would have to be noticed from outside.
- **The runner closing the gas at once, beside the run:** see "Why". *Changed 2026-12-22 for `KILL`: see point 4.*
