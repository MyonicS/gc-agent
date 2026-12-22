"""What each settings key means, for the page's settings form (a prototype).

The loaders (lab.py, manifest.py, llm_config.py) stay the only rulebook: the
form's every change is checked by them before it is saved. This file only
says, for each key a person may set: its label, one line of help, and the
kind of control the form shows. A test (tests/test_settings_schema.py) fails
when a loader takes a key this file doesn't describe, or the other way round.

``key`` is the path into the file; ``*`` stands for each name the file
already has there (a model, a device, a role): the form edits what exists
and never adds or removes a name, that is done in the text.

Kinds:
- ``text``, ``number``, ``integer``, ``bool``: one value;
- ``choice``: one of ``choices``; ``choices``: several of them, each once;
- ``names``: a list of free names (method names);
- ``fixed``: shown, not changed here (``schema``, a setup's ``name``);
- ``block``: a nested value the form doesn't edit, shown and edited as text.

``choices`` is a tuple, or the name of a list the page fills in from the
lab: ``plans``, ``checks``, ``strategies``, ``devices`` (the setup's
device names), ``models`` and ``backends`` (models.toml's names).

A field whose value in the file isn't of its kind (``gc_server`` as a
``chemstation:`` block, ``tiled`` as an ``external:`` one) is shown as a
block; the block's own fields are listed under it and show where it exists.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    key: tuple[str, ...]
    label: str
    help: str
    kind: str
    choices: tuple[str, ...] | str | None = None
    optional: bool = False          # may be left out: the form offers "not set"
    nullable: bool = False          # null is a value of its own (chemstation's vials)


KINDS = ("text", "number", "integer", "bool", "choice", "choices", "names", "fixed", "block")


def f(key: str, label: str, help: str, kind: str, choices=None, **options) -> Field:
    return Field(tuple(key.split(".")), label, help, kind, choices, **options)


LAB_YAML = (
    f("page.url", "Page address", "The web interface as you open it, http(s)://host[:port]: the link in a "
      "question's message, and the Host every request must carry.", "text"),
    f("page.user", "Page user", "The one person the page knows, as Caddy names them; an admin.", "text"),
    f("page.edit_settings", "Edit settings in the page",
      "Lets an admin edit these files in the page (a prototype). The page saves; people still commit "
      "and type gc-agent up.", "bool", optional=True),
    f("page.local_port", "Local port", "Also serve the page on this PC's 127.0.0.1 at this port, for a "
      "browser on the same PC; page.url is then http://localhost:<port>. Not set: only through the "
      "SSH tunnel.", "integer", optional=True),
    f("notifier.kind", "Notifier", "Where questions and alerts go: none, or Mattermost (then its URL, "
      "and the secret mattermost_bot_token).", "choice", ("none", "mattermost")),
    f("notifier.url", "Mattermost URL", "The Mattermost server, http(s)://host[:port]; only for the "
      "mattermost notifier.", "text", optional=True),
    f("rates.questions_per_hour", "Questions per hour", "At most this many questions an hour, per setup.",
      "integer"),
    f("rates.alerts_per_hour", "Alerts per hour", "At most this many alerts an hour, per setup.", "integer"),
)

SETUP_YAML = (
    f("schema", "Schema", "The layout of this file; changed only with the code.", "fixed"),
    f("name", "Name", "The setup's name, the same as its folder.", "fixed"),
    f("description", "Description", "One line: what the rig is. The agent reads it.", "text"),
    f("operator", "Operator", "The Mattermost user questions and alerts go to.", "text"),
    f("code", "Code", "The tag or commit of GC-agent this setup runs; not set: the checkout's HEAD.",
      "text", optional=True),
    f("gc.device", "GC device", "The GC's name under devices.", "choice", "devices"),
    f("gc.skill", "GC skill", "The folder of the agent's text about this GC (with SKILL.md), "
      "relative to this setup's folder.", "text"),
    f("gc.expected_injection_s", "Expected injection (s)", "One injection's cycle time, the oven's "
      "cool-down included: the agent's time estimates use it.", "number"),
    f("gc.templates", "Templates", "The starting methods a fresh start keeps on the GC PC; every "
      "other method is archived.", "names", optional=True),
    f("gc_server", "GC server", "Where the GC server comes from: gc-sim (the simulated GC, in the "
      "setup's project), external (outside it), or a chemstation: block (our server for a GC PC).",
      "choice", ("gc-sim", "external")),
    f("gc_server.chemstation.pc", "GC PC", "The GC PC's address or host name.", "text"),
    f("gc_server.chemstation.start_timeout_s", "Start timeout (s)", "How long the server waits for "
      "ChemStation to start a run.", "number"),
    f("gc_server.chemstation.vials", "Vials", "The autosampler's vials as ChemStation numbers them "
      "('101-116', '101,103'); null for a GC without one.", "text", nullable=True),
    f("gc_server.chemstation.folders", "Folders", "Where the host mounts the GC PC's command, data "
      "and method folders, with ChemStation's names for the last two.", "block"),
    f("tiled", "Tiled", "Where the runs are stored: own (the setup's own Tiled), or an external: block.",
      "choice", ("own",)),
    f("tiled.external.url", "Tiled URL", "The external Tiled, http(s)://host[:port].", "text"),
    f("tiled.external.node", "Tiled node", "The node the setup writes beneath, names joined by '/'.",
      "text"),
    f("devices", "Devices", "Each device's name and its file in this folder.", "block"),
    f("safe_state.*", "Safe value", "The value the kill switch and the end of every run set this "
      "device to; within its file's limits.", "number"),
    f("checks", "Checks", "What every GC method must pass before it runs (their numbers are in "
      "limits.json).", "choices", "checks"),
    f("plans", "Plans", "The plans the agent may run here.", "choices", "plans"),
    f("strategies", "Strategies", "The agent's strategy skills offered here.", "choices", "strategies"),
)

MODELS_TOML = (
    f("start", "Start model", "The model a new chat starts on: the lab's default.", "choice", "models"),
    f("test", "Test model", "The model checks run on (e2e.sh, the end checks); not set: they need "
      "one named.", "choice", "models", optional=True),
    f("roles.*", "Subagent model", "The model this kind of subagent runs on.", "choice", "models"),
    f("backends.*.url", "URL", "The backend's address, ending in /v1. Its key is the secret "
      "llm/<backend>.", "text"),
    f("backends.*.tls_name", "TLS name", "Only when the URL reaches the backend through a tunnel.",
      "text", optional=True),
    f("models.*.backend", "Backend", "The backend that serves it.", "choice", "backends"),
    f("models.*.id", "Model id", "The backend's id for the model.", "text"),
    f("models.*.context", "Context (tokens)", "Its context window; the backends don't report it.",
      "integer"),
    f("models.*.images", "Images", "Whether it reads images.", "bool", optional=True),
    f("models.*.max_tokens", "Max output (tokens)", "The most it may write in one answer; not set: "
      "65536.", "integer", optional=True),
    f("models.*.thinking", "Thinking", "How hard it reasons; not set: no reasoning field is sent.",
      "choice", ("off", "minimal", "low", "medium", "high", "xhigh", "max"), optional=True),
    f("models.*.cache", "Prompt cache", "How long a prompt cache lasts; a Claude model only.",
      "choice", ("5m", "1h"), optional=True),
    f("models.*.label", "Label", "How the page names it (up to 40 characters); not set: its short name.",
      "text", optional=True),
    f("models.*.routing", "Routing", "OpenRouter's provider object, set by the proxy.", "block",
      optional=True),
)


def fields_for(path: str) -> tuple[Field, ...] | None:
    """The form's fields for a settings file, by its path in the settings
    folder; None for a file the form doesn't cover (edited as text)."""
    if path == "lab.yaml":
        return LAB_YAML
    if path == "models.toml":
        return MODELS_TOML
    parts = path.split("/")
    if len(parts) == 3 and parts[0] == "setups" and parts[2] == "setup.yaml":
        return SETUP_YAML
    return None
