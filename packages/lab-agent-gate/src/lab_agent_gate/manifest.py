"""A setup's manifest, ``setups/<setup>/setup.yaml`` (ADR-0012, ADR-0013).

The manifest says what a setup is: its GC, its hardware (one device file
each), the safe value of every device that is not the GC, the checks every
GC method must pass (``instrument/checks.py``; ``checks: []`` for none) and
the plans it offers; and since schema 3
where its GC server comes from (``gc_server``), which Tiled it writes to
(``tiled``; for our ChemStation server, where the host mounts the GC PC's
folders), the code it runs (``code``, optional) and the GC's starting
methods (``gc.templates``, optional; a fresh start needs them). It is loaded strictly: any unknown key, a missing
file, a device without a safe value, a device class that is not on the
allowed list (``instrument/devices.py``), a check that is not on its list or
cannot run (no ``limits.json``, or not what the check needs in it) or a plan
the registry lacks refuses the whole setup. ``load_safe_state`` is the safe
path's own reader: only the devices and their safe values, so a setup that
refuses every run can still have its gas closed.
``interlocks`` is reserved and refused by name, so a manifest that has it
cannot look as if it were protected by it.

A device's limits are in its device file and mirror the hardware's own (the
HTE Control PC for the MFCs). The device refuses a value outside them; the
manifest only checks that each safe value is inside them.

The setup lives in the lab folder, ``setups/<setup>/`` (lab.py); the repo's
``setups/`` are the examples. Keys are not in the manifest: they are
secrets, at fixed places (``secrets/tiled/<setup>/``).
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

import yaml

from .instrument.devices import GC_DETECTOR, DeviceError, device_class

SCHEMA = 3
MANIFEST_KEYS = {"schema", "name", "description", "operator", "gc", "devices", "safe_state",
                 "checks", "plans", "strategies", "gc_server", "tiled"}
OPTIONAL_KEYS = {"code"}
GC_KEYS = {"device", "skill", "expected_injection_s"}
GC_OPTIONAL = {"templates"}
RESERVED = {"interlocks"}   # refused until the code behind it exists

SETUP_NAME = re.compile(r"[a-z0-9-]+")
DEVICE_NAME = re.compile(r"[A-Za-z0-9_-]+")
CODE = re.compile(r"[A-Za-z0-9_.-]{1,128}")        # a tag or commit; it becomes an image tag
METHOD_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")
TILED_NODE = re.compile(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*")
# Where a setup's GC server comes from: each name its compose file, which
# ships with GC-agent (relative to the repo), or None: a server outside the
# setup's project, reached only at the address in its gc device file.
# chemstation is a block, not a bare name: where the GC PC's folders are
# mounted.
GC_SERVERS = {"gc-sim": "packages/gc-sim/compose.yaml", "external": None,
              "chemstation": "packages/gc-automation/compose.yaml"}
# The address our ChemStation server has in the setup's project: its gc
# device file must name it (packages/gc-automation/compose.yaml).
CHEMSTATION_URL = "http://gc-server:8000"
CHEMSTATION_KEYS = {"pc", "folders", "start_timeout_s", "vials"}
CHEMSTATION_FOLDERS = {"comm": {"mount"}, "data": {"mount", "chemstation"},
                       "methods": {"mount", "chemstation"}}
# Plain names only: they go into GC_PATH_MAP (`;` and `=` separate it) and
# into compose's env file (`$`, `#` and quotes would be read there).
HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
MOUNT = re.compile(r"/[A-Za-z0-9_./-]+")
CHEMSTATION_FOLDER = re.compile(r"[A-Za-z]:\\[A-Za-z0-9_.\\ -]*")
VIALS = re.compile(r"\d+(-\d+)?(,\d+(-\d+)?)*")
# Not a setup's name: `lab` is the lab project (the page and Caddy, shared by
# every setup), so a setup of that name could never be started.
RESERVED_NAMES = {"lab": "lab is the lab project's name (the page and Caddy); name the setup otherwise",
                  "all": "all is reserved (`gc-agent kill all`)"}


class ManifestError(Exception):
    pass


@dataclass(frozen=True)
class Gc:
    device: str                       # its name under `devices`
    skill: Path                       # the agent's instrument skill (a directory with SKILL.md)
    expected_injection_s: float       # one injection's cycle time
    templates: tuple[str, ...] = ()   # the starting methods a fresh start keeps


@dataclass(frozen=True)
class Tiled:
    """The setup's own Tiled (``url`` None), or an external one: its address
    and the node the setup writes beneath."""
    url: str | None = None
    node: str | None = None


@dataclass(frozen=True)
class ChemStation:
    """Our ChemStation server's settings: the GC PC, and where the host
    mounts its three folders (fstab, a lab step), with ChemStation's names
    for the data and method folders. `up` derives the server's variables
    from them (gc_agent.compose_env)."""
    pc: str                    # the GC PC's address
    comm: str                  # the command folder, as the host mounts it
    data: str
    methods: str
    data_name: str             # the data folder, as ChemStation names it
    methods_name: str
    start_timeout_s: float     # GC_START_TIMEOUT
    vials: str | None = None   # GC_ALS_VIALS, for a GC with an autosampler

    @property
    def path_map(self) -> str:
        return f"{self.data_name}={self.data};{self.methods_name}={self.methods}"


@dataclass(frozen=True)
class Device:
    file: Path
    type: str                                 # the device class (`type:` in its file)
    limits: tuple[float, float] | None        # `limits:` in its file; the GC has none


@dataclass(frozen=True)
class Setup:
    name: str
    description: str
    operator: str
    root: Path
    gc: Gc
    devices: dict[str, Device]
    safe_state: dict[str, float]      # every device but the GC, by name
    checks: tuple[str, ...]           # every GC method must pass these (instrument/checks.py)
    plans: tuple[str, ...]
    strategies: tuple[str, ...]       # the agent's strategy skills, strategy-<name>
    gc_server: str = "external"       # a name in GC_SERVERS
    tiled: Tiled = Tiled()
    chemstation: ChemStation | None = None   # gc_server chemstation's block
    code: str | None = None           # the tag or commit this setup runs; None: the checkout's HEAD

    @property
    def gc_server_compose(self) -> str | None:
        """The GC server's compose file, relative to the repo, or None."""
        return GC_SERVERS[self.gc_server]


