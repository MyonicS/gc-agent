"""The fence around pi's code in the root chat.

`pi-bridge chat` runs as root and draws with pi's own components, so pi's
code must read nothing the agent can write. Two layers, each shown here with
canary files in a fake /scratch and in the places pi reads its settings
from (HOME's `.pi/agent/`):

- Node's permission model, with the chat's own flags (chat.chat_command):
  reading a canary is refused by Node.
- Nothing in the chat asks pi to read: a session drawn through every
  component the chat uses asks for no path but pi's own installed files.

And a control, so a pass means something: pi's own edit renderer, which the
chat fences, does ask for the canary, and the hook sees it and Node refuses
it.

Runs against this PC's pi at the image's version (deployment/pi), skipped
otherwise: pi's components are not a stable API.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pi_bridge import chat
from test_real_pi import image_version, pi_package as find_pi

FENCE_SCRIPT = chat.CHAT_DIR / "test" / "fence.ts"
SETTINGS = ("settings.json", "keybindings.json", "models.json", "auth.json", "themes/dark.json")


@pytest.fixture(scope="module")
def pi_package() -> Path:
    """This PC's pi, at the image's version (as test_real_pi.py finds it)."""
    package = find_pi()
    if package is None:
        pytest.skip("pi is not installed here (set PI_PACKAGE to its package folder)")
    version = json.loads((package / "package.json").read_text())["version"]
    if version != image_version():
        pytest.skip(f"pi here is {version}, the agent's image has {image_version()}")
    return package


@pytest.fixture(scope="module")
def drawn(pi_package: Path, tmp_path_factory) -> dict:
    root = tmp_path_factory.mktemp("fence")
    scratch = root / "scratch"
    for name in ("campaigns/c1/canary.md", "campaigns/c1/spec.md", "plot.png", "sessions/c1/a.jsonl",
                 ".pi/agent/settings.json", "AGENTS.md"):
        (scratch / name).parent.mkdir(parents=True, exist_ok=True)
        (scratch / name).write_text("canary\n")
    home = root / "home"
    for name in SETTINGS:
        (home / ".pi/agent" / name).parent.mkdir(parents=True, exist_ok=True)
        (home / ".pi/agent" / name).write_text("{}\n")
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed here")

    argv, env = chat.chat_command(socket="/run/pi-bridge/bridge.sock", by="Anna", pi=str(pi_package),
                                  home=home, node=node, environ={"TERM": "xterm-256color"})
    flags = argv[1:argv.index(str(chat.CHAT_SCRIPT))]
    done = subprocess.run([node, *flags, str(FENCE_SCRIPT), str(scratch), str(pi_package)],
                          env=env, cwd="/", capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    out.update(scratch=str(scratch), home=str(home), canary=str(scratch / "campaigns/c1/canary.md"))
    return out


def test_the_chat_runs_with_nodes_permission_model(pi_package):
    argv, _ = chat.chat_command(socket="/s", by="Anna", pi=str(pi_package), home=Path("/h"),
                                node="node", environ={})
    flags = argv[1:argv.index(str(chat.CHAT_SCRIPT))]
    assert flags[0] == "--permission"
    assert sorted(flags[1:]) == sorted(f"--allow-fs-read={p}" for p in chat.readable(str(pi_package)))
    assert not any(f.startswith(("--allow-fs-write", "--allow-child-process", "--allow-worker", "--allow-addons"))
                   for f in flags)


def test_the_session_was_drawn(drawn):
    rows = re.sub(r"\x1b\[[0-9;]*m", "", drawn["rows"])        # pi's colours
    for seen in ("Plan", "canary's text", "bird", "+1 b", "analyze 1", "review 1", "running", "failed",
                 "Go on", "[compaction]", "ctrl+o to expand", "Look at", "Agent, "):
        assert seen in rows, seen
    assert drawn["footer"].startswith("context: after compaction")


def test_drawing_asks_for_no_path_in_scratch_or_home(drawn):
    asked = drawn["session"]
    assert not [a for a in asked if drawn["scratch"] in a or "/scratch" in a], asked
    assert not [a for a in asked if drawn["home"] in a], asked


def test_pi_reads_nothing_but_its_own_files(drawn, pi_package):
    allowed = tuple(chat.readable(str(pi_package)))
    paths = [a.split(" ", 1)[1].removeprefix("file://") for a in drawn["loaded"] + drawn["session"]]
    outside = [p for p in paths if not p.startswith(allowed)]
    assert outside == []


def test_control_pis_own_edit_preview_asks_for_the_file_and_node_refuses(drawn):
    assert any(drawn["canary"] in a for a in drawn["control"]), drawn["control"]
    assert "ERR_ACCESS_DENIED" in drawn["controlRows"]


def test_control_reading_the_canary_is_refused(drawn):
    assert drawn["direct"] == "ERR_ACCESS_DENIED"
