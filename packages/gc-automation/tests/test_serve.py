"""The server's start off the GC PC: it refuses without the GC PC's folders
mounted (gc_automation/serve.py, mounts.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gc_automation import mounts, serve

ENV = {"GC_REQUIRE_CIFS": "1", "GC_COMM_DIR": "/mnt/gc/comm",
       "GC_PATH_MAP": "C:\\cs_data\\1\\Data\\Automation=/mnt/gc/data;C:\\Methods=/mnt/gc/methods"}


def proc_mounts(tmp_path: Path, *lines: str) -> Path:
    file = tmp_path / "mounts"
    file.write_text("".join(line + "\n" for line in lines))
    return file


def smb(point: str, kind: str = "cifs") -> str:
    return f"//192.0.2.11/GC_share {point} {kind} rw,relatime,vers=3.1.1,cache=none,uid=1000 0 0"


def test_the_folders_are_the_comm_folder_and_the_path_maps_local_ones():
    assert serve.folders(ENV) == ["/mnt/gc/comm", "/mnt/gc/data", "/mnt/gc/methods"]


def test_smb_mount_points_are_read_from_proc_mounts():
    text = "\n".join([smb("/mnt/gc/comm"), smb("/mnt/gc/data", "smb3"),
                      "systemd-1 /mnt/gc/methods autofs rw,relatime,fd=55 0 0",
                      smb("/mnt/with\\040space")])
    assert mounts.smb_mount_points(text) == {"/mnt/gc/comm", "/mnt/gc/data", "/mnt/with space"}


def test_an_automount_placeholder_is_not_a_mount(tmp_path):
    file = proc_mounts(tmp_path, smb("/mnt/gc/comm"), smb("/mnt/gc/data"),
                       "systemd-1 /mnt/gc/methods autofs rw,relatime 0 0")
    assert mounts.not_mounted(["/mnt/gc/comm", "/mnt/gc/data", "/mnt/gc/methods"], file) == ["/mnt/gc/methods"]


def test_a_mounted_share_on_top_of_its_automount_is_mounted(tmp_path):
    file = proc_mounts(tmp_path, "systemd-1 /mnt/gc/comm autofs rw 0 0", smb("/mnt/gc/comm"))
    assert mounts.not_mounted(["/mnt/gc/comm/"], file) == []


def test_each_folder_is_opened_first_so_an_automount_mounts(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(mounts.os, "listdir", lambda path: opened.append(path) or [])
    mounts.not_mounted(["/mnt/gc/comm", "/mnt/gc/data"], proc_mounts(tmp_path))
    assert opened == ["/mnt/gc/comm", "/mnt/gc/data"]


def test_the_check_names_every_folder_not_mounted(tmp_path, monkeypatch):
    monkeypatch.setattr(mounts, "MOUNTS", proc_mounts(tmp_path, smb("/mnt/gc/data")))
    problem = serve.check(ENV)
    assert problem.startswith("not started: /mnt/gc/comm, /mnt/gc/methods are not mounted from the GC PC")


def test_with_every_folder_mounted_the_server_may_start(tmp_path, monkeypatch):
    monkeypatch.setattr(mounts, "MOUNTS", proc_mounts(
        tmp_path, smb("/mnt/gc/comm"), smb("/mnt/gc/data"), smb("/mnt/gc/methods")))
    assert serve.check(ENV) is None


def test_without_gc_require_cifs_nothing_is_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(mounts, "MOUNTS", proc_mounts(tmp_path))
    assert serve.check({**ENV, "GC_REQUIRE_CIFS": ""}) is None
    assert serve.check({k: v for k, v in ENV.items() if k != "GC_REQUIRE_CIFS"}) is None


def test_main_exits_with_2_and_one_line_and_never_starts_uvicorn(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mounts, "MOUNTS", proc_mounts(tmp_path))
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("uvicorn started"))
    assert serve.main(["--host", "0.0.0.0", "--port", "8000"]) == serve.NOT_MOUNTED
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "not mounted from the GC PC" in err


def test_main_starts_the_default_app_when_the_folders_are_mounted(tmp_path, monkeypatch):
    monkeypatch.setattr(mounts, "MOUNTS", proc_mounts(
        tmp_path, smb("/mnt/gc/comm"), smb("/mnt/gc/data"), smb("/mnt/gc/methods")))
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    import uvicorn
    started = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.update(app=app, **kw))
    assert serve.main(["--host", "0.0.0.0", "--port", "8000"]) == 0
    assert started == {"app": "gc_automation.server:build_default_app", "factory": True,
                       "host": "0.0.0.0", "port": 8000}