def _check_keys(keys, allowed: set[str], where: str) -> None:
    for key in keys:
        if key in RESERVED:
            raise ManifestError(f"{where}: {key!r} is reserved, not enforced yet; remove it "
                                "(ADR-0013)")
        if key not in allowed:
            raise ManifestError(f"{where}: unknown key {key!r}; allowed: {sorted(allowed)}")


def _require(raw: dict, keys, where: str) -> None:
    missing = sorted(set(keys) - set(raw))
    if missing:
        raise ManifestError(f"{where}: missing {missing}")


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"{where}: must be a non-empty string")
    return value


def _number(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ManifestError(f"{where}: must be a number")
    return float(value)


def _mapping(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise ManifestError(f"{where}: must be a mapping")
    return value


def _yaml_mapping(file: Path, where: str) -> dict:
    try:
        return _mapping(yaml.safe_load(file.read_text()), where)
    except yaml.YAMLError as e:
        raise ManifestError(f"{where}: not YAML: {e}") from None


def _file_in(root: Path, value, where: str, *, directory: bool = False,
             within: Path | None = None) -> Path:
    """A path in the setup directory (or in ``within``) that exists; nothing outside it."""
    path = (root / _text(value, where)).resolve()
    if within is not None:
        if not path.is_relative_to(within.resolve()):
            raise ManifestError(f"{where}: {value!r} is outside the setups directory")
    elif not path.is_relative_to(root.resolve()):
        raise ManifestError(f"{where}: {value!r} is outside the setup directory")
    if directory and not path.is_dir():
        raise ManifestError(f"{where}: no directory {value!r} in {root}")
    if not directory and not path.is_file():
        raise ManifestError(f"{where}: no file {value!r} in {root}")
    return path


def _device(file: Path, where: str) -> Device:
    """The device file's type and limits (the device itself is built for each run).
    The type must be on the list of allowed classes (``instrument/devices.py``)."""
    raw = _yaml_mapping(file, where)
    type_name = _text(raw.get("type"), f"{where}: type")
    try:
        device_class(type_name)
    except DeviceError as e:
        raise ManifestError(f"{where}: {e}") from None
    limits = raw.get("limits")
    if limits is not None:
        if not isinstance(limits, list) or len(limits) != 2:
            raise ManifestError(f"{where}: limits must be [low, high]")
        limits = (_number(limits[0], f"{where}: limits"), _number(limits[1], f"{where}: limits"))
    return Device(file, type_name, limits)


def _gc(root: Path, spec, devices: dict, where: str) -> Gc:
    spec = _mapping(spec, where)
    _check_keys(spec, GC_KEYS | GC_OPTIONAL, where)
    _require(spec, GC_KEYS, where)
    device = _text(spec["device"], f"{where}.device")
    if device not in devices:
        raise ManifestError(f"{where}.device: {device!r} is not listed under devices")
    if devices[device].type != GC_DETECTOR:
        raise ManifestError(f"{where}.device: the GC's device must be a {GC_DETECTOR}, "
                            f"not a {devices[device].type}")
    # Another setup's skill may be linked in: the simulated on-line GC reads Bran's
    # own text, not a copy (ADR-0015).
    skill = _file_in(root, spec["skill"], f"{where}.skill", directory=True, within=root.parent)
    if not (skill / "SKILL.md").is_file():
        raise ManifestError(f"{where}.skill: no SKILL.md in {spec['skill']!r}")
    seconds = _number(spec["expected_injection_s"], f"{where}.expected_injection_s")
    if seconds <= 0:
        raise ManifestError(f"{where}.expected_injection_s: must be a positive number")
    templates = spec.get("templates", [])
    if (not isinstance(templates, list)
            or not all(isinstance(t, str) and METHOD_NAME.fullmatch(t) for t in templates)):
        raise ManifestError(f"{where}.templates: must be a list of method names "
                            "(letters, digits, '_', '.', '-')")
    if len(set(templates)) != len(templates):
        raise ManifestError(f"{where}.templates: lists a method twice")
    return Gc(device, skill, seconds, tuple(templates))


def _gc_server(value, where: str) -> tuple[str, ChemStation | None]:
    """``gc-sim``, ``external``, or ``{chemstation: {...}}``."""
    names = sorted(n for n in GC_SERVERS if n != "chemstation")
    if isinstance(value, dict) and set(value) == {"chemstation"}:
        return "chemstation", _chemstation(value["chemstation"], f"{where}.chemstation")
    if value == "chemstation":
        raise ManifestError(f"{where}: chemstation is a block: {{chemstation: {{pc, folders, "
                            "start_timeout_s, vials}}}} (the repo's setups/bran is the example)")
    if not isinstance(value, str) or value not in names:
        raise ManifestError(f"{where}: must be one of {names}, or a chemstation: block")
    return value, None


def _chemstation(spec, where: str) -> ChemStation:
    spec = _mapping(spec, where)
    _check_keys(spec, CHEMSTATION_KEYS, where)
    _require(spec, CHEMSTATION_KEYS, where)
    pc = _text(spec["pc"], f"{where}.pc")
    if not HOST.fullmatch(pc):
        raise ManifestError(f"{where}.pc: {pc!r} must be an address or a host name")
    folders = _mapping(spec["folders"], f"{where}.folders")
    _check_keys(folders, set(CHEMSTATION_FOLDERS), f"{where}.folders")
    _require(folders, CHEMSTATION_FOLDERS, f"{where}.folders")
    mounts, names = {}, {}
    for name, keys in CHEMSTATION_FOLDERS.items():
        at = f"{where}.folders.{name}"
        folder = _mapping(folders[name], at)
        _check_keys(folder, keys, at)
        _require(folder, keys, at)
        mount = _text(folder["mount"], f"{at}.mount").rstrip("/") or "/"
        if (not MOUNT.fullmatch(mount) or mount == "/"
                or any(part in (".", "..") for part in mount.split("/"))):
            raise ManifestError(f"{at}.mount: {folder['mount']!r} must be an absolute path on the "
                                "host, of letters, digits, '_', '.', '-'")
        mounts[name] = mount
        if "chemstation" in keys:
            chem = _text(folder["chemstation"], f"{at}.chemstation")
            if not CHEMSTATION_FOLDER.fullmatch(chem) or chem != chem.strip():
                raise ManifestError(f"{at}.chemstation: {chem!r} must be a Windows folder such as "
                                    "'C:\\cs_data\\1\\Data', of letters, digits, '_', '.', '-', spaces")
            names[name] = chem
    seen = list(mounts.values())
    for a in seen:
        for b in seen:
            if a != b and Path(a).is_relative_to(b):
                raise ManifestError(f"{where}.folders: {a} is inside {b}: three folders of their own")
    if len(set(seen)) != len(seen):
        raise ManifestError(f"{where}.folders: a mount is named twice")
    seconds = _number(spec["start_timeout_s"], f"{where}.start_timeout_s")
    if seconds <= 0:
        raise ManifestError(f"{where}.start_timeout_s: must be a positive number")
    vials = spec["vials"]
    if vials is not None and (not isinstance(vials, str) or not VIALS.fullmatch(vials)):
        raise ManifestError(f"{where}.vials: must be null, or vials as ChemStation numbers them, "
                            "e.g. '101-116' or '101,103'")
    return ChemStation(pc=pc, comm=mounts["comm"], data=mounts["data"], methods=mounts["methods"],
                       data_name=names["data"], methods_name=names["methods"],
                       start_timeout_s=seconds, vials=vials)


def _windows_folder(path: str) -> str:
    import ntpath

    return ntpath.normpath(path).rstrip("\\").lower()


def _gc_file_matches(chem: ChemStation, file: Path, where: str) -> None:
    """The gc device file must name our server and ChemStation's folders as the
    block does: the server refuses every run otherwise (its GC_PATH_MAP)."""
    raw = _mapping(yaml.safe_load(file.read_text()) or {}, where)
    if raw.get("base_url") != CHEMSTATION_URL:
        raise ManifestError(f"{where}: base_url must be {CHEMSTATION_URL}, the server in the "
                            f"setup's project (gc_server: chemstation), not {raw.get('base_url')!r}")
    for key, name in (("data_dir", chem.data_name), ("method_dir", chem.methods_name)):
        value = raw.get(key)
        if not isinstance(value, str) or _windows_folder(value) != _windows_folder(name):
            raise ManifestError(f"{where}: {key} {value!r} is not the folder gc_server.chemstation "
                                f"names for it ({name!r})")


def _tiled(value, where: str) -> Tiled:
    """``own``, or ``{external: {url: http(s)://host[:port], node: a/b}}``."""
    from urllib.parse import urlsplit

    if value == "own":
        return Tiled()
    if not isinstance(value, dict) or set(value) != {"external"}:
        raise ManifestError(f"{where}: must be own, or external: with url and node")
    spec = _mapping(value["external"], f"{where}.external")
    _check_keys(spec, {"url", "node"}, f"{where}.external")
    _require(spec, {"url", "node"}, f"{where}.external")
    url = _text(spec["url"], f"{where}.external.url").rstrip("/")
    parts = urlsplit(url)
    try:
        parts.port
    except ValueError:
        raise ManifestError(f"{where}.external.url: {url!r} has a port that is not a number") from None
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query
            or parts.fragment or parts.username or parts.password):
        raise ManifestError(f"{where}.external.url: {url!r} must be http(s)://host[:port], nothing more; "
                            "the node goes in node")
    node = _text(spec["node"], f"{where}.external.node")
    if not TILED_NODE.fullmatch(node) or any(part in (".", "..") for part in node.split("/")):
        raise ManifestError(f"{where}.external.node: {node!r} must be names joined by '/', "
                            "letters, digits, '_', '.', '-'")
    return Tiled(url=url, node=node)


def _safe_state(raw, devices: dict[str, Device], gc: str, where: str) -> dict[str, float]:
    """One safe value for every device but the GC, inside that device's limits."""
    raw = _mapping(raw if raw is not None else {}, where)
    unknown = sorted(set(raw) - set(devices))
    if unknown:
        raise ManifestError(f"{where}: {unknown} not listed under devices")
    if gc in raw:
        raise ManifestError(f"{where}: the GC {gc!r} has no safe value; remove it")
    missing = sorted(set(devices) - set(raw) - {gc})
    if missing:
        raise ManifestError(f"{where}: no safe value for {missing}")
    return {name: _safe_value(value, devices[name], f"{where}.{name}")
            for name, value in raw.items()}


def _safe_value(value, device: Device, where: str) -> float:
    """A safe value: a number, for a device that can be set, inside its limits."""
    value = _number(value, where)
    if not device_class(device.type).settable:
        raise ManifestError(f"{where}: a {device.type} cannot be set, so it has no safe value")
    if device.limits is None:
        raise ManifestError(f"{where}: its device file has no limits")
    low, high = device.limits
    if not low <= value <= high:
        raise ManifestError(f"{where}: {value} is outside its limits [{low}, {high}]")
    return value


@dataclass(frozen=True)
class SafeDevice:
    file: Path
    value: float
    high: float | None = None     # the top of its limits (its device file), for the page's bar


def load_safe_state(directory: Path) -> tuple[dict[str, SafeDevice], dict[str, str]]:
    """The safe path's view of a setup: each device of ``safe_state``, with its
    file and safe value, checked as ``load_setup`` checks them.

    Reads only ``devices`` and ``safe_state`` from ``setup.yaml``, and those
    devices' files: never the plans, the checks, the GC's skill or
    ``limits.json``, so a setup that refuses every run still has its gas
    closed. A problem with one device is returned in ``{name: error}`` and
    does not stop the others; so is a device that can be set but has no safe
    value. Raises only when ``setup.yaml`` or those two keys cannot be read.
    """
    root = Path(directory)
    path = root / "setup.yaml"
    if not path.is_file():
        raise ManifestError(f"no setup.yaml in {root}")
    where = str(path)
    raw = _yaml_mapping(path, where)
    _require(raw, ("devices", "safe_state"), where)
    files = _mapping(raw["devices"], f"{where}: devices")
    values = _mapping(raw["safe_state"] if raw["safe_state"] is not None else {},
                      f"{where}: safe_state")

    safe: dict[str, SafeDevice] = {}
    failed: dict[str, str] = {}
    for name, value in values.items():
        try:
            if name not in files:
                raise ManifestError(f"{where}: safe_state.{name}: not listed under devices")
            file = _file_in(root, files[name], f"{where}: devices.{name}")
            device = _device(file, f"{where}: devices.{name} ({file.name})")
            safe[name] = SafeDevice(file, _safe_value(value, device, f"{where}: safe_state.{name}"),
                                    device.limits[1] if device.limits else None)
        except Exception as e:  # noqa: BLE001 -- one device must not stop the others
            failed[str(name)] = str(e) if isinstance(e, ManifestError) else f"{type(e).__name__}: {e}"
    for name, file in files.items():
        if name in values:
            continue
        try:
            device = _device(_file_in(root, file, where), where)
        except Exception:  # noqa: BLE001 -- not readable, so not known to be settable (the GC's, most likely)
            continue
        if device_class(device.type).settable:
            failed[str(name)] = f"{where}: safe_state: no safe value for {name!r}; set it by hand"
    return safe, failed


def load_setup(directory: Path, plans: Collection[str]) -> Setup:
    """Load and check ``<directory>/setup.yaml``. ``plans``: the plan registry's names."""
    root = Path(directory)
    path = root / "setup.yaml"
    if not path.is_file():
        raise ManifestError(f"no setup.yaml in {root}")
    where = str(path)
    raw = _yaml_mapping(path, where)

    if raw.get("schema") != SCHEMA:
        raise ManifestError(f"{where}: schema must be {SCHEMA} (it added gc_server, tiled, code "
                            "and gc.templates; the repo's setups/sim-gc is the example)")
    _check_keys(raw, MANIFEST_KEYS | OPTIONAL_KEYS, where)
    _require(raw, MANIFEST_KEYS, where)

    name = _text(raw["name"], f"{where}: name")
    if not SETUP_NAME.fullmatch(name):
        raise ManifestError(f"{where}: name {name!r} must be lowercase letters, digits and '-'")
    if name in RESERVED_NAMES:
        raise ManifestError(f"{where}: no setup can be named {name!r}: {RESERVED_NAMES[name]}")
    if name != root.resolve().name:
        raise ManifestError(f"{where}: name {name!r} differs from its directory {root.resolve().name!r}")

    devices: dict[str, Device] = {}
    for device, file in _mapping(raw["devices"], f"{where}: devices").items():
        if not isinstance(device, str) or not DEVICE_NAME.fullmatch(device):
            raise ManifestError(f"{where}: device name {device!r} must be letters, digits, '_' and '-'")
        file = _file_in(root, file, f"{where}: devices.{device}")
        devices[device] = _device(file, f"{where}: devices.{device} ({file.name})")

    gc = _gc(root, raw["gc"], devices, f"{where}: gc")
    safe_state = _safe_state(raw["safe_state"], devices, gc.device, f"{where}: safe_state")

    checks = _checks(raw["checks"], root, f"{where}: checks")

    offered = raw["plans"]
    if (not isinstance(offered, list) or not offered
            or not all(isinstance(p, str) for p in offered)):
        raise ManifestError(f"{where}: plans must be a non-empty list of plan names")
    if len(set(offered)) != len(offered):
        raise ManifestError(f"{where}: plans lists a plan twice")
    for plan in offered:
        if plan not in plans:
            raise ManifestError(f"{where}: unknown plan {plan!r}; known: {sorted(plans)}")

    strategies = raw["strategies"]
    if (not isinstance(strategies, list) or not strategies
            or not all(isinstance(s, str) for s in strategies)):
        raise ManifestError(f"{where}: strategies must be a non-empty list of names")
    if len(set(strategies)) != len(strategies):
        raise ManifestError(f"{where}: strategies lists a strategy twice")
    for strategy in strategies:
        if not SETUP_NAME.fullmatch(strategy):
            raise ManifestError(f"{where}: strategy {strategy!r} must be lowercase letters, "
                                "digits and '-'")

    code = raw.get("code")
    if code is not None and (not isinstance(code, str) or not CODE.fullmatch(code)):
        raise ManifestError(f"{where}: code: must be a tag or commit of letters, digits, '_', '.', '-'")

    gc_server, chemstation = _gc_server(raw["gc_server"], f"{where}: gc_server")
    if chemstation is not None:
        gc_file = devices[gc.device].file
        _gc_file_matches(chemstation, gc_file, f"{where}: devices.{gc.device} ({gc_file.name})")

    return Setup(name=name, description=_text(raw["description"], f"{where}: description"),
                 operator=_text(raw["operator"], f"{where}: operator"), root=root.resolve(),
                 gc=gc, devices=devices, safe_state=safe_state, checks=checks,
                 plans=tuple(offered), strategies=tuple(strategies),
                 gc_server=gc_server, chemstation=chemstation,
                 tiled=_tiled(raw["tiled"], f"{where}: tiled"), code=code)


def _checks(raw, root: Path, where: str) -> tuple[str, ...]:
    """The checks the setup names: known ones, each once, that can run on its
    ``limits.json``. Not read by the safe path (``load_safe_state``)."""
    from .instrument.checks import setup_problem

    if not isinstance(raw, list) or not all(isinstance(name, str) for name in raw):
        raise ManifestError(f"{where}: checks must be a list of check names ([] for none)")
    if len(set(raw)) != len(raw):
        raise ManifestError(f"{where}: checks lists a check twice")
    problem = setup_problem(tuple(raw), root)
    if problem:
        raise ManifestError(f"{where}: {problem}")
    return tuple(raw)
