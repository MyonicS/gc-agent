"""The simulated on-line GC behind the real GC server: what a client sees.

The server is gc-automation's own ``create_app``, with the simulated
Bran's limits and templates; only the controller and the result conversion are the simulator's.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from gc_automation.methods import GCMethod
from gc_automation.methods.limits import load_limits
from gc_automation.server import create_app
from gc_sim.config import load_config
from gc_sim.controller import SimController, result_bytes
from gc_sim.method import conditions, read_parameters
from gc_sim.model import peaks
from gc_sim.serve import TEMPLATES
from gc_ophyd.parsing import load_experiment_hdf5

# The limits the simulated on-line GC runs under; serve.py names none.
LIMITS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups/sim-gc/limits.json"
TEMPLATE = "Automation_0003"


@pytest.fixture
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "methods"
    shutil.copytree(TEMPLATES, lib)
    return lib


def client_for(library: Path, cfg, seed: int = 1) -> TestClient:
    controller = SimController(str(library), cfg, seed)
    return TestClient(create_app(controller, limits_file=LIMITS, method_dir=str(library),
                                 to_hdf5=result_bytes))


def run(client: TestClient, method: str, data_dir: Path, label: str = "campaign") -> dict:
    """One run to its end. The run id is the label and the time to the second:
    runs in the same second need labels of their own."""
    r = client.post("/run", json={"method": method, "data_dir": str(data_dir),
                                  "experiment_name": label, "timeout_s": 60})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    deadline = time.time() + 30
    while time.time() < deadline:
        state = client.get(f"/runs/{run_id}").json()
        if state["phase"] not in ("starting", "running"):
            return state
        time.sleep(0.02)
    raise AssertionError("the simulated run did not end")


def create_with_window(client: TestClient) -> None:
    """SIM_WINDOW, made from the template as the agent does: a window the
    limits allow (the row at 50 °C, 1.5 bar)."""
    created = client.post("/methods", json={
        "source": TEMPLATE, "new_name": "SIM_WINDOW",
        "oven": {"initial_temp": 50.0, "initial_hold": 2.0,
                 "ramps": [{"rate": 20.0, "final_temp": 160.0, "hold_time": 1.0}]},
        "inlet_pressures": [{"inlet": 1, "program": {
            "initial_value": 1.5, "initial_hold": 2.0,
            "ramps": [{"rate": 1.0, "final_value": 2.0, "hold_time": 1.0}]}}],
        "inlet_split_ratios": [{"inlet": 1, "split_ratio": 4.0}],
        "valve_events": [{"time": 0.9, "value": 0, "position": 3},
                         {"time": 1.54, "value": 1, "position": 3}],
    })
    assert created.status_code == 200, created.text


def test_a_created_method_runs_and_returns_both_channels(library, cfg, tmp_path):
    client = client_for(library, cfg)
    created = client.post("/methods", json={
        "source": TEMPLATE, "new_name": "SIM_TEST",
        "oven": {"initial_temp": 60.0, "initial_hold": 1.0,
                 "ramps": [{"rate": 20.0, "final_temp": 160.0, "hold_time": 2.0}]},
    })
    assert created.status_code == 200, created.text

    state = run(client, "SIM_TEST", tmp_path / "data")
    assert state["phase"] == "done", state
    result = client.get(f"/runs/{state['run_id']}/result")
    assert result.status_code == 200

    # Read as the GC device reads a real run.
    channels = load_experiment_hdf5(result.content)
    assert set(channels) == {"FID1B", "TCD2C"}
    fid = channels["FID1B"]
    # The run ends with the 8-min oven program, though the valve cycle
    # (0.2 + 12 min) is longer: Bran does not wait for it (README).
    assert fid.retention_time[-1] == pytest.approx(8.0, abs=0.01)
    assert fid.sampling_rate_per_min == pytest.approx(cfg.sampling_rate_per_min, rel=1e-3)
    assert fid.invariant_meta["signal_unit"] == "pA"
    # The truth is next to the result, for a benchmark.
    truth = json.loads((Path(state["data_path"]) / "truth.json").read_text())
    assert {p["compound"] for p in truth["peaks"]} >= {"He", "light"}


def test_a_method_with_a_molsieve_window_runs(library, cfg, tmp_path):
    client = client_for(library, cfg)
    create_with_window(client)
    state = run(client, "SIM_WINDOW", tmp_path / "data")
    assert state["phase"] == "done", state
    truth = json.loads((Path(state["data_path"]) / "truth.json").read_text())
    assert {p["path"] for p in truth["peaks"]} <= {"bypass", "molsieve"}


def test_a_window_the_limits_allow_puts_the_light_gases_through_the_molsieve(library, tmp_path):
    """The agent's path, with the fitted model: a window created through
    POST /methods passes the window rule (the row at 50 °C, 1.5 bar), and the
    run sends Ar, N2, CO and CH4 through the molsieve, CO2 through the bypass."""
    client = client_for(library, load_config())
    create_with_window(client)
    state = run(client, "SIM_WINDOW", tmp_path / "data")
    assert state["phase"] == "done", state
    truth = json.loads((Path(state["data_path"]) / "truth.json").read_text())
    paths = {(p["compound"], p["path"]) for p in truth["peaks"] if p["transmitted"] > 0.5}
    assert {("Ar", "molsieve"), ("N2", "molsieve"), ("CO", "molsieve"), ("CH4", "molsieve"),
            ("CO2", "bypass")} <= paths


def test_another_split_ratio_is_refused(library, tmp_path):
    """Split ratio 4 only: the limits refuse an edit, and a library method
    that already has another one ends in error instead of a chromatogram."""
    client = client_for(library, load_config())
    refused = client.post("/methods", json={
        "source": TEMPLATE, "new_name": "SPLIT_5", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 5.0}]})
    assert refused.status_code == 422, refused.text

    method = GCMethod.load(library / f"{TEMPLATE}.M")
    method.set_split_ratio(1, 3.0)
    method.save_as(library / "SPLIT_3.M", load_limits())  # the packaged limits: they allow 3
    state = run(client, "SPLIT_3", tmp_path / "data")
    assert state["phase"] == "error"
    assert "split ratio 3" in state["message"] and "4 only" in state["message"]


def test_a_method_of_no_length_is_refused(library, cfg, tmp_path):
    client = client_for(library, cfg)
    created = client.post("/methods", json={"source": TEMPLATE, "new_name": "NO_LENGTH", "oven": {
        "initial_temp": 60.0, "initial_hold": 0.0, "ramps": [{"rate": 20.0, "final_temp": 60.0, "hold_time": 0.0}]}})
    assert created.status_code == 200, created.text
    state = run(client, "NO_LENGTH", tmp_path / "data")
    assert state["phase"] == "error"
    assert "'NO_LENGTH' ends at 0 min: its oven program has no length" in state["message"]
    assert run(client, TEMPLATE, tmp_path / "data", "after")["phase"] == "done"


def test_one_template_ships(library):
    assert [p.stem for p in library.glob("*.M")] == [TEMPLATE]


def test_the_template_lets_every_target_through(library):
    """Its inject time (12 min) keeps the butenes and butanes off the backflush."""
    targets = {p.compound: p.transmitted for p in peaks(conditions(read_parameters(library, TEMPLATE)),
                                                        load_config())}
    assert len(targets) == 12 and min(targets.values()) > 0.99     # the 11 targets and He


def test_every_shipped_template_runs_and_keeps_the_window_rule(library, tmp_path):
    """A template the limits would refuse, or at another split, cannot be used."""
    client = client_for(library, load_config())
    for path in sorted(library.glob("*.M")):
        copied = client.post("/methods", json={"source": path.stem, "new_name": f"COPY_{path.stem}"})
        assert copied.status_code == 200, f"{path.stem}: {copied.text}"
        state = run(client, f"COPY_{path.stem}", tmp_path / "data", label=path.stem)
        assert state["phase"] == "done", f"{path.stem}: {state}"


def test_no_shipped_template_cuts_a_gas_in_two(library):
    """A template is where a campaign starts: its window takes a gas or leaves it."""
    for path in sorted(library.glob("*.M")):
        cond = conditions(read_parameters(library, path.stem))
        for p in peaks(cond, load_config()):
            if p.compound in ("He", "Ar", "N2", "CO", "CH4", "CO2"):
                assert not 0.01 < p.transmitted < 0.99, (path.stem, p)


def test_the_read_back_carries_the_valves_initial_state(library, cfg):
    """GC API 0.5: GC-agent's molsieve check reads V3's initial state."""
    params = client_for(library, cfg).get(f"/methods/{TEMPLATE}/parameters").json()
    valves = params["parameters"]["valves"]
    assert [v["valve"] for v in valves] == list(range(1, 9))
    assert valves[2] == {"valve": 3, "initial_state": "ON"}


def test_an_unknown_method_ends_in_error_as_on_the_gc(library, cfg, tmp_path):
    state = run(client_for(library, cfg), "NO_SUCH_METHOD", tmp_path / "data")
    assert state["phase"] == "error"
    assert "MethodSwitchError" in state["message"]


def test_the_same_seed_gives_the_same_campaign(library, cfg, tmp_path):
    def campaign(folder: Path) -> list[np.ndarray]:
        client = client_for(library, cfg, seed=7)
        out = []
        for n in range(2):
            state = run(client, TEMPLATE, folder, label=f"inj{n}")
            channels = load_experiment_hdf5(client.get(f"/runs/{state['run_id']}/result").content)
            out.append(channels["FID1B"].signal)
        return out

    first, again = campaign(tmp_path / "a"), campaign(tmp_path / "b")
    assert np.array_equal(first[0], again[0]) and np.array_equal(first[1], again[1])
    assert not np.array_equal(first[0], first[1])  # each run draws its own noise


def test_the_gcs_clock_runs_as_brans_would(library, cfg, tmp_path):
    """Each injection is stamped on the simulator's clock, which moves on by the
    run and the cool-down after it (the gateway's instrument_h reads it)."""
    client = client_for(library, cfg)
    stamps = []
    for n in range(2):
        state = run(client, TEMPLATE, tmp_path / "data", label=f"inj{n}")
        result = client.get(f"/runs/{state['run_id']}/result").content
        stamps.append(load_experiment_hdf5(result)["FID1B"].per_injection_meta["injection_time"])
    gap_min = (stamps[1] - stamps[0]).total_seconds() / 60
    cond_length = 11.967  # the template's oven program
    overhead = cfg.cycle.base_min + cfg.cycle.per_c_min * (cfg_end_temp(library) - cfg_start_temp(library))
    assert gap_min == pytest.approx(cond_length + overhead, abs=0.02)


def test_the_gc_waits_for_a_valve_cycle_longer_than_the_run(library, cfg, tmp_path):
    """The data ends with the oven program, but the GC is ready for the next
    run only once the valve cycle has ended too (Bran, run_length_test)."""
    client = client_for(library, cfg)
    created = client.post("/methods", json={
        "source": TEMPLATE, "new_name": "SIM_LONG_VALVE",
        "gas_sampling_valve": {"load_time": 0.2, "inject_time": 16.0},
    })
    assert created.status_code == 200, created.text
    stamps = []
    for n in range(2):
        state = run(client, "SIM_LONG_VALVE", tmp_path / "data", label=f"inj{n}")
        channels = load_experiment_hdf5(client.get(f"/runs/{state['run_id']}/result").content)
        assert channels["FID1B"].retention_time[-1] == pytest.approx(11.967, abs=0.01)
        stamps.append(channels["FID1B"].per_injection_meta["injection_time"])
    # 16.2 min, longer than the oven program and its cooling (about 15 min).
    assert (stamps[1] - stamps[0]).total_seconds() / 60 == pytest.approx(16.2, abs=0.02)


def test_a_restart_carries_the_clock_on(library, cfg, tmp_path):
    """With a clock file, a restarted simulator starts where the last run left
    the clock, so a campaign never sees its GC's clock go back."""
    clock_file = tmp_path / "clock.txt"
    ahead = pd.Timestamp.now() + pd.Timedelta(hours=7)
    clock_file.write_text(ahead.isoformat() + "\n")
    controller = SimController(str(library), cfg, 1, clock_file=clock_file)
    assert controller.clock == ahead
    client = TestClient(create_app(controller, limits_file=LIMITS, method_dir=str(library),
                                   to_hdf5=result_bytes))
    run(client, TEMPLATE, tmp_path / "data")
    assert pd.Timestamp(clock_file.read_text().strip()) == controller.clock > ahead
    # A clock file behind now (an old one) never sets the clock back.
    clock_file.write_text("2020-01-01T00:00:00\n")
    assert SimController(str(library), cfg, 1, clock_file=clock_file).clock.year >= 2026


def cfg_start_temp(library):
    from gc_sim.method import read_parameters

    return read_parameters(library, TEMPLATE)["oven"]["initial_temp"]


def cfg_end_temp(library):
    from gc_sim.method import conditions, read_parameters

    c = conditions(read_parameters(library, TEMPLATE))
    return float(c.oven.at(np.array([c.run_length]))[0])


def test_brans_folder_names_work_through_a_path_map(cfg, tmp_path):
    """gc-sim serve maps Bran's ChemStation folders to its own, so the simulated
    setup's device file keeps Bran's method_dir and data_dir."""
    from gc_automation.server import PathMap
    from gc_sim.serve import BRAN_DATA, BRAN_METHODS

    lib, data = tmp_path / "methods", tmp_path / "data"
    shutil.copytree(TEMPLATES, lib)
    paths = PathMap([(BRAN_DATA, str(data)), (BRAN_METHODS, str(lib))])
    controller = SimController(str(lib), cfg, 1, paths)
    client = TestClient(create_app(controller, limits_file=LIMITS, method_dir=BRAN_METHODS,
                                   paths=paths, to_hdf5=result_bytes))
    assert any(m["name"] == TEMPLATE for m in client.get("/methods").json())
    r = client.post("/run", json={"method": TEMPLATE, "data_dir": BRAN_DATA, "method_dir": BRAN_METHODS,
                                  "experiment_name": "campaign", "timeout_s": 60})
    assert r.status_code == 200, r.text
    state = client.get(f"/runs/{r.json()['run_id']}").json()
    deadline = time.time() + 30
    while state["phase"] in ("starting", "running") and time.time() < deadline:
        time.sleep(0.02)
        state = client.get(f"/runs/{r.json()['run_id']}").json()
    assert state["phase"] == "done", state
    assert state["data_path"].startswith(BRAN_DATA)
    assert list((data / "campaign").glob("*.D/result.h5"))


@pytest.mark.parametrize("extra, host", [([], "127.0.0.1"), (["--host", "0.0.0.0"], "0.0.0.0")])
def test_serve_starts_the_gc_only_on_localhost_unless_told(tmp_path, monkeypatch, extra, host):
    """`gc-sim serve` starts no Tiled of its own (the setup's Tiled is a
    service), and listens on 127.0.0.1 unless --host says otherwise."""
    import uvicorn

    from gc_sim import serve

    started = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.update(kw, app=app))
    args = serve.build_parser().parse_args(
        ["serve", "--dir", str(tmp_path / "sim"), "--limits", str(LIMITS), *extra])
    serve.serve(args)
    assert started["host"] == host and started["port"] == 8031
    assert sorted(p.name for p in (tmp_path / "sim").iterdir()) == ["data", "methods"]
    for gone in ("--tiled-port", "--tiled-bridge", "--key-file"):
        with pytest.raises(SystemExit):
            serve.build_parser().parse_args(["serve", "--limits", "x", gone, "1"])


def test_a_fresh_starts_archive_keeps_the_templates_and_hides_the_rest(library, cfg):
    """POST /methods/archive, gc-automation's route, served by the simulator as is."""
    client = client_for(library, cfg)
    templates = sorted(p.stem for p in TEMPLATES.glob("*.M"))
    r = client.post("/methods", json={"source": TEMPLATE, "new_name": "AGENT_c_001"})
    assert r.status_code == 200, r.text
    r = client.post("/methods/archive", json={"keep": templates, "label": "2026-11-17-pub-1"})
    assert r.status_code == 200, r.text
    assert r.json()["archived"] == ["AGENT_c_001.M"]
    assert [m["name"] for m in client.get("/methods").json()] == templates
