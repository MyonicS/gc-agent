from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from lab_agent_gate.client import GatewayClient
from lab_agent_gate.config import GatewayConfig
from lab_agent_gate.server import build_app, build_services


@pytest.fixture
def cfg(tmp_path) -> GatewayConfig:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    return GatewayConfig.from_env({
        "LAB_AGENT_GATE_STATE_DIR": str(tmp_path / "state"),
        "LAB_AGENT_GATE_SECRETS_DIR": str(secrets),
        "LAB_AGENT_GATE_AGENT_SOCK": str(tmp_path / "agent.sock"),
    })


@pytest.fixture
def services(cfg):
    return build_services(cfg)


@pytest.fixture(scope="session")
def tiled_key() -> str:
    """The API key of every in-process Tiled server in this test process.
    Tiled 0.2.14 keeps a server's single-user key process-wide: a server
    started with a key of its own locks every earlier one out (401). gc-ophyd's
    and gc-dash's tests start servers in the same process (one root run), so
    the key is kept where their conftests find it too: the environment."""
    import os
    import secrets

    return os.environ.setdefault("GC_AGENT_TEST_TILED_KEY", secrets.token_hex(16))


@pytest.fixture(scope="session")
def tiled(tiled_key):
    """One in-process Tiled server for every test that runs a plan."""
    from tiled.client import from_uri
    from tiled.server import SimpleTiledServer

    server = SimpleTiledServer(api_key=tiled_key)
    yield from_uri(server.uri)
    server.close()


@pytest.fixture
def agent(services) -> GatewayClient:
    return GatewayClient.from_http_client(
        TestClient(build_app(services), base_url="http://gateway"))


# ---- the runner's setups and rig (test_runner.py, test_plans.py) --------------


@pytest.fixture
def setups(tmp_path):
    from fakes import make_setups

    return make_setups(tmp_path)


@pytest.fixture
def svc(setups):
    """The gateway's services for ``testrig``, as `gc-agent serve testrig` builds them."""
    from fakes import gateway_config

    return build_services(gateway_config(setups, "testrig"))


@pytest.fixture
def gc_svc(setups):
    """The same for ``testgc``: a GC, no gas."""
    from fakes import gateway_config

    return build_services(gateway_config(setups, "testgc"))


@pytest.fixture
def runners_up(setups):
    """A runner is up for ``testrig`` and ``testgc``: their ``runner.lock`` is
    held, so the API takes requests. For tests that run a plan in-process."""
    from lab_agent_gate.instrument.runner_loop import RunnerLock

    from fakes import gateway_config

    locks = [RunnerLock(gateway_config(setups, name).runner_lock_file)
             for name in ("testrig", "testgc")]
    for lock in locks:
        lock.acquire()
    yield
    for lock in locks:
        lock.release()


@pytest.fixture
def plan_history(monkeypatch):
    """Every state ``plan.json`` is written in, in order. ``on_phase[phase]``,
    if set, is called once when that phase is first written."""
    import copy

    from lab_agent_gate.instrument import runs

    history: list[dict] = []
    on_phase: dict = {}
    real = runs.write_json

    def write_json(path, obj, **kwargs):
        real(path, obj, **kwargs)
        if path.name == "plan.json":
            history.append(copy.deepcopy(obj))
            act = on_phase.pop(obj.get("phase"), None)
            if act is not None:
                act()

    monkeypatch.setattr(runs, "write_json", write_json)
    return SimpleNamespace(states=history, on_phase=on_phase)


@pytest.fixture
def rig_factory(tiled):
    """Replay GC and soft MFCs for every MFC of the setup. ``als_vials``: the
    GC server's autosampler vials (None: no autosampler)."""
    from lab_agent_gate.instrument.runner import Rig

    from fakes import mfcs, replay_client, replay_gc

    made: dict = {}

    def factory(plan, cfg, svc, *, fail_zero=False, als_vials=None, client=None):
        client = client or replay_client()
        rig = Rig(gc=replay_gc(tiled, client), tiled_client=tiled, methods=client,
                  als_vials=als_vials,
                  devices=mfcs(fail_on_zero=fail_zero) if svc.cfg.setup.safe_state else {})
        made["rig"] = rig
        return rig

    factory.made = made
    return factory


@pytest.fixture
def fast_kill_poll(monkeypatch):
    """The run's KillWatcher looks at the kill switch every 0.05 s."""
    from lab_agent_gate.instrument import runner

    monkeypatch.setattr(runner, "KILL_POLL_S", 0.05)
