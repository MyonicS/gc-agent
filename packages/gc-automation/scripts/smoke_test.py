"""Manual smoke test: trigger one GC run and report where the data landed.

Run this ON THE WINDOWS CHEMSTATION BOX after the macro bridge is loaded
(see NEW_GC.md). It does the minimum end-to-end check:

    connect -> read dirs/status -> load method -> run -> wait -> print data path

Edit the CONFIG block for your instrument, then:

    uv run python scripts/smoke_test.py

Nothing here is destructive on its own, but it WILL start a real acquisition.
Make sure the GC is ready and the method is safe to run.
"""

from __future__ import annotations

from gc_automation import ChemStationBridge, GCController

# ---- CONFIG: edit these for the instrument --------------------------------
COMM_DIR = r"C:\cs_data\GC_bluesky"          # matches GCTalk_Loop in gc_talk.mac
METHOD_NAME = "BRAN_RWGS_EmTrFK_2025_final"  # method name, WITHOUT the .M suffix
METHOD_DIR = None                            # None -> ChemStation's _MethPath$ (c:\cs_data\1\Methods)
DATA_DIR = r"C:\cs_data\1\Data"              # where the .D folder should be written
EXPERIMENT_NAME = "smoke_test"               # base name for the run
TIMEOUT_S = 1800                             # max seconds to wait for completion
# ---------------------------------------------------------------------------


def main() -> None:
    print(f"Connecting to bridge at {COMM_DIR} ...")
    bridge = ChemStationBridge(COMM_DIR)
    gc = GCController(bridge)

    print("Reading ChemStation configuration ...")
    dirs = gc.chemstation_dirs()
    print(f"  method dir   : {dirs.method_dir}")
    print(f"  sequence dir : {dirs.sequence_dir}")
    print(f"  data dirs    : {dirs.data_dirs}")
    print(f"  status (raw) : {gc.status().value}")

    input(
        f"\nAbout to LOAD '{METHOD_NAME}' and START a run into {DATA_DIR}.\n"
        "Press Enter to proceed, Ctrl-C to abort... "
    )

    print(f"Loading method {METHOD_NAME} ...")
    gc.switch_method(METHOD_NAME, METHOD_DIR)
    print(f"  current method: {gc.current_method()}")

    print("Starting run ...")
    gc.start_run(DATA_DIR, EXPERIMENT_NAME)

    if not gc.wait_until_started():
        gc.stop_run()
        raise SystemExit("ERROR: run did not reach RUN in time; sent StopMethod.")
    print("  run started.")

    print(f"Waiting up to {TIMEOUT_S}s for completion ...")
    if not gc.wait_until_done(timeout=TIMEOUT_S):
        raise SystemExit("ERROR: run did not finish within the timeout.")
    print("  run finished.")

    data_path = gc.last_data_path()
    print(f"\nSUCCESS. Data folder:\n  {data_path}")
    print("Hand this path to the downstream .D parser.")


if __name__ == "__main__":
    main()
