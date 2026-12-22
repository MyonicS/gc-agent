# ADR-0022: The lab PC: one lab folder, the `gc-agent` command, settings edited by people

Accepted 2026-11-17.

Point 2's layout changed 2026-11-18 by ADR-0023: the settings (`lab.yaml`,
`models.toml`, `setups/`) are in `settings/`, a git repository of their own,
and take effect only at `up`, from a saved copy.

Point 3 changed 2026-11-19 by ADR-0024: the page may write the
settings files, if `lab.yaml` allows it; it still never commits, and `up`
is still typed.

## Decision

1. **Nothing on the lab PC holds the Docker socket.** Containers are
   started, stopped and rebuilt only by the `gc-agent` command line, typed
   at the lab PC by a person (`deployment/gc-agent`: the Python as that
   person, `sudo docker` for Docker alone). No service, the page included,
   can start or change a container.
2. **One lab folder, `/srv/gc-agent`** (or `$GC_AGENT_LAB`), owned by the
   operator's account, holds everything specific to the lab: the settings
   (`lab.yaml`, `models.toml`, `setups/`), `secrets/`, each setup's data
   (`data/<setup>/`), the archive, the backups, the page's sockets. The
   containers bind its folders at the same paths; nothing reads `~`.
3. **Settings are files edited and committed by people.** Git tracks only
   the three settings. The page reads them and never writes them (4b): no
   forms, no editor, no commit by the backend. `gc-agent up` refuses a
   setup whose settings aren't committed, unless `--dev`, and records the
   settings commit and the code it started.
4. **`up` is the one command for a first start and for a change** (no
   `apply`): it checks every file through the loaders, builds the images
   it lacks, writes the setup's project into `data/<setup>/compose/` (the
   compose files from the same commit as the images, and the env file) and
   starts it. Refused while a plan runs, before the build and again after.
5. **A setup runs a commit.** Images are built from `git archive` of the
   setup's `code:` or `HEAD`: one image from wheels for every service (plus
   gc-sim for the simulated GC), so nothing but the packages' code and
   declared data reaches it. `--dev` builds the working tree, marked "dev
   build" everywhere, and is refused on a pinned setup.
6. **What the instance files held is derived or moved.** `setup.yaml` names
   its GC server from a short list (`gc_server`), its Tiled (`own`, or an
   external one's URL and node) and its code; the hosts the agent must not
   reach are derived from the setup, never typed; `lab.yaml` holds the
   page, the notifier and the rates.
7. **A fresh start and a backup are commands, not procedures.**
   `fresh-start` renames the data folder into the archive (the old Tiled
   keys with it), keeps the hints you choose, has the GC server archive
   every method but the templates, and checks the result into
   `ABOUT.json`: loud, not blocking. The acceptance checks need pi, which
   starts with the first campaign, so `gc-agent acceptance` records them
   then. `backup` stops the whole setup, packs its data folder and a git
   bundle of the settings, and starts it again as it was.

## Why

- **The Docker socket is root on the lab PC.** A page or service holding it
  would put a web server's bugs one step from root on a PC that drives
  instruments. Typing a command at the lab PC is
  the trust an SSH key already gives.
- **Files and git are the simplest settings editor that works** (the
  operator asked for the simplest): VS Code over SSH, a diff, a history, a
  name on every change. A form per loader, an editor in the page, or a
  backend that commits each bring their own trouble; two writers in one
  working folder is the worst of them.
- **Refusing uncommitted settings** makes "what ran" a commit, which a
  paper can cite; `--dev` keeps development quick without hiding that it
  was a dev build.
- **`git archive` and wheels** replace a build of the working tree with a
  denylist: a file with results can't reach the agent's image by being
  forgotten in a list.
- **The fresh start as a rename** is instant and deletes nothing; the
  check, not the command, says whether the period is clean, so a step a
  server can't do is still recorded honestly.
- **The end check found** that an image from the working tree was taken for
  a Dockerfile by `docker build -` (fixed: the dev tar starts with a global
  header, as `git archive`'s does), and that a new period has no pi to
  check (hence `gc-agent acceptance`).

## Costs

- **Every change to a running setup is typed at the lab PC.** The page can
  show the line to copy, not run it.
- **People commit.** A lab that forgets to commit gets `up` refused, which
  is the point, and sometimes a nuisance.
- **The lab folder belongs to one account** (uid 1000 on this PC, matching
  the images' `agent`). A lab whose operator has another uid needs a
  service account.
- **Images per commit** take disk; old ones are removed by hand
  (`docker image prune`).
- **`up` rebuilds a dev build every time,** which takes minutes.
- **The acceptance checks of a new period** wait for its first campaign
  and `gc-agent acceptance`; until then `status` shows the check red.

## Not chosen

- **A service with the Docker socket** behind the page's buttons, or a
  container per plan started by one.
- **Settings forms** made from the loaders, or by hand, and **a text
  editor in the page**.
- **The page committing settings.**
- **`apply` beside `up`**: it was only "after an edit" versus
  "the first time".
- **Worktrees and `CODE_REF`** for pinned code, and
  **`build.sh` with a denylist**.
- **A command or page for a new setup**: copied from the
  example by hand, and `doctor` says what doesn't answer.
- **Deleting the old Tiled keys** at a fresh start: they fit
  only the archived Tiled, so they go with it.
