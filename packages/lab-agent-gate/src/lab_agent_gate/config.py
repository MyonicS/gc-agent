"""Gateway configuration: a setup in the lab folder, or environment variables.

Everything the gateway needs to find on disk is a path here. The state and
secrets directories are never mounted into the agent container as a whole;
it gets the agent socket's directory and the exchange dir (read-only) and
its scratch dir (read-write) (safety doc §5, §6, §8).

``GatewayConfig.for_setup`` builds the config from a setup's name: its
manifest (``setups/<setup>/setup.yaml``) and ``lab.yaml``, both in the lab
folder (lab.py), or in a setup's containers in the copy in effect
(settings.py), every path derived from the name. There are no instance
files any more. ``from_env`` is the
single-setup layout, for the agent's own CLI and the tests. It has no default
file and no default folders: every path comes from its settings, so nothing
here can reach another installation's files by accident.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .lab import DEFAULT_PAGE_URL, Lab, LabError, load_lab_settings, setup_name
from .manifest import Setup, load_setup

# The setup's own Tiled, as every service of its project reaches it.
OWN_TILED_URI = "http://tiled:8000"


def setup_state_dir(name: str, lab: Lab | None = None) -> Path:
    """A setup's state directory (its kill switch, audit, journal), from its
    name alone: the kill switch must not depend on anything that can fail to load."""
    return (lab or Lab.here()).data(setup_name(name)) / "state"


def read_env_file(path: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines; comments (``#``) and blank lines are ignored,
    surrounding quotes stripped. As in Docker Compose env files, `` #`` after
    an unquoted value starts a comment."""
    out: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value[:1] not in ("'", '"') and " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        key, value = key.strip(), value.strip("'\"")
        if key:
            out[key] = value
    return out


def load_env_file(path: Path | None = None, env: dict[str, str] | None = None) -> dict[str, str]:
    """Merge ``KEY=VALUE`` lines from the env file under the real environment.

    The file is ``path`` or ``$LAB_AGENT_GATE_ENV_FILE``; there is no default
    file, so without either only the environment is read.
    Real environment variables take precedence, so a systemd ``Environment=``
    or a one-off ``VAR=... lab-agent-gate ...`` still overrides the file.
    Comments (``#``) and blank lines are ignored; surrounding quotes are
    stripped. Secrets do not belong here, only paths and URLs.
    """
    e = dict(os.environ if env is None else env)
    name = e.get("LAB_AGENT_GATE_ENV_FILE")
    p = path or (Path(name) if name else None)
    if p is None or not p.is_file():
        return e
    return read_env_file(p) | e


def tiled_address(tiled) -> str:
    """Where a setup's runs are, as every Tiled client of it opens them
    (``from_uri``): its own Tiled's root, or its node on an external one.
    Tiled's client takes a node as ``<server>/api/v1/metadata/<node>``
    (tiled 0.2.14, client/context.py, ``Context.from_any_uri``); the runs are
    then written and read beneath it."""
    if tiled.url is None:
        return OWN_TILED_URI
    return f"{tiled.url}/api/v1/metadata/{tiled.node}"


