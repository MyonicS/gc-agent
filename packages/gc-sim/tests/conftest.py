from __future__ import annotations

import pytest

from gc_sim.config import (Baseline, Compound, Cycle, Effects, Flow, Jitter, Molsieve, Oven, Plates,
                           Pneumatics, Precolumn, SimConfig)


@pytest.fixture
def cfg() -> SimConfig:
    """A small hand-made model: an unretained compound, two retained ones, and
    a permanent gas that the molsieve retains."""
    return SimConfig(
        compounds={
            "He": Compound(percent=5.0, lnk_a=0.0, lnk_b=-12.0, tcd=10.0, ms_lnk_b=-12.0),
            "gas": Compound(percent=5.0, lnk_a=500.0, lnk_b=-4.0, tcd=40.0, fid=100.0,
                            ms_lnk_a=1500.0, ms_lnk_b=-3.0, ms_tailing=0.5),
            "light": Compound(percent=1.0, lnk_a=2000.0, lnk_b=-6.0, fid=500.0, tcd=50.0,
                              pre_lnk_a=2000.0, pre_lnk_b=-5.0),
            "heavy": Compound(percent=1.0, lnk_a=5000.0, lnk_b=-11.0, fid=1500.0, tcd=50.0,
                              tailing=0.5, pre_lnk_a=5000.0, pre_lnk_b=-10.0),
        },
        oven=Oven(lag_min=0.1),
        flow=Flow(holdup_min=0.5, viscosity_exponent=0.68, delay_min=0.05),
        pneumatics=Pneumatics(needle=20.0, molsieve=5.0, bypass_line=30.0, outlet=50.0),
        molsieve=Molsieve(holdup_min=0.3, plates=2000.0),
        precolumn=Precolumn(holdup_min=0.05, plates=200.0),
        plates=Plates(b_term=1e-5, c_gas=1e-4, c_film=1e-4, injection_sd_min=0.005),
        fid=Baseline(offset=75.0, bleed_at_200c=50.0, bleed_per_c=0.05, noise=0.03, ripple=0.02,
                     drift=0.1, offset_jitter=2.0),
        tcd=Baseline(offset=10.0, bleed_at_200c=5.0, bleed_per_c=0.05, noise=0.02),
        jitter=Jitter(holdup=0.001, amount=0.01),
        cycle=Cycle(base_min=1.0, per_c_min=0.02),
        effects=Effects(),
    )
