# gc-sim: a simulated on-line GC behind the GC server's API

A GC server that answers like a multi-detector on-line GC (Bran setup in this repo) but computes each chromatogram instead
of measuring it, and returns it at once: for a demo without hardware, and
for benchmarking the agent's harness against a known truth. Design:
ADR-0015. The model with its
equations: [`docs/model.md`](docs/model.md); how well it matches Bran, with
figures: [`docs/performance.md`](docs/performance.md).

The server is `gc-automation`'s own `create_app`, with one of
Bran's methods as the template and Bran's limits (`setups/sim-gc/limits.json`, with Bran's signed
molsieve table): methods are created and refused as on Bran, except that the
split ratio is 4 and nothing else (ADR-0015).
Only the controller (`SimController`) and the conversion of a run to the
`/result` HDF5 are the simulator's. Everything after the server (the GC
device, Tiled, the gateway, the agent) is unchanged.

## Use it

**Demo:** `notebooks/demo.ipynb`. Set a method at the top (oven, inlet
pressure, `inject_time`), run the cells: both detectors'
chromatograms, labelled, the true peaks as a table, and a comparison of
methods. Nothing else needs to run.

**The server**, on its own:

    uv run gc-sim serve --limits ../../setups/sim-gc/limits.json     # the simulated on-line GC on 127.0.0.1:8031

