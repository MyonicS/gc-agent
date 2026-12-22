"""Both raw-store layouts + the single read path (ADR-0004)."""

from __future__ import annotations

import numpy as np
import pytest

from gc_ophyd import reading
from gc_ophyd.store import (
    ChromatogramStore,
    PerInjectionChromatogramStore,
    StackedChromatogramStore,
    _get_or_create_container,
)

from .conftest import make_channel


# -- stacked (fixed-method) -----------------------------------------------------


def test_stacked_unchanged_behavior(tiled_client):
    store = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    path = store.open_campaign("stacked-basic")
    assert path == "gc_raw/stacked-basic"

    cd1 = make_channel(seed=1)
    cd2 = make_channel(seed=2)
    store.append({"FID2B": cd1}, row_key=1)
    store.append({"FID2B": cd2}, row_key=2)

    campaign = tiled_client["gc_raw"]["stacked-basic"]
    assert campaign.metadata["layout"] == "stacked"
    node = campaign["FID2B"]
    assert node["signal"].shape == (2, 600)
    assert list(node["row_key"].read()) == [1, 2]
    np.testing.assert_array_equal(node["signal"][1:2, :][0], cd2.signal)
    np.testing.assert_array_equal(node["retention_time"].read(), cd1.retention_time)


def test_stacked_guard_refuses_varying_length(tiled_client):
    store = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    store.open_campaign("stacked-guard")
    store.append({"FID2B": make_channel(n_points=600)}, row_key=1)
    with pytest.raises(ValueError, match="PerInjectionChromatogramStore"):
        store.append({"FID2B": make_channel(n_points=900)}, row_key=2)


def test_stacked_guard_tolerates_rate_jitter(tiled_client):
    # sampling_rate_per_min is derived from real instrument timestamps
    # (parsing._sampling_rate_per_min); two real injections of the same
    # method never come back bit-identical. The guard must not treat that
    # jitter as a method change.
    store = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    store.open_campaign("stacked-jitter")
    store.append({"FID2B": make_channel(n_points=600, rate=3000.0)}, row_key=1)
    store.append(
        {"FID2B": make_channel(n_points=600, rate=3000.0 * (1 + 1e-9))}, row_key=2
    )
    node = tiled_client["gc_raw"]["stacked-jitter"]["FID2B"]
    assert node["signal"].shape == (2, 600)


def test_stacked_guard_refuses_genuinely_different_rate(tiled_client):
    store = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    store.open_campaign("stacked-guard-rate")
    store.append({"FID2B": make_channel(n_points=600, rate=3000.0)}, row_key=1)
    with pytest.raises(ValueError, match="PerInjectionChromatogramStore"):
        store.append({"FID2B": make_channel(n_points=600, rate=300.0)}, row_key=2)


def test_stacked_alias_kept():
    assert ChromatogramStore is StackedChromatogramStore


def test_layout_mismatch_refused(tiled_client):
    StackedChromatogramStore(tiled_client).open_campaign("mismatch")
    with pytest.raises(ValueError, match="layout"):
        PerInjectionChromatogramStore(tiled_client).open_campaign("mismatch")


# -- per-injection (method-optimization) ----------------------------------------


def test_per_injection_varying_lengths(tiled_client):
    store = PerInjectionChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    store.open_campaign("perinj-basic")

    cd_a = make_channel(n_points=600, method_id="GEN_A", seed=3)
    cd_b = make_channel(n_points=900, method_id="GEN_B", seed=4)
    store.append({"FID2B": cd_a}, row_key=1)
    store.append({"FID2B": cd_b}, row_key=2)

    campaign = tiled_client["gc_raw"]["perinj-basic"]
    assert campaign.metadata["layout"] == "per_injection"
    node = campaign["FID2B"]["inj_00002"]
    assert node.shape == (900,)
    np.testing.assert_array_equal(node.read(), cd_b.signal)  # exact, no NaN
    meta = node.metadata
    assert meta["row_key"] == 2
    assert meta["n_points"] == 900
    assert meta["method_id"] == "GEN_B"
    assert meta["signal_unit"] == "pA"


def test_per_injection_write_once(tiled_client):
    store = PerInjectionChromatogramStore(tiled_client)
    store.open_campaign("perinj-once")
    store.append({"FID2B": make_channel()}, row_key=1)
    with pytest.raises(ValueError, match="write-once"):
        store.append({"FID2B": make_channel()}, row_key=1)


# -- the single read path -------------------------------------------------------


def test_get_trace_both_layouts(tiled_client):
    cd = make_channel(n_points=600, seed=7, method_id="GEN_X")

    stacked = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    stacked.open_campaign("read-stacked")
    stacked.append({"FID2B": cd}, row_key=1)

    perinj = PerInjectionChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    perinj.open_campaign("read-perinj")
    perinj.append({"FID2B": cd}, row_key=1)

    for key in ("read-stacked", "read-perinj"):
        campaign = tiled_client["gc_raw"][key]
        t, y = reading.get_trace(campaign, "FID2B", 1)
        np.testing.assert_array_equal(y, cd.signal)
        np.testing.assert_allclose(t, cd.retention_time)
        meta = reading.get_trace_metadata(campaign, "FID2B", 1)
        assert meta["signal_unit"] == "pA"


def test_get_layout_defaults_stacked_for_legacy(tiled_client):
    # A campaign container written before ADR-0004 has no layout tag.
    # (gc_raw itself may not exist yet: this test may run first.)
    gc_raw = _get_or_create_container(tiled_client, "gc_raw")
    legacy = gc_raw.create_container("legacy-campaign")
    assert reading.get_layout(legacy) == "stacked"


def test_get_window_both_layouts(tiled_client):
    # rate 3000/min, 600 pts -> 0..0.2 min; window [0.05, 0.10] -> 150 pts
    cd1 = make_channel(n_points=600, seed=8)
    cd2_long = make_channel(n_points=900, seed=9)

    stacked = StackedChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    stacked.open_campaign("win-stacked")
    stacked.append({"FID2B": cd1}, row_key=1)

    perinj = PerInjectionChromatogramStore(tiled_client, minutes_per_chunk=0.05)
    perinj.open_campaign("win-perinj")
    perinj.append({"FID2B": cd1}, row_key=1)
    perinj.append({"FID2B": cd2_long}, row_key=2)

    s = reading.get_window(
        tiled_client["gc_raw"]["win-stacked"], "FID2B", 0.05, 0.10, [1]
    )
    p = reading.get_window(
        tiled_client["gc_raw"]["win-perinj"], "FID2B", 0.05, 0.10, [1, 2]
    )
    np.testing.assert_array_equal(s[1][1], p[1][1])
    np.testing.assert_allclose(s[1][0], p[1][0])
    assert p[2][1].size == p[1][1].size  # same window, longer trace

    # window entirely beyond a short injection -> empty
    beyond = reading.get_window(
        tiled_client["gc_raw"]["win-perinj"], "FID2B", 0.25, 0.30, [1]
    )
    assert beyond[1][1].size == 0
