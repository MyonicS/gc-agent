"""`gc-agent` -- the operator's command for every setup.

The operator types it on the host. ``serve``, ``runner``, ``watchdog`` and
``status`` also run in the setup's containers (``deployment/compose.yaml``),
where the image is the code (``pinned_code``). Each command names a setup in
the lab folder (``$GC_AGENT_LAB``, default /srv/gc-agent; lab.py):
``setups/<setup>/`` and ``lab.yaml``; ``kill all`` reaches every setup in it.
``init`` makes a lab folder, ``secret set`` writes one of its secrets.

argparse only, JSON out, like ``lab-agent-gate``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import images, llm_config, operator_actions
from .config import OWN_TILED_URI, GatewayConfig, setup_state_dir
from .lab import (Lab, LabError, forbidden_hosts, init_lab, old_layout, private_folder, read_secret_value,
                  secret_file, set_secret)
from .manifest import ManifestError, Setup, load_setup
from .safety.killswitch import KillSwitch

ALL = "all"
TILED_RO_URL = "http://tiled-ro:8080"                 # the agent's way into Tiled (compose.yaml)
OWN_TILED_COMPOSE = "deployment/tiled/compose.yaml"   # the setup's own Tiled's services
REPO = Path(__file__).resolve().parents[4]     # the checkout this code runs from
ROLES = llm_config.ROLES_DIR


def lab() -> Lab:
    """The lab folder, read at call time, so tests and checks can point it elsewhere."""
    return Lab.here()


def config_for(setup: str) -> GatewayConfig:
    if setup == ALL:
        raise SystemExit(f"'{ALL}' is not a setup; only `kill all --engage` takes it")
    return GatewayConfig.for_setup(setup, lab())


def setup_of(setup: str) -> Setup:
    """The setup's manifest, loaded and checked."""
    from .plans import registry

    return load_setup(lab().setup_dir(setup), registry())


def campaign_of(setup: str, given: str | None) -> str | None:
    """The campaign given, or the setup's active one (set from the page), or None."""
    from .campaigns import active_campaign

    return given or active_campaign(setup_state_dir(setup, lab()))


def campaign_needed(setup: str, given: str | None) -> str:
    campaign = campaign_of(setup, given)
    if not campaign:
        raise SystemExit(f"no --campaign, and {setup!r} has no active campaign (make one active on the page)")
    return campaign


CODE_REF = re.compile(r"[A-Za-z0-9_.-]{1,128}")   # it becomes an image tag (manifest.CODE)


def _git(repo: Path, *args: str) -> str | None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def code_ref_problem(repo: Path, ref: str) -> str | None:
    """Why the code in ``repo`` is not the setup's pinned ``code:``, or None.

    For ``serve`` and ``runner`` run on the host, from a checkout: it must be
    at the pinned commit, so a campaign never picks up code written for another
    setup. Uncommitted changes to tracked files are not that commit either.
    (In the containers the image is the code: ``pinned_code``.)
    """
    if not CODE_REF.fullmatch(ref):
        return f"code {ref!r} must be a tag or commit of letters, digits, '_', '.', '-'"
    want = _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if want is None:
        return f"code {ref!r} is not a commit in {repo}"
    head = _git(repo, "rev-parse", "HEAD")
    if head != want:
        return (f"{repo} is at {head}, the setup is pinned to {ref} ({want}); run it in its "
                f"containers (gc-agent up), which are built from {ref}")
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        return f"{repo} has uncommitted changes, so it is not {ref}"
    return None


def pinned_code(setup: str) -> None:
    """Refuse to serve ``setup`` from code it wasn't started for.

    In a container the image is the code: it has no git, and records the
    commit it was built from (``GC_AGENT_IMAGE_CODE``, "dev" for a dev build;
    deployment/Dockerfile). ``gc-agent up`` gives the services the code it
    started the setup for (``GC_AGENT_CODE``); the two must be the same. On
    the host neither is set, and a pinned setup's checkout is asked with git.
    """
    image_code = os.environ.get("GC_AGENT_IMAGE_CODE")
    if image_code is None:
        ref = setup_of(setup).code
        problem = code_ref_problem(REPO, ref) if ref else None
    else:
        want = os.environ.get("GC_AGENT_CODE")
        problem = (None if image_code == want else
                   f"this image is {image_code}, the setup was started for {want or 'no code'}; "
                   f"start it with gc-agent up {setup}")
    if problem:
        raise SystemExit(problem)


def code_of(s: Setup, dev: bool) -> images.Code:
    try:
        return images.code_for(s, dev=dev)
    except images.ImageError as e:
        raise SystemExit(str(e)) from None


def build_images(setup: str, dev: bool) -> list[str]:
    """`gc-agent build <setup>`: the setup's images, from the code it runs."""
    s = setup_of(setup)
    code = code_of(s, dev)
    try:
        return images.build(code, images.targets(s))
    except images.ImageError as e:
        raise SystemExit(str(e)) from None


