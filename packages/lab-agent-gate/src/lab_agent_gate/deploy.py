"""`gc-agent up`, `down`, `status`, `logs`, `compose` and `chat`: each a thin
wrapper over `docker compose`, run as the user.
Docker is the only thing run as root (`sudo docker`, unless the
user is in the docker group: images.docker_command).

**What `up` writes.** Each setup's compose project goes into
``data/<setup>/compose/``: the compose files from the same code as its
images (``git archive`` of the commit, or the working tree for a dev build),
at their paths in the repo, and ``env``, the variables they take
(``gc_agent.compose_env``). ``down``, ``logs`` and ``compose`` then act on
exactly what was started. ``state/deployed.json`` records the code and the
settings commit a setup was started with, and ``state/deploys.jsonl`` keeps
each of these records, so a campaign's export names every code and settings
commit it ran on; the lab page (the lab project,
``gc-agent-lab``, its file in ``data/lab/``: no setup may be named ``lab``)
lists the setups that have one.

**What `up` refuses** (safety code, tests first: test_deploy.py), before it
changes anything: any file the loaders refuse, in the lab folder or in the
copy that would take effect; settings (``lab.yaml``,
``models.toml``, ``setups/<setup>/``) that aren't committed, unless
``--dev``; a plan running in the setup, since recreating the runner's
container aborts the run; a dev build of a pinned setup.

**Settings take effect only at `up`** (settings.py):
the containers read a copy `up` saved, never the lab folder's
files. ``take_effect`` makes the copy and swaps ``current``, after the same
refusals, and needs no Docker; `up` stops the gateway and the runner first
when the copy changes (both load the settings at their start) and starts them
again. Settings alone changed: nothing is built, so it takes seconds.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import gc_agent, images, llm_config, settings
from ._files import append_jsonl, write_json
from .config import GatewayConfig
from .images import Code
from .lab import Lab, load_lab_settings
from .manifest import ManifestError, Setup
from .settings import settings_paths

LAB = "lab"                              # the lab project; a setup can't have this name
# A setup's compose files, at their paths in the repo: always the first; the
# second for its own Tiled (with the two files its tiled service binds); the GC
# server's from setup.yaml's gc_server (manifest.GC_SERVERS).
PROJECT_FILES = ["deployment/compose.yaml"]
OWN_TILED_FILES = [gc_agent.OWN_TILED_COMPOSE, "deployment/tiled/config.multi-user.yml",
                   "deployment/tiled/start.sh"]


class DeployError(Exception):
    pass


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---- the settings -----------------------------------------------------------------------------

def settings_commit(here: Lab) -> str:
    """The lab folder's HEAD; refused if it isn't a git repository with a commit."""
    r = _git(here.settings_repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if r.returncode != 0:
        raise DeployError(f"{here.settings_repo} is not a git repository with a commit: the settings are "
                          f"committed by people (gc-agent init makes the repository)")
    return r.stdout.strip()


def uncommitted_settings(here: Lab, setup: str) -> list[str]:
    """The setup's settings files that differ from the lab folder's HEAD, new
    ones included, as `git status` names them."""
    settings_commit(here)
    r = _git(here.settings_repo, "status", "--porcelain", "--untracked-files=all", "--",
             *settings_paths(setup))
    if r.returncode != 0:
        raise DeployError(f"git status in {here.settings_repo} failed: {r.stderr.strip()}")
    return [line[3:] for line in r.stdout.splitlines() if line.strip()]


def settings_changed_since(here: Lab, setup: str, commit: str) -> list[str]:
    """The setup's settings files changed since ``commit``, committed or not."""
    r = _git(here.settings_repo, "diff", "--name-only", commit, "--", *settings_paths(setup))
    changed = r.stdout.splitlines() if r.returncode == 0 else ["(the commit is gone)"]
    return sorted(set(changed) | set(uncommitted_settings(here, setup)))


# ---- refusals ---------------------------------------------------------------------------------

