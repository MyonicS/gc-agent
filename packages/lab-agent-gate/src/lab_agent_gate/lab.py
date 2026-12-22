"""The lab folder: everything specific to this lab, settings and data.

``/srv/gc-agent`` by default, or ``$GC_AGENT_LAB``::

    settings/       the settings, a git repository of their own; people edit and commit them:
      lab.yaml        the page's address and user, the notifier, the rates
      models.toml     the backends and models (llm_config.py, ADR-0016)
      setups/<setup>/ setup.yaml, devices/, gc/, limits.json (manifest.py)
    secrets/        0700, each file 0600: llm/<backend>, mattermost_bot_token,
                    tiled/<setup>/writer/key, tiled/<setup>/ro/key
    data/<setup>/   state/, scratch/, exchange/, tiled/, gc-sim/, and settings/:
                    the copies of the settings `up` put into effect (settings.py)
    archive/        earlier data folders, after a fresh start
    backups/        0700
    web/, web-app/  0700: the tunnel's socket (Caddy), gc-agent-web's socket

The settings are a folder of their own,
so the lab page can see them, and only them, live: git there tracks nothing
else, and nothing else on the host is read (there are no instance files any
more).

Here: the folder's paths (``Lab``), the strict ``lab.yaml`` loader,
``gc-agent init``, ``gc-agent secret set``, and the hosts a setup's agent
must not reach, derived from the setup (``forbidden_hosts``).
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

import yaml

DEFAULT_LAB = Path("/srv/gc-agent")
# The repo's setups: the examples a lab folder's setups are made from.
REPO_SETUPS = Path(__file__).resolve().parents[4] / "setups"
EXAMPLE_SETUP = "sim-gc"

SETUP_NAME = re.compile(r"[a-z0-9-]+")


class LabError(Exception):
    """The lab folder, or one of its files, is not as it must be."""


def lab_root() -> Path:
    """``$GC_AGENT_LAB``, or /srv/gc-agent. Read at call time, so tests and
    checks can point it elsewhere."""
    return Path(os.environ.get("GC_AGENT_LAB") or DEFAULT_LAB)


@dataclass(frozen=True)
class Lab:
    """The lab folder's paths, each spelled here once.

    ``settings`` is where ``lab.yaml``, ``models.toml`` and ``setups/`` are
    read: None for ``settings/`` (on the host), or the copy in
    effect (a setup's containers, ``$GC_AGENT_SETTINGS``: settings.py)."""

    root: Path
    settings: Path | None = None

    @classmethod
    def here(cls) -> "Lab":
        settings = os.environ.get("GC_AGENT_SETTINGS")
        return cls(lab_root(), Path(settings) if settings else None)

    @property
    def settings_repo(self) -> Path:
        """``settings/``: the settings as people edit them, in git."""
        return self.root / "settings"

    @property
    def settings_root(self) -> Path:
        return self.settings or self.settings_repo

    @property
    def lab_file(self) -> Path:
        return self.settings_root / "lab.yaml"

    @property
    def models_file(self) -> Path:
        return self.settings_root / "models.toml"

    @property
    def setups_dir(self) -> Path:
        return self.settings_root / "setups"

    @property
    def secrets_dir(self) -> Path:
        return self.root / "secrets"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def archive_dir(self) -> Path:
        return self.root / "archive"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def exports_dir(self) -> Path:
        """``exports/<setup>/<campaign>.zip``: `gc-agent export`'s files (export.py)."""
        return self.root / "exports"

    @property
    def web_dir(self) -> Path:
        """The tunnel's socket: Caddy's alone."""
        return self.root / "web"

    @property
    def web_app_dir(self) -> Path:
        """gc-agent-web's socket: Caddy's and gc-agent-web's."""
        return self.root / "web-app"

    def data(self, setup: str) -> Path:
        """``data/<setup>/``: everything the setup's campaigns produce."""
        return self.data_dir / setup_name(setup)

    def setup_dir(self, setup: str) -> Path:
        return self.setups_dir / setup_name(setup)

    def about_file(self, setup: str) -> Path:
        """``data/<setup>/state/ABOUT.json``: the period's record and its check,
        written by the fresh start (fresh_start.py); in ``state/``, which the
        lab page binds, so the page reads it as it is."""
        return self.data(setup) / "state" / "ABOUT.json"

    def settings_copies(self, setup: str) -> Path:
        """``data/<setup>/settings/``: a copy of the settings per ``up`` that
        changed them, ``current`` and ``in_effect.json`` (settings.py)."""
        return self.data(setup) / "settings"

    def in_effect(self, setup: str) -> Path:
        """``data/<setup>/settings/current``: the link to the copy in effect,
        which every container of the setup reads through. The one place that
        names it."""
        return self.settings_copies(setup) / "current"

    def setup_dir_in_effect(self, setup: str) -> Path:
        """The setup's folder as its containers see it: the copy in effect
        once `up` has made one, else the lab folder's own."""
        if self.settings is None and self.in_effect(setup).is_dir():
            return self.in_effect(setup) / "setups" / setup_name(setup)
        return self.setup_dir(setup)

    def setups(self) -> list[str]:
        """Every setup in the lab folder: each folder under ``setups/``, loaded
        or not (``kill all`` must reach a setup whose files don't load)."""
        if not self.setups_dir.is_dir():
            return []
        return sorted(p.name for p in self.setups_dir.iterdir()
                      if p.is_dir() and SETUP_NAME.fullmatch(p.name))


def setup_name(name: str) -> str:
    """A setup's name, checked before it becomes part of a path."""
    if not SETUP_NAME.fullmatch(name):
        raise LabError(f"{name!r} is not a setup name (lowercase letters, digits, '-')")
    return name


# ---- lab.yaml ------------------------------------------------------------------------

DEFAULT_PAGE_URL = "http://localhost:8420"
NOTIFIERS = {"none": "null", "mattermost": "mattermost"}   # lab.yaml's word: the notifier's name
LAB_KEYS = {"page": {"url", "user", "edit_settings", "local_port"}, "notifier": {"kind", "url"},
            "rates": {"questions_per_hour", "alerts_per_hour"}}
# What the instance files held, refused by name with where it is now, so an
# old value can't look as if it still applied.
MOVED = {
    "GC_AGENT_PAGE_URL": "page.url", "GC_AGENT_PAGE_USER": "page.user",
    "LAB_AGENT_GATE_NOTIFIER": "notifier.kind", "LAB_AGENT_GATE_MATTERMOST_URL": "notifier.url",
    "LAB_AGENT_GATE_QUESTION_RATE_PER_HOUR": "rates.questions_per_hour",
    "LAB_AGENT_GATE_ALERT_RATE_PER_HOUR": "rates.alerts_per_hour",
    "LAB_AGENT_GATE_TILED_URI": "setup.yaml's tiled:",
    "LAB_AGENT_GATE_TILED_WRITER_KEY_FILE": "secrets/tiled/<setup>/writer/key, a fixed place",
    "TILED_RO_UPSTREAM": "setup.yaml's tiled:", "TILED_RO_KEY_NAME": "secrets/tiled/<setup>/ro/key, a fixed place",
    "SANDBOX_FORBIDDEN_HOSTS": "derived from the setup, not typed",
    "CODE_REF": "setup.yaml's code:", "GC_AGENT_GC_SERVER_COMPOSE": "setup.yaml's gc_server:",
    "LAB_AGENT_GATE_CAMPAIGN": "set from the page (state/active/campaign.json)",
}


@dataclass(frozen=True)
class LabSettings:
    page_url: str                 # the lab page, as the operator opens it (a question's link)
    page_user: str                # the one user Caddy names in Remote-User
    notifier: str                 # "null" | "mattermost"
    mattermost_url: str | None    # with the secret mattermost_bot_token
    question_rate_per_hour: int
    alert_rate_per_hour: int
    # The page may edit the settings files (a prototype): its bind
    # of settings/ is then writable. Off unless lab.yaml says true.
    edit_settings: bool = False
    # Also serve the page on this PC's 127.0.0.1:<local_port>, for a browser on
    # the same PC (a laptop with the simulator). Not set: only the tunnel's
    # socket, the default for a lab server.
    local_port: int | None = None


LOCAL_HOSTS = ("localhost", "127.0.0.1")


def http_url(value, where: str, *, path: bool = False) -> str:
    """http(s)://host[:port], and a path only where ``path``; nothing else."""
    if not isinstance(value, str):
        raise LabError(f"{where}: must be a URL, http(s)://host[:port]")
    parts = urlsplit(value)
    try:
        parts.port
    except ValueError:
        raise LabError(f"{where}: {value!r} has a port that is not a number") from None
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment
            or parts.username or parts.password or (parts.path.strip("/") and not path)):
        raise LabError(f"{where}: {value!r} must be http(s)://host[:port], nothing more")
    return value.rstrip("/")


