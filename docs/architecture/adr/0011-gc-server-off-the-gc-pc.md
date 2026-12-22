# ADR-0011: Our GC servers run on the lab PC, not on the GC PCs

Accepted 2026-10-07 for the liquid GC, 2026-10-20 for the on-line GC (Bran) too. As containers on
the lab PC, with the shares as the host's fstab mounts: 2026-11-18.

## Decision

1. **Our ChemStation server (`gc-automation`) runs on the lab PC, not on
   the GC PC.** The GC PC runs only ChemStation and the `gc_talk.mac` macro.
   It shares three folders (command, data, methods) over SMB to one
   dedicated Windows account with rights on those
   folders only.
2. **The server maps paths, nothing else changes.** `GC_PATH_MAP` pairs each
   folder as ChemStation names it with where the server sees it. Commands to
   ChemStation, the requests, the device file, `GC_METHOD_DIR` and the
   reported `data_path` keep ChemStation's names; only the server's own file
   access is mapped. A data folder outside the mapped ones is refused (422).
   Without a map, the server behaves as if it ran on the GC PC.
3. **On the lab PC, each GC server is a service of its setup's compose
   project**, `gc-server`, from the same image, on the setup's network with
   no port on the host. Its compose file ships with `gc-automation`
   (`packages/gc-automation/compose.yaml`), and `up` adds it for a setup
   with `gc_server: chemstation:`. That block in `setup.yaml` names the GC
   PC, where the host mounts its three folders and ChemStation's names for
   them, the start timeout and the vials; `up` derives `GC_PATH_MAP` and the
   rest, and the limits file is the setup's `limits.json` in effect.
4. **The shares stay the host's `/etc/fstab` mounts**, set up by hand, a lab
   step (2026-11-18): each is bound into the server's container
   (`propagation: rslave`, for systemd's automount), and the server refuses
   to start unless each is an SMB mount (`GC_REQUIRE_CIFS`,
   `gc_automation/serve.py`). The host keeps the folders, so the methods are
   backed up from it as before.
5. **The agent never reaches a GC server.** The setup's gateway and its
   runs do; the agent's network has no route to the server or the GC PC,
   and the sandbox check confirms the GC PC's SMB port.
6. **One server per instrument, ever.** An old install on a GC PC never runs
   at the same time: both would drive one ChemStation, and each server's
   "one run at a time" covers only its own runs. There is no Windows
   fallback (decided 2026-11-12).

## Why

- **The liquid GC's PC runs Windows 7.** Python 3.8 is the last official
  release for it; the server needs 3.10 or later (fastapi, uvicorn,
  chromstream), and uv is built for Windows 10 and later. Unofficial builds
  exist, but compiled dependencies (pydantic-core among them) are built
  with toolchains that no longer support Windows 7.
- **Bran's PC runs Windows 10, and the server moved anyway.** An update there
  needed a wheelhouse built on Windows and a USB stick, so the PC ran older
  code than the repo, and its limits file was edited by hand on the PC. On
  the lab PC an update is the same as for everything else, and the server
  reads the setup's limits file, the same file GC-agent's checks read
  (ADR-0014).
- **Where a GC server runs is the server's business:** GC-agent needs only its address and its API. Running
  ours on the lab PC is our preference, not a requirement for another lab.

## Costs

- The GC PC shares three folders over SMB, on the liquid GC's side from an
  unsupported OS. Kept small: one account with rights on those folders
  only, and on the liquid GC's PC a firewall that admits SMB from the lab PC
  only. Bran's PC already shares a folder to everyone with SMB open, so
  there the account's rights and password are what guard the new shares.
- The server depends on the shares. It refuses to start without them; a
  share that drops during a run shows as bridge errors, and the run ends in
  `error`.
- Upgrading the liquid GC's PC to Windows 10 would allow an install there;
  the path map would then be unused. It depends on the ChemStation and
  driver version (GC drivers A.02.05) and on IT.

## Not chosen

- **The shares as Docker CIFS volumes** (the `local` volume driver): nothing by hand on the host, but the host would no
  longer see the folders, so the `rsync` of the methods and anything else
  reading `/mnt/<gc>` would break, and the GC's methods would need a copy
  from a container first.
- **Unofficial Python 3.10+ for Windows 7, with pip:** unofficial binaries
  on a lab PC, and the compiled dependencies would likely not load.
- **Official Python 3.8, with the code rewritten for it:** old fastapi and
  pydantic, about 60 type annotations to change, no chromstream (parsing
  would move to Linux anyway), and the same risk with compiled
  dependencies.
- **Upgrading the PC to Windows 10:** the clean fix, but not ours to decide.
