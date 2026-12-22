"""The fence, read from the rendered compose config of a setup's project
(gc-sim's service).

The config is what `gc-agent up sim-gc --dev` hands Docker: the project
it writes into data/sim-gc/compose/ (deployment/compose.yaml plus
packages/gc-sim/compose.yaml, and the env file) for a temporary lab folder.
`docker compose config` renders it without the daemon; the tests are skipped
where the compose plugin is not installed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lab_agent_gate import deploy, gc_agent
from lab_agent_gate.images import Code
from lab_agent_gate.instrument import runner_loop

from fakes import repo_lab

REPO = Path(__file__).resolve().parents[3]
SETUP = "sim-gc"
COPY = "0123456789abcdef0123456789abcdef01234567"     # the copy of the settings `up` would make
EVERY = {"llm-proxy", "tiled-ro", "agent", "tiled", "tiled-keys", "gateway", "runner",
         "watchdog", "gc-sim"}


def compose_available() -> bool:
    if shutil.which("docker") is None:
        return False
    r = subprocess.run(["docker", "compose", "version"], capture_output=True)
    return r.returncode == 0


pytestmark = pytest.mark.skipif(not compose_available(), reason="no docker compose plugin")


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    """(the rendered config, the env file's values): a lab folder with sim-gc and bran."""
    tmp = tmp_path_factory.mktemp("compose")
    repo_lab(tmp / "lab", SETUP, "bran")
    mp = pytest.MonkeyPatch()
    mp.setenv("GC_AGENT_LAB", str(tmp / "lab"))
    try:
        here = gc_agent.lab()
        setup = gc_agent.setup_of(SETUP)
        deploy.write_project(here, setup, Code(None), gc_agent.compose_env(SETUP, dev=True, copy=COPY))
        argv = deploy.compose_command(here, SETUP, ["docker"])
        folder = deploy.project_dir(here, SETUP)
    finally:
        mp.undo()
    values = dict(line.split("=", 1) for line in (folder / "env").read_text().splitlines())
    r = subprocess.run([*argv, "config", "--format", "json"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout), values


def services(project):
    return project[0]["services"]


def mounts(service: dict) -> list[dict]:
    return [v for v in service.get("volumes", []) if v.get("type") == "bind"]


def services_that_see(project, path: Path) -> set[str]:
    """The services with a bind of ``path`` itself, or of a folder above it."""
    return {name for name, s in services(project).items()
            for m in mounts(s) if path == Path(m["source"]) or path.is_relative_to(m["source"])}


def seconds(duration: str) -> float:
    """A Go duration as compose renders it ("1m0s", "1m30s", "90s")."""
    parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", duration)
    h, m, s = (float(x) if x else 0.0 for x in parts.groups())
    return 3600 * h + 60 * m + s


def test_the_project_has_every_service(project):
    assert set(services(project)) == EVERY


def test_the_agent_is_on_its_internal_network_alone(project):
    nets = project[0]["networks"]
    assert nets["agent_net"]["internal"] is True
    assert nets["agent_net"]["driver_opts"] == {
        "com.docker.network.bridge.gateway_mode_ipv4": "isolated"}
    on = {name: set(s["networks"]) for name, s in services(project).items()}
    assert on["agent"] == {"agent_net"}
    assert {name for name, n in on.items() if n == {"agent_net", "lab_net"}} == \
        {"llm-proxy", "tiled-ro"}
    for name in ("gateway", "runner", "watchdog", "tiled", "tiled-keys", "gc-sim"):
        assert on[name] == {"lab_net"}, name


def test_nothing_publishes_a_port_or_reaches_the_host(project):
    for name, s in services(project).items():
        assert not s.get("ports"), name
        assert not s.get("extra_hosts"), name


def test_each_secret_is_mounted_only_where_it_is_used(project):
    _, values = project
    secrets = Path(values["LAB_AGENT_GATE_SECRETS_DIR"])
    keys = secrets / "tiled" / SETUP
    root = Path(values["GC_AGENT_SETUP_ROOT"])
    assert services_that_see(project, secrets / "llm" / "b") == {"llm-proxy"}
    assert services_that_see(project, keys / "ro" / "key") == {"tiled-ro", "gateway", "tiled-keys"}
    assert services_that_see(project, keys / "writer" / "key") == {"runner", "tiled-keys"}
    assert services_that_see(project, secrets / "mattermost_bot_token") == \
        {"gateway", "runner", "watchdog"}
    assert services_that_see(project, root / "tiled" / "server.env") == {"tiled", "tiled-keys"}
    # every other file in secrets/: nowhere (no service mounts the folder)
    assert services_that_see(project, secrets / "anything-else") == set()


def test_the_lab_folder_is_seen_only_in_the_parts_each_service_needs(project):
    _, values = project
    lab = Path(values["GC_AGENT_LAB"])
    copies = Path(values["GC_AGENT_SETTINGS_DIR"])
    # the lab folder's own settings: nobody, they take effect only at `up`
    for name in ("lab.yaml", "models.toml", f"setups/{SETUP}/setup.yaml", "setups/bran/setup.yaml"):
        assert services_that_see(project, lab / name) == set(), name
    assert services_that_see(project, lab / ".git" / "config") == set()
    # the copies: the services that load the setup, and gc-sim for its limits, read only
    assert services_that_see(project, copies / "current" / "lab.yaml") == {"gateway", "runner", "watchdog", "gc-sim"}
    for name, s in services(project).items():
        for m in mounts(s):
            if copies == Path(m["source"]) or Path(m["source"]).is_relative_to(copies):
                assert m.get("read_only") is True, name
    # the agent: its setup's folder of the copy alone, not the copies' lab.yaml or in_effect.json
    assert services_that_see(project, copies / COPY / "setups" / SETUP / "setup.yaml") == \
        {"gateway", "runner", "watchdog", "gc-sim", "agent"}
    assert "agent" not in services_that_see(project, copies / COPY / "lab.yaml")
    assert "agent" not in services_that_see(project, copies / "in_effect.json")


def test_the_services_read_the_settings_through_current(project):
    _, values = project
    assert values["GC_AGENT_SETTINGS"] == str(Path(values["GC_AGENT_SETTINGS_DIR"]) / "current")
    for name in ("gateway", "runner", "watchdog"):
        assert services(project)[name]["environment"]["GC_AGENT_SETTINGS"] == values["GC_AGENT_SETTINGS"]


def test_the_agent_sees_only_its_own_setup_at_setups(project):
    _, values = project
    agent = services(project)["agent"]
    (bind,) = [m for m in mounts(agent) if m["source"] == values["GC_AGENT_SETUP_COPY"]]
    assert values["GC_AGENT_SETUP_COPY"] == f"{values['GC_AGENT_SETTINGS_DIR']}/{COPY}/setups/{SETUP}"
    assert bind["target"] == f"/setups/{SETUP}" and bind["read_only"] is True


def test_no_service_reads_the_operators_home(project):
    for name, s in services(project).items():
        home = (s.get("environment") or {}).get("HOME")
        assert home in (None, "/tmp"), (name, home)
        for m in mounts(s):
            assert not m["source"].startswith(str(Path.home()) + "/.config"), (name, m["source"])
    for name in ("gateway", "runner", "watchdog"):
        assert services(project)[name]["environment"]["GC_AGENT_LAB"] == project[1]["GC_AGENT_LAB"]


def test_the_agent_sees_its_socket_the_active_campaign_and_none_of_the_rest(project):
    _, values = project
    state = Path(values["LAB_AGENT_GATE_STATE_DIR"])
    agent = services(project)["agent"]
    under_state = [m for m in mounts(agent) if Path(m["source"]).is_relative_to(state)
                   or state.is_relative_to(m["source"])]
    assert sorted((m["source"], m.get("read_only")) for m in under_state) == \
        [(str(state / "active"), True), (str(state / "agent-socket"), True)]


def test_the_bridge_gives_its_socket_the_clients_group(project):
    agent = services(project)["agent"]
    assert agent["environment"]["PI_BRIDGE_CLIENT_GID"] == "1100"
    assert agent["group_add"] == ["1100"]
    assert "LAB_AGENT_GATE_CAMPAIGN" not in agent["environment"]
    # no other service of the setup is in the group
    assert [name for name, s in services(project).items() if s.get("group_add")] == ["agent"]


def test_scratch_is_read_only_everywhere_but_in_the_agent(project):
    _, values = project
    scratch = values["LAB_AGENT_GATE_SCRATCH_DIR"]
    seen = {name: m.get("read_only", False) for name, s in services(project).items()
            for m in mounts(s) if m["source"] == scratch}
    assert seen == {"agent": False, "gateway": True, "runner": True, "watchdog": True}


def test_every_service_is_hardened_with_the_named_exceptions(project):
    for name, s in services(project).items():
        assert s.get("read_only") is True, name
        assert "no-new-privileges:true" in s.get("security_opt", []), name
        assert s.get("cap_drop") == ["ALL"], name
        if name == "agent":
            assert sorted(s.get("cap_add", [])) == ["SETGID", "SETUID"]
            assert s["user"] == "root"      # pi-bridge starts pi as the agent user
        else:
            assert not s.get("cap_add"), name
            assert s["user"] == "1000:1000", name
        assert s["restart"] == ("no" if name == "tiled-keys" else "unless-stopped"), name


def test_the_bridges_socket_is_in_the_agents_container_alone(project):
    seen = {name for name, s in services(project).items() for v in s.get("volumes", [])
            if v.get("type") == "volume" and v.get("source") == "bridge_sock"}
    assert seen == {"agent"}
    (volume,) = [v for v in services(project)["agent"]["volumes"] if v.get("source") == "bridge_sock"]
    assert volume["target"] == "/run/pi-bridge"


def test_the_agents_main_process_is_the_bridge(project):
    agent = services(project)["agent"]
    assert agent["command"] == ["pi-bridge", "serve"]
    assert agent.get("entrypoint") is None
    assert agent["healthcheck"]["test"] == ["CMD", "pi-bridge", "ping"]


def test_the_bridge_has_time_to_stop_pi_before_dockers_sigkill(project):
    # pi-bridge closes pi's input on SIGTERM and kills its group 10 s later
    # (pi_bridge.server.STOP_WAIT_S); Docker's own default is 10 s
    assert seconds(services(project)["agent"]["stop_grace_period"]) >= 15


def test_the_runner_has_time_to_close_the_gas_before_dockers_sigkill(project):
    runner = services(project)["runner"]
    grace = seconds(runner["stop_grace_period"])
    assert grace >= runner_loop.KILL_DEADLINE_S + runner_loop.END_GRACE_S + 30


def test_the_start_order(project):
    s = services(project)
    keys_done = {"tiled-keys": "service_completed_successfully"}
    for name in ("gateway", "runner", "tiled-ro"):
        assert {k: v["condition"] for k, v in s[name]["depends_on"].items()} == keys_done, name
    assert {k: v["condition"] for k, v in s["tiled-keys"]["depends_on"].items()} == \
        {"tiled": "service_healthy"}
    assert {k: v["condition"] for k, v in s["agent"]["depends_on"].items()} == \
        {"llm-proxy": "service_healthy", "tiled-ro": "service_healthy"}
    # a GC server that is down is a refusal the API answers, not a reason to be down
    assert not any("gc-sim" in v.get("depends_on", {}) for v in s.values())


def test_every_long_running_service_has_a_health_check(project):
    for name in EVERY - {"tiled-keys", "watchdog"}:
        assert services(project)[name].get("healthcheck", {}).get("test"), name


def test_the_tiled_image_is_pinned_by_digest(project):
    assert services(project)["tiled"]["image"] == (
        "ghcr.io/bluesky/tiled@sha256:"
        "a280b33c2b7b0249ff7ac3058cae0ac8a22bdf1b1719ac24b300dfdadd037519")


def test_gc_sims_service_is_on_the_lab_network_with_no_port(project):
    sim = services(project)["gc-sim"]
    _, values = project
    assert sim["image"] == values["GC_SIM_IMAGE"]
    assert sim["networks"].keys() == {"lab_net"} and not sim.get("ports")
    assert "--host" in sim["command"] and "0.0.0.0" in sim["command"]
    assert [m["source"] for m in mounts(sim)] == [str(Path(values["GC_AGENT_SETUP_ROOT"]) / "gc-sim"),
                                                  values["GC_AGENT_SETTINGS_DIR"]]
    assert f"{values['GC_AGENT_SETTINGS']}/setups/{SETUP}/limits.json" in sim["command"]


# ---- an external Tiled ----------------------------------------------------

def test_an_external_tiled_has_no_tiled_service_and_the_agent_sees_its_node_only(tmp_path, monkeypatch):
    lab = repo_lab(tmp_path / "lab", SETUP)
    path = lab.setup_dir(SETUP) / "setup.yaml"
    path.write_text(path.read_text().replace(
        "tiled: own", "tiled: {external: {url: 'https://tiled.example:8443', node: gc-agent/sim-gc}}"))
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    deploy.write_project(lab, gc_agent.setup_of(SETUP), Code(None), gc_agent.compose_env(SETUP, dev=True, copy=COPY))
    r = subprocess.run([*deploy.compose_command(lab, SETUP, ["docker"]), "config", "--format", "json"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    svc = json.loads(r.stdout)["services"]
    assert set(svc) == EVERY - {"tiled", "tiled-keys"}
    for name in ("gateway", "runner", "tiled-ro"):
        assert "tiled-keys" not in (svc[name].get("depends_on") or {}), name
    env = svc["tiled-ro"]["environment"]
    assert (env["TILED_RO_UPSTREAM"], env["TILED_RO_NODE"]) == ("https://tiled.example:8443", "gc-agent/sim-gc")
    assert svc["agent"]["environment"]["TILED_RO_URL"] == "http://tiled-ro:8080/api/v1/metadata/gc-agent/sim-gc"
    assert not (lab.data(SETUP) / "tiled").exists()              # no storage for a Tiled it hasn't


def test_the_own_tiled_s_services_and_the_waits_on_its_key_job(project):
    svc = services(project)
    for name in ("gateway", "runner", "tiled-ro"):
        assert svc[name]["depends_on"]["tiled-keys"]["condition"] == "service_completed_successfully"
    env = svc["tiled-ro"]["environment"]
    assert env["TILED_RO_UPSTREAM"] == "http://tiled:8000" and env["TILED_RO_NODE"] == ""
    assert svc["agent"]["environment"]["TILED_RO_URL"] == "http://tiled-ro:8080"


# ---- our ChemStation server --------------------------------------------------

@pytest.fixture(scope="module")
def bran_project(tmp_path_factory):
    """The rendered config of bran's project: our ChemStation server instead of gc-sim."""
    tmp = tmp_path_factory.mktemp("compose-bran")
    repo_lab(tmp / "lab", "bran")
    mp = pytest.MonkeyPatch()
    mp.setenv("GC_AGENT_LAB", str(tmp / "lab"))
    try:
        here = gc_agent.lab()
        deploy.write_project(here, gc_agent.setup_of("bran"), Code(None),
                             gc_agent.compose_env("bran", dev=True, copy=COPY))
        argv = deploy.compose_command(here, "bran", ["docker"])
    finally:
        mp.undo()
    r = subprocess.run([*argv, "config", "--format", "json"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["services"]


def test_bran_runs_our_chemstation_server_and_no_gc_sim(bran_project):
    assert set(bran_project) == EVERY - {"gc-sim"} | {"gc-server"}


def test_the_chemstation_server_is_on_the_lab_network_with_no_port_and_hardened(bran_project):
    server = bran_project["gc-server"]
    assert server["networks"].keys() == {"lab_net"} and not server.get("ports")
    assert server["command"] == ["python", "-m", "gc_automation.serve", "--host", "0.0.0.0", "--port", "8000"]
    assert server["user"] == "1000:1000" and server["read_only"] is True
    assert server["cap_drop"] == ["ALL"] and server["security_opt"] == ["no-new-privileges:true"]
    assert server["restart"] == "unless-stopped" and "healthcheck" in server
    # nothing waits on it: the gateway and the runner start without the GC PC
    assert not any("gc-server" in (s.get("depends_on") or {}) for s in bran_project.values())


def test_the_chemstation_servers_folders_are_the_hosts_mounts_bound_rslave(bran_project):
    binds = {m["source"]: m for m in mounts(bran_project["gc-server"])}
    for folder in ("/mnt/bran-gc/comm", "/mnt/bran-gc/data", "/mnt/bran-gc/methods"):
        assert binds[folder]["target"] == folder
        assert binds[folder]["bind"]["propagation"] == "rslave"
        assert not binds[folder].get("read_only")
    # and the settings in effect, read only: nothing else of the lab folder
    rest = [m for s, m in binds.items() if not s.startswith("/mnt/")]
    assert len(rest) == 1 and rest[0]["read_only"] is True and rest[0]["source"].endswith("/data/bran/settings")
    # no other service sees the GC PC's folders
    assert not any(m["source"].startswith("/mnt/bran-gc") for name, s in bran_project.items()
                   if name != "gc-server" for m in mounts(s))


def test_the_chemstation_servers_settings_are_derived_with_chemstations_backslashes(bran_project):
    env = bran_project["gc-server"]["environment"]
    assert env["GC_PATH_MAP"] == ("C:\\cs_data\\1\\Data\\Automation=/mnt/bran-gc/data;"
                                  "C:\\cs_data\\1\\Methods\\Automation=/mnt/bran-gc/methods")
    assert env["GC_METHOD_DIR"] == "C:\\cs_data\\1\\Methods\\Automation"
    assert (env["GC_COMM_DIR"], env["GC_START_TIMEOUT"], env["GC_ALS_VIALS"]) == ("/mnt/bran-gc/comm", "900", "")
    assert env["GC_REQUIRE_CIFS"] == "1" and "GC_ALLOWED_IPS" not in env
    assert env["GC_LIMITS_FILE"].endswith("/data/bran/settings/current/setups/bran/limits.json")
