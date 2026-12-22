"""The example setups in `setups/`: whatever is there loads. The other tests
use copies of their own (setups/README.md, next to this file), so a lab may
change or delete the examples."""

import pytest

from lab_agent_gate.lab import EXAMPLE_SETUP, REPO_SETUPS
from lab_agent_gate.manifest import load_setup
from lab_agent_gate.plans import registry

EXAMPLES = sorted(p.parent.name for p in REPO_SETUPS.glob("*/setup.yaml"))


@pytest.mark.parametrize("name", EXAMPLES)
def test_an_example_loads_and_is_whole(name):
    setup = load_setup(REPO_SETUPS / name, registry())
    assert setup.name == name
    links = [p for p in (REPO_SETUPS / name).rglob("*") if p.is_symlink()]
    assert links == []                  # each example stands alone


def test_the_one_gc_agent_init_copies_is_there():
    assert EXAMPLE_SETUP in EXAMPLES
