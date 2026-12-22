from pathlib import Path

import pytest
import yaml

from lab_agent_gate.manifest import ManifestError, load_setup
from lab_agent_gate.plans import registry

PLANS = {"injections"}
MFCS = {"N2_mfc": [0, 200], "CO2_mfc": [0, 50], "CH4_mfc": [0, 50], "H2_mfc": [0, 20]}


def bran(tmp_path, name="bran"):
    """A valid setup directory, a GC and four MFCs; returns (root, manifest dict)."""
    root = tmp_path / name
    (root / "devices").mkdir(parents=True)
    (root / "gc").mkdir()
    (root / "gc" / "SKILL.md").write_text("# skill\n")
    (root / "devices" / "gc.yaml").write_text("type: GCDetector\n")
    for device, limits in MFCS.items():
        (root / "devices" / f"{device}.yaml").write_text(
            yaml.safe_dump({"type": "MassFlowController", "limits": limits}))
    manifest = {
        "schema": 3, "name": name, "description": "test rig", "operator": "someone",
        "gc": {"device": "gc", "skill": "gc/", "expected_injection_s": 540},
        "gc_server": "external", "tiled": "own",
        "devices": {d: f"devices/{d}.yaml" for d in ["gc", *MFCS]},
        "safe_state": {d: 0 for d in MFCS},
        "checks": [],
        "plans": ["injections"],
        "strategies": ["standard"],
    }
    return root, manifest


def gc_only(tmp_path):
    root, m = bran(tmp_path, "liquid-gc")
    m["devices"] = {"gc": "devices/gc.yaml"}
    m["safe_state"] = {}
    return root, m


