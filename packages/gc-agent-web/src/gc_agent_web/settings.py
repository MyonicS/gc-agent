"""What the page knows about the lab: its address, its one user, and each setup's folders.

`gc-agent up` writes it from the started setups and lab.yaml
(lab_agent_gate.gc_agent.lab_settings) into the lab project's compose file,
as `GC_AGENT_WEB_CONFIG` (JSON), so the page's container needs no settings
files and no secrets folder. Every path is the host's: compose binds each
folder at the same path.

    {"page_url": "http://localhost:8420", "user": "operator",
     "models": {"start": "opus", "test": "glm", "thinking": {"opus": "high", "glm": null}},
     "settings_dir": "/srv/gc-agent/settings",
     "setups": [{"name": "sim-gc", "state_dir": ..., "scratch_dir": ...,
                 "exchange_dir": ..., "settings_copies": ..., "bridge_socket": ...,
                 "tiled_uri": ..., "tiled_ro_key_file": ..., "gc_server_url": ...,
                 "tiled_setup_uri": ..., "tiled_node": ...}]}

`models` is the agent's view of models.toml cut to the names, the start
model (the lab's default), the test model (for checks; null: none), each
one's thinking level and the subagents' roles (each role's model): what a
new campaign may pick, and what its subagents run on. Never a url, an id or a
key.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

SETUP_NAME = re.compile(r"[a-z0-9-]+")      # lab_agent_gate.manifest's

# Who may do what; higher includes lower.
ROLES = ("viewer", "operator", "admin")


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Setup:
    name: str
    state_dir: Path          # KILL, plan.json, gas.json, the journal, the campaign records
    scratch_dir: Path        # the agent's folder: read only here, never followed through a link
    exchange_dir: Path       # runs/ (the gateway's), uploads/ (the page's)
    bridge_socket: Path      # pi-bridge's socket, through the group bridge-clients
    tiled_uri: str | None = None
    tiled_ro_key_file: Path | None = None
    gc_server_url: str | None = None     # the GC server, for /health
    settings_copies: Path | None = None  # data/<setup>/settings/: the copies `up` saved, `current` the one in effect
    tiled_setup_uri: str | None = None   # its Tiled as the setup names it (http://tiled:8000): an export records it
    tiled_node: str = ""                 # its node on an external Tiled, "" on its own


@dataclass(frozen=True)
class Models:
    start: str                          # a new campaign's model unless one is picked
    thinking: dict[str, str | None]     # every model's name -> its thinking level (None: none)
    test: str | None = None             # the model for checks and trials (models.toml's `test`)
    backends: dict[str, str] = field(default_factory=dict)   # a model's name -> its backend's name
    roles: dict[str, str] = field(default_factory=dict)      # a subagent's role -> its model (models.toml's [roles])
    labels: dict[str, str] = field(default_factory=dict)     # a model's name -> how the page names it, if it has a label


@dataclass(frozen=True)
class Settings:
    page_url: str                         # as the browser opens it; Host and Origin must match
    user: str                             # the one user, for now (Caddy's Remote-User)
    setups: dict[str, Setup]
    roles: dict[str, str] = field(default_factory=dict)   # name -> role; the user is admin
    models: Models | None = None          # None: no choice under Options, pi's start model
    settings_dir: Path | None = None      # the settings as people edit them (settings/)
    edit_settings: bool = False           # the page may save them (lab.yaml's page.edit_settings)

    @property
    def host(self) -> str:
        """What every request's Host must be: the page's host and port."""
        return urlsplit(self.page_url).netloc

    @property
    def origin(self) -> str:
        """What a POST's and the WebSocket's Origin must be."""
        parts = urlsplit(self.page_url)
        return f"{parts.scheme}://{parts.netloc}"

    def role_of(self, name: str) -> str | None:
        """A person's role; None for a name the page doesn't know (refused)."""
        if name == self.user:
            return "admin"
        return self.roles.get(name)

    def setup(self, name: str) -> Setup:
        try:
            return self.setups[name]
        except KeyError:
            raise SettingsError(f"no setup {name!r}") from None

    @classmethod
    def from_json(cls, text: str) -> "Settings":
        try:
            raw = json.loads(text)
        except ValueError as e:
            raise SettingsError(f"the page's settings are not JSON: {e}") from None
        if not isinstance(raw, dict):
            raise SettingsError("the page's settings are a JSON object")
        url = raw.get("page_url")
        parts = urlsplit(url) if isinstance(url, str) else None
        if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
            raise SettingsError(f"page_url {url!r} must be http(s)://host[:port]")
        user = raw.get("user")
        if not isinstance(user, str) or not user:
            raise SettingsError("user must be a name")
        setups = {}
        for entry in raw.get("setups", []):
            name = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not SETUP_NAME.fullmatch(name):
                raise SettingsError(f"a setup's name must be lowercase letters, digits and '-': {name!r}")
            try:
                setups[name] = Setup(
                    name=name,
                    state_dir=Path(entry["state_dir"]), scratch_dir=Path(entry["scratch_dir"]),
                    exchange_dir=Path(entry["exchange_dir"]), bridge_socket=Path(entry["bridge_socket"]),
                    tiled_uri=entry.get("tiled_uri") or None,
                    tiled_ro_key_file=Path(entry["tiled_ro_key_file"]) if entry.get("tiled_ro_key_file") else None,
                    gc_server_url=entry.get("gc_server_url") or None,
                    settings_copies=Path(entry["settings_copies"]) if entry.get("settings_copies") else None,
                    tiled_setup_uri=entry.get("tiled_setup_uri") or None, tiled_node=entry.get("tiled_node") or "")
            except KeyError as e:
                raise SettingsError(f"setup {name}: {e.args[0]} is missing") from None
        settings_dir = raw.get("settings_dir")
        edit_settings = raw.get("edit_settings", False)
        if not isinstance(edit_settings, bool):
            raise SettingsError("edit_settings must be true or false")
        return cls(page_url=url.rstrip("/"), user=user, setups=setups, models=models_from(raw.get("models")),
                   settings_dir=Path(settings_dir) if settings_dir else None, edit_settings=edit_settings)


def models_from(raw) -> Models | None:
    if raw is None:
        return None
    thinking = raw.get("thinking") if isinstance(raw, dict) else None
    if not isinstance(thinking, dict) or not thinking or not all(
            isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in thinking.items()):
        raise SettingsError("models.thinking must map each model's name to its thinking level or null")
    if raw.get("start") not in thinking:
        raise SettingsError(f"models.start {raw.get('start')!r} is not a model")
    if raw.get("test") is not None and raw["test"] not in thinking:
        raise SettingsError(f"models.test {raw['test']!r} is not a model")
    backends = raw.get("backends", {})
    if not isinstance(backends, dict) or not all(
            k in thinking and isinstance(v, str) for k, v in backends.items()):
        raise SettingsError("models.backends must map a model's name to its backend's name")
    roles = raw.get("roles", {})
    if not isinstance(roles, dict) or not all(isinstance(k, str) and v in thinking for k, v in roles.items()):
        raise SettingsError("models.roles must map a subagent's role to a model's name")
    labels = raw.get("labels", {})
    if not isinstance(labels, dict) or not all(k in thinking and isinstance(v, str) for k, v in labels.items()):
        raise SettingsError("models.labels must map a model's name to its label")
    return Models(start=raw["start"], thinking=dict(thinking), test=raw.get("test"), backends=dict(backends),
                  roles=dict(roles), labels=dict(labels))
