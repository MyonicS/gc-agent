# ADR-0024: Settings edited in the page, committed and put into effect at the lab PC

Accepted 2026-11-19. Changes ADR-0022's point 3 ("the page reads them and never
writes them"); keeps its points 1 and 4 and ADR-0023 as they are.

## Decision

1. **The page may write the settings files**, when `lab.yaml`'s
   `page.edit_settings` is true, and only for an admin: as text (an editor)
   and as a form (VS Code's Settings UI as the model). A save is refused
   unless the loaders accept the text, and unless the file is still the one
   the edit started from. Off by default.
2. **The page never commits.** Its container sees the settings folder's
   `.git` covered by an empty tmpfs, as before. It gives the git lines to
   copy: the diff, and the commit with a message typed in the page (an
   empty box asking "Why did you change this?"; the line can't be copied
   until there is one). The commit is made by whoever types it, under their
   git name.
3. **The page never puts settings into effect.** `gc-agent up`, typed at
   the lab PC, stays the only way (ADR-0022, point 4). The page shows the
   line to copy: the setup's `up` for its files, `gc-agent up` (every
   setup) for `lab.yaml` and `models.toml`.

## Why

- **Editing is where the page helps**: a field with its help, a check as
  you type, the problem under the field it names. Committing and applying
  are one paste each for someone already at a terminal.
- **A writable `.git` is a way into the operator's account.** Git runs what
  `.git` names (hooks, `core.fsmonitor`, filters, another config through
  `commondir`), and `gc-agent up`, the backup and anyone looking run git in
  that folder, as the operator, before typing the sudo password. Covering
  `config` and `hooks` alone leaves the other doors.
- **Applying from the page needs Docker or a redesign.** Anything holding
  the Docker socket is root on the lab PC (ADR-0022). A Docker-free apply
  (services reloading from `current`, the models read from the copy) is
  possible but touches the runner and the safety settings; and the device
  limits, `safe_state` and `limits.json` are the last line where the gas
  control PC has no limits of its own. A person at the lab PC, who sees the diff
  and runs `up`, keeps that path as it is.
- **Admins apply settings anyway**: whoever changes them knows how.

## Costs

- **Three steps for a change**: save in the page, paste the commit line,
  paste `up`.
- **A page taken over could still write settings files** (with
  `edit_settings` on). They take effect only after someone commits them,
  with `git diff` one line above the commit.
- **The reason is quoted for the shell by the page** (single quotes, line
  breaks and control characters made spaces: `logic/editing.ts`); a bug
  there is a line pasted into a terminal.

## Not chosen

- **The page commits** (`.git` writable): see Why.
- **An Apply button through a root-owned helper** (sudoers, `docker
  compose`): a new password-free path to root, guarded only by our code.
- **A Docker-free Apply for "operational" settings** (descriptions, models,
  rates), the safety settings kept to `up`: possible later, its own step.
- **`up` committing with a note the page left**: the commit line in the
  page is as short, and needs nothing new in `up`.
