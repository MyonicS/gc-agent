"""The simulator's settings: one YAML file (``config/bran.yaml``).

Fitted values come from ``fit/fit_model.py``; what is set by hand says so in
the file. Every random effect can be switched off.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

import yaml

DEFAULT_CONFIG = Path(__file__).resolve().parent / "config" / "bran.yaml"   # package data


@dataclass
class Compound:
    """One compound of the sample, on Plot-Q (and on the pre-column)."""

    percent: float  # in the sample, vol-%
    lnk_a: float  # ln k = lnk_a / T + lnk_b, T in K (Plot-Q)
    lnk_b: float
    fid: float = 0.0  # area (pA·s) per vol-% in the reference state, all of it transmitted
    tcd: float = 0.0  # the same on the TCD (25 µV·s)
    tailing: float = 0.0  # tau / sigma of the exponentially modified Gaussian
    # How slowly it moves in and out of Plot-Q's porous layer, against the
    # hydrocarbons: scales the plate height's film term (``Plates.c_film``)
    film: float = 1.0
    # ln k on the pre-column Col1, whose phase is not known; the default is
    # unretained (what the backflush never cut in Bran's runs)
    pre_lnk_a: float = 0.0
    pre_lnk_b: float = -12.0
    # ln k on the molsieve; the default stays on it for the whole run, as CO2
    # and the C2+ do on a 5A sieve (only what the window lets on matters)
    ms_lnk_a: float = 0.0
    ms_lnk_b: float = 12.0
    ms_tailing: float = 0.0  # tau / sigma, of the peak off the molsieve


@dataclass
class Flow:
    """Plot-Q's hold-up time: compressible flow of the carrier (H2) through the column."""

    holdup_min: float  # at 100 °C, inlet 2 bar, AUX 3 0.8 bar (gauge), V3 ON
    viscosity_exponent: float  # carrier viscosity ∝ T^this
    delay_min: float  # from the injection to the start of the pre-column (lines)


@dataclass
class Pneumatics:
    """Where Plot-Q's outflow and AUX 3 meet: conductances relative to Plot-Q's.

    Plot-Q runs from the inlet to V3. With V3 ON, Plot-Q's outflow takes the
    needle valve and AUX 3 the molsieve; during the window (V3 OFF) Plot-Q's
    outflow takes the molsieve and AUX 3 the bypass line. Both paths join
    before the TCD, and the outlet (TCD, FID) runs from there to the air.
    Each carries a flow proportional to its conductance times the difference
    of the squared pressures at its ends (compressible laminar flow)."""

    needle: float
    molsieve: float
    bypass_line: float
    outlet: float
    # The two columns, in the oven, conduct less as it heats: ∝ (T_ref / T)^this.
    # 1.69 for laminar flow of H2 (model.md §2.2). The other elements are
    # outside the oven.
    temperature_exponent: float = 0.0
    # The H2 the TCD adds at the join (5 mL/min in Bran's method), in the
    # network's unit of flow: Plot-Q's conductance at 100 °C times 1 bar². It
    # dilutes every TCD peak and raises the pressure both paths work against.
    makeup: float = 0.0


@dataclass
class Molsieve:
    """The CP-Molsieve 5A column behind V3."""

    holdup_min: float  # at 100 °C, swept by AUX 3 at 0.8 bar, inlet 1 at 2 bar, V3 ON
    plates: float  # its plate number


@dataclass
class Oven:
    """The columns follow the oven's setpoint with a first-order lag."""

    lag_min: float  # time constant


@dataclass
class Precolumn:
    """Col1: fed by the inlet's total flow (column flow × (1 + split)) while V1
    is in INJECT; what has not left it when V1 returns to LOAD is vented."""

    holdup_min: float  # at 100 °C, 2 bar, split ratio 4
    plates: float  # its plate number, for the width of a band leaving it


@dataclass
class Plates:
    """Peak width: 1/N = b·t_M + (c_gas·f(k) + c_film·g(k)) / t_M (Golay, t_M in min),
    plus the injection band."""

    b_term: float
    c_gas: float
    c_film: float
    injection_sd_min: float


