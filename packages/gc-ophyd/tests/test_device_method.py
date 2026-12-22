"""Per-cycle method selection on GCDetector (ADR-0004)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gc_ophyd.gc_client import ReplayGCClient
from gc_ophyd.gc_device import GCDetector, MethodNotFoundError
from gc_ophyd.store import PerInjectionChromatogramStore, StackedChromatogramStore

DUMMY_D = Path(__file__).parent.parent / "dummy_data" / "264547.D"


@pytest.fixture()
def gc(tiled_client):
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, method="TEMPLATE")
    store = PerInjectionChromatogramStore(tiled_client)
    return GCDetector(client, store, name="gc")


def _inject(gc):
    status = gc.trigger()
    status.wait(timeout=60)
    return gc.read()


def test_set_method_recorded_per_injection(gc, tiled_client):
    gc.set_campaign("method-campaign")

    reading1 = _inject(gc)
    assert reading1["gc_method_id"]["value"] == "TEMPLATE"

    gc.set_method("GEN_017")
    reading2 = _inject(gc)
    assert reading2["gc_method_id"]["value"] == "GEN_017"
    assert "gc_method_id" in gc.describe()

    # the raw node carries the method too (the optimizer's join key)
    campaign = tiled_client["gc_raw"]["method-campaign"]
    channel = next(iter(campaign))
    assert campaign[channel]["inj_00001"].metadata["method_id"] == "TEMPLATE"
    assert campaign[channel]["inj_00002"].metadata["method_id"] == "GEN_017"


def test_per_injection_layout_from_device(gc, tiled_client):
    gc.set_campaign("device-layout")
    _inject(gc)
    campaign = tiled_client["gc_raw"]["device-layout"]
    assert campaign.metadata["layout"] == "per_injection"
    channel = next(iter(campaign))
    node = campaign[channel]["inj_00001"]
    assert node.shape == (node.metadata["n_points"],)


def test_set_storage_switches_layout(tiled_client):
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, method="TEMPLATE")
    detector = GCDetector(client, StackedChromatogramStore(tiled_client), name="gc")

    detector.set_storage("per_injection")
    detector.set_campaign("switched-layout")
    _inject(detector)

    campaign = tiled_client["gc_raw"]["switched-layout"]
    assert campaign.metadata["layout"] == "per_injection"


def test_set_storage_refuses_after_campaign_open(gc):
    gc.set_campaign("already-open")
    with pytest.raises(AssertionError):
        gc.set_storage("stacked")


def test_set_storage_rejects_unknown_layout(gc):
    with pytest.raises(ValueError, match="layout"):
        gc.set_storage("bogus")


def test_set_method_rejects_unknown_name(tiled_client):
    """Regression for the 2026-08 incident: gc.set_method('PRES_2_5') was sent

    while the method on disk was actually 'PRES_2_5_144247'. The server-side
    fix (gc-automation's switch_method read-back) catches this after a run is
    already started; this client-side check catches it immediately, before
    the plan even gets to trigger().
    """
    client = ReplayGCClient(DUMMY_D, run_seconds=0.0, known_methods={"TEMPLATE"})
    gc = GCDetector(client, PerInjectionChromatogramStore(tiled_client), name="gc")

    with pytest.raises(MethodNotFoundError, match="PRES_2_5"):
        gc.set_method("PRES_2_5")

    # Rejected names must not be committed -- the client still has its old method.
    assert client.method == "replay"


def test_set_method_accepts_known_name(tiled_client):
    client = ReplayGCClient(
        DUMMY_D, run_seconds=0.0, known_methods={"TEMPLATE", "GEN_017"}
    )
    gc = GCDetector(client, PerInjectionChromatogramStore(tiled_client), name="gc")

    gc.set_method("GEN_017")
    assert client.method == "GEN_017"


def test_method_parameters_recorded_per_injection(tiled_client):
    """Not just the name -- the actual oven/column/valve settings, so a

    generated method's parameters are on record even if the method itself
    is later overwritten or deleted from the GC PC's method library.
    """
    params = {"GEN_017": {"oven": {"initial_temp_c": 40}, "valve_events": []}}
    client = ReplayGCClient(
        DUMMY_D,
        run_seconds=0.0,
        known_methods={"TEMPLATE", "GEN_017"},
        method_parameters=params,
    )
    gc = GCDetector(client, PerInjectionChromatogramStore(tiled_client), name="gc")
    gc.set_campaign("params-campaign")

    gc.set_method("GEN_017")
    reading = _inject(gc)
    assert json.loads(reading["gc_method_parameters"]["value"]) == params["GEN_017"]
    assert "gc_method_parameters" in gc.describe()

    campaign = tiled_client["gc_raw"]["params-campaign"]
    channel = next(iter(campaign))
    node_params = campaign[channel]["inj_00001"].metadata["method_parameters"]
    assert json.loads(node_params) == params["GEN_017"]


def test_method_parameters_absent_when_set_method_never_called(gc, tiled_client):
    """No set_method() call -> no parameters fetch -> field is omitted, not

    null, on the raw node (a None-valued node metadata attribute breaks
    Tiled's HDF5 export -- see the 2026-08 instrument-field incident) and
    empty-string on the event (matches how method_id already degrades).
    """
    gc.set_campaign("no-params-campaign")
    reading = _inject(gc)
    assert reading["gc_method_parameters"]["value"] == ""

    campaign = tiled_client["gc_raw"]["no-params-campaign"]
    channel = next(iter(campaign))
    assert "method_parameters" not in campaign[channel]["inj_00001"].metadata


def test_set_vial_recorded_per_injection(gc, tiled_client):
    gc.set_campaign("vial-campaign")
    reading1 = _inject(gc)
    assert reading1["gc_vial"]["value"] == 0  # no vial: valve injection
    assert gc.describe()["gc_vial"]["dtype"] == "integer"

    gc.set_vial(2)
    reading2 = _inject(gc)
    assert reading2["gc_vial"]["value"] == 2
    assert gc._client._runs[reading2["gc_run_id"]["value"]]["vial"] == 2


@pytest.mark.parametrize("vial", [0, -1, 1.0, True, "2"])
def test_set_vial_rejects_non_positive_integers(gc, vial):
    with pytest.raises(ValueError, match="vial must be a positive integer"):
        gc.set_vial(vial)


def test_the_backstop_begins_again_when_the_run_starts(monkeypatch):
    """The GC server's timeout counts from RUN: ten minutes of cooling down
    before it must not end the wait while the server still waits."""
    from types import SimpleNamespace

    from gc_ophyd import gc_device

    now = [0.0]
    monkeypatch.setattr(gc_device, "_time", SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))

    def device(starts, ends):
        def poll(run_id):
            return {"phase": "starting" if now[0] < starts else "running" if now[0] < ends else "done"}
        return SimpleNamespace(_client=SimpleNamespace(timeout_s=1800.0, poll_period=5.0, poll=poll))

    wait = gc_device.GCDetector._wait_for_run
    assert wait(device(600, 600 + 1700), "r1")["phase"] == "done"
    now[0] = 0.0
    with pytest.raises(TimeoutError):
        wait(device(600, 10_000), "r1")
    assert now[0] < 600 + 1800 + 70