def write(root, manifest):
    (root / "setup.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
    return root


def refused(root, manifest) -> str:
    with pytest.raises(ManifestError) as e:
        load_setup(write(root, manifest), PLANS)
    return str(e.value)


def test_a_setup_with_mfcs_loads(tmp_path):
    root, m = bran(tmp_path)
    setup = load_setup(write(root, m), PLANS)
    assert setup.name == "bran" and setup.operator == "someone"
    assert setup.gc.device == "gc" and setup.gc.expected_injection_s == 540.0
    assert setup.gc.skill == (root / "gc").resolve()
    n2 = setup.devices["N2_mfc"]
    assert n2.file == (root / "devices" / "N2_mfc.yaml").resolve()
    assert n2.type == "MassFlowController" and n2.limits == (0.0, 200.0)
    assert setup.devices["gc"].type == "GCDetector" and setup.devices["gc"].limits is None
    assert setup.safe_state == {d: 0.0 for d in MFCS}
    assert setup.plans == ("injections",)


def test_a_gc_only_setup_loads(tmp_path):
    setup = load_setup(write(*gc_only(tmp_path)), PLANS)
    assert list(setup.devices) == ["gc"] and setup.safe_state == {}


def test_no_manifest(tmp_path):
    root, _ = bran(tmp_path)
    with pytest.raises(ManifestError, match="no setup.yaml"):
        load_setup(root, PLANS)


def test_interlocks_are_refused_by_name(tmp_path):
    root, m = bran(tmp_path)
    m["interlocks"] = {}
    assert "'interlocks' is reserved, not enforced yet" in refused(root, m)


@pytest.mark.parametrize("where", ["top", "gc"])
def test_unknown_keys_at_any_level(tmp_path, where):
    root, m = bran(tmp_path)
    {"top": m, "gc": m["gc"]}[where]["typo"] = 1
    assert "unknown key 'typo'" in refused(root, m)


def test_capabilities_are_gone(tmp_path):
    root, m = bran(tmp_path)
    m["capabilities"] = {"gas": {"policy": "policy/gas.yaml"}}
    assert "unknown key 'capabilities'" in refused(root, m)


@pytest.mark.parametrize("schema", [None, 1, 2, 4, "3"])
def test_schema_must_be_3(tmp_path, schema):
    root, m = bran(tmp_path)
    m["schema"] = schema
    message = refused(root, m)
    assert "schema must be 3" in message and "gc_server, tiled, code" in message


@pytest.mark.parametrize("key", ["operator", "gc", "safe_state", "strategies", "checks", "gc_server", "tiled"])
def test_missing_key(tmp_path, key):
    root, m = bran(tmp_path)
    del m[key]
    assert f"missing ['{key}']" in refused(root, m)


def test_missing_gc_key(tmp_path):
    root, m = bran(tmp_path)
    del m["gc"]["expected_injection_s"]
    assert "missing ['expected_injection_s']" in refused(root, m)


def test_name_must_match_the_directory(tmp_path):
    root, m = bran(tmp_path)
    m["name"] = "other"
    assert "differs from its directory 'bran'" in refused(root, m)


def test_name_must_be_lowercase(tmp_path):
    root, m = bran(tmp_path, "Bran")
    assert "must be lowercase letters, digits and '-'" in refused(root, m)


def test_all_is_not_a_setup_name(tmp_path):
    root, m = bran(tmp_path, "all")
    assert "no setup can be named 'all': all is reserved (`gc-agent kill all`)" in refused(root, m)


def test_lab_is_not_a_setup_name(tmp_path):
    root, m = bran(tmp_path, "lab")
    assert "no setup can be named 'lab': lab is the lab project's name" in refused(root, m)


# ---- schema 3: the GC server, the Tiled, the code, the templates ----------

def test_the_new_sections_load(tmp_path):
    root, m = bran(tmp_path)
    m["gc_server"] = "gc-sim"
    m["tiled"] = {"external": {"url": "https://tiled.example:8443/", "node": "gc-agent/bran"}}
    m["code"] = "v0.4.0"
    m["gc"]["templates"] = ["T001_light_gases", "BRAN_RWGS_EmTr_2026"]
    setup = load_setup(write(root, m), PLANS)
    assert setup.gc_server == "gc-sim" and setup.gc_server_compose == "packages/gc-sim/compose.yaml"
    assert (setup.tiled.url, setup.tiled.node) == ("https://tiled.example:8443", "gc-agent/bran")
    assert setup.code == "v0.4.0"
    assert setup.gc.templates == ("T001_light_gases", "BRAN_RWGS_EmTr_2026")


def test_the_defaults_own_tiled_no_pin_no_templates(tmp_path):
    setup = load_setup(write(*bran(tmp_path)), PLANS)
    assert setup.tiled.url is None and setup.code is None and setup.gc.templates == ()
    assert setup.gc_server == "external" and setup.gc_server_compose is None


@pytest.mark.parametrize("value", ["packages/gc-sim/compose.yaml", "GC-SIM", None, ["gc-sim"],
                                   {"gc-sim": {}}])
def test_gc_server_is_a_name_from_the_short_list(tmp_path, value):
    root, m = bran(tmp_path)
    m["gc_server"] = value
    assert "gc_server: must be one of ['external', 'gc-sim'], or a chemstation: block" in refused(root, m)


@pytest.mark.parametrize("tiled, message", [
    ("theirs", "must be own, or external"),
    ({"external": {"url": "https://t"}}, "missing ['node']"),
    ({"external": {"url": "https://t", "node": "a", "key": "k"}}, "unknown key 'key'"),
    ({"external": {"url": "https://t/api/v1", "node": "a"}}, "the node goes in node"),
    ({"external": {"url": "ftp://t", "node": "a"}}, "must be http"),
    ({"external": {"url": "https://user:pw@t", "node": "a"}}, "must be http"),
    ({"external": {"url": "https://t:port", "node": "a"}}, "not a number"),
    ({"external": {"url": "https://t", "node": "a/../b"}}, "names joined by '/'"),
    ({"external": {"url": "https://t", "node": "/a"}}, "names joined by '/'"),
    ({"external": {"url": "https://t", "node": "a b"}}, "names joined by '/'"),
    ({"own": True, "external": {}}, "must be own, or external"),
])
def test_an_external_tiled_is_checked(tmp_path, tiled, message):
    root, m = bran(tmp_path)
    m["tiled"] = tiled
    assert message in refused(root, m)


@pytest.mark.parametrize("code", ["v 1", "", "a/b", 4, "x" * 129])
def test_code_is_a_tag_or_commit(tmp_path, code):
    root, m = bran(tmp_path)
    m["code"] = code
    assert "code: must be a tag or commit" in refused(root, m)


@pytest.mark.parametrize("templates, message", [
    ("T001", "must be a list of method names"),
    (["T001", "../x"], "must be a list of method names"),
    (["T001", "T001"], "lists a method twice"),
])
def test_the_templates_are_method_names(tmp_path, templates, message):
    root, m = bran(tmp_path)
    m["gc"]["templates"] = templates
    assert message in refused(root, m)


def test_the_repos_setups_load():
    """The examples: sim-gc on gc-sim, bran and liquid-gc on our ChemStation server."""
    from fakes import TEST_SETUPS

    found = {name: load_setup(TEST_SETUPS / name, PLANS) for name in ("sim-gc", "bran", "liquid-gc")}
    assert {n: s.gc_server for n, s in found.items()} == {
        "sim-gc": "gc-sim", "bran": "chemstation", "liquid-gc": "chemstation"}
    assert found["liquid-gc"].chemstation.vials == "101-116" and found["bran"].chemstation.vials is None
    assert all(s.tiled.url is None and s.code is None for s in found.values())


def test_device_file_must_exist(tmp_path):
    root, m = bran(tmp_path)
    (root / "devices" / "H2_mfc.yaml").unlink()
    assert "no file 'devices/H2_mfc.yaml'" in refused(root, m)


def test_a_device_file_must_name_its_type(tmp_path):
    root, m = bran(tmp_path)
    (root / "devices" / "H2_mfc.yaml").write_text("limits: [0, 20]\n")
    assert "devices.H2_mfc (H2_mfc.yaml): type: must be a non-empty string" in refused(root, m)


def test_files_outside_the_setup_are_refused(tmp_path):
    root, m = bran(tmp_path)
    (tmp_path / "elsewhere.yaml").write_text("type: GCDetector\n")
    m["devices"]["gc"] = "../elsewhere.yaml"
    assert "outside the setup directory" in refused(root, m)


def test_a_setup_may_use_another_setups_skill(tmp_path):
    """The simulated on-line GC reads Bran's own gc/ (ADR-0015): a link to a sibling setup."""
    bran(tmp_path)
    root, m = gc_only(tmp_path)
    (root / "gc" / "SKILL.md").unlink()
    (root / "gc").rmdir()
    (root / "gc").symlink_to(Path("..") / "bran" / "gc")
    setup = load_setup(write(root, m), PLANS)
    assert setup.gc.skill == (tmp_path / "bran" / "gc").resolve()


def test_a_skill_outside_the_setups_is_refused(tmp_path):
    setups = tmp_path / "setups"
    setups.mkdir()
    root, m = bran(setups)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "SKILL.md").write_text("# skill\n")
    m["gc"]["skill"] = "../../elsewhere/"
    assert "outside the setups directory" in refused(root, m)


