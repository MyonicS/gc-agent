"""Tests for the /methods and /limits endpoints.

These endpoints are pure file I/O on a method library directory — no
ChemStation bridge involved — so no FakeMacro is needed: the controller is
constructed but never spoken to.
"""

from __future__ import annotations

import errno
import shutil
from dataclasses import asdict
from pathlib import Path

from fastapi.testclient import TestClient

from gc_automation import ChemStationBridge, GCController
from gc_automation.methods import load_limits
from gc_automation.server import PathMap, create_app

FIXTURES = Path(__file__).parent / "method_files"

LIMITS = load_limits()


def make_client(tmp_path: Path, method_dir: Path) -> TestClient:
    comm = tmp_path / "comm"
    comm.mkdir(exist_ok=True)
    # No macro answers in these tests; fast polling keeps the bridge's
    # best-effort counter reset in __init__ from stalling each test.
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    controller = GCController(bridge)
    return TestClient(create_app(controller, limits=LIMITS, method_dir=str(method_dir)))


def seed_library(tmp_path: Path) -> Path:
    library = tmp_path / "methods"
    library.mkdir()
    shutil.copy(FIXTURES / "TESTMETHOD_working.amx", library / "TESTMETHOD.amx")
    shutil.copytree(FIXTURES / "old_method_format.M", library / "OLDMETHOD.M")
    return library


def test_get_limits(tmp_path: Path) -> None:
    client = make_client(tmp_path, seed_library(tmp_path))
    resp = client.get("/limits")
    assert resp.status_code == 200
    assert resp.json() == asdict(LIMITS)


def test_list_methods(tmp_path: Path) -> None:
    client = make_client(tmp_path, seed_library(tmp_path))
    resp = client.get("/methods")
    assert resp.status_code == 200
    assert resp.json() == [
        {"name": "OLDMETHOD", "format": "M"},
        {"name": "TESTMETHOD", "format": "amx"},
    ]


def test_get_parameters_both_formats(tmp_path: Path) -> None:
    client = make_client(tmp_path, seed_library(tmp_path))

    amx = client.get("/methods/TESTMETHOD/parameters").json()
    assert amx["format"] == "amx"
    assert amx["parameters"]["oven"] == {
        "initial_temp": 80,
        "initial_hold": 1.4,
        "ramps": [{"rate": 35, "final_temp": 165, "hold_time": 0}],
    }

    m = client.get("/methods/OLDMETHOD/parameters").json()
    assert m["format"] == "M"
    assert m["parameters"]["oven"]["ramps"] == [
        {"rate": 15, "final_temp": 150, "hold_time": 2.5}
    ]
    assert m["parameters"]["gas_sampling_valve"] == {"load_time": 0.2, "inject_time": 9}
    # pressures in bar, under a key that says so
    assert m["parameters"]["inlets"][0] == {
        "inlet": 1,
        "pressure_bar": {
            "initial_value": 1.5,
            "initial_hold": 2.6,
            "ramps": [
                {"rate": 1.0, "final_value": 2.5, "hold_time": 4.5},
                {"rate": 1.0, "final_value": 1.5, "hold_time": 0},
            ],
        },
        "split_ratio": 4,
        "temperature": 250,
    }
    assert m["parameters"]["injection_source"] == "GC Valve"
    assert amx["parameters"]["injection_source"] is None

    assert client.get("/methods/NOPE/parameters").status_code == 404


def test_an_unreadable_share_is_503_with_the_reason(tmp_path: Path, monkeypatch) -> None:
    """A share whose SMB mount is down (2026-11-18: the share account's
    password expired on the liquid GC PC) raises OSError on any access; the
    server says so, not a bare 500."""
    client = make_client(tmp_path, seed_library(tmp_path))

    def key_expired(self: Path) -> bool:
        raise OSError(errno.EKEYEXPIRED, "Key has expired", str(self))

    monkeypatch.setattr(Path, "is_dir", key_expired)
    resp = client.get("/methods/TESTMETHOD/parameters")
    assert resp.status_code == 503
    assert "Key has expired" in resp.json()["detail"]


