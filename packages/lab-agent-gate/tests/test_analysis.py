"""The injection table (lab_agent_gate.analysis) against an in-process Tiled server."""

from __future__ import annotations

import json
import uuid

import numpy as np
import pandas as pd
import pytest

from gc_ophyd.parsing import ChannelData
from gc_ophyd.reading import get_trace
from gc_ophyd.store import PerInjectionChromatogramStore

from lab_agent_gate import analysis
from lab_agent_gate.analysis import injections, trace
from lab_agent_gate.instrument.plan_configs import load_config
from lab_agent_gate.instrument.runner import run_plan
from lab_agent_gate.plans import config_model


def unique(name: str) -> str:
    """Every test writes into the suite's one server (conftest ``tiled``): its
    own campaign name."""
    return f"{name}_{uuid.uuid4().hex[:8]}"


# ---- Bran-like: two channels, through the runner ------------------------------


def test_a_run_of_the_injections_plan_becomes_rows(tmp_path, svc, rig_factory, tiled,
                                                    runners_up):
    campaign = unique("TWO")
    path = tmp_path / "injections.json"
    path.write_text(json.dumps({"campaign": campaign, "label": "s1", "injections": [
        {"method": "M_A", "injection_type": "blank"},
        {"method": "M_B", "injection_type": "sample",
         "gas": {"flows": {"N2_mfc": 10}, "settle_s": 0, "off_after_s": None}},
        {"method": "M_A", "injection_type": "sentinel"},
    ]}))
    result = run_plan("injections", load_config(path, config_model("injections", svc.cfg)),
                      svc, rig_factory=rig_factory)

    table = injections(campaign, campaign_dir=tmp_path, client=tiled)

    channels = sorted(tiled["gc_raw"][result["uid"]].keys())
    assert len(channels) == 2
    assert len(table) == 3 * 2
    assert sorted(table["channel"].unique()) == channels
    one = table[table["channel"] == channels[0]].reset_index(drop=True)
    assert list(one["entry"]) == [0, 1, 2]
    assert list(one["injection_type"]) == ["blank", "sample", "sentinel"]
    assert list(one["method_id"]) == ["M_A", "M_B", "M_A"]
    assert set(table["tag"]) == {"s1_001"} and set(table["plan"]) == {"injections"}
    assert set(table["run_exit"]) == {"success"}
    assert one.loc[1, "gas.flows.N2_mfc"] == 10 and pd.isna(one.loc[0, "gas.flows.N2_mfc"])
    assert set(table["oven.initial_temp"]) == {40.0}            # the method's parameters
    assert set(table["inlets.0.pressure_bar.initial_value"]) == {2.0}
    assert table["injection_time"].is_monotonic_increasing
    assert one["end_utc"].is_monotonic_increasing and one["end_utc"].notna().all()
    assert (one["duration_s"] >= 0).all()
    both = table.groupby("row")["end_utc"].nunique()
    assert (both == 1).all()                         # one injection, one end, on both channels

    rt, sig = trace(one.iloc[2])
    want_rt, want_sig = get_trace(tiled["gc_raw"][result["uid"]], channels[0], int(one.loc[2, "row"]))
    np.testing.assert_allclose(rt, want_rt)
    np.testing.assert_allclose(sig, want_sig)


def test_a_finished_run_is_read_from_the_cache(tmp_path, svc, rig_factory, tiled, monkeypatch,
                                               runners_up):
    campaign = unique("CACHE")
    path = tmp_path / "injections.json"
    path.write_text(json.dumps({"campaign": campaign, "injections": [{"method": "M_A"}]}))
    run_plan("injections", load_config(path, config_model("injections", svc.cfg)),
             svc, rig_factory=rig_factory)
    first = injections(campaign, campaign_dir=tmp_path, client=tiled)

    def no_tiled(*args, **kwargs):
        raise AssertionError("read Tiled again")

    monkeypatch.setattr(analysis, "get_trace", no_tiled)
    monkeypatch.setattr(analysis, "get_trace_metadata", no_tiled)
    again = injections(campaign, campaign_dir=tmp_path, client=tiled)
    pd.testing.assert_frame_equal(again, first, check_dtype=False)
    assert (tmp_path / "cache" / campaign / "injections.csv").is_file()