def test_skill_must_have_a_skill_md(tmp_path):
    root, m = bran(tmp_path)
    (root / "gc" / "SKILL.md").unlink()
    assert "no SKILL.md" in refused(root, m)


@pytest.mark.parametrize("seconds", [0, -1, True, "540"])
def test_expected_injection_s_must_be_a_positive_number(tmp_path, seconds):
    root, m = bran(tmp_path)
    m["gc"]["expected_injection_s"] = seconds
    assert "expected_injection_s: must be a" in refused(root, m)


def test_the_gc_must_be_a_listed_device(tmp_path):
    root, m = bran(tmp_path)
    m["gc"]["device"] = "gc2"
    assert "gc.device: 'gc2' is not listed under devices" in refused(root, m)


# ---- the allowed device classes ----------------------------------------------

ALLOWED = "allowed: ['GCDetector', 'MassFlowController']"


@pytest.mark.parametrize("type_name", ["Valve", "ophyd.sim.SynAxis", "os.system"])
def test_a_class_that_is_not_on_the_list_refuses_the_setup(tmp_path, type_name):
    root, m = bran(tmp_path)
    (root / "devices" / "H2_mfc.yaml").write_text(f"type: {type_name}\nlimits: [0, 20]\n")
    message = refused(root, m)
    assert f"devices.H2_mfc (H2_mfc.yaml): type {type_name!r} is not an allowed device class" \
        in message
    assert ALLOWED in message


