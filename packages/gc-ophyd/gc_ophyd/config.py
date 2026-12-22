"""Instantiate a GC device from a YAML config file.

Mirrors ``ophyd_opc_devices/config.py``'s ``load_device()`` pattern: a flat
YAML dict with reserved ``type``/``name`` keys, everything else passed
through as kwargs. ``GCDetector`` needs two pre-built collaborators (an
HTTP client and a Tiled-backed store) rather than flat signal tags, so
``_DEVICE_TYPES`` maps ``type:`` strings to factory callables
(``(name, **cfg) -> device``) instead of plain classes -- a class already
satisfies that same call shape, so ``load_device()`` itself needs no
branching.
"""

from __future__ import annotations

from typing import Callable

import yaml
from tiled.client import from_uri

from .gc_client import HTTPGCClient
from .gc_device import GCDetector
from .store import STORE_CLASSES


def _read_api_key(path: str) -> str:
    """The key in its file: ``TILED_API_KEY=<key>``, as the key job writes it,
    or the key alone, as pasted into `gc-agent secret set`."""
    with open(path) as f:
        key = f.read().rpartition("=")[2].strip()
    if not key:
        raise ValueError(f"{path}: no Tiled key in it")
    return key


def _build_gc_detector(name: str, **cfg) -> GCDetector:
    client = HTTPGCClient(
        base_url=cfg.pop("base_url"),
        method=cfg.pop("method"),
        data_dir=cfg.pop("data_dir"),
        experiment_name=cfg.pop("experiment_name"),
        timeout_s=cfg.pop("timeout_s", 1800.0),
        poll_period=cfg.pop("poll_period", 5.0),
        instrument=cfg.pop("instrument", None),
        method_dir=cfg.pop("method_dir", None),
        vial=cfg.pop("vial", None),
    )

    tiled_uri = cfg.pop("tiled_uri")
    api_key_file = cfg.pop("tiled_api_key_file", None)
    api_key = _read_api_key(api_key_file) if api_key_file else None
    tiled_client = from_uri(tiled_uri, api_key=api_key)

    layout = cfg.pop("layout", "stacked")
    try:
        store_cls = STORE_CLASSES[layout]
    except KeyError:
        raise ValueError(
            f"layout must be one of {sorted(STORE_CLASSES)}, got {layout!r}"
        ) from None
    store = store_cls(tiled_client, minutes_per_chunk=cfg.pop("minutes_per_chunk", 1.0))

    if cfg:
        raise ValueError(f"Unrecognized GC device config keys: {sorted(cfg)}")

    return GCDetector(client, store, name=name)


_DEVICE_TYPES: dict[str, Callable[..., object]] = {
    "GCDetector": _build_gc_detector,
}


def load_device(path: str, **overrides) -> object:
    """Instantiate a device from a YAML config file.

    ``overrides`` set or replace config keys for this load only, e.g. the
    campaign's ``experiment_name`` or the instance's ``tiled_uri`` on a
    device file that holds hardware only. A key the device type does not
    know is refused like one in the file; ``type`` and ``name`` cannot be
    overridden.
    """
    with open(path) as f:
        cfg = yaml.safe_load(f)

    reserved = sorted({"type", "name"} & set(overrides))
    if reserved:
        raise ValueError(f"{reserved} cannot be overridden; they come from {path}")
    device_type = cfg.pop("type")
    name = cfg.pop("name")
    cfg.update(overrides)
    factory = _DEVICE_TYPES[device_type]
    return factory(name=name, **cfg)
