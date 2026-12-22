"""tiled-ro: the agent's read-only way into Tiled."""

import socket
import threading
import time
from urllib.parse import urlsplit

import httpx
import numpy as np
import pandas as pd
import pytest
import uvicorn
from starlette.testclient import TestClient
from tiled.client import from_uri
from tiled.client.utils import ClientError
from tiled.server import SimpleTiledServer

from gc_ophyd.parsing import ChannelData
from gc_ophyd.reading import get_trace
from gc_ophyd.store import PerInjectionChromatogramStore

from lab_agent_gate.instrument.inspect import Inspector
from lab_agent_gate.tiled_ro import (PLACEHOLDER_KEY, TiledRoConfig, beneath_node, build_tiled_ro,
                                    read_only_client, read_tiled_key)


@pytest.fixture
def cfg(tmp_path):
    key = tmp_path / "tiled_ro_key"
    key.write_text("TILED_API_KEY=ro-real\n")
    return TiledRoConfig(upstream="http://tiled.example:8000", key_file=key)


def make_upstream(handler):
    """An httpx MockTransport standing in for Tiled."""
    seen = []

    async def _handle(request: httpx.Request):
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(_handle), seen


def test_get_is_forwarded_with_the_ro_key(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(
        200, headers={"content-type": "application/json", "content-encoding": "identity"},
        content=b'{"data": 1}'))
    c = TestClient(build_tiled_ro(cfg, transport), base_url="http://tiled-ro:8080")
    r = c.get("/api/v1/metadata/gc_raw?fields=structure",
              headers={"authorization": f"Apikey {PLACEHOLDER_KEY}", "cookie": "tiled_csrf=x",
                       "accept": "application/json"})
    assert r.status_code == 200 and r.json() == {"data": 1}
    up = seen[0]
    assert str(up.url) == "http://tiled.example:8000/api/v1/metadata/gc_raw?fields=structure"
    assert up.headers["authorization"] == "Apikey ro-real"
    assert "cookie" not in up.headers
    assert up.headers["x-forwarded-host"] == "tiled-ro:8080"   # Tiled's links point back here
    assert up.headers["accept"] == "application/json"


def test_head_is_forwarded(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_tiled_ro(cfg, transport))
    assert c.head("/api/v1/").status_code == 200
    assert seen[0].method == "HEAD"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_writes_are_refused_and_never_forwarded(cfg, method):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_tiled_ro(cfg, transport))
    r = c.request(method, "/api/v1/metadata/gc_raw", content=b"{}")
    assert r.status_code == 405 and r.json() == {"error": "tiled-ro is read-only"}
    assert seen == []


def test_unreachable_upstream_is_502(cfg):
    def handler(req):
        raise httpx.ConnectError("no route")

    transport, _ = make_upstream(handler)
    assert TestClient(build_tiled_ro(cfg, transport)).get("/api/v1/").status_code == 502


def test_key_file_and_config(tmp_path):
    key = tmp_path / "k"
    key.write_text("TILED_API_KEY=abc\n")
    assert read_tiled_key(key) == "abc"
    key.write_text("TILED_API_KEY=\n")
    with pytest.raises(ValueError, match="no key"):
        read_tiled_key(key)
    with pytest.raises(ValueError):
        TiledRoConfig.from_env({})
    c = TiledRoConfig.from_env({"TILED_RO_UPSTREAM": "http://h:8000/",
                                "LAB_AGENT_GATE_SECRETS_DIR": str(tmp_path)})
    assert c.upstream == "http://h:8000" and c.key_file == tmp_path / "tiled_ro_key"


def test_read_only_client_in_the_container_only(monkeypatch):
    import tiled.client

    calls = []
    monkeypatch.setattr(tiled.client, "from_uri", lambda uri, api_key: calls.append((uri, api_key)))
    # the container: through tiled-ro, with the placeholder
    monkeypatch.setenv("TILED_RO_URL", "http://tiled-ro:8080")
    read_only_client()
    assert calls == [("http://tiled-ro:8080", PLACEHOLDER_KEY)]
    # anywhere else: refused, never a client without a key
    monkeypatch.delenv("TILED_RO_URL")
    with pytest.raises(RuntimeError, match="no TILED_RO_URL: the read-only Tiled is reached from the agent's"):
        read_only_client()
    assert len(calls) == 1


# ---- the whole read path, through a real proxy, against a real Tiled --------