def as_a_browser_sends_it(url: str) -> str:
    """The page's address as browsers put it in Host and Origin, which the page
    compares with it: in lower case, without the scheme's own port."""
    parts = urlsplit(url)
    own_port = {"http": ":80", "https": ":443"}[parts.scheme]
    return f"{parts.scheme}://{parts.netloc.lower().removesuffix(own_port).removesuffix(':')}"


def _section(raw: dict, name: str, where: str) -> dict:
    value = raw.get(name)
    if not isinstance(value, dict):
        raise LabError(f"{where}: {name}: must be a section ({', '.join(sorted(LAB_KEYS[name]))})")
    unknown = sorted(set(value) - LAB_KEYS[name])
    if unknown:
        raise LabError(f"{where}: {name}: unknown key {unknown[0]!r}; allowed: {sorted(LAB_KEYS[name])}")
    return value


def _rate(value, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise LabError(f"{where}: must be a whole number, 1 or more")
    return value


def load_lab_settings(path: Path) -> LabSettings:
    """``lab.yaml``, strictly: every key known and every value checked, each
    refusal naming the file, the key and what is wrong."""
    where = str(path)
    if not path.is_file():
        moved = old_layout(path.parent.parent)
        raise LabError(moved or f"no {path} (gc-agent init makes one)")
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        raise LabError(f"{where}: not YAML: {e}") from None
    if not isinstance(raw, dict):
        raise LabError(f"{where}: must be sections: {', '.join(LAB_KEYS)}")
    for key in raw:
        if key in MOVED:
            raise LabError(f"{where}: {key} is {MOVED[key]} now; remove it")
        if key not in LAB_KEYS:
            raise LabError(f"{where}: unknown key {key!r}; allowed: {sorted(LAB_KEYS)}")
    page = _section(raw, "page", where)
    notifier = _section(raw, "notifier", where)
    rates = _section(raw, "rates", where)

    user = page.get("user")
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", user):
        raise LabError(f"{where}: page.user: must be a user name (letters, digits, '._-')")
    kind = notifier.get("kind")
    if kind is None and "kind" in notifier:
        raise LabError(f"{where}: notifier.kind: YAML reads null as nothing; write none")
    if kind not in NOTIFIERS:
        raise LabError(f"{where}: notifier.kind: must be one of {sorted(NOTIFIERS)}")
    mattermost_url = None
    if kind == "mattermost":
        if "url" not in notifier:
            raise LabError(f"{where}: notifier.url: Mattermost needs its server's URL")
        mattermost_url = http_url(notifier["url"], f"{where}: notifier.url")
    elif "url" in notifier:
        raise LabError(f"{where}: notifier.url: only for kind mattermost; remove it")
    edit_settings = page.get("edit_settings", False)
    if not isinstance(edit_settings, bool):
        raise LabError(f"{where}: page.edit_settings: must be true or false")
    for key in ("questions_per_hour", "alerts_per_hour"):
        if key not in rates:
            raise LabError(f"{where}: rates.{key}: missing")
    page_url = as_a_browser_sends_it(http_url(page.get("url"), f"{where}: page.url"))
    local_port = page.get("local_port")
    if local_port is not None:
        if isinstance(local_port, bool) or not isinstance(local_port, int) or not 1024 <= local_port <= 65535:
            raise LabError(f"{where}: page.local_port: must be a port number, 1024 to 65535")
        # The page answers only the Host in page.url: the browser must open that.
        wanted = f"http://localhost:{local_port}"
        parts = urlsplit(page_url)
        if parts.scheme != "http" or parts.hostname not in LOCAL_HOSTS or parts.port != local_port:
            raise LabError(f"{where}: page.url: with page.local_port {local_port} it must be {wanted} "
                           f"(or http://127.0.0.1:{local_port}), the address the browser opens")
    return LabSettings(
        page_url=page_url,
        page_user=user,
        notifier=NOTIFIERS[kind],
        mattermost_url=mattermost_url,
        question_rate_per_hour=_rate(rates["questions_per_hour"], f"{where}: rates.questions_per_hour"),
        alert_rate_per_hour=_rate(rates["alerts_per_hour"], f"{where}: rates.alerts_per_hour"),
        edit_settings=edit_settings,
        local_port=local_port,
    )


# ---- gc-agent init -------------------------------------------------------------------

PRIVATE = ("secrets", "backups", "web", "web-app")      # 0700
OPEN = ("data", "archive")


def _template(name: str) -> str:
    return resources.files("lab_agent_gate").joinpath("templates", name).read_text()


def git_identity_missing(folder: Path) -> str | None:
    """What to type when git can't name who commits (no user.name or
    user.email, nor GIT_AUTHOR_*/GIT_COMMITTER_*); None when it can. Asked in ``folder``:
    a name set only in the checkout doesn't count for the settings."""
    for ident in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        done = subprocess.run(["git", "-c", "user.useConfigOnly=true", "var", ident],
                              capture_output=True, text=True, cwd=folder)
        if done.returncode != 0:
            return ("git doesn't know who commits the settings; tell it first:\n"
                    '  git config --global user.name "Your Name"\n'
                    "  git config --global user.email you@example.org")
    return None


LOCAL_PORT_LINE = "  # local_port: 8420"


def init_lab(root: Path, repo_setups: Path = REPO_SETUPS, local_page: bool = False) -> list[str]:
    """``gc-agent init``: a new lab folder at ``root``, its ``settings/`` in
    git with one commit by the user running it. Refuses a folder that isn't
    empty, and refuses before writing anything when git can't commit. With
    ``local_page``, lab.yaml's page.local_port is set: the page on this PC's
    127.0.0.1:8420, for a browser on the same PC. Returns what to do next,
    one line each."""
    try:
        root.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise LabError(f"{root} can't be made by {getpass.getuser()}; make it yours first:\n"
                       f"  sudo install -d -o {getpass.getuser()} {root}") from None
    if any(root.iterdir()):
        raise LabError(f"{root} isn't empty; gc-agent init only starts a new lab folder")
    if not os.access(root, os.W_OK):
        raise LabError(f"{root} isn't writable by {getpass.getuser()}; make it yours first:\n"
                       f"  sudo chown {getpass.getuser()} {root}")
    missing = git_identity_missing(root)        # before writing: a half-made folder can't be redone
    if missing:
        raise LabError(missing)
    lab = Lab(root)
    lab.settings_repo.mkdir()
    lab_yaml = _template("lab.yaml")
    if local_page:
        assert LOCAL_PORT_LINE in lab_yaml
        lab_yaml = lab_yaml.replace(LOCAL_PORT_LINE, LOCAL_PORT_LINE.replace("# ", "", 1) + "  ")
    lab.lab_file.write_text(lab_yaml)
    lab.models_file.write_text(_template("models.toml"))
    # The example, its links resolved: sim-gc's gc/ is Bran's text, copied.
    shutil.copytree(repo_setups / EXAMPLE_SETUP, lab.setups_dir / EXAMPLE_SETUP, symlinks=False)
    for name in PRIVATE:
        (root / name).mkdir(mode=0o700)
        (root / name).chmod(0o700)
    for name in OPEN:
        (root / name).mkdir()
    # Empty: the notifier none. The services bind it, so it exists from the start.
    token = lab.secrets_dir / "mattermost_bot_token"
    token.touch(mode=0o600)
    token.chmod(0o600)
    for args in (["init", "--quiet"], ["add", "--all"],
                 ["commit", "--quiet", "-m", "The lab's settings, from gc-agent init"]):
        done = subprocess.run(["git", "-C", str(lab.settings_repo), *args], capture_output=True, text=True)
        if done.returncode != 0:
            raise LabError(f"git {args[0]} in {lab.settings_repo} failed: {done.stderr.strip()}")
    return [f"the lab folder is {root}, its settings in {lab.settings_repo}, in git with one commit",
            "next, to try the simulator: gc-agent secret set llm/openrouter (your OpenRouter "
            "key), then gc-agent up sim-gc",
            f"for your own lab: edit {lab.lab_file} and {lab.models_file}, commit them, and set "
            "the secrets (gc-agent secret set ...)"]


def old_layout(root: Path) -> str | None:
    """What to type if ``root`` still has the settings at its top (before step
    4b moved them into ``settings/``); None if it hasn't."""
    if (root / "settings").exists() or not (root / "lab.yaml").exists():
        return None
    return (f"{root} has its settings at the top; they live in {root / 'settings'} now. Move them:\n"
            f"  cd {root} && mkdir settings && mv .git lab.yaml models.toml setups settings/\n"
            f"  git -C settings rm -q --cached .gitignore; rm -f .gitignore\n"
            f"  git -C settings commit -qm 'The settings in a folder of their own'")


# ---- secrets -------------------------------------------------------------------------

def secret_names(lab: Lab) -> list[str]:
    """Every secret this lab folder can hold: one key per backend in
    models.toml, the Mattermost bot's token, and each setup's two Tiled keys."""
    names = ["mattermost_bot_token"]
    if lab.models_file.is_file():
        try:
            backends = tomllib.loads(lab.models_file.read_text()).get("backends") or {}
        except tomllib.TOMLDecodeError as e:
            raise LabError(f"{lab.models_file}: not TOML: {e}") from None
        names += [f"llm/{name}" for name in sorted(backends) if SETUP_NAME.fullmatch(name)]
    for setup in lab.setups():
        names += [f"tiled/{setup}/writer", f"tiled/{setup}/ro"]
    return names


def secret_file(lab: Lab, name: str) -> Path:
    """Where a secret lives. A Tiled key is ``tiled/<setup>/<writer|ro>/key``,
    each in a folder of its own, so a service gets only the one it uses."""
    known = secret_names(lab)
    if name not in known:
        raise LabError(f"no secret {name!r} in this lab folder; known: {', '.join(known)}")
    path = lab.secrets_dir / name
    return path / "key" if name.startswith("tiled/") else path


def read_secret_value(stdin=None) -> str:
    """The value: typed without echo at a terminal, or read from stdin."""
    stdin = stdin or sys.stdin
    value = getpass.getpass("value (not shown): ") if stdin.isatty() else stdin.read()
    value = value.strip()
    if not value:
        raise LabError("the value is empty; nothing was written")
    if "\n" in value:
        raise LabError("the value is more than one line; nothing was written")
    return value


def private_folder(lab: Lab, folder: Path) -> Path:
    """``folder`` under ``secrets/``, it and every folder above it up to
    ``secrets/`` made 0700, none of them a link."""
    folders = [lab.secrets_dir]
    for part in folder.relative_to(lab.secrets_dir).parts:
        folders.append(folders[-1] / part)
    for f in folders:
        if f.is_symlink():
            raise LabError(f"{f} is a link; a secret is written only into a real folder")
        f.mkdir(mode=0o700, exist_ok=True)
        f.chmod(0o700)
    return folder


def set_secret(lab: Lab, name: str, value: str) -> Path:
    """Write ``secrets/<name>`` 0600, in folders 0700, atomically: a new file
    renamed over the old one, so no reader sees half a key. Never printed."""
    path = secret_file(lab, name)
    private_folder(lab, path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")   # made 0600
    try:
        with os.fdopen(fd, "w") as f:
            f.write(value + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


# ---- the hosts a setup's agent must not reach -----------------------------------------

# The host, as the containers see it on Docker's default bridge: its sshd, and
# the port the lab's own Tiled has on this PC.
DOCKER_HOST = "172.17.0.1"
DOCKER_HOST_PORTS = (22, 8000)
OWN_TILED = "tiled:8000"
SMB_PORT = 445


def host_port(url: str) -> str:
    """``host:port`` of a URL, the scheme's port if none is given."""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return f"{parts.hostname}:{port}"


def device_addresses(file: Path) -> list[str]:
    """The network addresses in a device file: a server's ``base_url``, an
    OPC gateway's ``gateway_host`` and ``gateway_port``."""
    raw = yaml.safe_load(file.read_text()) or {}
    found = []
    if isinstance(raw.get("base_url"), str):
        found.append(host_port(raw["base_url"]))
    if raw.get("gateway_host") is not None:
        found.append(f"{raw['gateway_host']}:{raw.get('gateway_port')}")
    return found


def forbidden_hosts(setup) -> list[str]:
    """The ``host:port`` the sandbox check proves the agent can't reach
    (docs/agent/safety.md §10, item 5): the setup's Tiled, its own or the
    external one; every address in its device files, the GC server's and the
    OPC gateway's among them; our ChemStation server's GC PC (its shares);
    and the Docker host. Derived, never typed, so a
    new device is in the check without anyone remembering it."""
    tiled = OWN_TILED if setup.tiled.url is None else host_port(setup.tiled.url)
    devices = [a for device in setup.devices.values() for a in device_addresses(device.file)]
    # our ChemStation server's GC PC: its shares (SMB)
    shares = [f"{setup.chemstation.pc}:{SMB_PORT}"] if setup.chemstation else []
    docker = [f"{DOCKER_HOST}:{port}" for port in DOCKER_HOST_PORTS]
    return list(dict.fromkeys([tiled, *devices, *shares, *docker]))
