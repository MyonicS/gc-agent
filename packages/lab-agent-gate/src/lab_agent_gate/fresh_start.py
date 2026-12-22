"""`gc-agent fresh-start <setup> <name>`: a clean period on one setup, for a
blind campaign.

What happens, in this order, once you have typed the setup's name:

1. **Stop** the setup (`down`).
2. **The data folder moves** to ``archive/<setup>/<date>-<name>/`` (a
   rename: instant, nothing deleted), and an empty one takes its place.
   **The old Tiled keys move too**, into the archived folder beside the old
   Tiled's ``server.env``: they fit only that server, and the key job stops
   `up` on a key the server refuses. The own Tiled starts on empty storage,
   the key job makes new keys, the audit log starts a new chain.
3. **Hints:** the ones you keep are copied into the new ``scratch/hints/``,
   with the index's lines for them; ``hints/proposed/`` is never kept.
4. **Start** the setup (`up`, with its refusals).
5. **The GC's methods:** every method but ``gc.templates:`` moves into an
   archive subfolder on the GC server (``POST /methods/archive``), called
   from inside the setup's gateway container (``gc-agent fresh-start-here``),
   never through the agent's routes. A server without the route: a step by
   hand, and the check confirms it.
6. **The check**, saved in the new ``state/ABOUT.json`` (``Lab.about_file``): no earlier campaign's
   name in what the agent can read (scratch, exchange, the journal, the
   audit log), the method list shows only the templates, Tiled has no nodes
   but the key job's empty ``_key_check``. **A failed check is loud, not
   blocking:** printed red, in ``ABOUT.json``, shown by `status`.
7. **The acceptance checks** can't run yet: with no campaign the bridge
   doesn't start pi, and several checks need it. Their line says "not yet" and counts as red until
   ``gc-agent acceptance <setup>``, run once the first campaign has
   started, writes their result into ``ABOUT.json``'s check.

**Refused** (safety code: test_fresh_start.py), before anything changes: a
setup the loaders refuse; an external Tiled (the lab's Tiled keeps other
groups' data: a new node is made by hand there); no ``gc.templates:``; the
kill switch engaged (it lives in ``data/<setup>/state/``, so the move would
quietly release it); a setup running a dev build; uncommitted settings; a
plan running; a name that isn't one folder name; an archived folder of that
name already there.
"""

from __future__ import annotations

import getpass
import json
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import deploy, gc_agent, images, settings
from ._files import write_json
from .campaigns import CAMPAIGN_NAME
from .config import setup_state_dir
from .lab import Lab
from .safety.audit import AuditLog
from .safety.killswitch import KillSwitch

ABOUT = "ABOUT.json"
INDEX = "INDEX.md"
KEY_CHECK = "_key_check"        # the key job's one empty container (deployment/tiled/make_keys.py)
SCANNED = ("scratch", "exchange", "state")      # what the agent reads, and its journal and audit
MIN_NAME = 6                    # shorter campaign names match too much to mean anything
ACCEPTANCE = images.REPO / "deployment" / "acceptance.sh"


class FreshStartError(Exception):
    pass


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---- refusals ---------------------------------------------------------------------------------

def archived_folder(here: Lab, setup: str, name: str, today: str | None = None) -> Path:
    return here.archive_dir / setup / f"{today or datetime.now().date().isoformat()}-{name}"


