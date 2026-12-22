"""The column flow the GC computes for a capillary column at a given pressure.

In split mode the GC sets an inlet's total flow to
``(split_ratio + 1) * column_flow + septum purge flow`` (septum purge only when
it is on). ``column_flow`` is what the GC computes from the *configured*
column, which need not be the real one. Every fixture's stored ``TotalFlow``
matches this exactly, so these are the flows the inlet is asked to deliver.

Pressure-controlled columns: Poiseuille flow of a compressible gas, outlet at
atmospheric pressure, reported at 25 degC and 1 atm like the GC's flows.
Reproduces the column flows the GC stored in the reference method within 2 %
(``test_column_flow_matches_the_gc``).
"""

from __future__ import annotations

import math

P_ATM_PA = 101_325.0
T_NTP_K = 298.15

# Carrier viscosity at 25 degC (Pa s) and its exponent in eta ~ T**x. Only
# gases checked against flows the GC computed are listed; any other carrier is
# refused by the total-flow check rather than estimated.
VISCOSITY = {"H2": (8.9e-6, 0.68)}


def column_flow(gas: str, length_m: float, diameter_m: float, pressure_bar: float, oven_c: float) -> float:
    """Column flow in mL/min (25 degC, 1 atm) at inlet ``pressure_bar`` (gauge)
    and oven temperature ``oven_c``.

    :raises KeyError: for a carrier gas without viscosity data.
    """
    eta_25, exponent = VISCOSITY[gas]
    t_k = oven_c + 273.15
    eta = eta_25 * (t_k / T_NTP_K) ** exponent
    p_in = pressure_bar * 1e5 + P_ATM_PA
    radius = diameter_m / 2
    # Volume flow at the outlet, at column temperature (m^3/s).
    q_outlet = math.pi * radius**4 * (p_in**2 - P_ATM_PA**2) / (16 * eta * length_m * P_ATM_PA)
    return q_outlet * (T_NTP_K / t_k) * 6e7
