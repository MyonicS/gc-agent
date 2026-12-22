# ADR-0001: One uv workspace as the source of truth

Accepted 2026-07-08.

## Decision

1. **The repo is one uv workspace with a virtual root** (`package = false`
   in the root `pyproject.toml`). Every package sits directly under
   `packages/`, one name for its folder, package, import and command: `gc-automation`, `gc-ophyd`, `gc-sim`,
   `gc-dash`, `lab-agent-gate`, `ophyd-opc-devices`.
2. **One lock, one environment.** The root `uv.lock` resolves every member;
   `uv sync --all-packages` makes one environment. A member depends on
   another through a `workspace = true` source, never through a git URL.
3. **Python 3.13** for the whole workspace.
4. **uv only**: `uv sync`, `uv run`, `uv lock`. No pip.

## Why

- **Code shared between packages without publishing it.** Before, sharing a
  package meant a git URL to another repo, once with an access token in it.
- **One environment** means an edit to a device is picked up by everything
  that uses it, with no reinstall, and the RunEngine runs from inside the
  repo.
- **One lock** means every package is tested against the same versions.

## Costs

- A version conflict in one member is a conflict for all. Until
  2026-12-22 that was the `click` and `rich` pins in the root
  `pyproject.toml`, both forced by `openopc2` (ADR-0004); they went with it.
- A member that must also be deployable on its own (`gc-automation`, a GC
  server for any client) has to keep its runtime dependencies to itself:
  none on another member.

## Not chosen

- **Independent projects, each with its own lock:** sharing code needs
  publishing or git URLs, and there is no single environment to run the
  RunEngine in.
- **A root that is itself a package:** the root only coordinates the
  members; there is nothing for it to hold.