def status(setup: str) -> dict:
    """`gc-agent status <setup>`: whether a runner holds ``runner.lock``, and
    ``plan.json`` as ``plan status`` shows it. From the setup's name alone, so
    it answers for a setup that does not load. The runner's container's health
    check (exit 0 while the lock is held)."""
    from .instrument.runner_loop import runner_is_up
    from .instrument.runs import RunStatus

    state_dir = setup_state_dir(setup, lab())
    return {"setup": setup,
            "runner": "up" if runner_is_up(state_dir / "runner.lock") else "down",
            "plan": RunStatus(state_dir / "plan.json").read()}


def engage_one(setup: str, by: str) -> dict:
    """Engage the switch from the setup's name alone, make it safe, then alert.

    The switch needs only the name; the safe values only the setup's
    devices and their safe values, so a setup that refuses every run (a
    broken plan list, check or limits file) still has its gas closed. Only
    a ``setup.yaml`` whose devices cannot be read at all leaves nothing made
    safe, reported as ``error``. The alerts need the whole setup and
    ``lab.yaml``; if they cannot be sent, ``not_alerted`` says why.
    """
    state_dir = setup_state_dir(setup, lab())
    status = operator_actions.engage(state_dir, by)
    try:
        # the devices the setup's containers use: the copy in effect, once there is one
        safe = operator_actions.make_safe(lab().setup_dir_in_effect(setup), state_dir, by)
    except Exception as e:  # noqa: BLE001 -- engaged already; say what is not safe
        return {**status, "error": f"engaged, but {setup}'s setup.yaml does not load, so "
                                   f"nothing was made safe: {type(e).__name__}: {e}"}
    try:
        operator_actions.alert_kill(config_for(setup), by, safe["safe_state"]["failed"])
    except Exception as e:  # noqa: BLE001 -- the gas is handled; say that nobody was told
        safe["not_alerted"] = f"{type(e).__name__}: {e}"
    return {**status, **safe}


def kill(setup: str, *, engage: bool, clear: bool, by: str) -> dict:
    """Show, engage or clear a setup's kill switch; ``all`` engages every one.

    ``all`` goes on past a setup that fails, so one broken setup cannot stop
    the others from being killed; the failure is in the result.
    """
    if setup != ALL:
        if engage:
            return engage_one(setup, by)
        if clear:
            return operator_actions.clear(config_for(setup), by)
        return KillSwitch(setup_state_dir(setup, lab()) / "KILL").status()
    if not engage:
        raise SystemExit("`kill all` only engages: clear each setup on its own, after checking it")
    names = lab().setups()
    if not names:
        moved = old_layout(lab().root)
        raise SystemExit(f"no setups: nothing in {lab().setups_dir}"
                         + (f"; `kill <setup> --engage` still works for each one.\n{moved}" if moved else ""))
    result: dict[str, Any] = {}
    for name in names:
        try:
            result[name] = engage_one(name, by)
        except Exception as e:  # noqa: BLE001 -- the other setups must still be killed
            result[name] = {"error": f"{type(e).__name__}: {e}"}
    return result


def run_command(setup: str) -> list[str]:
    """The command line of a run's process: this Python, the run's module, and
    the folders this command reads (never anything that names code)."""
    here = lab()
    settings = ["--settings", str(here.settings)] if here.settings else []
    return [sys.executable, "-m", "lab_agent_gate.instrument.run", setup, "--lab", str(here.root),
            *settings]


def serve_runner(setup: str, cfg: GatewayConfig) -> int:
    """`gc-agent runner <setup>`: the runner in the foreground, until SIGTERM."""
    import logging

    from .instrument import runner_loop
    from .server import build_services

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s"))
    logging.getLogger("lab_agent_gate").setLevel(logging.INFO)
    logging.getLogger("lab_agent_gate").addHandler(handler)
    command = run_command(setup)
    runner = runner_loop.Runner(build_services(cfg), lab().setup_dir(setup), command=lambda: command)
    return runner_loop.serve(runner)


