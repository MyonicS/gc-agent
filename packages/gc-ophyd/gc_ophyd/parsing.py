"""Parser adapter: ChromStream output -> per-channel arrays + split metadata.

This is the "source metadata from the file" rule (ADR-0002): the parser
returns arrays + per-injection metadata per trace, and we split every field
into either *invariant* (goes on the array node) or *per-injection* (goes
into the run's scalar table and the growing coordinate arrays).

Peak integration deliberately does NOT happen here: it is done later, on the
rows read back from Tiled.

chromstream is the source of truth for parsing; we only reshape its output.
"""

from __future__ import annotations

import pathlib
import tempfile
from dataclasses import dataclass, field

import numpy as np
import chromstream as cs


@dataclass
class ChannelData:
    """One detector channel of one injection, reshaped for Tiled.

    ``signal`` is a single row of that channel's stacked campaign array;
    ``retention_time`` is the fixed axis shared by every injection of the
    campaign (stored once as a coordinate).
    """

    channel: str
    signal: np.ndarray  # 1-D float64, one chromatogram row
    retention_time: np.ndarray  # 1-D float64, fixed campaign axis
    sampling_rate_per_min: float
    # Invariant across the campaign -> array node metadata (JSON, searchable).
    invariant_meta: dict = field(default_factory=dict)
    # Varies per injection -> scalar table + growing coordinate arrays.
    per_injection_meta: dict = field(default_factory=dict)


def _sampling_rate_per_min(retention_time: np.ndarray) -> float:
    """Points per minute, from the (uniform) retention-time step."""
    if retention_time.size < 2:
        return float("nan")
    return float(1.0 / np.mean(np.diff(retention_time)))


def _channel_data(chrom) -> ChannelData:
    """Reshape one ChromStream ``Chromatogram`` into a ``ChannelData``."""
    rt = chrom.data["Time"].to_numpy(dtype="float64")
    signal = chrom.data["Signal"].to_numpy(dtype="float64")

    invariant_meta = {
        "channel": chrom.channel,
        "signal_unit": chrom.signal_unit,
        "time_unit": chrom.time_unit,
        "sampling_rate_per_min": _sampling_rate_per_min(rt),
        "n_points": int(rt.size),
        "method_id": chrom.metadata.get("Method Name"),
        "instrument": chrom.metadata.get("Instrument"),
    }
    per_injection_meta = {
        # file-sourced acquisition-start time, NOT the Bluesky event time
        "injection_time": chrom.injection_time,
        "sample_name": chrom.metadata.get("Sample Name"),
        "operator": chrom.metadata.get("Operator"),
    }

    return ChannelData(
        channel=chrom.channel,
        signal=signal,
        retention_time=rt,
        sampling_rate_per_min=invariant_meta["sampling_rate_per_min"],
        invariant_meta=invariant_meta,
        per_injection_meta=per_injection_meta,
    )


def load_experiment_hdf5(hdf5_bytes: bytes) -> dict[str, ChannelData]:
    """Parse ChromStream HDF5 bytes (the GC-server wire format) per channel.

    This is the deserializer for ``GET /runs/{id}/result?format=hdf5``.
    ``cs.parse_experiment_hdf5`` only accepts a path, so the bytes round-trip
    through a temp file.

    Known limitation of the wire format: ChromStream's HDF5 round-trip drops
    ``Method Name``, ``Instrument``, ``Sample Name`` and ``Operator`` from the
    chromatogram metadata (only units survive), so those fields come back
    ``None`` here. The device fills ``method_id`` from its own configuration.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "experiment.h5"
        path.write_bytes(hdf5_bytes)
        exp = cs.parse_experiment_hdf5(path)

    out: dict[str, ChannelData] = {}
    for channel, channel_chroms in exp.channels.items():
        chroms = list(channel_chroms.chromatograms.values())
        if len(chroms) != 1:
            raise ValueError(
                f"{channel}: expected exactly 1 chromatogram per injection, "
                f"got {len(chroms)}"
            )
        out[channel] = _channel_data(chroms[0])
    return out
