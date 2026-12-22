# ADR-0012: A setup is the unit of configuration; plans are reviewed modules

Accepted 2026-10-08. The lab folder: 2026-11-12 (ADR-0022). Limits and plans in
plain Bluesky: ADR-0013.

## Decision

1. **A setup is a folder, `setups/<setup>/`,** that describes one instrument:
   - `setup.yaml`, the manifest (schema 2): its name, description, operator,
     its GC (the device, the agent's instrument skill, the expected time of
     one injection), its devices, the safe value of every device that can
     be set (`safe_state`), the checks every GC method must pass (`checks`,
     ADR-0014), the plans it offers and the strategies the agent may use;
   - one device file per piece of hardware, which names its class from a
     short list of allowed classes (`instrument/devices.py`: `GCDetector`,
     `MassFlowController`), never an import path;
   - `limits.json`, the GC's method limits and the numbers its checks need;
   - `gc/`, the agent's skill for this instrument.
2. **The manifest is loaded strictly; a doubt refuses the whole setup.** An
   unknown key, a missing file, a device without a safe value, a class not
   on the list, a check not on its list or one that can't run, or a plan the
   registry lacks: each refuses the setup's runs. The safe path reads only
   the devices and their safe values, so a setup that refuses every run can
   still have its gas closed. `interlocks` is reserved and refused by name.
3. **Where the setups live.** In the lab folder,
   `/srv/gc-agent/settings/setups/<setup>/`, edited and committed to the lab
   folder's git by people (ADR-0022; from the page, if the lab allows it: ADR-0024). The repo's `setups/` holds the examples and the demo
   (`gc-agent init` copies sim-gc).
4. **What belongs to the host is never in the setup:** paths, addresses,
   keys, the current campaign: `lab.yaml` and `secrets/` in the lab folder.
   `setup.yaml` names its GC
   server from a short list, its Tiled and its code, never a path or a
   key. Keys that depend on
   the host, the campaign or the run (Tiled, the data folder, the vial) are
   applied to a device when it is loaded, not written in its file.
5. **Each setup runs on its own.** One gateway, one runner (ADR-0018), one
   kill switch, one state directory and, on the lab PC, one compose project per
   setup. Two setups share the host, the model proxy's upstream and nothing
   else at run time. A campaign belongs to one setup.
6. **Plans are reviewed Python, one module each** (`lab_agent_gate/plans/`).
   A registry finds them, so adding a plan is one file plus its name in the
   manifests that offer it. A plan declares its name, its `Config`, an
   example and the methods it uses, and its `run()` says what the
   experiment is (ADR-0013). `plan list` and `plan describe` are made from
   the code, never written by hand. No plans in YAML, and the agent doesn't
   compose stages.

## Why

- **Adding a setup, or a plan, should be a few reviewed files**, not edits in
  ten places. When one instrument was spread over a folder of knowledge,
  host config files and environment variables, a missing line could silently
  drop a safety step.
- **Strict loading** turns a wrong or missing file into a refusal, never into
  a setup that runs with less protection than it seems to have.
- **Allowed classes, not import paths,** because people outside the code's
  review write these files on the lab PC, and a file that can name any import path is a way to run any
  code. The same holds for checks: their code ships with GC-agent, the
  setup only names them.
- **The lab folder** keeps everything specific to a lab out of the repo, so
  an update never touches a lab's settings and the settings have their own
  history.
- **One gateway per setup,** because one shared gateway would share a kill
  switch, a guard, an audit and a lock across instruments that have nothing
  to do with each other; a bug or a restart would stop both.
- **Plans as reviewed code,** because anything that moves hardware should be
  code someone has read, not a small interpreter of our own.

## Costs

- One container stack per setup doubles the memory and CPU the agents use.
- The manifest's strictness has to be kept up: every new key needs the
  loader, its refusal and a test.
- A setup changes through a commit in the lab folder and `gc-agent up`,
  typed at the lab PC (ADR-0022).

## Not chosen

- **One gateway serving several setups:** see "Why".
- **A setup described only by environment variables:** the hardware
  description would be unreviewed host config.
- **Plans defined in YAML, or composed by the agent from stages:** every
  step's safety would depend on an interpreter of our own.
- **bluesky-queueserver:** its ideas are borrowed (a namespace of plans,
  schemas from type hints, allow-lists), but the server would duplicate the
  gateway's checks and add a queue we don't want.
- **A copy of the code per setup:** the copies would drift apart.
- **A registry of device classes, or happi:** a short fixed list does the
  job for a handful of devices, with a strict loader.
