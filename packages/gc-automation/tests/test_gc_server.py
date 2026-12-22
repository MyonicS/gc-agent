"""FastAPI server tests — exercise the full HTTP path on Linux via FakeMacro.

This is the off-instrument rehearsal of "start a method from the Linux server":
the FastAPI TestClient stands in for the Linux HTTP client, and FakeMacro stands
in for ChemStation. If this passes, the real test is just pointing the client at
the GC PC's IP.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gc_automation import ChemStationBridge, GCController
from gc_automation.server import PathMap, create_app, parse_path_map, parse_vials

from fake_macro import FakeMacro


def build_client(
    tmp_path: Path,
    allowed_ips: set[str] | None = None,
    run_duration: float = 0.2,
    als_vials: list[int] | None = None,
    frozen_registers: set[str] | None = None,
    pre_run: list[tuple[str, float]] | None = None,
    post_run: list[tuple[str, float]] | None = None,
    start_timeout: float = 60.0,
    paths: PathMap | None = None,
) -> tuple[TestClient, FakeMacro]:
    fake = FakeMacro(
        tmp_path,
        string_registers={
            "AcqStatus$": "PRERUN",
            "_DATAPath$": r"C:\cs_data\1\Data",
            "_DATAFILE1$": "smoke_test 001.D",
            "_METHPATH$": r"c:\cs_data\1\Methods",
            "_SEQUENCEPATHS$": r"c:\cs_data\1\Sequence",
            "_DATAPATHS$": r"C:\cs_data\1\Data\|D:\lab\Exports\GC_2",
        },
        numeric_registers={},
        run_duration=run_duration,
        frozen_registers=frozen_registers,
        pre_run=pre_run or (),
        post_run=post_run or (),
        local_path=paths.local if paths else None,
    )
    fake.__enter__()
    bridge = ChemStationBridge(tmp_path, poll_interval=0.005, receive_attempts=400)
    controller = GCController(
        bridge,
        settle_checks=2,
        settle_interval=0.02,
        done_poll=0.02,
        start_timeout=start_timeout,
    )
    app = create_app(controller, allowed_ips=allowed_ips, als_vials=als_vials, paths=paths,
                     data_settle_s=0.02)
    return TestClient(app), fake


def test_health_and_dirs(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        health = client.get("/health").json()
        assert health["ok"] is True
        assert health["busy"] is False
        assert health["status"] == "PRERUN"

        dirs = client.get("/dirs").json()
        assert dirs["method_dir"] == r"c:\cs_data\1\Methods"
        assert dirs["data_dirs"] == ["C:\\cs_data\\1\\Data\\", r"D:\lab\Exports\GC_2"]
    finally:
        fake.__exit__()


def test_run_lifecycle(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        resp = client.post(
            "/run",
            json={
                "method": "BRAN_RWGS_EmTrFK_2025_final",
                "data_dir": str(tmp_path / "data"),
                "experiment_name": "smoke_test",
                "timeout_s": 30,
            },
        )
        assert resp.status_code == 200
        run_id = resp.json()["run_id"]

        # Poll until the run reports done (mirrors the ophyd-async trigger loop).
        deadline = time.time() + 10
        phase = "starting"
        while time.time() < deadline:
            phase = client.get(f"/runs/{run_id}").json()["phase"]
            if phase in ("done", "error", "stopped"):
                break
            time.sleep(0.05)

        assert phase == "done", client.get(f"/runs/{run_id}").json()
        data = client.get(f"/runs/{run_id}/data").json()
        # deterministic layout: <data_dir>/<experiment_name>/<run_id>.D
        expected = os.path.join(str(tmp_path / "data"), "smoke_test", f"{run_id}.D")
        assert data["data_path"] == expected
    finally:
        fake.__exit__()


def test_run_uses_experiment_dir_and_run_id_filename(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    data_dir = tmp_path / "data"
    try:
        resp = client.post(
            "/run",
            json={
                "method": "M",
                "data_dir": str(data_dir),
                "experiment_name": "RWGS screen/July",  # sanitized to a folder
                "label": "350C",
                "timeout_s": 30,
            },
        )
        run_id = resp.json()["run_id"]

        # wait for the run thread to issue RunMethod
        deadline = time.time() + 5
        while time.time() < deadline and not fake.last_run_cmd:
            time.sleep(0.02)

        exp_dir = data_dir / "RWGS-screen-July"
        # the experiment directory was created, and RunMethod targeted it with
        # the run_id as the .D file name
        assert exp_dir.is_dir()
        assert f'"{exp_dir}"' in fake.last_run_cmd
        assert f'"{run_id}"' in fake.last_run_cmd
        assert run_id.startswith("350C-")
    finally:
        fake.__exit__()


def test_second_run_while_busy_is_rejected(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        first = client.post(
            "/run",
            json={
                "method": "M",
                "data_dir": str(tmp_path / "data"),
                "experiment_name": "a",
                "timeout_s": 30,
            },
        )
        assert first.status_code == 200
        second = client.post(
            "/run",
            json={
                "method": "M",
                "data_dir": str(tmp_path / "data"),
                "experiment_name": "b",
                "timeout_s": 30,
            },
        )
        assert second.status_code == 409
    finally:
        fake.__exit__()


def test_unknown_run_id_404(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        assert client.get("/runs/deadbeef").status_code == 404
    finally:
        fake.__exit__()


def test_label_makes_readable_run_id(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        resp = client.post(
            "/run",
            json={
                "method": "M",
                "data_dir": str(tmp_path / "data"),
                "experiment_name": "rwgs",
                "label": "RWGS 350C/run#1",  # spaces + odd chars get sanitized
                "timeout_s": 30,
            },
        )
        run_id = resp.json()["run_id"]
        assert run_id.startswith("RWGS-350C-run-1-")
        assert " " not in run_id and "/" not in run_id
    finally:
        fake.__exit__()


def _run_to_done(client: TestClient, data_dir: Path) -> str:
    resp = client.post(
        "/run",
        json={
            "method": "M",
            "data_dir": str(data_dir),
            "experiment_name": "exp",
            "timeout_s": 30,
        },
    )
    run_id = resp.json()["run_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        if client.get(f"/runs/{run_id}").json()["phase"] == "done":
            break
        time.sleep(0.05)
    return run_id


def test_result_returns_hdf5_when_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = build_client(tmp_path)
    monkeypatch.setattr(
        "gc_automation.parsing.parse_to_hdf5", lambda data_path, name: b"FAKE-HDF5"
    )
    try:
        run_id = _run_to_done(client, tmp_path / "data")
        r = client.get(f"/runs/{run_id}/result")
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/octet-stream"
        assert r.content == b"FAKE-HDF5"
        assert f'{run_id}.h5' in r.headers["content-disposition"]
    finally:
        fake.__exit__()


def test_result_uses_the_function_given_to_create_app(tmp_path: Path) -> None:
    # A second backend (the simulated GC, packages/gc-sim) brings its own
    # conversion from a run's data to HDF5; the default stays parse_to_hdf5.
    fake = FakeMacro(
        tmp_path,
        string_registers={"AcqStatus$": "PRERUN"},
        numeric_registers={},
        run_duration=0.2,
    )
    fake.__enter__()
    bridge = ChemStationBridge(tmp_path, poll_interval=0.005, receive_attempts=400)
    controller = GCController(bridge, settle_checks=2, settle_interval=0.02, done_poll=0.02)
    seen = []

    def to_hdf5(data_path: str, name: str) -> bytes:
        seen.append((data_path, name))
        return b"SIMULATED"

    client = TestClient(create_app(controller, to_hdf5=to_hdf5, data_settle_s=0.02))
    try:
        run_id = _run_to_done(client, tmp_path / "data")
        r = client.get(f"/runs/{run_id}/result")
        assert r.status_code == 200
        assert r.content == b"SIMULATED"
        assert seen == [(os.path.join(str(tmp_path / "data"), "exp", f"{run_id}.D"), run_id)]
    finally:
        fake.__exit__()


def test_result_501_for_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, fake = build_client(tmp_path)
    monkeypatch.setattr(
        "gc_automation.parsing.parse_to_hdf5", lambda data_path, name: b"x"
    )
    try:
        run_id = _run_to_done(client, tmp_path / "data")
        assert client.get(f"/runs/{run_id}/result?format=json").status_code == 501
    finally:
        fake.__exit__()


def test_result_409_when_not_done(tmp_path: Path) -> None:
    # long fake run so the run is still 'running' when we ask for the result
    client, fake = build_client(tmp_path, run_duration=30.0)
    try:
        resp = client.post(
            "/run",
            json={
                "method": "M",
                "data_dir": str(tmp_path / "data"),
                "experiment_name": "exp",
                "timeout_s": 60,
            },
        )
        run_id = resp.json()["run_id"]
        deadline = time.time() + 5
        while time.time() < deadline:
            if client.get(f"/runs/{run_id}").json()["phase"] == "running":
                break
            time.sleep(0.02)
        assert client.get(f"/runs/{run_id}/result").status_code == 409
    finally:
        fake.__exit__()


def test_result_404_unknown_run(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        assert client.get("/runs/nope/result").status_code == 404
    finally:
        fake.__exit__()


def test_ip_allowlist_blocks_others(tmp_path: Path) -> None:
    # TestClient presents client host "testclient"; allow a different IP only.
    client, fake = build_client(tmp_path, allowed_ips={"192.0.2.30"})
    try:
        assert client.get("/health").status_code == 403
    finally:
        fake.__exit__()


def test_ip_allowlist_permits_listed(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path, allowed_ips={"testclient"})
    try:
        assert client.get("/health").status_code == 200
    finally:
        fake.__exit__()


# -- autosampler vials (NEW_GC.md §8) --------------------------------------------------


def _wait_for_end(client: TestClient, run_id: str) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        state = client.get(f"/runs/{run_id}").json()
        if state["phase"] not in ("starting", "running"):
            return state
        time.sleep(0.02)
    raise AssertionError("run did not end")


def test_washes_before_the_injection_are_not_the_end_of_the_run(tmp_path: Path) -> None:
    """Liquid GC: NOTREADY while the oven cools, then PRERUN during the washes,
    then RUN. Only RUN starts the run; the washes must not look like its end."""
    client, fake = build_client(
        tmp_path, run_duration=0.3, pre_run=[("NOTREADY", 0.3), ("PRERUN", 2.0)]
    )
    try:
        resp = client.post("/run", json=_run_body(tmp_path))
        run_id = resp.json()["run_id"]
        time.sleep(0.6)  # in the washes, well past the settle checks (2 x 0.02 s)
        assert client.get(f"/runs/{run_id}").json()["phase"] == "starting"
        state = _wait_for_end(client, run_id)
        assert state["phase"] == "done", state
    finally:
        fake.__exit__()


def test_run_that_does_not_start_in_time_is_stopped(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path, pre_run=[("PRERUN", 5.0)], start_timeout=0.2)
    try:
        resp = client.post("/run", json=_run_body(tmp_path))
        state = _wait_for_end(client, resp.json()["run_id"])
        assert state["phase"] == "error"
        assert "did not start acquiring" in state["message"]
        assert "StopMethod" in fake.commands
    finally:
        fake.__exit__()


def _run_body(tmp_path: Path, **extra: object) -> dict:
    return {
        "method": "LIQUID",
        "data_dir": str(tmp_path / "data"),
        "experiment_name": "vials",
        "timeout_s": 30,
        **extra,
    }


def test_run_sets_the_vial_between_load_and_run(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path, als_vials=[1, 2, 3])
    try:
        assert client.get("/health").json()["als_vials"] == [1, 2, 3]
        resp = client.post("/run", json=_run_body(tmp_path, vial=2))
        assert resp.status_code == 200, resp.text
        assert resp.json()["vial"] == 2
        state = _wait_for_end(client, resp.json()["run_id"])
        assert state["phase"] == "done", state
        assert state["vial"] == 2
        assert fake.numeric_registers["_ALSBOTTLE1"] == 2
        order = [c.split()[0] for c in fake.commands if c.split()[0] in ("LoadMethod", "_ALSBOTTLE1", "RunMethod")]
        assert order == ["LoadMethod", "_ALSBOTTLE1", "RunMethod"]
    finally:
        fake.__exit__()


def test_autosampler_gc_refuses_a_run_without_a_valid_vial(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path, als_vials=[1, 2, 3])
    try:
        missing = client.post("/run", json=_run_body(tmp_path))
        assert missing.status_code == 422
        assert "name a vial" in missing.json()["detail"]
        wrong = client.post("/run", json=_run_body(tmp_path, vial=7))
        assert wrong.status_code == 422
        assert not any(c.startswith(("LoadMethod", "RunMethod")) for c in fake.commands)
        assert client.get("/health").json()["busy"] is False
    finally:
        fake.__exit__()


def test_gc_without_autosampler_refuses_a_vial(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path)
    try:
        resp = client.post("/run", json=_run_body(tmp_path, vial=1))
        assert resp.status_code == 422
        assert "no autosampler" in resp.json()["detail"]
    finally:
        fake.__exit__()


def test_vial_that_does_not_read_back_stops_the_run(tmp_path: Path) -> None:
    """ChemStation ignoring the assignment must not lead to a run from a stale vial."""
    client, fake = build_client(tmp_path, als_vials=[1, 2, 3], frozen_registers={"_ALSBOTTLE1"})
    try:
        resp = client.post("/run", json=_run_body(tmp_path, vial=3))
        state = _wait_for_end(client, resp.json()["run_id"])
        assert state["phase"] == "error"
        assert "VialError" in state["message"]
        assert not any(c.startswith("RunMethod") for c in fake.commands)
    finally:
        fake.__exit__()


@pytest.mark.parametrize(
    "text, vials",
    [("1,2,3", [1, 2, 3]), ("1-3", [1, 2, 3]), (" 3, 1-2 ,", [1, 2, 3]), ("7", [7])],
)
def test_parse_vials(text: str, vials: list[int]) -> None:
    assert parse_vials(text) == vials


@pytest.mark.parametrize("text", ["", ",", "0", "3-1", "a", "1-b"])
def test_parse_vials_refuses_bad_input(text: str) -> None:
    with pytest.raises(ValueError):
        parse_vials(text)


def test_path_map_translates_chemstation_folders() -> None:
    paths = parse_path_map(r"D:\Work\Automation_data=/mnt/gc/data; C:\Chem32\1\Methods\Automation\=/mnt/gc/methods")
    assert paths.local(r"D:\Work\Automation_data") == "/mnt/gc/data"
    assert paths.local(r"d:\work\automation_data\Exp 1\run.D") == "/mnt/gc/data/Exp 1/run.D"
    assert paths.local("C:\\Chem32\\1\\Methods\\Automation\\") == "/mnt/gc/methods"
    assert paths.join(r"D:\Work\Automation_data", "exp") == r"D:\Work\Automation_data\exp"
    for outside in (r"D:\Work\Automation_data_old", r"D:\Work\Automation_data\..\..\Windows", r"E:\x"):
        with pytest.raises(ValueError):
            paths.local(outside)
    # No map: the server is on the GC PC, both names are the same.
    assert PathMap().local(r"C:\cs_data\1\Data") == r"C:\cs_data\1\Data"


@pytest.mark.parametrize("text", ["", ";", r"D:\Work", r"=/mnt/gc", r"D:\Work="])
def test_parse_path_map_refuses_bad_input(text: str) -> None:
    with pytest.raises(ValueError):
        parse_path_map(text)


def test_run_through_a_path_map(tmp_path: Path) -> None:
    """Server on the lab PC, GC PC's data folder mounted: ChemStation gets its own
    path names, the server finds the .D in the mount."""
    mount = tmp_path / "mnt_data"
    paths = PathMap([(r"D:\Work\Automation_data", str(mount))])
    client, fake = build_client(tmp_path, paths=paths)
    try:
        body = {"method": "M", "data_dir": r"D:\Work\Automation_data", "experiment_name": "exp", "timeout_s": 30}
        resp = client.post("/run", json=body)
        assert resp.status_code == 200, resp.text
        run_id = resp.json()["run_id"]
        state = _wait_for_end(client, run_id)
        assert state["phase"] == "done", state
        assert f'"D:\\Work\\Automation_data\\exp",, "{run_id}"' in fake.last_run_cmd
        assert state["data_path"] == f"D:\\Work\\Automation_data\\exp\\{run_id}.D"
        assert (mount / "exp" / f"{run_id}.D").is_dir()

        outside = client.post("/run", json={**body, "data_dir": r"C:\cs_data\1\Data"})
        assert outside.status_code == 422
        assert "GC_PATH_MAP" in outside.json()["detail"]
    finally:
        fake.__exit__()


# -- the data before the GC is ready again (0.7) -----------------------------------------


def _wait_for(check, seconds: float = 10.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def test_done_comes_while_the_oven_cools_and_the_server_stays_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The liquid GC, measured 2026-11-23: RUN, then NOTREADY while the oven
    cools, then PRERUN. The data is out at the end of RUN; no next run is sent
    until the GC is ready again."""
    monkeypatch.setattr(
        "gc_automation.parsing.parse_to_hdf5", lambda data_path, name: b"FAKE-HDF5"
    )
    client, fake = build_client(tmp_path, run_duration=0.2, post_run=[("NOTREADY", 3.0)])
    try:
        run_id = client.post("/run", json=_run_body(tmp_path)).json()["run_id"]
        _wait_for(lambda: client.get(f"/runs/{run_id}").json()["phase"] == "done")
        # still cooling: the data is there, the server is busy
        assert fake._acq_status() == "NOTREADY"
        assert client.get(f"/runs/{run_id}/result").content == b"FAKE-HDF5"
        health = client.get("/health").json()
        assert health["busy"] is True
        assert health["status"] == "finishing"
        assert client.post("/run", json=_run_body(tmp_path)).status_code == 409

        _wait_for(lambda: client.get("/health").json()["busy"] is False)
        assert client.get("/health").json()["status"] == "PRERUN"
        assert client.get(f"/runs/{run_id}").json()["phase"] == "done"
    finally:
        fake.__exit__()


