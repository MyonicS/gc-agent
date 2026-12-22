"""The settings form, a prototype: lab.yaml, models.toml and a
setup's setup.yaml as fields, as VS Code's Settings UI shows settings.json.

- **The fields** come from lab_agent_gate.settings_schema (label, help, kind),
  their values from the file in the settings folder, and "in effect" from the
  copy `up` put into effect. ``*`` in a field's key becomes each name the file
  has there.
- **A change** is made to the file's text, keeping its comments and layout:
  ruamel.yaml for YAML, tomlkit for TOML. ruamel lays out some untouched
  lines its own way (a flow list over two lines joined, aligned flow
  mappings), so only the lines the change touched are taken from its output
  (``keep_layout``); if that doesn't read back as ruamel's own, its whole
  output is taken.
- The new text then goes the way an edit in the text editor goes
  (settings_edit.py): checked by the loaders, saved only if it loads and
  the file is still the one the form was made from.
"""

from __future__ import annotations

import difflib
import io
import tomllib
from pathlib import Path

import tomlkit
import yaml
from ruamel.yaml import YAML

from lab_agent_gate import settings_schema
from lab_agent_gate.settings_schema import Field

from . import files, settings_edit, settings_view
from .settings import Settings, Setup
from .settings_edit import EditRefused

MISSING = object()
EDITABLE = {"text", "number", "integer", "bool", "choice", "choices", "names"}
AGENT_SKILLS = Path(settings_schema.__file__).resolve().parent / "agent-instructions" / "skills"


# ---- reading -----------------------------------------------------------------------------------

def parse(path: str, text: str):
    """The file's values, as the loaders read them."""
    return tomllib.loads(text) if path.endswith(".toml") else yaml.safe_load(text)


def value_at(data, key: tuple[str, ...]):
    for part in key:
        if not isinstance(data, dict) or part not in data:
            return MISSING
        data = data[part]
    return data


def instances(fields: tuple[Field, ...], data) -> list[tuple[Field, tuple[str, ...]]]:
    """Each field with its key, ``*`` replaced by each name the file has
    there; a field whose place in the file isn't a mapping is left out."""
    out = []
    for field in fields:
        keys = [()]
        for part in field.key:
            nxt = []
            for key in keys:
                if part == "*":
                    here = value_at(data, key) if key else data
                    nxt += [(*key, str(name)) for name in here] if isinstance(here, dict) else []
                else:
                    nxt.append((*key, part))
            keys = nxt
        for key in keys:
            parent = value_at(data, key[:-1]) if len(key) > 1 else data
            if isinstance(parent, dict):
                out.append((field, key))
    return out


def fits(kind: str, value) -> bool:
    """Whether a value in the file is what the field's control can show."""
    if value is MISSING or value is None:
        return True
    return {"text": lambda v: isinstance(v, str),
            "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
            "bool": lambda v: isinstance(v, bool),
            "choice": lambda v: isinstance(v, str),
            "choices": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
            "names": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v),
            }.get(kind, lambda v: True)(value)


def lab_lists(settings: Settings, data, path: str) -> dict[str, list[str]]:
    """The lists a field's choices may name, from the code and the lab's files."""
    from lab_agent_gate.instrument.checks import CHECKS
    from lab_agent_gate.plans import registry

    lists = {"plans": sorted(registry()), "checks": sorted(CHECKS),
             "strategies": sorted(p.name.removeprefix("strategy-") for p in AGENT_SKILLS.glob("strategy-*")),
             "devices": [], "models": [], "backends": []}
    if isinstance(data, dict) and isinstance(data.get("devices"), dict):
        lists["devices"] = [str(n) for n in data["devices"]]
    models = data if path == "models.toml" else None
    if models is None:
        try:
            models = tomllib.loads(files.read_file(settings.settings_dir, ["models.toml"]).decode())
        except Exception:  # noqa: BLE001 -- no or no valid models.toml: no names to offer
            models = {}
    lists["models"] = sorted(models.get("models", {})) if isinstance(models.get("models"), dict) else []
    lists["backends"] = sorted(models.get("backends", {})) if isinstance(models.get("backends"), dict) else []
    return lists


