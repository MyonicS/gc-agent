"""A scripted stand-in for the run process, for the runner's tests.

    python scripted_run.py <behaviour> <state-dir>

It touches no device: it only writes ``plan.json`` the way a run would, then
behaves as named:

- ``finish``: running, then ended normally.
- ``finish_and_hang``: ended normally, but the process stays.
- ``end_not_safe``: running, then ended without ``gas_safe_at``: a device did
  not confirm its safe value.
- ``hang``: running, then sleeps (SIGTERM ends it, as by default).
- ``ignore_term``: running, ignores SIGTERM, sleeps.
- ``gas_safe_on_kill``: running; once ``KILL`` exists, writes ``gas_safe_at``
  and ``gc_finishing``, then sleeps as a run waiting for a long GC method.
- ``safe_on_term``: running; on SIGTERM writes ``gas_safe_at``, ends as
  ``terminated`` and exits.
- ``finishing_on_term``: ``gc_finishing`` with ``gas_safe_at``; on SIGTERM
  ends as ``terminated`` at once.
"""

import signal
import sys
import threading
import time
from pathlib import Path

from lab_agent_gate.instrument.runs import RunStatus

behaviour, state_dir = sys.argv[1], Path(sys.argv[2])
status = RunStatus(state_dir / "plan.json")


# As in a real run, SIGTERM only sets a flag. A handler that wrote plan.json
# itself would wait for its own lock forever if it interrupted a write.
terminate = threading.Event()

if behaviour == "ignore_term":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if behaviour in ("safe_on_term", "finishing_on_term"):
    signal.signal(signal.SIGTERM, lambda signum, frame: terminate.set())

status.running()
if behaviour in ("finish", "finish_and_hang"):
    status.gas_safe()
    status.finish({"n_injections": 0}, None)
    if behaviour == "finish":
        sys.exit(0)
if behaviour == "end_not_safe":
    status.finish(None, "device_not_safe: check the gas flows", code="device_not_safe")
    sys.exit(1)
if behaviour == "finishing_on_term":
    status.gas_safe()
    status.gc_finishing()
if behaviour == "gas_safe_on_kill":
    while not (state_dir / "KILL").exists():
        time.sleep(0.02)
    status.gas_safe()
    status.gc_finishing()
while not terminate.wait(0.1):
    pass
status.gas_safe()
status.finish(None, "terminated: run aborted: the run was told to stop", code="terminated")