def test_a_stopped_run_stays_stopped(tmp_path: Path) -> None:
    client, fake = build_client(tmp_path, run_duration=0.5)
    try:
        run_id = client.post("/run", json=_run_body(tmp_path)).json()["run_id"]
        _wait_for(lambda: client.get(f"/runs/{run_id}").json()["phase"] == "running")
        assert client.post(f"/runs/{run_id}/stop").json()["phase"] == "stopped"
        time.sleep(1.0)  # past the run's end: the run thread saw acquisition end
        assert client.get(f"/runs/{run_id}").json()["phase"] == "stopped"
        assert client.get("/health").json()["busy"] is False
    finally:
        fake.__exit__()


@pytest.mark.parametrize("after", [0.0, 0.01, 0.03, 0.06, 0.1, 0.15, 0.2, 0.3])
def test_a_stop_holds_whenever_it_comes(tmp_path: Path, after: float) -> None:
    """While the method loads, before RUN, at the start of RUN, during it: the
    stop is never undone by the run starting, and never starts the run."""
    client, fake = build_client(tmp_path, run_duration=2.0, pre_run=[("NOTREADY", 0.1)])
    try:
        run_id = client.post("/run", json=_run_body(tmp_path)).json()["run_id"]
        time.sleep(after)
        answer = client.post(f"/runs/{run_id}/stop")
        assert (answer.status_code, answer.json()["phase"]) == (200, "stopped")
        sent = list(fake.commands)
        started = [i for i, c in enumerate(sent) if c.startswith("RunMethod")]
        stopped = [i for i, c in enumerate(sent) if c == "StopMethod"]
        assert len(started) == len(stopped) <= 1 and started <= stopped
        time.sleep(0.2)
        assert client.get(f"/runs/{run_id}").json()["phase"] == "stopped"
        assert [c for c in fake.commands if c.startswith("RunMethod")] == [sent[i] for i in started]
    finally:
        fake.__exit__()