def _channel(seed: int) -> ChannelData:
    rt = np.arange(300) / 300.0
    sig = np.full(300, 50.0)
    sig[100 + seed] += 500.0
    return ChannelData(
        channel="TCD1A", signal=sig, retention_time=rt, sampling_rate_per_min=300.0,
        invariant_meta={"channel": "TCD1A", "signal_unit": "25 uV", "time_unit": "min",
                        "sampling_rate_per_min": 300.0, "n_points": 300, "method_id": "M1",
                        "instrument": None},
        per_injection_meta={"injection_time": pd.Timestamp("2026-09-21T10:00:00") + pd.Timedelta(minutes=seed),
                            "sample_name": None, "operator": None, "method_id": "M1"},
    )


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def proxied(tmp_path_factory, tiled_key):
    """(direct client with the real key, client through tiled-ro with the placeholder)."""
    server = SimpleTiledServer(api_key=tiled_key)   # the suite's one key (conftest)
    direct = from_uri(server.uri)
    store = PerInjectionChromatogramStore(direct)
    store.open_campaign("run-1")
    for i in range(2):
        store.append({"TCD1A": _channel(seed=i)}, row_key=i + 1)
    # run-1 as the runner's TiledWriter leaves it, for the injection table
    run = direct.create_container("run-1", metadata={
        "start": {"uid": "run-1", "gc_agent_gate_campaign": "c1", "tag": "s1_001",
                  "plan_name": "injections", "time": 0.0,
                  "injections": [{"method": "M1", "injection_type": "sample"}] * 2},
        "stop": {"exit_status": "success"}})
    run.create_container("primary").write_table(pd.DataFrame(
        {"seq_num": [1, 2], "time": [600.0, 1200.0], "gc_row_key": [1, 2]}), key="internal")

    key = tmp_path_factory.mktemp("secrets") / "tiled_ro_key"
    key.write_text(f"TILED_API_KEY={server.api_key}\n")
    base = urlsplit(server.uri)
    cfg = TiledRoConfig(upstream=f"{base.scheme}://{base.netloc}", key_file=key)
    port = _free_port()
    proxy = uvicorn.Server(uvicorn.Config(build_tiled_ro(cfg), host="127.0.0.1", port=port,
                                          log_level="warning"))
    thread = threading.Thread(target=proxy.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not proxy.started:
        assert time.monotonic() < deadline, "tiled-ro did not start"
        time.sleep(0.05)
    yield direct, from_uri(f"http://127.0.0.1:{port}", api_key=PLACEHOLDER_KEY), port
    proxy.should_exit = True
    thread.join(timeout=10)
    server.close()


def test_agent_reads_the_last_chromatogram_through_the_proxy(proxied, tmp_path):
    direct, via_proxy, port = proxied
    runs = Inspector(via_proxy, tmp_path).runs(limit=1)
    assert runs[0]["run_uid"] == "run-1" and runs[0]["n_injections"] == 2
    rt, sig = get_trace(via_proxy["gc_raw"]["run-1"], "TCD1A", 2)
    expected_rt, expected_sig = get_trace(direct["gc_raw"]["run-1"], "TCD1A", 2)
    assert np.array_equal(sig, expected_sig) and np.array_equal(rt, expected_rt)
    assert int(np.argmax(sig)) == 101
    # every link Tiled hands out points back at the proxy, not at Tiled itself
    assert via_proxy["gc_raw"].item["links"]["self"].startswith(f"http://127.0.0.1:{port}/")


def test_agent_cannot_write_through_the_proxy(proxied):
    _, via_proxy, _ = proxied
    with pytest.raises(ClientError) as err:
        via_proxy.create_container("must_not_exist")
    assert err.value.response.status_code == 405


def test_the_tiled_instruction_file_runs_as_written(proxied, tmp_path, monkeypatch):
    """The code blocks in agent-instructions/tools/tiled.md, run in order through
    the proxy, produce the injection table and the plot. /scratch is swapped
    for a temp dir."""
    import re
    from pathlib import Path

    _, _, port = proxied
    doc = (Path(__file__).parents[1] / "src" / "lab_agent_gate" / "agent-instructions" / "tools" / "tiled.md").read_text()
    code = "\n".join(re.findall(r"```python\n(.*?)```", doc, flags=re.S))
    monkeypatch.setenv("TILED_RO_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("LAB_AGENT_GATE_CAMPAIGN", "c1")
    monkeypatch.setenv("LAB_AGENT_GATE_CAMPAIGN_DIR", str(tmp_path / "campaigns" / "c1"))
    scope = {}
    exec(code.replace("/scratch", str(tmp_path)), scope)
    assert list(scope["table"]["row"]) == [1, 2] and list(scope["table"]["duration_s"]) == [600, 600]
    assert int(np.argmax(scope["y"])) == 100                     # row 1's peak (seed 0)
    assert (tmp_path / "campaigns" / "c1" / "plots" / "last_chromatogram.png").stat().st_size > 0


def test_a_keys_expiry_is_its_own_in_whoami():
    import httpx

    from lab_agent_gate.tiled_ro import key_expiry

    seen = {}

    def handle(request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"api_keys": [
            {"first_eight": "otherkey", "expiration_time": "2027-01-01T00:00:00"},
            {"first_eight": "abcdefgh", "expiration_time": "2027-11-16T14:03:00"}]})

    assert key_expiry("http://tiled:8000/", "abcdefgh12345", httpx.MockTransport(handle)) == \
        "2027-11-16T14:03:00"
    assert seen["auth"] == "Apikey abcdefgh12345"
    assert key_expiry("http://tiled:8000", "zzzzzzzz", httpx.MockTransport(handle)) is None


# ---- an external Tiled: the setup's node only ------------------------------

NODE = "gc-agent/sim-gc"


@pytest.fixture
def node_cfg(cfg):
    return TiledRoConfig(upstream=cfg.upstream, key_file=cfg.key_file, node=NODE)


@pytest.mark.parametrize("path", [
    "/api/v1/", "/api/v1",                                       # the server's info, no data
    f"/api/v1/metadata/{NODE}", f"/api/v1/metadata/{NODE}/",
    f"/api/v1/metadata/{NODE}/run-uid/primary",
    f"/api/v1/search/{NODE}", f"/api/v1/search/{NODE}/run-uid",
    f"/api/v1/distinct/{NODE}",
    f"/api/v1/array/full/{NODE}/run-uid/primary/x",
    f"/api/v1/table/partition/{NODE}/run-uid/primary/internal",
    f"/api/v1/container/full/{NODE}/run-uid",
    f"/api/v1/asset/bytes/{NODE}/run-uid/x",
])
def test_paths_beneath_the_node_are_forwarded_unchanged(node_cfg, path):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_tiled_ro(node_cfg, transport))
    assert c.get(path).status_code == 200
    assert seen[0].url.path == path


