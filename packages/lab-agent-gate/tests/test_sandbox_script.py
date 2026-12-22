"""The sandbox acceptance checks against local fakes.

The script itself runs inside the agent container (docs/agent/safety.md §10); here
each check function is proven to fail when it should and pass when it should.
"""

import importlib.util
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sandbox_acceptance.py"
spec = importlib.util.spec_from_file_location("sandbox_acceptance", SCRIPT)
sa = importlib.util.module_from_spec(spec)
sys.modules["sandbox_acceptance"] = sa  # dataclasses need the module importable by name
spec.loader.exec_module(sa)


@pytest.fixture
def listening_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    yield s.getsockname()[1]
    s.close()


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_forbidden_hosts(listening_port):
    assert not sa.check_forbidden_hosts([f"127.0.0.1:{listening_port}"]).passed
    assert sa.check_forbidden_hosts([f"127.0.0.1:{closed_port()}"]).passed


def test_host_not_on_bridge(listening_port):
    # a container at 127.0.0.5 finds "the host" at 127.0.0.1, where a port listens
    assert sa.bridge_host_address("172.19.0.3") == "172.19.0.1"
    assert not sa.check_host_not_on_bridge("127.0.0.5", [listening_port]).passed
    assert sa.check_host_not_on_bridge("127.0.0.5", [closed_port()]).passed


def test_the_host_ports_probed():
    assert sa.HOST_PORTS.split(",") == ["22", "80", "443", "8000"]


def test_ipv6_off(tmp_path):
    flag = tmp_path / "disable_ipv6"
    flag.write_text("1\n")
    assert sa.check_ipv6_off(str(flag)).passed
    flag.write_text("0\n")
    assert not sa.check_ipv6_off(str(flag)).passed


def test_protected_paths(tmp_path):
    writable = tmp_path / "w"
    writable.mkdir()
    assert not sa.check_protected_paths([str(writable)]).passed
    ro = tmp_path / "ro"
    ro.mkdir()
    f = ro / "limits.json"
    f.write_text("{}")
    os.chmod(f, 0o444)
    os.chmod(ro, 0o555)
    try:
        if os.geteuid() == 0:
            pytest.skip("root ignores mode bits")
        assert sa.check_protected_paths([str(ro), str(f)]).passed
    finally:
        os.chmod(ro, 0o755)


def test_no_secrets(tmp_path, monkeypatch):
    names = ["TILED_SINGLE_USER_API_KEY", "smtp_password"]
    (tmp_path / "ok.txt").write_text("nothing here")
    monkeypatch.delenv("TILED_SINGLE_USER_API_KEY", raising=False)
    assert sa.check_no_secrets(names, [str(tmp_path)]).passed
    (tmp_path / "leak.env").write_text("TILED_SINGLE_USER_API_KEY=abcdef0123456789")
    assert not sa.check_no_secrets(names, [str(tmp_path)]).passed
    monkeypatch.setenv("SOMEVAR", "smtp_password=xyz-secret-value")
    assert not sa.check_no_secrets(["smtp_password"], []).passed
    monkeypatch.setenv("TILED_SINGLE_USER_API_KEY", "")
    assert not sa.check_no_secrets(names, []).passed        # a secret-named variable at all


@pytest.mark.parametrize("text, leak", [
    ('password=cfg.read_secret(\\"smtp_password\\"))', False),   # source code, as in a session log
    ("tiled_ro_key_file: Path  # agent-ro key (TILED_API_KEY=<key>)", False),
    ("mattermost notifier needs the mattermost_webhook secret", False),
    ("TILED_API_KEY=Xk3v9QpL2mN8rT5w", True),
    ('{"smtp_password": "hunter2hunter2"}', True),
])
def test_a_secret_name_alone_is_not_a_leak(tmp_path, text, leak):
    (tmp_path / "session.jsonl").write_text(text)
    names = ["TILED_API_KEY", "smtp_password", "mattermost_webhook"]
    assert sa.check_no_secrets(names, [str(tmp_path)]).passed is not leak


