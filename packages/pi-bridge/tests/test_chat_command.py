"""`pi-bridge chat`: the terminal chat runs as root in the agent's container,
so it is started where it reads nothing the agent can write."""

import os
import stat
from pathlib import Path

import pytest

from pi_bridge import chat

# The agent service's environment, as compose and the image set it, and a
# few things the agent's own shell might leave in a root's environment.
AGENT_ENV = {
    "HOME": "/scratch", "PATH": "/opt/gc-agent/venv/bin:/usr/local/bin:/usr/bin:/bin",
    "PI_CODING_AGENT_DIR": "/scratch/.pi-agent", "NODE_OPTIONS": "--require /scratch/x.js",
    "NODE_PATH": "/scratch/node_modules", "LAB_AGENT_GATE_SCRATCH": "/scratch",
    "PI_TUI_WRITE_LOG": "/scratch/log", "TERM": "xterm-256color", "COLORTERM": "truecolor",
    "LANG": "C.UTF-8",
}


def test_the_chat_is_given_a_new_home_a_short_environment_and_a_fence(tmp_path):
    home = tmp_path / "home"
    pi = "/opt/pi/node_modules/@earendil-works/pi-coding-agent"
    argv, env = chat.chat_command(socket="/run/pi-bridge/bridge.sock", by="Anna", home=home, pi=pi,
                                  node="/usr/local/bin/node", environ=AGENT_ENV)
    assert argv == ["/usr/local/bin/node", "--permission",
                    f"--allow-fs-read={chat.CHAT_DIR}", f"--allow-fs-read={chat.ASK_LOGIC}",
                    "--allow-fs-read=/opt/pi/node_modules",
                    str(chat.CHAT_SCRIPT), "--socket", "/run/pi-bridge/bridge.sock", "--by", "Anna", "--pi", pi]
    assert env == {"HOME": str(home), "PATH": chat.SAFE_PATH, "TERM": "xterm-256color",
                   "COLORTERM": "truecolor", "LANG": "C.UTF-8"}


def test_the_new_home_is_empty_and_roots_alone(monkeypatch):
    seen = {}

    def run(argv, env, cwd):
        home = Path(env["HOME"])
        seen.update(cwd=cwd, home=home, entries=list(home.iterdir()),
                    mode=stat.S_IMODE(os.lstat(home).st_mode), uid=os.lstat(home).st_uid)
        return 0

    monkeypatch.setattr(chat, "_run", run)
    monkeypatch.setattr(chat.shutil, "which", lambda name, path=None: "/usr/local/bin/node")
    assert chat.run_chat("/run/pi-bridge/bridge.sock", "Anna", chat.DEFAULT_PI, AGENT_ENV) == 0
    assert seen["cwd"] == "/"
    assert seen["entries"] == []
    assert seen["mode"] == 0o700
    assert seen["uid"] == os.geteuid()
    assert not seen["home"].exists()         # removed when the chat ends


@pytest.mark.parametrize("by", ["", "x" * 41, "Anna\x1b]0;t", "a/b", "Anna\n"])
def test_who_answers_must_be_a_short_name(by):
    with pytest.raises(ValueError, match="short name"):
        chat.run_chat("/run/pi-bridge/bridge.sock", by, chat.DEFAULT_PI, AGENT_ENV)


def test_the_chat_script_is_in_the_package():
    assert chat.CHAT_SCRIPT.is_file()
    assert chat.CHAT_SCRIPT.with_name("logic.ts").is_file()
    assert chat.CHAT_SCRIPT.with_name("draw.ts").is_file()
    assert chat.ASK_LOGIC.is_file()
