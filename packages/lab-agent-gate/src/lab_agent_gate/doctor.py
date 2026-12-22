"""`gc-agent doctor <setup>`: one line per link of a setup, green or red, in
plain words. Information only: it blocks
nothing, and it writes nothing to a device or to Tiled.

On the host: the files load, the safe values are inside their limits, our
ChemStation server's three folders are mounted from the GC PC, every
secret file is the user's only, every model in models.toml is served by its
backend, Tiled's key job passed at the last `up` (the setup's own Tiled) or
the writer key writes beneath the setup's node (an external one), and with
``--notify`` a test message. In the setup's gateway container, which reaches what the host
can't (``gc-agent doctor-here``): the GC server answers and its method list
can be read, each gas device reads once, Tiled answers to the read-only key.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from . import gc_agent, images
from .lab import Lab


@dataclass(frozen=True)
class Line:
    ok: bool
    text: str


def _checked(what: str, check: Callable[[], list[Line]]) -> list[Line]:
    """``check``'s lines, or one red line saying why it couldn't run."""
    try:
        return check()
    except SystemExit as e:
        return [Line(False, f"{what}: {e}")]
    except Exception as e:  # noqa: BLE001 -- a doctor reports, it doesn't stop
        return [Line(False, f"{what}: {type(e).__name__}: {e}")]


# ---- on the host ------------------------------------------------------------------------------

def files_load(setup: str) -> list[Line]:
    from .deploy import check_files

    check_files(setup)
    return [Line(True, f"the files load: lab.yaml, models.toml, setups/{setup}/")]


def safe_values(setup: str) -> list[Line]:
    s = gc_agent.setup_of(setup)
    if not s.safe_state:
        return [Line(True, "safe values: no gas lines")]
    out = []
    for name, value in s.safe_state.items():
        limits = s.devices[name].limits
        if limits is None:
            out.append(Line(False, f"{name}: safe value {value}, but its device file has no limits"))
        elif limits[0] <= value <= limits[1]:
            out.append(Line(True, f"{name}: safe value {value} is inside {limits[0]} to {limits[1]}"))
        else:
            out.append(Line(False, f"{name}: safe value {value} is outside {limits[0]} to {limits[1]}"))
    return out


def secrets_private(here: Lab) -> list[Line]:
    """Every folder under secrets/ 0700 and every file 0600 (or stricter), the
    user's own. Names the file, never reads it."""
    root = here.secrets_dir
    if not root.is_dir():
        return [Line(False, f"no {root}: gc-agent init makes it")]
    bad = []
    me = os.getuid()
    for path in [root, *sorted(root.rglob("*"))]:
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            bad.append(f"{path.relative_to(here.root)} is a link")
        elif st.st_uid != me:
            bad.append(f"{path.relative_to(here.root)} belongs to uid {st.st_uid}")
        elif st.st_mode & 0o077:
            bad.append(f"{path.relative_to(here.root)} can be read by others "
                       f"({stat.filemode(st.st_mode)}; chmod go= it)")
    if bad:
        return [Line(False, f"secrets: {b}") for b in bad]
    return [Line(True, "secrets: every file is yours only")]


def models(here: Lab) -> list[Line]:
    from . import llm_config

    _, lines = llm_config.check_models(gc_agent.load_models(), here.secrets_dir / "llm")
    # each line is "<name> (<backend>, <id>): <ok, ... | not served | backend ...: why>"
    return [Line(line.split("): ", 1)[-1].startswith("ok"), f"model {line}") for line in lines]


def key_job(here: Lab, setup: str, docker: list[str]) -> list[Line]:
    from .deploy import compose_command

    r = subprocess.run([*compose_command(here, setup, docker), "ps", "--all", "--format", "json",
                        "tiled-keys"], capture_output=True, text=True)
    text = r.stdout.strip()
    rows = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x]
    if r.returncode != 0 or not rows:
        return [Line(False, f"Tiled's keys: the key job has not run (gc-agent up {setup})")]
    row = rows[0]
    if row.get("State") == "exited" and row.get("ExitCode") == 0:
        return [Line(True, "Tiled's keys: the key job checked the writer and the read-only key at the last start")]
    return [Line(False, f"Tiled's keys: the key job is {row.get('State')} (exit {row.get('ExitCode')}); "
                        f"gc-agent logs {setup} tiled-keys says why")]