# ---- liquid-GC-like: one channel, a vial, written directly ---------------------


PARAMS = {"oven": {"initial_temp": 60.0, "ramps": [{"final_temp": 200.0, "rate": 15.0}]},
          "inlets": [{"inlet": 1, "split_ratio": 20.0}]}


def channel_data(name: str, i: int, method: str) -> ChannelData:
    rt = np.arange(200) / 100.0
    sig = np.zeros(200)
    sig[50 + i] = 100.0
    return ChannelData(
        channel=name, signal=sig, retention_time=rt, sampling_rate_per_min=100.0,
        invariant_meta={"channel": name, "signal_unit": "pA", "time_unit": "min",
                        "sampling_rate_per_min": 100.0, "n_points": 200, "method_id": method},
        per_injection_meta={"injection_time": pd.Timestamp("2026-11-09T10:00:00")
                            + pd.Timedelta(minutes=20 * i),
                            "method_id": method, "method_parameters": json.dumps(PARAMS)},
    )


START = pd.Timestamp("2026-11-09T09:58:00", tz="UTC").timestamp()


def write_events(run, n: int) -> None:
    """The run's primary stream as TiledWriter leaves it: one event per
    injection, at its end by the wall clock (the first 2 min after the
    start, then every 20 min)."""
    run.create_container("primary").write_table(pd.DataFrame({
        "seq_num": range(1, n + 1), "time": [START + 120 + 1200 * i for i in range(n)],
        "gc_row_key": range(1, n + 1)}), key="internal")


def write_run(tiled, campaign: str, n: int, *, planned=None, setup="liquid-gc", stop=True,
              events=True):
    """A run as the runner leaves it: start (and stop) metadata, ``n`` of the
    ``planned`` injections (default all) in gc_raw, and their events."""
    uid = str(uuid.uuid4())
    entries = [{"method": "L_A", "vial": 3, "gas": None,
                "injection_type": "standard"}] * (planned or n)
    start = {"uid": uid, "gc_agent_gate_campaign": campaign, "tag": "s1_std_001",
             "plan_name": "injections", "setup": setup, "injections": entries, "time": START}
    run = tiled.create_container(uid, metadata={"start": start, **(
        {"stop": {"exit_status": "success"}} if stop else {})})
    store = PerInjectionChromatogramStore(tiled)
    store.open_campaign(uid)
    for i in range(n):
        store.append({"FID1A": channel_data("FID1A", i, "L_A")}, row_key=i + 1)
    if events:
        write_events(run, n)
    return uid, run


def test_one_channel_gives_one_row_per_injection(tmp_path, tiled):
    campaign = unique("ONE")
    uid, _ = write_run(tiled, campaign, 2)
    table = injections(campaign, campaign_dir=tmp_path, client=tiled)
    assert len(table) == 2 and set(table["channel"]) == {"FID1A"}
    assert list(table["vial"]) == [3, 3] and set(table["injection_type"]) == {"standard"}
    assert set(table["oven.ramps.0.rate"]) == {15.0} and set(table["inlets.0.split_ratio"]) == {20.0}
    assert set(table["signal_unit"]) == {"pA"} and set(table["run_uid"]) == {uid}
    assert list(table["duration_s"]) == [120.0, 1200.0]
    assert table.loc[1, "end_utc"] == pd.Timestamp("2026-11-09T10:20:00", tz="UTC")
    rt, sig = trace(table.iloc[1])
    assert rt[np.argmax(sig)] == pytest.approx(0.51)


def test_a_run_still_going_is_read_again(tmp_path, tiled):
    campaign = unique("LIVE")
    uid, run = write_run(tiled, campaign, 1, planned=2, stop=False, events=False)
    first = injections(campaign, campaign_dir=tmp_path, client=tiled)
    assert len(first) == 1 and first["run_exit"].isna().all()
    assert first["end_utc"].isna().all()             # no event yet: no wall-clock end

    store = PerInjectionChromatogramStore(tiled)
    store.open_campaign(uid)
    store.append({"FID1A": channel_data("FID1A", 1, "L_A")}, row_key=2)
    write_events(run, 2)
    run.update_metadata(metadata={**dict(run.metadata), "stop": {"exit_status": "abort"}})

    again = injections(campaign, campaign_dir=tmp_path, client=tiled)
    assert list(again["row"]) == [1, 2] and set(again["run_exit"]) == {"abort"}
    assert again["end_utc"].notna().all()