def compose_env(setup: str, dev: bool = False, copy: str | None = None,
                code: images.Code | None = None) -> str:
    """The variables `deployment/compose.yaml` takes, for one setup.

    ``gc-agent up`` writes it into ``data/<setup>/compose/env`` (deploy.py), the
    project's ``--env-file``. The folders the containers bind are made here, since
    compose must not create them (``create_host_path: false``: Docker would
    make them as root). The services see the lab folder's paths: each folder
    is bound at the same absolute path, and ``GC_AGENT_LAB`` names the lab
    folder, so lab.py's paths resolve unchanged inside and out. Nothing reads
    ``~`` any more: ``HOME`` in the containers is ``/tmp``.

    What the instance files held is derived here: the GC server's compose
    file from ``gc_server`` (and our ChemStation server's variables from its
    block), the hosts the sandbox check must find
    unreachable from the setup (lab.forbidden_hosts). The images are those of
    the code the setup runs (images.code_for): its ``code:`` or HEAD, or with
    ``dev`` the working tree. `up` passes ``code``, the one it decided and
    built at its start: HEAD may have moved since (a commit during
    the build, and `up` would ask for images it never built).

    The settings: the services read the copy in effect through
    ``GC_AGENT_SETTINGS`` (settings.py); the agent's container binds the
    setup's folder of ``copy``, the one `up` is putting into effect. Without
    ``copy`` that line is left out, and compose refuses to start the agent.
    """
    cfg = config_for(setup)
    code = code if code is not None else code_of(cfg.setup, dev)
    models = load_models()
    cfg.ensure_dirs()
    here = lab()
    root = here.data(setup)
    # The setup's Tiled: its storage and server.env; its two keys, each in a
    # folder of its own, so each can be bound into only the services that use
    # it before the key job has made it (deployment/tiled/make_keys.py).
    for key in ("writer", "ro"):
        private_folder(here, cfg.secrets_dir / "tiled" / setup / key)
    tiled = cfg.setup.tiled
    folders = [root / "tiled"] if tiled.url is None else []     # its own Tiled's storage
    if cfg.setup.gc_server == "gc-sim":
        folders.append(root / "gc-sim")   # the simulated GC's library and runs (its compose file)
    for folder in folders:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The active campaign's folder, bound read only into the agent's
    # container, where root reads it without CAP_DAC_OVERRIDE (campaigns.py).
    active = cfg.state_dir / "active"
    active.mkdir(parents=True, exist_ok=True)
    active.chmod(0o755)
    # The copies of the settings (settings.py), bound read only into the services.
    here.settings_copies(setup).mkdir(parents=True, exist_ok=True)
    values = {
        # The models, every setup the same (docs/agentic_GC_multi_model.md §2).
        "LLM_PROXY_MODELS": llm_config.to_env_value(llm_config.proxy_view(models)),
        "LAB_AGENT_GATE_MODELS": llm_config.to_env_value(llm_config.agent_view(models)),
        "GC_AGENT_IMAGE": code.image("gc-agent"),
        "GC_SIM_IMAGE": code.image("gc-sim"),
        "GC_AGENT_CODE": code.recorded,
        "GC_AGENT_CPUS": str(min(8, os.cpu_count() or 8)),   # the agent's container; Docker refuses more than the PC has
        "GC_AGENT_CHECKOUT": str(REPO),       # for the companion's line in a report
        "GC_AGENT_LAB": str(here.root),
        "GC_AGENT_SETTINGS_DIR": str(here.settings_copies(setup)),
        "GC_AGENT_SETTINGS": str(here.in_effect(setup)),
        "GC_AGENT_SETUP_ROOT": str(root),
        "LAB_AGENT_GATE_INSTRUMENT": setup,
        "LAB_AGENT_GATE_STATE_DIR": str(cfg.state_dir),
        "LAB_AGENT_GATE_SECRETS_DIR": str(cfg.secrets_dir),
        "LAB_AGENT_GATE_SCRATCH_DIR": str(cfg.scratch_dir),
        "LAB_AGENT_GATE_EXCHANGE_DIR": str(cfg.exchange_dir),
        "SANDBOX_FORBIDDEN_HOSTS": ",".join(forbidden_hosts(cfg.setup)),
        # tiled-ro's upstream, and the setup's node there on an external Tiled,
        # which the agent opens through tiled-ro (tiled_ro.py)
        "GC_AGENT_TILED_UPSTREAM": OWN_TILED_URI if tiled.url is None else tiled.url,
        "GC_AGENT_TILED_NODE": tiled.node or "",
        "GC_AGENT_TILED_RO_URL": TILED_RO_URL if tiled.url is None
                                 else f"{TILED_RO_URL}/api/v1/metadata/{tiled.node}",
    }
    if copy is not None:
        values["GC_AGENT_SETUP_COPY"] = str(here.settings_copies(setup) / copy / "setups" / setup)
    if tiled.url is None:
        values["GC_AGENT_TILED_COMPOSE"] = OWN_TILED_COMPOSE
    if cfg.setup.gc_server_compose:
        values["GC_AGENT_GC_SERVER_COMPOSE"] = cfg.setup.gc_server_compose
    chem = cfg.setup.chemstation
    if chem is not None:
        # our ChemStation server (packages/gc-automation/compose.yaml): the
        # host's mounts of the GC PC's folders, and the server's variables,
        # derived from setup.yaml's block, never typed (SERVER.md, "Settings").
        # The loader keeps them plain: compose reads a backslash as it is.
        values.update({
            "GC_SERVER_COMM_DIR": chem.comm,
            "GC_SERVER_DATA_DIR": chem.data,
            "GC_SERVER_METHODS_DIR": chem.methods,
            "GC_SERVER_PATH_MAP": chem.path_map,
            "GC_SERVER_METHOD_DIR": chem.methods_name,
            "GC_SERVER_START_TIMEOUT": f"{chem.start_timeout_s:g}",
            "GC_SERVER_ALS_VIALS": chem.vials or "",
        })
    return "".join(f"{k}={v}\n" for k, v in sorted(values.items()))


