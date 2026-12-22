"""``gc-sim serve``: the simulated on-line GC behind the GC server's API.

    uv run gc-sim serve --limits setups/sim-gc/limits.json     # on 127.0.0.1:8031
    uv run gc-sim serve --limits ... --dir /path --seed 7
    gc-sim serve --host 0.0.0.0 --limits ... --dir /var/lib/gc-sim   # as a service (compose.yaml)

The limits file is always named: the simulator never picks one by itself,
so no limits meant for a real GC can govern it, nor its own a real GC.

Everything lives in one folder (default ``~/.local/state/gc-agent/gc-sim``):
  methods/   the method library; the template, one of Bran's, is copied in at the first start
  data/      one ``<run id>.D`` folder per run (result.h5, truth.json)
Delete it to start clean.

It serves the GC only. Its runs go to the setup's own Tiled, as a real
GC's do (``deployment/compose.yaml``), so simulated chromatograms never
reach the lab's Tiled (ADR-0015). The GC server answers to Bran's
ChemStation folder names, so ``setups/sim-gc/devices/gc.yaml`` keeps
Bran's. It listens on ``127.0.0.1`` unless ``--host`` says otherwise; in
the setup's compose project it is ``--host 0.0.0.0`` on ``lab_net``, with
no port on the host.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent / "methods"   # package data
# Bran's folders as ChemStation names them (setups/bran/devices/gc.yaml): the
# simulator answers to the same names, so its device file keeps them.
BRAN_DATA = "C:\\cs_data\\1\\Data\\Automation"
BRAN_METHODS = "C:\\cs_data\\1\\Methods\\Automation"
DEFAULT_DIR = Path.home() / ".local" / "state" / "gc-agent" / "gc-sim"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8031


def prepare(folder: Path) -> tuple[Path, Path]:
    """The method library (seeded with the template) and the data folder."""
    methods, data = folder / "methods", folder / "data"
    if not methods.exists():
        shutil.copytree(TEMPLATES, methods)
    data.mkdir(parents=True, exist_ok=True)
    return methods, data


def build_app(methods: Path, config: Path | None, seed: int | None, limits: Path):
    """The GC server's app, with the simulated controller behind it."""
    from gc_automation.server import PathMap, create_app

    from .config import DEFAULT_CONFIG, load_config
    from .controller import SimController, result_bytes

    cfg = load_config(config or DEFAULT_CONFIG)
    paths = PathMap([(BRAN_DATA, str(methods.parent / "data")), (BRAN_METHODS, str(methods))])
    controller = SimController(str(methods), cfg, seed, paths, clock_file=methods.parent / "clock.txt")
    # A simulated run's files are written before start_run returns: no settle time.
    return create_app(controller, limits_file=limits, method_dir=BRAN_METHODS, paths=paths,
                      to_hdf5=result_bytes, data_settle_s=0.0)


def serve(args: argparse.Namespace) -> None:
    import uvicorn

    methods, data = prepare(args.dir.expanduser())
    print(f"gc-sim: method library {methods}, data folder {data}")
    print(f"gc-sim: the simulated on-line GC at http://{args.host}:{args.port}")
    uvicorn.run(build_app(methods, args.config, args.seed, args.limits),
                host=args.host, port=args.port, log_level="info")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gc-sim", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("serve", help="run the simulated on-line GC")
    s.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    s.add_argument("--host", default=DEFAULT_HOST,
                   help="the address to listen on (default 127.0.0.1; 0.0.0.0 in a container)")
    s.add_argument("--port", type=int, default=DEFAULT_PORT, help="the GC server's port")
    s.add_argument("--config", type=Path, default=None, help="default: config/bran.yaml")
    s.add_argument("--seed", type=int, default=None, help="default: the config's seed")
    s.add_argument("--limits", type=Path, required=True,
                   help="the GC server's limits file, e.g. setups/sim-gc/limits.json")
    return parser


def main() -> None:
    serve(build_parser().parse_args())


if __name__ == "__main__":
    main()
