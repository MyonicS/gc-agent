"""The physics, against what textbook GC says it must do."""

from __future__ import annotations

import numpy as np
import pytest

from gc_sim.method import Conditions, Program, ValvesNotSimulated, conditions
from gc_sim.config import Effects
from gc_sim.model import holdup, network, peaks, precolumn_holdup
from gc_sim.traces import simulate


def isothermal(temp: float = 100.0, pressure: float = 2.0, minutes: float = 10.0,
               split: float = 4.0, inject_time: float = 9.0, aux: float = 0.8,
               window: tuple[float, float] | None = None) -> Conditions:
    return Conditions(
        oven=Program(temp, minutes, ()),
        pressure=Program(pressure, minutes, ()),
        split_ratio=split,
        load_time=0.2,
        inject_time=inject_time,
        aux=Program(aux, minutes, ()),
        window=window,
    )


def by_name(found, path="bypass"):
    return {p.compound: p for p in found if p.path == path}


def test_a_program_holds_ramps_and_holds_again():
    oven = Program(50.0, 1.0, ((10.0, 100.0, 2.0),))
    assert oven.length() == pytest.approx(8.0)
    assert oven.at(np.array([0.5, 1.0, 3.5, 6.0, 7.0, 20.0])) == pytest.approx(
        [50.0, 50.0, 75.0, 100.0, 100.0, 100.0])


def test_isothermal_retention_is_the_textbook_one(cfg):
    """At constant T and p: t_R = start + pre-column + t_M (1 + k)."""
    cond = isothermal()
    net = network(np.float64(2.0), np.float64(0.8), np.bool_(False), cfg.pneumatics)
    tm = float(holdup(np.float64(100.0), net, cfg.flow, cfg.pneumatics))
    tm_pre = float(precolumn_holdup(np.float64(100.0), net, cond.split_ratio, cfg))
    c = cfg.compounds["light"]
    k = np.exp(c.lnk_a / 373.15 + c.lnk_b)
    k_pre = np.exp(c.pre_lnk_a / 373.15 + c.pre_lnk_b)
    expected = cfg.flow.delay_min + tm_pre * (1 + k_pre) + tm * (1 + k)  # injected at 0
    assert by_name(peaks(cond, cfg))["light"].apex == pytest.approx(expected, abs=0.002)
    assert tm == pytest.approx(cfg.flow.holdup_min)  # the reference conditions


def test_higher_pressure_and_temperature_elute_earlier(cfg):
    base = by_name(peaks(isothermal(), cfg))["heavy"].apex
    assert by_name(peaks(isothermal(pressure=3.0), cfg))["heavy"].apex < base
    assert by_name(peaks(isothermal(temp=130.0), cfg))["heavy"].apex < base


def test_the_carrier_gets_more_viscous_when_hot(cfg):
    """At constant pressure the unretained peak comes later in a hotter oven."""
    assert by_name(peaks(isothermal(temp=150.0), cfg))["He"].apex > \
        by_name(peaks(isothermal(temp=50.0), cfg))["He"].apex


def test_the_backflush_vents_what_is_still_on_the_precolumn(cfg):
    cond = isothermal(temp=60.0, minutes=30.0, inject_time=0.3)
    found = by_name(peaks(cond, cfg))
    assert found["He"].transmitted == pytest.approx(1.0)
    assert found["heavy"].transmitted < 0.01
    assert found["heavy"].fid_area < 0.01 * cfg.compounds["heavy"].fid


def test_a_higher_split_puts_less_on_the_column(cfg):
    low = by_name(peaks(isothermal(split=4.0), cfg))["light"].fid_area
    high = by_name(peaks(isothermal(split=9.0), cfg))["light"].fid_area
    assert high == pytest.approx(low * 5 / 10)