# ---- the lab project: the lab page ---------------------

# The stock Caddy image, pinned as Tiled is: 2.11.8 (the multi-arch index).
CADDY_IMAGE = "caddy@sha256:4fcafa98afd1c2e642e353e3c5cf9ddbe892fcee14bc990e7ba2c5b78e51f9cf"
CADDYFILE = "deployment/caddy/Caddyfile"
CADDY_LOCAL_PORT = 8420             # Caddy's port in its container (CADDYFILE)
BRIDGE_CLIENTS_GID = "1100"        # the image's group bridge-clients (deployment/Dockerfile)
HARDENED = {"read_only": True, "tmpfs": ["/tmp"], "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"], "restart": "unless-stopped"}


def _bind(source, target=None, read_only=False) -> dict:
    mount = {"type": "bind", "source": str(source), "target": str(target or source),
             "bind": {"create_host_path": False}}
    if read_only:
        mount["read_only"] = True
    return mount


def project_services(setup: str) -> set[str]:
    """The services of a setup's compose project: deployment/compose.yaml's,
    its own Tiled's and its GC server's."""
    import yaml

    s = setup_of(setup)
    files = [REPO / "deployment" / "compose.yaml"]
    if s.tiled.url is None:
        files.append(REPO / OWN_TILED_COMPOSE)
    if s.gc_server_compose:
        files.append(REPO / s.gc_server_compose)
    return {name for f in files for name in (yaml.safe_load(f.read_text()).get("services") or {})}


def in_lab_project(url: str | None, setup: str, services: set[str]) -> str | None:
    """A URL as the lab page reaches it: a host that is one of the setup's
    services becomes that service's container, `gc-agent-<setup>-<service>-1`,
    which is unique on every setup's network the page joins (each setup has
    its own `tiled`, its own `gc-sim`). Any other host stays as it is."""
    from urllib.parse import urlsplit, urlunsplit

    if not url:
        return None
    parts = urlsplit(url)
    if parts.hostname in services:
        netloc = f"gc-agent-{setup}-{parts.hostname}-1" + (f":{parts.port}" if parts.port else "")
        return urlunsplit(parts._replace(netloc=netloc))
    return url


def lab_settings(setups: list[str]) -> dict:
    """The page's settings (gc_agent_web.settings): each setup's folders at
    the host's paths, its bridge's socket in the page's container, its Tiled
    and GC server as the page reaches them (and its Tiled as the setup
    names it, which an export records); the settings folder and each
    setup's copies of it, which the page shows."""
    from .instrument.methods import gc_device_config
    from .lab import load_lab_settings

    settings = load_lab_settings(lab().lab_file)
    out = []
    for name in setups:
        cfg = config_for(name)
        services = project_services(name)
        try:
            gc_url = gc_device_config(cfg).get("base_url")
        except Exception:  # noqa: BLE001 -- no GC server known: the page says so
            gc_url = None
        out.append({"name": name, "state_dir": str(cfg.state_dir), "scratch_dir": str(cfg.scratch_dir),
                    "exchange_dir": str(cfg.exchange_dir),
                    "settings_copies": str(lab().settings_copies(name)),
                    "bridge_socket": f"/run/pi-bridge/{name}/bridge.sock",
                    "tiled_uri": in_lab_project(cfg.tiled_uri, name, services),
                    # as the setup names its Tiled, for an export's data.h5 (export.py)
                    "tiled_setup_uri": cfg.tiled_uri, "tiled_node": cfg.setup.tiled.node or "",
                    "tiled_ro_key_file": str(cfg.tiled_ro_key_file),
                    "gc_server_url": in_lab_project(gc_url, name, services)})
    # What a new campaign may pick: the names and each one's thinking level,
    # the start model (the lab's default) and the test one, the subagents' roles
    # (each role's model, lab-wide), and each model's
    # backend by name (to say which one is down), and each one's label if it
    # has one, the same for every setup. Never a url, an id or a key.
    loaded = load_models()
    view = llm_config.agent_view(loaded)
    models = {"start": view["start"], "test": view["test"], "roles": view["roles"],
              "thinking": {name: m["thinking"] for name, m in view["models"].items()},
              "backends": {name: m.backend for name, m in loaded.models.items()},
              "labels": {name: m.label for name, m in loaded.models.items() if m.label}}
    return {"page_url": settings.page_url, "user": settings.page_user, "models": models,
            "edit_settings": settings.edit_settings,
            "settings_dir": str(lab().settings_repo), "setups": out}


