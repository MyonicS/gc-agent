"""pi's models.json and settings.json, from the agent's view of models.toml.

``lab-agent-gate pi-config <dir>`` writes both into pi's config dir;
prepare_pi.sh runs it before every start (docs/agentic_GC_multi_model.md §2).
The view is ``LAB_AGENT_GATE_MODELS`` (``gc-agent compose-env``): the model
names and what pi must know about each, never a url, a model id or a key.

One pi provider, ``lab``: the proxy, which knows what each name means. pi
lists only these models: it shows a built-in provider's models only when it
finds a key for it, and the container has none (checked with pi 1.1.0;
in the box the acceptance check ``pi_models`` fails unless pi lists
exactly these, whatever pi's version).
``enabledModels`` holds every name, so ``/model`` opens on them and Ctrl+P
cycles through them. A model with a thinking level is marked as reasoning,
and pi sends the level as OpenRouter's ``{"reasoning": {"effort": ...}}``
(``thinkingFormat``) and starts that model at it (``modelThinkingLevels``,
keyed by ``provider/modelId``). Without one, no reasoning field is sent.
A model with ``images`` takes image input, so pi's read tool sends image
files to it; without, pi drops the image and says so. ``maxTokens`` is the
longest answer per call, reasoning included (pi's own default, 16384, cuts
long reasoning traces); pi lowers it to what is left of the context window.

A model with ``cache`` (a Claude model) gets ``cacheControlFormat``
"anthropic": pi marks the system prompt, the last tool and the last message
as cache breakpoints, which Claude needs before it caches anything. pi sets
this by itself only for its ``openrouter`` provider and an ``anthropic/`` id;
ours is ``lab`` with short names (pi-ai openai-completions.js; every compat
key here is in pi-ai 1.5.2's compat schema).
The marks ask for one hour only where ``supportsLongCacheRetention`` is true,
the "1h" models, and only under ``PI_CACHE_RETENTION=long``, which
pi-bridge sets; the provider's compat turns it off for every other model,
so the setting changes nothing for them. pi's cache warmer is off
(``cacheWarming``): since pi 1.5.1 its default, "idle", refreshes a cache
between turns, a model call at a cost with nobody acting. It would also
need a model's ``promptCache`` lifetimes, which we do not give; the setting
does not rely on that.

The provider sends the campaign's name in ``x-lab-campaign`` on every call,
so the proxy can log what each campaign costs.
The name is written in, not ``${LAB_AGENT_GATE_CAMPAIGN}``: pi refuses a call
whose header names an unset or empty variable (pi 1.5.2,
``resolve-config-value.js``). pi reads ``$NAME`` and a leading ``!`` in a
header's value, so only a campaign's name is taken, which holds neither.
Subagents read the same file, and compaction sends the same headers.

pi 1.5.1 no longer sends ``"tools": []`` when every tool is off in a
session that used tools; the agent always has its tools, so no backend
here needs ``requiresToolsWithToolHistory``.

The other settings (pi 1.5.2 docs, settings.md): project trust "never", so
nothing in /scratch configures pi (safety doc §6); its built-in extensions
(MCP, codemode, tool search, llama.cpp) off. pi runs in RPC mode in the box,
with no screen; the TUI's settings are for `dev/local_agent.sh`: it keeps the
terminal's scrollback instead of going fullscreen, and the theme is "dark",
not "system", which asks the terminal for its colours and, with no answer
(tmux gives none), draws the operator's messages without their own
background (themes.md).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .llm_config import CACHE, THINKING

PROVIDER = "lab"
PROXY_URL = "http://llm-proxy:8080/v1"
# A campaign's name, as pi-bridge takes it (pi_bridge.pi.CAMPAIGN_NAME): one folder name.
CAMPAIGN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
CAMPAIGN_HEADER = "x-lab-campaign"
# The same for every backend until one needs others.
COMPAT = {"supportsDeveloperRole": False, "supportsReasoningEffort": False,
          "thinkingFormat": "openrouter", "supportsLongCacheRetention": False}
SETTINGS = {
    "defaultProjectTrust": "never", "collapseChangelog": True, "tuiMode": "regular",
    "theme": "dark",
    "extensions": ["-builtin:mcp", "-builtin:codemode", "-builtin:tool-search",
                   "-builtin:llama.cpp"],
    "cacheWarming": "off",
}


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def parse_agent_view(text: str | None) -> dict:
    """``LAB_AGENT_GATE_MODELS``, checked; a malformed one is refused."""
    if not text:
        raise ValueError("LAB_AGENT_GATE_MODELS must be set (gc-agent compose-env)")
    try:
        view = json.loads(text)
    except ValueError:
        raise ValueError("LAB_AGENT_GATE_MODELS is not JSON") from None
    models = view.get("models") if isinstance(view, dict) else None
    if not isinstance(models, dict) or not models:
        raise ValueError("LAB_AGENT_GATE_MODELS: no models")
    for name, m in models.items():
        if not isinstance(m, dict):
            raise ValueError(f"LAB_AGENT_GATE_MODELS: models.{name} must be an object")
        for key in ("context", "max_tokens"):
            if not _positive_int(m.get(key)):
                raise ValueError(f"LAB_AGENT_GATE_MODELS: models.{name}: {key} must be a "
                                 f"positive whole number")
        if not isinstance(m.get("images"), bool):
            raise ValueError(f"LAB_AGENT_GATE_MODELS: models.{name}: images must be true or false")
        if m.get("thinking") is not None and m["thinking"] not in THINKING:
            raise ValueError(f"LAB_AGENT_GATE_MODELS: models.{name}: thinking must be one of "
                             f"{' '.join(THINKING)}")
        if m.get("cache") is not None and m["cache"] not in CACHE:
            raise ValueError(f"LAB_AGENT_GATE_MODELS: models.{name}: cache must be one of "
                             f"{' '.join(CACHE)}")
    if view.get("start") not in models:
        raise ValueError(f"LAB_AGENT_GATE_MODELS: start {view.get('start')!r} is not a model")
    roles = view.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("LAB_AGENT_GATE_MODELS: roles must be an object")
    for role, model in roles.items():
        if model not in models:
            raise ValueError(f"LAB_AGENT_GATE_MODELS: roles.{role}: {model!r} is not a model")
    return view


def models_json(view: dict, base_url: str = PROXY_URL, campaign: str | None = None) -> dict:
    """Without a campaign, no header: its calls count as "no campaign"."""
    if campaign is not None and not CAMPAIGN.fullmatch(campaign):
        raise ValueError(f"the campaign must be a folder name, not {campaign!r}")
    models = []
    for name, m in view["models"].items():
        entry = {"id": name, "contextWindow": m["context"], "maxTokens": m["max_tokens"],
                 "input": ["text", "image"] if m["images"] else ["text"]}
        if m["thinking"] is not None:
            entry["reasoning"] = True
        if m.get("cache") is not None:
            entry["compat"] = {"cacheControlFormat": "anthropic",
                               "supportsLongCacheRetention": m["cache"] == "1h"}
        models.append(entry)
    provider = {"baseUrl": base_url, "api": "openai-completions", "apiKey": "dummy",
                "compat": COMPAT, "models": models}
    if campaign is not None:
        provider["headers"] = {CAMPAIGN_HEADER: campaign}
    return {"providers": {PROVIDER: provider}}


def settings_json(view: dict) -> dict:
    return {**SETTINGS,
            "defaultProvider": PROVIDER, "defaultModel": view["start"],
            "enabledModels": [f"{PROVIDER}/{name}" for name in view["models"]],
            "modelThinkingLevels": {f"{PROVIDER}/{name}": m["thinking"]
                                    for name, m in view["models"].items()
                                    if m["thinking"] is not None}}


def write(directory: Path, view: dict, base_url: str = PROXY_URL,
          campaign: str | None = None) -> dict:
    """Write both files into ``directory``; what pi will offer, for the log."""
    models = models_json(view, base_url, campaign)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "models.json").write_text(json.dumps(models, indent=1) + "\n")
    (directory / "settings.json").write_text(json.dumps(settings_json(view), indent=1) + "\n")
    return {"start": f"{PROVIDER}/{view['start']}",
            "models": [f"{PROVIDER}/{name}" for name in view["models"]],
            "roles": {role: f"{PROVIDER}/{model}" for role, model in view["roles"].items()}}