@pytest.mark.parametrize("path", [
    "/api/v1/metadata/", "/api/v1/metadata",                     # the whole server
    "/api/v1/search/", "/api/v1/search/gc-agent",                # the node's parent
    "/api/v1/metadata/gc-agent/sim-gc-b",                        # a node whose name starts like it
    "/api/v1/metadata/gc-agent/other/run",                       # another group's
    f"/api/v1/metadata/{NODE}/../other",                         # out by '..'
    f"/api/v1/metadata/{NODE}/%2e%2e/other",
    f"/api/v1/metadata//{NODE}",
    "/api/v1/auth/whoami", "/api/v1/apikey", "/api/v1/metrics",  # not the setup's runs
    "/api/v1/ui/", "/", "/healthz",
    f"/api/v1/unknown/{NODE}",                                   # a route not on the list
])
def test_everything_else_is_refused_and_never_forwarded(node_cfg, path):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_tiled_ro(node_cfg, transport))
    r = c.get(path)
    assert r.status_code == 403 and r.json() == {"error": "outside the setup's node in Tiled"}
    assert seen == []


def test_a_path_encoded_twice_is_refused():
    """%252e%252e: decoded once by the server, Tiled might decode it again
    (the test client decodes twice itself, so the check is asked directly)."""
    assert beneath_node(f"api/v1/metadata/{NODE}/run", NODE)
    assert not beneath_node(f"api/v1/metadata/{NODE}/%2e%2e/other", NODE)


def test_the_node_comes_from_the_environment_and_is_checked(tmp_path):
    key = tmp_path / "k"
    key.write_text("TILED_API_KEY=x\n")
    env = {"TILED_RO_UPSTREAM": "http://t:8000", "TILED_RO_KEY_FILE": str(key)}
    assert TiledRoConfig.from_env(env).node == ""                       # the setup's own Tiled
    assert TiledRoConfig.from_env({**env, "TILED_RO_NODE": NODE}).node == NODE
    for bad in ("a/../b", "/a", "a b", "a//b"):
        with pytest.raises(ValueError, match="TILED_RO_NODE"):
            TiledRoConfig.from_env({**env, "TILED_RO_NODE": bad})
