"""Test stand-ins shared by the plan, runner and method tests.

The GC is the real ``GCDetector`` over ``ReplayGCClient`` (the same wire format
as the real server); the MFCs are soft ophyd Signals with limits that
remember every setpoint they were given.
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

from ophyd import Signal
from ophyd.status import Status
from ophyd.utils.errors import LimitError

from gc_ophyd.gc_client import ReplayGCClient
from gc_ophyd.gc_device import GCDetector
from gc_ophyd.store import PerInjectionChromatogramStore

DUMMY_D = (Path(__file__).resolve().parents[2]
           / "gc-ophyd" / "dummy_data" / "264547.D")
TEMPLATE = "BRAN_TEMPLATE"

TEMPLATE_PARAMS = {
    "oven": {"initial_temp": 40.0, "ramps": [{"final_temp": 40.0, "rate": 10.0, "hold_time": 2.0}]},
    "inlets": [{"inlet": 1, "pressure_bar": {
        "initial_value": 2.0,
        "ramps": [{"final_value": 2.0, "rate": 0.0, "hold_time": 0.0}]}}],
    "valve_events": [{"time": 0.5, "value": 1, "position": "A"}],
}

# Methods that "exist" on the replayed GC server, besides the template.
KNOWN_METHODS = ("M_A", "M_B", "M_C")


TEST_SETUPS = Path(__file__).resolve().parent / "setups"     # the tests' own (its README)


class FakeMFC(Signal):
    """A settable, readable MFC with limits, as ``MassFlowController``:
    ``check_value`` refuses outside ``limits``, ``target`` is the last
    accepted setpoint. ``setpoints`` records every one that was written."""

    def __init__(self, *args, limits=(0, 200), fail_on_zero: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.allowed = limits      # MassFlowController's `limits` (a read-only property on Signal)
        self.target: float | None = None
        self.setpoints: list[float] = []
        self.fail_on_zero = fail_on_zero

    def check_value(self, value):
        low, high = self.allowed
        if not low <= value <= high:
            raise LimitError(f"{self.name}: {value} outside [{low}, {high}]")

    def set(self, value, **kwargs):
        self.check_value(value)
        self.target = value
        if self.fail_on_zero and value == 0:
            raise RuntimeError(f"{self.name}: comms lost")
        self.setpoints.append(value)
        return super().set(value, **kwargs)


class StuckMFC(FakeMFC):
    """Takes the setpoint but never confirms it (readback not reaching 0)."""

    def set(self, value, **kwargs):
        self.setpoints.append(value)
        return Status()


class FileMFC(FakeMFC):
    """A ``FakeMFC`` that also appends each setpoint to a file, one line
    ``<name> <value>``, so a test can see what another process set."""

    def __init__(self, *args, setpoints_file: Path, **kwargs):
        super().__init__(*args, **kwargs)
        self.setpoints_file = Path(setpoints_file)

    def set(self, value, **kwargs):
        status = super().set(value, **kwargs)
        with open(self.setpoints_file, "a") as fh:
            fh.write(f"{self.name} {float(value)}\n")
        return status


def last_setpoints(setpoints_file: Path) -> dict[str, float]:
    """The last value each device was set to, from a ``FileMFC`` file."""
    last = {}
    if Path(setpoints_file).exists():
        for line in Path(setpoints_file).read_text().splitlines():
            name, value = line.split()
            last[name] = float(value)
    return last


def replay_client(reject_if=None, run_seconds: float = 0.0,
                  settle_seconds: float = 0.0) -> ReplayGCClient:
    """``settle_seconds``: the GC is not ready that long after each run (the oven cooling)."""
    names = {TEMPLATE, *KNOWN_METHODS}
    return ReplayGCClient(
        DUMMY_D, run_seconds=run_seconds, method=TEMPLATE, known_methods=set(names),
        method_parameters={n: copy.deepcopy(TEMPLATE_PARAMS) for n in names},
        reject_if=reject_if, settle_seconds=settle_seconds,
    )


class BusyGCClient(ReplayGCClient):
    """A replayed GC whose server stays busy, with a short run timeout."""

    def __init__(self, *args, timeout_s: float = 0.2, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout_s = timeout_s

    def ready(self) -> bool:
        return False


def busy_client(timeout_s: float = 0.2) -> BusyGCClient:
    names = {TEMPLATE, *KNOWN_METHODS}
    return BusyGCClient(
        DUMMY_D, method=TEMPLATE, known_methods=set(names), timeout_s=timeout_s,
        method_parameters={n: copy.deepcopy(TEMPLATE_PARAMS) for n in names})


class NeverEndingGCClient(ReplayGCClient):
    """A replayed GC whose run never ends (until ``release()``), with a
    short server timeout: the replayed client's own is at least 30 s, which
    puts the device's backstop at 90 s."""

    def __init__(self, *args, timeout_s: float = 0.3, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout_s = timeout_s
        self._released = False

    def poll(self, run_id: str) -> dict:
        if self._released:
            return {"phase": "error", "data_path": None, "message": "released by the test"}
        return {"phase": "running", "data_path": None, "message": None}

    def release(self) -> None:
        """End the device's worker thread at the test's end."""
        self._released = True


def never_ending_client() -> NeverEndingGCClient:
    names = {TEMPLATE, *KNOWN_METHODS}
    return NeverEndingGCClient(
        DUMMY_D, method=TEMPLATE, known_methods=set(names),
        method_parameters={n: copy.deepcopy(TEMPLATE_PARAMS) for n in names})


def replay_gc(tiled, client: ReplayGCClient | None = None) -> GCDetector:
    # One chunk per channel: each chunk is one write to Tiled (~0.1 s), and
    # chunking is gc-ophyd's to test (test_store.py), not the runner's.
    store = PerInjectionChromatogramStore(tiled, minutes_per_chunk=60.0)
    return GCDetector(client or replay_client(), store, name="gc")


# ---- a method the molsieve check can read ------------------------------

# A Bran-like method as the GC server reads it back (API 0.5): oven 45 degC
# and inlet 1 at 1.2 bar, both held past the V3 window (0.8 to 1.8 min),
# split 3. It keeps the rule under ``molsieve_limits()``; ``late_window``
# breaks it.
WINDOW_PARAMS = {
    "oven": {"initial_temp": 45.0, "initial_hold": 2.0,
             "ramps": [{"rate": 15.0, "final_temp": 150.0, "hold_time": 2.5}]},
    "columns": [],
    "inlets": [{"inlet": 1, "split_ratio": 3.0, "temperature": 250.0,
                "pressure_bar": {"initial_value": 1.2, "initial_hold": 2.6, "ramps": []}}],
    "aux_pressures": [],
    "valves": [{"valve": n, "initial_state": "ON" if n == 3 else "UNKNOWN"} for n in range(1, 9)],
    "valve_events": [{"time": 0.0, "position": 3, "value": 1},
                     {"time": 0.8, "position": 3, "value": 0},
                     {"time": 1.8, "position": 3, "value": 1}],
    "gas_sampling_valve": {"load_time": 0.2, "inject_time": 9.0},
    "injection_source": "GC Valve",
}


def window_params(**over) -> dict:
    """A copy of ``WINDOW_PARAMS`` with whole groups replaced."""
    return copy.deepcopy(WINDOW_PARAMS) | copy.deepcopy(over)


def late_window(params: dict) -> dict:
    """``params`` with V3's window closing at 2.4 min: past the bound (2.18) and
    past the oven's hold. Changed in place, and returned."""
    params["valve_events"][2]["time"] = 2.4
    return params


def molsieve_limits() -> dict:
    """A limits file: the GC server's packaged limits and one signed point
    (45 degC, 1.2 bar, CO2 leaves at 2.653 min), as the simulated on-line GC's."""
    import json
    from importlib import resources

    limits = json.loads(resources.files("gc_automation.methods").joinpath("limits.json").read_text())
    limits["molsieve"] = {"valve": 3, "inlet": 1, "split_ratio": 3.0, "margin_min": 0.15,
                          "window_flow_gain": 0.2,
                          "co2_front": [{"oven_c": 45.0, "inlet_bar": 1.2, "front_min": 2.653}]}
    return limits


def window_client(**params: dict) -> ReplayGCClient:
    """A replayed GC whose template and ``M_A``-``M_C`` read back as
    ``WINDOW_PARAMS``; ``params`` replaces a method's read-back by name."""
    names = {TEMPLATE, *KNOWN_METHODS}
    method_parameters = {n: copy.deepcopy(WINDOW_PARAMS) for n in names} | params
    return ReplayGCClient(DUMMY_D, method=TEMPLATE, known_methods=set(names),
                          method_parameters=method_parameters)


def switch_on_molsieve_check(lab, name: str, limits: dict | None = None) -> None:
    """``checks: [molsieve_window]`` in setup ``name``, with ``limits`` (default
    ``molsieve_limits()``) as its ``limits.json``. Before its services are built."""
    import json

    import yaml

    root = lab.setup_dir(name)
    manifest = yaml.safe_load((root / "setup.yaml").read_text())
    manifest["checks"] = ["molsieve_window"]
    (root / "setup.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
    (root / "limits.json").write_text(json.dumps(limits or molsieve_limits()))


# testrig's MFCs: device name -> limits (their device files say the same)
MFC_LIMITS = {"N2_mfc": (0, 200), "CH4_mfc": (0, 50)}


def mfcs(fail_on_zero: bool = False) -> dict[str, FakeMFC]:
    """testrig's MFCs, at 0, by device name."""
    return {name: FakeMFC(name=name, value=0.0, limits=limits, fail_on_zero=fail_on_zero)
            for name, limits in MFC_LIMITS.items()}


def file_mfcs(setpoints_file: Path) -> dict[str, FileMFC]:
    """testrig's MFCs, at 0, writing their setpoints to ``setpoints_file``."""
    return {name: FileMFC(name=name, value=0.0, limits=limits, setpoints_file=setpoints_file)
            for name, limits in MFC_LIMITS.items()}


# ---- setups for the runner: one with MFCs, one GC only ---------------------------


LAB_YAML = """\
page: {url: "http://localhost:8420", user: operator}
notifier: {kind: none}
rates: {questions_per_hour: 10, alerts_per_hour: 30}
"""


def make_setups(tmp_path: Path):
    """A lab folder (lab.py) with ``testrig`` (GC + the MFCs N2_mfc and
    CH4_mfc) and ``testgc`` (GC only); returns its ``Lab``."""
    import yaml

    from lab_agent_gate.lab import Lab

    lab = Lab(tmp_path / "lab")
    setups = lab.setups_dir
    for name, has_mfcs in (("testrig", True), ("testgc", False)):
        root = setups / name
        (root / "devices").mkdir(parents=True)
        (root / "gc").mkdir()
        (root / "gc" / "SKILL.md").write_text("# skill\n")
        (root / "devices" / "gc.yaml").write_text("type: GCDetector\n")
        devices = {"gc": "devices/gc.yaml"}
        safe_state = {}
        if has_mfcs:
            for device, (low, high) in MFC_LIMITS.items():
                (root / "devices" / f"{device}.yaml").write_text(
                    f"type: MassFlowController\nlimits: [{low}, {high}]\n")
                devices[device] = f"devices/{device}.yaml"
                safe_state[device] = 0
        (root / "setup.yaml").write_text(yaml.safe_dump({
            "schema": 3, "name": name, "description": "test", "operator": "tester",
            "gc": {"device": "gc", "skill": "gc/",
                   "expected_injection_s": 540 if has_mfcs else 2700},
            "gc_server": "external", "tiled": "own",
            "devices": devices, "safe_state": safe_state, "checks": [],
            "plans": ["injections"], "strategies": ["standard"]}, sort_keys=False))
    lab.lab_file.write_text(LAB_YAML)
    lab.secrets_dir.mkdir()
    return lab


def gateway_config(lab, name: str):
    from lab_agent_gate.config import GatewayConfig

    cfg = GatewayConfig.for_setup(name, lab)
    cfg.ensure_dirs()
    return cfg


def gateway_client(svc):
    """A ``GatewayClient`` over the API of ``svc``, in-process."""
    from starlette.testclient import TestClient

    from lab_agent_gate.client import GatewayClient
    from lab_agent_gate.server import build_app

    return GatewayClient.from_http_client(TestClient(build_app(svc), base_url="http://gateway"))


def break_everything_but_the_devices(root):
    """A setup that refuses every run: an unknown check, a plan that does not
    exist, no GC skill, and a limits.json that is not JSON."""
    import yaml

    manifest = yaml.safe_load((root / "setup.yaml").read_text())
    manifest |= {"checks": ["no_such_check"], "plans": ["no_such_plan"],
                 "gc": {"device": "gc", "skill": "missing/", "expected_injection_s": -1}}
    (root / "setup.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False))
    (root / "limits.json").write_text("{ this is not json")


# ---- plan configs for the runner's setups, and what a run leaves behind ------------------

HOLD = {"flows": {"N2_mfc": 10.0, "CH4_mfc": 5.0}, "settle_s": 0.0, "off_after_s": None}


def methods(*names: str, gas=None, every: bool = False) -> list[dict]:
    """One entry per method; ``gas`` on the first entry, or on ``every`` entry."""
    entries = [{"method": n} for n in names]
    for entry in entries if every else entries[:1]:
        if gas is not None:
            entry["gas"] = gas
    return entries


SETTLE_60 = {"injections": methods("M_A", gas=HOLD | {"settle_s": 60.0})}


def body(plan: str, **over) -> dict:
    """A valid config for ``plan``, without gas, with ``over`` applied."""
    base = {"campaign": "C1", "label": "t"}
    if plan == "injections":
        base |= {"injections": methods("M_A", "M_B")}
    return base | over


def with_gas(plan: str, gas=HOLD) -> dict:
    """The keys that give ``plan`` gas held for the run."""
    return {"injections": methods("M_A", "M_B", gas=gas)}


def config(svc, tmp_path, plan: str, **over):
    """The config as the gateway loads it, for the svc's setup."""
    from lab_agent_gate.instrument.plan_configs import load_config
    from lab_agent_gate.plans import config_model

    path = tmp_path / f"{plan}.json"
    path.write_text(json.dumps(body(plan, **over)))
    return load_config(path, config_model(plan, svc.cfg))


def sidecar(svc, tag="t_001") -> dict:
    return json.loads((svc.cfg.exchange_dir / "runs" / "C1" / f"{tag}.json").read_text())


def setpoints(rig_factory, device="N2_mfc") -> list:
    return rig_factory.made["rig"].devices[device].setpoints


def on_injection_check(svc, n: int, act):
    """Call ``act()`` during the ``n``-th injection check, after it was allowed."""
    original = svc.guard.check
    seen = {"n": 0}

    def check(action, **kw):
        result = original(action, **kw)
        if action.name == "injection":
            seen["n"] += 1
            if seen["n"] == n:
                act()
        return result

    svc.guard.check = check


def when_n2_turns_on(rig_factory, act):
    """A rig factory whose N2 MFC calls ``act(svc)`` when it is set above 0."""
    def factory(plan, cfg, svc):
        rig = rig_factory(plan, cfg, svc)
        n2 = rig.devices["N2_mfc"]
        set_n2 = n2.set

        def set(value, **kw):
            if value > 0:
                act(svc)
            return set_n2(value, **kw)

        n2.set = set
        return rig

    return factory


def assert_aborted_in_settle(svc, rig_factory, tiled, started: float, code: str):
    from lab_agent_gate.instrument.runs import RunStatus

    assert time.monotonic() - started < 10               # not the 60 s settle
    record = sidecar(svc)
    assert record["injections"] == [] and record["error"].startswith(code)
    assert setpoints(rig_factory)[-1] == 0 and setpoints(rig_factory, "CH4_mfc")[-1] == 0
    stop = tiled[record["uid"]].metadata["stop"]
    assert stop["exit_status"] == "abort"
    assert RunStatus(svc.cfg.plan_status_file).read()["running"] is False


# ---- a lab folder with the repo's setups (gc-agent's commands) --------------------------

MODELS_TOML = """start = "m"
[backends.b]
url = "https://llm.example/v1"
[models.m]
backend = "b"
id = "vendor/m-1"
context = 1000
"""


def repo_lab(root: Path, *names: str, lab_yaml: str = LAB_YAML):
    """A lab folder at ``root`` with copies of the tests' setups ``names``
    (links resolved, as `gc-agent init` copies sim-gc), lab.yaml,
    models.toml and its backend's key; returns its ``Lab``."""
    import shutil

    from lab_agent_gate.lab import Lab

    lab = Lab(root)
    lab.settings_repo.mkdir(parents=True)
    for name in names:
        shutil.copytree(TEST_SETUPS / name, lab.setup_dir(name))
    lab.lab_file.write_text(lab_yaml)
    lab.models_file.write_text(MODELS_TOML)
    (lab.secrets_dir / "llm").mkdir(parents=True)
    (lab.secrets_dir / "llm" / "b").write_text("fake-key\n")
    (lab.secrets_dir / "mattermost_bot_token").write_text("")
    return lab


def pin(lab, setup: str, code: str | None) -> None:
    """Set (or remove) ``code:`` in a setup's setup.yaml. In quotes: a short
    commit id can be all digits, which YAML would read as a number."""
    import re

    path = lab.setup_dir(setup) / "setup.yaml"
    text = re.sub(r"(?m)^code: .*\n", "", path.read_text())
    path.write_text(text + (f"code: '{code}'\n" if code else ""))
