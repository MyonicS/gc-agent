"""Standalone fake ChemStation for offline rehearsal (no instrument needed).

Runs the same cmd/reply loop that ``gc_talk.mac`` runs inside ChemStation, but
as a plain Python process against a real comm directory. Lets you exercise the
full server + client path on a Windows VM (or anywhere) that has no ChemStation.

Usage:
    python scripts/fake_chemstation.py C:\\cs_data\\GC_bluesky

Then, in other terminals:
    uv run python -m uvicorn gc_automation.server:build_default_app --factory --port 8000
    curl -X POST http://<host>:8000/run ...  (from the Linux box)

It answers register reads with placeholder values and simulates a run: a
``RunMethod`` command flips AcqStatus$ to RUN for --run-seconds, then back to
PRERUN, so a triggered run actually progresses to "done".

This is a rehearsal tool, NOT the real bridge — on the GC PC, ChemStation +
gc_talk.mac play this role. Do not ship it as part of the instrument setup.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Reuse the exact simulator the test-suite validates against.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from fake_macro import FakeMacro  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Fake ChemStation cmd/reply loop.")
    parser.add_argument("comm_dir", help=r"comm directory, e.g. C:\cs_data\GC_bluesky")
    parser.add_argument(
        "--run-seconds",
        type=float,
        default=15.0,
        help="how long a simulated run 'acquires' before going idle (default 15)",
    )
    parser.add_argument(
        "--data-dir",
        default=r"C:\cs_data\1\Data",
        help="value reported for _DATAPath$",
    )
    parser.add_argument(
        "--data-file",
        default="fake_run 001.D",
        help="value reported for _DATAFILE1$",
    )
    args = parser.parse_args()

    comm = Path(args.comm_dir)
    comm.mkdir(parents=True, exist_ok=True)

    fake = FakeMacro(
        comm,
        string_registers={
            "AcqStatus$": "PRERUN",
            "_DATAPath$": args.data_dir,
            "_DATAFILE1$": args.data_file,
            "_METHPATH$": r"c:\cs_data\1\Methods",
            "_SEQUENCEPATHS$": r"c:\cs_data\1\Sequence",
            "_DATAPATHS$": f"{args.data_dir}|D:\\lab\\Exports\\GC_2",
        },
        numeric_registers={},
        poll=0.2,
        run_duration=args.run_seconds,
    )

    print(f"Fake ChemStation watching: {comm}")
    print(f"Simulated run duration: {args.run_seconds}s. Ctrl-C to stop.")
    with fake:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nStopping fake ChemStation.")


if __name__ == "__main__":
    main()