def shown(value) -> str:
    """A block's value, as the form shows it."""
    return yaml.safe_dump(value, sort_keys=False, default_flow_style=False).strip()


def form(settings: Settings, setup: Setup | None, path: str) -> dict:
    """The file as fields: each one's value here, in effect, and its choices."""
    fields = settings_schema.fields_for(path)
    if fields is None:
        raise EditRefused(404, "no form for this file: edit it as text")
    parts, _ = settings_edit.target(settings, setup, path)
    data_bytes = settings_edit.current(settings, parts)
    text = data_bytes.decode("utf-8", errors="replace")
    try:
        data = parse(path, text)
    except Exception as e:  # noqa: BLE001 -- a file that doesn't parse has no fields
        raise EditRefused(422, f"{path} doesn't parse, so it has no form: edit it as text ({e})") from None
    # In effect: the setup's copy; for a lab-wide file on the Settings page,
    # the first setup's (the files page shows each setup's).
    against = setup or next(iter(settings.setups.values()), None)
    copy = settings_view.copy_in_effect(against) if against is not None else None
    effect = MISSING
    if copy is not None:
        try:
            raw = settings_view.read(copy, path)
            effect = parse(path, raw.decode()) if raw is not None else MISSING
        except Exception:  # noqa: BLE001 -- the copy in effect unreadable: no marks
            effect = MISSING
    lists = lab_lists(settings, data, path)
    out = []
    for field, key in instances(fields, data):
        value = value_at(data, key)
        kind = field.kind if fits(field.kind, value) else "block"
        if field.kind == "choice" and kind == "choice" and isinstance(value, dict):
            kind = "block"
        choices = lists[field.choices] if isinstance(field.choices, str) else list(field.choices or ())
        if kind == "choices" and isinstance(value, list):
            choices = choices + [v for v in value if v not in choices]
        if kind == "choice" and isinstance(value, str) and value not in choices:
            choices = [*choices, value]
        in_effect = value_at(effect, key) if effect is not MISSING else MISSING
        out.append({
            "key": list(key), "label": field.label, "help": field.help, "kind": kind,
            "choices": choices, "optional": field.optional, "nullable": field.nullable,
            "set": value is not MISSING, "value": None if value is MISSING else value,
            "text": shown(value) if kind == "block" and value is not MISSING else None,
            "in_effect": None if in_effect is MISSING else in_effect,
            # differs from the copy in effect (MISSING on both sides is the same)
            "changed": effect is not MISSING and in_effect != value,
        })
    return {"path": path, "hash": settings_view.content_hash(data_bytes), "fields": out, "text": text,
            "in_effect_of": against.name if effect is not MISSING else None}


# ---- changing ----------------------------------------------------------------------------------

def checked_change(fields: tuple[Field, ...], data, change: dict) -> tuple[tuple[str, ...], object]:
    """A change from the page, refused unless it is to a field the form shows
    as editable, with a value of the field's kind. Returns (key, value), the
    value MISSING to take the key out."""
    key = change.get("key")
    if not isinstance(key, list) or not key or not all(isinstance(k, str) for k in key):
        raise EditRefused(400, "a change names its key as a list of names")
    key = tuple(key)
    match = [(fld, k) for fld, k in instances(fields, data) if k == key]
    if not match:
        raise EditRefused(400, f"{'.'.join(key)}: not a field of this form")
    field = match[0][0]
    if field.kind not in EDITABLE or not fits(field.kind, value_at(data, key)) or (
            field.kind == "choice" and isinstance(value_at(data, key), dict)):
        raise EditRefused(400, f"{'.'.join(key)}: edited as text, not in the form")
    if change.get("unset"):
        if not field.optional:
            raise EditRefused(400, f"{'.'.join(key)}: can't be left out")
        return key, MISSING
    value = change.get("value")
    if value is None and field.nullable:
        return key, None
    if not fits(field.kind, value) or value is None:
        raise EditRefused(400, f"{'.'.join(key)}: not a value for a {field.kind} field")
    return key, value


