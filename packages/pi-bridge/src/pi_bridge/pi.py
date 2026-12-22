"""Starting pi: its command line in the agent container, and the process,
with its input and output on a socketpair.

Why a socketpair and not pipes: the agent's commands run as pi's own uid, so they can open
`/proc/<pi>/fd/0`. For a pipe that gives a second writer into pi's input,
and the agent could answer its own question with one `echo`. A socket can't
be opened through /proc (ENXIO). pi's tools start the agent's commands with
their stdin ignored or a fresh pipe (pi 1.1.0 and 1.5.2, core/tools/bash.js), so the
socket isn't handed down either. `pi_input_unreachable` in the acceptance
checks tests it in the container.
"""

import asyncio
import json
import os
import re
import signal
import socket
import sys
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

# The longest line read from pi or a client (pi's records carry whole
# messages, images included); a longer one is dropped whole.
MAX_LINE = 32 * 1024 * 1024
# After pi's output ends: how long pi has to exit before its group is killed,
# and how long its exit is then waited for (PiProcess.ended).
EXIT_WAIT_S = 2.0

# Leaving root: the uid change clears every capability (the bounding set
# stays SETUID/SETGID, which gives nothing back under no-new-privileges).
AS_AGENT = ["setpriv", "--reuid=agent", "--regid=agent", "--init-groups", "--inh-caps=-all"]
# Into the agent's folder as the agent, after the uid change: root here can't
# enter a folder the agent closed (no CAP_DAC_OVERRIDE), so root starts in /.
IN_SCRATCH = ["env", "-C", "/scratch"]

# GC-agent's files in the image that aren't Python (deployment/Dockerfile): the
# agent's instructions (a link to lab-agent-gate's package data) and prepare_pi.sh.
FILES = Path("/opt/gc-agent")
SKILLS = FILES / "agent-instructions/skills"
# The setup's own folder, from the lab folder, bound read only (deployment/compose.yaml).
SETUPS = Path("/setups")
# What is known about retention, widths, scoring and choosing runs: for every setup.
KNOWLEDGE = ["gc-retention-models", "gc-resolution", "gc-scoring", "gc-experiment-design"]

SETUP_NAME = re.compile(r"[a-z0-9-]+")                       # lab_agent_gate.manifest's
CAMPAIGN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")  # one folder name


@dataclass(frozen=True)
class Command:
    """How to start pi once. `signal_as` is put before a command to run it
    as pi's own user, for killing pi's process group: root in the agent's
    container has no CAP_KILL, so it can't signal pi itself. Empty: the
    bridge signals pi directly."""
    argv: list[str]
    env: dict[str, str]
    cwd: str
    signal_as: list[str] = field(default_factory=list)


# Kills the process group given as its argument, as whoever runs it; a group
# already gone is no failure. Run with signal_as before it (PiProcess.kill).
KILL_GROUP = """\
import os, signal, sys
try:
    os.killpg(int(sys.argv[1]), signal.SIGKILL)
except ProcessLookupError:
    pass
"""


# Kills every process its user may signal but itself (kill(-1)), as whoever
# runs it. Run as the agent at a campaign switch (kill_agent_processes).
KILL_EVERY = """\
import os, signal
try:
    os.kill(-1, signal.SIGKILL)
except ProcessLookupError:
    pass
"""


async def kill_agent_processes(signal_as: list[str] = AS_AGENT) -> None:
    """Every process of the agent's user in this container, killed as the
    agent, at a campaign switch: a command the agent left running belongs to
    the old campaign. The container has
    its own process namespace, so uid 1000 in another container is never
    reached. A kill that fails is logged; the switch goes on, pi having
    stopped already."""
    killer = await asyncio.create_subprocess_exec(
        *signal_as, sys.executable, "-I", "-c", KILL_EVERY,
        cwd="/", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL)
    code = await killer.wait()
    if code != 0:
        print(f"pi-bridge: could not kill the agent's processes: exit {code}", file=sys.stderr, flush=True)


def sessions_dir(campaign: str) -> Path:
    """The campaign's pi sessions, one file each."""
    return Path("/scratch/sessions") / campaign


