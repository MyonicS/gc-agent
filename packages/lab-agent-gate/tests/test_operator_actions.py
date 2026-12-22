"""The kill switch makes the setup safe itself, from the host CLI's own process.

`gc-agent kill <setup> --engage` on ``testrig`` (GC + N2_mfc, CH4_mfc) and
``testgc`` (GC only): the switch first, from the setup's name alone, then
every device of the manifest's ``safe_state`` to its safe value.
"""

import json

import pytest

from lab_agent_gate import gc_agent
from lab_agent_gate.instrument import devices as instrument_devices
from lab_agent_gate.manifest import ManifestError
from lab_agent_gate.safety.audit import AuditLog
from lab_agent_gate.safety.killswitch import KillSwitch

from fakes import FakeMFC, StuckMFC, break_everything_but_the_devices, make_setups


@pytest.fixture
def host(tmp_path, monkeypatch):
    """gc-agent pointed at a lab folder with the test setups; (its setups/, its data/)."""
    lab = make_setups(tmp_path)
    monkeypatch.setenv("GC_AGENT_LAB", str(lab.root))
    return lab.setups_dir, lab.data_dir


@pytest.fixture
def devices(monkeypatch):
    """Replace the OPC device loader; returns the devices built, by MFC name."""
    built: dict[str, FakeMFC] = {}
    kinds: dict[str, type] = {}

    def load(path):
        name = path.stem
        built[name] = kinds.get(name, FakeMFC)(name=name, value=10.0)
        return built[name]

    monkeypatch.setattr(instrument_devices, "load_device", load)
    return built, kinds


def kill_file(state, setup="testrig"):
    return KillSwitch(state / setup / "state" / "KILL")


def alerts(state, setup="testrig"):
    path = state / setup / "state" / "notify.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["alert"] for line in path.read_text().splitlines()
            if json.loads(line)["kind"] == "alert"]


def engage(setup="testrig"):
    return gc_agent.kill(setup, engage=True, clear=False, by="me")


def test_engage_sets_every_device_to_its_safe_value(host, devices):
    _, state = host
    built, _ = devices
    out = engage()
    assert out["engaged"] and kill_file(state).is_engaged()
    assert out["safe_state"] == {"set": ["CH4_mfc", "N2_mfc"], "failed": {}}
    assert {name: d.setpoints for name, d in built.items()} == {"N2_mfc": [0.0], "CH4_mfc": [0.0]}
    assert alerts(state) == ["kill_switch"]


def test_a_gc_only_setup_has_nothing_to_set(host, devices):
    _, state = host
    out = engage("testgc")
    assert out["engaged"] and kill_file(state, "testgc").is_engaged()
    assert out["safe_state"] == {"set": [], "failed": {}} and devices[0] == {}


def test_a_failing_device_does_not_stop_the_others_or_the_kill(host, devices):
    _, state = host
    _, kinds = devices
    kinds["CH4_mfc"] = lambda **kw: FakeMFC(fail_on_zero=True, **kw)
    out = engage()
    assert kill_file(state).is_engaged()
    assert out["safe_state"]["set"] == ["N2_mfc"]
    assert list(out["safe_state"]["failed"]) == ["CH4_mfc"]
    assert "comms lost" in out["safe_state"]["failed"]["CH4_mfc"]
    assert alerts(state) == ["kill_switch", "device_not_safe"]


def test_a_device_that_never_confirms_fails(host, devices, monkeypatch):
    _, kinds = devices
    kinds["N2_mfc"] = StuckMFC
    monkeypatch.setattr(instrument_devices, "SAFE_TIMEOUT_S", 0.05)
    out = engage()
    assert out["safe_state"]["set"] == ["CH4_mfc"]
    assert list(out["safe_state"]["failed"]) == ["N2_mfc"]


def test_a_setup_that_does_not_load_is_still_engaged_and_its_other_devices_set(host, devices):
    """A broken manifest must not keep the switch off, and one missing device
    file must not keep the other devices from their safe values."""
    setups, state = host
    built, _ = devices
    (setups / "testrig" / "devices" / "N2_mfc.yaml").unlink()
    out = engage()
    assert kill_file(state).is_engaged() and out["engaged"] and "error" not in out
    assert out["safe_state"]["set"] == ["CH4_mfc"]
    assert "no file 'devices/N2_mfc.yaml'" in out["safe_state"]["failed"]["N2_mfc"]
    assert {name: d.setpoints for name, d in built.items()} == {"CH4_mfc": [0.0]}
    assert "no file" in out["not_alerted"]     # the whole setup refuses, so nobody was told