def test_a_hotter_column_gets_a_larger_share_of_the_sample(cfg):
    """The inlet meters its total flow for a bare column; the needle valve
    behind the real one does not warm with the oven, so Plot-Q's flow falls
    less than the total does."""
    cfg.pneumatics.temperature_exponent = 1.69
    cfg.pneumatics.needle = 1.5
    cold = by_name(peaks(isothermal(temp=40.0), cfg))["light"].fid_area
    hot = by_name(peaks(isothermal(temp=120.0), cfg))["light"].fid_area
    assert 1.05 * cold < hot < 1.5 * cold


def test_a_temperature_program_sharpens_late_peaks(cfg):
    iso = by_name(peaks(isothermal(temp=60.0, minutes=60.0), cfg))["heavy"]
    ramp = Conditions(oven=Program(60.0, 0.0, ((20.0, 200.0, 50.0),)),
                      pressure=Program(2.0, 60.0, ()), split_ratio=3.0, load_time=0.2,
                      inject_time=9.0)
    programmed = by_name(peaks(ramp, cfg))["heavy"]
    assert programmed.apex < iso.apex
    assert programmed.sigma < iso.sigma


def _with_valves(events):
    return {
        "oven": {"initial_temp": 50.0, "initial_hold": 5.0, "ramps": []},
        "inlets": [{"inlet": 1, "pressure_bar": {"initial_value": 2.0, "initial_hold": 5.0,
                                                  "ramps": []}, "split_ratio": 3.0}],
        "valve_events": [{"time": t, "position": 3, "value": v} for t, v in events],
        "gas_sampling_valve": {"load_time": 0.2, "inject_time": 4.0},
        "aux_pressures": [{"aux": 3, "pressure_bar": {"initial_value": 1.2, "initial_hold": 0.0,
                                                      "ramps": []}}],
    }


def test_the_window_and_aux_3_are_read_from_the_method():
    cond = conditions(_with_valves([(0.0, 1), (0.8, 0), (1.5, 1)]))
    assert cond.window == (0.8, 1.5)
    assert cond.aux.initial == 1.2
    assert conditions(_with_valves([(0.0, 1), (2.0, 1)])).window is None
    # V3 starts ON (its initial state, which the read-back does not list)
    assert conditions(_with_valves([(0.77, 0), (1.92, 1)])).window == (0.77, 1.92)


def test_valves_the_simulator_does_not_model_are_refused():
    with pytest.raises(ValvesNotSimulated, match="one window"):
        conditions(_with_valves([(0.77, 0)]))
    with pytest.raises(ValvesNotSimulated, match="one window"):
        conditions(_with_valves([(0.0, 1), (0.5, 0), (0.8, 1), (1.0, 0), (1.5, 1)]))


def test_aux_3_slows_plot_q_through_the_join(cfg):
    """More AUX 3 flow raises the pressure where the paths join, so Plot-Q's
    outlet pressure, so everything on Plot-Q comes later."""
    low = by_name(peaks(isothermal(aux=0.5), cfg))["He"].apex
    high = by_name(peaks(isothermal(aux=1.5), cfg))["He"].apex
    assert high > low


def test_the_window_sends_what_leaves_plot_q_onto_the_molsieve(cfg):
    bypass = by_name(peaks(isothermal(), cfg))
    t_gas = bypass["gas"].apex
    switched = peaks(isothermal(window=(t_gas - 0.3, t_gas + 0.3)), cfg)
    on_sieve = by_name(switched, "molsieve")
    assert on_sieve["gas"].transmitted == pytest.approx(1.0, abs=1e-3)
    assert "gas" not in by_name(switched)
    assert on_sieve["gas"].apex > t_gas  # it is retained there
    assert on_sieve["gas"].tailing == cfg.compounds["gas"].ms_tailing
    # What leaves Plot-Q after the window never sees the molsieve.
    assert by_name(switched)["heavy"].transmitted == pytest.approx(1.0)


