"""The real run code with the tests' fake devices, as its own process.

    python run_child.py <lab> <setup> <setpoints-file>
                        <tiled-uri> <tiled-key-file> <gc-run-seconds>

``run.run_process`` is what the run's real entry point calls after it has
read its settings; here the rig is the replayed GC (writing to the test's
Tiled) and soft MFCs that write each setpoint to ``<setpoints-file>``.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # the tests' fakes

from tiled.client import from_uri  # noqa: E402

from fakes import file_mfcs, replay_client, replay_gc  # noqa: E402
from lab_agent_gate.config import GatewayConfig  # noqa: E402
from lab_agent_gate.instrument import run  # noqa: E402
from lab_agent_gate.instrument.runner import Rig  # noqa: E402
from lab_agent_gate.lab import Lab  # noqa: E402
from lab_agent_gate.server import build_services  # noqa: E402
from lab_agent_gate.tiled_ro import read_tiled_key  # noqa: E402

lab, setup, setpoints_file, tiled_uri, key_file, gc_run_seconds = sys.argv[1:7]

# Before anything slow: a SIGTERM from here on is "abort", not "die".
terminate = run.install_signal_handlers()


def fake_rig(plan, cfg, svc):
    tiled = from_uri(tiled_uri, api_key=read_tiled_key(Path(key_file)))
    client = replay_client(run_seconds=float(gc_run_seconds))
    return Rig(gc=replay_gc(tiled, client), tiled_client=tiled, methods=client,
               als_vials=None, devices=file_mfcs(Path(setpoints_file)))


cfg = GatewayConfig.for_setup(setup, Lab(Path(lab)))
sys.exit(run.run_process(build_services(cfg), rig_factory=fake_rig, terminate=terminate))