def check_files(setup: str) -> Setup:
    """Every file the setup runs from, through the loaders; any refusal stops `up`."""
    here = gc_agent.lab()
    load_lab_settings(here.lab_file)
    gc_agent.load_models()
    return gc_agent.config_for(setup).setup


def running_plan(setup: str) -> dict | None:
    """``plan.json`` while a plan runs in the setup, else None. A plan.json that
    says running while no runner holds the lock is no run: the run is the
    runner's child, in the runner's container."""
    status = gc_agent.status(setup)
    plan = status["plan"]
    return plan if status["runner"] == "up" and plan.get("running") else None


def refusals(setup: str, dev: bool) -> list[str]:
    """Why `up` must not start ``setup`` now; empty if it may."""
    here = gc_agent.lab()
    out = []
    if not dev:
        files = uncommitted_settings(here, setup)
        if files:
            out.append(f"{setup}: settings not committed: {', '.join(files)}; commit them "
                       f"(git -C {here.settings_repo} commit), or try them with --dev")
    plan = running_plan(setup)
    if plan:
        out.append(f"{setup}: a plan is running ({plan.get('tag') or plan.get('phase') or 'running'}): "
                   f"starting the setup now recreates the runner, which aborts the run; wait "
                   f"for it to end, or stop it first")
    return out


# ---- the settings in effect --------------------------------------------------------------------

def take_effect(setup: str, dev: bool, code: Code, by: str | None = None) -> dict:
    """Put the lab folder's settings for ``setup`` into effect (settings.py):
    the copy, ``in_effect.json``, the swap of ``current``. Refused as `up` is:
    settings not committed (unless ``dev``), a plan running, a copy that
    doesn't load (``loaded_copy``). No Docker: the
    gateway and the runner keep what they loaded until they are started again
    (`up` does that). Returns ``in_effect.json`` with ``changed``."""
    here = gc_agent.lab()
    problems = refusals(setup, dev)
    if problems:
        raise DeployError("\n".join(problems))
    commit = settings_commit(here)
    uncommitted = uncommitted_settings(here, setup) if dev else []
    loaded_copy(here, setup, commit, uncommitted)
    try:
        return settings.put_into_effect(here, setup, commit=commit, uncommitted=uncommitted,
                                        code=code.recorded, dev_context=code.context, by=by)
    except settings.SettingsError as e:
        raise DeployError(str(e)) from None


def loaded_copy(here: Lab, setup: str, commit: str, uncommitted: list[str]) -> None:
    """Make the copy and load it as the containers will. The settings folder
    can load and its copy not: a copy holds one setup's files, so a link to
    another setup's leads nowhere in it."""
    try:
        name = settings.copy_name(here, setup, commit, uncommitted)
        copy = Lab(here.root, settings.make_copy(here, setup, name, commit, uncommitted))
    except settings.SettingsError as e:
        raise DeployError(str(e)) from None
    try:
        GatewayConfig.for_setup(setup, copy)
        llm_config.load(copy.models_file, here.secrets_dir / "llm", gc_agent.ROLES)
    except Exception as e:  # noqa: BLE001 -- whatever stops the loaders would stop the containers
        raise DeployError(f"{setup}: the copy of the settings `up` would put into effect "
                          f"does not load: {e}") from None


def copy_for(here: Lab, setup: str, dev: bool) -> str:
    """The copy `take_effect` would put into effect now."""
    try:
        return settings.copy_name(here, setup, settings_commit(here),
                                  uncommitted_settings(here, setup) if dev else [])
    except settings.SettingsError as e:
        raise DeployError(str(e)) from None


# ---- the projects -----------------------------------------------------------------------------

def project_dir(here: Lab, setup: str) -> Path:
    return here.data_dir / LAB if setup == LAB else here.data(setup) / "compose"


def project_files(s: Setup) -> list[str]:
    return (PROJECT_FILES + (OWN_TILED_FILES if s.tiled.url is None else [])
            + ([s.gc_server_compose] if s.gc_server_compose else []))