# The one empty container a writer key's check leaves, the same the key job
# leaves in a setup's own Tiled (deployment/tiled/make_keys.py).
CHECK_NODE = "_key_check"


def tiled_writer(setup: str) -> list[Line]:
    """On an external Tiled: the writer key writes beneath the setup's node.
    It may not delete (its scopes), so the check keeps one container,
    ``_key_check``: made the first time, its metadata written after that."""
    from tiled.client import from_uri

    from .tiled_ro import read_tiled_key

    cfg = gc_agent.config_for(setup)
    node = cfg.setup.tiled.node
    client = from_uri(cfg.tiled_uri, api_key=read_tiled_key(cfg.tiled_writer_key_file))
    checked = {"checked_by": "gc-agent doctor", "at": datetime.now(timezone.utc).isoformat()}
    if CHECK_NODE in client:
        client[CHECK_NODE].update_metadata(metadata=checked)
    else:
        client.create_container(CHECK_NODE, metadata=checked)
    return [Line(True, f"Tiled: the writer key writes beneath {node} (in {node}/{CHECK_NODE}, "
                       f"kept for this check)")]


def gc_pc_shares(setup: str) -> list[Line]:
    """Our ChemStation server's folders: each an SMB mount on the host (fstab,
    a lab step). The server's container refuses to start without them."""
    from gc_automation.mounts import not_mounted

    chem = gc_agent.setup_of(setup).chemstation
    folders = [chem.comm, chem.data, chem.methods]
    missing = set(not_mounted(folders))
    return [Line(True, f"the GC PC's share at {f} is mounted") if f not in missing
            else Line(False, f"the GC PC's share at {f} is not mounted: its fstab line, then "
                             f"sudo mount {f}") for f in folders]


def notify(setup: str) -> list[Line]:
    from . import operator_actions

    result = operator_actions.notify_test(gc_agent.config_for(setup))
    if result["sent"]:
        return [Line(True, f"notifier ({result['backend']}): a test message was sent")]
    return [Line(False, f"notifier ({result['backend']}): the test message was not sent")]


def in_gateway(here: Lab, setup: str, docker: list[str]) -> list[Line]:
    """The lines `doctor-here` gives from inside the setup's gateway container."""
    from .deploy import compose_command

    r = subprocess.run([*compose_command(here, setup, docker), "exec", "-T", "gateway",
                        "gc-agent", "doctor-here", setup], capture_output=True, text=True)
    if r.returncode != 0:
        return [Line(False, f"the gateway's container doesn't answer: is {setup} started? "
                            f"(gc-agent status {setup}; gc-agent logs {setup} gateway)")]
    return [Line(ok, text) for ok, text in json.loads(r.stdout)]


# ---- in the gateway's container ---------------------------------------------------------------

# How long doctor waits for the GC's status through its server: our ChemStation
# server polls the macro's reply for up to 50 s before it gives up.
GC_STATUS_WAIT_S = 60.0
# The statuses our ChemStation server gives when the GC said nothing it could
# read (gc_automation/status.py, ErrorStatus): not an answer from the GC.
GC_NOT_ANSWERING = {"NORESPONSE", "MALFORMED"}
# What the GC itself reports when no run can start (ErrorStatus's others).
GC_ERRORS = {"ERROR", "BREAK", "POWEROFF"}