def test_an_aborted_runs_last_injection_can_come_after_its_stop(tmp_path, tiled):
    # the GC ends its injection after the abort, and the row reaches Tiled then
    campaign = unique("LATE")
    uid, run = write_run(tiled, campaign, 1, planned=2, stop=False, events=False)
    run.update_metadata(metadata={**dict(run.metadata), "stop": {"exit_status": "abort"}})
    assert len(injections(campaign, campaign_dir=tmp_path, client=tiled)) == 1
    store = PerInjectionChromatogramStore(tiled)
    store.open_campaign(uid)
    store.append({"FID1A": channel_data("FID1A", 1, "L_A")}, row_key=2)
    assert list(injections(campaign, campaign_dir=tmp_path, client=tiled)["row"]) == [1, 2]


# ---- refusals -------------------------------------------------------------------


def test_two_setups_under_one_campaign_name_need_a_setup(tmp_path, tiled):
    campaign = unique("CLASH")
    write_run(tiled, campaign, 1, setup="bran")
    write_run(tiled, campaign, 1, setup="liquid-gc")
    with pytest.raises(ValueError, match="several setups"):
        injections(campaign, campaign_dir=tmp_path, client=tiled)
    table = injections(campaign, campaign_dir=tmp_path, setup="bran", client=tiled)
    assert len(table) == 1


def test_more_injections_than_entries_is_refused(tmp_path, tiled):
    campaign = unique("EXTRA")
    write_run(tiled, campaign, 2, planned=1)
    with pytest.raises(RuntimeError, match="more injections than the plan has entries"):
        injections(campaign, campaign_dir=tmp_path, client=tiled)


def test_without_a_campaign_it_says_so(tmp_path, tiled, monkeypatch):
    monkeypatch.delenv("LAB_AGENT_GATE_CAMPAIGN", raising=False)
    with pytest.raises(RuntimeError, match="LAB_AGENT_GATE_CAMPAIGN"):
        injections(campaign_dir=tmp_path, client=tiled)


def test_a_new_campaign_has_an_empty_table(tmp_path, tiled):
    table = injections(unique("EMPTY"), campaign_dir=tmp_path, client=tiled)
    assert table.empty and list(table.columns) == analysis.COLUMNS


# ---- the assignment: peaks.csv, assignments.csv and their check -------------------


PEAKS = """compound,channel,role,path,t_ref_min,evidence,confidence
methanol,FID1A,target,,2.31,standard (seq 8),high
ethanol,FID1A,target,,2.95,standard (seq 8),high
acetone,FID1A,system,,1.90,blank (seq 3),high
"""


def campaign_folder(tmp_path):
    """A campaign folder with a processing, peaks.csv and two injections assigned."""
    (tmp_path / "processing.py").write_text("def process(t, y): ...\n")
    (tmp_path / "processing.json").write_text('{"theta": 0.004}\n')
    (tmp_path / "peaks.csv").write_text(PEAKS)
    h = analysis.processing_hash(tmp_path)
    (tmp_path / "assignments.csv").write_text(
        "run_uid,row,channel,compound,t_min,width_min,tailing,area,t_pred_min,status,processing\n"
        f"u1,1,FID1A,methanol,2.30,0.020,1.1,410.5,,found,{h}\n"
        f"u1,1,FID1A,ethanol,2.96,0.022,1.2,380.0,,found,{h}\n"
        f"u1,1,FID1A,acetone,1.91,0.030,,,,found,{h}\n"
        f"u1,1,FID1A,unknown_1,3.40,0.025,,12.0,,found,{h}\n"
        f"u1,2,FID1A,methanol,2.10,0.021,1.1,,2.12,ambiguous,{h}\n"
        f"u1,2,FID1A,ethanol,,,,,2.70,missed,{h}\n")
    return tmp_path