def compose_lab(setups: list[str] | None = None, image: str = "gc-agent:dev",
                caddyfile: Path = REPO / CADDYFILE) -> str:
    """The lab project's compose file, `gc-agent-lab`: Caddy and gc-agent-web,
    for ``setups`` (default: every setup in the lab folder), on ``image``.
    `gc-agent up` writes it for the setups it has started (deploy.update_lab).

    Each setup's bridge socket volume and lab network are its own project's,
    declared external here, so the setup's project is started first. gc-agent-web binds each setup's
    state and exchange folders read and write (the page's records, uploads),
    its scratch folder and its copies of the settings read only, its
    read-only Tiled key, and the settings folder read only with its ``.git``
    covered; it reaches each
    bridge through the group bridge-clients. Caddy has no network: it listens
    on the tunnel's socket and passes requests to gc-agent-web's socket. With
    lab.yaml's page.local_port, Caddy also gets a network of its own, and its
    port 8420 is published on this PC's 127.0.0.1 at that port, for a browser
    on the same PC.
    """
    import yaml

    from .lab import load_lab_settings

    here = lab()
    setups = here.setups() if setups is None else setups
    if not setups:
        raise SystemExit(f"no setups: nothing in {here.setups_dir}")
    settings = lab_settings(setups)
    web_dir = here.web_dir                  # the tunnel's socket: Caddy's alone
    app_dir = here.web_app_dir              # gc-agent-web's socket: Caddy's and its
    for folder in (web_dir, app_dir):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    volumes, networks = {}, {}
    # The settings as people edit them, their git repository covered: the
    # page shows the files and compares them with each setup's copy in effect.
    # Read only, unless lab.yaml's
    # page.edit_settings: the page then saves files, never
    # commits (the .git stays covered). Never secrets/.
    web_mounts = [_bind(app_dir, "/run/gc-agent-web"),
                  _bind(settings["settings_dir"], read_only=not settings["edit_settings"]),
                  {"type": "tmpfs", "target": str(Path(settings["settings_dir"]) / ".git"),
                   "tmpfs": {"size": 1024}}]
    for entry in settings["setups"]:
        name = entry["name"]
        Path(entry["settings_copies"]).mkdir(parents=True, exist_ok=True)   # a bind's source
        volumes[f"bridge_{name}"] = {"external": True, "name": f"gc-agent-{name}_bridge_sock"}
        networks[f"lab_{name}"] = {"external": True, "name": f"gc-agent-{name}_lab_net"}
        web_mounts += [
            {"type": "volume", "source": f"bridge_{name}", "target": f"/run/pi-bridge/{name}"},
            _bind(entry["state_dir"]), _bind(entry["exchange_dir"]),
            _bind(entry["scratch_dir"], read_only=True),
            _bind(entry["settings_copies"], read_only=True),
            _bind(Path(entry["tiled_ro_key_file"]).parent, read_only=True)]
    web = {"image": image, "command": ["gc-agent-web", "serve"], "user": "1000:1000",
           "group_add": [BRIDGE_CLIENTS_GID], "init": True, "networks": sorted(networks),
           # $$: a $ (in a model's label, say) would be a variable to compose
           "environment": {"GC_AGENT_WEB_CONFIG": json.dumps(settings).replace("$", "$$")},
           "volumes": web_mounts,
           "healthcheck": {"test": ["CMD", "gc-agent-web", "ping"], "interval": "30s",
                           "timeout": "6s", "retries": 3, "start_period": "20s"},
           **HARDENED}
    caddy = {"image": CADDY_IMAGE, "user": "1000:1000", "network_mode": "none",
             "depends_on": {"gc-agent-web": {"condition": "service_healthy"}},
             "environment": {"GC_AGENT_PAGE_USER": settings["user"],
                             "XDG_DATA_HOME": "/tmp/caddy", "XDG_CONFIG_HOME": "/tmp/caddy"},
             # Caddy reads its file at its start only: a new one is a new label,
             # so compose recreates the container
             "labels": {"gc-agent.caddyfile": hashlib.sha256(caddyfile.read_bytes()).hexdigest()[:16]},
             "volumes": [_bind(caddyfile, "/etc/caddy/Caddyfile", read_only=True),
                         _bind(web_dir, "/run/gc-agent-tunnel"),
                         _bind(app_dir, "/run/gc-agent-web")],
             **HARDENED}
    local_port = load_lab_settings(here.lab_file).local_port
    if local_port is not None:
        # A network with Caddy alone on it, only to publish the port; on
        # 127.0.0.1, so only this PC's own users reach it.
        del caddy["network_mode"]
        caddy["networks"] = ["page"]
        caddy["ports"] = [f"127.0.0.1:{local_port}:{CADDY_LOCAL_PORT}"]
        networks["page"] = {}
    project = {"name": "gc-agent-lab", "services": {"gc-agent-web": web, "caddy": caddy},
               "networks": networks, "volumes": volumes}
    header = ("# The lab project, gc-agent-lab: written by `gc-agent up` for the setups it\n"
              "# started (lab_agent_gate/deploy.py). Not edited by hand.\n")
    return header + yaml.safe_dump(project, sort_keys=False)