def refusals(setup: str, name: str) -> list[str]:
    """Why a fresh start of ``setup`` must not happen now; empty if it may.
    A setup the loaders refuse raises their error."""
    here = gc_agent.lab()
    s = deploy.check_files(setup)
    out = []
    if not CAMPAIGN_NAME.fullmatch(name):
        out.append(f"{name!r} can't name a folder: letters, digits, '.', '_' and '-'")
    elif archived_folder(here, setup, name).exists():
        out.append(f"{archived_folder(here, setup, name)} exists already: choose another name")
    if s.tiled.url is not None:
        out.append(f"{setup} writes to an external Tiled, which keeps other data besides: a fresh "
                   f"start needs the setup's own Tiled (on the lab's, its owner makes a new node)")
    if not s.gc.templates:
        out.append(f"{setup} has no gc.templates: in setup.yaml: name the methods the agent starts "
                   f"from, and commit it")
    kill = KillSwitch(setup_state_dir(setup, here) / "KILL")
    if kill.is_engaged():
        out.append(f"{setup}'s kill switch is engaged (since {kill.since() or 'unknown'}): moving "
                   f"the data folder would release it. Clear it first (gc-agent kill {setup} "
                   f"--clear), after checking the setup")
    record = deploy.deployed(here, setup)
    if record and record.get("dev"):
        out.append(f"{setup} runs a dev build: start it from committed code first "
                   f"(gc-agent up {setup})")
    out += deploy.refusals(setup, dev=False)        # uncommitted settings, a plan running
    return out


# ---- earlier campaigns, and the hints ---------------------------------------------------------

def earlier_names(here: Lab, setup: str) -> set[str]:
    """Every campaign's name the setup has had: in its data folder and in every
    archived one. A campaign's record, its folder, its chats' folder, and the
    folder of its runs: a plan's config may name a campaign that has no
    record (one run from the command line)."""
    names: set[str] = set()
    folders = [here.data(setup), *sorted((here.archive_dir / setup).glob("*"))]
    for folder in folders:
        names |= {p.stem for p in (folder / "state" / "campaigns").glob("*.json")}
        for sub in ("campaigns", "sessions"):
            names |= {p.name for p in (folder / "scratch" / sub).glob("*") if p.is_dir()}
        names |= {p.name for p in (folder / "exchange" / "runs").glob("*") if p.is_dir()}
    return {n for n in names if len(n) >= MIN_NAME and CAMPAIGN_NAME.fullmatch(n)}


@dataclass
class Hint:
    file: str
    index_lines: list[str] = field(default_factory=list)   # the index's lines that name it
    names: list[str] = field(default_factory=list)         # earlier campaigns it names


def hints_in(folder: Path, names: set[str]) -> list[Hint]:
    """The hints in ``folder`` (a scratch's ``hints/``): each file at its top,
    but the index. Folders (``proposed/``, the agent's drafts) are never hints."""
    if not folder.is_dir():
        return []
    index = folder / INDEX
    lines = index.read_text(errors="replace").splitlines() if index.is_file() else []
    out = []
    for p in sorted(folder.iterdir()):
        if p.name == INDEX or not p.is_file() or p.is_symlink():
            continue
        text = p.name + "\n" + p.read_text(errors="replace")
        out.append(Hint(p.name, [line for line in lines if p.name in line],
                        sorted(n for n in names if n in text)))
    return out


def read_keep_file(path: Path, hints: list[Hint]) -> list[str]:
    """``--keep <file>``: one hint's file name per line; blank lines and ``#``
    lines skipped. A name that isn't a hint refuses the whole list."""
    wanted = [line.strip() for line in path.read_text().splitlines()
              if line.strip() and not line.strip().startswith("#")]
    known = {h.file for h in hints}
    unknown = [w for w in wanted if w not in known]
    if unknown:
        raise FreshStartError(f"{path} names hints that aren't there: {unknown}")
    return [h.file for h in hints if h.file in wanted]


def choose_hints(hints: list[Hint], ask: Callable[[str], str],
                 say: Callable[[str], None]) -> list[str]:
    """Keep or drop each hint, at the terminal."""
    kept = []
    for h in hints:
        say(f"\n{h.file}")
        for line in h.index_lines:
            say(f"  index: {line.strip()}")
        if h.names:
            say(f"  NAMES AN EARLIER CAMPAIGN: {', '.join(h.names)}")
        while True:
            answer = ask("  keep or drop? [k/d] ").strip().lower()
            if answer in ("k", "keep", "d", "drop"):
                break
        if answer.startswith("k"):
            kept.append(h.file)
    return kept


