"""The runner: one per setup, always on (``gc-agent runner <setup>``).

It runs no plan itself. It looks at the setup's state directory every
``POLL_S``, starts each requested run as a fresh process (``run.py``),
watches it, and closes the gas when the run cannot. It talks to the API and
the run only through files: ``plan.json``, ``plan_request.json``, ``KILL``,
and ``runner.lock``, which it holds while it is alive.

What each event leads to:

- **a request** (``requested``): the run's process is started, its id and
  start time recorded (``starting``). A plan is never started again: a run
  that died is ended, not repeated.
- **the run's process ends** without a finished ``plan.json`` (killed, out
  of memory): the safe values are set, the run marked interrupted, audited
  and alerted.
- **``KILL``, a request waiting**: the request is withdrawn and the safe
  values set.
- **``KILL``, a run or none**: every device of the setup's ``safe_state`` is
  set at once, those a run never touched too; once per engagement (the
  ``KILL`` file's time stamp), and once more by a runner that starts with the
  switch engaged.
- **``KILL``, a run going**: the run also aborts and closes the gas it set
  (``gas_safe_at``). If it has not, ``KILL_DEADLINE_S`` after the runner saw
  ``KILL``, the runner ends it and sets the safe values again. A run that has
  reported gas safe is left alone, however long its GC takes.
- **``plan.json`` cannot be read** (cut short by a power cut, say): handled as
  a run that died: the safe values, the alert, the damaged file kept beside a
  new one.
- **SIGTERM or SIGINT to the runner** (``serve``): passed on to the run,
  which aborts as for the kill switch; the runner exits once the run has,
  ending it at ``KILL_DEADLINE_S`` if it has not.
- **the runner starts and finds an unfinished run**: a request is
  withdrawn; a run whose process is still alive is ended first, then
  handled as a run that died. A process id counts only with its start time.

**A device that doesn't confirm its safe value** (the gas control PC silent,
say) is alerted at once, and the runner tries again every ``SAFE_RETRY_S``
until every device confirms, then alerts that too. It stops trying when the
kill switch is cleared or a new run starts. The same goes for a run that ended
by itself without its gas confirmed safe.

The safe values are set through the safe path (``devices.set_safe_state``),
which reads only the setup's devices and their safe values, so a setup
whose checks or limits are broken still has its gas closed.
"""

from __future__ import annotations

import fcntl
import logging
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .gas import GasReader
from .runs import RunStatus

logger = logging.getLogger("lab_agent_gate.runner_loop")

POLL_S = 0.5            # how often the runner looks
KILL_DEADLINE_S = 15.0  # how long a run has to report gas safe after KILL or SIGTERM
END_GRACE_S = 2.0       # after SIGTERM, before SIGKILL, when the runner ends a run
SAFE_RETRY_S = 10.0     # between two tries to set the safe values, until every device confirms
LOCK_WAIT_S = 2.0       # a runner starting while the API looks at the lock waits this long

UNFINISHED = ("starting", "running", "gc_finishing", None)   # None: a plan.json without phase


class RunnerError(Exception):
    pass


# ---- the runner's lock --------------------------------------------------------------------


class RunnerLock:
    """``runner.lock``, held (``flock``, exclusive) while a runner is alive.

    The kernel releases it when the runner's process ends, however it ends.
    The run's process does not inherit it (``close_fds``).
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._file = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a")
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                # The API takes it shared for an instant to look; anything longer is a runner.
                if time.monotonic() > deadline:
                    fh.close()
                    raise RunnerError(f"a runner is already up for this setup "
                                      f"({self.path} is held)") from None
                time.sleep(0.1)
        self._file = fh

    def release(self) -> None:
        if self._file is not None:
            fcntl.flock(self._file, fcntl.LOCK_UN)
            self._file.close()
            self._file = None


def runner_is_up(path: Path) -> bool:
    """Whether a runner holds ``runner.lock``: a shared lock is refused while it does."""
    path = Path(path)
    if not path.exists():
        return False
    with open(path, "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False


# ---- processes: an id counts only with its start time ------------------------------------


def process_start_time(pid: int) -> int | None:
    """When process ``pid`` started (field 22 of ``/proc/<pid>/stat``, in clock
    ticks since boot), or None if there is no such process or it has ended
    (a zombie). After a reboot or a long pause the same id can belong to
    another program; its start time differs."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    fields = text[text.rindex(")") + 2:].split()   # from field 3 on; the name may hold spaces
    if fields[0] == "Z":
        return None
    return int(fields[19])


