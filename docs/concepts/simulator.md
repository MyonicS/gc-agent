# The simulator

GC-agent ships with `gc-sim`, a simulated on-line GC that computes each
chromatogram from a physical model instead of measuring it. This page says
what it models, what it is good for, where it differs from the real
instrument, how it was fitted and how to fit it again, and how to use it on
its own, outside GC-agent.

## What it is

`gc-sim` is a GC server that answers exactly like the server in front of a
real GC, but computes each run and returns it at once. It models the example
on-line GC `bran` (an Agilent 7890 with a valve-switched molecular sieve,
a thermal conductivity detector and a flame ionisation detector) injecting
its calibration gas: permanent gases, CO₂ and C1 to C4 hydrocarbons.

It uses the real server's own code for everything but the instrument: the
same method routes, the same limits file and the same checks. So it refuses
what the real server would refuse, and everything after it (the GC device,
Tiled, the gateway, the agent) can't tell it from the real instrument
([ADR-0015](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0015-simulated-gc-behind-the-server-api.md)).

In GC-agent it is the setup `sim-gc`, which `gc-agent init` puts into a
new lab folder: the simulated GC, its own Tiled, `bran`'s instrument
skill, one template method (molsieve bypassed) and `bran`'s limits (the
split ratio fixed at 4).
[Try it on the simulator](../start/quickstart.md) starts it.

## What it models

The model is physical, with every value fitted to measured runs:

- **Flows and pressures:** the carrier gas (hydrogen) through a small
  network of columns, a needle valve, the bypass and the detectors, with
  compressible flow and a viscosity that rises with temperature. A valve
  window or an auxiliary pressure therefore moves peaks that never see the
  molsieve, as on the real instrument.
- **Retention:** ln k = A/T + B for each compound on each column, integrated
  through the oven and pressure programs; the columns lag the oven's
  setpoint.
- **The backflush and the valve window:** what hasn't left the pre-column at
  the switch is vented; what leaves the first column while the window is
  open goes onto the molsieve, a band cut by the window's edge reaches the
  detectors by both paths, and CO₂ and the heavier hydrocarbons stay on the
  molsieve if a method lets them on.
- **Peak widths and shapes:** plate height from the Golay equation, tailing
  as an exponentially modified Gaussian.
- **Areas:** a response per compound; the share of the sample that reaches
  the column; the TCD's signal falling with the flow through it.
- **Baselines and noise:** column bleed rising with the oven, the baseline
  rising with the flow through the FID, spikes at the valve switches, white
  noise, slow drift, a 5 Hz ripple, and run-to-run jitter of flow, amount
  and offsets.

Every random effect comes from a seed, and each can be switched off for
noise-free reference chromatograms. Each run also stores the model's true
peaks (`truth.json`): every apex, width and area it put in.
`packages/gc-sim/docs/model.md` has the equations and the fitted values.

## What it is good for

- **Trying GC-agent without an instrument**: the whole path, from the chat to
  the data in Tiled, with the same tools and limits as on the real GC.
- **Demos and teaching**: how the oven, the pressure and the valve window
  move the peaks.
- **Testing and benchmarking the agent's harness**: because the simulator
  knows the true peaks, a campaign's result can be compared with the true
  optimum, and many campaigns can be run without blocking an instrument. The
  paper's supplementary information (Note S4) sketches such a benchmark.

It is **not** a copy of the real instrument: it is meant to move every peak
the right way, by about the right amount. A method found on it has to be
checked on a real GC.

## Where it differs from the real instrument

| | The simulator | The real on-line GC |
|---|---|---|
| **Split ratio** | 4, and nothing else: another value is refused | 2 to 10 for a method without a valve window |
| **Run time** | each run returns at once | each run takes the oven program plus the cool-down |
| **Instrument time** | counted on the simulator's own clock, which moves on by each run and the cool-down after it | the wall clock |
| **Gas** | the calibration gas is always on the sample line; no gas lines or MFCs | MFCs set by the plan |
| **Noise** | from a seed: the same seed gives the same chromatograms again | real |
| **Sample amount** | steady | drifts from run to run and over hours |
| **Valve windows** | at most one per run | as the method says, within the signed rule |

