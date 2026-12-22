# ADR-0015: A simulated GC behind the GC server's API

Accepted 2026-10-23; the molsieve added 2026-10-26; the split ratio locked
2026-12-19 (7).

## Decision

1. **A second backend behind `gc-automation`'s HTTP API.** The simulated
   server is `gc-automation`'s own `create_app`, with a simulated controller
   in place of the one that talks to ChemStation, and its own conversion of
   a run to the `/result` payload (`create_app(..., to_hdf5=...)`). The
   method routes and the limits check are the real ones: the simulator
   refuses what a real server refuses.
2. **Its own package, `packages/gc-sim`.** `gc-automation` gains no
   dependency and stays deployable on its own.
3. **A physical model, fitted to the runs of the real on-line GC
   (`setups/bran/`, "Bran" below):** retention, flow, peak widths,
   detector response, noise, drift, tailing and jitter, with the fitted
   values in a config file. Every random effect comes from a seed, so the
   same campaign gives the same chromatograms again. The model is richer
   than the one the agent builds (compressible flow, the carrier's
   viscosity), and each run keeps the true peaks (`truth.json`).
4. **Plot-Q and the molsieve, with one V3 window.** The carrier's pressures
   come from a flow network (Plot-Q, the needle valve, the molsieve, the
   bypass, the detectors); the window splits each band between the paths;
   the detectors respond to the change of flow and to the switches
   (`packages/gc-sim/docs/model.md`). A method with more than one window, or
   one that never closes it, fails at run time and says so: the simulator
   never returns a chromatogram it can't compute.
5. **Its own Tiled.** `gc-sim serve` starts a small Tiled
   (`SimpleTiledServer`) together with the simulated server, as one
   component, in its own folder. Simulated chromatograms never reach a lab's
   real Tiled.
6. **Its own setup, `setups/sim-gc/`:** the GC only (the calibration bottle
   always connected, no MFCs, so runs are instant), Bran's `gc/` skill (a
   link, not a copy), and its own `limits.json`: Bran's limits with the
   split ratio locked (7) and Bran's signed molsieve table at that split. `gc-sim
   serve` is always given its limits file (`--limits`) and never picks one
   itself, so no real GC's limits can govern it, nor its own a real GC.
7. **One split ratio, 4** (the operator, 2026-12-19), the one Bran's window
   table is signed for and its December campaign ran at. The limits file
   allows no other (`split_ratio_min` = `split_ratio_max` = 4), the shipped
   templates have it, and a library method with another one fails at run time
   and says so. How the areas follow the split on Bran has not been measured:
   the inlet meters its flow for the column configured in ChemStation, not
   the real one, so the real split is not the setpoint. The model keeps
   1 / (1 + split); once a campaign has measured it, change the limits and
   `split_ratio` in `packages/gc-sim/src/gc_sim/config/bran.yaml`.

## Why

- **Two things need a GC that isn't there:** a demo without hardware, and a
  benchmark of the agent's harness, many campaigns against a known best
  method instead of two on the instrument.
- **Replayed runs can't do either.** A replayed chromatogram doesn't change
  when the method changes, so the agent's choices would have no effect. A
  simulator that computes each chromatogram knows every true retention time
  and area, so a campaign's result can be compared with the true optimum.
- **Everything after the GC server must not be able to tell** the simulator
  from Bran: the GC device, Tiled, the gateway and the agent. Otherwise the
  benchmark measures something else. Behind the server's own API is the
  only place where that holds.
- **A model richer than the agent's,** or the benchmark flatters the agent.

## Costs

- A campaign on the simulator takes the same path as on Bran, from the
  agent's tools to the data in Tiled. What differs: no gas lines, and
  instant runs. Instrument time is counted on the GC's own clock, not the
  wall clock.
- With the split locked, the simulator does differ from Bran in one setting:
  Bran allows 2 to 10 for a method without a window. Nobody can practise
  choosing a split on the simulator.
- The model is only as good as Bran's data. The check against runs left
  out of the fit is part of the package (`packages/gc-sim/docs/performance.md`).
- The simulator's Tiled lives in its folder; to keep a benchmark, keep the
  folder.

## Not chosen

- **Replaying measured runs** (`ReplayGCClient`): the chromatogram doesn't
  follow the method.
- **A simulated client inside the GC device:** it skips the server's method
  routes and limits, so the agent would meet a different instrument.
- **A fake ChemStation that writes `.D` folders:** Agilent's binary trace
  format written by hand, for nothing over writing ChromStream's HDF5
  directly.
- **Simulated runs in a lab's real Tiled, under their own prefix:**
  permanent (the writer key can't delete) and mixed with real data.
