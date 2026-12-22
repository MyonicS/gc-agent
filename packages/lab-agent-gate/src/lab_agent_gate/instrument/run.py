"""The run: one process per plan, started by the setup's runner.

    python -m lab_agent_gate.instrument.run <setup> --lab DIR [--settings DIR]
        --config-dir DIR --state-root DIR

It reads the request ``plan.json`` names, builds the devices, checks the
methods and the limits, runs the plan, sets the safe values and ends
(``runner.execute``, steps 6 to 10). Its settings are folders only: nothing
on its command line names code to load.

**Signals.** The RunEngine is on this process's main thread. Our handler
for SIGTERM and SIGINT is installed first, before the RunEngine is built:
it sets the terminate flag, and the ``KillWatcher`` aborts the plan as for
the kill switch. The flag is also looked at before the RunEngine starts, so
a SIGTERM during steps 6 and 7 refuses the run. Bluesky's own Ctrl+C
handling, which pauses a run and waits for a person, stays off.

**Its runner.** The run remembers its parent (the runner) when it starts.
If its parent changes (the runner died), it aborts as for the kill switch.
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
import sys
from pathlib import Path


def install_signal_handlers() -> threading.Event:
    """SIGTERM and SIGINT set the returned flag instead of ending the process."""
    terminate = threading.Event()

    def on_signal(signum, frame):
        terminate.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    return terminate


def run_process(svc, *, rig_factory, terminate: threading.Event) -> int:
    """Run the request, in this process; 0 if it ended normally, 1 otherwise.

    How it ended is in ``plan.json``, the run's log and its sidecar either way.
    """
    from .runner import execute

    parent = os.getppid()
    try:
        execute(svc, rig_factory=rig_factory, terminate=terminate,
                parent_alive=lambda: os.getppid() == parent)
        return 0
    except BaseException:  # noqa: BLE001 -- recorded by execute; the exit code says it failed
        return 1


def _log_to_stderr() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s"))
    for name in ("lab_agent_gate", "gc_ophyd"):
        logging.getLogger(name).setLevel(logging.INFO)
        logging.getLogger(name).addHandler(handler)


def main(argv: list[str] | None = None) -> int:
    terminate = install_signal_handlers()     # first: from here a SIGTERM is "abort"

    from ..config import GatewayConfig, setup_state_dir
    from ..lab import Lab
    from ..server import build_services
    from .runner import build_rig
    from .runs import RunStatus

    p = argparse.ArgumentParser(prog="lab_agent_gate.instrument.run")
    p.add_argument("setup")
    p.add_argument("--lab", type=Path, required=True, help="the lab folder")
    p.add_argument("--settings", type=Path, default=None,
                   help="the settings in effect (data/<setup>/settings/current), in the containers")
    args = p.parse_args(argv)
    _log_to_stderr()
    lab = Lab(args.lab, args.settings)
    try:
        cfg = GatewayConfig.for_setup(args.setup, lab)
    except Exception as e:  # noqa: BLE001 -- refused, not died: nothing was built or moved
        status = RunStatus(setup_state_dir(args.setup, lab) / "plan.json")
        status.end("setup_unloadable", f"{type(e).__name__}: {e}",
                   phases=("requested", "starting"))
        logging.getLogger("lab_agent_gate.runner").error("the setup does not load: %s", e)
        return 1
    return run_process(build_services(cfg), rig_factory=build_rig, terminate=terminate)


if __name__ == "__main__":
    sys.exit(main())
