# The GC simulator: model and parameter estimation

This document describes how `gc-sim` computes a chromatogram from a GC method
and how its parameters were estimated from measured runs. It is written as
a methods section. How well the result matches the instrument is in
[`performance.md`](performance.md). The code is in `src/gc_sim/`
(`model.py`: retention, widths, areas; `traces.py`: the signals) and the fit
is in `fit/`.

## 1. Instrument and scope

The simulator reproduces one channel of an Agilent 7890-type on-line GC
("Bran"), with H₂ carrier. A 10-port gas-sampling valve (V1, 0.25 mL loop)
injects the sample through a pre-column (Col1) into a split/splitless
volatiles interface, then onto an HP-PLOT Q column (30 m × 0.32 mm × 20 µm).
The Plot-Q effluent passes a thermal-conductivity detector (TCD) and then a
flame-ionisation detector (FID). When V1 returns to LOAD at `inject_time`,
Col1 is flushed backwards to vent (backflush). Whatever has not left Col1
by then never reaches Plot-Q.

A molecular-sieve column (CP-Molsieve 5Å, 10 m × 0.53 mm × 50 µm) can be
switched in behind Plot-Q with a 6-port valve, V3. With V3 ON (bypass
mode), Plot-Q's effluent passes a needle valve and a bypass line to the
TCD, while AUX 3 sweeps the molsieve to the TCD. During the **window**
(V3 OFF), Plot-Q's effluent goes through the molsieve, and AUX 3 takes the
bypass line instead. Both paths join before the TCD. So whatever leaves
Plot-Q during the window reaches the detectors through the molsieve, the
rest directly. The simulator models one window per run, starting with V3
ON, as the GC server's window rule allows on Bran.

The sample is the calibration bottle used for the fit (vol-%): CH₄ 0.10,
C₂H₄ 0.05, C₂H₆ 0.10, C₃H₆ 0.05, C₃H₈ 0.10, 1-C₄H₈ 0.05, n-C₄H₁₀ 0.10, Ar
5, N₂ 5, CO 20, CO₂ 5, H₂ 60, and He as the rest (4.45). H₂ is also the
carrier, so it gives no peak.

He does give one, small, on the TCD. Its thermal conductivity is about
16 % below H₂'s, against about 85 % for N₂, Ar and CO. So a He peak points
the same way as theirs, at roughly a fifth of their response per vol-%.
On Bran it elutes first, where an unretained compound should. The model
uses it to measure the hold-up time (§8.3).

