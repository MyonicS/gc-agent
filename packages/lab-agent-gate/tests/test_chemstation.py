"""Our ChemStation server as a service of its setup:
the block in setup.yaml, the variables `up` derives from it, the
hosts the agent must not reach, doctor's line for the shares."""

from __future__ import annotations

import pytest
import yaml

from lab_agent_gate.manifest import load_setup

from test_manifest import PLANS, bran, refused, write

BRAN_GC = {"type": "GCDetector", "base_url": "http://gc-server:8000",
           "method_dir": "C:\\cs_data\\1\\Methods\\Automation\\",
           "data_dir": "C:\\cs_data\\1\\Data\\Automation"}


def chemstation_block(**changes):
    block = {"pc": "192.0.2.11",
             "folders": {"comm": {"mount": "/mnt/bran-gc/comm"},
                         "data": {"mount": "/mnt/bran-gc/data",
                                  "chemstation": "C:\\cs_data\\1\\Data\\Automation"},
                         "methods": {"mount": "/mnt/bran-gc/methods",
                                     "chemstation": "C:\\cs_data\\1\\Methods\\Automation"}},
             "start_timeout_s": 900, "vials": None}
    block.update(changes)
    return {"chemstation": block}


def chemstation_bran(tmp_path, gc_file=None, **changes):
    root, m = bran(tmp_path)
    (root / "devices" / "gc.yaml").write_text(yaml.safe_dump(gc_file or BRAN_GC))
    m["gc_server"] = chemstation_block(**changes)
    return root, m


def folders(comm="/mnt/c", data="/mnt/d", methods="/mnt/m", data_name="C:\\d", methods_name="C:\\m"):
    return {"comm": {"mount": comm}, "data": {"mount": data, "chemstation": data_name},
            "methods": {"mount": methods, "chemstation": methods_name}}


# ---- the block ----------------------------------------------------------------------------------

def test_a_chemstation_block_loads_and_gives_the_servers_settings(tmp_path):
    setup = load_setup(write(*chemstation_bran(tmp_path)), PLANS)
    chem = setup.chemstation
    assert setup.gc_server == "chemstation"
    assert setup.gc_server_compose == "packages/gc-automation/compose.yaml"
    assert (chem.pc, chem.comm, chem.data, chem.methods) == (
        "192.0.2.11", "/mnt/bran-gc/comm", "/mnt/bran-gc/data", "/mnt/bran-gc/methods")
    assert chem.path_map == ("C:\\cs_data\\1\\Data\\Automation=/mnt/bran-gc/data;"
                             "C:\\cs_data\\1\\Methods\\Automation=/mnt/bran-gc/methods")
    assert (chem.start_timeout_s, chem.vials) == (900.0, None)


def test_the_other_gc_servers_have_no_block(tmp_path):
    assert load_setup(write(*bran(tmp_path)), PLANS).chemstation is None


def test_the_liquid_gcs_vials(tmp_path):
    root, m = chemstation_bran(tmp_path, vials="101-116")
    assert load_setup(write(root, m), PLANS).chemstation.vials == "101-116"


def test_a_bare_chemstation_is_refused_with_the_block_it_needs(tmp_path):
    root, m = bran(tmp_path)
    m["gc_server"] = "chemstation"
    assert "chemstation is a block" in refused(root, m)


@pytest.mark.parametrize("changes, message", [
    ({"pc": "192.0.2.11;rm"}, "must be an address or a host name"),
    ({"extra": 1}, "unknown key 'extra'"),
    ({"folders": {k: v for k, v in folders().items() if k != "methods"}}, "missing ['methods']"),
    ({"folders": folders(comm="mnt/c")}, "must be an absolute path"),
    ({"folders": folders(comm="/mnt/../etc")}, "must be an absolute path"),
    ({"folders": folders(comm="/mnt/a b")}, "must be an absolute path"),
    ({"folders": folders(comm="/mnt/g", data="/mnt/g/data")}, "is inside /mnt/g"),
    ({"folders": folders(data="/mnt/m")}, "a mount is named twice"),
    ({"folders": {**folders(), "comm": {"mount": "/mnt/c", "chemstation": "C:\\c"}}},
     "unknown key 'chemstation'"),
    ({"folders": folders(data_name="C:\\d=x")}, "must be a Windows folder"),
    ({"folders": folders(data_name="C:\\d;e")}, "must be a Windows folder"),
    ({"folders": folders(data_name="C:\\$HOME")}, "must be a Windows folder"),
    ({"folders": folders(data_name="/d")}, "must be a Windows folder"),
    ({"folders": folders(data_name="C:\\d ")}, "must be a Windows folder"),
    ({"start_timeout_s": 0}, "must be a positive number"),
    ({"vials": "101-116,abc"}, "vials: must be null"),
    ({"vials": 101}, "vials: must be null"),
])
def test_a_chemstation_block_is_read_strictly(tmp_path, changes, message):
    root, m = chemstation_bran(tmp_path, **changes)
    assert message in refused(root, m)


def test_the_block_is_required_whole(tmp_path):
    root, m = chemstation_bran(tmp_path)
    del m["gc_server"]["chemstation"]["vials"]
    assert "missing ['vials']" in refused(root, m)


@pytest.mark.parametrize("changes, message", [
    ({"base_url": "http://127.0.0.1:8011"}, "base_url must be http://gc-server:8000"),
    ({"data_dir": "D:\\Work\\Automation_data"}, "is not the folder gc_server.chemstation names"),
    ({"method_dir": None}, "method_dir None is not the folder"),
])
def test_the_gc_device_file_must_match_the_block(tmp_path, changes, message):
    root, m = chemstation_bran(tmp_path, gc_file={**BRAN_GC, **changes})
    assert message in refused(root, m)


def test_chemstations_folder_names_match_without_case_or_a_trailing_backslash(tmp_path):
    gc_file = {**BRAN_GC, "data_dir": "c:\\CS_DATA\\1\\Data\\Automation\\"}
    assert load_setup(write(*chemstation_bran(tmp_path, gc_file=gc_file)), PLANS).chemstation


def test_the_safe_path_reads_a_chemstation_setup_too(tmp_path):
    from lab_agent_gate.manifest import load_safe_state

    root = write(*chemstation_bran(tmp_path))
    safe, failed = load_safe_state(root)
    assert set(safe) == {"N2_mfc", "CO2_mfc", "CH4_mfc", "H2_mfc"} and not failed
