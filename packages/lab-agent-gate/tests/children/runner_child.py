"""The real runner, as its own process, starting ``run_child.py``.

    python runner_child.py <lab> <setup> <setpoints-file>
                           <tiled-uri> <tiled-key-file> <gc-run-seconds>

The runner's own safe path builds its devices from the setup's files; here
the loader gives soft MFCs that write each setpoint to ``<setpoints-file>``,
the same file the run's MFCs write to.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # the tests' fakes

from fakes import MFC_LIMITS, FileMFC  # noqa: E402
from lab_agent_gate.config import GatewayConfig  # noqa: E402
from lab_agent_gate.instrument import devices, runner_loop  # noqa: E402
from lab_agent_gate.lab import Lab  # noqa: E402
from lab_agent_gate.server import build_services  # noqa: E402

args = sys.argv[1:7]
lab, setup, setpoints_file = args[:3]


def load_device(path):
    name = Path(path).stem
    return FileMFC(name=name, value=10.0, limits=MFC_LIMITS[name],
                   setpoints_file=Path(setpoints_file))


devices.load_device = load_device
runner_loop.POLL_S = 0.1

cfg = GatewayConfig.for_setup(setup, Lab(Path(lab)))
command = [sys.executable, str(Path(__file__).with_name("run_child.py")), *args]
runner = runner_loop.Runner(build_services(cfg), Lab(Path(lab)).setup_dir(setup), command=lambda: command)
sys.exit(runner_loop.serve(runner))
