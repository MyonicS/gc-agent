"""The setup's Tiled keys: the key job (deployment/tiled/make_keys.py) and
Tiled's start (deployment/tiled/start.sh).

Test 1 runs the job against a fake Tiled: its admin routes through an httpx
transport, its key checks through `check_keys.py`'s functions replaced. Test
2 runs it against a real multi-user Tiled (`tiled serve config`, offline, in a
temporary folder) and is slow: `uv run pytest -m slow`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[3]
TILED_DIR = REPO / "deployment" / "tiled"
URI = "http://tiled:8000"
PASSWORD = "admin-password-for-the-test"


def load_make_keys():
    sys.path.insert(0, str(TILED_DIR))   # make_keys imports check_keys from its own folder
    try:
        spec = importlib.util.spec_from_file_location("make_keys", TILED_DIR / "make_keys.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(TILED_DIR))


make_keys = load_make_keys()
check_keys = make_keys.check_keys


# ---- test 1: the job's logic, against a fake Tiled ------------------------------------------


class FakeTiled:
    """Tiled's admin routes as make_keys calls them, and the answers of
    check_keys' functions for the keys it has issued."""

    def __init__(self, password: str = PASSWORD):
        self.password = password
        self.admin_calls: list[str] = []
        self.principals: list[str] = []
        self.keys: dict[str, list[str]] = {}     # secret -> scopes
        self.refused: set[str] = set()
        self.nodes: list[str] = []
        self.logged_out = False

    # the admin routes
    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.admin_calls.append(f"{request.method} {path}")
        if request.method == "GET" and path == "/api/v1/":
            return httpx.Response(200, json={"authentication": {"providers": [
                {"provider": "local", "mode": "internal",
                 "links": {"auth_endpoint": f"{URI}/api/v1/auth/provider/local/token"}}]}})
        if path == "/api/v1/auth/provider/local/token":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            if form.get("username") != "admin" or form.get("password") != self.password:
                return httpx.Response(401, json={"detail": "Incorrect username or password"})
            return httpx.Response(200, json={"access_token": "access-1", "refresh_token": "refresh-1"})
        if path == "/api/v1/auth/session/revoke":
            assert json.loads(request.content) == {"refresh_token": "refresh-1"}
            self.logged_out = True
            return httpx.Response(204)
        assert request.headers.get("authorization") == "Bearer access-1", path
        if path == "/api/v1/auth/principal" and request.method == "POST":
            assert request.url.params["role"] == "user"
            uuid = f"uuid-{len(self.principals)}"
            self.principals.append(uuid)
            return httpx.Response(200, json={"uuid": uuid})
        if path.startswith("/api/v1/auth/principal/") and path.endswith("/apikey"):
            body = json.loads(request.content)
            assert body["expires_in"] == 31536000
            secret = f"secret-{len(self.keys)}-{'x' * 40}"
            self.keys[secret] = body["scopes"]
            return httpx.Response(200, json={"secret": secret, "first_eight": secret[:8]})
        return httpx.Response(404)

    # check_keys' functions, for the keys issued
    def _allowed(self, key: str, scope: str) -> bool:
        return key in self.keys and key not in self.refused and scope in self.keys[key]

    def status_of_get(self, uri, key):
        return 200 if self._allowed(key, "read:metadata") else 401

    def status_of_create(self, uri, key, name):
        if key not in self.keys or key in self.refused:
            return 401
        if not self._allowed(key, "create:node"):
            return 403
        self.nodes.append(name)
        return 200

    def status_of_delete(self, uri, key, path):
        if key not in self.keys or key in self.refused:
            return 401
        return 403   # no key the job makes has delete:node

    def catalog_is_empty(self, uri, key):
        return not self.nodes


@pytest.fixture
def fake(monkeypatch):
    tiled = FakeTiled()
    for name in ("status_of_get", "status_of_create", "status_of_delete"):
        monkeypatch.setattr(check_keys, name, getattr(tiled, name))
    monkeypatch.setattr(make_keys, "catalog_is_empty", tiled.catalog_is_empty)
    return tiled


@pytest.fixture
def folders(tmp_path):
    server = tmp_path / "tiled"
    server.mkdir()
    (server / "server.env").write_text(f"TILED_SECRET_KEY=abc\nTILED_ADMIN_PASSWORD={PASSWORD}\n")
    keys = tmp_path / "secrets" / "tiled" / "sim-gc"
    for name in ("writer", "ro"):
        (keys / name).mkdir(parents=True)   # compose-env makes them: they are bind sources
    return server / "server.env", keys


def job(fake, folders, capsys):
    server_env, keys = folders
    client = httpx.Client(transport=httpx.MockTransport(fake.handle))
    code = make_keys.main(["--uri", URI, "--server-env", str(server_env), "--keys", str(keys),
                           "--keys-on-host", "/home/op/.config/gc-agent/secrets/tiled/sim-gc"],
                          client=client)
    out = capsys.readouterr()
    return code, out.out + out.err