def test_the_read_back_carries_each_valves_initial_state(tmp_path: Path) -> None:
    """API 0.5: every valve's InitialState, its position before any run-time
    event (GC-agent's molsieve check needs valve 3's)."""
    client = make_client(tmp_path, seed_library(tmp_path))
    unknown = "UNKNOWN"
    m = client.get("/methods/OLDMETHOD/parameters").json()["parameters"]
    assert m["valves"] == [
        {"valve": n, "initial_state": state}
        for n, state in enumerate([unknown, unknown, "ON"] + [unknown] * 5, 1)
    ]
    amx = client.get("/methods/TESTMETHOD/parameters").json()["parameters"]
    assert [v["initial_state"] for v in amx["valves"]][:3] == ["OFF", unknown, "OFF"]
    # and in the read-back of a created method
    created = client.post("/methods", json={
        "source": "OLDMETHOD", "new_name": "COPY",
        "gas_sampling_valve": {"load_time": 0.2, "inject_time": 8}})
    assert created.status_code == 200, created.text
    assert created.json()["parameters"]["valves"] == m["valves"]


def test_inlet_pressures_are_written_in_bar(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    program = {
        "initial_value": 1.6,
        "initial_hold": 2,
        "ramps": [{"rate": 0.5, "final_value": 2.45, "hold_time": 3}],
    }
    resp = client.post(
        "/methods",
        json={"source": "OLDMETHOD", "new_name": "BAR", "inlet_pressures": [{"inlet": 1, "program": program}]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["parameters"]["inlets"][0]["pressure_bar"] == program

    # a client from before (bar x 1e6) is refused by the limits, not misread
    raw = {**program, "initial_value": 1_600_000}
    resp = client.post(
        "/methods",
        json={"source": "OLDMETHOD", "new_name": "RAW", "inlet_pressures": [{"inlet": 1, "program": raw}]},
    )
    assert resp.status_code == 422
    assert any("1600000" in v and "bar outside" in v for v in resp.json()["detail"]["limit_violations"])
    assert not (library / "RAW.M").exists()


def test_create_method_amx(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post(
        "/methods",
        json={
            "source": "TESTMETHOD",
            "new_name": "TESTMETHOD_hot",
            "oven": {
                "initial_temp": 80,
                "initial_hold": 1.4,
                "ramps": [{"rate": 35, "final_temp": 170, "hold_time": 0}],
            },
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "TESTMETHOD_hot"
    assert body["format"] == "amx"
    assert body["parameters"]["oven"]["ramps"][0]["final_temp"] == 170
    assert (library / "TESTMETHOD_hot.amx").is_file()
    # The new method shows up in the listing and reads back over HTTP.
    names = [m["name"] for m in client.get("/methods").json()]
    assert "TESTMETHOD_hot" in names


def test_create_method_m(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post(
        "/methods",
        json={
            "source": "OLDMETHOD",
            "new_name": "OLDMETHOD_slow",
            "oven": {
                "initial_temp": 35,
                "initial_hold": 1.3,
                "ramps": [{"rate": 10, "final_temp": 150, "hold_time": 2.5}],
            },
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["format"] == "M"
    assert (library / "OLDMETHOD_slow.M").is_dir()


def test_create_duplicate_refused(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    body = {
        "source": "OLDMETHOD",
        "new_name": "TWICE",
        "oven": {
            "initial_temp": 35,
            "initial_hold": 1.3,
            "ramps": [{"rate": 10, "final_temp": 150, "hold_time": 2.5}],
        },
    }
    assert client.post("/methods", json=body).status_code == 200
    resp = client.post("/methods", json=body)
    assert resp.status_code == 409
    assert "create-only" in resp.json()["detail"]


def test_create_over_limit_refused_and_nothing_written(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post(
        "/methods",
        json={
            "source": "OLDMETHOD",
            "new_name": "MELTDOWN",
            "oven": {
                "initial_temp": 35,
                "initial_hold": 1.3,
                "ramps": [{"rate": 999, "final_temp": 900, "hold_time": 0}],
            },
        },
    )
    assert resp.status_code == 422
    violations = resp.json()["detail"]["limit_violations"]
    assert any("rate" in v for v in violations)
    assert any("final_temp" in v for v in violations)
    assert not (library / "MELTDOWN.M").exists()


def test_create_unknown_source(tmp_path: Path) -> None:
    client = make_client(tmp_path, seed_library(tmp_path))
    resp = client.post(
        "/methods",
        json={
            "source": "GHOST",
            "new_name": "X",
            "oven": {"initial_temp": 50, "initial_hold": 1, "ramps": []},
        },
    )
    assert resp.status_code == 404


def test_method_dir_override_and_missing(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    other = tmp_path / "other_methods"
    other.mkdir()
    shutil.copy(FIXTURES / "TESTMETHOD_working.amx", other / "ELSEWHERE.amx")
    client = make_client(tmp_path, library)

    resp = client.get("/methods", params={"method_dir": str(other)})
    assert [m["name"] for m in resp.json()] == ["ELSEWHERE"]

    resp = client.get("/methods", params={"method_dir": str(tmp_path / "nope")})
    assert resp.status_code == 400


def test_get_parameters(tmp_path: Path) -> None:
    client = make_client(tmp_path, seed_library(tmp_path))
    resp = client.get("/methods/TESTMETHOD/parameters")
    assert resp.status_code == 200
    params = resp.json()["parameters"]
    assert params["oven"]["ramps"] == [{"rate": 35, "final_temp": 165, "hold_time": 0}]
    assert params["columns"][0]["mode"] == "CONSTANT_FLOW"
    assert params["columns"][1]["mode"] == "RAMPED_FLOW"
    assert len(params["columns"]) == 6
    assert len(params["inlets"]) == 2
    assert params["valve_events"] == [
        {"time": 0.38, "position": 1, "value": 1},
        {"time": 0.85, "position": 1, "value": 0},
    ]


def test_create_with_flow_and_valve_events(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post(
        "/methods",
        json={
            "source": "TESTMETHOD",
            "new_name": "TESTMETHOD_tuned",
            "column_flows": [
                {
                    "column": 2,
                    "program": {
                        "initial_value": 3,
                        "initial_hold": 0,
                        "ramps": [
                            {"rate": 20, "final_value": 16, "hold_time": 0.9},
                            {"rate": 20, "final_value": 17, "hold_time": 0},
                        ],
                    },
                }
            ],
            # the template's split of 28 at 17 mL/min is above the inlet's maximum
            "inlet_split_ratios": [{"inlet": 1, "split_ratio": 4}],
            "valve_events": [{"time": 0.5, "value": 0}, {"time": 0.9, "value": 1}],
        },
    )
    assert resp.status_code == 200, resp.text
    params = resp.json()["parameters"]
    assert params["columns"][1]["flow"]["ramps"][0]["final_value"] == 16
    assert [(e["time"], e["value"]) for e in params["valve_events"]] == [(0.5, 0), (0.9, 1)]
    # the oven program was not touched
    assert params["oven"]["ramps"][0]["final_temp"] == 165


def test_create_with_added_and_removed_valve_events(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    added = [
        {"time": 0.38, "position": 1, "value": 1},
        {"time": 0.85, "position": 1, "value": 0},
        {"time": 2.0, "position": 1, "value": 1},
    ]
    resp = client.post(
        "/methods",
        json={"source": "TESTMETHOD", "new_name": "THREE", "valve_events": added},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["parameters"]["valve_events"] == added

    # an event without a position keeps the valve of the template's event at
    # that index: [time, value] alone (clients before events could be added)
    resp = client.post(
        "/methods",
        json={"source": "TESTMETHOD", "new_name": "ONE", "valve_events": [{"time": 0.5, "value": 1}]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["parameters"]["valve_events"] == [{"time": 0.5, "position": 1, "value": 1}]


def test_create_with_gas_sampling_valve(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post(
        "/methods",
        json={
            "source": "OLDMETHOD",
            "new_name": "OLDMETHOD_gsv",
            "gas_sampling_valve": {"load_time": 0.2, "inject_time": 5.5},
        },
    )
    assert resp.status_code == 200, resp.text
    params = resp.json()["parameters"]
    assert params["gas_sampling_valve"] == {"load_time": 0.2, "inject_time": 5.5}
    # the oven program was not touched
    assert params["oven"]["ramps"][0]["final_temp"] == 150


def test_create_invalid_edits_rejected(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    base = {"source": "TESTMETHOD", "new_name": "BAD"}

    # editing a pressure-mode column's flow -> 422, nothing written
    resp = client.post(
        "/methods",
        json={
            **base,
            "column_flows": [
                {"column": 3, "program": {"initial_value": 5, "initial_hold": 0}}
            ],
        },
    )
    assert resp.status_code == 422
    assert "derived" in resp.json()["detail"]

    # an added valve event must name its valve -> 422
    resp = client.post(
        "/methods",
        json={
            **base,
            "valve_events": [
                {"time": 0.5, "value": 1},
                {"time": 0.9, "value": 0},
                {"time": 1.2, "value": 1},
            ],
        },
    )
    assert resp.status_code == 422
    assert "position is required" in resp.json()["detail"]

    # a valve the template does not switch (TESTMETHOD switches valve 1) -> 422
    resp = client.post(
        "/methods", json={**base, "valve_events": [{"time": 0.5, "position": 2, "value": 1}]}
    )
    assert resp.status_code == 422
    assert "only switches" in resp.json()["detail"]

    # valve time beyond the oven runtime (~3.8 min) -> 422 limit violation
    resp = client.post(
        "/methods",
        json={
            **base,
            "valve_events": [{"time": 0.5, "value": 0}, {"time": 10, "value": 1}],
        },
    )
    assert resp.status_code == 422
    assert any("never fire" in v for v in resp.json()["detail"]["limit_violations"])

    # out-of-range value (not 0/1) -> 422, structurally invalid
    resp = client.post(
        "/methods",
        json={
            **base,
            "valve_events": [{"time": 0.5, "value": 0}, {"time": 0.9, "value": 2}],
        },
    )
    assert resp.status_code == 422

    # gas-sampling valve inject_time outside the hard limits -> 422 limit violation
    resp = client.post(
        "/methods",
        json={**base, "gas_sampling_valve": {"load_time": 0.2, "inject_time": 20}},
    )
    assert resp.status_code == 422
    assert any(
        "gas_sampling_valve.inject_time" in v for v in resp.json()["detail"]["limit_violations"]
    )

    assert not (library / "BAD.amx").exists()


def test_create_with_split_ratio(tmp_path: Path) -> None:
    library = seed_library(tmp_path)
    client = make_client(tmp_path, library)
    base = {"source": "OLDMETHOD"}

    resp = client.post(
        "/methods",
        json={**base, "new_name": "SPLIT5", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 5}]},
    )
    assert resp.status_code == 200, resp.text
    inlets = resp.json()["parameters"]["inlets"]
    assert [i["split_ratio"] for i in inlets] == [5, 10]

    # more total flow than the front inlet may deliver -> 422 naming the range
    resp = client.post(
        "/methods",
        json={**base, "new_name": "SPLIT6", "inlet_split_ratios": [{"inlet": 1, "split_ratio": 6}]},
    )
    assert resp.status_code == 422
    assert any("split_ratio <=" in v for v in resp.json()["detail"]["limit_violations"])
    assert not (library / "SPLIT6.M").exists()


# -- liquid-injection GC (NEW_GC.md) ----------------------------------------------

LIQUID_LIMITS = load_limits(Path(__file__).parent / "limits" / "liquid_als_gc.json")


def make_liquid_client(tmp_path: Path) -> TestClient:
    library = tmp_path / "methods"
    library.mkdir()
    shutil.copytree(FIXTURES / "LIQUID_ALS.M", library / "LIQUID.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    app = create_app(GCController(bridge), limits=LIQUID_LIMITS, method_dir=str(library))
    return TestClient(app)


def test_liquid_parameters_and_inlet_temperature_edit(tmp_path: Path) -> None:
    client = make_liquid_client(tmp_path)
    params = client.get("/methods/LIQUID/parameters").json()["parameters"]
    assert params["injection_source"] == "GC Injector"
    assert params["inlets"][0]["temperature"] == 230
    assert params["columns"][0]["mode"] == "CONSTANT_FLOW"

    resp = client.post(
        "/methods",
        json={
            "source": "LIQUID",
            "new_name": "HOTTER",
            "inlet_temperatures": [{"inlet": 1, "temperature": 250}],
            "inlet_split_ratios": [{"inlet": 1, "split_ratio": 30}],
        },
    )
    assert resp.status_code == 200, resp.text
    inlet = resp.json()["parameters"]["inlets"][0]
    assert (inlet["temperature"], inlet["split_ratio"]) == (250, 30)


def test_liquid_edits_that_would_change_nothing_are_refused(tmp_path: Path) -> None:
    client = make_liquid_client(tmp_path)
    gsv = client.post(
        "/methods",
        json={"source": "LIQUID", "new_name": "G", "gas_sampling_valve": {"load_time": 0.1, "inject_time": 1}},
    )
    assert gsv.status_code == 422
    assert "injects with 'GC Injector'" in gsv.json()["detail"]
    pressure = client.post(
        "/methods",
        json={
            "source": "LIQUID",
            "new_name": "P",
            "inlet_pressures": [{"inlet": 1, "program": {"initial_value": 0.7, "initial_hold": 0}}],
        },
    )
    assert pressure.status_code == 422
    assert "edit column 1's flow instead" in pressure.json()["detail"]


def test_liquid_injection_volume_edit_and_read_back(tmp_path: Path) -> None:
    client = make_liquid_client(tmp_path)
    assert client.get("/methods/LIQUID/parameters").json()["parameters"]["injection_volume"] == 1
    assert client.get("/limits").json()["injection_volume_range"] == [0.1, 2]
    resp = client.post("/methods", json={"source": "LIQUID", "new_name": "V2", "injection_volume": 2})
    assert resp.status_code == 200, resp.text
    assert resp.json()["parameters"]["injection_volume"] == 2
    too_much = client.post("/methods", json={"source": "LIQUID", "new_name": "V3", "injection_volume": 3})
    assert too_much.status_code == 422
    assert "injection_volume=3.0 µL outside" in too_much.json()["detail"]["limit_violations"][0]
    assert not (tmp_path / "methods" / "V3.M").exists()


def test_inlet_temperature_limit_violation_is_422(tmp_path: Path) -> None:
    client = make_liquid_client(tmp_path)
    resp = client.post(
        "/methods",
        json={"source": "LIQUID", "new_name": "T", "inlet_temperatures": [{"inlet": 1, "temperature": 400}]},
    )
    assert resp.status_code == 422
    assert "inlet 1 temperature=400.0 degC outside" in resp.json()["detail"]["limit_violations"][0]
    assert not (tmp_path / "methods" / "T.M").exists()


def test_method_library_through_a_path_map(tmp_path: Path) -> None:
    """Server on the lab PC: GC_METHOD_DIR keeps ChemStation's name, the server
    reads and writes the mounted share."""
    mount = tmp_path / "mnt_methods"
    mount.mkdir()
    shutil.copytree(FIXTURES / "LIQUID_ALS.M", mount / "LIQUID.M")
    comm = tmp_path / "comm"
    comm.mkdir()
    bridge = ChemStationBridge(comm, poll_interval=0.001, receive_attempts=1)
    chemstation_dir = "C:\\Chem32\\1\\Methods\\Automation\\"
    app = create_app(
        GCController(bridge),
        limits=LIQUID_LIMITS,
        method_dir=chemstation_dir,
        paths=PathMap([(chemstation_dir, str(mount))]),
    )
    client = TestClient(app)
    assert [m["name"] for m in client.get("/methods").json()] == ["LIQUID"]
    resp = client.post(
        "/methods",
        json={"source": "LIQUID", "new_name": "LIQUID_240", "inlet_temperatures": [{"inlet": 1, "temperature": 240}]},
    )
    assert resp.status_code == 200, resp.text
    assert (mount / "LIQUID_240.M").is_dir()
    assert client.get("/methods", params={"method_dir": "C:\\Other"}).status_code == 400


# ---- POST /methods/archive: a fresh start's step (API 0.6) ------------------------------------

def big_library(tmp_path: Path) -> Path:
    library = seed_library(tmp_path)
    shutil.copytree(FIXTURES / "old_method_format.M", library / "AGENT_c_001.M")
    shutil.copy(FIXTURES / "TESTMETHOD_working.amx", library / "AGENT_c_002.amx")
    (library / "notes.txt").write_text("not a method")
    return library


def test_archive_moves_every_method_but_the_kept_ones_into_one_subfolder(tmp_path: Path) -> None:
    library = big_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post("/methods/archive", json={"keep": ["OLDMETHOD", "TESTMETHOD"],
                                                 "label": "2026-11-17-pub-1"})
    assert resp.status_code == 200
    assert resp.json() == {"folder": "_archive_2026-11-17-pub-1",
                           "archived": ["AGENT_c_001.M", "AGENT_c_002.amx"],
                           "kept": ["OLDMETHOD.M", "TESTMETHOD.amx"]}
    assert sorted(p.name for p in (library / "_archive_2026-11-17-pub-1").iterdir()) == [
        "AGENT_c_001.M", "AGENT_c_002.amx"]
    assert (library / "notes.txt").is_file()                 # not a method: left alone
    # the list shows the top level only: the kept methods
    assert [m["name"] for m in client.get("/methods").json()] == ["OLDMETHOD", "TESTMETHOD"]


def test_an_archived_method_cannot_be_named_through_its_folder(tmp_path: Path) -> None:
    library = big_library(tmp_path)
    client = make_client(tmp_path, library)
    client.post("/methods/archive", json={"keep": ["OLDMETHOD"], "label": "a"})
    resp = client.post("/methods", json={"source": "_archive_a/TESTMETHOD", "new_name": "X"})
    assert resp.status_code == 422 and "plain name" in resp.json()["detail"]
    resp = client.post("/methods", json={"source": "..", "new_name": "X"})
    assert resp.status_code == 422
    assert not (library / "X.amx").exists()


def test_archive_refuses_with_nothing_moved(tmp_path: Path) -> None:
    library = big_library(tmp_path)
    client = make_client(tmp_path, library)
    before = sorted(p.name for p in library.iterdir())
    for body, status in [
        ({"keep": [], "label": "a"}, 422),                              # would archive everything
        ({"keep": ["OLDMETHOD", "MISSING"], "label": "a"}, 422),        # a template not there
        ({"keep": ["OLDMETHOD"], "label": "../a"}, 422),                # a label that's a path
        ({"keep": ["../OLDMETHOD"], "label": "a"}, 422),
    ]:
        resp = client.post("/methods/archive", json=body)
        assert resp.status_code == status, body
    assert sorted(p.name for p in library.iterdir()) == before


def test_archive_refuses_a_subfolder_that_exists(tmp_path: Path) -> None:
    library = big_library(tmp_path)
    (library / "_archive_a").mkdir()
    client = make_client(tmp_path, library)
    resp = client.post("/methods/archive", json={"keep": ["OLDMETHOD"], "label": "a"})
    assert resp.status_code == 409
    assert (library / "AGENT_c_001.M").is_dir()


def test_archive_refuses_while_a_run_goes(tmp_path: Path, monkeypatch) -> None:
    from gc_automation import server

    monkeypatch.setattr(server.RunManager, "busy", property(lambda self: True))
    library = big_library(tmp_path)
    client = make_client(tmp_path, library)
    resp = client.post("/methods/archive", json={"keep": ["OLDMETHOD"], "label": "a"})
    assert resp.status_code == 409 and "run" in resp.json()["detail"]
    assert (library / "AGENT_c_001.M").is_dir() and not (library / "_archive_a").exists()