def load_models() -> llm_config.ModelsConfig:
    """The lab folder's models.toml, checked (docs/agentic_GC_multi_model.md §1)."""
    here = lab()
    try:
        return llm_config.load(here.models_file, here.secrets_dir / "llm", ROLES)
    except llm_config.ConfigError as e:
        raise SystemExit(str(e)) from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gc-agent", description="operate the lab setups' agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    sv = sub.add_parser("serve", help="run a setup's gateway in the foreground")
    sv.add_argument("setup")

    rn = sub.add_parser("runner", help="run a setup's runner in the foreground: it starts "
                                       "each plan as a process and closes the gas when a "
                                       "run cannot")
    rn.add_argument("setup")

    k = sub.add_parser("kill", help="show a setup's kill switch; engage or clear it; "
                                    "`kill all --engage` engages every setup's")
    k.add_argument("setup", help=f"a setup, or '{ALL}'")
    g = k.add_mutually_exclusive_group()
    g.add_argument("--engage", action="store_true")
    g.add_argument("--clear", action="store_true")
    k.add_argument("--by", default=os.environ.get("USER", "unknown"))

    j = sub.add_parser("journal", help="a note to the agent in its campaign's journal")
    j.add_argument("setup")
    j.add_argument("text")
    j.add_argument("--campaign", help="default: the setup's active campaign")
    j.add_argument("--by", default=os.environ.get("USER") or None,
                   help="who writes it (default: $USER)")

    w = sub.add_parser("watchdog", help="liveness sweep for a setup; run from a timer")
    w.add_argument("setup")
    w.add_argument("--campaign", help="default: the setup's active campaign; with none, "
                                      "the model's outage only")

    n = sub.add_parser("notify-test", help="send a test notification for a setup")
    n.add_argument("setup")

    st = sub.add_parser("status", help="whether a setup's runner is up, and its plan.json; on the "
                                       "host also its containers, the code and settings it was "
                                       "started with and what changed since; exit 1 while no "
                                       "runner holds the lock")
    st.add_argument("setup", nargs="?", help="default: every setup")

    u = sub.add_parser("up", help="check a setup's files, build its images if missing, start "
                                  "it and the web interface; refused on uncommitted settings and "
                                  "while a plan runs")
    u.add_argument("setup", nargs="?", help="default: every setup in the lab folder")
    u.add_argument("--dev", action="store_true",
                   help="the working tree and the settings as they are (a dev build)")

    d = sub.add_parser("down", help="stop a setup (never removes its volumes); with none, "
                                    "every setup and the page")
    d.add_argument("setup", nargs="?")

    lg = sub.add_parser("logs", help="a setup's containers' logs (docker compose logs)")
    lg.add_argument("setup", help="a setup, or 'lab' for the page")
    lg.add_argument("service", nargs="?")
    lg.add_argument("-f", "--follow", action="store_true")
    lg.add_argument("--tail", default="200", help="lines per container (default 200, or 'all')")

    dr = sub.add_parser("doctor", help="one line per link of a setup, green or red; exit 1 if "
                                       "any is red. Information only: it blocks nothing")
    dr.add_argument("setup")
    dr.add_argument("--notify", action="store_true", help="also send the notifier a test message")

    dh = sub.add_parser("doctor-here", help="doctor's lines from inside the setup's gateway "
                                            "container (doctor runs it there)")
    dh.add_argument("setup")

    fs = sub.add_parser("fresh-start", help="a clean period on one setup, before a blind campaign: "
                                           "its data folder and Tiled keys archived, the hints "
                                           "you keep, the GC's methods but its templates "
                                           "archived, then a check; confirmed by typing the setup")
    fs.add_argument("setup")
    fs.add_argument("name", help="the new period's name; the archived folder is <date>-<name>")
    fs.add_argument("--keep", type=Path, metavar="FILE",
                    help="the hints to keep, one file name per line, instead of the questions")

    bk = sub.add_parser("backup", help="a setup's data folder and the settings in one file in "
                                       "backups/, with a checksum; stops a running setup for "
                                       "the copy and starts it again; refused while a plan runs")
    bk.add_argument("setup")
    bk.add_argument("--with-secrets", action="store_true", help="add secrets/ (the keys)")
    bk.add_argument("--to", type=Path, metavar="FOLDER",
                    help="also copy both files there (a USB stick) and check the copy")

    ex = sub.add_parser("export", help="one campaign in one zip, to work with off the box and "
                                       "publish: data.h5 (the measurements), the agent's folder, "
                                       "its sessions and logs; in exports/<setup>/")
    ex.add_argument("setup")
    ex.add_argument("campaign", help="the campaign's name, as in state/campaigns/")
    ex.add_argument("--to", type=Path, metavar="FOLDER", help="write the zip there instead")
    ex.add_argument("--large", action="store_true",
                    help="pack it even past 2 GB (refused without, naming the biggest files)")

    eh = sub.add_parser("export-here", help="export's data.h5, in the setup's gateway container "
                                            "(export runs it there)")
    eh.add_argument("setup")
    eh.add_argument("campaign")

    ac = sub.add_parser("acceptance", help="the agent's acceptance checks (deployment/acceptance.sh), "
                                           "their result written into ABOUT.json's check; needs "
                                           "pi running: after a fresh start, once the first "
                                           "campaign has started")
    ac.add_argument("setup")

    fh = sub.add_parser("fresh-start-here", help="fresh-start's steps in the setup's gateway "
                                                 "container (fresh-start runs it there)")
    fh.add_argument("setup")
    fh.add_argument("label", help="the archive subfolder's label on the GC server")

    ch = sub.add_parser("chat", help="the terminal chat with a setup's agent")
    ch.add_argument("setup")
    ch.add_argument("--by", default=os.environ.get("USER", "unknown"),
                    help="who you are, on the page's cards (default: $USER)")

    cp = sub.add_parser("compose", help="docker compose for a setup's project as `up` started "
                                        "it, or 'lab' for the page's: for power users")
    cp.add_argument("setup")
    cp.add_argument("args", nargs=argparse.REMAINDER, help="docker compose's own arguments")

    c = sub.add_parser("compose-env", help="the variables a setup's compose files take "
                                           "(`up` writes them into data/<setup>/compose/env)")
    c.add_argument("setup")
    c.add_argument("--dev", action="store_true", help="the dev build's images")

    b = sub.add_parser("build", help="build a setup's images from the code it runs: its code: "
                                     "in setup.yaml, or HEAD; with --dev the working tree")
    b.add_argument("setup")
    b.add_argument("--dev", action="store_true",
                   help="build the working tree as it is, uncommitted edits included")

    sub.add_parser("check-models", help="check that every model in models.toml is served "
                                        "by its backend")

    it = sub.add_parser("init", help="make a new lab folder ($GC_AGENT_LAB, default /srv/gc-agent), "
                                     "in git, from the templates and the example setup")
    it.add_argument("--local-page", action="store_true",
                    help="serve the web interface on this PC's 127.0.0.1:8420 too (lab.yaml's "
                         "page.local_port), for a browser on the same PC; without it, only "
                         "through the SSH tunnel")

    sc = sub.add_parser("secret", help="the lab folder's secrets")
    scs = sc.add_subparsers(dest="secret_cmd", required=True)
    ss = scs.add_parser("set", help="write a secret, typed without echo or read from stdin; "
                                    "never printed")
    ss.add_argument("name", help="llm/<backend>, mattermost_bot_token, tiled/<setup>/writer, "
                                 "tiled/<setup>/ro")
    return p


