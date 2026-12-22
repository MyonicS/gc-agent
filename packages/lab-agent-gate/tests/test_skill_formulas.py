"""The resolution formula in the gc-scoring skill, run straight from the
skill's text, so the text the agent reads is what is tested.

The measure of truth is the valley between two built peaks: the lower it is,
the better they are separated. The formula printed in Boelrijk 2023 ranks a
peak that tails into its neighbour above one that tails away from it.
"""

from __future__ import annotations

import re
from importlib.resources import files

import numpy as np
import pytest

SKILL = files("lab_agent_gate") / "agent-instructions" / "skills" / "gc-scoring" / "SKILL.md"


@pytest.fixture(scope="module")
def skill() -> str:
    return SKILL.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def rs_facing(skill):
    code = next(b for b in re.findall(r"```python\n(.*?)```", skill, re.DOTALL)
                if "def rs_facing" in b)
    names: dict = {}
    exec(code, names)  # noqa: S102 -- our own skill file
    return names["rs_facing"]


def valley(dt, b_i, a_j, h_i, h_j) -> float:
    """The lowest signal between two peaks ``dt`` apart, as a fraction of the
    smaller one. Gaussian edges: the half-width at 0.135 of the height is 2 sigma."""
    t = np.linspace(0, dt, 4001)
    y = h_i * np.exp(-0.5 * (2 * t / b_i) ** 2) + h_j * np.exp(-0.5 * (2 * (dt - t) / a_j) ** 2)
    return y.min() / min(h_i, h_j)


def test_the_skills_own_table_matches_its_function(skill, rs_facing):
    rows = re.findall(r"^\| [^|]+ \| (\d+) \| (\d+) \| (\d\.\d\d) \|$", skill, re.MULTILINE)
    assert len(rows) == 3
    for b_i, a_j, rs in rows:
        assert rs_facing(0, 4, float(b_i), float(a_j), 1, 1) == pytest.approx(float(rs), abs=0.005)


def test_a_worse_valley_gives_a_lower_resolution(rs_facing):
    into, symmetric, away = (6, 1), (2, 2), (1, 1)        # b_i, a_j
    valleys = [valley(4, *edges, 1, 1) for edges in (into, symmetric, away)]
    rs = [rs_facing(0, 4, *edges, 1, 1) for edges in (into, symmetric, away)]
    assert valleys == sorted(valleys, reverse=True) and rs == sorted(rs)


def test_the_height_factor_widens_only_the_taller_peak(rs_facing):
    F = np.sqrt(1 + 0.5 * np.log(5))
    assert rs_facing(0, 6, 6, 1, 1, 5) == pytest.approx(6 / (6 + F * 1))
    assert rs_facing(0, 6, 1, 6, 5, 1) == pytest.approx(6 / (F * 1 + 6))      # its mirror image
    # F is where the taller peak's edge is at the smaller one's 0.135 level
    assert 5 * np.exp(-0.5 * (2 * F) ** 2) == pytest.approx(np.exp(-2))


def test_a_very_small_neighbour_still_has_a_resolution(rs_facing):
    """Below a height ratio of 0.135 the printed formula is undefined."""
    assert 0 < rs_facing(0, 4, 2, 2, 1, 0.01) < rs_facing(0, 4, 2, 2, 1, 1)
