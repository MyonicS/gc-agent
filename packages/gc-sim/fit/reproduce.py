"""The whole fit, in order: from Bran's raw data to ``config/bran.yaml``.

    uv run python fit/reproduce.py

Needs the raw data, ``fit/data/gc-sim-fit-data.h5`` (``data/README.md``), and
nothing of the lab's. Checks it against ``data.sha256``, runs every step, and
says how far the simulator it made is from the one it replaced. ``git diff``
shows what changed in the values, the check and the figures.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from gc_sim.config import DEFAULT_CONFIG, SimConfig, load_config
from gc_sim.model import peaks
from paths import CHECKSUM, HERE, RAW

STEPS = [
    ("October's peaks, baselines and methods", "extract.py"),
    ("December's", "december.py"),
    ("the fit, from fixed start values", "fit_model.py"),
    ("the check against the held-out runs", "check.py"),
    ("the figures of docs/performance.md", "../docs/make_figures.py"),
]


def data_problem(raw: Path = RAW, checksum: Path = CHECKSUM) -> str | None:
    """Why the raw data can't be used: it is not there, or not the file the fit was made with."""
    if not raw.is_file():
        return f"no raw data at {raw}"
    if hashlib.sha256(raw.read_bytes()).hexdigest() != checksum.read_text().split()[0]:
        return f"{raw} is not the file the fit was made with: its checksum is not the one in {checksum.name}"
    return None


def compare(before: SimConfig, after: SimConfig) -> str:
    """How far the two simulators' peaks are apart, over every run of the fit.
    The peaks and not the parameters: some of those can trade with each other
    without moving a peak."""
    import fit_model as F

    apart = {"apexes (min)": [], "widths (%)": [], "FID areas (%)": [], "TCD areas (%)": []}
    for r in F.load_runs().values():
        old = {(p.compound, p.path): p for p in peaks(r["cond"], before) if np.isfinite(p.apex)}
        new = {(p.compound, p.path): p for p in peaks(r["cond"], after) if np.isfinite(p.apex)}
        for key in old.keys() & new.keys():
            a, b = old[key], new[key]
            if min(a.transmitted, b.transmitted) < 0.5:  # the backflush or the window cut it
                continue
            apart["apexes (min)"].append(abs(b.apex - a.apex))
            apart["widths (%)"].append(100 * abs(b.sigma / a.sigma - 1))
            for detector, was, now in (("FID", a.fid_area, b.fid_area), ("TCD", a.tcd_area, b.tcd_area)):
                if was:
                    apart[f"{detector} areas (%)"].append(100 * abs(now / was - 1))
    return "against the config it replaced, at most: " + ", ".join(f"{k} {max(v):.2g}" for k, v in apart.items())


def main() -> None:
    problem = data_problem()
    if problem:
        sys.exit(f"{problem}\nfit/data/README.md says where to get it.")
    before = load_config()
    for n, (what, script) in enumerate(STEPS, 1):
        print(f"\n[{n}/{len(STEPS)}] {what}: {script}", flush=True)
        start = time.monotonic()
        subprocess.run([sys.executable, str((HERE / script).resolve())], check=True)
        print(f"({time.monotonic() - start:.0f} s)", flush=True)
    print(f"\n{compare(before, load_config())}\nwrote {DEFAULT_CONFIG}")


if __name__ == "__main__":
    main()
