"""The page's backend with fake bridges (page_fakes.py)."""

import pytest

from page_fakes import Page


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path)


@pytest.fixture
def two(tmp_path):
    return Page(tmp_path, names=("sim-gc", "sim-gc-b"))
