"""The last chromatogram, from a Tiled catalog that two setups write into."""

import os
import secrets

import numpy as np
import pandas as pd
import pytest
from gc_ophyd.parsing import ChannelData
from gc_ophyd.store import PerInjectionChromatogramStore
from tiled.client import from_uri
from tiled.server import SimpleTiledServer

from gc_dash.chromatogram import ChromatogramReader, channel_order, shorten


def channel(name, n=6000, peak_at=1000, method_id="M1"):
    rt = np.arange(n) / 600.0
    sig = np.full(n, 10.0)
    sig[peak_at] = 500.0                   # one point wide: shortening must keep it
    return ChannelData(
        channel=name, signal=sig, retention_time=rt, sampling_rate_per_min=600.0,
        invariant_meta={"channel": name, "signal_unit": "pA", "time_unit": "min",
                        "sampling_rate_per_min": 600.0, "n_points": n, "method_id": method_id,
                        "instrument": None},
        per_injection_meta={"injection_time": pd.Timestamp("2026-10-26T14:00:00"),
                            "sample_name": None, "operator": None, "method_id": method_id},
    )


@pytest.fixture(scope="module")
def catalog():
    # Tiled 0.2.14 keeps a server's key process-wide: every in-process server
    # of a test run shares one key, or the last one started locks out the
    # others (lab-agent-gate's conftest, ``tiled_key``).
    key = os.environ.setdefault("GC_AGENT_TEST_TILED_KEY", secrets.token_hex(16))
    server = SimpleTiledServer(api_key=key)
    client = from_uri(server.uri)
    runs = [("old-bran", "bran", 1.0, 2), ("liquid", "liquid-gc", 2.0, 1),
            ("new-bran", "bran", 3.0, 3), ("started-bran", "bran", 4.0, 0)]
    for uid, setup, started, injections in runs:
        if injections:
            store = PerInjectionChromatogramStore(client, minutes_per_chunk=60.0)  # one write each
            store.open_campaign(uid)
            for row in range(1, injections + 1):
                store.append({"FID1B": channel("FID1B", peak_at=100 * row, method_id=f"M{row}"),
                              "TCD2C": channel("TCD2C", peak_at=100 * row, method_id=f"M{row}")},
                             row_key=row)
        client.create_container(uid, metadata={"start": {"setup": setup, "tag": f"tag-{uid}",
                                                         "time": started}})
    yield client
    server.close()


def test_the_last_injection_of_the_setups_latest_run_with_one(catalog):
    chrom = ChromatogramReader("bran", None, None, client=catalog).latest()
    # started-bran is newer but has no injection yet
    assert (chrom.run_uid, chrom.tag, chrom.row_key, chrom.method) == ("new-bran", "tag-new-bran", 3, "M3")
    assert list(chrom.traces) == ["TCD2C", "FID1B"]
    t, signal = chrom.traces["FID1B"]
    assert signal.max() == 500.0 and t.size == signal.size <= 2000
    assert chrom.units == {"TCD2C": "pA", "FID1B": "pA"}
    assert f"{chrom.injected:%d.%m %H:%M}" == "26.10 14:00"   # the GC's clock, as stored


def test_another_setups_runs_are_not_shown(catalog):
    chrom = ChromatogramReader("liquid-gc", None, None, client=catalog).latest()
    assert chrom.run_uid == "liquid"
    assert ChromatogramReader("nobody", None, None, client=catalog).latest() is None


def test_one_injection_of_one_run(catalog):
    reader = ChromatogramReader("bran", None, None, client=catalog)
    chrom = reader.injection("old-bran", 1)
    assert (chrom.run_uid, chrom.row_key, chrom.method) == ("old-bran", 1, "M1")
    assert reader.injection("old-bran").row_key == 2          # the last
    assert reader.injection("old-bran", 9) is None             # no such row
    assert reader.injection("liquid", 1) is None               # another setup's run
    assert reader.injection("nowhere", 1) is None


def test_unchanged_is_not_read_again(catalog):
    reader = ChromatogramReader("bran", None, None, client=catalog)
    assert reader.latest() is reader.latest()


def test_shorten_keeps_a_one_point_peak():
    t = np.arange(36500) / 3000.0
    signal = np.zeros(36500)
    signal[12345] = 7.0
    short_t, short = shorten(t, signal)
    assert short.size == short_t.size == 2000 and short.max() == 7.0


def test_shorten_keeps_the_end():
    # 35900 points (a 12-min Bran run): a peak in the last 1900 points was cut off
    t = np.arange(35900) / 3000.0
    signal = np.zeros(35900)
    signal[-1] = 9.0
    short_t, short = shorten(t, signal)
    assert short.size == short_t.size == 2000
    assert short[-1] == 9.0 and short_t[-1] > t[-1] - 0.01


def test_tcd_channels_first():
    assert channel_order(["FID1B", "TCD2C", "AUX"]) == ["TCD2C", "AUX", "FID1B"]