def gc_server(setup: str) -> list[Line]:
    import httpx

    from .instrument.methods import gc_device_config, list_methods

    cfg = gc_agent.config_for(setup)
    url = gc_device_config(cfg)["base_url"].rstrip("/")
    # /limits first: the server alone (its limits file). /health then asks the
    # instrument for its status, which on our ChemStation server goes through
    # the GC PC's command folder and its macro: slow or silent when ChemStation
    # or the macro isn't running, so it gets a line of its own.
    r = httpx.get(f"{url}/limits", timeout=10)
    if r.status_code != 200:
        return [Line(False, f"GC server at {url}: /limits answers {r.status_code} (its limits file?)")]
    names = list_methods(cfg)
    lines = [Line(True, f"GC server at {url} answers; its method list has {len(names)} methods")]
    try:
        health = httpx.get(f"{url}/health", timeout=GC_STATUS_WAIT_S)
    except httpx.TimeoutException:
        return lines + [Line(False, f"the GC doesn't answer through its server within "
                                    f"{GC_STATUS_WAIT_S:.0f} s: is ChemStation open on the GC PC, "
                                    "with its macro running (GCTalk_Run)?")]
    if health.status_code != 200:
        return lines + [Line(False, f"the GC's status: /health answers {health.status_code}: "
                                    f"{health.text[:200]}")]
    status = health.json().get("status")
    if status in GC_NOT_ANSWERING:
        return lines + [Line(False, f"the GC doesn't answer through its server ({status}): is "
                                    "ChemStation open on the GC PC, with its macro running "
                                    "(GCTalk_Run), and can it write its reply file?")]
    if status in GC_ERRORS:
        return lines + [Line(False, f"the GC reports {status}: is it switched on, and connected "
                                    "in ChemStation's online session?")]
    return lines + [Line(True, f"the GC answers through it: {status}")]


def gas_devices(setup: str) -> list[Line]:
    from .instrument import devices

    s = gc_agent.setup_of(setup)
    if not s.safe_state:
        return [Line(True, "gas devices: no gas lines")]
    out = []
    for name in s.safe_state:
        try:
            value = devices.load_device(s.devices[name].file).position     # one read, nothing written
            out.append(Line(True, f"{name} reads {value}"))
        except Exception as e:  # noqa: BLE001 -- each device on its own line
            out.append(Line(False, f"{name} does not read: {type(e).__name__}: {e}"))
    return out


def tiled_reads(setup: str) -> list[Line]:
    from tiled.client import from_uri

    from .tiled_ro import read_tiled_key

    cfg = gc_agent.config_for(setup)
    client = from_uri(cfg.tiled_uri, api_key=read_tiled_key(cfg.tiled_ro_key_file))
    return [Line(True, f"Tiled at {cfg.tiled_uri} answers; the read-only key reads "
                       f"({len(client)} entries at the top)")]


def here_lines(setup: str) -> list[Line]:
    return (_checked("GC server", lambda: gc_server(setup))
            + _checked("gas devices", lambda: gas_devices(setup))
            + _checked("Tiled", lambda: tiled_reads(setup)))


# ---- the command -----------------------------------------------------------------------------

def doctor(setup: str, notify_test: bool, docker: list[str] | None = None) -> list[Line]:
    here = gc_agent.lab()
    lines = _checked("the files", lambda: files_load(setup))
    if not lines[0].ok:
        return lines + [Line(False, "the rest needs the files to load")]
    docker = docker or images.docker_command()
    lines += _checked("safe values", lambda: safe_values(setup))
    if gc_agent.setup_of(setup).chemstation is not None:
        lines += _checked("the GC PC's shares", lambda: gc_pc_shares(setup))
    lines += _checked("secrets", lambda: secrets_private(here))
    lines += _checked("models", lambda: models(here))
    if gc_agent.setup_of(setup).tiled.url is None:
        lines += _checked("Tiled's keys", lambda: key_job(here, setup, docker))
    else:
        lines += _checked("Tiled's writer key", lambda: tiled_writer(setup))
    lines += _checked("the gateway", lambda: in_gateway(here, setup, docker))
    if notify_test:
        lines += _checked("notifier", lambda: notify(setup))
    return lines


def show(lines: list[Line], out=None) -> None:
    out = out or sys.stdout
    colour = out.isatty()
    for line in lines:
        mark = "ok " if line.ok else "RED"
        if colour:
            mark = f"\033[32m{mark}\033[0m" if line.ok else f"\033[31m{mark}\033[0m"
        print(f"{mark}  {line.text}", file=out)
