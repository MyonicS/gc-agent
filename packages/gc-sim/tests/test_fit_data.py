"""The fit's check of its raw data: a fit on another file must not pass for the same fit."""

from __future__ import annotations

import hashlib
from pathlib import Path

FIT = Path(__file__).parents[1] / "fit"


def test_a_missing_or_another_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(FIT)
    from reproduce import data_problem

    raw, checksum = tmp_path / "raw.h5", tmp_path / "data.sha256"
    checksum.write_text(f"{hashlib.sha256(b'the data').hexdigest()}  raw.h5\n")
    assert "no raw data" in data_problem(raw, checksum)
    raw.write_bytes(b"other data")
    assert "not the file the fit was made with" in data_problem(raw, checksum)
    raw.write_bytes(b"the data")
    assert data_problem(raw, checksum) is None