def copy_hints(old: Path, new: Path, kept: list[str]) -> None:
    """The kept hints into the new ``scratch/hints/``, and an index of the old
    one's lines that name no dropped hint."""
    if not kept:
        return
    new.mkdir(parents=True, exist_ok=True)
    for name in kept:
        shutil.copy2(old / name, new / name)
    index = old / INDEX
    if index.is_file():
        dropped = [p.name for p in old.iterdir() if p.is_file() and p.name != INDEX
                   and p.name not in kept]
        lines = [line for line in index.read_text(errors="replace").splitlines(keepends=True)
                 if not any(d in line for d in dropped)]
        (new / INDEX).write_text("".join(lines))


# ---- the check --------------------------------------------------------------------------------

def scan(root: Path, names: set[str]) -> list[str]:
    """Where an earlier campaign's name is in what the agent can read under
    the setup's data folder: ``<path>:<line>: <name>``, or the path itself."""
    found = []
    for top in SCANNED:
        for p in sorted((root / top).rglob("*")):
            rel = p.relative_to(root)
            for n in sorted(names):
                if n in str(rel):
                    found.append(f"{rel}: its path names {n}")
            if not p.is_file() or p.is_symlink():
                continue
            data = p.read_bytes()
            for n in sorted(names):
                at = data.find(n.encode())
                if at >= 0:
                    line = data.count(b"\n", 0, at) + 1
                    found.append(f"{rel}:{line}: names {n}")
    return found


