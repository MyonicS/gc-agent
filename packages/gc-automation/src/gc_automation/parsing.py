"""Parse an Agilent ``.D`` folder into a ChromStream HDF5 payload.

All ChromStream contact is isolated here so the rest of the server has no
chromatography knowledge and stays importable without the library (ChromStream
is only needed on the GC PC, behind the ``server`` extra).

The HDF5 file *is* the wire contract — its layout is owned entirely by
ChromStream (``Experiment.to_hdf5`` / ``cs.parse_experiment_hdf5``). The server
just moves the bytes; the ophyd device deserializes with ChromStream's reader.

Scope: raw traces only (time + signal per channel, plus whatever metadata
ChromStream embeds). No peak integration.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any


def experiment_to_hdf5_bytes(experiment: Any) -> bytes:
    """Serialize a ChromStream ``Experiment`` to HDF5 bytes.

    ``Experiment.to_hdf5`` writes to a filesystem path (no buffer support), so we
    round-trip through a temporary file and return the bytes. Compression is left
    at ChromStream's gzip default.
    """
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "experiment.h5")
        experiment.to_hdf5(out, overwrite=True)
        return Path(out).read_bytes()


def parse_to_hdf5(data_path: str, name: str) -> bytes:
    """Parse an Agilent ``.D`` directory and return ChromStream HDF5 bytes.

    :param data_path: the ``.D`` folder written by the run (local to the GC PC).
    :param name: the run id; used as the Experiment name so the run identity is
        embedded in the HDF5.
    """
    import chromstream as cs

    exp = cs.Experiment(name=name)
    # add_mult_chromatograms accepts the .D directory directly and loads all its
    # channels (FID, TCD, ...).
    exp.add_mult_chromatograms(data_path)
    return experiment_to_hdf5_bytes(exp)