Every method parameter the simulator uses is read from the method's
parameter read-back, the same one the GC server returns and stores with
every measured trace. These are the oven program, the inlet-1 pressure
program, the split ratio, the AUX 3 pressure program, the valve times
`load_time` and `inject_time`, and V3's events. The GC runs at split ratio 4
only and refuses a method with another (ADR-0015). Read-backs from before the
server listed AUX pressures (Bran's round 2) ran on the templates' AUX 3,
0.8 bar.

## 2. Retention

### 2.1 Column temperature

The columns follow the oven setpoint $T_\mathrm{set}(t)$ with a first-order
lag,

$$
\tau \frac{dT_c}{dt} = T_\mathrm{set}(t) - T_c(t), \qquad T_c(0) = T_\mathrm{set}(0),
$$

with a single time constant $\tau$ for both columns. All temperature-dependent
quantities below use $T_c$ (in K where it appears in a ratio or an
exponent).

### 2.2 The carrier's pressures

The carrier flows through a small network: Plot-Q from the inlet to V3;
behind it the needle valve (V3 ON) or the molsieve (window); AUX 3 through
the molsieve (V3 ON) or the bypass line (window); both into one junction
before the detectors, and from there through the detectors to the air.
For compressible laminar (Poiseuille) flow, the molar flow through each
element is its conductance times the difference of the squared absolute
pressures at its ends,

$$
F = g\,\frac{p_\mathrm{up}^2 - p_\mathrm{down}^2}{\eta(T)},
$$

with $g \propto d^4/L$ for a tube and the molar flow also falling as $1/T$. With $x = p^2$, the network is linear in
the squared pressures. Plot-Q's conductance is set to 1 and the others are
relative to it: the needle valve $g_n$, the molsieve $g_m$, the bypass line
$g_b$ and the outlet $g_o$. In bypass mode the element behind Plot-Q is
the needle valve, $g_a = g_n$, and AUX 3's path is the molsieve, $g_x =
g_m$; during the window $g_a = g_m$ and $g_x = g_b$. Plot-Q and the element
behind it carry the same flow, so together they act as one conductance
$s = g_a / (1 + g_a)$, and the junction's pressure follows from the
balance of the flows into it and out of it:

$$
x_J = \frac{s\,x_\mathrm{in} + g_x\,x_\mathrm{aux} + g_o\,x_\mathrm{atm} + m}{s + g_x + g_o},
\qquad
x_Q = \frac{x_\mathrm{in} + g_a\,x_J}{1 + g_a},
$$

with $x_\mathrm{in}$ the inlet's, $x_\mathrm{aux}$ AUX 3's, $x_Q$ Plot-Q's
outlet and $x_\mathrm{atm}$ atmospheric pressure squared (gauge pressures
plus 1.01325 bar). $m$ is the H₂ the TCD adds as makeup gas, 5 mL/min in
Bran's methods. In general form, with Plot-Q's own conductance $g_q$,
$s = g_q g_a/(g_q + g_a)$ and $x_Q = (g_q x_\mathrm{in} + g_a x_J)/(g_q +
g_a)$. Only the two columns are in the oven: their conductances, $g_q$ and
$g_m$, fall as the oven heats, $g \propto (T_\mathrm{ref}/T_c)^{\omega_g}$,
while the needle valve, the bypass line and the detectors' lines keep
theirs. $\omega_g = 1.69$ is the textbook value: 1 for the gas's density and
0.69 for the viscosity of H₂. So the swap at the window, the
molsieve for the needle valve, slows Plot-Q more at a hot start than at a
cold one.

This is what couples the two paths. More AUX 3 raises the junction's
pressure, so Plot-Q's outlet pressure, so everything still on Plot-Q moves
more slowly. Opening the window puts the molsieve behind Plot-Q in place of
the needle valve; if it conducts less, Plot-Q slows for as long as the
window is open. And the flow through the detectors, $g_o(x_J - x_\mathrm{atm})$,
changes with both (§4, §5).

**AUX 3 gives gas, it never takes any.** A pressure regulator cannot let gas
back in. Where the equations would give $x_\mathrm{aux} < x_J$ (AUX 3 set
low, inlet 1 high), AUX 3 is closed: the junction is solved without it, and
nothing moves on the molsieve while it is not fed by Plot-Q.

### 2.3 Hold-up times

For compressible laminar flow through an open tube, the hold-up time is

$$
t_M = \frac{32\,\eta(T)\,L^2}{3\,d_c^2}\;\frac{p_i^3 - p_o^3}{(p_i^2 - p_o^2)^2},
$$

with $L$ the column's length, $d_c$ its inner diameter, and $p_i$, $p_o$ its
inlet and outlet pressures. $L$ and $d_c$ do not change, so the model uses
this relative to a reference state ($T_\mathrm{ref} = 100$ °C, inlet 1 at
2 bar and AUX 3 at 0.8 bar gauge, V3 ON), and the constant factor goes into
a fitted reference hold-up time. With $h(x_i, x_o) = (p_i^3 - p_o^3)/(x_i -
x_o)^2$ and the viscosity written as $\eta \propto T^\omega$:

- **Plot-Q**, from the inlet to its outlet:
  $$
  t_M(t) = t_{M,\mathrm{ref}} \left(\frac{T_c(t)}{T_\mathrm{ref}}\right)^{\omega}
  \frac{h\big(x_\mathrm{in}(t), x_Q(t)\big)}{h(x_\mathrm{in}, x_Q)_\mathrm{ref}} .
  $$
- **The molsieve**, from its feed to the junction: fed by Plot-Q during the
  window, by AUX 3 otherwise,
  $$
  t_{M,m}(t) = t_{M,m,\mathrm{ref}} \left(\frac{T_c(t)}{T_\mathrm{ref}}\right)^{\omega}
  \frac{h\big(x_\mathrm{feed}(t), x_J(t)\big)}{h(x_\mathrm{aux}, x_J)_\mathrm{ref}} .
  $$
- **The pre-column Col1** sits before the split, so it carries the inlet's
  total flow, $(1 + s)$ times the column flow, where $s$ is the split ratio.
  The GC meters that flow for the column *configured* in ChemStation (60 m ×
  0.32 mm, ending at atmospheric pressure), not for Plot-Q's real flow, which
  ends in the needle valve. Col1 is short, so the pressure along it is about
  the inlet's, and its hold-up time is the gas it holds, proportional to that
  pressure, over that flow. Relative to the reference state
  ($s_\mathrm{ref} = 4$):
  $$
  t_{M,1}(t) = t_{M,1,\mathrm{ref}} \left(\frac{T_c}{T_\mathrm{ref}}\right)^{\omega}
  \frac{p_\mathrm{in}(t)}{p_\mathrm{in,ref}}
  \left[\frac{x_\mathrm{in}(t) - x_\mathrm{atm}}{x_\mathrm{in,ref} - x_\mathrm{atm}}\cdot\frac{1 + s}{1 + s_\mathrm{ref}}\right]^{-1}.
  $$

The quasi-stationary form, with each $t_M$ evaluated at the pressures and
temperature of the moment, is used throughout: during programs, and across
V3's switches.

### 2.4 Retention factors

On each column, the retention factor of compound $i$ follows a van 't Hoff
form:

$$
\ln k_i(T) = \frac{A_i}{T} + B_i \quad \text{(Plot-Q)}, \qquad
\ln k_{1,i}(T) = \frac{A_{1,i}}{T} + B_{1,i} \quad \text{(Col1)}.
$$

Every compound but He is retained on both columns. He is taken as
unretained. Ar is given N₂'s coefficients, because the two co-elute on
Plot-Q.

The coefficients are not free. Compounds leave a porous polymer, which
Plot-Q is and Col1 behaves like, in a fixed order: N₂, CO, CH₄, CO₂, C₂H₄,
C₂H₆, C₃H₆, C₃H₈, 1-C₄H₈, n-C₄H₁₀. Each is written as the one before plus a
rung,

$$
A_i = A_{i-1} + \Delta A_i, \qquad
\ln k_i(200\,{}^{\circ}\mathrm{C}) = \ln k_{i-1}(200\,{}^{\circ}\mathrm{C}) + \Delta_i,
\qquad \Delta A_i,\ \Delta_i \ge 0 ,
$$

so the order holds at every temperature up to 200 °C, the oven's limit. The
$\Delta A_i$ are also bounded to what such columns show (§8.3), because a
heat of adsorption outside it cannot be right however well it fits.

### 2.5 Migration through programmed conditions

A band moves through a fraction $dt / \big(t_M (1 + k)\big)$ of a column per
time step and leaves when the fractions add up to one column. The injection
is at $t_0 = \delta$, at the start of the run. The band leaves Col1 at
$t_{1,i}$ and reaches the detector at $t_{R,i}$:

$$
\int_{t_0}^{t_{1,i}} \frac{dt}{t_{M,1}(t)\,\big(1 + k_{1,i}(t)\big)} = 1,
\qquad
\int_{t_{1,i}}^{t_{R,i}} \frac{dt}{t_M(t)\,\big(1 + k_i(t)\big)} = 1.
$$

The integrals are evaluated on a grid of 0.001 min, with linear
interpolation at the crossing. They run 5 min past the end of the run, so
that a compound eluting just after the end is recognised as eluting after
it. Both detectors see the same apex time: the transfer between TCD and FID
is below the model's resolution.

### 2.6 Backflush

When V1 returns to LOAD at $t_\mathrm{bf}$ (`inject_time`, measured from
the injection), the part of band $i$ still in Col1 is vented. The band's
spread in time as it leaves Col1 is taken from Col1's plate number
$N_1$:

$$
\sigma_{1,i} = \frac{t_{1,i} - t_0}{\sqrt{N_1}},
$$

and the share that reaches Plot-Q is

$$
\phi_i = \Phi\!\left(\frac{t_\mathrm{bf} - t_{1,i}}{\sigma_{1,i}}\right),
$$

with $\Phi$ the standard normal cumulative distribution.

A band that straddles the switch is cut partially. Only its front goes on
to Plot-Q, so the peak is smaller, narrower and, if the cut passes its
centre, earlier. With $z_i = (t_\mathrm{bf} - t_{1,i})/\sigma_{1,i}$, the
part that goes on is a normal band cut off at $z_i$. Its spread is

$$
\sigma_{1,i}^\mathrm{cut} = \sigma_{1,i}\sqrt{1 - z_i r_i - r_i^2},
\qquad r_i = \frac{\varphi(z_i)}{\Phi(z_i)},
$$

and its highest point moves forward by $\sigma_{1,i} \max(-z_i, 0)$. Here
$\varphi$ is the standard normal density. Both are carried to the detector
as in §3.2. For a band that passes in full, $z_i$ is large and nothing
changes.

### 2.7 The window

A band leaves Plot-Q as a normal band with its apex at $t_{Q,i}$ and the
spread $\sigma_i$ it has there (§3.2). The part that leaves while V3 is OFF,
between $t_\mathrm{open}$ and $t_\mathrm{close}$, goes onto the molsieve;
the parts before and after go to the detectors directly. With
$z_\mathrm{open} = (t_\mathrm{open} - t_{Q,i})/\sigma_i$ and likewise
$z_\mathrm{close}$, each part is a normal band cut to an interval
$[a, b]$: $[-\infty, z_\mathrm{open}]$, $[z_\mathrm{open}, z_\mathrm{close}]$
and $[z_\mathrm{close}, \infty]$. Its share, highest point and spread are
those of the doubly truncated normal distribution:

$$
\phi = \Phi(b) - \Phi(a), \qquad
m = \min\big(\max(0, a), b\big), \qquad
\frac{\sigma^\mathrm{cut}}{\sigma_i} = \sqrt{1 + \frac{a\,\varphi(a) - b\,\varphi(b)}{\phi}
- \left(\frac{\varphi(a) - \varphi(b)}{\phi}\right)^2} .
$$

A part's highest point leaves Plot-Q at $t_{Q,i} + m\,\sigma_i$. A part
smaller than $10^{-4}$ is dropped. A band that straddles an edge of the
window therefore gives two peaks, one on each path, and their shares add up
to the band.

### 2.8 The molsieve

A part that goes onto the molsieve enters it when it leaves Plot-Q,
$t_{\mathrm{in}}$, and migrates as in §2.5:

$$
\int_{t_\mathrm{in}}^{t_{R}} \frac{dt}{t_{M,m}(t)\,\big(1 + k_{m,i}(t)\big)} = 1,
\qquad \ln k_{m,i}(T) = \frac{A_{m,i}}{T} + B_{m,i} .
$$

The window's state enters through $t_{M,m}$: until $t_\mathrm{close}$ Plot-Q
feeds the molsieve, after it AUX 3 does (§2.3). One oven program runs
through all columns, so a ramp that starts while CO is still on the
molsieve moves it too. He is taken as unretained on the molsieve; Ar, N₂,
CH₄ and CO are fitted (§8.3). Everything else stays on it for the whole
run, as CO₂ and the C₂+ do on a 5Å sieve. Their retention is taken as
$\ln k_m = 12$, so a method that lets them onto the molsieve loses them.

## 3. Peak width and shape

### 3.1 Plate height on Plot-Q

The plate number at elution follows the Golay equation for an open
tube. With the carrier velocity $\bar u \propto 1/t_M$ and the constant
column length absorbed into the coefficients:

$$
\frac{1}{N_i} = b\,t_M + \frac{c_g\,F(k) + c_f\,G(k)}{t_M},
\qquad
F(k) = \frac{1 + 6k + 11k^2}{(1 + k)^2},
\qquad
G(k) = \frac{k}{(1 + k)^2},
$$

evaluated at $t_M$ and $k = k_i$ at $t_{R,i}$. Here $b$ is the
longitudinal-diffusion term, $c_g$ the mass-transfer term in the gas phase
and $c_f$ the term in the stationary phase. For Ar, N₂, CO, CH₄ and CO₂,
$c_f$ is multiplied by one fitted factor below 1: small molecules move in and
out of the porous layer faster than the C₂–C₄ do.

### 3.2 Width at the detector

Three contributions add in variance:

$$
\sigma_i^2 = \Big[t_M(t_R)\big(1 + k_i(t_R)\big)\Big]^2 \frac{1}{N_i}
+ \sigma_\mathrm{inj}^2
+ \left(\sigma_{1,i}^\mathrm{cut}\,
\frac{t_M(t_R)\big(1 + k_i(t_R)\big)}{t_M(t_1)\big(1 + k_i(t_1)\big)}\right)^2 .
$$

The first term is the band's width from Plot-Q, under the conditions at
elution. The second is the injection band. The third is the width the
band already has when it leaves Col1, scaled by how much faster the band
moves on Plot-Q at elution than at entry. A band that speeds up as the
oven heats is compressed in time. The apex moves by the same factor when
the backflush cuts the band (§2.6).

Off the molsieve, two contributions add: the spread the part brings from
Plot-Q, $\sigma^\mathrm{cut}$ (§2.7), scaled in the same way by its speed on
the molsieve at the end against at entry, and the molsieve's own plate
number $N_m$, taken as constant:

$$
\sigma_{m,i}^2 = \left(\sigma^\mathrm{cut}\,
\frac{t_{M,m}(t_R)\big(1 + k_{m,i}(t_R)\big)}{t_{M,m}(t_\mathrm{in})\big(1 + k_{m,i}(t_\mathrm{in})\big)}\right)^2
+ \frac{\Big[t_{M,m}(t_R)\big(1 + k_{m,i}(t_R)\big)\Big]^2}{N_m} .
$$

A part that goes straight to the detectors keeps $\sigma^\mathrm{cut}$ and
its highest point from §2.7.

### 3.3 Peak shape

Each peak is an exponentially modified Gaussian (EMG). Its Gaussian width is
$\sigma_i$ and its exponential time constant is $\lambda_i \sigma_i$, where
$\lambda_i$ is a tailing factor fitted per compound, and per column it
leaves last (Plot-Q or the molsieve). The EMG is shifted so
that its mode, not its Gaussian centre, falls at $t_{R,i}$:

$$
y_i(t) = \frac{\mathcal{A}_i}{60}\;
\mathrm{EMG}\big(t;\ \mu_i,\ \sigma_i,\ \lambda_i\sigma_i\big),
\qquad
\mu_i = t_{R,i} - m(\lambda_i)\,\sigma_i ,
$$

where $m(\lambda)$ is the mode offset of a unit-width EMG and $\mathcal{A}_i$ is the
area in signal·s (time in min). The mode offset, and the half widths at
half height of the unit EMG, are tabulated for $0 \le \lambda \le 3$ and
interpolated. Interpolating keeps the fit's numerical derivatives smooth.

## 4. Peak areas

The area on detector $d \in \{\mathrm{FID}, \mathrm{TCD}\}$ is

$$
\mathcal{A}_{i,d} = R_{i,d}\; x_i\; f(t_1)\; \phi_i\; (1 + \varepsilon_a)\; c_d,
\qquad c_\mathrm{FID} = 1, \quad c_\mathrm{TCD} = \frac{1}{q_o(t_R)},
$$

The terms are:

- $R_{i,d}$ is the response per vol-% in the reference state.
- $x_i$ is the sample's vol-%.
- $f$ is the share of what leaves Col1 that goes onto Plot-Q, the rest
  leaving through the split vent: Plot-Q's real flow over the total flow the
  inlet meters (§2.3), relative to the reference state's,
  $$
  f = \frac{(x_\mathrm{in} - x_Q)\,/\,(x_\mathrm{in} - x_\mathrm{atm})}
  {\big[(x_\mathrm{in} - x_Q)\,/\,(x_\mathrm{in} - x_\mathrm{atm})\big]_\mathrm{ref}}\cdot\frac{1 + s_\mathrm{ref}}{1 + s},
  $$
  when the band leaves Col1. Were the metered column the real one, it would
  be the textbook $1/(1 + s)$. It is not: Plot-Q conducts less as it heats
  and the needle valve does not, so the share rises with the oven, by 9 %
  from 35 to 65 °C (Bran: 10 %).
- $\phi_i$ is the share that passed the backflush, times the share of the
  band on this path (§2.7).
- $\varepsilon_a$ is the run-to-run variation of the injected amount
  (§6).
- $q_o(t)$ is the flow through the detectors, the TCD's makeup gas
  included, relative to the reference state's:
  $q_o = (x_J - x_\mathrm{atm}) / (x_J - x_\mathrm{atm})_\mathrm{ref}$
  (§2.2). The TCD measures a concentration, so the same amount gives a
  smaller area in more carrier: 27 % smaller at AUX 3 1.3 bar than at 0.5
  (Bran: 28 %). The FID measures a mass flow, so its area does not depend
  on it.

The FID responds to the hydrocarbons only. The TCD responds to all
compounds.

## 5. Baseline and noise

On each detector, the signal is assembled from the peaks and five
baseline terms:

$$
S(t) = b_0 + \delta b
+ \rho\,\big(q_o(t) - 1\big)
+ \Big[\beta\, e^{\gamma (T_c(t) - 200\,{}^{\circ}\mathrm{C})} + \sum_i y_i(t)\Big]
\big(1 + a \sin(2\pi f_r t + \psi_r)\big)
+ V(t) + D(t) + e(t),
$$

with $q_o(t)$ the flow through the detectors relative to the reference
state's (§4).

The terms are:

- **Offset.** $b_0$ is the detector's offset. $\delta b \sim
  \mathcal N(0, \sigma_b^2)$ is drawn per run.
- **Column bleed.** It rises exponentially with the column temperature
  (amplitude $\beta$ at 200 °C, rate $\gamma$).
- **Carrier flow.** The baseline shifts by $\rho$ per unit of flow through
  the detectors. On the FID, the flame burns the H₂ carrier, so a pressure
  ramp lifts the baseline by 10–20 pA, and so does the window: AUX 3 then
  reaches the detectors through the open bypass line instead of the
  molsieve. On the TCD, $\rho$ is near zero.
- **V3's switches.** At each switch, $t_s$, the detectors spike:
  $$
  V(t) = v\, e^{-(t - t_s)/\tau_v} \cos\!\big(2\pi (t - t_s)/P_v\big), \qquad t \ge t_s .
  $$
  On the TCD it rings ($P_v$ about 0.004 min); on the FID it is a single
  overshoot ($P_v = \infty$). Set from the molsieve campaign's switches
  (§8.6), not fitted.
- **Ripple.** Bran's FID carries a 5 Hz ripple ($f_r = 300$ min⁻¹),
  proportional to the peaks and the bleed, what burns carbon; it does not
  grow with the offset or the carrier's share. Its relative amplitude is
  $a$ and its phase $\psi_r$ is random. The TCD has no ripple
  ($a = 0$).
- **Drift.** Slow drift is a sum of three sinusoids with fixed periods
  $\theta_j$ (1.3, 2.9 and 6.1 min) and random phases $\psi_j$, scaled so
  that its rms is $D_\mathrm{rms}$:
  $$
  D(t) = \frac{D_\mathrm{rms}}{\sqrt{3/2}} \sum_{j=1}^{3} \sin\!\left(\frac{2\pi t}{\theta_j} + \psi_j\right).
  $$
- **White noise.** $e(t) \sim \mathcal N(0, \sigma_e^2)$, independent
  per sample.

The traces are sampled at 50 Hz (3000 points per min), as Bran records
them. They are written as ChromStream HDF5 with channels `FID1B` (pA) and
`TCD2C` (25 µV).

## 6. Run-to-run variation and reproducibility

Each run draws the following:

- a hold-up factor that multiplies $t_M$ and $t_{M,1}$:
  $(1 + \varepsilon_h)$ with $\varepsilon_h \sim \mathcal N(0, \sigma_h^2)$;
- an amount factor $(1 + \varepsilon_a)$ with $\varepsilon_a \sim
  \mathcal N(0, \sigma_a^2)$;
- the per-run offset, ripple phase, drift phases and white noise.

All draws come from one generator, seeded with the pair (seed, run number).
A fresh server with the same seed therefore produces the same sequence of
chromatograms. Each random effect (noise, drift, ripple, tailing, jitter)
can be switched off on its own, which gives noise-free chromatograms for
reference.

## 7. Instrument time

A simulated run returns at once. To give a campaign a realistic duration,
the simulator keeps its own clock and stamps each injection with it. The
run, and its data, last as long as the oven program, $t_\mathrm{run} =
t_\mathrm{oven}$, even when the valve cycle ($t_\mathrm{load} +
t_\mathrm{bf}$) is longer (README, "What the data showed"). The GC is ready
again once the oven has cooled from its last setpoint $T_\mathrm{end}$ back
to the method's start temperature $T_\mathrm{start}$, and the valve cycle
has ended; the clock advances to then:

$$
\Delta t_\mathrm{next} = \max\Big(t_\mathrm{run} + c_0 + c_1 \max\big(T_\mathrm{end} - T_\mathrm{start},\ 0\big),\ t_\mathrm{load} + t_\mathrm{bf}\Big).
$$

## 8. Parameter estimation

### 8.1 Data

The data are the calibration-bottle runs of three campaigns on Bran:

- **`calib_bottle_round_2`** (2026-10, `fit/runs.csv`): 79 runs in bypass
  mode, AUX 3 at 0.8 bar, split ratio 3. One historic run in molsieve mode
  from the same period (`msv_check_011`) is used too.
- **`molsieve_calibration`** (2026-10-23 to 25, `fit/runs_molsieve.csv`),
  run by the GC agent with the operator, split ratio 3: 17 runs in bypass
  mode (an isothermal, isobaric grid of five starts, AUX 3 at 0.5–1.5 bar,
  oven ramps of 10–20 °C/min after a 2-min hold) and 18 in molsieve mode,
  each with a twin in bypass mode. Its first run (a blank, and a canary after
  a purge that ran without gas) is excluded.
- **`2026-12-09-calibration-bottle`** (2026-12-09 to 11, `fit/december.py`),
  run by the GC agent with the operator, split ratio 4: 114 runs, 59 with a
  window.

Held out, and compared in `fit/check.py`: a fifth of December's methods,
drawn at random (19 runs); S4, S5 and S6 of round 2 and two later single runs
of the S6 method (17 runs); and the molsieve campaign's two held-out methods
(50 °C/1.2 bar, AUX 3 1.0 bar, 15 °C/min; 65 °C/1.2 bar, AUX 3 1.2 bar,
10 °C/min) in both modes (4 runs). The training methods span:

| Setting | October, split ratio 3 | December, split ratio 4 |
|---|---|---|
| Initial oven temperature | 35–80 °C | 35–65 °C |
| Oven ramps | none or one, 6–59 °C/min, to 107–180 °C | up to three, to 80 °C/min, to 131–180 °C |
| Inlet-1 pressure | 1.0–3.4 bar, constant or one ramp | 1.5–2.9 bar, constant or one ramp |
| AUX 3 | 0.5–1.5 bar | 0.5–1.3 bar |
| `inject_time` | 2.3–8 min (round 2), 16 min (molsieve campaign) | 8–16 min: nothing is cut (and one blank at 0) |
| V3 window | none, or one: opening 0.5–1.4 min, closing 1.4–2.1 min | none, or one: opening 0.6–1.0 min, closing 1.0–1.7 min |

**The sample in the molsieve campaign was not the bottle alone.** CH₄
against ethane on the FID, which does not depend on the flow through the
detectors, should be about 0.57 for the bottle. It was 0.76 at the
campaign's canary, 2.4–2.9 in its grid runs that evening, 1.0–2.2 later
that night, and 0.74 two days later. The lines still held the gas of the
campaign before (CH₄, CO₂, N₂). Areas from that campaign are therefore not
used, and its retention times are used as they are: the molsieve's retention
depends on the amount (§8.9).

### 8.2 Peak extraction

December's peaks, with their widths, tailing and areas, are its campaign's
own: the GC agent integrated and assigned them and the operator reviewed
them. The rest of this section is about October's.

Each trace is first smoothed with a 10-point running mean. At 50 Hz this
removes the 5 Hz ripple exactly and broadens peaks by about 0.06 s. The
remaining steps are:

1. **Baseline.** An asymmetric-least-squares baseline (Eilers and Boelens,
   2005) is subtracted.
2. **Peak finding.** Peaks are found by prominence (FID 2 pA, TCD 0.3
   units).
3. **Peak measures.**
   - Apex: refined by a parabola through three points.
   - Width: the half widths at half height, front and back, measured
     separately.
   - Area: integrated from the valley before the peak to the valley after
     it (a drop line where two peaks overlap), up to six half widths on
     each side.
4. **Assignment by elution order.**
   - **FID:** the seven hydrocarbons always come in the same order, and the
     backflush removes them from the heavy end. A run therefore shows 1, 3,
     5 or 7 major peaks. A run that does not fit this pattern is left out
     of the FID assignment.
   - **TCD:** CO is the largest peak, Ar+N₂ the peak just before it, and
     He a small peak before that. CH₄ coincides with the FID's CH₄. CO₂ is
     the largest peak between CH₄ and ethene.

   In the molsieve campaign the sample's CH₄ was several times the
   bottle's, so there the C₂+ are counted against the largest FID peak
   after CH₄, and peaks up to 20 s wide count (ethane at 35 °C is 18 s
   wide).
5. **Assignment by the window**, in a run that opens one. The baseline is
   fitted separately before, during and after the window: each switch
   steps it. Peaks within 0.02 min before and 0.08 min after a switch are
   the valve's spike, not peaks.
   - **TCD:** the three large peaks (above 60 units) after the window opens
     are Ar, N₂ and CO, the molsieve's order. He through the molsieve is
     the largest small peak before Ar. CO₂, through the bypass, is the
     largest remaining peak within −0.02 to +0.25 min of its time in the
     twin; where none is there, it is hidden under the molsieve's peaks
     (80 °C).
   - **FID:** CH₄ off the molsieve is the largest peak after
     $t_\mathrm{close} + 0.15$ min whose half widths add to less than 6 s
     (the C₂+ are wider). At 35 °C and AUX 3 0.5 bar it lands on ethene and
     is left out.
   - **The steps:** the baseline's level 0.05–0.3 min into the window
     less its level just before it opens, on each detector
     (`fit/steps.csv`).

A second pass assigns each peak to the nearest predicted retention time of
the fitted model. It is used only for the small hydrocarbon peaks on the
TCD.

### 8.3 The columns and the flows (stage 1)

Everything that sets when a peak comes, and the flows its area depends on, is
fitted at once, by robust bounded least squares (trust-region reflective,
soft-L1 loss, scipy) on the model itself. One fit, because the data share the
parameters out: an apex is the sum of the passages through Col1 and Plot-Q,
the backflush's shares tell the two apart, AUX 3 and the window move the
flows, and the areas follow the same flows.

**Fitted:** $t_{M,\mathrm{ref}}$, $\delta$, $\tau$, $\omega$; the conductances
of the molsieve, the bypass line and the outlet, and the needle valve's over
the molsieve's (0.5–2: it was set to match it); $t_{M,1,\mathrm{ref}}$,
$t_{M,m,\mathrm{ref}}$; the rungs $\Delta A_i$, $\Delta_i$ on Plot-Q and Col1
(§2.4); $(A_{m,i}, B_{m,i})$ for Ar, N₂, CH₄ and CO on the molsieve, where the
order changes with the oven; and each detector's response to the window's
change of flow.

**Set:** $\omega_g = 1.69$ (§2.2) and the makeup flow, 4.35 in the network's
units (5 mL/min over Plot-Q's conductance at 100 °C, 1.15 mL/min per bar²).

**Bounds on the slopes.** $\Delta A$ is kept between 0 and 400 K from an
alkene to its alkane, 300 and 1500 K per carbon, and N₂'s $A$ between 600 and
1500 K (5–12 kJ/mol).

The residuals are of four kinds:

1. **Apex times**, asked to match within 0.01 min, 0.02 off the molsieve,
   and 0.03 for the band Ar, N₂ and CO form on Plot-Q.
2. **Backflush shares** of October's C₃ and C₄ peaks on the FID (December
   cut nothing). The measured share is the peak's area relative to ethane in
   the same run, divided by the same ratio when nothing is cut:
   $$
   \phi_i^\mathrm{meas} = \frac{\mathcal{A}_i / \mathcal{A}_{\mathrm{C_2H_6}}}{\big(\mathcal{A}_i / \mathcal{A}_{\mathrm{C_2H_6}}\big)_{90\%}} ,
   $$
   where the denominator is the 90th percentile over the training runs.
   A share is flat (0 or 1) far from the switch, so it is converted to the
   time the band should leave Col1,
   $t_1^\ast = t_\mathrm{bf} - \sigma_1\,\Phi^{-1}(\phi^\mathrm{meas})$,
   with $\phi$ clipped to $[0.02, 0.98]$, asked to match within 0.05 min. A
   share of 0 or 1 only says that the band left after or before the switch,
   so its residual is one-sided. The molsieve campaign gives no shares: it
   backflushed at 16 min, at or after the end of most of its runs.
3. **Areas**: how each peak's area changes from run to run, asked to match
   within 6 % of the other peaks of its run. The amount the loop holds
   wanders from run to run (allowed 15 %), and each compound has a level of
   its own in each campaign; both are taken out. This is what measures the
   share $f$ and the flow through the TCD. The molsieve campaign's areas are
   not used.
4. **The detectors' step** when the window opens, within 3 pA on the FID and
   0.5 units on the TCD.

The fit integrates with a step of 0.002 min and takes a few minutes on 16
cores.

### 8.4 Widths and tailing (stage 2)

The plate-height terms $b$, $c_g$, $c_f$, $\sigma_\mathrm{inj}$, the light
gases' factor on $c_f$ (§3.1), the plate numbers $N_1$ and $N_m$ and a tailing
factor $\lambda_i$ per compound and column are fitted together, with the
retention held fixed. Together, because a C₄ can owe its width to Plot-Q or to
Col1. The residuals are log ratios of simulated to measured: October's half
widths at half height in front of and behind the apex, December's full width
at half height (both asked to match within 10 %) and its tailing at a tenth of
the height (within 30 %). Only peaks that passed the backflush in full
($\phi > 0.9$) are used. CO, Ar and N₂ are given He's tailing on Plot-Q.

### 8.5 Responses (stage 3)

The responses are December's: the median of measured over predicted area at
unit response, over the training runs, where nothing was cut. The simulator's
amount is steady, at December's level.

- **FID:** one number, the area per vol-% of carbon, from CH₄ and the C₂s. An
  FID counts carbon atoms, and Bran's does within 3 % for these three. Its
  C₃s come 9–13 % short, its 1-butene 34 % (part of it is lost on the way)
  and its n-butane 9 % high; the simulator does not copy that.
- **TCD, He, Ar, N₂, CO, CO₂ and CH₄:** each on its own.
- **TCD, C₂s and C₃s:** the FID response times October's median TCD/FID area
  ratio of the same peak, at the reference flow. The C₄s take their C₃'s.

### 8.6 Baseline, noise and run-to-run variation (stage 4)

**Bleed and flow.** The bleed amplitude and rate, $\beta$ and $\gamma$, and
the flow term $\rho$ are fitted to the baselines of December's training runs
without a window (sampled every 0.25 min). December's alone, because the bleed
has fallen since October, by about 100 pA on the FID at 180 °C, and the
simulator is to look like Bran as it is. The fit uses the lagged column
temperature, one offset per run and a robust soft-L1 loss. The median of the
per-run offsets gives $b_0$, half the spread of their middle two thirds
$\sigma_b$. The TCD shows too little bleed to fit a rate (left free, it went
to 4·10⁷ units at 200 °C); the same bleed passes both detectors, so it takes
the FID's $\gamma$.

**Noise and ripple** are December's too. The traces are cut into windows of 300 samples. In
each window, a quadratic trend and a 5 Hz sinusoid are fitted:

- $\sigma_e$ is the 25th percentile of the windows' residual standard
  deviations.
- $a$ is the slope of the ripple amplitude against the signal level.

**Drift.** $D_\mathrm{rms}$ is the median, over runs, of the baseline's rms
deviation from a straight line between 1.75 and 3.75 min. This stretch
comes after the light gases and CO₂ and before the bleed rises.

**Run-to-run variation.** $\sigma_h$ and $\sigma_a$ come from the four
replicate runs of S6 (one method, one day):

- $\sigma_h$ is the relative standard deviation of the He apex.
- $\sigma_a$ is the mean relative standard deviation of the CH₄ and ethane
  areas.

**Cycle time.** $c_0$ and $c_1$ come from a linear fit to the time between
consecutive injections, minus the run length, over the 77 injections of
round 2.

**V3's spikes** are set, not fitted, from the 18 molsieve-mode runs. On
the TCD the spike rings at about 4.5 Hz (a period of 0.0037 min); its first
swing is −140 units at $t_\mathrm{open}$ and −50 at $t_\mathrm{close}$
(medians), and $v = -100$ is taken for both, halving every half period
($\tau_v = 0.0025$ min). On the FID it is an overshoot of about 14 pA over
the new level, gone in about 0.03 min ($\tau_v = 0.01$ min).

### 8.7 Fitted values

How well they match is in `fit/check.md` and [`performance.md`](performance.md).
The values (rounded; exactly in the config file):

| Parameter | Symbol | Value |
|---|---|---|
| Plot-Q hold-up at 100 °C, inlet 2 bar, AUX 3 0.8 bar, V3 ON | $t_{M,\mathrm{ref}}$ | 0.667 min |
| Exponent of the hold-up times against the oven | $\omega$ | 1.98 (§8.8) |
| Conductances, relative to Plot-Q's at 100 °C: needle valve, molsieve, bypass line, outlet | $g_n,\ g_m,\ g_b,\ g_o$ | 1.25, 0.76, 2.5, 19 |
| The columns' conductance against the oven (set) | $\omega_g$ | 1.69 |
| TCD makeup (set) | $m$ | 4.35 |
| Molsieve hold-up at 100 °C, AUX 3 0.8 bar, V3 ON | $t_{M,m,\mathrm{ref}}$ | 0.676 min |
| Molsieve plate number | $N_m$ | 18 000 |
| Injection delay | $\delta$ | 0.001 min |
| Oven lag | $\tau$ | 0.30 min |
| Col1 hold-up at the reference state | $t_{M,1,\mathrm{ref}}$ | 0.212 min |
| Col1 plate number | $N_1$ | 39 700 |
| Golay terms | $b,\ c_g,\ c_f$ | 4.7·10⁻⁵ min⁻¹, 3.5·10⁻⁵ min, 5.3·10⁻³ min |
| Factor on $c_f$ for the light gases and CO₂ | | 0.126 |
| Injection band | $\sigma_\mathrm{inj}$ | < 0.001 min |
| FID offset, bleed at 200 °C, bleed rate | $b_0,\ \beta,\ \gamma$ | 71.3 pA, 927 pA, 0.071 °C⁻¹ |
| FID flow term, and its response to the window's change of flow | $\rho,\ \rho_w$ | 23.1 pA, 39.7 pA |
| FID noise, ripple, drift, offset spread | $\sigma_e,\ a,\ D_\mathrm{rms},\ \sigma_b$ | 0.028 pA, 2.8 %, 0.76 pA, 3.7 pA |
| TCD offset, bleed at 200 °C, bleed rate | $b_0,\ \beta,\ \gamma$ | 10.4, 26.9, 0.071 °C⁻¹ (25 µV units) |
| TCD flow term, and its response to the window's change of flow | $\rho,\ \rho_w$ | −4.4, −6.3 |
| TCD noise, drift, offset spread | $\sigma_e,\ D_\mathrm{rms},\ \sigma_b$ | 0.021, 0.20, 0.25 |
| V3's spikes (set) | $v,\ P_v,\ \tau_v$ | TCD −100, 0.0037 min, 0.0025 min; FID 14 pA, none, 0.01 min |
| Run-to-run hold-up and amount | $\sigma_h,\ \sigma_a$ | 0.08 %, 2.0 % |
| Cycle | $c_0,\ c_1$ | 0.98 min, 0.022 min °C⁻¹ |

The retention factors that result, at 60 / 100 / 150 °C on Plot-Q and
Col1, and at 35 / 60 / 80 °C on the molsieve, and the heats of adsorption
($R A$, kJ/mol) on the three:

| Compound | $k$ on Plot-Q | $k_1$ on Col1 | $k_m$ on the molsieve | Heats |
|---|---|---|---|---|
| He | unretained | unretained | unretained | |
| Ar | as N₂ | as N₂ | 1.3 / 0.55 / 0.30 | 11, 11, 30 |
| N₂ | 0.07 / 0.04 / 0.03 | 0.06 / 0.04 / 0.03 | 2.1 / 0.80 / 0.40 | 11, 11, 33 |
| CO | 0.08 / 0.05 / 0.03 | 0.11 / 0.07 / 0.04 | 6.5 / 2.1 / 0.97 | 13, 12, 38 |
| CH₄ | 0.16 / 0.08 / 0.04 | 0.79 / 0.40 / 0.21 | 3.4 / 1.3 / 0.64 | 19, 17, 34 |
| CO₂ | 0.32 / 0.12 / 0.05 | 2.4 / 1.0 / 0.42 | stays on it | 25, 23 |
| C₂H₄ | 0.61 / 0.20 / 0.07 | 5.6 / 2.1 / 0.77 | stays on it | 29, 26 |
| C₂H₆ | 1.0 / 0.32 / 0.10 | 7.9 / 2.8 / 1.0 | stays on it | 30, 27 |
| C₃H₆ | 3.6 / 0.88 / 0.22 | 40 / 11 / 2.9 | stays on it | 36, 34 |
| C₃H₈ | 4.7 / 1.1 / 0.27 | 45 / 12 / 3.2 | stays on it | 37, 35 |
| 1-C₄H₈ | 21 / 3.9 / 0.75 | 190 / 40 / 8.9 | stays on it | 43, 40 |
| n-C₄H₁₀ | 32 / 5.8 / 1.1 | 210 / 43 / 9.4 | stays on it | 44, 40 |

CO and CH₄ come off the molsieve in an order that changes with the oven:
CH₄ first when cold, CO first when hot, as the GC agent found on Bran. CH₄
enters the molsieve later than CO (it leaves Plot-Q later), and their
retention factors there draw together as it heats.

All configuration values are in `config/bran.yaml`. That file is
written by `fit/fit_model.py`; `fit/reproduce.py` runs the whole fit from the
raw data ([README](../README.md#the-fit-fit)).

### 8.8 Remarks on the fitted model

What the data can and cannot pin down matters for how far the model can be
trusted outside its data.

- **Retention needs its order and its bounds.** Each compound's retention is
  shared between two columns, and the data show mostly the sum. The fit to
  October alone had 1-butene at 116 kJ/mol on Plot-Q, ethene less retained
  than CO₂, and everything lighter than the C₂s unretained on Col1. It
  matched its own runs and was off by 0.12 min on December's. With the
  bounds but not the order, CO came out more retained than CH₄.
- **The hold-up times grow with the oven more steeply than viscosity
  explains.** H₂'s viscosity gives $\omega = 0.69$ and He alone asks for
  0.9, but everything together for 1.98. With the textbook value in both
  places, the fit pushes the needle valve's resistance to nothing and loses
  the share's rise with the oven, which Bran shows. What the larger exponent
  stands in for is not known. Within the fitted range it reproduces Bran; a
  long run that stays hot is an extrapolation.
- **The molsieve path conducts far less than its column would.** By its
  dimensions the molsieve would conduct about 17 times as much as Plot-Q; the
  fit says 0.76. The value stands for the whole path, V3 and its lines
  included, and treats it as one tube. That is where the molsieve's two
  errors are: He comes off it 0.1 min early, and CO up to 0.65 min early at
  AUX 3 0.5 bar (within 0.08 at 1.0–1.2 bar).
- **The FID answers the window's change of flow about 1.7 times more
  strongly than a pressure ramp's** (`per_window_flow`). The step is
  reproduced as measured, its cause is not modelled.
- **The backflush rests on October alone.** December's cut nothing, and only
  a few of October's runs show a band at the switch. In S6's method, held
  out, n-butane leaves Col1 0.12 min before the switch, so all of it passes;
  Bran passed about half. Trust the position of a cut to about 0.15 min.
- **The areas at other split ratios are an assumption.** The two campaigns
  ran at 3 and at 4, months and a repair of the sampling apart, so their
  areas cannot be compared. The simulator runs at 4 only.

### 8.9 What the model leaves out

- **More than one window per run.** Such a method is refused at run
  time.
- **Retention on the molsieve that depends on the amount.** On Bran, CH₄
  came off the molsieve 0.13 min later at a higher concentration (98 °C,
  `agentic_GC_molsieve.md` §1.3). The molsieve campaign had one bottle, so
  its retention is that of this mixture; a different gas would move it.
- **What the molsieve keeps.** CO₂ and the C₂+, once on the molsieve, stay
  there for the run and leave no trace into later runs; on Bran they would
  need a bake-out.
- **The FID's settling after the window closes** (a slow decay over about
  half a minute, on top of the switch's spike), and the TCD's small step
  during the window beyond what the flow term gives.
- **The sample line's history in the molsieve campaign:** its CH₄, CO₂
  and N₂ carried the earlier gas (§8.1). The simulator's sample is the
  bottle.
- **Gas lines and mass-flow controllers.** The sample is always the
  calibration bottle.
- **Drift of the injected amount between batches of runs.** On Bran this
  follows the sample line's history: 8 % over an hour or so in December, and
  once a jump of 20–80 % for three hours. The simulator's amount is steady,
  at December's median.
- **The loss of 1-butene.** Bran's FID shows about two thirds of it.
- **Overload of the large peaks.** On Bran, CO (20 %) is wider in the
  batches that injected more sample. The simulator's does not change with the
  amount.
- **Ar and N₂ apart on Plot-Q.** They are given the same retention there,
  so they form one peak, narrower than Bran's merged pair. On the molsieve
  they separate.
- **Carry-over** of compounds into the next run.
- **The TCD's 10 Hz staircase.**
- **Unassigned peaks**, for example the TCD peak between the C₂s and C₃s,
  which has no counterpart on the FID.
- **Instrument faults.**

## 9. Sources

The textbook parts of the model, and where they come from:

| Part | Section | Source |
|---|---|---|
| Hold-up time of an open tube with a compressible carrier, $(P^3-1)/(P^2-1)^2$ | §2.2 | James and Martin (1952), the compressibility correction; in this form in Ettre and Hinshaw (1994) |
| Carrier viscosity as a power of temperature | §2.2 | Ettre and Hinshaw (1994); Blumberg (2010) |
| $\ln k = A/T + B$ (van 't Hoff) | §2.4 | Blumberg (2010); Harris and Habgood (1966) |
| Migration through programmed conditions, $\int dt / \big(t_M(1+k)\big) = 1$ | §2.5 | Harris and Habgood (1966); Blumberg (2010); used for prediction by Snijders et al. (1996) |
| Plate height of an open tube, and the peak width set at elution in a program | §3.1, §3.2 | Golay (1958); Blumberg (2010); Snijders et al. (1996) |
| Exponentially modified Gaussian peaks | §3.3 | Grushka (1972) |
| The share of the sample on the column in split injection, column flow over total flow | §4 | Grob (2001) |
| A He peak on a TCD in H₂ carrier, from the gases' thermal conductivities | §1 | CRC Handbook of Chemistry and Physics, thermal conductivity of gases |
| Mean and spread of a normal band cut off at one side | §2.6 | Johnson, Kotz and Balakrishnan (1994), the truncated normal distribution |
| The same for a band cut on both sides (the window) | §2.7 | Johnson, Kotz and Balakrishnan (1994), the doubly truncated normal |
| Laminar flow of a compressible gas through a tube, proportional to the difference of the squared pressures | §2.2, §2.3 | James and Martin (1952); Ettre and Hinshaw (1994) |
| Asymmetric-least-squares baseline | §8.2 | Eilers and Boelens (2005) |
| Bounded nonlinear least squares | §8.3–8.6 | Branch, Coleman and Li (1999), as implemented in SciPy (Virtanen et al., 2020) |

Our own constructions, made for Bran and justified only by its data in
this document:

- the ladder of retention, its order and bounds (§2.4, §8.3);
- the share on the column taken from the real against the configured column's
  flow (§4);
- the two columns in series: retention shared between Col1 and Plot-Q, the
  backflush share as a normal band leaving Col1 at the switch, and the
  width carried from Col1 to the detector (§2.6, §3.2);
- the first-order lag of the columns behind the oven setpoint (§2.1);
- the baseline: bleed exponential in temperature, the rise with the
  carrier flow, the 5 Hz ripple proportional to the peaks and the bleed, drift as
  sinusoids (§5);
- the cycle time between injections (§7);
- the valves as a network of conductances joining before the detectors,
  with the columns' conductances following the oven and the other
  elements' fixed (§2.2);
- the window: a band split at its edges, the molsieve driven by Plot-Q
  during it and by AUX 3 after it (§2.7, §2.8);
- the TCD's areas falling with the flow through it (§4), the window's step
  in the baselines and the switches' spikes (§5);
- the fitting scheme: shares as a timing residual, areas with each run's
  amount taken out (§8.3).

References. Checked against library and publisher records (2026-10-23):
James and Martin (1952), Grushka (1972), Blumberg (2010) and Snijders et al.
(1996). Not yet checked against the original: the year of Ettre and Hinshaw
(one record gives 1994, another 1993). The rest are standard references, not looked up here.


- Branch, M. A., Coleman, T. F., Li, Y. (1999). A subspace, interior, and
  conjugate gradient method for large-scale bound-constrained minimization
  problems. *SIAM Journal on Scientific Computing* 21(1), 1–23.
- Blumberg, L. M. (2010). *Temperature-Programmed Gas Chromatography*.
  Wiley-VCH, Weinheim.
- Eilers, P. H. C., Boelens, H. F. M. (2005). *Baseline correction with
  asymmetric least squares smoothing*. Report, Leiden University Medical
  Centre.
- Ettre, L. S., Hinshaw, J. V. (1994). *Basic Relationships of Gas
  Chromatography*. Advanstar, Cleveland.
- Golay, M. J. E. (1958). Theory of chromatography in open and coated
  tubular columns with round and rectangular cross-sections. In D. H. Desty
  (ed.), *Gas Chromatography 1958*, Butterworths, London, 36–55.
- Grob, K. (2001). *Split and Splitless Injection for Quantitative Gas
  Chromatography*, 4th ed. Wiley-VCH, Weinheim.
- Grushka, E. (1972). Characterization of exponentially modified Gaussian
  peaks in chromatography. *Analytical Chemistry* 44, 1733–1738.
- Harris, W. E., Habgood, H. W. (1966). *Programmed Temperature Gas
  Chromatography*. Wiley, New York.
- James, A. T., Martin, A. J. P. (1952). Gas-liquid partition
  chromatography: the separation and micro-estimation of volatile fatty
  acids from formic acid to dodecanoic acid. *Biochemical Journal* 50(5),
  679–690.
- Johnson, N. L., Kotz, S., Balakrishnan, N. (1994). *Continuous
  Univariate Distributions*, vol. 1, 2nd ed. Wiley, New York.
- Snijders, H. M. J., Janssen, J. G. M., Cramers, C. A. M. G. (1996).
  Optimization of temperature-programmed gas chromatographic separations.
  II. Off-line Simplex optimization and column selection. *Journal of
  Chromatography A* 756(1–2), 175–183.
- Virtanen, P., et al. (2020). SciPy 1.0: fundamental algorithms for
  scientific computing in Python. *Nature Methods* 17, 261–272.