@dataclass
class Baseline:
    """A detector's baseline: an offset, column bleed that rises with the oven, a
    rise with the carrier flow, noise."""

    offset: float
    bleed_at_200c: float  # bleed above the offset at 200 °C
    bleed_per_c: float  # ln of the bleed per °C
    noise: float  # white noise, standard deviation
    ripple: float = 0.0  # 5 Hz ripple, a fraction of the peaks and the bleed, not of the offset or the flow's rise
    drift: float = 0.0  # slow wander, standard deviation
    offset_jitter: float = 0.0  # run-to-run change of the offset, standard deviation
    # The rise with the flow through the detectors (1 in the reference state):
    # the FID's flame burns the carrier's H2, so a pressure ramp lifts its
    # baseline, and so does AUX 3 through the open bypass line.
    per_flow: float = 0.0
    # The step when the window opens: the change of flow through the
    # detectors (AUX 3 takes the bypass line instead of the molsieve) times
    # this. Empirical: on Bran's FID the window's step is about 2.6 times
    # what per_flow gives for the same change of flow; why is not known.
    per_window_flow: float = 0.0
    # The spike when V3 switches: its first swing, the period of its ringing
    # (0: none, a single decay) and how fast it dies away (min)
    switch_spike: float = 0.0
    switch_ring_min: float = 0.0
    switch_decay_min: float = 0.01


@dataclass
class Jitter:
    """Run-to-run variation, standard deviations (relative)."""

    holdup: float  # the carrier flow
    amount: float  # what the loop injects


@dataclass
class Cycle:
    """From one injection to the next, beyond the run: the oven cooling back to
    the method's start and the GC getting ready. Moves the simulator's clock."""

    base_min: float
    per_c_min: float  # per °C the oven cools


@dataclass
class Effects:
    """Each effect on or off; all off gives the model's exact chromatogram."""

    noise: bool = True
    drift: bool = True
    ripple: bool = True
    tailing: bool = True
    jitter: bool = True
    switches: bool = True  # the detectors' spikes when V3 switches


@dataclass
class SimConfig:
    compounds: dict[str, Compound]
    oven: Oven
    flow: Flow
    pneumatics: Pneumatics
    molsieve: Molsieve
    precolumn: Precolumn
    plates: Plates
    fid: Baseline
    tcd: Baseline
    jitter: Jitter
    cycle: Cycle
    effects: Effects = field(default_factory=Effects)
    seed: int = 0
    sampling_rate_per_min: float = 3000.0  # Bran samples both detectors at 50 Hz
    # The one inlet 1 split ratio the simulated GC runs (ADR-0015): the one Bran's
    # window table is signed for. setups/sim-gc/limits.json allows no other.
    split_ratio: float = 4.0


def _build(cls, data: dict):
    names = {f.name for f in fields(cls)}
    unknown = set(data) - names
    if unknown:
        raise ValueError(f"{cls.__name__}: unknown keys {sorted(unknown)}")
    return cls(**data)


def load_config(path: str | Path = DEFAULT_CONFIG) -> SimConfig:
    """Read a config file; an unknown key is refused, so a typo is not ignored."""
    data = yaml.safe_load(Path(path).read_text())
    sections = {"oven": Oven, "flow": Flow, "pneumatics": Pneumatics, "molsieve": Molsieve,
                "precolumn": Precolumn, "plates": Plates, "fid": Baseline,
                "tcd": Baseline, "jitter": Jitter, "cycle": Cycle, "effects": Effects}
    built = {key: _build(cls, data.pop(key, {}) if key == "effects" else data.pop(key))
             for key, cls in sections.items()}
    compounds = {name: _build(Compound, c) for name, c in data.pop("compounds").items()}
    return _build(SimConfig, {**data, **built, "compounds": compounds})


def config_dict(cfg: SimConfig) -> dict:
    return asdict(cfg)
