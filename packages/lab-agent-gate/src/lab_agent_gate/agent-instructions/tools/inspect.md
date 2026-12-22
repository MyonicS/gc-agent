# inspect — read-only views of the data in Tiled

Everything large is written as a file into the exchange directory and only
the path plus a short summary is printed. Load the file in your own Python.
For anything beyond these two views, read Tiled directly (`tiled.md`).

```
lab-agent-gate inspect runs [--limit 20]
    -> [{run_uid, layout, channels, n_injections, last_injection_time, plan_name?, tag?}]
       newest first, this setup's runs only (every setup writes into the same
       Tiled catalog). "The last chromatogram" is runs[0], its last row.

lab-agent-gate inspect trace --run <uid> --channel <ch> [--row N]
    -> {path, n_points, t_min, t_max, signal_max, t_at_max, method_id, ...}
       default row is the last injection. path is an .npz:
         d = np.load(path); rt, sig = d["retention_time"], d["signal"]
```

Typical: "which run was last, and where is its tallest peak?" =
`inspect runs --limit 1` → `inspect trace --run <uid> --channel <ch>`.
To plot, read Tiled directly: `tiled.md` has the "plot the last chromatogram"
recipe.

Errors: `no_such_run`, `no_such_channel`, `no_such_row`, `empty_channel`,
`other_setup` (a run another setup recorded), `tiled_not_configured`. None of them is something to work around; report it.