def problems(call) -> list[str]:
    with pytest.raises(analysis.CheckError) as e:
        call()
    return e.value.problems


def test_good_files_pass_with_numbers(tmp_path):
    folder = campaign_folder(tmp_path)
    peaks = analysis.check_peaks(folder)
    assert set(peaks["role"]) == {"target", "system"} and peaks["t_ref_min"].dtype == float
    rows = analysis.check_assignments(folder)
    assert len(rows) == 6 and rows["row"].dtype == int
    assert rows.loc[5, "status"] == "missed" and pd.isna(rows.loc[5, "t_min"])
    assert rows.loc[4, "t_pred_min"] == 2.12


def test_the_hash_covers_the_settings_too(tmp_path):
    folder = campaign_folder(tmp_path)
    before = analysis.processing_hash(folder)
    (folder / "processing.json").write_text('{"theta": 0.005}\n')
    assert analysis.processing_hash(folder) != before and len(before) == 8
    found = problems(lambda: analysis.check_assignments(folder))
    assert len(found) == 1 and "6 row(s) were written by processing" in found[0]
    assert "re-extract" in found[0]


def test_a_bad_peaks_file_is_refused_with_every_problem(tmp_path):
    folder = campaign_folder(tmp_path)
    (folder / "peaks.csv").write_text(PEAKS + "methanol,FID1A,solvent,,x,?,sure\n"
                                              "unknown_2,FID1A,other,,,,low\n")
    found = problems(lambda: analysis.check_peaks(folder))
    assert any("role 'solvent'" in p for p in found)
    assert any("confidence 'sure'" in p for p in found)
    assert any("t_ref_min 'x'" in p for p in found)
    assert any("unknown_2 is a name for assignments.csv" in p for p in found)
    assert "methanol on FID1A is listed more than once" in found


def test_a_bad_assignment_is_refused_with_every_problem(tmp_path):
    folder = campaign_folder(tmp_path)
    h = analysis.processing_hash(folder)
    with open(folder / "assignments.csv", "a") as f:
        f.write(f"u1,3,FID1A,propanol,3.1,,,,,found,{h}\n"       # not in peaks.csv
                f"u1,3,FID1A,methanol,,,,,,found,{h}\n"          # found without t_min
                f"u1,3,FID1A,ethanol,2.9,wide,,,,lost,{h}\n"     # bad number, bad status
                f"u1,1,FID1A,ethanol,2.96,,,,,found,{h}\n"       # twice
                f"u1,4,FID1A,methanol,2.3,,,,,found,{h}\n")      # ethanol not written
    found = problems(lambda: analysis.check_assignments(folder))
    assert any("'propanol' on 'FID1A' is not in peaks.csv" in p for p in found)
    assert any("found, but no t_min" in p for p in found)
    assert any("width_min 'wide'" in p for p in found) and any("status 'lost'" in p for p in found)
    assert any("more than one row" in p for p in found)
    assert any("u1 row 4 FID1A: no row for the target(s) ['ethanol']" in p for p in found)


def test_rows_must_be_injections_of_the_campaign(tmp_path):
    folder = campaign_folder(tmp_path)
    table = pd.DataFrame({"run_uid": ["u1"], "row": [1], "channel": ["FID1A"]})
    found = problems(lambda: analysis.check_assignments(folder, table=table))
    assert found == ["u1 row 2 FID1A is not an injection of this campaign"]


def test_missing_files_and_columns_are_named(tmp_path):
    folder = campaign_folder(tmp_path)
    (folder / "assignments.csv").write_text("run_uid,row,channel,compound,status\n")
    assert "missing column(s)" in problems(lambda: analysis.check_assignments(folder))[0]
    (folder / "peaks.csv").unlink()
    assert problems(lambda: analysis.check_assignments(folder)) == ["no such file"]
    (folder / "processing.py").unlink()
    with pytest.raises(FileNotFoundError, match="no processing yet"):
        analysis.processing_hash(folder)