def pi_argv(campaign: str, instrument: str, strategies: list[str]) -> list[str]:
    """pi's command line, in RPC mode.

    pi continues the campaign's most recently used session (-c), so a session
    started with /new is the one a restart lands in. No --model: a continued
    session keeps the model it was last switched to, a new one starts on
    models.toml's start model (settings.json's defaultModel). The skills are
    read only: the GC's description from the setup's folder (/setups), the
    campaign's core, each strategy the setup names and the knowledge every
    setup gets from the image; --no-skills: nothing in /scratch becomes one.
    """
    skills = [str(SETUPS / instrument / "gc"), str(SKILLS / "method-development"),
              *strategies, *(str(SKILLS / k) for k in KNOWLEDGE)]
    return [*AS_AGENT, *IN_SCRATCH, "pi", "--session-dir", str(sessions_dir(campaign)), "-c", "--no-skills",
            *(a for s in skills for a in ("--skill", s)), "--mode", "rpc"]


async def run_as_given(argv: list[str], env: Mapping[str, str]) -> str:
    """Run a preparation step; its stdout, or ValueError if it fails. Its
    stderr goes to the bridge's log."""
    proc = await asyncio.create_subprocess_exec(*argv, env=dict(env), cwd="/",
                                                stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE)
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        raise ValueError(f"{' '.join(argv)} exited with {proc.returncode}")
    return out.decode()


async def container_command(campaign: str, instrument: str, env: Mapping[str, str],
                            run: Callable[[list[str], Mapping[str, str]], Awaitable[str]] = run_as_given,
                            ) -> Command:
    """Prepare pi for `campaign` and give its command line. Called before
    every start of pi, so a switch can start pi on another campaign.

    As the agent: `prepare_pi.sh` rebuilds pi's config and instructions from
    the image (root here can't write to /scratch: no CAP_DAC_OVERRIDE), and
    `lab-agent-gate setup-docs` names the setup's strategies.
    """
    if not CAMPAIGN_NAME.fullmatch(campaign):
        raise ValueError(f"the campaign must be a folder name, not {campaign!r}")
    if not SETUP_NAME.fullmatch(instrument):
        raise ValueError(f"the setup must be a directory name, not {instrument!r}")
    env = {**env,
           "LAB_AGENT_GATE_CAMPAIGN": campaign,
           # the campaign's own working folder (prepare_pi.sh makes it); pi and
           # its analysts inherit the variable
           "LAB_AGENT_GATE_CAMPAIGN_DIR": f"/scratch/campaigns/{campaign}",
           # a model with cache = "1h" in models.toml gets the hour (pi_config.py)
           "PI_CACHE_RETENTION": "long"}
    await run([*AS_AGENT, *IN_SCRATCH, str(FILES / "deployment/prepare_pi.sh")], env)
    docs = json.loads(await run([*AS_AGENT, *IN_SCRATCH, "lab-agent-gate", "setup-docs", instrument,
                                 "--setups-dir", str(SETUPS)], env))
    return Command(argv=pi_argv(campaign, instrument, docs["strategies"]), env=env, cwd="/",
                   signal_as=AS_AGENT)


class Lines:
    """JSON lines from a stream, split on LF only: not on U+2028 or U+2029,
    which are valid inside JSON strings (pi's docs/rpc.md, "Framing"). An
    optional CR before the LF is dropped. A line longer than `limit` is
    dropped whole."""

    def __init__(self, reader: asyncio.StreamReader, limit: int = MAX_LINE):
        self.reader = reader
        self.limit = limit
        self.buffer = bytearray()
        self.scanned = 0          # no LF in buffer[:scanned]
        self.skipping = False     # inside a line that was too long

    async def next(self) -> bytes | None:
        """The next line, or None at the end of the stream."""
        while True:
            i = self.buffer.find(b"\n", self.scanned)
            if i >= 0:
                line = bytes(self.buffer[:i])
                del self.buffer[:i + 1]
                self.scanned = 0
                if self.skipping:
                    self.skipping = False
                    continue
                return line.removesuffix(b"\r")
            self.scanned = len(self.buffer)
            if len(self.buffer) > self.limit:
                print(f"pi-bridge: a line over {self.limit} bytes, dropped", file=sys.stderr)
                self.buffer.clear()
                self.scanned = 0
                self.skipping = True
            chunk = await self.reader.read(1 << 16)
            if not chunk:
                return None
            self.buffer += chunk