Everything lives in one folder, `--dir` (default `~/.local/state/gc-agent/gc-sim/`): the method
library (the template, copied in at the first start) and one `.D` folder
per run (`result.h5`, and `truth.json`: the model's peaks); delete the folder
to start clean. `--seed` sets the noise: a fresh server with the same seed
gives a campaign the same chromatograms again. It serves the GC only: its
runs go to the setup's own Tiled, as a real GC's do.

**A campaign on it:** the setup is `setups/sim-gc/` (GC only, Bran's
`gc/` skill), run as the compose project `gc-agent-sim-gc`
(`deployment/README.md`). This package's `compose.yaml` holds the `gc-sim`
service (`gc-sim serve --host 0.0.0.0`, on `lab_net`, no port on the host,
its folder the lab folder's `data/sim-gc/gc-sim/`), which the setup
names in its `setup.yaml`:

    gc_server: gc-sim
    tiled: own

A fresh start moves that folder into the archive with the rest of the
setup's data, so the library starts again from the one template.

The device file reaches it as `http://gc-sim:8031`. Simulated chromatograms
go to the setup's own Tiled only, with the same scoped keys as any setup's.

**Instrument time:** runs take no real time, so `status`'s `elapsed_h`
stays near zero. The simulator stamps each injection on its own clock,
which moves on by the run and the cool-down after it, as Bran's would;
`instrument_h` (first injection to last, on the GC's clock) is the time a
campaign would have taken on Bran. Budget a simulated campaign in it.

## What is simulated

The calibration bottle on Plot-Q and the molsieve, in bypass mode or with
one V3 window, both detectors:

- the carrier's pressures from a small network of compressible flows:
  Plot-Q, then the needle valve (V3 ON) or the molsieve (the window), AUX 3
  through the molsieve or the bypass line, joining with the TCD's makeup gas
  before the detectors; so AUX 3 and the window move Plot-Q's outlet
  pressure, and with it everything still on Plot-Q (CO2 comes later in
  molsieve mode); AUX 3 set below the junction's pressure closes;
- each column's hold-up time from its inlet and outlet pressures, the H₂
  carrier's viscosity rising with temperature;
- the columns lagging the oven's setpoint (first order);
- retention ln k = A/T + B per compound, on the pre-column Col1 and on
  Plot-Q, in the order of a porous polymer at every temperature; migration
  through programs;
- the backflush at `inject_time` venting what has not left Col1: a band that
  straddles the switch loses its tail, so its peak is smaller and narrower;
  the band's width out of Col1 carries on to the detector;
- the window: what leaves Plot-Q while V3 is OFF goes onto the molsieve
  (He, Ar, N2, CH4 and CO elute from it, ln k = A/T + B, migration driven by
  Plot-Q's flow until t_close and by AUX 3 after it); a band cut by an edge
  of the window reaches the detectors on both paths; CO2 and the C2+ stay
  on the molsieve if a method lets them on;
- widths from the Golay equation at elution, tailing (exponentially
  modified Gaussian), on the molsieve a plate number;
- areas from a response per compound and the share of the sample that goes
  onto the column, which rises with the oven; the TCD's falling with the flow
  through it (a concentration detector), the FID's not;
- baselines: column bleed rising with the oven, a rise with the flow
  through the detectors (the FID burns the H2 carrier: a pressure ramp, or
  AUX 3 through the open bypass line during the window, lifts it), the
  detectors' spikes at V3's switches, white noise, slow drift, the FID's
  5 Hz ripple; run-to-run jitter of flow, amount and offsets.

**Not simulated:** a split ratio other than 4 (the method is refused, also at
run time), more than one V3 window, gas lines and MFCs (the bottle is always
on the sample line), the sample line's history (the amount and the mixture
drift on Bran; here they are steady), the loss of 1-butene, retention on the
molsieve that depends on the amount (CH4), compounds left on a column into
the next run (CO2 on the molsieve included), the FID's slow settling after
the window closes, the overload that widens CO when more sample is injected,
Ar apart from N2 on Plot-Q, an unassigned TCD peak between the C2s and C3s,
the TCD's 10 Hz staircase, GC failures.

## The fit (`fit/`)

To fit the simulator again from Bran's raw data (one HDF5 file, not published
yet; it will be on Zenodo or OSF):

1. From the repository's root: `uv sync --package gc-sim`.
2. Put the file at `packages/gc-sim/fit/data/gc-sim-fit-data.h5`
   ([`fit/data/README.md`](fit/data/README.md) says what is in it).
3. `uv run --package gc-sim python packages/gc-sim/fit/reproduce.py`

It needs nothing of the lab's. It stops if the file is missing or is not the
one the fit was made with (`fit/data.sha256`), then runs, in order:

| Step | Script | Makes |
|---|---|---|
| 1 | `extract.py` | October's peaks, baselines and methods (`fit/tables/`) |
| 2 | `december.py` | December's |
| 3 | `fit_model.py` | the fit, from fixed start values: `config/bran.yaml` |
| 4 | `check.py` | `check.md`, `check.png`, `check_molsieve.png`, against the held-out runs |
| 5 | `docs/make_figures.py` | the figures of `docs/performance.md` |

It takes about 5 minutes on 16 cores. Its last lines say how far the new
simulator is from the one it replaced, and `git diff` shows what changed. On
the PC that made the fit a second run gives every file byte for byte; on
another one the last digits may differ. The scripts can also be run one by one,
in this order.

In git: the scripts, the run lists, the checksum, `cycles.csv` (the times
between injections, from round 2's record) and the results. Not in git: the raw
data and the tables made from it. In the lab, `fit/collect_data.py` makes
the file to upload, from Tiled and the campaign's folder (read-only). The
simulator itself needs only `config/bran.yaml`.

From three campaigns on Bran, 228 runs in all. October 2026, split ratio 3:
79 runs of `calib_bottle_round_2` (bypass mode) and the 35 of the GC agent's
`molsieve_calibration` (18 with a window, each with its bypass twin).
December 2026, split ratio 4: the 114 of `2026-12-09-calibration-bottle`, 59
with a window. Held out: a fifth of December's methods; from October round 2's
S4, S5, S6 and two later runs, and the molsieve campaign's two held-out
methods. What the data showed:

- The injection is at the run's start, not after `load_time`.
- The data ends with the oven program, even when `load_time + inject_time`
  is longer: the 10 molsieve runs with a 16.2 min valve cycle and an oven
  program of 8.25-15.75 min, and two runs of 2026-11-23/24 (9.2 and 15.2 min
  against 11.47 min), all end at the oven program's end.
- But the GC is ready for the next run only once the valve cycle has ended
  too. In `run_length_test` (2026-11-26; oven program 11.47 min, ready
  about 15 min after the injection), a 16.2 min cycle made the next
  injection 71-84 s later than after the controls (944 and 957 s); the rule
  above predicts 73 s. An inlet pressure program lasting 18 min changed
  nothing, as in round 2's S5 (next injection before the program's end).
- He (4.45 % of the bottle, a small TCD peak in H2 carrier) is unretained,
  on every column, and measures the hold-up times.
- AUX 3 moves peaks that never see the molsieve: the paths join before
  the TCD, so its flow raises Plot-Q's outlet pressure. The window does
  too: CO2 comes 0.08-0.18 min later in molsieve mode than in its bypass
  twin, more at hot starts. A network of conductances reproduces both.
- Col1's hold-up time grows with the inlet pressure (the gas it holds);
  without it the C2s came up to 0.19 min late at 1.0-1.2 bar.
- The hold-up times grow with the oven more steeply than H2's viscosity
  would make them; why is not known (`docs/model.md` §8.8).
- Col1 holds back the light gases too, not only the C2-C4. The fit to October
  alone left that out and was 0.11 min rms off on December's runs.
- The inlet meters its total flow for the column configured in ChemStation
  (60 m, ending in air), not for Plot-Q's real flow. So the share of the
  sample on the column rises as the oven warms: 10 % from 35 to 65 °C.
- The TCD's areas fall as AUX 3 rises (28 % from 0.5 to 1.3 bar), less than
  the flow of the columns and AUX 3 alone would make them: its 5 mL/min of
  makeup gas dilutes too. The FID's do not change.
- The FID counts carbon atoms within 3 % for CH4 and the C2s; a third of the
  1-butene is lost on the way.
- A C3's or C4's retention is shared between Col1 and Plot-Q, and apex
  times alone cannot tell the two apart; the shares cut by the backflush
  can, so the fit matches the time each band leaves Col1 to its share. It
  also keeps the compounds in the order of a porous polymer and their heats
  of adsorption in its range: left free, it matched its own runs with
  impossible values and failed on new ones.
- The FID's baseline rises with the flow through it (it burns the H2): by
  a pressure ramp, and, almost twice as strongly, by AUX 3 taking the open
  bypass line during the window (3-29 pA). V3's switches spike both
  detectors.
- The bleed has fallen since October, by 100 pA on the FID at 180 °C: the
  baselines are December's.
- The molsieve campaign's sample carried the previous gas: CH4 against
  ethane was up to 5 times the bottle's. Its areas are not used for
  responses.
- From one injection to the next: the run plus 0.98 min plus 0.022 min
  per °C the oven cools back (77 cycles, 0.6 min rms).

**The check** (`fit/check.md`; with figures in
[`docs/performance.md`](docs/performance.md)), on December's 19 held-out runs:

- no peak missing; apexes 0.035 min rms (0.11 before this fit), 94 % within
  0.05 min; off most: CO off the molsieve at AUX 3 below 1 bar (0.3 min early
  at 0.9, up to 0.65 at 0.5);
- widths within 10 % off Plot-Q, within 22 % off the molsieve;
- whether a pair is separated (Rs 1.2): the same answer as Bran for Ar/N2 and
  the C2s in every run, for the C3s in 84 %, for the C4s in 74 %;
- areas within a run within 4 % for CH4, the C2s and the TCD's gases, 13 % for
  the C3s and n-butane; 1-butene 1.5 times Bran's.

Good enough for a demo and as a testbed for the harness (oven, pressure,
AUX 3, the window, `inject_time`). Weakest: a C4 right at the backflush
(October only; trust a cut to 0.15 min), CO at low AUX 3, a separation right
at its limit, and areas that follow the sample rather than the GC.
`tests/test_edge_cases.py` keeps the model physical over all the limits allow.
