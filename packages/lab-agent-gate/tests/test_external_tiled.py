"""A setup on an external Tiled, against a
real multi-user Tiled: slow (`uv run pytest -m slow`). Never the lab's
running Tiled: a temporary one, as test_tiled_keys.py starts it.

The node and the two keys are what the Tiled's owner makes by hand; here
the key job makes the keys and the writer key makes the node. Then a run is
written beneath the node as the runner writes one (TiledWriter, and the raw
chromatogram store), the agent's way in (tiled-ro, fenced to the node) reads
it and nothing else, and `doctor`'s writer check passes, twice.
"""

import shutil
import threading
import time

import httpx
import pytest
import uvicorn

from fakes import repo_lab
from lab_agent_gate import doctor, gc_agent
from lab_agent_gate.tiled_ro import PLACEHOLDER_KEY, TiledRoConfig, build_tiled_ro, read_tiled_key
from test_tiled_ro import _channel
from test_tiled_keys import free_port, make_keys, real_tiled  # noqa: F401 -- real_tiled is a fixture

NODE = "gc-agent/sim-gc"
pytestmark = pytest.mark.slow


@pytest.fixture
def lab_tiled(real_tiled, tmp_path):  # noqa: F811
    """(the server's root, the key folder, the node's address): the node and
    a neighbour's, each made beneath gc-agent/ with the writer key."""
    from tiled.client import from_uri

    uri, server_env = real_tiled
    keys = tmp_path / "keys"
    assert make_keys.main(["--uri", uri, "--server-env", str(server_env), "--keys", str(keys)]) == 0
    writer = from_uri(uri, api_key=read_tiled_key(keys / "writer" / "key"))
    group = writer.create_container("gc-agent")
    group.create_container("sim-gc")
    group.create_container("other").create_container("their-run", metadata={"secret": "theirs"})
    return uri, keys, f"{uri}/api/v1/metadata/{NODE}"


@pytest.fixture
def proxy(lab_tiled):
    """tiled-ro on the external Tiled, fenced to the node: its port."""
    uri, keys, _ = lab_tiled
    cfg = TiledRoConfig(upstream=uri, key_file=keys / "ro" / "key", node=NODE)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(build_tiled_ro(cfg), host="127.0.0.1", port=port,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "tiled-ro did not start"
        time.sleep(0.05)
    yield port
    server.should_exit = True
    thread.join(timeout=10)


def test_a_run_written_beneath_the_node_is_read_through_the_proxy_and_nothing_else(lab_tiled, proxy):
    from bluesky import RunEngine
    from bluesky.callbacks.tiled_writer import TiledWriter
    from bluesky.plans import count
    from gc_ophyd.store import PerInjectionChromatogramStore
    from ophyd.sim import det
    from tiled.client import from_uri

    uri, keys, node_uri = lab_tiled
    # written as the runner writes: its client opened at the setup's address (config.tiled_address)
    writer = from_uri(node_uri, api_key=read_tiled_key(keys / "writer" / "key"))
    RE = RunEngine({})
    RE.subscribe(TiledWriter(writer))
    (uid,) = RE(count([det], num=3))
    store = PerInjectionChromatogramStore(writer)
    store.open_campaign("c1")
    store.append({"TCD1A": _channel(seed=0)}, row_key=1)

    # the runs are beneath the node, not at the server's top
    root = from_uri(uri, api_key=read_tiled_key(keys / "ro" / "key"))
    assert uid in root["gc-agent"]["sim-gc"] and uid not in root

    # the agent: the node, through tiled-ro, with the placeholder key
    agent = from_uri(f"http://127.0.0.1:{proxy}/api/v1/metadata/{NODE}", api_key=PLACEHOLDER_KEY)
    assert uid in agent and "gc_raw" in agent               # the run, and the raw chromatograms
    assert list(agent[uid]["primary"].read()["det"]) == [1.0, 1.0, 1.0]
    with pytest.raises(Exception):
        agent.create_container("x")                      # read only: 405 from the proxy
    base = f"http://127.0.0.1:{proxy}/api/v1"
    for outside in ("metadata/", "metadata/gc-agent", "metadata/gc-agent/other/their-run",
                    "search/gc-agent", "auth/whoami"):
        r = httpx.get(f"{base}/{outside}")
        assert r.status_code == 403, outside
    r = httpx.get(f"{base}/metadata/{NODE}/{uid}")
    assert r.status_code == 200 and f"/api/v1/metadata/{NODE}/{uid}" in r.json()["data"]["links"]["self"]


def test_doctors_writer_check_writes_beneath_the_node_and_keeps_one_container(lab_tiled, tmp_path,
                                                                            monkeypatch):
    from tiled.client import from_uri

    uri, keys, _ = lab_tiled
    lab = repo_lab(tmp_path / "lab", "sim-gc")
    path = lab.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(path.read_text().replace(
        "tiled: own", f"tiled: {{external: {{url: '{uri}', node: {NODE}}}}}"))
    shutil.copytree(keys, lab.secrets_dir / "tiled" / "sim-gc")
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    for _ in range(2):
        assert doctor.tiled_writer("sim-gc") == [doctor.Line(
            True, f"Tiled: the writer key writes beneath {NODE} (in {NODE}/_key_check, kept for this check)")]
    node = from_uri(uri, api_key=read_tiled_key(keys / "ro" / "key"))["gc-agent"]["sim-gc"]
    assert list(node) == ["_key_check"]
    assert node["_key_check"].metadata["checked_by"] == "gc-agent doctor"
    # the gateway's line, with the read-only key, at the setup's address
    (line,) = doctor.tiled_reads("sim-gc")
    assert line.ok and gc_agent.config_for("sim-gc").tiled_uri.endswith(f"/api/v1/metadata/{NODE}")
