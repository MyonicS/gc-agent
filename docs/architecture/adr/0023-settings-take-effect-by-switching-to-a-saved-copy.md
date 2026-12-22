# ADR-0023: Settings take effect only at `up`, by switching to a saved copy

Accepted 2026-11-17, with the settings in a folder of their own (2026-11-18).
Changes ADR-0022's layout of the lab folder (its point 2); the rest of ADR-0022
holds.

## Decision

1. **A setup's services read a saved copy of the settings, never the files
   people edit.** `gc-agent up` puts the committed settings into
   `data/<setup>/settings/<commit>/` (`git archive`: `lab.yaml`,
   `models.toml`, the setup's folder, and `copy.json` saying what it is),
   writes `in_effect.json` beside it and swaps the link `current` to it in
   one rename. With `--dev` the copy is the working files, named
   `dev-<hash of them>`. The gateway, the runner, the watchdog and gc-sim
   bind the copies read only and read `current` through `GC_AGENT_SETTINGS`;
   each process resolves it once, at its start.
2. **Putting settings into effect is one function without Docker**
   (`deploy.take_effect`: `up`'s refusals, then `settings.put_into_effect`).
   Today only `up` calls it; a later "apply" in the page could call the same
   function.
3. **A new copy restarts what reads it, and nothing else.** When the copy
   changes, `up` stops the gateway and the runner before the swap and starts
   them after. The agent's container binds its copy's setup folder by name
   (`GC_AGENT_SETUP_COPY`), never `current`, and never sees `lab.yaml`,
   `models.toml` or `in_effect.json`, so a new copy recreates it and pi
   starts on the new text. An `up` that changes only settings builds
   nothing and takes seconds. `kill --engage` on the host makes the devices
   safe from the copy in effect.
4. **The settings live in `settings/`, a git repository of their own**
   (`/srv/gc-agent/settings/`: `lab.yaml`, `models.toml`, `setups/`). The
   rest of the lab folder (`secrets/`, `data/`, `archive/`, `backups/`) is
   outside it. The page binds `settings/` read only, its `.git` covered, and
   each setup's copies read only; it shows each file against the copy in
   effect, the loaders' verdict and the diff, and never writes.
5. **Every run records the code and the settings it ran on:**
   `gc_agent_code` (the image's commit, or `dev`), `gc_agent_settings` (the
   copy's commit, or its `dev-` name) and, for a dev build or dev settings,
   `gc_agent_dev`, in the run's start document in Tiled, its `RE.md` and
   its sidecar.
6. **A dev image is reused while its code hasn't changed:** `gc-agent:dev`
   carries a label with the hash of the dev build's files
   (`gc-agent.dev-context`), and `up --dev` builds again only when it
   differs.

## Why

- **Edits took effect without `up`.** The
  services bound the lab folder's settings live: the gateway loaded them at
  its start, the runner at each plan, the limits at each check. A file
  saved in VS Code could reach the next plan without a commit, so "what
  ran" wasn't a commit and couldn't be cited. A copy per commit, swapped
  only by `up`, makes every run's settings one commit, stamped on the run.
- **A bind can't follow a link that changes**, so the agent's bind names
  the copy; recreating its container is how a new copy reaches pi, which
  reads its `gc/` text only at its start anyway.
- **A single-file bind goes stale** when the file is replaced (a `git
  checkout`, a `git pull`, an editor saving by rename). The page needs
  `lab.yaml` and `models.toml` live, and their folder was the lab folder,
  which holds `secrets/`. Their own folder can be bound whole.
- **One Docker-free function** keeps open a later "apply" in the page
  without a service holding the Docker socket (ADR-0022, point 1).
- **Stamps on every run** answer "which settings, which code" from the data
  alone, years later, without the lab PC's logs.
- **The end check (2026-11-18)** showed it working: a saved edit reached the
  page within seconds and the gateway not at all; its commit and `up` took
  seconds, made a second copy, recreated the agent and restarted the
  gateway and the runner, and left every other service running. It also
  found that `up` read `HEAD` twice, so a commit during its build named
  images never built; `up` now decides the code once, at its start.

## Costs

- **Every change needs `up`**, typed in a terminal on the lab PC: seconds
  for settings only, refused while a plan runs.
- **A settings-only `up` restarts pi.** The chat goes on in the same
  session, but a turn under way is cut. A later "apply" in the page would
  reach the agent only at its next restart.
- **The copies stay on disk** (small text files), one per commit put into
  effect; a fresh start archives them with the data folder, and a backup
  packs them.
- **A lab folder with its settings at the top is refused** by every
  command, with the lines that move it (`lab.old_layout`).
- **The page's verdict leaves out the check that each backend has its key
  file** (the page holds no keys); `gc-agent doctor` makes it.

## Not chosen

- **Live binds of the settings**, as before: an edit takes effect whenever
  a process next happens to load it.
- **A second link folder for the agent**, swapped like `current`: a bind
  resolves its source once, so the agent would not see the swap anyway.
- **Reloading the gateway and the runner on a signal** instead of
  restarting them: safety code that reloads its limits mid-life is harder
  to get right than a restart that takes a second.
- **The lab folder bound into the page with covers** over `secrets/`,
  `backups/` and `data/`: a list of what to hide, which a new folder could
  slip past.
- **`lab.yaml` and `models.toml` shown only as in effect**: the page could
  not say that they changed since `up`.