def deployment(args: argparse.Namespace) -> Any:
    """The commands over docker compose (deploy.py)."""
    from . import deploy

    if args.cmd == "status":
        # In a container (the runner's health check) only the runner and
        # plan.json: no Docker and no git there.
        here = os.environ.get("GC_AGENT_IMAGE_CODE") is None
        one = deploy.status if here else status
        if args.setup:
            return one(args.setup)
        return {name: one(name) for name in lab().setups()}
    if args.cmd == "up":
        return deploy.up(args.setup, args.dev)
    if args.cmd == "down":
        return deploy.down(args.setup)
    if args.cmd == "logs":
        follow = ["--follow"] if args.follow else []
        deploy.exec_compose(args.setup, ["logs", "--tail", args.tail, *follow,
                                         *([args.service] if args.service else [])])
    if args.cmd == "chat":
        deploy.exec_compose(args.setup, deploy.chat_args(args.by))
    if args.cmd == "compose":
        deploy.exec_compose(args.setup, args.args)
    raise SystemExit(f"unknown command {args.cmd}")


def run(args: argparse.Namespace) -> Any:
    if args.cmd == "serve":
        from .cli import serve_gateway
        cfg = config_for(args.setup)
        pinned_code(args.setup)
        return serve_gateway(cfg)
    if args.cmd == "runner":
        cfg = config_for(args.setup)
        pinned_code(args.setup)
        return serve_runner(args.setup, cfg)
    if args.cmd == "kill":
        return kill(args.setup, engage=args.engage, clear=args.clear, by=args.by)
    if args.cmd == "journal":
        return operator_actions.journal_append(config_for(args.setup),
                                               campaign_needed(args.setup, args.campaign), args.text,
                                               by=args.by)
    if args.cmd == "watchdog":
        return operator_actions.watchdog(config_for(args.setup),
                                         campaign_of(args.setup, args.campaign))
    if args.cmd == "notify-test":
        return operator_actions.notify_test(config_for(args.setup))
    if args.cmd in ("status", "up", "down", "logs", "chat", "compose"):
        return deployment(args)
    if args.cmd == "doctor":
        from .doctor import doctor
        return doctor(args.setup, args.notify)
    if args.cmd == "doctor-here":
        from .doctor import here_lines
        return [[line.ok, line.text] for line in here_lines(args.setup)]
    if args.cmd == "fresh-start":
        from .fresh_start import fresh_start
        return fresh_start(args.setup, args.name, args.keep)
    if args.cmd == "backup":
        from .backup import backup
        return backup(args.setup, args.with_secrets, args.to)
    if args.cmd == "export":
        from .export import export
        return export(args.setup, args.campaign, args.to, large=args.large)
    if args.cmd == "export-here":
        from .export import export_here
        return export_here(args.setup, args.campaign)
    if args.cmd == "acceptance":
        from .fresh_start import acceptance
        return acceptance(args.setup)
    if args.cmd == "fresh-start-here":
        from .fresh_start import here_result
        return here_result(args.setup, args.label)
    if args.cmd == "compose-env":
        return compose_env(args.setup, args.dev)
    if args.cmd == "build":
        return build_images(args.setup, args.dev)
    if args.cmd == "check-models":
        return llm_config.check_models(load_models(), lab().secrets_dir / "llm")
    if args.cmd == "init":
        return init_lab(lab().root, local_page=args.local_page)
    if args.cmd == "secret":
        secret_file(lab(), args.name)              # a name it doesn't know: refused before asking
        path = set_secret(lab(), args.name, read_secret_value())
        return [f"{args.name} written to {path} (0600)"]
    raise SystemExit(f"unknown command {args.cmd}")