@dataclass(frozen=True)
class GatewayConfig:
    state_dir: Path
    secrets_dir: Path
    agent_sock: Path
    tiled_uri: str | None         # gateway-side Tiled access
    tiled_ro_key_file: Path       # agent-ro key (TILED_API_KEY=<key>); what `inspect` reads with
    exchange_dir: Path            # files for the agent: written here, mounted read-only for it
    llm_flag_file: Path           # the LLM proxy writes it, the watchdog reads it (same setting)
    scratch_dir: Path | None      # the agent's writable dir; the only place a run config may live
    gc_device_file: Path | None
    expected_injection_s: float   # one injection's cycle time
    notifier: str                 # "null" | "mattermost"
    mattermost_url: str | None    # server base URL with port; + secret mattermost_bot_token
    mattermost_user: str | None   # the one user the bot sends direct messages to
    question_rate_per_hour: int
    alert_rate_per_hour: int
    setup: Setup | None = None    # None: the single-setup layout (from_env)
    state_root: Path | None = None   # every setup's data on this host, <state_root>/<setup>/ (the lab's data/)
    tiled_writer_key_file: Path | None = None   # bluesky-writer key (TILED_API_KEY=<key>), runs write with it
    page_url: str = DEFAULT_PAGE_URL   # the lab page, as the operator opens it (a question's link)
    settings_copy: Path | None = None  # the copy of the settings this config was loaded from (settings.py); None: the lab folder's own

    @classmethod
    def for_setup(cls, name: str, lab: Lab | None = None) -> "GatewayConfig":
        """The setup's manifest plus lab.yaml, both in the lab folder; every
        path derived from the name, so two setups never share state (plan §3)."""
        from .plans import registry

        lab = lab or Lab.here()
        if lab.settings is not None:
            # the copy in effect now, for every file below: a swap meanwhile
            # can't give this config two copies (settings.py)
            lab = Lab(lab.root, lab.settings.resolve())
        setup = load_setup(lab.setup_dir(name), registry())
        settings = load_lab_settings(lab.lab_file)
        root = lab.data(setup.name)
        state, secrets = setup_state_dir(setup.name, lab), lab.secrets_dir
        keys = secrets / "tiled" / setup.name
        return cls(
            state_dir=state,
            secrets_dir=secrets,
            agent_sock=state / "agent-socket" / "agent.sock",
            tiled_uri=tiled_address(setup.tiled),
            tiled_ro_key_file=keys / "ro" / "key",
            exchange_dir=root / "exchange",
            llm_flag_file=state / "llm-proxy" / "LLM_DOWN",
            scratch_dir=root / "scratch",
            gc_device_file=setup.devices[setup.gc.device].file,
            expected_injection_s=setup.gc.expected_injection_s,
            notifier=settings.notifier,
            mattermost_url=settings.mattermost_url,
            mattermost_user=setup.operator,
            question_rate_per_hour=settings.question_rate_per_hour,
            alert_rate_per_hour=settings.alert_rate_per_hour,
            setup=setup,
            state_root=lab.data_dir,
            tiled_writer_key_file=keys / "writer" / "key",
            page_url=settings.page_url,
            settings_copy=lab.settings,
        )

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "GatewayConfig":
        e = load_env_file() if env is None else env
        gc_device = e.get("LAB_AGENT_GATE_GC_DEVICE_FILE")
        scratch = e.get("LAB_AGENT_GATE_SCRATCH_DIR")
        missing = [k for k in ("LAB_AGENT_GATE_STATE_DIR", "LAB_AGENT_GATE_SECRETS_DIR")
                   if not e.get(k)]
        if missing:
            raise LabError(f"{' and '.join(missing)} must be set (no default folders)")
        state = Path(e["LAB_AGENT_GATE_STATE_DIR"])
        secrets = Path(e["LAB_AGENT_GATE_SECRETS_DIR"])
        return cls(
            state_dir=state,
            secrets_dir=secrets,
            # The agent socket has a directory of its own: that directory is
            # what the container mounts, so nothing else in the state dir is in it.
            agent_sock=Path(e.get("LAB_AGENT_GATE_AGENT_SOCK", str(state / "agent-socket" / "agent.sock"))),
            tiled_uri=e.get("LAB_AGENT_GATE_TILED_URI") or None,
            tiled_ro_key_file=Path(e.get("TILED_RO_KEY_FILE", str(secrets / "tiled_ro_key"))),
            exchange_dir=Path(e.get("LAB_AGENT_GATE_EXCHANGE_DIR", str(state / "exchange"))),
            llm_flag_file=Path(e.get("LLM_PROXY_FLAG", str(state / "llm-proxy" / "LLM_DOWN"))),
            scratch_dir=Path(scratch) if scratch else None,
            gc_device_file=Path(gc_device) if gc_device else None,
            expected_injection_s=float(e.get("LAB_AGENT_GATE_EXPECTED_INJECTION_S", "540")),
            notifier=e.get("LAB_AGENT_GATE_NOTIFIER", "null"),
            mattermost_url=e.get("LAB_AGENT_GATE_MATTERMOST_URL") or None,
            mattermost_user=e.get("LAB_AGENT_GATE_MATTERMOST_USER") or None,
            question_rate_per_hour=int(e.get("LAB_AGENT_GATE_QUESTION_RATE_PER_HOUR", "10")),
            alert_rate_per_hour=int(e.get("LAB_AGENT_GATE_ALERT_RATE_PER_HOUR", "30")),
        )

    # Derived paths -- one place to spell them.
    @property
    def kill_file(self) -> Path:
        return self.state_dir / "KILL"

    @property
    def audit_file(self) -> Path:
        return self.state_dir / "audit.jsonl"

    @property
    def journal_dir(self) -> Path:
        return self.state_dir / "journal"

    @property
    def notify_file(self) -> Path:
        return self.state_dir / "notify.jsonl"

    @property
    def plan_status_file(self) -> Path:
        """Which plan is running, if any (`runner.py`; the watchdog reads it)."""
        return self.state_dir / "plan.json"

    @property
    def plan_request_file(self) -> Path:
        """The run that was asked for: its checked config and its tag (the API
        writes it, the run reads it)."""
        return self.state_dir / "plan_request.json"

    @property
    def runner_lock_file(self) -> Path:
        """Held by the setup's runner while it is alive (``runner_loop.RunnerLock``)."""
        return self.state_dir / "runner.lock"

    def setups_with_campaign(self, campaign: str) -> list[str]:
        """The other setups on this host that have runs in ``campaign`` (a
        campaign belongs to one setup). Empty in the single-setup layout."""
        if self.setup is None or self.state_root is None or not self.state_root.is_dir():
            return []
        return sorted(d.name for d in self.state_root.iterdir()
                      if d.name != self.setup.name
                      and (d / "exchange" / "runs" / campaign).is_dir())

    def ensure_dirs(self) -> None:
        for d in (self.state_dir, self.journal_dir, self.exchange_dir,
                  self.llm_flag_file.parent, *([self.scratch_dir] if self.scratch_dir else [])):
            d.mkdir(parents=True, exist_ok=True)
        # Only the owner gets into the socket's directory (uvicorn makes the
        # socket itself 0666); the agent container mounts this directory.
        self.agent_sock.parent.mkdir(parents=True, exist_ok=True)
        self.agent_sock.parent.chmod(0o700)

    def read_secret(self, name: str) -> str | None:
        """A secret is one file in the secrets dir; missing means None."""
        path = self.secrets_dir / name
        if not path.is_file():
            return None
        return path.read_text().strip() or None
