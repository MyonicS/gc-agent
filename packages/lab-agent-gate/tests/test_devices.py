"""The allowed device classes, and the safe path that reads only devices.

Every device GC-agent builds goes through ``instrument.devices.load_device``
and its list. Setting the safe values reads only ``devices`` and
``safe_state`` from ``setup.yaml``, so a setup that refuses every run still
has its gas closed.
"""

import pytest
import yaml

from lab_agent_gate.instrument import devices
from lab_agent_gate.manifest import ManifestError, load_safe_state, load_setup
from lab_agent_gate.plans import registry

from fakes import FakeMFC, make_setups


@pytest.fixture
def testrig(tmp_path):
    setups = make_setups(tmp_path).setups_dir
    return setups / "testrig"


@pytest.fixture
def built(monkeypatch):
    """Replace the OPC builder; returns the devices built, by name."""
    made: dict[str, FakeMFC] = {}

    def load(path):
        made[path.stem] = FakeMFC(name=path.stem, value=10.0)
        return made[path.stem]

    monkeypatch.setattr(devices, "load_device", load)
    return made


def edit_manifest(root, **changes):
    manifest = yaml.safe_load((root / "setup.yaml").read_text())
    manifest |= changes
    (root / "setup.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))


# ---- the list ------------------------------------------------------------------------


def test_the_list_has_the_gc_and_the_mfc_and_only_the_mfc_can_be_set():
    assert {name: c.settable for name, c in devices.DEVICE_CLASSES.items()} == {
        "GCDetector": False, "MassFlowController": True}


@pytest.mark.parametrize("type_name", ["Valve", "ophyd.sim.SynAxis", "os.system", None])
def test_load_device_refuses_a_class_that_is_not_on_the_list(tmp_path, type_name):
    path = tmp_path / "x.yaml"
    path.write_text(yaml.safe_dump({"type": type_name, "name": "x"}))
    with pytest.raises(devices.DeviceError, match="is not an allowed device class"):
        devices.load_device(path)


def test_load_device_builds_with_the_lists_function(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setitem(devices.DEVICE_CLASSES, "MassFlowController",
                        devices.DeviceClass(lambda path, **kw: calls.append((path, kw)) or "mfc",
                                            settable=True))
    path = tmp_path / "N2_mfc.yaml"
    path.write_text("type: MassFlowController\nname: N2_mfc\n")
    assert devices.load_device(path) == "mfc" and calls == [(path, {})]


def test_an_opc_device_file_without_gateway_host_is_refused(tmp_path):
    """Refused while the device is built, before any OPC connection is made."""
    path = tmp_path / "N2_mfc.yaml"
    path.write_text("type: MassFlowController\nname: N2_mfc\ngateway_port: 7766\n"
                    "setpoint_tag: SP\nreadback_tag: PV\nlimits: [0, 200]\n")
    with pytest.raises(TypeError, match="gateway_host"):
        devices.load_device(path)


# ---- the safe path reads only the devices ------------------------------------------------


def test_the_safe_path_reads_each_device_and_its_safe_value(testrig):
    safe, failed = load_safe_state(testrig)
    assert failed == {}
    assert {name: (d.file.name, d.value) for name, d in safe.items()} == {
        "N2_mfc": ("N2_mfc.yaml", 0.0), "CH4_mfc": ("CH4_mfc.yaml", 0.0)}


def test_a_setup_that_refuses_every_run_still_has_every_safe_value_set(testrig, built):
    edit_manifest(testrig, checks=["no_such_check"], plans=["no_such_plan"], strategies=[],
                  gc={"device": "gc", "skill": "missing/"}, operator=None)
    (testrig / "limits.json").write_text("{ not json")
    with pytest.raises(ManifestError):
        load_setup(testrig, registry())
    done, failed = devices.set_safe_state(testrig)
    assert done == ["CH4_mfc", "N2_mfc"] and failed == {}
    assert {name: d.setpoints for name, d in built.items()} == {"N2_mfc": [0.0], "CH4_mfc": [0.0]}


def test_a_device_whose_class_is_not_on_the_list_fails_alone(testrig, built):
    (testrig / "devices" / "N2_mfc.yaml").write_text("type: Valve\nlimits: [0, 200]\n")
    done, failed = devices.set_safe_state(testrig)
    assert done == ["CH4_mfc"] and list(failed) == ["N2_mfc"]
    assert "'Valve' is not an allowed device class" in failed["N2_mfc"]
    assert list(built) == ["CH4_mfc"]


def test_a_safe_value_the_device_refuses_fails_alone(testrig, built):
    edit_manifest(testrig, safe_state={"N2_mfc": 500, "CH4_mfc": 0})
    done, failed = devices.set_safe_state(testrig)
    assert done == ["CH4_mfc"] and "outside its limits" in failed["N2_mfc"]


def test_a_device_that_can_be_set_but_has_no_safe_value_is_reported(testrig, built):
    edit_manifest(testrig, safe_state={"CH4_mfc": 0})
    done, failed = devices.set_safe_state(testrig)
    assert done == ["CH4_mfc"]
    assert "no safe value for 'N2_mfc'; set it by hand" in failed["N2_mfc"]


def test_a_device_that_fails_to_build_does_not_stop_the_others(testrig, monkeypatch):
    made = {}

    def load(path):
        if path.stem == "N2_mfc":
            raise OSError("OPC gateway unreachable")
        made[path.stem] = FakeMFC(name=path.stem, value=10.0)
        return made[path.stem]

    monkeypatch.setattr(devices, "load_device", load)
    done, failed = devices.set_safe_state(testrig)
    assert done == ["CH4_mfc"] and failed == {"N2_mfc": "OSError: OPC gateway unreachable"}
    assert made["CH4_mfc"].setpoints == [0.0]


@pytest.mark.parametrize("text, message", [
    ("schema: 2\nname: testrig\n", "missing ['devices', 'safe_state']"),
    ("devices: [\n", "not YAML"),
    ("- a list\n", "must be a mapping"),
])
def test_only_a_setup_yaml_without_its_devices_stops_the_safe_path(testrig, built, text, message):
    (testrig / "setup.yaml").write_text(text)
    with pytest.raises(ManifestError, match=message.replace("[", r"\[")):
        devices.set_safe_state(testrig)
    assert built == {}


def test_a_gc_only_setup_has_nothing_to_set(tmp_path, built):
    setups = make_setups(tmp_path).setups_dir
    assert devices.set_safe_state(setups / "testgc") == ([], {})