def encode(record: dict) -> bytes:
    """One JSON line. Non-ASCII stays as it is, as pi writes it."""
    return json.dumps(record, ensure_ascii=False).encode() + b"\n"


def exit_line(code: int | None) -> str:
    """How pi ended, for the log and the clients: its exit code, or the signal that killed it."""
    if code is None:
        return "pi's output ended, pi still running"
    if code < 0:
        try:
            return f"pi was killed by {signal.Signals(-code).name}"
        except ValueError:
            return f"pi was killed by signal {-code}"
    return f"pi exited with {code}"


class PiProcess:
    """One running pi: its records in and out on a socketpair, its stderr to
    the bridge's log (the last lines kept, for the error when it dies), in
    its own process group."""

    def __init__(self, proc: asyncio.subprocess.Process, reader: asyncio.StreamReader,
                 writer: asyncio.StreamWriter, signal_as: list[str]):
        self.proc = proc
        self.signal_as = signal_as
        self.lines = Lines(reader)
        self.writer = writer
        self.stderr_tail: deque[str] = deque(maxlen=20)
        self.stderr_done = asyncio.create_task(self._read_stderr())

    @classmethod
    async def start(cls, cmd: Command) -> "PiProcess":
        ours, theirs = socket.socketpair()
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd.argv, stdin=theirs, stdout=theirs, stderr=asyncio.subprocess.PIPE,
                env=cmd.env, cwd=cmd.cwd, start_new_session=True)
        except BaseException:
            ours.close()
            raise
        finally:
            theirs.close()
        reader, writer = await asyncio.open_unix_connection(sock=ours)
        return cls(proc, reader, writer, cmd.signal_as)

    async def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        async for raw in self.proc.stderr:
            line = raw.decode(errors="replace").rstrip("\n")
            self.stderr_tail.append(line)
            print(f"pi: {line}", file=sys.stderr, flush=True)

    async def write(self, data: bytes) -> None:
        self.writer.write(data)
        await self.writer.drain()

    async def ended(self) -> str:
        """After pi's output ended: what pi left running in its group killed,
        and how pi ended, with the tail of its stderr.

        Nothing here waits for ever. Process.wait() also waits for pi's
        stderr to close, and something pi left running can hold it open; so
        pi gets EXIT_WAIT_S to exit by itself, then its group is killed, then
        EXIT_WAIT_S again."""
        await self._settle()
        await self.kill()
        await self._settle()
        if not self.stderr_done.done():
            self.stderr_done.cancel()   # held open by something outside pi's group
        self.writer.close()
        code = self.proc.returncode
        tail = "\n".join(self.stderr_tail)
        return exit_line(code) + (f":\n{tail}" if tail else "")

    async def _settle(self) -> None:
        """Wait up to EXIT_WAIT_S for pi to exit and its stderr to end."""
        both = asyncio.gather(self.proc.wait(), self.stderr_done)
        try:
            await asyncio.wait_for(asyncio.shield(both), EXIT_WAIT_S)
        except TimeoutError:
            pass

    def close_input(self) -> None:
        """pi's orderly shutdown (docs/rpc.md, "Shutdown")."""
        if self.writer.can_write_eof():
            try:
                self.writer.write_eof()
            except OSError:
                pass

    async def kill(self) -> None:
        """pi and everything it started in its group (pi leads it: its own
        session). As pi's own user when the Command says so (signal_as),
        directly otherwise. A kill that fails is logged; the container's stop
        ends what is left."""
        group = self.proc.pid
        if not self.signal_as:
            try:
                os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                print(f"pi-bridge: could not kill pi's process group {group}: not allowed",
                      file=sys.stderr, flush=True)
            return
        killer = await asyncio.create_subprocess_exec(
            *self.signal_as, sys.executable, "-I", "-c", KILL_GROUP, str(group),
            cwd="/", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL)
        code = await killer.wait()
        if code != 0:
            print(f"pi-bridge: could not kill pi's process group {group} as pi's user: exit {code}",
                  file=sys.stderr, flush=True)