**Instrument time on the simulator.** Because runs are instant, the elapsed
time of a campaign (`elapsed_h` in the agent's `status`) stays near zero.
The time a campaign would have taken on the real GC is `instrument_h`, on
the GC's own clock. Budget a simulated campaign in instrument hours.

**Not simulated at all:** other split ratios, more than one valve window,
the sample line's history, compounds left on a column into the next run,
detector overload, GC failures, and a few smaller effects listed in
`packages/gc-sim/README.md`.

## How well it matches

On 19 runs from the real instrument that the fit never saw (split ratio 4):

| What | How close |
|---|---|
| Peak order | no peak missing |
| Retention times | 0.035 min root mean square over all peaks; 94 % within 0.05 min |
| Peak widths | within 10 % for peaks off the first column, about 20 % off the molsieve |
| Whether a pair is separated (Rs 1.2) | the same answer as the real GC in every run for Ar/N₂ and the C2 pair, in 84 % of runs for the C3 pair, 74 % for the C4 pair |
| Areas within a run | within 4 % for most compounds, 8 to 13 % for the C3s and n-butane; 1-butene not reproduced |
| Absolute areas | not reproduced: the real sample amount drifts, the simulated one doesn't |

It is weakest right at a separation's limit, for a C4 right at the
backflush, for CO off the molsieve at a low auxiliary pressure, and for
anything about absolute areas. Within the fitted range (start temperature
35 to 80 °C, inlet pressure 1.0 to 3.4 bar, up to three ramps) the results
are interpolations; elsewhere within the limits the model stays physical
but extrapolates. `packages/gc-sim/docs/performance.md` has the figures and
the whole comparison.

## How it was fitted, and how to fit it again

The model was fitted to 228 runs of the calibration gas from three campaigns
on the real on-line GC, in October 2026 (split ratio 3) and December 2026
(split ratio 4), with a fifth of December's methods and several October runs
held out for the check. The fit is staged: first the columns and the flows,
then widths and tailing, then responses, then baseline, noise and
run-to-run variation. The fitted values are one file,
`packages/gc-sim/src/gc_sim/config/bran.yaml`, which is all the simulator
needs to run.

The raw data of the fit are one HDF5 file, which is not published yet.
To fit the simulator again from that file:

1. From the repository's root, install the simulator's environment:

    ```bash
    uv sync --package gc-sim
    ```

2. Put the raw data file at `packages/gc-sim/fit/data/gc-sim-fit-data.h5`.
3. Run the fit:

    ```bash
    uv run --package gc-sim python packages/gc-sim/fit/reproduce.py
    ```

The script first checks the file against the checksum the fit was made with
(`packages/gc-sim/fit/data.sha256`) and stops if it differs. It then
extracts the peaks, baselines and methods of both periods, fits the model
from fixed start values into `bran.yaml`, checks it against the held-out
runs, and redraws the figures of the performance page. It takes about 5
minutes on 16 cores. Its last lines say how far the new fit is from the
shipped one, and `git diff` shows what changed. On the computer that made the
fit, a second run reproduces every file byte for byte; on another one the
last digits may differ.

## Using it outside GC-agent

**The demo notebook**, `packages/gc-sim/notebooks/demo.ipynb`: set a method
at the top (oven program, inlet pressure, valve timing) and run the cells.
It computes both detectors' chromatograms, labels the peaks, lists the true
peaks as a table and compares methods. Nothing else needs to run.
To open it, from the repository's root:

```bash
uv sync --all-packages
uv run --with jupyterlab jupyter lab packages/gc-sim/notebooks/demo.ipynb
```

An editor that opens notebooks (VS Code) can use the repository's `.venv` as
its kernel instead.

**The server on its own**, for your own client or experiments, from
`packages/gc-sim`:

```bash
uv run gc-sim serve --limits ../../setups/sim-gc/limits.json
```

It listens on `127.0.0.1:8031` and speaks the GC server's API
([The GC server's API](../reference/gc-server-api.md)): create methods from
the template within the limits, start runs, fetch each run's raw traces.

| Option | What it sets |
|---|---|
| `--limits` | the limits file it enforces; required, so no real GC's limits can govern it by accident |
| `--dir` | the folder for its method library and runs (default `~/.local/state/gc-agent/gc-sim/`); delete it to start clean |
| `--seed` | the noise: a fresh server with the same seed gives the same chromatograms again |
| `--host`, `--port` | where it listens |
| `--config` | the model's fitted values (default: the shipped `bran.yaml`) |

Each run is a folder with its result (`result.h5`, in ChromStream's format)
and the model's true peaks (`truth.json`). The server stores no data of its
own in a database: in GC-agent its runs go to the setup's Tiled, like a real
GC's.