def key_files(keys: Path) -> dict[str, bytes]:
    return {p.relative_to(keys).as_posix(): p.read_bytes()
            for p in sorted(keys.rglob("*")) if p.is_file()}


def test_an_empty_folder_gets_two_keys_with_their_scopes(fake, folders, capsys):
    _, keys = folders
    code, out = job(fake, folders, capsys)
    assert code == 0, out
    files = key_files(keys)
    assert set(files) == {"writer/key", "ro/key"}
    for name in files:
        assert stat.S_IMODE((keys / name).stat().st_mode) == 0o600
    writer = files["writer/key"].decode().strip().removeprefix("TILED_API_KEY=")
    ro = files["ro/key"].decode().strip().removeprefix("TILED_API_KEY=")
    assert fake.keys[writer] == ["read:metadata", "read:data", "create:node",
                                 "write:metadata", "write:data"]
    assert fake.keys[ro] == ["read:metadata", "read:data"]
    assert len(fake.principals) == 2 and fake.logged_out
    # the catalog was empty: the writer's create-and-delete check ran, once
    assert fake.nodes == [make_keys.CHECK_NODE]
    assert "bluesky-writer cannot delete" in out
    for secret in fake.keys:
        assert secret not in out and secret[:20] not in out
    assert PASSWORD not in out and "access-1" not in out


def test_a_second_run_calls_nothing_and_changes_nothing(fake, folders, capsys):
    _, keys = folders
    assert job(fake, folders, capsys)[0] == 0
    before = {name: ((keys / name).stat().st_mtime_ns, data)
              for name, data in key_files(keys).items()}
    fake.admin_calls.clear()
    code, out = job(fake, folders, capsys)
    assert code == 0, out
    assert fake.admin_calls == [] and len(fake.principals) == 2
    assert {name: ((keys / name).stat().st_mtime_ns, data)
            for name, data in key_files(keys).items()} == before
    assert fake.nodes == [make_keys.CHECK_NODE]   # not empty any more: no second write test


def test_a_key_the_server_refuses_stops_the_job_with_the_line_to_type(fake, folders, capsys):
    _, keys = folders
    assert job(fake, folders, capsys)[0] == 0
    before = key_files(keys)
    writer = before["writer/key"].decode().strip().removeprefix("TILED_API_KEY=")
    fake.refused.add(writer)        # expired, revoked, or Tiled's storage was replaced
    fake.admin_calls.clear()
    code, out = job(fake, folders, capsys)
    assert code != 0
    assert "rm /home/op/.config/gc-agent/secrets/tiled/sim-gc/writer/key " \
           "/home/op/.config/gc-agent/secrets/tiled/sim-gc/ro/key" in out
    assert fake.admin_calls == [] and key_files(keys) == before   # nothing remade
    assert writer not in out


def test_one_key_file_without_the_other_is_refused(fake, folders, capsys):
    _, keys = folders
    (keys / "ro" / "key").write_text("TILED_API_KEY=left-over\n")
    code, out = job(fake, folders, capsys)
    assert code != 0 and "rm " in out
    assert fake.admin_calls == [] and key_files(keys) == {"ro/key": b"TILED_API_KEY=left-over\n"}


def test_an_admin_login_the_server_refuses_makes_no_key(fake, folders, capsys):
    _, keys = folders
    fake.password = "another"
    code, out = job(fake, folders, capsys)
    assert code != 0 and "admin login" in out
    assert key_files(keys) == {} and fake.principals == []
    assert PASSWORD not in out


def test_a_server_env_without_the_password_is_refused(fake, folders, capsys):
    server_env, keys = folders
    server_env.write_text("TILED_SECRET_KEY=abc\n")
    code, out = job(fake, folders, capsys)
    assert code != 0 and "TILED_ADMIN_PASSWORD" in out
    assert fake.admin_calls == [] and key_files(keys) == {}


