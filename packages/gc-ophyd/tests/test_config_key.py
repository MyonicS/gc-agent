"""The GC device's Tiled key file: written by the key job as
``TILED_API_KEY=<key>``, or pasted bare with `gc-agent secret set`."""

import pytest

from gc_ophyd.config import _read_api_key


@pytest.mark.parametrize("line", ["TILED_API_KEY=abc123\n", "abc123\n", " TILED_API_KEY=abc123 \n"])
def test_a_key_is_read_with_or_without_its_name(tmp_path, line):
    (tmp_path / "key").write_text(line)
    assert _read_api_key(str(tmp_path / "key")) == "abc123"


@pytest.mark.parametrize("line", ["", "\n", "TILED_API_KEY=\n"])
def test_an_empty_key_is_refused_naming_the_file(tmp_path, line):
    (tmp_path / "key").write_text(line)
    with pytest.raises(ValueError, match="key: no Tiled key in it"):
        _read_api_key(str(tmp_path / "key"))
