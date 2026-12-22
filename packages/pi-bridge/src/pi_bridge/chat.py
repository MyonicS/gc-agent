"""`pi-bridge chat`: the terminal chat (chat/chat.ts), started with the
image's Node. It is run as root in the agent's container
(`gc-agent chat <setup>`), where the image's HOME is
the agent's own folder, /scratch. So the chat starts in `/`, with HOME on a
new empty folder only root can open, removed when it ends, and an
environment of a few named variables: it reads nothing the agent can write.

It draws with pi's own components, which is
pi's code in a root process. So Node's permission model fences it in: it
may read only the chat's own files and pi's installed packages, write
nothing, and start no process. Node refuses anything else, /scratch among
it (tests/test_chat_fence.py)."""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from .server import MAX_NAME, short_name

# The chat's TypeScript isn't in pi-bridge's wheel: the image has it under
# /opt/gc-agent at its path in the repo (deployment/Dockerfile sets
# GC_AGENT_FILES); run from a checkout, the checkout has it.
FILES = Path(os.environ.get("GC_AGENT_FILES") or Path(__file__).resolve().parents[4])
CHAT_DIR = FILES / "packages/pi-bridge/chat"
CHAT_SCRIPT = CHAT_DIR / "chat.ts"
# The one file outside its folder the chat imports: the question's shared rules.
ASK_LOGIC = FILES / "packages/lab-agent-gate/pi-extensions/lab-agent-ask/logic.ts"
# pi as it ships in the agent's image (deployment/pi/package-lock.json).
DEFAULT_PI = "/opt/pi/node_modules/@earendil-works/pi-coding-agent"
SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"
# What the chat takes from the caller's environment: the terminal's, nothing else.
PASSED = ("TERM", "COLORTERM", "LANG", "LC_ALL")


def readable(pi: str) -> list[str]:
    """Everything the chat may read: its own files, and the node_modules folder
    pi is installed in (pi and the packages it loads, pi-tui among them)."""
    return [str(CHAT_DIR), str(ASK_LOGIC), str(Path(pi).parents[1])]


def chat_command(socket: str, by: str, pi: str, home: Path, node: str,
                 environ: Mapping[str, str]) -> tuple[list[str], dict[str, str]]:
    """The chat's command line and its whole environment."""
    fence = ["--permission", *(f"--allow-fs-read={path}" for path in readable(pi))]
    argv = [node, *fence, str(CHAT_SCRIPT), "--socket", socket, "--by", by, "--pi", pi]
    env = {"HOME": str(home), "PATH": SAFE_PATH}
    env.update({name: environ[name] for name in PASSED if name in environ})
    return argv, env


def _run(argv: list[str], env: dict[str, str], cwd: str) -> int:
    return subprocess.run(argv, env=env, cwd=cwd).returncode


def run_chat(socket: str, by: str, pi: str, environ: Mapping[str, str] = os.environ) -> int:
    if not short_name(by):
        raise ValueError(f"--by must be a short name: letters, digits, '.-_ ', at most {MAX_NAME}")
    node = shutil.which("node", path=SAFE_PATH)
    if node is None:
        raise ValueError(f"node is not in {SAFE_PATH}")
    with tempfile.TemporaryDirectory(prefix="pi-bridge-chat-") as home:   # made 0700
        argv, env = chat_command(socket, by, pi, Path(home), node, environ)
        return _run(argv, env, cwd="/")