# ---- test 2: against a real multi-user Tiled (slow) ------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def real_tiled(tmp_path):
    """`tiled serve config` with deployment/tiled/config.multi-user.yml, its
    storage moved into tmp_path."""
    storage = tmp_path / "storage"
    (storage / "data").mkdir(parents=True)
    config = tmp_path / "config.yml"
    config.write_text((TILED_DIR / "config.multi-user.yml").read_text()
                      .replace("/storage/", f"{storage}/"))
    server_env = storage / "server.env"
    server_env.write_text(f"TILED_SECRET_KEY={'s' * 64}\nTILED_ADMIN_PASSWORD={PASSWORD}\n")
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TILED_")}
    env |= {"TILED_SECRET_KEY": "s" * 64, "TILED_ADMIN_PASSWORD": PASSWORD,
            "HOME": str(tmp_path / "home")}
    tiled = shutil.which("tiled", path=str(Path(sys.executable).parent))
    proc = subprocess.Popen([tiled, "serve", "config", str(config), "--host", "127.0.0.1",
                             "--port", str(port)], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    uri = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while True:
        try:
            if httpx.get(f"{uri}/api/v1/").status_code in (200, 401):
                break
        except httpx.TransportError:
            pass
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            pytest.fail("tiled serve config did not start")
        time.sleep(0.2)
    yield uri, server_env
    proc.terminate()
    proc.wait(timeout=20)


@pytest.mark.slow
def test_the_job_makes_keys_a_real_tiled_scopes_as_planned(real_tiled, tmp_path, capsys):
    uri, server_env = real_tiled
    keys = tmp_path / "keys"
    for name in ("writer", "ro"):
        (keys / name).mkdir(parents=True)
    argv = ["--uri", uri, "--server-env", str(server_env), "--keys", str(keys)]
    assert make_keys.main(argv) == 0, capsys.readouterr()
    first = key_files(keys)
    writer = check_keys.read_key(str(keys / "writer" / "key"))
    ro = check_keys.read_key(str(keys / "ro" / "key"))
    assert check_keys.status_of_get(uri, writer) == 200
    assert check_keys.status_of_get(uri, ro) == 200
    assert check_keys.status_of_create(uri, writer, "made_by_the_test") == 200
    assert check_keys.status_of_delete(uri, writer, "made_by_the_test") in check_keys.REFUSED
    assert check_keys.status_of_create(uri, ro, "never") in check_keys.REFUSED
    out = capsys.readouterr()
    assert writer not in out.out + out.err and ro not in out.out + out.err
    assert make_keys.main(argv) == 0
    assert key_files(keys) == first


@pytest.mark.slow
def test_a_read_only_key_reads_its_own_expiry(real_tiled, tmp_path, capsys):
    """whoami with the read-only key gives
    its own expiry, a year ahead, so the key job writes nothing more."""
    from datetime import datetime, timedelta, timezone

    from lab_agent_gate.tiled_ro import key_expiry

    uri, server_env = real_tiled
    keys = tmp_path / "keys"
    for name in ("writer", "ro"):
        (keys / name).mkdir(parents=True)
    assert make_keys.main(["--uri", uri, "--server-env", str(server_env), "--keys", str(keys)]) == 0
    ro = check_keys.read_key(str(keys / "ro" / "key"))
    expires = datetime.fromisoformat(key_expiry(uri, ro))
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    left = expires - datetime.now(timezone.utc)
    assert timedelta(days=364) < left <= timedelta(days=366)


# ---- test 3: start.sh makes server.env once ---------------------------------------------------


STUB_TILED = """#!/bin/sh
printf '%s\\n' "$@" > "$RECORD/args"
printf 'secret=%s password=%s\\n' "${#TILED_SECRET_KEY}" "${#TILED_ADMIN_PASSWORD}" > "$RECORD/env"
"""


def test_start_sh_makes_the_servers_secrets_once_and_runs_tiled(tmp_path):
    bin_dir, record, storage = tmp_path / "bin", tmp_path / "record", tmp_path / "storage"
    for d in (bin_dir, record, storage):
        d.mkdir()
    (bin_dir / "tiled").write_text(STUB_TILED)
    (bin_dir / "tiled").chmod(0o755)
    (bin_dir / "python").symlink_to(sys.executable)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "RECORD": str(record)}

    def start():
        subprocess.run(["sh", str(TILED_DIR / "start.sh"), str(storage), "/deploy/config.yml"],
                       env=env, check=True, capture_output=True, timeout=30)

    start()
    server_env = storage / "server.env"
    assert stat.S_IMODE(server_env.stat().st_mode) == 0o600
    values = dict(line.split("=", 1) for line in server_env.read_text().splitlines())
    assert set(values) == {"TILED_SECRET_KEY", "TILED_ADMIN_PASSWORD"}
    assert len(values["TILED_SECRET_KEY"]) == 64 and len(values["TILED_ADMIN_PASSWORD"]) == 48
    assert (storage / "data").is_dir()
    assert (record / "args").read_text().split() == [
        "serve", "config", "/deploy/config.yml", "--host", "0.0.0.0", "--port", "8000"]
    assert (record / "env").read_text().split() == ["secret=64", "password=48"]
    first = server_env.read_bytes()
    start()
    assert server_env.read_bytes() == first   # never rewritten


def test_start_sh_refuses_a_server_env_without_its_secrets(tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    (storage / "server.env").write_text("TILED_SECRET_KEY=abc\n")
    r = subprocess.run(["sh", str(TILED_DIR / "start.sh"), str(storage), "/deploy/config.yml"],
                       env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "TILED_ADMIN_PASSWORD" in r.stderr