def _same_process(pid, pid_start) -> bool:
    return pid is not None and pid_start is not None and process_start_time(pid) == pid_start


def _wait_gone(pid: int, pid_start: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while _same_process(pid, pid_start):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _signal(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        pass


# ---- the runner ---------------------------------------------------------------------------


@dataclass
class NotSafe:
    """Devices that have not confirmed their safe value; the runner tries again."""

    failed: dict[str, str]     # the last try's errors, by device
    next_try: float            # time.monotonic()
    kill: bool                 # the kill switch was engaged: clearing it ends the tries
    campaign: str | None = None


class Runner:
    """One setup's runner. ``start()`` takes the lock and handles what the last
    runner left; each ``look()`` does what the files ask for; ``shut_down()``
    is SIGTERM's part. ``command()`` is the run process's command line."""

    def __init__(self, svc, setup_dir: Path, command):
        self.svc = svc
        self.setup_dir = Path(setup_dir)
        self.command = command
        self.status = RunStatus(svc.cfg.plan_status_file)
        self.lock = RunnerLock(svc.cfg.runner_lock_file)
        self.child: subprocess.Popen | None = None
        self.child_tag: str | None = None
        self.kill_seen_at: float | None = None   # when this runner saw KILL during the child's run
        self.safe_for: int | None = None         # the KILL engagement the safe values were set for
        self.not_safe: NotSafe | None = None     # devices to try again

    # -- start and stop --

    def start(self) -> None:
        self.lock.acquire()
        logger.info("runner up for %s", self.setup_dir.name)
        self._recover()

    def close(self) -> None:
        self.lock.release()

    def shut_down(self) -> None:
        """SIGTERM to the runner: pass it on to the run and wait until the run
        has ended, at most ``KILL_DEADLINE_S``; then end it and, if it did not
        finish, set the safe values."""
        if self.child is None:
            return
        logger.warning("shutting down: passing SIGTERM to the run %s", self.child_tag)
        self.child.terminate()
        try:
            self.child.wait(timeout=KILL_DEADLINE_S)
            why = "the run's process ended without finishing after the runner's SIGTERM"
        except subprocess.TimeoutExpired:
            logger.error("the run did not end within %.0f s of SIGTERM; ending it",
                         KILL_DEADLINE_S)
            self._end_child()
            why = f"ended by the runner: still going {KILL_DEADLINE_S:.0f} s after SIGTERM"
        self._child_ended(why)

    # -- one look --

    def look(self) -> None:
        if self.child is not None and self.child.poll() is not None:
            self._child_ended("the run's process ended without finishing")
        state = self._read_state()
        waiting = state.get("running") and state.get("phase") == "requested"
        stamp = self._kill_stamp()
        if stamp is None:
            self.kill_seen_at = None
            if self.not_safe is not None and self.not_safe.kill:
                logger.warning("the kill switch was cleared with %s not confirmed safe; "
                               "no more tries", sorted(self.not_safe.failed))
                self.not_safe = None
            if waiting and self.child is None:
                self.not_safe = None          # the run sets its own flows from here on
                self._start_run(state)
            else:
                self._try_again()
            return

        # The kill switch is engaged.
        if self.child is not None and self.kill_seen_at is None:
            self.kill_seen_at = time.monotonic()      # the run's own time to close its gas
        if waiting and self.child is None:
            self._withdraw("kill_switch", "the kill switch was engaged before the run started")
        if self.safe_for != stamp:
            self.safe_for = stamp
            self._safe_for_kill()
            return                                    # it may have taken a while: look again
        self._try_again()
        if self.child is not None:
            self._end_unless_safe(state)

    def _read_state(self) -> dict:
        """``plan.json``; one that cannot be read is handled first (``_damaged``)."""
        try:
            return self.status.read()
        except ValueError as e:
            self._damaged(e)
            return self.status.read()

    def _kill_stamp(self) -> int | None:
        """The engaged ``KILL``'s time stamp, which tells one engagement from the next."""
        try:
            return self.svc.cfg.kill_file.stat().st_mtime_ns
        except FileNotFoundError:
            return None

    def _safe_for_kill(self) -> None:
        """Every device of ``safe_state``, with or without a run: gas left on by
        an earlier run or by hand is closed too. A run closes what it set
        itself at the same time; both write the same values."""
        done, failed = self._set_safe_values()
        self.svc.audit.append("runner.safe_state", role="runner",
                              args={"why": "kill switch", "devices": done},
                              result={"failed": failed})
        if failed:
            self.svc.notifier.alert("device_not_safe",
                                    f"kill switch: check {sorted(failed)} by hand")

    def _end_unless_safe(self, state: dict) -> None:
        """The kill switch and a run's process: end it after ``KILL_DEADLINE_S``,
        unless the run is going on with its gas closed, waiting for its GC."""
        if state.get("running") and state.get("gas_safe_at"):
            return
        if time.monotonic() - self.kill_seen_at < KILL_DEADLINE_S:
            return
        logger.error("the run %s has not reported gas safe %.0f s after the kill switch, or "
                     "has ended and its process has not; ending it", self.child_tag, KILL_DEADLINE_S)
        self._end_child()
        self._child_ended(f"ended by the runner: no gas safe {KILL_DEADLINE_S:.0f} s after "
                          "the kill switch")

    # -- the run's process --

    def _start_run(self, state: dict) -> None:
        tag = state.get("tag")
        try:
            # close_fds (the default): the run does not inherit runner.lock.
            child = subprocess.Popen(self.command(), close_fds=True)
        except OSError as e:
            logger.error("could not start the run %s: %s", tag, e)
            self._withdraw("run_not_started", f"the runner could not start the run: {e}")
            return
        self.child, self.child_tag, self.kill_seen_at = child, tag, None
        self.status.starting(tag, child.pid, process_start_time(child.pid))
        logger.info("run %s started, process %d", tag, child.pid)
        self.svc.audit.append("plan.process", role="runner", campaign=state.get("campaign"),
                              args={"tag": tag, "pid": child.pid})

    def _end_child(self) -> None:
        """SIGTERM, then SIGKILL after ``END_GRACE_S``."""
        self.child.terminate()
        try:
            self.child.wait(timeout=END_GRACE_S)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()

    def _child_ended(self, why: str) -> None:
        code, tag = self.child.returncode, self.child_tag
        self.child, self.child_tag, self.kill_seen_at = None, None, None
        state = self._read_state()
        if state.get("running") and state.get("tag") == tag:
            self._run_died(state, f"{why} (exit {code})")
            return
        logger.info("run %s ended (exit %s)", tag, code)
        if state.get("tag") == tag and state.get("running_since") and not state.get("gas_safe_at"):
            # It has alerted "check by hand" itself; the runner takes over from here.
            logger.warning("run %s ended without its gas confirmed safe", tag)
            self.not_safe = NotSafe(failed={}, next_try=time.monotonic(),
                                    kill=self._kill_stamp() is not None,
                                    campaign=state.get("campaign"))

    # -- what the last runner left --

    def _recover(self) -> None:
        state = self._read_state()
        if not state.get("running"):
            return
        if state.get("phase") == "requested":
            # No process was started and nothing moved.
            self._withdraw("runner_restarted", "the runner restarted before it started the "
                                               "run; nothing was done; ask again")
            return
        pid, pid_start = state.get("pid"), state.get("pid_start")
        if _same_process(pid, pid_start):
            logger.warning("the run %s (process %d) outlived its runner; ending it",
                           state.get("tag"), pid)
            _signal(pid, signal.SIGTERM)
            if not _wait_gone(pid, pid_start, KILL_DEADLINE_S):
                _signal(pid, signal.SIGKILL)
                _wait_gone(pid, pid_start, 5.0)
        self._run_died(state, "the runner restarted during the run")

    # -- closing the gas --

    def _withdraw(self, code: str, detail: str) -> None:
        state = self.status.end(code, detail, phases=("requested",))
        if state is not None:
            logger.warning("request %s withdrawn: %s", state.get("tag"), detail)
            self.svc.audit.append("plan.withdrawn", role="runner", campaign=state.get("campaign"),
                                  args={"tag": state.get("tag")},
                                  result={"code": code, "detail": detail})

    def _set_safe_values(self, campaign: str | None = None) -> tuple[list[str], dict[str, str]]:
        """Every device of the setup's ``safe_state`` to its safe value. Never
        raises. If one doesn't confirm, ``_try_again`` goes on from here."""
        from . import devices

        try:
            done, failed = devices.set_safe_state(self.setup_dir)
        except Exception as e:  # noqa: BLE001 -- setup.yaml unreadable: say so, go on
            logger.error("no safe values set: %s", e)
            done, failed = [], {"setup.yaml": f"{type(e).__name__}: {e}"}
        self.not_safe = NotSafe(failed=failed, next_try=time.monotonic() + SAFE_RETRY_S,
                                kill=self._kill_stamp() is not None,
                                campaign=campaign) if failed else None
        return done, failed

    def _try_again(self) -> None:
        """The safe values once more, if a device has not confirmed its own and
        ``SAFE_RETRY_S`` has passed. Alerts and audits only the success."""
        before = self.not_safe
        if before is None or time.monotonic() < before.next_try:
            return
        done, failed = self._set_safe_values(before.campaign)
        if failed:
            if sorted(failed) != sorted(before.failed):
                logger.error("still not at their safe values: %s", failed)
            return
        logger.warning("now at their safe values: %s", ", ".join(done))
        self.svc.audit.append("runner.safe_state", role="runner", campaign=before.campaign,
                              args={"why": "tried again", "devices": done}, result={"failed": {}})
        self.svc.notifier.alert("device_safe", f"now at their safe values: {done}",
                                campaign=before.campaign)

    def _run_died(self, state: dict, why: str) -> None:
        """A run that did not finish: the safe values, then the mark, the audit, the alert."""
        done, failed = self._set_safe_values(state.get("campaign"))
        tag = state.get("tag")
        self.status.end("interrupted", f"{why}; the runner set the safe values",
                        phases=UNFINISHED)
        # The instruction first: an alert is cut to notify.MAX_REASON characters.
        if failed:
            detail = (f"check the gas flows: {sorted(failed)} not at their safe values; "
                      f"{tag}: {why}")
        else:
            detail = f"check the gas flows: {tag} did not finish ({why}); safe values set"
        logger.error("%s", detail)
        self.svc.audit.append("plan.interrupted", role="runner", campaign=state.get("campaign"),
                              args={"plan": state.get("plan"), "tag": tag},
                              result={"why": why, "set": done, "failed": failed})
        self.svc.notifier.alert("run_interrupted", detail, campaign=state.get("campaign"))

    def _damaged(self, error: ValueError) -> None:
        """``plan.json`` cannot be read, so nobody knows what ran or what it set:
        the safe values first, then a new ``plan.json``, the audit, the alert."""
        logger.error("plan.json cannot be read: %s", error)
        tag = self.child_tag
        if self.child is not None:
            self._end_child()
            self.child, self.child_tag, self.kill_seen_at = None, None, None
        done, failed = self._set_safe_values()
        kept = self.status.replace_damaged(f"plan.json could not be read ({error}); the runner "
                                           "set the safe values")
        self.svc.audit.append("plan.interrupted", role="runner", args={"tag": tag},
                              result={"why": f"plan.json could not be read: {error}",
                                      "kept": kept, "set": done, "failed": failed})
        detail = (f"check the gas flows: {sorted(failed)} not at their safe values; "
                  "plan.json was damaged" if failed else
                  "check the gas flows: plan.json was damaged; safe values set")
        self.svc.notifier.alert("run_interrupted", detail)


def serve(runner: Runner) -> int:
    """The runner in the foreground until SIGTERM or SIGINT, which it passes on
    to a run that is going (``Runner.shut_down``)."""
    stop = threading.Event()

    def on_signal(signum, frame):
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        runner.start()
    except RunnerError as e:
        logger.error("%s", e)
        return 1
    # the flows for the lab page, read only, in a thread of their own (gas.py)
    GasReader(runner.setup_dir, runner.svc.cfg.state_dir / "gas.json").start(stop)
    try:
        while not stop.is_set():
            runner.look()
            stop.wait(POLL_S)
        runner.shut_down()
    finally:
        runner.close()
    return 0