def write_project(here: Lab, s: Setup, code: Code, env_text: str,
                  repo: Path | None = None) -> Path:
    """``data/<setup>/compose/``: the compose files from ``code`` and the env file."""
    repo = repo or images.REPO
    folder = project_dir(here, s.name)
    new = folder.with_name("compose.new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(mode=0o700, parents=True)
    names = project_files(s)
    if code.commit:
        with tempfile.TemporaryFile() as archive:
            r = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", code.commit,
                                "--", *names], stdout=archive, stderr=subprocess.PIPE, text=False)
            if r.returncode != 0:
                raise DeployError(f"{s.name}: the compose files of {code} could not be read: "
                                  f"{r.stderr.decode().strip()}")
            archive.seek(0)
            with tarfile.open(fileobj=archive) as tar:
                tar.extractall(new, filter="data")
    else:
        for name in names:
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / name, new / name)
    env = new / "env"
    env.write_text(env_text)
    env.chmod(0o600)
    shutil.rmtree(folder, ignore_errors=True)
    new.rename(folder)
    return folder


def compose_command(here: Lab, setup: str, docker: list[str]) -> list[str]:
    """``docker compose`` for the project `up` wrote, up to its own arguments."""
    folder = project_dir(here, setup)
    if setup == LAB:
        file = folder / "compose.yaml"
        if not file.is_file():
            raise DeployError("the web interface was never started: gc-agent up")
        return [*docker, "compose", "--project-name", "gc-agent-lab", "--file", str(file)]
    env = folder / "env"
    if not env.is_file():
        raise DeployError(f"{setup} was never started: gc-agent up {setup}")
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line)
    files = [folder / "deployment" / "compose.yaml"]
    for extra in ("GC_AGENT_TILED_COMPOSE", "GC_AGENT_GC_SERVER_COMPOSE"):
        if values.get(extra):
            files.append(folder / values[extra])
    return [*docker, "compose", "--project-name", f"gc-agent-{setup}",
            *(a for f in files for a in ("--file", str(f))), "--env-file", str(env)]


def _compose(here: Lab, setup: str, docker: list[str], *args: str) -> None:
    if subprocess.run([*compose_command(here, setup, docker), *args]).returncode != 0:
        raise DeployError(f"docker compose {' '.join(args)} for {setup} failed (its output above)")


def deployed_file(here: Lab, setup: str) -> Path:
    return here.data(setup) / "state" / "deployed.json"


def deploys_file(here: Lab, setup: str) -> Path:
    """Every `up`'s record, oldest first: what deployed.json held after each."""
    return here.data(setup) / "state" / "deploys.jsonl"


def deployed(here: Lab, setup: str) -> dict | None:
    try:
        return json.loads(deployed_file(here, setup).read_text())
    except FileNotFoundError:
        return None


def deployed_setups(here: Lab) -> list[str]:
    return [s for s in here.setups() if deployed_file(here, s).is_file()]


def update_lab(here: Lab, code: Code, docker: list[str], built: set[str] | None = None,
               names: list[str] | None = None) -> None:
    """The lab page for the setups ``names`` (every deployed one); stopped when
    there is none. Caddy's settings come from the page's code, like its image."""
    names = deployed_setups(here) if names is None else names
    file = project_dir(here, LAB) / "compose.yaml"
    if not names:
        if file.is_file():
            _compose(here, LAB, docker, "down")
        return
    _build_missing(code, ["gc-agent"], docker, built)
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    caddyfile = file.with_name("Caddyfile")
    caddyfile.write_bytes(images.file_of(code, gc_agent.CADDYFILE))
    file.write_text(gc_agent.compose_lab(names, image=code.image("gc-agent"), caddyfile=caddyfile))
    _compose(here, LAB, docker, "up", "-d", "--remove-orphans")


