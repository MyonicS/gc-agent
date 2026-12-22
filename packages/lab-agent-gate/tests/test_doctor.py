"""`gc-agent doctor <setup>` (lab_agent_gate/doctor.py):
one line per link, green or red, in plain words; information
only. No Docker: a fake `docker` answers `ps` for the key job and `exec`
for the gateway's lines."""

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from lab_agent_gate import deploy, doctor, gc_agent, images, llm_config
from lab_agent_gate.doctor import Line

from test_deploy import checkout, git, lab  # noqa: F401 -- the lab folder in git, fixtures

FAKE_DOCKER = r"""
import json, os, sys
args = sys.argv[1:]
if "ps" in args:
    print(os.environ.get("FAKE_KEY_JOB", json.dumps({"Service": "tiled-keys", "State": "exited", "ExitCode": 0})))
elif "exec" in args:
    out = os.environ.get("FAKE_GATEWAY")
    if out is None:
        sys.exit(1)
    print(out)
"""


@pytest.fixture
def docker(tmp_path, monkeypatch):
    script = tmp_path / "docker.py"
    script.write_text(FAKE_DOCKER)
    command = [sys.executable, str(script)]
    monkeypatch.setattr(images, "docker_command", lambda: command)
    return command


@pytest.fixture
def started(lab, docker, monkeypatch):  # noqa: F811
    """sim-gc's project written, as `up` leaves it; the models check faked."""
    deploy.write_project(lab, gc_agent.setup_of("sim-gc"), images.Code(None),
                         gc_agent.compose_env("sim-gc", dev=True))
    monkeypatch.setattr(llm_config, "check_models",
                        lambda cfg, key_dir: (True, ["m (b, vendor/m-1): ok, context 1000"]))
    monkeypatch.setenv("FAKE_GATEWAY", json.dumps([[True, "GC server at http://gc-sim:8031 answers"]]))
    for path in [lab.secrets_dir, *lab.secrets_dir.rglob("*")]:
        path.chmod(0o700 if path.is_dir() else 0o600)
    return lab


def texts(lines, ok=None):
    return [line.text for line in lines if ok is None or line.ok is ok]


def test_a_healthy_setup_is_all_green(started):
    lines = doctor.doctor("sim-gc", notify_test=False)
    assert texts(lines, ok=False) == []
    assert texts(lines) == [
        "the files load: lab.yaml, models.toml, setups/sim-gc/",
        "safe values: no gas lines",
        "secrets: every file is yours only",
        "model m (b, vendor/m-1): ok, context 1000",
        "Tiled's keys: the key job checked the writer and the read-only key at the last start",
        "GC server at http://gc-sim:8031 answers",
    ]