def test_the_gc_must_be_a_gc_detector(tmp_path):
    root, m = bran(tmp_path)
    m["gc"]["device"] = "H2_mfc"
    del m["safe_state"]["H2_mfc"]
    assert "gc.device: the GC's device must be a GCDetector, not a MassFlowController" \
        in refused(root, m)


def test_a_safe_value_on_a_device_that_cannot_be_set(tmp_path):
    root, m = bran(tmp_path)
    (root / "devices" / "gc2.yaml").write_text("type: GCDetector\nlimits: [0, 1]\n")
    m["devices"]["gc2"] = "devices/gc2.yaml"
    m["safe_state"]["gc2"] = 0
    assert "safe_state.gc2: a GCDetector cannot be set, so it has no safe value" \
        in refused(root, m)


# ---- safe_state: one safe value per device but the GC, inside its limits --------------


def test_every_device_but_the_gc_needs_a_safe_value(tmp_path):
    root, m = bran(tmp_path)
    del m["safe_state"]["H2_mfc"]
    assert "no safe value for ['H2_mfc']" in refused(root, m)


def test_a_safe_value_for_an_unlisted_device(tmp_path):
    root, m = bran(tmp_path)
    m["safe_state"]["Ar_mfc"] = 0
    assert "safe_state: ['Ar_mfc'] not listed under devices" in refused(root, m)


def test_the_gc_has_no_safe_value(tmp_path):
    root, m = bran(tmp_path)
    m["safe_state"]["gc"] = 0
    assert "the GC 'gc' has no safe value" in refused(root, m)


def test_a_safe_value_outside_the_devices_limits(tmp_path):
    root, m = bran(tmp_path)
    m["safe_state"]["H2_mfc"] = 25
    assert "safe_state.H2_mfc: 25.0 is outside its limits [0.0, 20.0]" in refused(root, m)


def test_a_device_with_a_safe_value_needs_limits(tmp_path):
    root, m = bran(tmp_path)
    (root / "devices" / "H2_mfc.yaml").write_text("type: MassFlowController\n")
    assert "safe_state.H2_mfc: its device file has no limits" in refused(root, m)


@pytest.mark.parametrize("value", [True, "0", None])
def test_a_safe_value_is_a_number(tmp_path, value):
    root, m = bran(tmp_path)
    m["safe_state"]["H2_mfc"] = value
    assert "safe_state.H2_mfc: must be a number" in refused(root, m)


# ---- plans ----------------------------------------------------------------------------


def test_unknown_plan(tmp_path):
    root, m = bran(tmp_path)
    m["plans"] = ["injections", "blank"]
    assert "unknown plan 'blank'" in refused(root, m)


@pytest.mark.parametrize("plans, message", [
    ([], "plans must be a non-empty list of plan names"),
    ("injections", "plans must be a non-empty list of plan names"),
    (["injections", "injections"], "plans lists a plan twice"),
])
def test_plans_must_be_a_list_of_distinct_names(tmp_path, plans, message):
    root, m = bran(tmp_path)
    m["plans"] = plans
    assert message in refused(root, m)


@pytest.mark.parametrize("strategies, message", [
    ([], "strategies must be a non-empty list of names"),
    ("standard", "strategies must be a non-empty list of names"),
    (["standard", "standard"], "strategies lists a strategy twice"),
    (["Standard"], "strategy 'Standard' must be lowercase letters, digits and '-'"),
])
def test_strategies_must_be_a_list_of_distinct_names(tmp_path, strategies, message):
    root, m = bran(tmp_path)
    m["strategies"] = strategies
    assert message in refused(root, m)


# ---- a setup's checks --------------------------------------


def with_molsieve(tmp_path, limits: dict | None = None):
    """``bran`` with ``checks: [molsieve_window]`` and a limits file (None: no file)."""
    import json

    root, m = bran(tmp_path)
    m["checks"] = ["molsieve_window"]
    if limits is not None:
        (root / "limits.json").write_text(json.dumps(limits))
    return root, m


def test_a_setup_that_names_the_molsieve_check_loads(tmp_path):
    from fakes import molsieve_limits

    setup = load_setup(write(*with_molsieve(tmp_path, molsieve_limits())), PLANS)
    assert setup.checks == ("molsieve_window",)


