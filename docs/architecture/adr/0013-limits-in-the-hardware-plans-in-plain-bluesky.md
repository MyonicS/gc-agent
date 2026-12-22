# ADR-0013: Limits live in the hardware; plans are plain Bluesky

Accepted 2026-10-08. The IOC as the limit layer: decided 2026-11-12, not built
yet.

## Decision

1. **A setpoint's limits live in the hardware, and the ophyd device mirrors
   them.**
   - **Today, on OPC:** the operator sets each MFC's limits on the HTE
     Control PC (myHTE) to the agent's range, and the device file's
     `limits` mirrors them. The device refuses a value outside them
     (`LimitError`), and a write the HTE rejects raises at once with the
     HTE's status.
   - **Decided, with the IOC:** the
     IOC's records hold the limits (`DRVL`/`DRVH`), ophyd reads them from
     the PVs, and the copy in the device file goes. Still two layers: ophyd
     refuses first, the IOC again.
   - There is no total-flow limit in software. If one is ever needed, it
     goes in the hardware.
2. **The manifest lists the devices and the safe value of each one that can
   be set** (`safe_state`, ADR-0012). The end of every run sets the devices
   that run set back to their safe values; the kill switch, and the runner
   when a run dies, set every device in `safe_state` (ADR-0018).
3. **Plans are plain Bluesky.** What a plan sets, it sets in its own code:
   gas through `plans/_gas.py` (`set_flows`, `off_after`). Its config is its
   own `Config`, nothing composed around it. `injections` takes gas per
   entry, held or pulsed.
4. **No wrapper rewrites a plan's messages.** The check before each injection
   is a plain call inside `RunContext.inject`: a stop the agent asked for,
   the kill switch, the audit line, the injection's start time, then the
   setup's checks on the method as the GC server reports it (ADR-0014). The
   `KillWatcher`, not that call, enforces the kill switch on a running plan:
   it aborts the RunEngine within about a second, whatever the plan does.

## Why

- **Three layers checked the same limits:** the HTE PC on every write, the
  ophyd device, and a gas policy in the gateway once per run. The policy
  added only a narrower range (which a device file can hold), a total-flow
  cap (not a real limit) and the list of lines (which the manifest has).
- **The hardware layer works, once its answer is read.** Tested 2026-10-08 on
  the N2 MFC of the on-line GC (`setups/bran/`): the HTE PC rejects an out-of-limit write with OPC status
  `'Error'` and leaves the setpoint unchanged. The OPC `write()` used to
  discard that status, hiding the rejection; now it raises.
- **Limits are in one place an operator already looks at,** the HTE screen
  (later the IOC), and the hardware refuses every client, notebooks
  included.
- **A plan should be a short piece of ordinary Bluesky code** that reads top
  to bottom. With gas in hooks around each trigger, a plan couldn't see
  where gas was set, and a flow series, where the gas is the variable,
  needed new modes and plumbing.

## Costs

- **A plan that triggers the GC itself**, not through `RunContext.inject`,
  skips `plan stop`, the audit line and the setup's checks before each
  injection. It doesn't skip the kill switch (the `KillWatcher`). Plans are
  reviewed code, and `plans/base.py` says to inject only through
  `RunContext.inject`.
- **Until the IOC, the device files are kept in step with the HTE limits by
  hand.**
- **The IOC is more to set up:** its own PC next to the MFCs, its own guide,
  Channel Access through Docker's bridge network to check.

## Not chosen

- **A gas policy in the gateway, without the hooks:** a third copy of limits
  the hardware enforces anyway, with its own loader, routes and error codes.
- **A latched alarm device per setup** (fed by the kill switch, the HTE's
  error flags, device failures and drift): deferred until the work is
  safety-critical; the IOC is its natural home.
- **An EPICS soft IOC on the lab PC:** less to set up than a PC of its own, but
  the MFCs would have to be cabled to the lab PC, and it would stop with the
  lab PC. On its own PC the IOC keeps working, and a heartbeat (not decided
  yet) could close the gas when the lab PC dies.
