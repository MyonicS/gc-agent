# The final report

Written for your operator, who must be able to judge the result **and the path
to it** without reading the journal. Build it from the journal and the files,
not from memory: a compaction loses detail and the clock. Every claim cites
its evidence: a journal seq, a run uid and row, or a file. Every time comes
from the journal or a tool. Keep the report clear and readable, avoid excessive jargon.

Read the journal whole first (`tools/lab-agent-gate.md`, "Write the
journal": `journal tail -n 200 --full`), not the truncated tail.

`report/report.md`, markdown with equations and figures. Its structure is
[report_template.md](report_template.md), an example report with invented
numbers: copy its headings, order, figures, equations and kind of evidence;
replace all its content. Start your companion from
[companion_template.py](companion_template.py): its figure code is the
format of the two required figures; fill what it marks `FILL`. In short:

1. **Summary.** The recommended method, the criteria table, the runners-up
   with their trade-off, open questions.
2. **The problem as defined.** The request, what the problem needs, the
   criteria as approved, every later change.
3. **Approach.** The phases (planned and used), the design, the batches and the rule behind each.
4. **The processing and the assignment.** What the processing does, its locked
   hash, the status of every assignment, how each criterion is computed from
   named peaks.
5. **Results.** The timeline and the Pareto front (both required), the
   chromatograms, the replicates.
6. **The model.** Its tier, equations, fitted parameters and uncertainty, the validation batch by batch against the declared tolerance, the range of validity.
7. **Decisions and deviations from the plan.**
8. **Limits and what was not explored.**
9. **Appendices.** The method card, provenance, how to reproduce.

Rules the template follows:

- A criterion is **met**, **not met**, or **not verified** (the campaign could
  not measure it, or the value lies within its replicate spread of the
  threshold).
- A difference within the replicate spread is a tie; say so.
- The best-so-far is the fastest method so far that meets every floor, every criterion verified.

## The two required figures

Both as `companion_template.py` draws them; look at your own figures
before you link them.

**The campaign timeline** (`companion_template.py` §2).
- x: campaign time in hours, from the start of S0 (the first journal entry) to the deadline (mark
  the deadline). Compress a long pause (an outage, a wait for the operator)
  and label it.
- Background: one shaded, labelled span per phase, from the `PHASE:` journal
  entries, including the phases without instrument time.
- Two panels on the time axis: the worst target pair's resolution, and the
  objective (the last target's retention time), each with its floors and any
  reference as lines. One point per injection of the mixture: filled where it
  meets the floors, open where not, grey where a criterion is not verified.
- For every batch injection, the model's prediction made before it ran, as a
  cross with its ±1σ bar. Mark the batches.
- The best-so-far as a black step line in the objective's panel.
- Below the axis: the numbered decisions (section 7) at their times.
- Several objectives or channels: one panel each, sharing the time axis.

**The Pareto front** (`companion_template.py` §3). Critical resolution
against the last peak's time:
- every measured injection of the mixture, probes included, coloured by phase; open where the resolution is not verified;
- the model's predicted front with its uncertainty, and the candidate cloud
  it came from;
- the chosen method marked; the floors and any reference as lines.

The two axes mean the same for the model and the measurements: the same
pairs, the same Rs. If they cannot, say so in the caption.

**The model's errors, batch by batch** (`companion_template.py` §5),
recommended for any campaign with a model: each batch measured against the
model's prediction made before it ran, in the criteria and in each target's
retention time, and in units of the predicted σ.

## The companion

`report/companion.py`, a jupytext percent file (it runs as a script and
opens as a notebook). It reads your result files and the raw traces from
Tiled by run uid, and rebuilds every figure and table in the report; each
caption names the section that made it. The detail that does not fit the
report lives here: every injection, the fits and residuals, the selection
code.

Your operator runs it outside your container, on the campaign's export (`gc-agent
export`): as a script from `report/`, or cell by cell as a notebook. The
export holds the measurements in one file and has no Tiled. So the
companion, and everything it imports from `analysis/`:
- reads the measurements only through `injections()` and `trace()`
  (`tools/tiled.md`), which find them here and in the export; never through
  `read_only_client()` or its own `from_uri`, which work only here;
- finds the campaign folder as `$LAB_AGENT_GATE_CAMPAIGN_DIR`, else the
  folder above the current one; never from `__file__` (a notebook has none)
  and never as a `/scratch/...` path;
- saves each figure and leaves it open: no `matplotlib.use("Agg")`, no
  `plt.close()`, so the notebook shows it.
