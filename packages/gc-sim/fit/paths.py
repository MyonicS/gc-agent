"""Where the fit reads and writes: raw data in, tables between, ``bran.yaml`` out."""

from pathlib import Path

HERE = Path(__file__).parent
RAW = HERE / "data" / "gc-sim-fit-data.h5"  # the raw data, not in git: data/README.md says where to get it
CHECKSUM = HERE / "data.sha256"  # RAW's, in git
TABLES = HERE / "tables"  # what extract.py and december.py make of it, not in git