def test_the_exit_code_is_1_when_a_line_is_red(started, monkeypatch, capsys):
    assert gc_agent.main(["doctor", "sim-gc"]) == 0
    monkeypatch.setenv("FAKE_GATEWAY", json.dumps([[False, "GC server at http://x:1: ConnectError"]]))
    assert gc_agent.main(["doctor", "sim-gc"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "RED  GC server at http://x:1: ConnectError"


def test_files_that_dont_load_stop_the_rest(started):
    gc_file = started.setup_dir("sim-gc") / "devices" / "gc.yaml"
    gc_file.write_text(gc_file.read_text().replace("type: GCDetector", "type: ophyd.sim.SynAxis"))
    lines = doctor.doctor("sim-gc", notify_test=False)
    assert [line.ok for line in lines] == [False, False]
    assert "is not an allowed device class" in lines[0].text
    assert lines[1].text == "the rest needs the files to load"


def test_a_secret_others_can_read_is_named(started):
    key = started.secrets_dir / "llm" / "b"
    key.chmod(0o644)
    lines = doctor.secrets_private(started)
    assert lines == [Line(False, "secrets: secrets/llm/b can be read by others (-rw-r--r--; chmod go= it)")]


def test_a_model_not_served_is_red(started, monkeypatch):
    monkeypatch.setattr(llm_config, "check_models", lambda cfg, key_dir: (False, [
        "m (b, vendor/m-1): not served", "n (c, x/n): backend c: connection refused",
        "o (b, x/o): ok, context 8 in the file, the backend reports 9 (warning)"]))
    assert [line.ok for line in doctor.models(started)] == [False, False, True]


def test_a_failed_key_job_says_where_to_look(started, monkeypatch):
    monkeypatch.setenv("FAKE_KEY_JOB", json.dumps({"Service": "tiled-keys", "State": "exited", "ExitCode": 1}))
    assert doctor.key_job(started, "sim-gc", images.docker_command()) == [Line(
        False, "Tiled's keys: the key job is exited (exit 1); gc-agent logs sim-gc tiled-keys says why")]


def test_a_gateway_that_doesnt_answer_is_one_red_line(started, monkeypatch):
    monkeypatch.delenv("FAKE_GATEWAY")
    (line,) = doctor.in_gateway(started, "sim-gc", images.docker_command())
    assert not line.ok and "is sim-gc started?" in line.text


def test_a_wrong_gc_address_is_red_in_plain_words(started):
    gc_file = started.setup_dir("sim-gc") / "devices" / "gc.yaml"
    text = gc_file.read_text()
    url = next(line for line in text.splitlines() if "base_url" in line).split(":", 1)[1].strip()
    gc_file.write_text(text.replace(url, "http://127.0.0.1:9"))    # nothing listens on 9
    (line,) = doctor._checked("GC server", lambda: doctor.gc_server("sim-gc"))
    assert not line.ok and line.text.startswith("GC server: ConnectError")


def test_each_gas_device_reads_once_and_is_never_set(started, monkeypatch):
    from lab_agent_gate.instrument import devices

    reads = []

    class MFC:
        def __init__(self, name):
            self.name = name

        @property
        def position(self):
            reads.append(self.name)
            if self.name == "N2_mfc":
                raise TimeoutError("OPC gateway unreachable")
            return 0.0

        def set(self, value):
            pytest.fail("doctor set a device")

    s = SimpleNamespace(safe_state={"CH4_mfc": 0.0, "N2_mfc": 0.0},
                        devices={"CH4_mfc": SimpleNamespace(file="CH4_mfc"), "N2_mfc": SimpleNamespace(file="N2_mfc")})
    monkeypatch.setattr(gc_agent, "setup_of", lambda name: s)
    monkeypatch.setattr(devices, "load_device", lambda file: MFC(file))
    assert doctor.gas_devices("bran") == [
        Line(True, "CH4_mfc reads 0.0"),
        Line(False, "N2_mfc does not read: TimeoutError: OPC gateway unreachable")]
    assert reads == ["CH4_mfc", "N2_mfc"]


def test_a_safe_value_outside_its_limits_is_red(monkeypatch):
    s = SimpleNamespace(safe_state={"a": 0.0, "b": 50.0, "c": 1.0},
                        devices={"a": SimpleNamespace(limits=(0.0, 10.0)),
                                 "b": SimpleNamespace(limits=(0.0, 10.0)),
                                 "c": SimpleNamespace(limits=None)})
    monkeypatch.setattr(gc_agent, "setup_of", lambda name: s)
    assert [line.ok for line in doctor.safe_values("x")] == [True, False, False]


def test_doctor_here_prints_its_lines_as_json(started, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "here_lines", lambda setup: [Line(True, "a"), Line(False, "b")])
    assert gc_agent.main(["doctor-here", "sim-gc"]) == 0
    assert json.loads(capsys.readouterr().out) == [[True, "a"], [False, "b"]]


def test_an_external_tiled_gets_the_writer_line_instead_of_the_key_job(started, monkeypatch):
    path = started.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(path.read_text().replace(
        "tiled: own", "tiled: {external: {url: 'https://tiled.example', node: gc-agent/sim-gc}}"))
    monkeypatch.setattr(doctor, "key_job", lambda *a: pytest.fail("the key job was asked"))
    monkeypatch.setattr(doctor, "tiled_writer", lambda setup: [Line(True, "writer writes")])
    assert "writer writes" in texts(doctor.doctor("sim-gc", notify_test=False))


def test_our_chemstation_servers_shares_each_get_a_line(tmp_path, monkeypatch):
    # on the host, each of the GC PC's folders an SMB mount
    from gc_automation import mounts

    chem = SimpleNamespace(comm="/mnt/gc/comm", data="/mnt/gc/data", methods="/mnt/gc/methods")
    monkeypatch.setattr(gc_agent, "setup_of", lambda name: SimpleNamespace(chemstation=chem))
    proc = tmp_path / "mounts"
    proc.write_text("//pc/GC_comm /mnt/gc/comm cifs rw 0 0\n//pc/GC_data /mnt/gc/data cifs rw 0 0\n"
                    "systemd-1 /mnt/gc/methods autofs rw 0 0\n")
    monkeypatch.setattr(mounts, "MOUNTS", proc)
    lines = doctor.gc_pc_shares("bran")
    assert [line.ok for line in lines] == [True, True, False]
    assert lines[2].text == ("the GC PC's share at /mnt/gc/methods is not mounted: its fstab line, "
                             "then sudo mount /mnt/gc/methods")


def test_only_a_chemstation_setup_gets_the_shares_lines(started, monkeypatch):
    monkeypatch.setattr(doctor, "gc_pc_shares", lambda setup: pytest.fail("shares asked for sim-gc"))
    doctor.doctor("sim-gc", notify_test=False)


class FakeHttp:
    """httpx.get for doctor.gc_server: /limits answers, /health as given."""

    def __init__(self, health):
        self.health, self.asked = health, []

    def __call__(self, url, timeout):
        import httpx

        self.asked.append((url.rsplit("/", 1)[1], timeout))
        request = httpx.Request("GET", url)
        if url.endswith("/limits"):
            return httpx.Response(200, json={"oven_temp_max": 250}, request=request)
        if self.health == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json={"ok": True, "busy": False, "status": self.health}, request=request)


@pytest.fixture
def gc_server_fakes(started, monkeypatch):
    import httpx

    from lab_agent_gate.instrument import methods

    monkeypatch.setattr(methods, "list_methods", lambda cfg: ["A", "B"])
    return lambda health: monkeypatch.setattr(httpx, "get", FakeHttp(health)) or httpx.get


def test_the_gc_server_and_the_gc_through_it_are_two_lines(gc_server_fakes):
    # our /health asks ChemStation, so it has a line of its own
    http = gc_server_fakes("PRERUN")
    lines = doctor.gc_server("sim-gc")
    assert [line.ok for line in lines] == [True, True]
    assert lines[0].text.endswith("answers; its method list has 2 methods")
    assert lines[1].text == "the GC answers through it: PRERUN"
    assert http.asked == [("limits", 10), ("health", doctor.GC_STATUS_WAIT_S)]


def test_a_gc_that_doesnt_answer_through_its_server_is_red_in_plain_words(gc_server_fakes):
    gc_server_fakes("timeout")
    lines = doctor.gc_server("sim-gc")
    assert [line.ok for line in lines] == [True, False]
    assert "is ChemStation open on the GC PC, with its macro running (GCTalk_Run)?" in lines[1].text


def test_the_server_is_never_health_checked_through_chemstation():
    import yaml

    server = yaml.safe_load((Path(__file__).resolve().parents[3] / "packages" / "gc-automation"
                             / "compose.yaml").read_text())["services"]["gc-server"]
    test = " ".join(server["healthcheck"]["test"])
    assert "/limits" in test and "/health" not in test


def test_a_gc_status_of_no_response_is_red(gc_server_fakes):
    gc_server_fakes("NORESPONSE")
    lines = doctor.gc_server("sim-gc")
    assert [line.ok for line in lines] == [True, False]
    assert "(NORESPONSE)" in lines[1].text and "reply file" in lines[1].text


@pytest.mark.parametrize("status", ["POWEROFF", "ERROR", "BREAK"])
def test_a_gc_that_reports_an_error_status_is_red_with_its_word(gc_server_fakes, status):
    # Bran's ChemStation answered POWEROFF
    gc_server_fakes(status)
    lines = doctor.gc_server("sim-gc")
    assert [line.ok for line in lines] == [True, False]
    assert lines[1].text.startswith(f"the GC reports {status}: is it switched on")


def test_doctors_error_words_are_the_servers_error_statuses():
    from gc_automation.status import ErrorStatus

    assert doctor.GC_NOT_ANSWERING | doctor.GC_ERRORS == {s.value for s in ErrorStatus}
