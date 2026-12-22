"""models.toml: the backends and the models the agent may use, by short name.

One file per lab folder, the same for every setup: ``models.toml`` beside
``lab.yaml`` (lab.py; docs/agentic_GC_multi_model.md §1). ``load`` checks it and refuses with the
file, the entry and what is wrong. ``proxy_view`` and ``agent_view`` are what
``gc-agent compose-env`` passes to the proxy (``LLM_PROXY_MODELS``) and to the
agent (``LAB_AGENT_GATE_MODELS``), as one line of JSON each. The agent's view
holds no url, model id or routing: pi knows only the short names, the proxy
knows what they mean.

A backend's key is the file ``secrets/llm/<backend>``. The loader checks that
it exists and is not empty, and never reads it (safety doc §8).
``check_models`` (``gc-agent check-models``, and later ``gc-agent doctor``) reads
the keys to ask each backend which model ids it serves.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import httpx

# The kinds of subagent: one instructions file each, in this package's data.
ROLES_DIR = Path(__file__).resolve().parent / "agent-instructions" / "roles"

NAME = re.compile(r"[a-z0-9-]+")
THINKING = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
# How long a prompt cache lasts; Claude caches only what the request marks,
# so only a Claude model ("anthropic/...") takes the key.
CACHE = ("5m", "1h")
DEFAULT_MAX_TOKENS = 65536
MAX_LABEL = 40             # a model's label, as the page shows it
# The keys of the file, of a backend and of a model: (required, optional).
TOP_KEYS = (("start", "backends", "models"), ("roles", "test"))
BACKEND_KEYS = (("url",), ("tls_name",))
MODEL_KEYS = (("backend", "id", "context"), ("images", "max_tokens", "thinking", "routing", "cache", "label"))


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Backend:
    url: str
    tls_name: str          # "" unless the url reaches the backend through a tunnel


@dataclass(frozen=True)
class Model:
    backend: str
    id: str                # the backend's model id
    context: int           # tokens
    images: bool
    max_tokens: int
    thinking: str | None   # one of THINKING, or None: no reasoning field is sent
    routing: dict | None   # OpenRouter's "provider" object, set by the proxy
    cache: str | None      # one of CACHE, or None: pi marks nothing to cache
    label: str | None = None   # how the lab page names it ("GLM-5.3-flash"); None: its short name


@dataclass(frozen=True)
class ModelsConfig:
    start: str                     # the model pi starts a new session on
    roles: dict[str, str]          # kind of subagent -> its model
    test: str | None               # the model for checks (e2e.sh, the end checks); None: none named
    backends: dict[str, Backend]
    models: dict[str, Model]


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def load(path: Path, key_dir: Path | None, roles_dir: Path = ROLES_DIR) -> ModelsConfig:
    """Read and check ``models.toml``; the first problem found is refused.
    ``key_dir`` None leaves out the check that each backend has its key file:
    for the lab page, which has no keys (`doctor` checks them)."""

    def refuse(entry: str, what: str):
        raise ConfigError(f"{path}: {entry}: {what}")

    def table(value, entry: str) -> dict:
        if not isinstance(value, dict):
            refuse(entry, "must be a table")
        return value

    def check_keys(values: dict, entry: str, required: tuple, optional: tuple = ()) -> None:
        for key in values:
            if key not in required and key not in optional:
                refuse(entry, f"unknown key {key!r}")
        for key in required:
            if key not in values:
                refuse(entry, f"{key}: missing")

    def check_name(name: str, entry: str) -> None:
        if not NAME.fullmatch(name):
            refuse(entry, "a name is lowercase letters, digits and '-'")

    if not path.is_file():
        raise ConfigError(f"no {path} (gc-agent init makes one)")
    try:
        raw = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: not valid TOML: {e}") from None
    check_keys(raw, "top level", *TOP_KEYS)

    backends: dict[str, Backend] = {}
    for name, b in table(raw["backends"], "backends").items():
        entry = f"backends.{name}"
        check_name(name, entry)
        check_keys(table(b, entry), entry, *BACKEND_KEYS)
        url = b["url"].rstrip("/") if isinstance(b["url"], str) else ""
        if not url.endswith("/v1"):
            refuse(entry, "url must end in /v1")
        tls_name = b.get("tls_name", "")
        if not isinstance(tls_name, str):
            refuse(entry, "tls_name must be a string")
        key = key_dir / name if key_dir is not None else None
        if key is not None and not key.is_file():
            refuse(entry, f"no key file {key}")
        if key is not None and key.stat().st_size == 0:
            refuse(entry, f"the key file {key} is empty")
        backends[name] = Backend(url=url, tls_name=tls_name)

    models: dict[str, Model] = {}
    for name, m in table(raw["models"], "models").items():
        entry = f"models.{name}"
        check_name(name, entry)
        check_keys(table(m, entry), entry, *MODEL_KEYS)
        if not isinstance(m["backend"], str) or m["backend"] not in backends:
            refuse(entry, f"backend {m['backend']!r} is not in the file")
        if not isinstance(m["id"], str) or not m["id"]:
            refuse(entry, "id must be a non-empty string")
        if not _positive_int(m["context"]):
            refuse(entry, "context must be a positive whole number of tokens")
        max_tokens = m.get("max_tokens", DEFAULT_MAX_TOKENS)
        if not _positive_int(max_tokens):
            refuse(entry, "max_tokens must be a positive whole number of tokens")
        images = m.get("images", False)
        if not isinstance(images, bool):
            refuse(entry, "images must be true or false")
        thinking = m.get("thinking")
        if thinking is not None and thinking not in THINKING:
            refuse(entry, f"thinking must be one of {' '.join(THINKING)}")
        routing = m.get("routing")
        if routing is not None and not isinstance(routing, dict):
            refuse(entry, "routing must be a table")
        cache = m.get("cache")
        if cache is not None and cache not in CACHE:
            refuse(entry, f"cache must be one of {' '.join(CACHE)}")
        if cache is not None and not m["id"].startswith("anthropic/"):
            refuse(entry, "cache is for a Claude model (id anthropic/...) only")
        label = m.get("label")
        if label is not None and (not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL):
            refuse(entry, f"label must be a short name, 1 to {MAX_LABEL} characters")
        models[name] = Model(backend=m["backend"], id=m["id"], context=m["context"],
                             images=images, max_tokens=max_tokens, thinking=thinking,
                             routing=routing, cache=cache, label=label.strip() if label else None)
    if not models:
        refuse("models", "missing")

    if not isinstance(raw["start"], str) or raw["start"] not in models:
        refuse("start", f"{raw['start']!r} is not a model in the file")
    # the model checks run on, so they never fall back to the start model
    # (the lab's default) without anyone choosing it
    test = raw.get("test")
    if test is not None and (not isinstance(test, str) or test not in models):
        refuse("test", f"{test!r} is not a model in the file")
    roles: dict[str, str] = {}
    for role, model in table(raw.get("roles", {}), "roles").items():
        entry = f"roles.{role}"
        check_name(role, entry)
        if not (roles_dir / f"{role}.md").is_file():
            refuse(entry, f"no instructions file {roles_dir / f'{role}.md'}, so no such role")
        if not isinstance(model, str) or model not in models:
            refuse(entry, f"{model!r} is not a model in the file")
        roles[role] = model
    return ModelsConfig(start=raw["start"], roles=roles, test=test, backends=backends, models=models)


def proxy_view(cfg: ModelsConfig) -> dict:
    """What the proxy needs: each backend's url, each name's backend, id and routing."""
    return {
        "backends": {name: {"url": b.url, "tls_name": b.tls_name}
                     for name, b in cfg.backends.items()},
        "models": {name: {"backend": m.backend, "id": m.id, "routing": m.routing}
                   for name, m in cfg.models.items()},
    }


def agent_view(cfg: ModelsConfig) -> dict:
    """What pi and its subagents need: the names and what pi must know about each."""
    return {
        "start": cfg.start,
        "roles": dict(cfg.roles),
        "test": cfg.test,
        "models": {name: {"context": m.context, "images": m.images,
                          "max_tokens": m.max_tokens, "thinking": m.thinking,
                          "cache": m.cache}
                   for name, m in cfg.models.items()},
    }


def to_env_value(view: dict) -> str:
    """One line of JSON, without the spaces a compose env file could cut it at."""
    return json.dumps(view, separators=(",", ":"))


def check_models(cfg: ModelsConfig, key_dir: Path,
                 transport: httpx.BaseTransport | None = None,
                 timeout_s: float = 30.0) -> tuple[bool, list[str]]:
    """Ask each backend for its model list and check every model id is in it.

    One line per model: ``ok``, ``not served`` or why the backend gave no
    list. A context length the backend reports (vLLM's ``max_model_len``,
    OpenRouter's ``context_length``) is shown next to the file's; a
    difference is a warning. Lines hold model ids and numbers, never a key
    or a response body. Used by ``gc-agent check-models`` (and ``doctor``).
    """
    ok, lines = True, []
    with httpx.Client(transport=transport, timeout=timeout_s) as client:
        for backend_name, backend in cfg.backends.items():
            served, problem = _served_models(client, backend, key_dir / backend_name)
            for name, m in cfg.models.items():
                if m.backend != backend_name:
                    continue
                head = f"{name} ({backend_name}, {m.id}): "
                if problem:
                    ok = False
                    lines.append(head + f"backend {backend_name}: {problem}")
                elif m.id not in served:
                    ok = False
                    lines.append(head + "not served")
                else:
                    reported = served[m.id]
                    line = head + f"ok, context {m.context}"
                    if reported is not None and reported != m.context:
                        line = (head + f"ok, context {m.context} in the file, the backend "
                                f"reports {reported} (warning)")
                    lines.append(line)
    return ok, lines


def _served_models(client: httpx.Client, backend: Backend,
                   key_file: Path) -> tuple[dict[str, int | None], str]:
    """The backend's model ids with the context length it reports (or None),
    and "" -- or an empty dict and why there is no list."""
    key = key_file.read_text().strip()
    extensions = {"sni_hostname": backend.tls_name} if backend.tls_name else {}
    try:
        request = client.build_request("GET", f"{backend.url}/models",
                                       headers={"authorization": f"Bearer {key}"},
                                       extensions=extensions)
        response = client.send(request)
    except httpx.HTTPError as e:
        return {}, f"unreachable ({type(e).__name__})"
    if response.status_code != 200:
        return {}, f"HTTP {response.status_code}"
    try:
        data = response.json()["data"]
        served = {}
        for entry in data:
            context = entry.get("max_model_len", entry.get("context_length"))
            served[entry["id"]] = context if _positive_int(context) else None
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}, "no model list in the answer"
    return served, ""