def test_a_setup_without_checks_says_so(tmp_path):
    root, m = bran(tmp_path)
    assert load_setup(write(root, m), PLANS).checks == ()


@pytest.mark.parametrize("checks, message", [
    (["no_such_check"], "unknown check 'no_such_check'; known: ['molsieve_window']"),
    (["molsieve_window", "molsieve_window"], "checks lists a check twice"),
    ("molsieve_window", "checks must be a list of check names"),
    ([3], "checks must be a list of check names"),
    (None, "checks must be a list of check names"),
])
def test_checks_must_be_known_names(tmp_path, checks, message):
    root, m = bran(tmp_path)
    m["checks"] = checks
    assert message in refused(root, m)


def test_the_molsieve_check_without_a_limits_file_is_refused(tmp_path):
    assert "molsieve_window needs limits.json" in refused(*with_molsieve(tmp_path))


def test_the_molsieve_check_without_a_molsieve_block_is_refused(tmp_path):
    from fakes import molsieve_limits

    limits = molsieve_limits()
    del limits["molsieve"]
    assert "molsieve_window: limits.json has no molsieve block" in refused(
        *with_molsieve(tmp_path, limits))


def test_a_limits_file_that_does_not_load_is_refused(tmp_path):
    from fakes import molsieve_limits

    limits = molsieve_limits()
    limits["oven_temp_maxx"] = 1
    assert "limits.json does not load" in refused(*with_molsieve(tmp_path, limits))


def test_a_setup_without_checks_needs_no_limits_file(tmp_path):
    root, m = bran(tmp_path)
    (root / "limits.json").write_text("{ not json")
    assert load_setup(write(root, m), PLANS).checks == ()


# ---- the real setups in the repo ---------------------------------------------

SETUPS = Path(__file__).resolve().parent / "setups"


def test_bran_loads():
    setup = load_setup(SETUPS / "bran", registry())
    assert set(setup.devices) == {"gc", "N2_mfc", "CO2_mfc", "CH4_mfc", "calib_mfc"}
    assert setup.safe_state == {"N2_mfc": 0, "CO2_mfc": 0, "CH4_mfc": 0, "calib_mfc": 0}
    assert {d.type for name, d in setup.devices.items() if name != "gc"} == {"MassFlowController"}
    assert setup.gc.expected_injection_s == 540
    assert setup.strategies == ("standard", "valves")
    assert setup.checks == ()


def test_the_mfcs_limits_come_from_their_device_files():
    setup = load_setup(SETUPS / "bran", registry())
    assert {name: d.limits for name, d in setup.devices.items() if name != "gc"} == {
        "N2_mfc": (0, 200), "CO2_mfc": (0, 50), "CH4_mfc": (0, 50), "calib_mfc": (0, 20)}


def test_sim_gc_loads():
    setup = load_setup(SETUPS / "sim-gc", registry())
    assert set(setup.devices) == {"gc"} and setup.safe_state == {}
    assert setup.devices["gc"].type == "GCDetector"
    assert setup.checks == ("molsieve_window",)


def test_liquid_gc_loads():
    setup = load_setup(SETUPS / "liquid-gc", registry())
    assert set(setup.devices) == {"gc"} and setup.safe_state == {}
    assert setup.gc.expected_injection_s == 2700
    assert setup.strategies == ("standard",)
    assert setup.checks == ()


@pytest.mark.parametrize("name", ["bran", "liquid-gc"])
def test_gc_device_files_hold_hardware_only(name):
    """The instance, campaign and run keys are applied by the gateway."""
    device = yaml.safe_load((SETUPS / name / "devices" / "gc.yaml").read_text())
    assert not {"tiled_uri", "tiled_api_key_file", "experiment_name", "vial"} & set(device)


@pytest.mark.parametrize("file", ["setup.yaml", "devices/gc.yaml"])
def test_a_yaml_typo_is_refused_with_the_file_not_a_traceback(tmp_path, file):
    root, m = bran(tmp_path)
    write(root, m)
    (root / file).write_text("type: [GCDetector\n")
    with pytest.raises(ManifestError, match=f"{file.split('/')[0]}.*not YAML"):
        load_setup(root, PLANS)
