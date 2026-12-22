"""inspect with two setups writing into one Tiled catalog.

Its own module: two SimpleTiledServers in one module invalidate each
other's client key.
"""

import pytest
from tiled.client import from_uri
from tiled.server import SimpleTiledServer

from gc_ophyd.store import PerInjectionChromatogramStore

from lab_agent_gate.instrument.inspect import InspectError, Inspector

from test_inspect import channel


@pytest.fixture(scope="module")
def two_setups(tiled_key):
    """Both setups write into one catalog; each run's start document names its setup."""
    server = SimpleTiledServer(api_key=tiled_key)   # the suite's one key (conftest)
    client = from_uri(server.uri)
    for uid, setup, ch in [("run-bran", "bran", "TCD2C"), ("run-liquid", "liquid-gc", "FID1A")]:
        store = PerInjectionChromatogramStore(client)
        store.open_campaign(uid)
        store.append({ch: channel(name=ch)}, row_key=1)
        client.create_container(uid, metadata={"start": {"setup": setup, "tag": uid}})
    yield client
    server.close()


def test_an_inspector_shows_only_its_setups_runs(two_setups, tmp_path):
    ins = Inspector(two_setups, tmp_path, setup="liquid-gc")
    assert [r["run_uid"] for r in ins.runs()] == ["run-liquid"]
    assert ins.trace("run-liquid", "FID1A")["row_key"] == 1
    with pytest.raises(InspectError) as e:
        ins.trace("run-bran", "TCD2C")
    assert e.value.code == "other_setup"
    everyone = Inspector(two_setups, tmp_path)          # no setup: development
    assert {r["run_uid"] for r in everyone.runs()} == {"run-bran", "run-liquid"}