def _build_missing(code: Code, targets: list[str], docker: list[str],
                   built: set[str] | None = None) -> None:
    """Build the images Docker doesn't have. A dev image (``:dev`` names
    whatever the working tree was) is built again when the working tree's
    files changed since: its label holds their hash (images.DEV_LABEL). Each
    image once per `up`: ``built`` holds what this `up` has built."""
    built = set() if built is None else built
    targets = [t for t in targets if code.image(t) not in built]
    if not targets:
        return
    if code.dev:
        stale = any(images.image_context(code.image(t), docker=docker) != code.context for t in targets)
    else:
        stale = bool(images.missing([code.image(t) for t in targets], docker=docker))
    if stale:
        built.update(images.build(code, targets, docker=docker))


# ---- the commands -----------------------------------------------------------------------------

def up(setup: str | None, dev: bool, docker: list[str] | None = None) -> list[str]:
    """`gc-agent up [<setup>] [--dev]`: check, build what's missing, start, record.
    Without a setup: every setup in the lab folder, then the page. Nothing is
    started unless every setup named passes every check."""
    here = gc_agent.lab()
    names = [setup] if setup else here.setups()
    if not names:
        raise DeployError(f"no setups: nothing in {here.setups_dir}")
    loaded = {name: check_files(name) for name in names}
    # the code, decided once: HEAD may move during the builds, which take minutes
    codes = {name: gc_agent.code_of(s, dev) for name, s in loaded.items()}
    page = images.checkout_code(dev)
    problems = [p for name in names for p in refusals(name, dev)]
    if problems:
        raise DeployError("\n".join(problems))
    commit = settings_commit(here)
    for name in names:      # before anything is built or stopped; take_effect asks again
        loaded_copy(here, name, commit, uncommitted_settings(here, name) if dev else [])
    docker = docker or images.docker_command()
    done: list[str] = []
    built: set[str] = set()
    for name in names:
        s, code = loaded[name], codes[name]
        _build_missing(code, images.targets(s), docker, built)
        # asked again after the build, which takes minutes: a plan may have started
        problems = refusals(name, dev)
        if problems:
            raise DeployError("\n".join(problems))
        stopped = (settings.in_effect_name(here, name) != copy_for(here, name, dev)
                   and (project_dir(here, name) / "env").is_file())
        if stopped:
            # the gateway and the runner load the settings at their start: stopped
            # before the swap, started again by `up -d` below (the agent is
            # recreated: its bind names the copy)
            _compose(here, name, docker, "stop", "gateway", "runner")
        try:
            in_effect = take_effect(name, dev, code)
            write_project(here, s, code, gc_agent.compose_env(name, dev, copy=in_effect["settings"], code=code))
        except DeployError as e:
            if stopped:
                raise DeployError(f"{e}\n{name}: its gateway and runner are stopped; fix that, "
                                  f"then gc-agent up {name}") from None
            raise
        try:
            _compose(here, name, docker, "up", "-d", "--remove-orphans")
        except DeployError as e:
            if stopped:
                raise DeployError(f"{e}\n{name}: its gateway and runner may be stopped; fix that, "
                                  f"then gc-agent up {name}") from None
            raise
        record = {"code": code.recorded, "settings": commit, "in_effect": in_effect["settings"],
                  "dev": dev, "dev_context": code.context,
                  "uncommitted": uncommitted_settings(here, name) if dev else [],
                  "at": _now(), "by": getpass.getuser()}
        write_json(deployed_file(here, name), record)
        append_jsonl(deploys_file(here, name), {"setup": name, **record})
        done.append(f"{name}: started, code {code}, settings {in_effect['settings'][:12]}"
                    + (", new settings in effect" if in_effect["changed"] else "")
                    + (" (dev build)" if dev else ""))
    update_lab(here, page, docker, built)
    return done + [f"the web interface: {', '.join(deployed_setups(here))}", where_the_page_is(here)]