def main(argv: list[str] | None = None) -> int:
    from .deploy import DeployError     # deploy.py imports this module
    from .backup import BackupError
    from .fresh_start import FreshStartError
    from .export import ExportError
    from .campaigns import CampaignError
    from .journal import JournalError

    args = build_parser().parse_args(argv)
    try:
        result = run(args)
    except (ManifestError, LabError, images.ImageError, DeployError, FreshStartError,
            BackupError, ExportError, CampaignError, JournalError) as e:
        # A setup or lab folder that does not load: the reason, not a traceback.
        # Caught here, not in config_for: `kill` catches Exception around it so
        # one broken setup cannot stop the others being made safe, and a
        # SystemExit there would get past that.
        raise SystemExit(f"gc-agent {args.cmd}: {e}") from None
    if args.cmd == "compose-env":
        sys.stdout.write(result)
    elif args.cmd == "doctor":
        from .doctor import show
        show(result)
        return 0 if all(line.ok for line in result) else 1
    elif args.cmd in ("doctor-here", "fresh-start-here"):
        print(json.dumps(result))
    elif args.cmd == "acceptance":
        print("\n".join(result))
        return 0 if result[0].startswith("the agent's acceptance checks pass") else 1
    elif args.cmd == "fresh-start":
        from .doctor import Line, show
        from .fresh_start import only_acceptance_pending
        print()
        show([Line(ok, text) for ok, text in result["check"]["lines"]])
        if only_acceptance_pending(result["check"]):
            print(f"\n{args.setup} starts a clean period, {args.name}. Next: start its first "
                  f"campaign on the page, then `gc-agent acceptance {args.setup}`; until then "
                  f"the check stays red.")
            return 0
        if not result["check"]["ok"]:
            print(f"\nThe check FAILED: {args.setup} runs, but this period is not clean. It is "
                  f"recorded in {lab().about_file(args.setup)} and shown by "
                  f"`gc-agent status {args.setup}`.")
            return 1
        print(f"\n{args.setup} starts a clean period, {args.name}.")
    elif args.cmd == "check-models":
        ok, lines = result
        print("\n".join(lines))
        return 0 if ok else 1
    elif args.cmd in ("init", "secret", "up", "down", "build", "backup", "export"):
        print("\n".join(result))
    elif args.cmd == "runner":
        return result
    elif args.cmd != "serve":
        print(json.dumps(result, indent=2, default=str))
    if args.cmd == "status":
        results = [result] if args.setup else list(result.values())
        return 0 if all(r["runner"] == "up" for r in results) else 1
    if args.cmd == "kill":
        # 1: some setup's switch may not be engaged; 4: engaged, but some
        # device is not confirmed at its safe value.
        results = result.values() if args.setup == ALL else [result]
        if any("error" in r for r in results):
            return 1
        if any(r.get("safe_state", {}).get("failed") for r in results):
            return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
