"""Peaks and baselines from Bran's traces, for the fit.

No assignment here: every peak above a prominence threshold, measured the
same way on every trace. ``extract.py`` says which peak is which compound.
"""

from __future__ import annotations

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks

DOWNSAMPLE = 10  # the baseline is fitted on every 10th point (300 per min)
# Bran's FID carries a 5 Hz ripple, 10 samples at 50 Hz; a 10-point running
# mean removes it exactly and broadens a peak by 0.06 s (sigma), which is
# small against Bran's narrowest peaks (about 0.7 s).
RIPPLE_SAMPLES = 10


def smooth(y: np.ndarray) -> np.ndarray:
    """The trace without the 5 Hz ripple."""
    return uniform_filter1d(y, RIPPLE_SAMPLES, mode="nearest")


def als_baseline(y: np.ndarray, lam: float = 1e6, p: float = 0.001, n_iter: int = 10) -> np.ndarray:
    """Asymmetric least squares baseline (Eilers and Boelens, 2005), on a
    down-sampled trace and interpolated back."""
    ys = y[::DOWNSAMPLE]
    n = ys.size
    d = sparse.diags([1.0, -2.0, 1.0], [0, -1, -2], shape=(n, n - 2))
    penalty = lam * d.dot(d.T)
    w = np.ones(n)
    z = ys
    for _ in range(n_iter):
        weights = sparse.spdiags(w, 0, n, n)
        z = spsolve((weights + penalty).tocsc(), w * ys)
        w = p * (ys > z) + (1 - p) * (ys < z)
    x = np.arange(y.size)
    return np.interp(x, x[::DOWNSAMPLE], z)


def noise_sd(y: np.ndarray) -> float:
    """White-noise level from point-to-point differences (robust to slow drift)."""
    d = np.diff(y)
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / np.sqrt(2))


def _crossing(t: np.ndarray, y: np.ndarray, i_from: int, step: int, level: float) -> float:
    """Time where ``y`` first falls below ``level`` walking from ``i_from`` in ``step``."""
    i = i_from
    while 0 < i < y.size - 1 and y[i] > level:
        i += step
    j = i - step
    if y[j] == y[i]:
        return float(t[i])
    return float(t[i] + (level - y[i]) * (t[j] - t[i]) / (y[j] - y[i]))


def find(t: np.ndarray, y: np.ndarray, baseline: np.ndarray, prominence: float) -> list[dict]:
    """Every peak above ``prominence``: apex, height, half widths at half
    height (front, back) and area between the valleys on either side.
    ``y`` is a smoothed trace."""
    s = y - baseline
    idx, props = find_peaks(s, prominence=prominence, width=3)
    # The lowest point between each pair of neighbouring peaks. scipy's bases
    # reach back to the nearest taller peak, past a smaller neighbour in
    # between; the area stops at the valley instead (a drop line), or the
    # larger of a pair (propane after propylene) takes in the smaller one.
    valleys = [a + int(np.argmin(s[a : b + 1])) for a, b in zip(idx[:-1], idx[1:])]
    peaks = []
    for k, i in enumerate(idx):
        left, right = int(props["left_bases"][k]), int(props["right_bases"][k])
        if k > 0:
            left = max(left, valleys[k - 1])
        if k < len(idx) - 1:
            right = min(right, valleys[k])
        # Parabolic apex between three points.
        a, b, c = s[i - 1], s[i], s[i + 1]
        denom = a - 2 * b + c
        shift = 0.5 * (a - c) / denom if denom != 0 else 0.0
        dt = t[1] - t[0]
        half = b / 2
        front = t[i] - _crossing(t, s, i, -1, half)
        back = _crossing(t, s, i, +1, half) - t[i]
        # Area between the valleys, but no further than 6 half widths each side.
        lo = max(left, i - int(6 * front / dt) - 1)
        hi = min(right, i + int(6 * back / dt) + 1)
        peaks.append(
            {
                "t": float(t[i] + shift * dt),
                "height": float(b),
                "area": float(np.trapezoid(s[lo : hi + 1], t[lo : hi + 1]) * 60.0),  # signal × s
                "w_front": float(front),
                "w_back": float(back),
                "prominence": float(props["prominences"][k]),
            }
        )
    return peaks


def ripple_and_noise(t: np.ndarray, y: np.ndarray, per_min: float = 300.0,
                     window: int = 300) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """In windows of ``window`` samples: the mean level, the amplitude of the
    5 Hz ripple, and the white noise left after a quadratic trend and the ripple."""
    levels, amplitudes, noises = [], [], []
    for i in range(0, y.size - window, window):
        tt, yy = t[i : i + window], y[i : i + window]
        x = (tt - tt.mean()) / (tt[-1] - tt[0])
        design = np.column_stack([np.ones_like(x), x, x**2, np.sin(2 * np.pi * per_min * tt),
                                  np.cos(2 * np.pi * per_min * tt)])
        coef, *_ = np.linalg.lstsq(design, yy, rcond=None)
        levels.append(yy.mean())
        amplitudes.append(np.hypot(coef[3], coef[4]))
        noises.append(np.std(yy - design @ coef))
    return np.array(levels), np.array(amplitudes), np.array(noises)
