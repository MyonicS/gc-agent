# The raw data of the fit

**Where to get it:** not published yet. It will be on Zenodo or OSF
(DOI: to be added). In the lab, `fit/collect_data.py` makes it.

Put the file here, as `fit/data/gc-sim-fit-data.h5`, and run
`fit/reproduce.py`, which first checks it against `fit/data.sha256`.

It holds 228 injections of the calibration bottle (Ar, N2, CO, CO2, CH4, He and
the C2 to C4 hydrocarbons) on Bran, an Agilent on-line GC:

    /october/                           114 injections, 2026-10, split ratio 3
      injections/<column>               one row per injection; method_parameters is the method
                                        the GC reported, as JSON
      traces/<uid>/<channel>/<row>/     retention_time (min), signal
    /december/                          114 injections, 2026-12, split ratio 4
      injections/<column>               one row per injection and channel, with its method
      assignments/<column>              which peak is which compound, with its area (agent,
                                        reviewed by the operator)
      exclude_area/<column>             peaks whose area the operator left out
      traces/<uid>/<channel>/<row>/

The channels are `FID1B` (pA) and `TCD2C` (25 µV). A table is a group with one
dataset per column; its `columns` attribute (JSON) gives their order.
The traces are compressed without loss (shuffle and gzip), which every HDF5
reader can open. `fit/raw_data.py` reads both.

October's runs are listed in `fit/runs.csv` and `fit/runs_molsieve.csv`. Those
with another gas (`n2co2ch4`) and the two that `fit/extract.py` leaves out are
not used, and not in the file.