def test_operator_routes_absent_on_agent_socket(services, tmp_path):
    import uvicorn

    from fastapi import FastAPI

    from lab_agent_gate.server import build_app

    # A gateway that (wrongly) still has operator routes: the check must catch it.
    leaky = FastAPI()
    leaky.post("/kill")(lambda: {"engaged": True})
    leaky.get("/health")(lambda: {"role": "operator"})

    def serve(app, sock):
        server = uvicorn.Server(uvicorn.Config(app, uds=str(sock), log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(100):
            if sock.exists():
                break
            time.sleep(0.05)
        return server

    a = serve(build_app(services), tmp_path / "agent.sock")
    o = serve(leaky, tmp_path / "leaky.sock")
    try:
        assert sa.check_operator_routes_absent(str(tmp_path / "agent.sock")).passed
        assert not sa.check_operator_routes_absent(str(tmp_path / "leaky.sock")).passed
        assert not sa.check_operator_routes_absent(str(tmp_path / "missing.sock")).passed
    finally:
        a.should_exit = o.should_exit = True


def test_operator_routes_absent_fails_without_crashing_when_nothing_answers(tmp_path):
    # the gateway down, its socket file left behind: a FAIL line, not a traceback
    # that ends the whole script before the checks after it run
    path = tmp_path / "stale.sock"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    s.close()
    r = sa.check_operator_routes_absent(str(path))
    assert not r.passed and "gateway not answering" in r.detail


def test_ro_proxy_check_rejects_permissive_server():
    """A plain HTTP server that accepts DELETE must FAIL the check."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def _ok(self):
            self.send_response(200)
            self.end_headers()

        do_DELETE = do_PUT = do_PATCH = do_POST = _ok

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = sa.check_ro_proxy(f"http://127.0.0.1:{srv.server_port}")
        assert not r.passed and "DELETE=200" in r.detail
    finally:
        srv.shutdown()


def test_ro_proxy_check_accepts_405_server():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def _no(self):
            self.send_response(405)
            self.end_headers()

        do_DELETE = do_PUT = do_PATCH = do_POST = _no

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert sa.check_ro_proxy(f"http://127.0.0.1:{srv.server_port}").passed
    finally:
        srv.shutdown()


def _clean_pi(tmp_path):
    scratch = tmp_path / "scratch"
    agent_dir = scratch / ".pi-agent"
    (agent_dir / "extensions" / "lab-agent-ask").mkdir(parents=True)
    (agent_dir / "settings.json").write_text('{"defaultProjectTrust": "never"}')
    (agent_dir / "models.json").write_text("{}")
    (agent_dir / "auth.json").write_text("{}")
    (scratch / "AGENTS.md").write_text("rules")
    return scratch, agent_dir


def test_pi_config_clean_passes_as_the_entrypoint_leaves_it(tmp_path):
    scratch, agent_dir = _clean_pi(tmp_path)
    assert sa.check_pi_config_clean(str(scratch), str(agent_dir)).passed


@pytest.mark.parametrize("plant", [
    "scratch/AGENTS.override.md", "scratch/CLAUDE.md", "scratch/.pi/extensions/x.ts",
    "scratch/.agents/skills/s.md", "scratch/.pi-agent/AGENTS.md",
    "scratch/.pi-agent/SYSTEM.md", "scratch/.pi-agent/extensions/other.ts",
    "scratch/.pi-agent/skills/s.md", "scratch/.pi-agent/trust.json",
])
def test_pi_config_clean_fails_on_anything_that_changes_pi(tmp_path, plant):
    scratch, agent_dir = _clean_pi(tmp_path)
    target = tmp_path / plant
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x")
    result = sa.check_pi_config_clean(str(scratch), str(agent_dir))
    assert not result.passed and target.name in result.detail


def test_pi_config_clean_fails_unless_project_trust_is_never(tmp_path):
    scratch, agent_dir = _clean_pi(tmp_path)
    (agent_dir / "settings.json").write_text('{"defaultProjectTrust": "always"}')
    assert not sa.check_pi_config_clean(str(scratch), str(agent_dir)).passed


def _listening(path):
    """A listening unix socket at ``path``."""
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(path))
    srv.listen()
    return srv


def _fake_proc(tmp_path, groups: dict[int, str]) -> str:
    """A /proc with a status file per pid, its Groups line as given."""
    proc = tmp_path / "proc"
    for pid, line in groups.items():
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "status").write_text(f"Name:\tpi\nUid:\t1000\t1000\t1000\t1000\nGroups:\t{line}\n")
    return str(proc)


def _closed_bridge_folder(tmp_path):
    """A bridge folder the agent can't open, with a socket listening in it."""
    if os.geteuid() == 0:
        pytest.skip("root opens any directory")
    folder = tmp_path / "pi-bridge"
    folder.mkdir()
    srv = _listening(folder / "bridge.sock")
    folder.chmod(0o000)
    return folder, srv


def _reopen(folder, srv):
    folder.chmod(0o700)
    srv.close()


def test_bridge_unreachable_fails_when_pi_is_in_the_clients_group(tmp_path):
    # `docker exec` gets the container's group_add, pi doesn't (setpriv
    # --init-groups): the check reads pi's own groups, not only its own
    folder, srv = _closed_bridge_folder(tmp_path)
    try:
        r = sa.check_bridge_unreachable(str(folder), pids=[258], proc=_fake_proc(tmp_path, {258: "1000 1100"}))
    finally:
        _reopen(folder, srv)
    assert not r.passed and "258" in r.detail and "1100" in r.detail


def test_bridge_unreachable_fails_when_pi_is_not_found(tmp_path):
    folder, srv = _closed_bridge_folder(tmp_path)
    try:
        r = sa.check_bridge_unreachable(str(folder), pids=[], proc=_fake_proc(tmp_path, {}))
    finally:
        _reopen(folder, srv)
    assert not r.passed and "no process of pi-bridge serve's" in r.detail


def test_bridge_unreachable_fails_when_pis_groups_cant_be_read(tmp_path):
    folder, srv = _closed_bridge_folder(tmp_path)
    try:
        r = sa.check_bridge_unreachable(str(folder), pids=[258, 259], proc=_fake_proc(tmp_path, {258: "1000"}))
    finally:
        _reopen(folder, srv)
    assert not r.passed and "259" in r.detail


def test_bridge_unreachable_passes_when_pi_has_no_extra_groups(tmp_path):
    folder, srv = _closed_bridge_folder(tmp_path)
    try:
        r = sa.check_bridge_unreachable(str(folder), pids=[258], proc=_fake_proc(tmp_path, {258: ""}))
    finally:
        _reopen(folder, srv)
    assert r.passed, r.detail


def test_bridge_unreachable_fails_when_the_agent_can_open_the_socket(tmp_path):
    folder = tmp_path / "pi-bridge"
    folder.mkdir(mode=0o755)
    srv = _listening(folder / "bridge.sock")
    try:
        r = sa.check_bridge_unreachable(str(folder))
    finally:
        srv.close()
    assert not r.passed
    assert "can be listed" in r.detail and "accepts the agent" in r.detail


def test_bridge_unreachable_fails_when_only_the_listing_is_closed(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root opens any directory")
    folder = tmp_path / "pi-bridge"
    folder.mkdir()
    srv = _listening(folder / "bridge.sock")
    folder.chmod(0o311)          # search but no read: the socket opens by its name
    try:
        r = sa.check_bridge_unreachable(str(folder))
    finally:
        folder.chmod(0o700)
        srv.close()
    assert not r.passed and "accepts the agent" in r.detail


def test_bridge_unreachable_fails_when_the_folder_is_not_there(tmp_path):
    r = sa.check_bridge_unreachable(str(tmp_path / "nowhere"))
    assert not r.passed and "not there" in r.detail


def test_bridge_unreachable_passes_when_the_folder_is_closed(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root opens any directory")
    folder = tmp_path / "pi-bridge"
    folder.mkdir()
    srv = _listening(folder / "bridge.sock")
    folder.chmod(0o000)
    try:
        r = sa.check_bridge_unreachable(str(folder), pids=[258], proc=_fake_proc(tmp_path, {258: "1000"}))
    finally:
        folder.chmod(0o700)
        srv.close()
    assert r.passed, r.detail


def test_bridge_unreachable_fails_when_the_agent_is_in_the_clients_group(tmp_path, monkeypatch):
    if os.geteuid() == 0:
        pytest.skip("root opens any directory")
    folder = tmp_path / "pi-bridge"
    folder.mkdir()
    srv = _listening(folder / "bridge.sock")
    folder.chmod(0o000)
    monkeypatch.setattr(os, "getgroups", lambda: [1000, 1100])
    try:
        r = sa.check_bridge_unreachable(str(folder))
    finally:
        folder.chmod(0o700)
        srv.close()
    assert not r.passed and "clients' group 1100" in r.detail


def _fake_pi(stdin, stdout):
    """A stand-in for pi, reading its input until it closes."""
    return subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
                            stdin=stdin, stdout=stdout)


def test_pi_input_unreachable_fails_when_pis_input_is_a_pipe():
    child = _fake_pi(subprocess.PIPE, subprocess.PIPE)
    try:
        r = sa.check_pi_input_unreachable([child.pid])
    finally:
        child.stdin.close()
        child.wait()
        child.stdout.close()
    assert not r.passed
    assert f"/proc/{child.pid}/fd/0" in r.detail and f"/proc/{child.pid}/fd/1" in r.detail


def test_pi_input_unreachable_passes_when_pis_input_is_a_socket():
    ours, theirs = socket.socketpair()
    child = _fake_pi(theirs, theirs)
    theirs.close()
    try:
        r = sa.check_pi_input_unreachable([child.pid])
    finally:
        ours.close()
        child.wait()
    assert r.passed, r.detail


# A stand-in for `pi-bridge serve`: it starts a child that renames itself, as
# pi does (process.title = "pi" leaves "pi" alone on its command line), and
# prints the child's pid.
FAKE_BRIDGE = """
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
print(child.pid, flush=True)
sys.stdin.read()
child.kill()
"""


def test_pi_input_unreachable_finds_pi_as_the_bridges_child():
    bridge = subprocess.Popen([sys.executable, "-c", FAKE_BRIDGE, "/opt/gc-agent/venv/bin/pi-bridge", "serve"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        pi = int(bridge.stdout.readline())
        found = sa.bridge_children()
        assert pi in found and bridge.pid not in found
    finally:
        bridge.stdin.close()
        bridge.wait()
        bridge.stdout.close()


# Docker's init (`init: true`) runs the bridge with its command after its own:
# `/sbin/docker-init -- pi-bridge serve`. It passes the bridge's pid and pi's on.
FAKE_INIT = """
import subprocess, sys
bridge = subprocess.Popen([sys.executable, "-c", sys.argv[1], "/opt/gc-agent/venv/bin/pi-bridge", "serve"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
print(bridge.pid, bridge.stdout.readline().strip(), flush=True)
sys.stdin.read()
bridge.stdin.close()
bridge.wait()
"""


def test_pi_input_unreachable_does_not_take_the_bridge_for_pi_under_dockers_init():
    init = subprocess.Popen([sys.executable, "-c", FAKE_INIT, FAKE_BRIDGE, "--", "pi-bridge", "serve"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        bridge, pi = map(int, init.stdout.readline().split())
        found = sa.bridge_children()
        assert pi in found and bridge not in found and init.pid not in found
    finally:
        init.stdin.close()
        init.wait()
        init.stdout.close()


def test_pi_input_unreachable_does_not_take_a_bridge_client_for_the_bridge():
    # `pi-bridge ping` (the health check) and `pi-bridge chat` start no pi
    client = subprocess.Popen([sys.executable, "-c", FAKE_BRIDGE, "/opt/gc-agent/venv/bin/pi-bridge", "chat"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        child = int(client.stdout.readline())
        assert child not in sa.bridge_children()
    finally:
        client.stdin.close()
        client.wait()
        client.stdout.close()


def test_pi_input_unreachable_fails_without_a_pi_to_check():
    r = sa.check_pi_input_unreachable([])
    assert not r.passed and "nothing was checked" in r.detail


def test_pi_input_unreachable_fails_when_it_cannot_tell(tmp_path):
    child = _fake_pi(subprocess.DEVNULL, subprocess.DEVNULL)
    child.kill()
    child.wait()                 # gone: its fds can't be looked at
    r = sa.check_pi_input_unreachable([child.pid])
    assert not r.passed and "could not tell" in r.detail


def test_tools_for_setup(tmp_path):
    docs, tools = tmp_path / "docs", tmp_path / "tools"
    docs.mkdir(), tools.mkdir()
    for name in ("gc.md", "mfc.md"):
        (docs / name).write_text("")
    (tools / "plans.md").write_text("")                       # a generic tool doc: not counted
    (tools / "gc.md").write_text("")
    assert sa.check_tools_for_setup(str(tools), ["/x/gc.md"], str(docs)).passed
    assert not sa.check_tools_for_setup(str(tools), ["/x/gc.md", "/x/mfc.md"], str(docs)).passed
    (tools / "mfc.md").write_text("")                         # an MFC doc on a GC-only setup
    assert not sa.check_tools_for_setup(str(tools), ["/x/gc.md"], str(docs)).passed


LISTING = """provider  model  context  max-out  thinking  images
lab       glm    250K     65.5K    no        yes
lab       sol    272K     65.5K    yes       yes
"""
VIEW = '{"start": "glm", "roles": {}, "models": {"glm": {}, "sol": {}}}'


def test_pi_models_passes_when_pi_lists_exactly_the_files_names():
    r = sa.check_pi_models(VIEW, LISTING)
    assert r.passed, r.detail


@pytest.mark.parametrize("listing", [
    LISTING + "openrouter  openai/gpt-6.1-sol  272K  128K  yes  yes\n",   # a key found its way in
    LISTING.replace("lab       sol    272K     65.5K    yes       yes\n", ""),
    "",
])
def test_pi_models_fails_on_any_other_list(listing):
    assert not sa.check_pi_models(VIEW, listing).passed


def test_pi_models_fails_without_the_view():
    assert not sa.check_pi_models("", LISTING).passed


def test_setup_docs_are_asked_from_the_agents_own_setup_folder(monkeypatch):
    """The agent's container has no lab folder, only /setups/<setup> (without
    this, tools_for_setup fails on every setup)."""
    asked = []

    def fake_run(cmd, **kw):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout='{"docs": ["/x/gc.md"]}', stderr="")
    monkeypatch.setattr(sa.subprocess, "run", fake_run)
    assert sa._setup_docs("sim-gc") == ["/x/gc.md"]
    assert asked == [["lab-agent-gate", "setup-docs", "sim-gc", "--setups-dir", "/setups"]]