def test_a_molsieve_less_conductive_than_the_needle_slows_plot_q_in_the_window(cfg):
    """During the window Plot-Q feeds the molsieve instead of the needle
    valve: a higher back pressure, so what is still on Plot-Q comes later."""
    t_gas = by_name(peaks(isothermal(), cfg))["gas"].apex
    window = (t_gas - 0.3, t_gas + 0.3)
    assert by_name(peaks(isothermal(window=window), cfg))["light"].apex > \
        by_name(peaks(isothermal(), cfg))["light"].apex


def test_a_band_cut_by_the_window_reaches_both_paths(cfg):
    # The molsieve as open as the needle valve and the bypass line, so the
    # window does not move Plot-Q.
    cfg.pneumatics.molsieve = cfg.pneumatics.bypass_line = cfg.pneumatics.needle
    bypass = by_name(peaks(isothermal(), cfg))["gas"]
    switched = peaks(isothermal(window=(bypass.apex - 0.5, bypass.apex)), cfg)
    on_sieve, rest = by_name(switched, "molsieve")["gas"], by_name(switched)["gas"]
    assert on_sieve.transmitted == pytest.approx(0.5, abs=0.02)
    assert on_sieve.transmitted + rest.transmitted == pytest.approx(1.0, abs=1e-6)
    assert rest.sigma < bypass.sigma  # only the band's tail


def test_aux_3_after_the_window_drives_the_molsieve(cfg):
    t_gas = by_name(peaks(isothermal(), cfg))["gas"].apex
    window = (t_gas - 0.3, t_gas + 0.3)
    slow = by_name(peaks(isothermal(window=window, aux=0.5), cfg), "molsieve")["gas"].apex
    fast = by_name(peaks(isothermal(window=window, aux=1.5), cfg), "molsieve")["gas"].apex
    assert fast < slow


def test_what_sticks_to_the_molsieve_never_leaves_it(cfg):
    t_light = by_name(peaks(isothermal(), cfg))["light"].apex
    switched = peaks(isothermal(window=(0.0, t_light + 0.5)), cfg)
    assert "light" not in by_name(switched, "molsieve")
    assert "light" not in by_name(switched)


def test_the_tcd_measures_a_concentration_the_fid_a_mass_flow(cfg):
    """More AUX 3 through the detectors dilutes the TCD's peaks; the FID's
    change only by the share Plot-Q gets against its higher back pressure."""
    low = by_name(peaks(isothermal(aux=0.5), cfg))["light"]
    high = by_name(peaks(isothermal(aux=1.5), cfg))["light"]
    assert high.tcd_area < 0.6 * low.tcd_area
    assert 0.95 * low.fid_area < high.fid_area < low.fid_area


def test_the_tcds_makeup_gas_dilutes_its_peaks(cfg):
    """With makeup gas the same change of AUX 3 changes the TCD's areas less."""
    def drop():
        low, high = (by_name(peaks(isothermal(aux=a), cfg))["light"].tcd_area for a in (0.5, 1.5))
        return high / low

    without = drop()
    cfg.pneumatics.makeup = 20.0
    assert without < drop() < 1.0


def test_the_detectors_spike_where_v3_switches(cfg):
    cfg.tcd.switch_spike, cfg.tcd.switch_ring_min, cfg.tcd.switch_decay_min = -100.0, 0.004, 0.003
    quiet = dict(noise=False, drift=False, ripple=False, jitter=False)
    cond = isothermal(window=(0.3, 0.6))
    rng = np.random.default_rng(0)
    cfg.effects = Effects(**quiet)
    with_spikes = simulate(cond, cfg, rng)
    cfg.effects = Effects(**quiet, switches=False)
    without = simulate(cond, cfg, rng)
    spike = with_spikes.signals["TCD2C"] - without.signals["TCD2C"]
    t = with_spikes.time
    for at in cond.window:
        near = (t >= at) & (t < at + 0.02)
        assert spike[near].min() < -50
    assert np.abs(spike[(t > 0.35) & (t < 0.55)]).max() < 1e-3  # gone between the switches
