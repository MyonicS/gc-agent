"""The fitted model under methods nobody would run: whatever the limits allow,
the chromatogram stays one a real GC could have made."""

from __future__ import annotations

import itertools
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from gc_sim.config import load_config
from gc_sim.method import Conditions, Program
from gc_sim.model import network_at, peaks
from gc_sim.traces import simulate

LIMITS = json.loads((Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups/sim-gc/limits.json").read_text())
CFG = load_config()
OVEN = LIMITS["oven_temp_min"], LIMITS["oven_temp_max"]
INLET = LIMITS["pressure_min"], LIMITS["pressure_max"]
AUX3 = tuple(LIMITS["aux_pressure_range"][2])
# The order in which a porous polymer lets them go.
ORDER = ["He", "N2", "CO", "CH4", "CO2", "C2H4", "C2H6", "C3H6", "C3H8", "1-C4H8", "n-C4H10"]


def random_program(rng, low: float, high: float, rates: tuple[float, float], minutes: float) -> Program:
    """Up to three ramps, up or down, within ``minutes``."""
    value = start = rng.uniform(low, high)
    used = hold = rng.uniform(0, minutes / 2)
    ramps = []
    for _ in range(rng.integers(0, 4)):
        final, rate, stay = rng.uniform(low, high), np.exp(rng.uniform(*np.log(rates))), rng.uniform(0, 4)
        used += abs(final - value) / rate + stay
        if used > minutes:
            break
        ramps.append((float(rate), float(final), float(stay)))
        value = final
    return Program(float(start), float(hold), tuple(ramps))


def random_method(seed: int) -> Conditions:
    rng = np.random.default_rng(seed)
    opened = rng.uniform(0, 5)
    return Conditions(
        oven=random_program(rng, *OVEN, (LIMITS["ramp_rate_min"], LIMITS["ramp_rate_max"]), 25.0),
        pressure=random_program(rng, *INLET, (0.05, LIMITS["pressure_ramp_rate_max"]), 25.0),
        split_ratio=CFG.split_ratio, load_time=0.2, inject_time=float(rng.uniform(0, 16)),
        aux=random_program(rng, *AUX3, (0.05, LIMITS["aux_pressure_ramp_rate_max"]), 25.0),
        window=(opened, opened + rng.uniform(0.01, 6)) if rng.random() < 0.6 else None,
    )


def assert_physical(cond: Conditions) -> None:
    net = network_at(cond, np.arange(0, cond.run_length + 1, 0.05), CFG)
    assert np.all(net.inlet > net.plot_q_out) and np.all(net.plot_q_out > net.join)  # Plot-Q flows forwards
    assert np.all(net.aux >= net.join)  # AUX 3 forwards, or not at all

    arrived = {}
    for p in peaks(cond, CFG):
        arrived[p.compound] = arrived.get(p.compound, 0.0) + p.transmitted
        if np.isfinite(p.apex):
            assert p.apex > 0 and 0 < p.sigma < 0.5 * p.apex, p
            assert p.fid_area >= 0 and p.tcd_area >= 0, p
            if p.path == "molsieve":
                assert cond.window[0] - 1e-3 <= p.left_plot_q <= cond.window[1] + 1e-3, p
    assert max(arrived.values()) <= 1 + 1e-6  # nothing is made on the way

    uncut = {p.compound: p.apex for p in peaks(replace(cond, window=None, inject_time=60.0), CFG)}
    times = [uncut[name] for name in ORDER]
    assert times == sorted(times)

    for signal in simulate(cond, CFG, np.random.default_rng(0)).signals.values():
        assert np.all(np.isfinite(signal)) and signal.min() > -200 and signal.max() < 1e5


@pytest.mark.parametrize("first", range(0, 120, 30))
def test_any_method_the_limits_allow_stays_physical(first):
    for seed in range(first, first + 30):
        assert_physical(random_method(seed))


def test_the_corners_of_the_limits_stay_physical():
    windows = (None, (0.0, 0.01), (0.0, 16.0), (0.5, 8.0))
    for temp, inlet, aux, inject, window in itertools.product(OVEN, INLET, AUX3, (0.0, 16.0), windows):
        assert_physical(Conditions(Program(temp, 8.0, ()), Program(inlet, 8.0, ()), CFG.split_ratio, 0.2,
                                   inject, Program(aux, 8.0, ()), window))


def test_the_baseline_stays_in_range_at_the_hottest_oven():
    """The runs end at 180 °C; the bleed's law has to hold up to the limit."""
    cond = Conditions(Program(OVEN[1], 10.0, ()), Program(INLET[1], 10.0, ()), CFG.split_ratio, 0.2, 0.0)
    signals = simulate(cond, CFG, np.random.default_rng(0)).signals  # inject_time 0: no peaks
    assert 100 < np.median(signals["FID1B"]) < 3000  # pA
    assert 0 < np.median(signals["TCD2C"]) < 100  # 25 uV


def test_aux_3_below_the_joins_pressure_closes():
    """A pressure regulator cannot take gas back. With AUX 3 closed nothing
    moves on the molsieve, so what the window put there stays."""
    cond = Conditions(Program(50.0, 10.0, ()), Program(1.5, 1.7, ((1.0, 5.0, 10.0),)), CFG.split_ratio, 0.2, 9.0,
                      Program(AUX3[0], 10.0, ()), window=(0.9, 1.6))
    net = network_at(cond, np.array([8.0]), CFG)
    assert net.aux == pytest.approx(net.join)
    early = replace(cond, pressure=Program(1.5, 20.0, ()))
    co = {name: [p.apex for p in peaks(c, CFG) if p.compound == "CO" and p.path == "molsieve"]
          for name, c in (("closed", cond), ("open", early))}
    assert co["open"] and (not co["closed"] or co["closed"][0] > co["open"][0])


def test_the_heats_of_adsorption_are_the_compounds_own():
    """ln k's slope times R: 5 to 60 kJ/mol on a porous polymer for N2 to the
    C4s, and more for a heavier compound."""
    for slope in ("lnk_a", "pre_lnk_a"):
        heats = [8.314e-3 * getattr(CFG.compounds[name], slope) for name in ORDER[1:]]
        assert heats == sorted(heats)
        assert 5 < heats[0] and heats[-1] < 60


def test_a_later_backflush_never_loses_more():
    base = Conditions(Program(45.0, 1.6, ((60.0, 150.0, 5.0),)), Program(1.5, 20.0, ()), CFG.split_ratio, 0.2, 9.0)
    shares = np.array([[p.transmitted for p in sorted(peaks(replace(base, inject_time=t), CFG),
                                                      key=lambda p: p.compound)] for t in np.arange(0, 9, 0.25)])
    assert np.all(np.diff(shares, axis=0) >= -1e-9)
    assert np.all(shares[0] < 1e-6) and np.all(shares[-1] > 0.99)


def test_the_windows_the_limits_allow_keep_co2_off_the_molsieve():
    """The latest close the window rule allows at each signed row (ADR-0014)."""
    rule = LIMITS["molsieve"]
    for row in rule["co2_front"]:
        for opened in (0.0, 0.5, 0.9 * row["front_min"]):
            gain = rule["window_flow_gain"]
            close = (row["front_min"] - rule["margin_min"] + gain * opened) / (1 + gain)
            if close <= opened:
                continue
            cond = Conditions(Program(row["oven_c"], 4.0, ((40.0, 180.0, 1.0),)), Program(row["inlet_bar"], 9.0, ()),
                              CFG.split_ratio, 0.2, 9.0, window=(opened, close))
            through = sum(p.transmitted for p in peaks(cond, CFG) if p.compound == "CO2" and p.path == "bypass")
            assert through > 0.999, (row, opened)
