"""The settings form's descriptions (settings_schema.py) against the loaders:
every key a loader takes is described, and nothing else is."""

from lab_agent_gate import lab, llm_config, manifest, settings_schema
from lab_agent_gate.llm_config import CACHE, THINKING


def keys(fields, *prefix) -> set[str]:
    """The next part of each field's key under ``prefix``."""
    n = len(prefix)
    return {f.key[n] for f in fields if f.key[:n] == prefix and len(f.key) > n}


def test_lab_yaml_is_described_key_by_key():
    fields = settings_schema.LAB_YAML
    assert keys(fields) == set(lab.LAB_KEYS)
    for section, allowed in lab.LAB_KEYS.items():
        assert keys(fields, section) == allowed, section


def test_setup_yaml_is_described_key_by_key():
    fields = settings_schema.SETUP_YAML
    assert keys(fields) == manifest.MANIFEST_KEYS | manifest.OPTIONAL_KEYS
    assert keys(fields, "gc") == manifest.GC_KEYS | manifest.GC_OPTIONAL
    assert keys(fields, "gc_server", "chemstation") == manifest.CHEMSTATION_KEYS
    assert keys(fields, "tiled", "external") == {"url", "node"}
    assert {c for f in fields if f.key == ("gc_server",) for c in f.choices} == {
        n for n in manifest.GC_SERVERS if n != "chemstation"}


def test_models_toml_is_described_key_by_key():
    fields = settings_schema.MODELS_TOML
    assert keys(fields) == {k for part in llm_config.TOP_KEYS for k in part}
    assert keys(fields, "backends", "*") == {k for part in llm_config.BACKEND_KEYS for k in part}
    assert keys(fields, "models", "*") == {k for part in llm_config.MODEL_KEYS for k in part}
    by_key = {f.key: f for f in fields}
    assert by_key[("models", "*", "thinking")].choices == THINKING
    assert by_key[("models", "*", "cache")].choices == CACHE
    optional = {k for k in llm_config.MODEL_KEYS[1]}
    assert {f.key[2] for f in fields if f.key[:2] == ("models", "*") and f.optional} == optional


def test_every_field_has_a_known_kind_and_its_lists_exist():
    lists = {"plans", "checks", "strategies", "devices", "models", "backends"}
    for fields in (settings_schema.LAB_YAML, settings_schema.SETUP_YAML, settings_schema.MODELS_TOML):
        for f in fields:
            assert f.kind in settings_schema.KINDS, f.key
            assert f.label and f.help.endswith("."), f.key
            if f.kind in ("choice", "choices"):
                assert isinstance(f.choices, tuple) or f.choices in lists, f.key


def test_which_files_have_a_form():
    assert settings_schema.fields_for("lab.yaml") is settings_schema.LAB_YAML
    assert settings_schema.fields_for("setups/bran/setup.yaml") is settings_schema.SETUP_YAML
    assert settings_schema.fields_for("setups/bran/limits.json") is None
    assert settings_schema.fields_for("setups/bran/devices/setup.yaml") is None