def test_a_setup_yaml_without_devices_makes_nothing_safe_and_says_so(host, devices):
    setups, state = host
    (setups / "testrig" / "setup.yaml").write_text("schema: 2\nname: testrig\n")
    out = engage()
    assert kill_file(state).is_engaged() and out["engaged"]
    assert "does not load, so nothing was made safe" in out["error"]
    assert devices[0] == {}


def test_a_broken_limits_file_or_unknown_check_still_lets_kill_set_every_safe_value(
        host, devices, capsys):
    setups, state = host
    built, _ = devices
    break_everything_but_the_devices(setups / "testrig")
    with pytest.raises(ManifestError):
        gc_agent.config_for("testrig")            # the setup refuses every run
    rc = gc_agent.main(["kill", "testrig", "--engage", "--by", "me"])
    out = json.loads(capsys.readouterr().out)
    assert out["engaged"] and "error" not in out
    assert out["safe_state"] == {"set": ["CH4_mfc", "N2_mfc"], "failed": {}}
    assert {name: d.setpoints for name, d in built.items()} == {"N2_mfc": [0.0], "CH4_mfc": [0.0]}
    assert "ManifestError" in out["not_alerted"]   # the setup did not load: no notifier
    assert rc == 0


def test_a_notifier_that_cannot_be_built_does_not_keep_the_gas_open(host, devices):
    """Built first, a half-configured notifier would stop every device from
    being set."""
    setups, state = host
    built, _ = devices
    gc_agent.lab().lab_file.write_text(
        "page: {url: 'http://localhost:8420', user: operator}\n"
        "notifier: {kind: mattermost, url: 'https://mm.example'}\n"   # and no token
        "rates: {questions_per_hour: 10, alerts_per_hour: 30}\n")
    out = engage()
    assert out["safe_state"] == {"set": ["CH4_mfc", "N2_mfc"], "failed": {}}
    assert all(d.setpoints == [0.0] for d in built.values()) and len(built) == 2
    assert "mattermost notifier needs" in out["not_alerted"]


def test_the_gas_is_closed_before_the_alert_is_sent(host, devices, monkeypatch):
    built, _ = devices
    seen = []
    send = gc_agent.operator_actions.alert_kill

    def alert_kill(cfg, by, failed):
        seen.append({name: list(d.setpoints) for name, d in built.items()})
        send(cfg, by, failed)

    monkeypatch.setattr(gc_agent.operator_actions, "alert_kill", alert_kill)
    engage()
    assert seen == [{"N2_mfc": [0.0], "CH4_mfc": [0.0]}]


def test_kill_all_engages_a_setup_that_does_not_load(host, devices, capsys):
    setups, state = host
    (setups / "testrig" / "setup.yaml").write_text("schema: 1\nnot: a manifest\n")
    rc = gc_agent.main(["kill", "all", "--engage"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and "does not load" in out["testrig"]["error"]
    assert kill_file(state).is_engaged() and kill_file(state, "testgc").is_engaged()


def test_clear_leaves_the_hardware_alone(host, devices):
    _, state = host
    built, _ = devices
    engage()
    built.clear()
    out = gc_agent.kill("testrig", engage=False, clear=True, by="me")
    assert not out["engaged"] and "safe_state" not in out and built == {}


def test_every_step_is_audited(host, devices):
    _, state = host
    engage()
    events = [(l["event"], l["role"])
              for l in AuditLog(state / "testrig" / "state" / "audit.jsonl").tail(5)]
    assert events[-2:] == [("kill.engage", "operator"), ("kill.safe_state", "operator")]


def test_cli_exits_4_when_a_device_does_not_confirm(host, devices, capsys):
    _, kinds = devices
    kinds["N2_mfc"] = lambda **kw: FakeMFC(fail_on_zero=True, **kw)
    rc = gc_agent.main(["kill", "testrig", "--engage", "--by", "me"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 4 and out["engaged"] and list(out["safe_state"]["failed"]) == ["N2_mfc"]


def test_a_name_that_is_not_a_setup_is_refused(host):
    from lab_agent_gate.lab import LabError

    with pytest.raises(LabError):
        engage("../elsewhere")
