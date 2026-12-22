"""inspect against an in-process Tiled server with real gc_ophyd stores."""

import numpy as np
import pandas as pd
import pytest
from tiled.client import from_uri
from tiled.server import SimpleTiledServer

from gc_ophyd.parsing import ChannelData
from gc_ophyd.store import PerInjectionChromatogramStore, StackedChromatogramStore

from lab_agent_gate.client import GatewayError
from lab_agent_gate.instrument.inspect import InspectError, Inspector


@pytest.fixture(scope="module")
def tiled(tiled_key):
    """A Tiled of its own (``inspect`` lists every run in it), with the suite's
    one key (conftest ``tiled_key``)."""
    server = SimpleTiledServer(api_key=tiled_key)
    yield from_uri(server.uri)
    server.close()


def channel(name="TCD1A", n=300, rate=300.0, seed=0, method_id="M1"):
    rt = np.arange(n) / rate
    sig = np.random.default_rng(seed).normal(50.0, 5.0, n)
    sig[100 + seed] += 500.0  # a peak whose position depends on the injection
    return ChannelData(
        channel=name, signal=sig, retention_time=rt, sampling_rate_per_min=rate,
        invariant_meta={"channel": name, "signal_unit": "25 uV", "time_unit": "min",
                        "sampling_rate_per_min": rate, "n_points": n, "method_id": method_id,
                        "instrument": None},
        per_injection_meta={"injection_time": pd.Timestamp("2026-09-18T10:00:00") + pd.Timedelta(minutes=seed),
                            "sample_name": None, "operator": None, "method_id": method_id},
    )


@pytest.fixture(scope="module")
def populated(tiled):
    per = PerInjectionChromatogramStore(tiled)
    per.open_campaign("run-per")
    for i in range(3):
        per.append({"TCD1A": channel(seed=i, method_id=f"OPT_{i:03d}")}, row_key=i + 1)
    stacked = StackedChromatogramStore(tiled)
    stacked.open_campaign("run-stacked")
    for i in range(2):
        stacked.append({"TCD1A": channel(seed=10 + i)}, row_key=i + 1)
    # a scalar table where TiledWriter would put it (plain container path in tests)
    run = tiled.create_container("run-per")
    prim = run.create_container("primary")
    prim.write_dataframe(pd.DataFrame({
        "seq_num": [1, 2, 3], "gc_row_key": [1, 2, 3],
        "gc_method_id": ["OPT_000", "OPT_001", "OPT_002"],
        "eval_TCD1A_R": [0.5, 0.2, np.nan], "eval_TCD1A_n_peaks": [3, 3, 0],
        "eval_TCD1A_ok": [1, 1, 0], "unrelated": [1, 2, 3],
    }), key="internal")
    return tiled


@pytest.fixture
def inspector(populated, tmp_path):
    return Inspector(populated, tmp_path / "exchange")


def test_runs_lists_both_layouts_newest_first(inspector):
    runs = inspector.runs()
    by = {r["run_uid"]: r for r in runs}
    assert by["run-per"]["layout"] == "per_injection" and by["run-per"]["n_injections"] == 3
    assert by["run-stacked"]["layout"] == "stacked" and by["run-stacked"]["n_injections"] == 2
    assert runs[0]["run_uid"] == "run-stacked"  # later injection_time
    assert inspector.runs(limit=1) == runs[:1]


def test_trace_default_is_last_and_writes_files(inspector, tmp_path):
    r = inspector.trace("run-per", "TCD1A")
    assert r["row_key"] == 3 and r["n_points"] == 300 and r["method_id"] == "OPT_002"
    data = np.load(r["path"])
    assert data["signal"].size == 300 and int(np.argmax(data["signal"])) == 102
    assert abs(r["t_at_max"] - 102 / 300.0) < 1e-9
    assert (tmp_path / "exchange" / "run-per" / "TCD1A_00003.json").exists()
    r1 = inspector.trace("run-per", "TCD1A", row_key=1)
    assert int(np.argmax(np.load(r1["path"])["signal"])) == 100
    rs = inspector.trace("run-stacked", "TCD1A")
    assert rs["row_key"] == 2 and np.load(rs["path"])["retention_time"].size == 300


def test_trace_errors(inspector):
    with pytest.raises(InspectError) as e:
        inspector.trace("nope", "TCD1A")
    assert e.value.code == "no_such_run"
    with pytest.raises(InspectError) as e:
        inspector.trace("run-per", "FID2B")
    assert e.value.code == "no_such_channel"
    with pytest.raises(InspectError) as e:
        inspector.trace("run-per", "TCD1A", row_key=99)
    assert e.value.code == "no_such_row"


def test_routes_and_cli_wiring(services, agent, populated, tmp_path):
    from lab_agent_gate import cli

    services.inspector = Inspector(populated, tmp_path / "exchange")
    runs = agent.inspect_runs(limit=5)
    assert {r["run_uid"] for r in runs} == {"run-per", "run-stacked"}
    tr = agent.inspect_trace("run-per", "TCD1A")
    assert tr["row_key"] == 3 and tr["path"].endswith("TCD1A_00003.npz")
    with pytest.raises(GatewayError) as e:
        agent.inspect_trace("run-per", "FID2B")
    assert e.value.status == 404 and e.value.code == "no_such_channel"
    assert services.audit.tail(1)[0]["event"] == "inspect.trace"
    ns = cli.build_parser().parse_args(["inspect", "trace", "--run", "r", "--channel", "c", "--row", "2"])
    assert (ns.icmd, ns.run_uid, ns.channel, ns.row_key) == ("trace", "r", "c", 2)


def test_not_configured_is_503(agent):
    with pytest.raises(GatewayError) as e:
        agent.inspect_runs()
    assert e.value.status == 503 and e.value.code == "tiled_not_configured"