@pytest.mark.parametrize("key, value", [("method", 'X", "Y'), ("method", "X\nExit"),
                                        ("method_dir", 'C:\\M"'), ("data_dir", 'C:\\D"')])
def test_a_name_that_would_leave_its_quotes_is_refused(tmp_path: Path, key: str, value: str) -> None:
    client, fake = build_client(tmp_path)
    try:
        answer = client.post("/run", json={**_run_body(tmp_path), key: value})
        assert answer.status_code == 422 and key in answer.json()["detail"]
        time.sleep(0.1)
        assert not [c for c in fake.commands if c.startswith(("LoadMethod", "RunMethod"))]
    finally:
        fake.__exit__()


def test_data_written_needs_a_file_and_no_empty_signal() -> None:
    from gc_automation.server import data_written

    assert data_written({}) is False
    assert data_written({"FID1A.ch": (0, 1.0), "RUN.LOG": (210, 1.0)}) is False
    assert data_written({"FID1A.ch": (199344, 2.0), "RUN.LOG": (2082, 2.0)}) is True
    assert data_written({"result.h5": (5000, 1.0), "empty.txt": (0, 1.0)}) is True


def test_the_data_waits_for_the_signal_file(tmp_path: Path) -> None:
    """A .ch still empty (the run's end not written yet) is not data; once
    written and unchanged for the settle time, it is."""
    from gc_automation.server import RunManager

    folder = tmp_path / "run.D"
    folder.mkdir()
    (folder / "FID1A.ch").touch()
    manager = RunManager(controller=None, data_settle_s=0.02)
    assert manager._wait_for_data(folder, deadline=time.time() + 0.2) is False
    (folder / "FID1A.ch").write_bytes(b"signal")
    assert manager._wait_for_data(folder, deadline=time.time() + 0.2) is True


def test_no_answer_from_the_gc_is_not_the_end_of_acquisition() -> None:
    """A status read that fails (NORESPONSE) says nothing about the run."""
    from gc_automation.status import ErrorStatus, RunningStatus

    class Scripted(GCController):
        def __init__(self, statuses):
            super().__init__(bridge=None, settle_interval=0.0, done_poll=0.0)
            self.statuses = list(statuses)

        def status(self):
            return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    gc = Scripted([RunningStatus.RUN] + [ErrorStatus.NORESPONSE] * 6 + [RunningStatus.RUN])
    assert gc.wait_until_acquired(timeout=0.2) is False
    gc = Scripted([RunningStatus.RUN, ErrorStatus.NORESPONSE, RunningStatus.NOTREADY])
    assert gc.wait_until_acquired(timeout=1.0) is True
