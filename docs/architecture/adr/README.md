# Architecture decision records

One file per decision that is hard to reverse: what was decided, why, what
it costs, and what was not chosen. Everyday decisions that are easy to
change don't need one.

## The shape

```markdown
# ADR-NNNN: <the decision, as a sentence>

Accepted <date>. <For any part not built yet: "not built yet".>

## Decision
## Why
## Costs
## Not chosen
```

- **The header line** carries the date of the decision and its state. A
  later decision folded in carries its own date there.
- **Decision** says what holds, in numbered points.
- **Why** gives the reasons, with the measurements and tests behind them.
- **Costs** says what the decision makes harder. Keep this section honest:
  it is what a later maintainer most needs.
- **Not chosen** lists the alternatives and why each lost.

## The rules

- **Append-only.** A decision is not rewritten: a new ADR supersedes it, and
  the old one's header line says so.
- **Numbers are kept**, so that every citation in code and docs stays valid.
  Some are missing: 0006 to 0009 were about parts that GC-agent no longer has.
- **Older than the repository.** 0001 to 0017 were made in GC-agent's
  predecessor, for the same instruments, and are stated here as they hold in
  GC-agent.

## Index

| ADR | Decision | State |
|---|---|---|
| [0001](0001-uv-workspace.md) | One uv workspace as the source of truth | built |
| [0002](0002-gc-chromatogram-data-path.md) | GC raw data: the device writes it to Tiled, the event carries a reference | built |
| [0003](0003-gc-method-generation.md) | GC methods are made by editing a template file, within limits from a file | built |
| [0004](0004-gc-raw-storage-dual-layout.md) | Raw traces in two layouts, read through one path; the method chosen per injection | built |
| [0005](0005-gc-carrier-template-family.md) | Carrier editing: one template per control mode, edits within the mode only | built |
| [0010](0010-pressure-in-bar-above-the-method-xml.md) | Pressure in bar everywhere above the method XML | built |
| [0011](0011-gc-server-off-the-gc-pc.md) | Our GC servers run on the lab PC, not on the GC PCs | built |
| [0012](0012-setup-is-the-unit-of-configuration.md) | A setup is the unit of configuration; plans are reviewed modules | built |
| [0013](0013-limits-in-the-hardware-plans-in-plain-bluesky.md) | Limits live in the hardware; plans are plain Bluesky | built; the IOC not yet |
| [0014](0014-molsieve-window-rule.md) | The on-line GC's molsieve window: a signed CO₂-front table, enforced by the GC server and by GC-agent | built; the simulated GC uses it |
| [0015](0015-simulated-gc-behind-the-server-api.md) | A simulated GC behind the GC server's API | built |
| [0016](0016-the-proxy-owns-the-model-list.md) | The model proxy owns the model list and refuses unlisted models | built |
| [0017](0017-the-agent-processes-and-models.md) | The agent processes its chromatograms and chooses methods with its own model | built |
| [0018](0018-each-run-in-its-own-process.md) | Each run in its own process, started and watched by the setup's runner | built |
| [0019](0019-the-gateway-in-a-container.md) | The gateway in a container, and the lab network as the trusted zone | built |
| [0020](0020-pi-in-rpc-mode-behind-pi-bridge.md) | pi in RPC mode behind pi-bridge, and every chat a client of it | built |
| [0021](0021-the-browser-as-the-operators-interface.md) | The browser as the operator's interface, in the trusted zone | built; the login service not yet |
| [0022](0022-the-box-one-lab-folder-and-the-gc-agent-command.md) | The lab PC: one lab folder, the `gc-agent` command, settings edited by people | built; the settings' folder changed by 0023 |
| [0023](0023-settings-take-effect-by-switching-to-a-saved-copy.md) | Settings take effect only at `up`, by switching to a saved copy | built |
| [0024](0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md) | Settings edited in the page, committed and put into effect at the lab PC | built (off unless `page.edit_settings`) |
