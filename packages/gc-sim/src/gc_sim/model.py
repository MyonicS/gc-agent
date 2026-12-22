"""The physics: where and how wide each compound's peak is, and how big.

Textbook GC, extended to programs, the pre-column and the molsieve:

- the carrier's pressures from a small network of compressible laminar
  flows: Plot-Q, then the needle valve (V3 ON) or the molsieve (V3 OFF, the
  window), and AUX 3 through the molsieve (V3 ON) or the bypass line (V3
  OFF), joining before the detectors; so AUX 3 and the window move Plot-Q's
  outlet pressure, and with it everything still on Plot-Q;
- each column's hold-up time from its inlet and outlet pressures, the
  carrier's viscosity rising with temperature;
- the columns' temperature lags the oven's setpoint (first order);
- retention ln k = A/T + B per compound, on each column;
- migration through a program: a band moves 1 / (t_M (1 + k)) of the column
  per minute, and leaves when that adds up to one column;
- the pre-column first, at the total flow the inlet meters; at the backflush, what has
  not left it is vented (a share of a band that straddles the switch: only
  its front goes on, so its peak is narrower and earlier);
- the window: the part of a band that leaves Plot-Q while V3 is OFF goes
  onto the molsieve, the rest to the detectors directly; a band cut by an
  edge of the window becomes two (or three) peaks;
- widths from the Golay equation at the conditions of elution, plus the
  width a band already has when it leaves the pre-column, scaled by how much
  faster it moves on Plot-Q at the end than at the start; on the molsieve,
  a plate number and the width the band brings from Plot-Q;
- areas from a response per compound and the shares: how much of the sample
  goes onto the column is the real flow into it over the flow the inlet
  meters, which is set for the column configured in ChemStation; the TCD
  measures a concentration, so its areas fall as the flow through it rises,
  its makeup gas included;
- AUX 3's regulator lets gas out only: below the junction's pressure it is
  closed.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.signal import lfilter
from scipy.stats import norm

from .config import Flow, Plates, Pneumatics, SimConfig
from .method import AUX3_DEFAULT_BAR, Conditions

P_ATM = 1.01325  # bar
T_REF_K = 373.15  # the hold-up times are given at 100 °C ...
P_REF_BAR = 2.0  # ... inlet 1 at 2 bar (gauge) ...
AUX_REF_BAR = AUX3_DEFAULT_BAR  # ... AUX 3 at 0.8 bar, V3 ON
SPLIT_REF = 4.0  # ... and responses at split ratio 4
DT = 0.001  # min, the integration step
MARGIN = 5.0  # min integrated past the run's end, so late peaks are found as late
MIN_SHARE = 1e-4  # a part of a band smaller than this is no peak


@dataclass(frozen=True)
class Peak:
    compound: str
    path: str  # "bypass" (Plot-Q to the detectors) or "molsieve" (through it)
    apex: float  # min
    sigma: float  # min, of the Gaussian part
    transmitted: float  # share that reached the detectors along this path
    left_precolumn: float  # min, when the band's centre left Col1
    precolumn_sd: float  # min, the band's width then
    precolumn_sigma: float  # min, what that width adds at the detector
    left_plot_q: float  # min, when this part's highest point left Plot-Q
    fid_area: float
    tcd_area: float
    tailing: float  # tau / sigma
    holdup_at_elution: float  # min, the last column's t_M when the peak leaves it
    k_at_elution: float  # its retention factor then


@dataclass(frozen=True)
class Network:
    """The squared absolute pressures (bar²) at the inlet, Plot-Q's outlet and
    where both paths join before the detectors, at each time."""

    inlet: np.ndarray
    plot_q_out: np.ndarray
    join: np.ndarray
    aux: np.ndarray
    window: np.ndarray  # V3 OFF


def network(p_gauge: np.ndarray, aux_gauge: np.ndarray, window: np.ndarray,
            pn: Pneumatics, resistance: np.ndarray | float = 1.0) -> Network:
    """Solve the flows (each conductance × the difference of squared pressures;
    Plot-Q's conductance is 1 at 100 °C): Plot-Q in series with the needle
    valve, or with the molsieve during the window; AUX 3 through the
    molsieve, or the bypass line during the window; both, and the TCD's
    makeup gas, into the outlet.

    :param resistance: the columns', relative to 100 °C: their conductances
        fall as the oven heats (``Pneumatics.temperature_exponent``); the
        needle valve, the bypass line and the detectors' lines are outside the
        oven and keep theirs.
    """
    x_in = (np.asarray(p_gauge) + P_ATM) ** 2
    x_aux = (np.asarray(aux_gauge) + P_ATM) ** 2
    window = np.asarray(window, dtype=bool)
    plot_q = 1.0 / np.asarray(resistance)
    sieve = pn.molsieve / np.asarray(resistance)
    after_q = np.where(window, sieve, pn.needle)  # in series with Plot-Q
    aux_path = np.where(window, pn.bypass_line, sieve)
    series = plot_q * after_q / (plot_q + after_q)  # Plot-Q and what follows it, as one
    into_outlet = pn.outlet * P_ATM**2 + pn.makeup
    join = (series * x_in + aux_path * x_aux + into_outlet) / (series + aux_path + pn.outlet)
    # AUX 3's regulator lets gas out, never in: set below the join's pressure
    # it closes, and its line fills to that pressure and stands still.
    without_aux = (series * x_in + into_outlet) / (series + pn.outlet)
    closed = x_aux <= join
    join = np.where(closed, without_aux, join)
    x_aux = np.where(closed, without_aux, x_aux)
    q_out = (plot_q * x_in + after_q * join) / (plot_q + after_q)
    return Network(inlet=x_in, plot_q_out=q_out, join=join, aux=x_aux, window=window)


def network_at(cond: Conditions, t: np.ndarray, cfg: SimConfig) -> Network:
    """The network at times ``t`` (min) of a run, at the columns' temperature then."""
    t = np.atleast_1d(np.asarray(t, dtype=float))
    grid = np.arange(0.0, t.max() + 2 * DT, DT)
    temp = np.interp(t, grid, column_temperature(cond.oven.at(grid), DT, cfg.oven.lag_min))
    return network(cond.pressure.at(t), cond.aux.at(t), window_open(cond, t), cfg.pneumatics,
                   _resistance(temp, cfg.pneumatics))


def window_open(cond: Conditions, t: np.ndarray) -> np.ndarray:
    """Where V3 is OFF (the molsieve in Plot-Q's path), at each time ``t``."""
    if cond.window is None:
        return np.zeros(t.size, dtype=bool)
    return (t >= cond.window[0]) & (t < cond.window[1])


def _shape(x_in: np.ndarray, x_out: np.ndarray) -> np.ndarray:
    """A column's hold-up time over its geometry and viscosity:
    (p_i³ − p_o³) / (p_i² − p_o²)² (James and Martin)."""
    return (x_in**1.5 - x_out**1.5) / (x_in - x_out) ** 2


def _reference(pn: Pneumatics) -> Network:
    return network(np.float64(P_REF_BAR), np.float64(AUX_REF_BAR), np.bool_(False), pn)


def _viscosity(temp_c: np.ndarray, flow: Flow) -> np.ndarray:
    return ((temp_c + 273.15) / T_REF_K) ** flow.viscosity_exponent


def _resistance(temp_c: np.ndarray, pn: Pneumatics) -> np.ndarray:
    """The columns' resistance to flow, relative to 100 °C."""
    return ((temp_c + 273.15) / T_REF_K) ** pn.temperature_exponent


def holdup(temp_c: np.ndarray, net: Network, flow: Flow, pn: Pneumatics) -> np.ndarray:
    """Plot-Q's hold-up time (min)."""
    ref = _reference(pn)
    return flow.holdup_min * _viscosity(temp_c, flow) * _shape(net.inlet, net.plot_q_out) / _shape(
        ref.inlet, ref.plot_q_out)


def column_flow(net: Network, pn: Pneumatics) -> np.ndarray:
    """Plot-Q's flow, relative to the reference state's (viscosity aside)."""
    ref = _reference(pn)
    return (net.inlet - net.plot_q_out) / (ref.inlet - ref.plot_q_out)


def outlet_flow(net: Network, pn: Pneumatics) -> np.ndarray:
    """The flow through the detectors, Plot-Q's, AUX 3's and the TCD's makeup
    gas, relative to the reference state's (their lines are outside the oven)."""
    ref = _reference(pn)
    return (net.join - P_ATM**2) / (ref.join - P_ATM**2)


def precolumn_holdup(temp_c: np.ndarray, net: Network, split: float, cfg: SimConfig) -> np.ndarray:
    """Col1's hold-up time (min): the gas it holds over the inlet's total flow.
    It sits at the inlet's pressure, so it holds more gas the higher that is."""
    ref = _reference(cfg.pneumatics)
    relative_pressure = np.sqrt(net.inlet / ref.inlet)
    return (cfg.precolumn.holdup_min * _viscosity(temp_c, cfg.flow) * relative_pressure
            / total_flow(net, split, cfg.pneumatics))


def total_flow(net: Network, split: float, pn: Pneumatics) -> np.ndarray:
    """The inlet's total flow, relative to the reference state's (viscosity
    aside). The GC meters (1 + split) x the flow it computes for the column
    *configured* in ChemStation (60 m x 0.32 mm, its outlet at atmospheric
    pressure), not x Plot-Q's real flow, which ends in the needle valve."""
    ref = _reference(pn)
    return (net.inlet - P_ATM**2) / (ref.inlet - P_ATM**2) * (1 + split) / (1 + SPLIT_REF)


def column_share(net: Network, split: float, pn: Pneumatics) -> np.ndarray:
    """The share of what leaves Col1 that goes onto Plot-Q, the rest going to
    the split vent: Plot-Q's real flow over the inlet's total flow, relative
    to the reference state's. Both columns warm alike, the needle valve does
    not, so the share rises with the oven."""
    return column_flow(net, pn) / total_flow(net, split, pn)


def molsieve_holdup(temp_c: np.ndarray, net: Network, cfg: SimConfig) -> np.ndarray:
    """The molsieve's hold-up time (min): fed by Plot-Q during the window, by
    AUX 3 otherwise, into the join."""
    ref = _reference(cfg.pneumatics)
    feed = np.where(net.window, net.plot_q_out, net.aux)
    moving = feed > net.join  # not with AUX 3 closed: what is on the molsieve then stays where it is
    shape = np.where(moving, _shape(np.where(moving, feed, net.join + 1.0), net.join), np.inf)
    return cfg.molsieve.holdup_min * _viscosity(temp_c, cfg.flow) * shape / _shape(ref.aux, ref.join)


def column_temperature(setpoint: np.ndarray, dt: float, lag_min: float) -> np.ndarray:
    """The setpoint (°C, on a uniform time grid) through a first-order lag."""
    if lag_min <= 0:
        return setpoint
    a = 1.0 - np.exp(-dt / lag_min)
    out, _ = lfilter([a], [1.0, a - 1.0], setpoint, zi=[(1.0 - a) * setpoint[0]])
    return out


def _golay(k: np.ndarray, tm: np.ndarray, plates: Plates, film: float) -> np.ndarray:
    """1 / N at the conditions of elution (``film``: ``Compound.film``)."""
    f = (1 + 6 * k + 11 * k**2) / (1 + k) ** 2
    g = k / (1 + k) ** 2
    return plates.b_term * tm + (plates.c_gas * f + plates.c_film * film * g) / tm


def _crossing(t: np.ndarray, cum: np.ndarray, level: np.ndarray) -> np.ndarray:
    """For each row of ``cum`` (rising), the time it reaches ``level``; inf if never."""
    out = np.full(cum.shape[0], np.inf)
    for i in range(cum.shape[0]):
        j = np.searchsorted(cum[i], level[i])
        if 0 < j < t.size:
            frac = (level[i] - cum[i, j - 1]) / (cum[i, j] - cum[i, j - 1])
            out[i] = t[j - 1] + frac * (t[j] - t[j - 1])
    return out


def _front(z: float) -> tuple[float, float]:
    """For a unit normal band cut off at ``z`` (what lies beyond is vented): how
    far its highest point moves forward (only if the cut passes the centre),
    and its spread (1 if nothing is cut)."""
    if z > 8:
        return 0.0, 1.0
    z = max(z, -8.0)
    ratio = norm.pdf(z) / norm.cdf(z)
    return max(-z, 0.0), float(np.sqrt(max(1 - z * ratio - ratio**2, 1e-6)))


def _part(lo: float, hi: float) -> tuple[float, float, float]:
    """The part of a unit normal band between ``lo`` and ``hi``: its share,
    where its highest point is (the centre, or the nearer edge if the centre
    is outside), and its spread (Johnson, Kotz and Balakrishnan, the
    truncated normal)."""
    share = float(norm.cdf(hi) - norm.cdf(lo))
    if share < MIN_SHARE:
        return share, 0.0, 0.0
    d_lo, d_hi = norm.pdf(lo), norm.pdf(hi)
    x_lo = lo * d_lo if np.isfinite(lo) else 0.0
    x_hi = hi * d_hi if np.isfinite(hi) else 0.0
    mean = (d_lo - d_hi) / share
    var = 1 + (x_lo - x_hi) / share - mean**2
    return share, float(np.clip(0.0, lo, hi)), float(np.sqrt(max(var, 1e-6)))


def peaks(cond: Conditions, cfg: SimConfig, holdup_factor: float = 1.0) -> list[Peak]:
    """Every compound's peak for one method, ordered by apex; also those after the
    run's end (the caller drops them) and those the backflush vented entirely.
    A band that the window splits gives one peak per path it took.

    :param holdup_factor: run-to-run jitter of the carrier flow (1 = none).
    """
    names = list(cfg.compounds)
    comps = [cfg.compounds[n] for n in names]

    def coefficients(a, b):
        return (np.array([getattr(c, a) for c in comps])[:, None],
                np.array([getattr(c, b) for c in comps])[:, None])

    t = np.arange(0.0, cond.run_length + MARGIN, DT)
    temp = column_temperature(cond.oven.at(t), DT, cfg.oven.lag_min)
    net = network(cond.pressure.at(t), cond.aux.at(t), window_open(cond, t), cfg.pneumatics,
                  _resistance(temp, cfg.pneumatics))
    temp_k = temp + 273.15
    a, b = coefficients("lnk_a", "lnk_b")
    k = np.exp(a / temp_k + b)
    pre_a, pre_b = coefficients("pre_lnk_a", "pre_lnk_b")
    k_pre = np.exp(pre_a / temp_k + pre_b)
    ms_a, ms_b = coefficients("ms_lnk_a", "ms_lnk_b")
    k_ms = np.exp(np.minimum(ms_a / temp_k + ms_b, 30.0))  # what stays on it need not overflow
    tm = holdup(temp, net, cfg.flow, cfg.pneumatics) * holdup_factor
    tm_pre = precolumn_holdup(temp, net, cond.split_ratio, cfg) * holdup_factor
    tm_ms = molsieve_holdup(temp, net, cfg) * holdup_factor
    detector_flow = outlet_flow(net, cfg.pneumatics)

    # The share of a column a band covers by time t, integrated from 0; a band
    # entering at t_in leaves when it has covered one more column than at t_in.
    cum_pre = np.cumsum(DT / (tm_pre * (1 + k_pre)), axis=1)
    cum = np.cumsum(DT / (tm * (1 + k)), axis=1)
    cum_ms = np.cumsum(DT / (tm_ms * (1 + k_ms)), axis=1) if cond.window else None
    start = cfg.flow.delay_min  # the injection is at the run's start
    i0 = int(round(start / DT))
    t_pre = _crossing(t, cum_pre, cum_pre[:, i0] + 1.0)
    level = np.array([np.interp(tp, t, cum[i]) if np.isfinite(tp) else np.inf
                      for i, tp in enumerate(t_pre)]) + 1.0
    t_out = _crossing(t, cum, level)

    backflush = cond.inject_time
    sd_pre = (t_pre - start) / np.sqrt(cfg.precolumn.plates)
    with np.errstate(invalid="ignore"):
        transmitted = np.where(np.isfinite(t_pre), norm.cdf((backflush - t_pre) / sd_pre), 0.0)

    result = []
    on_column = column_share(net, cond.split_ratio, cfg.pneumatics)
    for i, (name, c) in enumerate(zip(names, comps)):
        common = dict(compound=name, left_precolumn=float(t_pre[i]), precolumn_sd=float(sd_pre[i]))
        if not np.isfinite(t_out[i]):
            result.append(Peak(**common, path="bypass", apex=float(t_out[i]), sigma=np.nan,
                               transmitted=float(transmitted[i]), precolumn_sigma=np.nan,
                               left_plot_q=float(t_out[i]), fid_area=0.0, tcd_area=0.0,
                               tailing=c.tailing, holdup_at_elution=np.nan, k_at_elution=np.nan))
            continue
        j = min(int(t_out[i] / DT), t.size - 1)
        j_in = min(int(t_pre[i] / DT), t.size - 1)
        tm_e, k_e = float(tm[j]), float(k[i, j])
        inv_n = _golay(k_e, tm_e, cfg.plates, c.film)
        # a band's spread in time scales with its time per column length
        speed = tm[j] * (1 + k[i, j]) / (tm[j_in] * (1 + k[i, j_in]))
        # Cut by the backflush, only the band's front reaches Plot-Q: the
        # top and spread of a normal band cut off at the switch.
        shift, spread = _front(float((backflush - t_pre[i]) / sd_pre[i]))
        carried = float(sd_pre[i] * spread * speed)
        apex = float(t_out[i] - sd_pre[i] * shift * speed)
        sigma = float(np.sqrt((tm_e * (1 + k_e)) ** 2 * inv_n + cfg.plates.injection_sd_min**2
                              + carried**2))

        # What leaves Plot-Q while the window is open goes onto the molsieve.
        if cond.window:
            lo, hi = ((edge - apex) / sigma for edge in cond.window)
            parts = [("bypass", -np.inf, lo), ("molsieve", lo, hi), ("bypass", hi, np.inf)]
        else:
            parts = [("bypass", -np.inf, np.inf)]
        for path, z_lo, z_hi in parts:
            share, mode, sd = _part(z_lo, z_hi)
            if share < MIN_SHARE:
                continue
            left_q = apex + mode * sigma
            if path == "bypass":
                out, width, tailing = left_q, sd * sigma, c.tailing
                tm_end, k_end = tm_e, k_e
            else:
                j_q = min(int(left_q / DT), t.size - 1)
                level = np.array([np.interp(left_q, t, cum_ms[i]) + 1.0])
                out = float(_crossing(t, cum_ms[i:i + 1], level)[0])
                if not np.isfinite(out):
                    continue  # stays on the molsieve
                j_ms = min(int(out / DT), t.size - 1)
                tm_end, k_end = float(tm_ms[j_ms]), float(k_ms[i, j_ms])
                passage = tm_end * (1 + k_end)
                widening = passage / (tm_ms[j_q] * (1 + k_ms[i, j_q]))
                width = float(np.sqrt((sd * sigma * widening) ** 2 + passage**2 / cfg.molsieve.plates))
                tailing = c.ms_tailing
            j_det = min(int(out / DT), t.size - 1)
            reached = float(transmitted[i]) * share
            amount = float(on_column[j_in]) * reached  # split as the band left Col1
            result.append(Peak(
                **common,
                path=path,
                apex=float(out),
                sigma=width,
                transmitted=reached,
                precolumn_sigma=carried,
                left_plot_q=float(left_q),
                fid_area=c.fid * c.percent * amount,
                tcd_area=c.tcd * c.percent * amount / float(detector_flow[j_det]),
                tailing=tailing,
                holdup_at_elution=tm_end,
                k_at_elution=k_end,
            ))
    return sorted(result, key=lambda pk: pk.apex)