def in_gateway(here: Lab, setup: str, label: str, docker: list[str]) -> dict:
    """`gc-agent fresh-start-here` in the setup's gateway container: the
    methods archived, the method list and Tiled checked."""
    r = subprocess.run([*deploy.compose_command(here, setup, docker), "exec", "-T", "gateway",
                        "gc-agent", "fresh-start-here", setup, label],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return {"methods": None,
                "lines": [[False, f"the gateway's container doesn't answer, so neither the GC's "
                                  f"methods nor Tiled were done or checked: {r.stderr.strip()[-300:]}"]]}
    return json.loads(r.stdout)


ACCEPTANCE_LINE = "the agent's acceptance checks"     # how their line in the check begins


def pending_acceptance(setup: str) -> list:
    return [False, f"{ACCEPTANCE_LINE}: not yet, they need pi, which starts with the first "
                   f"campaign; then: gc-agent acceptance {setup}"]


def summed(lines: list) -> dict:
    return {"ok": all(ok for ok, _ in lines), "lines": lines,
            "failed": [text for ok, text in lines if not ok]}


def only_acceptance_pending(check_: dict) -> bool:
    return [t for t in check_["failed"] if not t.startswith(f"{ACCEPTANCE_LINE}: not yet")] == []


def check(here: Lab, setup: str, names: set[str], from_gateway: dict, accepted: list) -> dict:
    lines = list(from_gateway["lines"])
    found = scan(here.data(setup), names)
    if found:
        lines += [[False, f"an earlier campaign's name: {f}"] for f in found]
    else:
        lines.append([True, f"no earlier campaign's name in {', '.join(SCANNED)} "
                            f"({len(names)} names looked for)"])
    lines.append(accepted)
    return summed(lines)


# ---- the command ------------------------------------------------------------------------------

def fresh_start(setup: str, name: str, keep: Path | None = None,
                ask: Callable[[str], str] | None = None, say: Callable[[str], None] = print,
                docker: list[str] | None = None) -> dict:
    """The whole fresh start; returns ``ABOUT.json``. Raises FreshStartError
    for a refusal, before anything changes."""
    here = gc_agent.lab()
    ask = ask or input
    problems = refusals(setup, name)
    if problems:
        raise FreshStartError("\n".join(problems))
    s = gc_agent.setup_of(setup)
    data = here.data(setup)
    names = earlier_names(here, setup)
    hints = hints_in(data / "scratch" / "hints", names)
    target = archived_folder(here, setup, name)

    say(f"A fresh start of {setup}, named {name}:")
    say(f"  {setup} stops; {data} moves to {target}, with its Tiled keys;")
    say(f"  the GC server keeps only {', '.join(s.gc.templates)};")
    say(f"  {setup} starts on an empty data folder and an empty Tiled.")
    if keep is not None:
        kept = read_keep_file(keep, hints)
    elif hints:
        say(f"\nThe hints in {data / 'scratch' / 'hints'} (proposed/ is never kept):")
        kept = choose_hints(hints, ask, say)
    else:
        kept = []
    say(f"\nHints kept: {', '.join(kept) or 'none'}")
    if ask(f"Type the setup's name ({setup}) to go on: ").strip() != setup:
        raise FreshStartError("not confirmed: nothing was changed")

    docker = docker or images.docker_command()
    if (deploy.project_dir(here, setup) / "env").is_file():
        deploy.down(setup, docker)
    # asked again: the switch may have been engaged while you chose
    if KillSwitch(setup_state_dir(setup, here) / "KILL").is_engaged():
        raise FreshStartError(f"{setup}'s kill switch was engaged meanwhile: {setup} is stopped, "
                              f"nothing was moved")

    started_from = keys_to = None
    target.parent.mkdir(parents=True, exist_ok=True)
    if data.exists():
        data.rename(target)
        started_from = target
    keys = here.secrets_dir / "tiled" / setup
    if keys.exists():
        (target / "tiled").mkdir(mode=0o700, parents=True, exist_ok=True)
        keys.rename(target / "tiled" / "keys")
        keys_to = target / "tiled" / "keys"
    data.mkdir(parents=True)
    copy_hints(target / "scratch" / "hints", data / "scratch" / "hints", kept)

    about = {"name": name, "setup": setup, "started": _now(), "by": getpass.getuser(),
             "started_from": str(started_from) if started_from else None,
             "tiled_keys_moved_to": str(keys_to) if keys_to else None,
             "hints_kept": kept, "templates": list(s.gc.templates),
             "check": {"ok": False, "lines": [[False, "not run: the fresh start did not finish"]],
                       "failed": ["not run: the fresh start did not finish"]}}
    (data / "state").mkdir()
    write_json(here.about_file(setup), about)
    AuditLog(data / "state" / "audit.jsonl").append(
        "fresh_start", role="operator", args={"by": about["by"], "name": name,
                                              "hints_kept": len(kept)})
    try:
        deploy.up(setup, dev=False, docker=docker)
    except (deploy.DeployError, images.ImageError) as e:
        raise FreshStartError(f"{e}\nThe data folder was moved already ({target}); fix that, "
                              f"then `gc-agent up {setup}`. ABOUT.json says the check didn't run.") from None
    record = settings.read_in_effect(here, setup) or {}      # what `up` just put into effect
    about["code"], about["settings"] = record.get("code"), record.get("settings")

    from_gateway = in_gateway(here, setup, target.name, docker)
    about["methods"] = from_gateway.get("methods")
    about["check"] = check(here, setup, names, from_gateway, pending_acceptance(setup))
    write_json(here.about_file(setup), about)
    return about


# ---- in the gateway's container ---------------------------------------------------------------

def _gc_server_answers(url: str, wait_s: float) -> bool:
    import httpx

    deadline = time.monotonic() + wait_s
    while True:
        try:
            if httpx.get(f"{url.rstrip('/')}/health", timeout=5).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            return False
        time.sleep(2)


def archive_methods(cfg, label: str, wait_s: float = 60) -> tuple[dict | None, list]:
    """``POST /methods/archive`` with the setup's templates: (its answer, the line)."""
    import httpx

    from .instrument.methods import gc_device_config

    device = gc_device_config(cfg)
    url = device["base_url"]
    if not _gc_server_answers(url, wait_s):
        return None, [False, f"the GC server at {url} doesn't answer: its methods weren't archived"]
    body = {"keep": list(cfg.setup.gc.templates), "label": label}
    if device.get("method_dir"):
        body["method_dir"] = device["method_dir"]
    r = httpx.post(f"{url.rstrip('/')}/methods/archive", json=body, timeout=120)
    if r.status_code in (404, 405):
        return {"by_hand": True}, [True, f"the GC server has no archive route: move every method "
                                         f"but the templates into a subfolder by hand (the method "
                                         f"list's line below says what is left)"]
    if r.status_code != 200:
        return None, [False, f"the GC server refused to archive the methods ({r.status_code}): "
                             f"{r.text[:300]}"]
    result = r.json()
    return result, [True, f"GC methods: {len(result['archived'])} archived into "
                          f"{result['folder']}, the templates kept"]


def method_list_line(cfg) -> list:
    from .instrument.methods import list_methods

    names = set(list_methods(cfg))
    templates = set(cfg.setup.gc.templates)
    extra, missing = sorted(names - templates), sorted(templates - names)
    if not extra and not missing:
        return [True, f"the method list shows only the templates ({len(names)})"]
    parts = ([f"besides the templates: {extra}"] if extra else []) + \
            ([f"templates missing: {missing}"] if missing else [])
    return [False, f"the method list: {'; '.join(parts)}"]


def tiled_line(cfg) -> list:
    from tiled.client import from_uri

    from .tiled_ro import read_tiled_key

    client = from_uri(cfg.tiled_uri, api_key=read_tiled_key(cfg.tiled_ro_key_file))
    nodes = list(client)
    others = [n for n in nodes if n != KEY_CHECK]
    if KEY_CHECK in nodes and len(client[KEY_CHECK]) > 0:
        others.append(f"{KEY_CHECK} (not empty)")
    if others:
        return [False, f"Tiled has nodes: {others[:10]}{' ...' if len(others) > 10 else ''}"]
    return [True, f"Tiled has no nodes but the key job's empty {KEY_CHECK}"]


def here_result(setup: str, label: str) -> dict:
    """`gc-agent fresh-start-here <setup> <label>`, in the gateway's container."""
    from .doctor import _checked, Line

    cfg = gc_agent.config_for(setup)
    methods, line = archive_methods(cfg, label)
    lines = [line]
    for what, fn in (("the method list", method_list_line), ("Tiled", tiled_line)):
        got = _checked(what, lambda fn=fn: [Line(*fn(cfg))])
        lines += [[x.ok, x.text] for x in got]
    return {"methods": methods, "lines": lines}


# ---- gc-agent acceptance: the last line of the check, once pi runs ------------------------------

def pi_state(here: Lab, setup: str, docker: list[str]) -> str:
    """The bridge's own word for pi: running, no_campaign, ... (pi-bridge ping)."""
    r = subprocess.run([*deploy.compose_command(here, setup, docker), "exec", "-T", "agent",
                        "pi-bridge", "ping"], capture_output=True, text=True)
    return r.stdout.strip() or f"no answer ({r.stderr.strip()[-200:]})"


def acceptance(setup: str, docker: list[str] | None = None) -> list[str]:
    """`gc-agent acceptance <setup>`: deployment/acceptance.sh, and its result
    written into the period's ABOUT.json, replacing the acceptance line.
    Refused while pi isn't running (no campaign yet): they would fail."""
    here = gc_agent.lab()
    docker = docker or images.docker_command()
    state = pi_state(here, setup, docker)
    if state != "running":
        raise FreshStartError(f"pi isn't running in {setup} ({state}): the acceptance checks need "
                              f"it. Start a campaign on the page first.")
    r = subprocess.run([str(ACCEPTANCE), setup])
    at = _now()
    line = ([True, f"{ACCEPTANCE_LINE} pass ({at})"] if r.returncode == 0 else
            [False, f"{ACCEPTANCE_LINE} fail (exit {r.returncode}, {at}; their output above)"])
    about_file = here.about_file(setup)
    if not about_file.is_file():
        return [line[1], f"(no {ABOUT}: this period didn't begin with a fresh start; nothing recorded)"]
    about = json.loads(about_file.read_text())
    lines = [x for x in about["check"]["lines"] if not x[1].startswith(ACCEPTANCE_LINE)] + [line]
    about["check"] = summed(lines)
    write_json(about_file, about)
    return [line[1], f"recorded in {about_file}: the check is "
                     + ("green" if about["check"]["ok"] else f"red: {about['check']['failed']}")]
