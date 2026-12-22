"""From peaks to the two traces, ``FID1B`` and ``TCD2C``, as Bran records them.

A peak is an exponentially modified Gaussian placed so that its apex is at
the model's retention time. Each trace adds a baseline (an offset, column
bleed that rises with the oven, a rise with the flow through the detectors),
white noise, slow drift, a spike where V3 switches and, as on Bran's FID, a
5 Hz ripple on the peaks and the bleed. Every random draw comes from the
generator passed in.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy.stats import exponnorm, norm

from .config import Baseline, SimConfig
from .method import Conditions
from .model import Peak, column_temperature, network_at, outlet_flow, peaks

RIPPLE_PER_MIN = 300.0  # 5 Hz
DRIFT_PERIODS_MIN = (1.3, 2.9, 6.1)  # slow wander: a few long waves with random phases
CHANNELS = {"FID1B": "pA", "TCD2C": "25 µV"}


def _emg_shape_exact(tailing: float) -> tuple[float, float, float]:
    x = np.linspace(-6.0, 6.0 + 12.0 * tailing, 24001)
    y = norm.pdf(x) if tailing <= 0 else exponnorm.pdf(x, tailing)
    i = int(np.argmax(y))
    half = y[i] / 2
    front = x[i] - np.interp(half, y[: i + 1], x[: i + 1])
    back = np.interp(-half, -y[i:], x[i:]) - x[i]
    return float(x[i]), float(front), float(back)


_TAILINGS = np.linspace(0.0, 3.0, 301)
_SHAPES = np.array([_emg_shape_exact(float(k)) for k in _TAILINGS])


def emg_shape(tailing: float) -> tuple[float, float, float]:
    """For an exponentially modified Gaussian of unit sigma and tau = ``tailing``
    (0 to 3): the apex's offset from the Gaussian's centre, and the half widths
    at half height in front of and behind the apex."""
    return tuple(float(np.interp(tailing, _TAILINGS, _SHAPES[:, j])) for j in range(3))


def peak_signal(t: np.ndarray, pk: Peak, area: float, tailing: float) -> np.ndarray:
    """One peak on the time axis ``t`` (min); ``area`` in signal × s."""
    mode, _, _ = emg_shape(tailing)
    centre = pk.apex - mode * pk.sigma
    if tailing <= 0:
        shape = norm.pdf(t, loc=centre, scale=pk.sigma)
    else:
        shape = exponnorm.pdf(t, tailing, loc=centre, scale=pk.sigma)
    return area / 60.0 * shape


def baseline(temp_c: np.ndarray, relative_flow: np.ndarray, b: Baseline) -> np.ndarray:
    """Offset plus column bleed, which rises exponentially with the oven
    temperature, plus a rise with the flow through the detectors (relative to
    the reference state's)."""
    return (b.offset + b.bleed_at_200c * np.exp(b.bleed_per_c * (temp_c - 200.0))
            + b.per_flow * (relative_flow - 1.0))


def switch_spike(t: np.ndarray, at: float, b: Baseline) -> np.ndarray:
    """The detector's spike when V3 switches at ``at`` (min): a damped
    ringing (the TCD) or a single decay (the FID's overshoot)."""
    since = t - at
    after = since >= 0
    decay = np.exp(-np.where(after, since, 0.0) / b.switch_decay_min)
    ring = np.cos(2 * np.pi * since / b.switch_ring_min) if b.switch_ring_min > 0 else 1.0
    return np.where(after, b.switch_spike * decay * ring, 0.0)


@dataclass
class Simulated:
    """One simulated injection: the time axis, both traces, and the truth."""

    time: np.ndarray  # min
    signals: dict[str, np.ndarray]  # channel -> signal
    peaks: list[Peak]  # every peak that elutes within the run, as the model put it


def simulate(cond: Conditions, cfg: SimConfig, rng: np.random.Generator) -> Simulated:
    """Both traces of one injection of ``cond``."""
    fx = cfg.effects
    holdup_factor = 1 + rng.normal(0, cfg.jitter.holdup) if fx.jitter else 1.0
    amount_factor = 1 + rng.normal(0, cfg.jitter.amount) if fx.jitter else 1.0

    n = int(round(cond.run_length * cfg.sampling_rate_per_min))
    t = (np.arange(n) + 1) / cfg.sampling_rate_per_min
    temp = column_temperature(cond.oven.at(t), t[1] - t[0], cfg.oven.lag_min)
    flow = outlet_flow(network_at(cond, t, cfg), cfg.pneumatics)
    flow_on = outlet_flow(network_at(replace(cond, window=None), t, cfg), cfg.pneumatics)  # V3 left ON
    found = [pk for pk in peaks(cond, cfg, holdup_factor)
             if pk.apex <= cond.run_length and pk.transmitted > 1e-4]

    signals = {}
    for channel, b in (("FID1B", cfg.fid), ("TCD2C", cfg.tcd)):
        burnt = baseline(temp, 1.0, b) - b.offset  # the bleed, then the peaks on it
        under = baseline(temp, flow_on, b) - burnt + b.per_window_flow * (flow - flow_on)
        for pk in found:
            area = (pk.fid_area if channel == "FID1B" else pk.tcd_area) * amount_factor
            if area > 0:
                burnt = burnt + peak_signal(t, pk, area, pk.tailing if fx.tailing else 0.0)
        if fx.ripple and b.ripple > 0:
            phase = rng.uniform(0, 2 * np.pi)
            burnt = burnt * (1 + b.ripple * np.sin(2 * np.pi * RIPPLE_PER_MIN * t + phase))
        y = under + burnt + (rng.normal(0, b.offset_jitter) if fx.jitter else 0.0)
        if fx.switches and cond.window:
            for at in cond.window:
                y = y + switch_spike(t, at, b)
        if fx.drift and b.drift > 0:
            for period in DRIFT_PERIODS_MIN:
                y = y + b.drift / np.sqrt(len(DRIFT_PERIODS_MIN) / 2) * np.sin(
                    2 * np.pi * t / period + rng.uniform(0, 2 * np.pi))
        if fx.noise:
            y = y + rng.normal(0, b.noise, size=n)
        signals[channel] = y
    return Simulated(time=t, signals=signals, peaks=found)
