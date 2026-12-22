"""Shared fixtures: one in-process Tiled server per test session.

SimpleTiledServer auto-provisions the catalog + writable storage TiledWriter
needs; it is slow to start (~2 s), so it is session-scoped and each test gets
a fresh client namespace by using distinct campaign keys.
"""

from __future__ import annotations

import os
import secrets

import numpy as np
import pandas as pd
import pytest
from tiled.client import from_uri
from tiled.server import SimpleTiledServer

from gc_ophyd.parsing import ChannelData


@pytest.fixture(scope="session")
def tiled_server():
    # Tiled 0.2.14 keeps a server's key process-wide: every in-process server
    # of a test run shares one key, or the last one started locks out the
    # others (lab-agent-gate's conftest, ``tiled_key``).
    key = os.environ.setdefault("GC_AGENT_TEST_TILED_KEY", secrets.token_hex(16))
    server = SimpleTiledServer(api_key=key)
    yield server
    server.close()


@pytest.fixture()
def tiled_client(tiled_server):
    return from_uri(tiled_server.uri)


def make_channel(
    channel: str = "FID2B",
    n_points: int = 600,
    rate: float = 3000.0,
    t0: float = 0.0,
    method_id: str | None = None,
    seed: int = 0,
) -> ChannelData:
    """A synthetic but realistically-shaped ChannelData."""
    retention_time = t0 + np.arange(n_points) / rate
    signal = np.random.default_rng(seed).normal(50.0, 5.0, n_points)
    per_injection: dict = {
        "injection_time": pd.Timestamp("2026-07-19T12:00:00") + pd.Timedelta(seconds=seed),
        "sample_name": None,
        "operator": None,
    }
    if method_id is not None:
        per_injection["method_id"] = method_id
    return ChannelData(
        channel=channel,
        signal=signal,
        retention_time=retention_time,
        sampling_rate_per_min=rate,
        invariant_meta={
            "channel": channel,
            "signal_unit": "pA",
            "time_unit": "min",
            "sampling_rate_per_min": rate,
            "n_points": n_points,
            "method_id": method_id,
            "instrument": None,
        },
        per_injection_meta=per_injection,
    )