def apply(settings: Settings, setup: Setup | None, path: str, base: str, changes: list) -> dict:
    """The file's text with the form's changes, and the loaders' verdict on it
    (nothing saved). Refused if the file changed since the form was made."""
    fields = settings_schema.fields_for(path)
    if fields is None:
        raise EditRefused(404, "no form for this file: edit it as text")
    parts, _ = settings_edit.target(settings, setup, path)
    now = settings_edit.current(settings, parts)
    if settings_view.content_hash(now) != base:
        raise EditRefused(409, "changed since the form was opened (saved elsewhere)")
    if not isinstance(changes, list) or not changes:
        raise EditRefused(400, "no changes")
    text = now.decode("utf-8")
    data = parse(path, text)
    checked = [checked_change(fields, data, c if isinstance(c, dict) else {}) for c in changes]
    new = changed_toml(text, checked) if path.endswith(".toml") else changed_yaml(text, checked)
    return {"text": new, "check": settings_edit.check(settings, setup, path, new)}


def set_in(node, key: tuple[str, ...], value) -> None:
    for part in key[:-1]:
        node = node[part]
    last = key[-1]
    if value is MISSING:
        if last in node:
            del node[last]
    elif isinstance(value, list) and isinstance(node.get(last), list):
        node[last].clear()                  # in place: a flow list stays one
        node[last].extend(value)
    else:
        node[last] = value


def changed_toml(text: str, changes) -> str:
    doc = tomlkit.parse(text)
    for key, value in changes:
        set_in(doc, key, value)
    return tomlkit.dumps(doc)


def ruamel() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 4096                          # never fold a long line
    # null written as null, not left empty (chemstation's vials)
    y.representer.add_representer(type(None), lambda r, _: r.represent_scalar("tag:yaml.org,2002:null", "null"))
    return y


def dump(y: YAML, data) -> str:
    out = io.StringIO()
    y.dump(data, out)
    return out.getvalue()


def changed_yaml(text: str, changes) -> str:
    y = ruamel()
    base = dump(y, y.load(text))            # ruamel's layout of the file as it is
    data = y.load(text)
    for key, value in changes:
        set_in(data, key, value)
    new = dump(y, data)
    kept = keep_layout(text, base, new)
    return kept if yaml.safe_load(kept) == yaml.safe_load(new) else new


def keep_layout(original: str, base: str, new: str) -> str:
    """``original`` with the lines that differ between ``base`` and ``new``
    (ruamel's output before and after the change) replaced, so the file's
    own layout stays everywhere the change didn't reach.

    Each changed stretch of ``base`` is found in ``original`` by the lines
    around it that the two share; the original's lines between those are
    replaced by the stretch from ``new``.
    """
    o = original.splitlines(keepends=True)
    b = base.splitlines(keepends=True)
    n = new.splitlines(keepends=True)
    in_original: dict[int, int] = {}            # a line of base -> the same line in original
    for tag, i1, i2, j1, _ in difflib.SequenceMatcher(None, b, o, autojunk=False).get_opcodes():
        if tag == "equal":
            in_original.update({i1 + k: j1 + k for k in range(i2 - i1)})
    out, done = [], 0                           # done: original's lines up to here are in out
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, b, n, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        start = next((in_original[i] + 1 for i in range(i1 - 1, -1, -1) if i in in_original), 0)
        end = next((in_original[i] for i in range(i2, len(b)) if i in in_original), len(o))
        start = max(start, done)
        out += o[done:start] + n[j1:j2]
        done = max(end, start)
    out += o[done:]
    return "".join(out)
