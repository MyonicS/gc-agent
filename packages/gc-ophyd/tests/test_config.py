"""gc_ophyd.config.load_device() -- layout selection (ADR-0004)."""

from __future__ import annotations

import pytest
import yaml

from gc_ophyd.config import load_device
from gc_ophyd.store import PerInjectionChromatogramStore, StackedChromatogramStore


def _write_config(tmp_path, tiled_server, **overrides):
    cfg = {
        "type": "GCDetector",
        "name": "gc",
        "base_url": "http://gc-pc.invalid:8000",
        "method": "TEMPLATE",
        "data_dir": "C:/cs_data",
        "experiment_name": "test",
        "tiled_uri": tiled_server.uri,
        **overrides,
    }
    path = tmp_path / "gc.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


def test_default_layout_is_stacked(tmp_path, tiled_server):
    device = load_device(str(_write_config(tmp_path, tiled_server)))
    assert isinstance(device._store, StackedChromatogramStore)


def test_layout_per_injection(tmp_path, tiled_server):
    path = _write_config(tmp_path, tiled_server, layout="per_injection")
    device = load_device(str(path))
    assert isinstance(device._store, PerInjectionChromatogramStore)


def test_unknown_layout_rejected(tmp_path, tiled_server):
    path = _write_config(tmp_path, tiled_server, layout="bogus")
    with pytest.raises(ValueError, match="layout"):
        load_device(str(path))


def test_vial_from_config_reaches_the_client(tmp_path, tiled_server):
    device = load_device(str(_write_config(tmp_path, tiled_server, vial=2)))
    assert device._client.vial == 2
    assert load_device(str(_write_config(tmp_path, tiled_server)))._client.vial is None


def test_overrides_set_and_replace_keys(tmp_path, tiled_server):
    """A hardware-only file gets the campaign and run keys at load."""
    path = _write_config(tmp_path, tiled_server)
    device = load_device(str(path), experiment_name="campaign_7", vial=103)
    assert device._client.experiment_name == "campaign_7"
    assert device._client.vial == 103
    assert load_device(str(path))._client.experiment_name == "test"   # the file is unchanged


def test_overrides_supply_a_key_missing_from_the_file(tmp_path, tiled_server):
    cfg = yaml.safe_load(_write_config(tmp_path, tiled_server).read_text())
    del cfg["tiled_uri"], cfg["experiment_name"]
    path = tmp_path / "hardware_only.yaml"
    path.write_text(yaml.safe_dump(cfg))
    device = load_device(str(path), tiled_uri=tiled_server.uri, experiment_name="c")
    assert device._client.experiment_name == "c"


def test_an_unknown_override_is_refused(tmp_path, tiled_server):
    with pytest.raises(ValueError, match="Unrecognized GC device config keys: \\['experiment'\\]"):
        load_device(str(_write_config(tmp_path, tiled_server)), experiment="typo")


@pytest.mark.parametrize("key", ["type", "name"])
def test_type_and_name_cannot_be_overridden(tmp_path, tiled_server, key):
    with pytest.raises(ValueError, match="cannot be overridden"):
        load_device(str(_write_config(tmp_path, tiled_server)), **{key: "x"})
