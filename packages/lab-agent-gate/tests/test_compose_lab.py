"""The lab project, gc-agent-lab: its compose file as `gc-agent up` writes it,
rendered by `docker compose config` without the daemon.
Skipped where the compose plugin is not installed."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from fakes import repo_lab
from lab_agent_gate import gc_agent
from test_compose import compose_available

REPO = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(not compose_available(), reason="no docker compose plugin")


LAB_YAML = ("page: {url: 'http://localhost:8420', user: Anna}\n"
            "notifier: {kind: none}\n"
            "rates: {questions_per_hour: 10, alerts_per_hour: 30}\n")


def render(tmp_path, setups: list[str], lab_yaml: str = LAB_YAML) -> tuple[dict, dict]:
    """(the rendered lab project, the page's settings) for a lab folder with these setups."""
    repo_lab(tmp_path / "lab", *setups, lab_yaml=lab_yaml)
    mp = pytest.MonkeyPatch()
    mp.setenv("GC_AGENT_LAB", str(tmp_path / "lab"))
    try:
        text = gc_agent.compose_lab()
    finally:
        mp.undo()
    path = tmp_path / "lab-project.yaml"
    path.write_text(text)
    r = subprocess.run(["docker", "compose", "--project-name", "gc-agent-lab", "--file", str(path),
                        "config", "--format", "json"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    project = json.loads(r.stdout)
    settings = json.loads(project["services"]["gc-agent-web"]["environment"]["GC_AGENT_WEB_CONFIG"])
    return project, settings


@pytest.fixture
def one(tmp_path):
    return render(tmp_path, ["sim-gc"])


@pytest.fixture
def two(tmp_path):
    return render(tmp_path, ["sim-gc", "bran"])


def binds(service: dict) -> dict[str, dict]:
    return {v["target"]: v for v in service.get("volumes", []) if v["type"] == "bind"}


def test_two_services_and_no_published_port(one):
    project, _ = one
    assert set(project["services"]) == {"gc-agent-web", "caddy"}
    for s in project["services"].values():
        assert not s.get("ports"), s


def test_the_page_is_in_the_bridges_group_and_nothing_else_is(two):
    project, _ = two
    web, caddy = project["services"]["gc-agent-web"], project["services"]["caddy"]
    assert web["group_add"] == ["1100"] and web["user"] == "1000:1000"
    assert "group_add" not in caddy and caddy["user"] == "1000:1000"


def test_each_setups_socket_and_network_are_its_own_projects(two):
    project, settings = two
    volumes = {k: v["name"] for k, v in project["volumes"].items()}
    assert volumes == {"bridge_sim-gc": "gc-agent-sim-gc_bridge_sock",
                       "bridge_bran": "gc-agent-bran_bridge_sock"}
    assert all(v["external"] for v in project["volumes"].values())
    assert {v["name"] for v in project["networks"].values()} == {"gc-agent-sim-gc_lab_net",
                                                                  "gc-agent-bran_lab_net"}
    web = project["services"]["gc-agent-web"]
    sockets = {v["target"] for v in web["volumes"] if v["type"] == "volume"}
    assert sockets == {"/run/pi-bridge/sim-gc", "/run/pi-bridge/bran"}
    assert [s["bridge_socket"] for s in settings["setups"]] == [
        "/run/pi-bridge/bran/bridge.sock", "/run/pi-bridge/sim-gc/bridge.sock"]


def test_scratch_is_read_only_and_state_and_exchange_writable(two):
    project, settings = two
    web = binds(project["services"]["gc-agent-web"])
    for s in settings["setups"]:
        assert web[s["scratch_dir"]].get("read_only") is True
        assert not web[s["state_dir"]].get("read_only")
        assert not web[s["exchange_dir"]].get("read_only")
        key_folder = str(Path(s["tiled_ro_key_file"]).parent)
        assert web[key_folder].get("read_only") is True and key_folder.endswith(f"tiled/{s['name']}/ro")
    # no secrets folder, no writer key, no lab folder
    assert not [t for t in web if t.endswith(("/secrets", "/writer")) or t == str(Path(settings["settings_dir"]).parent)]


def test_the_page_sees_the_settings_read_only_without_their_git_and_each_copy(two, tmp_path):
    project, settings = two
    service = project["services"]["gc-agent-web"]
    web = binds(service)
    assert settings["settings_dir"] == str(tmp_path / "lab" / "settings")
    assert web[settings["settings_dir"]]["read_only"] is True and settings["edit_settings"] is False
    covers = [v for v in service["volumes"] if v["type"] == "tmpfs"]
    assert [v["target"] for v in covers] == [settings["settings_dir"] + "/.git"]
    for s in settings["setups"]:
        assert s["settings_copies"] == str(tmp_path / "lab" / "data" / s["name"] / "settings")
        assert web[s["settings_copies"]]["read_only"] is True


def test_lab_yamls_edit_settings_makes_only_the_settings_folder_writable(tmp_path):
    # a prototype: the page saves files; their .git stays covered
    project, settings = render(tmp_path, ["sim-gc"],
                               LAB_YAML.replace("user: Anna}", "user: Anna, edit_settings: true}"))
    service = project["services"]["gc-agent-web"]
    web = binds(service)
    assert settings["edit_settings"] is True and not web[settings["settings_dir"]].get("read_only")
    assert [v["target"] for v in service["volumes"] if v["type"] == "tmpfs"] == [settings["settings_dir"] + "/.git"]
    for s in settings["setups"]:
        assert web[s["settings_copies"]]["read_only"] is True and web[s["scratch_dir"]]["read_only"] is True


def test_caddy_has_no_network_and_only_its_two_sockets(one, tmp_path):
    project, _ = one
    caddy = project["services"]["caddy"]
    assert caddy["network_mode"] == "none"
    assert set(binds(caddy)) == {"/etc/caddy/Caddyfile", "/run/gc-agent-tunnel", "/run/gc-agent-web"}
    assert binds(caddy)["/run/gc-agent-tunnel"]["source"] == str(tmp_path / "lab" / "web")
    assert (tmp_path / "lab" / "web").stat().st_mode & 0o777 == 0o700
    assert caddy["image"].startswith("caddy@sha256:")
    assert caddy["environment"]["GC_AGENT_PAGE_USER"] == "Anna"


def test_lab_yamls_local_port_publishes_caddy_on_127_0_0_1_only(tmp_path):
    project, _ = render(tmp_path, ["sim-gc"],
                        LAB_YAML.replace("user: Anna}", "user: Anna, local_port: 8420}"))
    caddy = project["services"]["caddy"]
    assert not caddy.get("network_mode") and list(caddy["networks"]) == ["page"]
    assert [(p["host_ip"], p["published"], p["target"]) for p in caddy["ports"]] == [("127.0.0.1", "8420", 8420)]
    assert "page" in project["networks"]
    # the page's own container doesn't join it, and keeps no port
    web = project["services"]["gc-agent-web"]
    assert "page" not in web["networks"] and "ports" not in web
    assert set(binds(caddy)) == {"/etc/caddy/Caddyfile", "/run/gc-agent-tunnel", "/run/gc-agent-web"}


def test_both_are_hardened(one):
    project, _ = one
    for name, s in project["services"].items():
        assert s["read_only"] is True and s["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in s["security_opt"], name


def test_the_settings_reach_each_setups_services_by_their_container(two):
    _, settings = two
    by_name = {s["name"]: s for s in settings["setups"]}
    assert by_name["sim-gc"]["tiled_uri"] == "http://gc-agent-sim-gc-tiled-1:8000"
    assert by_name["sim-gc"]["gc_server_url"] == "http://gc-agent-sim-gc-gc-sim-1:8031"
    assert by_name["bran"]["tiled_uri"] == "http://gc-agent-bran-tiled-1:8000"
    # an export records the setup's own spelling (export.py)
    assert (by_name["bran"]["tiled_setup_uri"], by_name["bran"]["tiled_node"]) == ("http://tiled:8000", "")
    assert by_name["bran"]["gc_server_url"] == "http://gc-agent-bran-gc-server-1:8000"   # ours
    assert settings["page_url"] == "http://localhost:8420" and settings["user"] == "Anna"


def test_the_page_knows_the_model_names_and_nothing_else_of_them(one):
    _, settings = one
    assert settings["models"] == {"start": "m", "test": None, "roles": {}, "thinking": {"m": None},
                                  "backends": {"m": "b"}, "labels": {}}
    text = json.dumps(settings)
    assert "llm.example" not in text and "vendor/m-1" not in text and "fake-key" not in text


def test_the_caddyfile_overwrites_remote_user():
    text = (REPO / "deployment" / "caddy" / "Caddyfile").read_text()
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert "request_header -Remote-User" in lines
    assert "request_header Remote-User {$GC_AGENT_PAGE_USER}" in lines
    assert lines.index("request_header -Remote-User") < lines.index("reverse_proxy unix//run/gc-agent-web/app.sock")
    assert "bind unix//run/gc-agent-tunnel/web.sock" in lines and "admin off" in lines
    # both ways in use the one snippet that sets the header
    assert lines.count("import page") == 2 and lines.count("request_header -Remote-User") == 1
    assert f"http://:{gc_agent.CADDY_LOCAL_PORT} {{" in lines


def test_no_setup_no_lab(tmp_path, monkeypatch):
    (tmp_path / "lab" / "setups").mkdir(parents=True)
    monkeypatch.setenv("GC_AGENT_LAB", str(tmp_path / "lab"))
    with pytest.raises(SystemExit, match="no setup"):
        gc_agent.compose_lab()


def test_a_dollar_in_a_models_label_isnt_a_variable_to_compose(tmp_path, monkeypatch):
    real = gc_agent.lab_settings
    monkeypatch.setattr(gc_agent, "lab_settings", lambda setups: {**real(setups), "label": "GLM ($0.04)"})
    _, settings = render(tmp_path, ["sim-gc"])
    assert settings["label"] == "GLM ($$0.04)"      # `config` prints a literal $ escaped again