def where_the_page_is(here: Lab) -> str:
    """How to open the page: on this PC's port (lab.yaml's page.local_port),
    or through the SSH tunnel to the page's socket."""
    lab_settings = load_lab_settings(here.lab_file)
    if lab_settings.local_port:
        return f"open {lab_settings.page_url} in a browser on this PC"
    port = urlsplit(lab_settings.page_url).port or 8420
    return (f"open {lab_settings.page_url} through the SSH tunnel: "
            f"ssh -N -L {port}:{here.web_dir / 'web.sock'} <you>@<this PC>")


def down(setup: str | None, docker: list[str] | None = None) -> list[str]:
    """`gc-agent down [<setup>]`: never `-v`, so nothing a setup keeps is removed.
    The page lets go of the setup's network first, then the setup stops. What
    goes wrong with the page or with one setup (another setup's broken files,
    say) is told at the end and keeps no other from stopping; a setup counts
    as started until it has stopped."""
    here = gc_agent.lab()
    docker = docker or images.docker_command()
    started = deployed_setups(here)
    names = [setup] if setup else started
    done, problems = [], []
    try:
        update_lab(here, images.checkout_code(dev=_page_is_dev(here)), docker,
                   names=[s for s in started if s not in names])
    except (Exception, SystemExit) as e:  # noqa: BLE001 -- the page never keeps a setup running
        problems.append(f"the web interface could not be updated: {e}")
    for name in names:
        try:
            _compose(here, name, docker, "down")
        except DeployError as e:
            problems.append(str(e))
            continue
        deployed_file(here, name).unlink(missing_ok=True)
        done.append(f"{name}: stopped")
    if problems:
        raise DeployError("\n".join([*done, *problems]))
    return done


def _page_is_dev(here: Lab) -> bool:
    """Whether the page runs a dev build now (it keeps that on a `down`)."""
    file = project_dir(here, LAB) / "compose.yaml"
    return file.is_file() and "image: gc-agent:dev" in file.read_text()


def containers(here: Lab, setup: str, docker: list[str]) -> list[dict]:
    """Each container of the setup's project: its service, state and health."""
    r = subprocess.run([*compose_command(here, setup, docker), "ps", "--all", "--format", "json"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return [{"error": r.stderr.strip() or "docker compose ps failed"}]
    text = r.stdout.strip()
    rows = json.loads(text) if text.startswith("[") else [json.loads(line) for line in text.splitlines() if line]
    return [{"service": c.get("Service"), "state": c.get("State"), "health": c.get("Health") or None}
            for c in rows]


def status(setup: str, docker: list[str] | None = None) -> dict:
    """`gc-agent status <setup>` on the host: the runner and plan.json, as in a
    container, plus the containers, what was started, what changed since,
    and the fresh start's check (ABOUT.json)."""
    here = gc_agent.lab()
    out = gc_agent.status(setup)
    record = deployed(here, setup)
    out["deployed"] = record
    out["in_effect"] = settings.read_in_effect(here, setup)
    if (project_dir(here, setup) / "env").is_file():      # started once: Docker knows its containers
        out["containers"] = containers(here, setup, docker or images.docker_command())
    if record:
        out["settings_changed"] = settings_changed_since(here, setup, record["settings"])
        if not record["dev"]:
            try:
                now = gc_agent.code_of(gc_agent.setup_of(setup), dev=False).recorded
            except (SystemExit, ManifestError) as e:
                now = str(e)
            out["code_changed"] = now != record["code"]
    about = here.about_file(setup)
    if about.is_file():
        out["fresh_start"] = json.loads(about.read_text()).get("check")
    return out


def exec_compose(setup: str, args: list[str]) -> None:
    """Replace this process with `docker compose ... <args>` for the project."""
    argv = [*compose_command(gc_agent.lab(), setup, images.docker_command()), *args]
    os.execvp(argv[0], argv)


def chat_args(by: str) -> list[str]:
    return ["exec", "agent", "pi-bridge", "chat", "--by", by]
