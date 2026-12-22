"""`gc-agent export` (export.py) and its data.h5 (campaign_data.py), and
``injections()``/``trace()`` reading that file off the box."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import zipfile

import h5py
import numpy as np
import pandas as pd
import pytest

from lab_agent_gate import analysis, deploy, export, gc_agent
from lab_agent_gate.analysis import injections, trace
from lab_agent_gate.campaign_data import DataFileError, read_table, write_trace
from lab_agent_gate.export import ExportError, steps, write_data
from lab_agent_gate.lab import Lab

from test_analysis import PEAKS, unique, write_run


def data_h5(tmp_path, tiled, campaign, campaign_dir=None, setup="liquid-gc"):
    path = tmp_path / "data.h5"
    counts = write_data(path, tiled, campaign=campaign, setup=setup, title="a title",
                        campaign_dir=campaign_dir or tmp_path / "no-folder",
                        tiled_uri="http://tiled:8000", tiled_node="", code="abc123")
    return path, counts


def final_files(folder, uid, rows=(1, 2)):
    """peaks.csv and assignments.csv that pass their check for ``uid``'s rows."""
    folder.mkdir(exist_ok=True)
    (folder / "processing.py").write_text("def process(t, y): ...\n")
    (folder / "peaks.csv").write_text(PEAKS.replace("FID1A", "FID1A"))
    h = analysis.processing_hash(folder)
    lines = ["run_uid,row,channel,compound,t_min,width_min,tailing,area,t_pred_min,status,processing"]
    for row in rows:
        lines += [f"{uid},{row},FID1A,methanol,2.30,0.020,1.1,410.5,,found,{h}",
                  f"{uid},{row},FID1A,ethanol,,,,,,missed,{h}"]
    (folder / "assignments.csv").write_text("\n".join(lines) + "\n")
    return folder


# ---- data.h5 -----------------------------------------------------------------------------------


def test_data_h5_gives_the_agent_the_same_table_and_traces(tmp_path, tiled, monkeypatch):
    campaign = unique("H5")
    write_run(tiled, campaign, 2)
    write_run(tiled, campaign, 1)
    want = injections(campaign, campaign_dir=tmp_path / "online", client=tiled)
    path, counts = data_h5(tmp_path, tiled, campaign)
    assert counts == {"injections": 3, "runs": 2, "results": []}

    monkeypatch.setenv(analysis.DATA, str(path))
    elsewhere = tmp_path / "offline"
    got = injections(campaign, campaign_dir=elsewhere)        # no client: no Tiled
    assert not elsewhere.exists()                             # and no cache written
    pd.testing.assert_frame_equal(got.drop(columns="trace_path"),
                                  want.drop(columns="trace_path"))
    for i in range(len(want)):
        monkeypatch.delenv(analysis.DATA)
        want_rt, want_sig = trace(want.iloc[i])
        monkeypatch.setenv(analysis.DATA, str(path))
        rt, sig = trace(got.iloc[i])
        np.testing.assert_array_equal(rt, want_rt)
        np.testing.assert_array_equal(sig, want_sig)


def test_without_a_name_the_files_campaign_is_read(tmp_path, tiled, monkeypatch):
    campaign = unique("NONAME")
    write_run(tiled, campaign, 1)
    path, _ = data_h5(tmp_path, tiled, campaign)
    monkeypatch.setenv(analysis.DATA, str(path))
    monkeypatch.delenv("LAB_AGENT_GATE_CAMPAIGN", raising=False)
    assert len(injections()) == 1


def test_another_campaigns_or_setups_file_is_refused(tmp_path, tiled, monkeypatch):
    campaign = unique("MINE")
    write_run(tiled, campaign, 1)
    path, _ = data_h5(tmp_path, tiled, campaign)
    monkeypatch.setenv(analysis.DATA, str(path))
    with pytest.raises(DataFileError, match="not 'other'"):
        injections("other")
    with pytest.raises(DataFileError, match="setup 'liquid-gc', not 'bran'"):
        injections(campaign, setup="bran")
    (tmp_path / "plain.h5").touch()
    with h5py.File(tmp_path / "plain.h5", "w") as f:
        f.attrs["format"] = "something else"
    monkeypatch.setenv(analysis.DATA, str(tmp_path / "plain.h5"))
    with pytest.raises(DataFileError, match="not a campaign's data.h5"):
        injections(campaign)


def test_data_h5_holds_the_runs_their_streams_and_the_final_tables(tmp_path, tiled):
    campaign = unique("ALL")
    uid, _ = write_run(tiled, campaign, 2)
    folder = final_files(tmp_path / "campaign", uid)
    path, counts = data_h5(tmp_path, tiled, campaign, campaign_dir=folder)
    assert counts["results"] == ["assignments", "peaks"]
    with h5py.File(path) as f:
        assert dict(f.attrs) == {"format": "gc-agent campaign 1", "campaign": campaign,
                                 "title": "a title", "setup": "liquid-gc",
                                 "tiled_uri": "http://tiled:8000", "tiled_node": "",
                                 "exported_at": f.attrs["exported_at"], "code": "abc123"}
        run = f[f"runs/{uid}"]
        assert json.loads(run.attrs["start"])["gc_agent_gate_campaign"] == campaign
        assert json.loads(run.attrs["stop"]) == {"exit_status": "success"}
        assert json.loads(run.attrs["not_tables"]) == []
        assert list(read_table(run["primary"])["gc_row_key"]) == [1, 2]
        trace_ = f[f"traces/{uid}/FID1A/00002"]
        assert trace_.attrs["method_id"] == "L_A" and trace_.attrs["signal_unit"] == "pA"
        assert len(trace_["signal"]) == 200
        assert list(read_table(f["results/peaks"])["compound"]) == ["methanol", "ethanol",
                                                                    "acetone"]
        rows = read_table(f["results/assignments"])
        assert list(rows["row"]) == [1, 1, 2, 2] and rows["area"].isna().sum() == 2
        table = read_table(f["injections"])
        assert list(table["trace_path"]) == [f"traces/{uid}/FID1A/00001",
                                             f"traces/{uid}/FID1A/00002"]


def test_it_reads_back_with_h5py_and_pandas_alone(tmp_path, tiled):
    """What the README shows, without lab_agent_gate."""
    campaign = unique("PLAIN")
    write_run(tiled, campaign, 2)
    path, _ = data_h5(tmp_path, tiled, campaign)
    with h5py.File(path) as f:
        g = f["injections"]
        table = pd.DataFrame({c: g[c].asstr()[()] if g[c].attrs["kind"] != "number" else g[c][()]
                              for c in json.loads(g.attrs["columns"])})
        signal = f[table.trace_path[1]]["signal"][()]
    assert list(table["method_id"]) == ["L_A", "L_A"] and table["vial"].tolist() == [3, 3]
    assert table["injection_time"][0] == "2026-11-09T10:00:00+00:00"
    assert np.argmax(signal) == 51


def test_traces_are_compressed_losslessly_and_an_empty_one_is_kept(tmp_path):
    t = np.linspace(0, 10, 6000) + 1e-9
    s = np.sin(t) * 1e3 + np.random.default_rng(0).normal(size=t.size)
    with h5py.File(tmp_path / "d.h5", "w") as f:
        write_trace(f, "u", "FID1A", 0, t, s, {})
        write_trace(f, "u", "FID1A", 1, [], [], {})
    with h5py.File(tmp_path / "d.h5") as f:
        for name, data in (("retention_time", t), ("signal", s)):
            d = f["traces/u/FID1A/00000"][name]
            assert (d.compression, d.compression_opts, d.shuffle) == ("gzip", 9, True)
            assert d.chunks == data.shape and d.dtype == np.float64
            assert np.array_equal(d[()], data)
        assert d.id.get_storage_size() < s.nbytes
        assert f["traces/u/FID1A/00001/signal"].shape == (0,)


def test_a_run_still_going_is_refused_and_nothing_written(tmp_path, tiled):
    campaign = unique("GOING")
    write_run(tiled, campaign, 1, planned=2, stop=False)
    with pytest.raises(ExportError, match="still going"):
        data_h5(tmp_path, tiled, campaign)
    assert list(tmp_path.glob("data.h5*")) == []


def test_final_tables_that_fail_their_check_are_refused(tmp_path, tiled):
    campaign = unique("BAD")
    uid, _ = write_run(tiled, campaign, 2)
    folder = final_files(tmp_path / "campaign", uid, rows=(1, 7))     # row 7 isn't an injection
    with pytest.raises(ExportError, match="row 7 FID1A is not an injection of this campaign"):
        data_h5(tmp_path, tiled, campaign, campaign_dir=folder)


# ---- steps.csv ---------------------------------------------------------------------------------


def session_lines(*messages):
    out = [{"type": "session", "id": "s"}, {"type": "model_change", "modelId": "opus"}]
    for i, (role, extra) in enumerate(messages):
        out.append({"type": "message", "timestamp": f"2026-12-01T12:00:0{i}Z",
                    "message": {"role": role, **extra}})
    return "".join(json.dumps(x) + "\n" for x in out) + '{"partial'


def test_steps_has_a_row_per_message_with_its_billed_cost(tmp_path):
    sessions = tmp_path / "sessions"
    (sessions / "reviewers").mkdir(parents=True)
    (sessions / "a.jsonl").write_text(session_lines(
        ("user", {"content": "go"}),
        ("assistant", {"model": "opus", "responseId": "gen-1", "durationMs": 2500,
                       "usage": {"input": 4, "output": 281, "cacheRead": 10740, "cacheWrite": 114}}),
        ("toolResult", {"toolName": "bash", "durationMs": 1200, "isError": True})))
    (sessions / "reviewers" / "r.jsonl").write_text(session_lines(
        ("assistant", {"model": "opus", "responseId": "gen-2"})))
    proxy = (b'{"campaign": "c", "generation": "gen-1", "cost": 0.25}\n'
             b'{"campaign": "c", "generation": "gen-2"}\n'
             b'{"campaign": "c", "generation": "gen-2", "cost": 0.5, "cost_from": "generation"}\n')

    table = steps(export.tree(sessions, (), ""), proxy)
    assert list(table.columns) == export.STEP_COLUMNS
    assert list(table["what"]) == ["user", "reply", "tool", "reply"]
    assert list(table["kind"]) == ["main", "main", "main", "reviewer"]
    assert list(table["session"]) == ["a.jsonl"] * 3 + ["reviewers/r.jsonl"]
    reply = table.iloc[1]
    assert (reply["duration_s"], reply["tokens_out"], reply["cache_read"], reply["cost"]) == \
        (2.5, 281, 10740, 0.25)
    assert table.iloc[2]["tool"] == "bash" and table.iloc[2]["error"] is True
    assert table.iloc[3]["cost"] == 0.5                   # the stopped reply, looked up later


# ---- the zip, on the host ----------------------------------------------------------------------


SETUP = "liquid-gc"


def lab_folder(tmp_path, campaign):
    """A setup's data folder as a campaign leaves it, and a deployed record."""
    lab = Lab(tmp_path / "lab")
    data = lab.data(SETUP)
    state, scratch = data / "state", data / "scratch"
    folder = scratch / "campaigns" / campaign
    (folder / "cache" / campaign / "traces").mkdir(parents=True)
    (folder / "cache" / campaign / "injections.csv").write_text("cached\n")
    (folder / "analysis").mkdir()
    (folder / "analysis" / "s3.py").write_text("print('s3')\n")
    (folder / "report.md").write_text("# report\n")
    (folder / "elsewhere").symlink_to(tmp_path)
    (scratch / "sessions" / campaign / "analysts").mkdir(parents=True)
    (scratch / "sessions" / campaign / "main.jsonl").write_text(session_lines(
        ("assistant", {"model": "opus", "responseId": "gen-1"})))
    (scratch / "sessions" / campaign / "analysts" / "a.jsonl").write_text(session_lines())
    (scratch / "AGENTS.md").write_text("instructions\n")
    (scratch / "hints" / "proposed").mkdir(parents=True)
    (scratch / "hints" / "INDEX.md").write_text("hints\n")
    (state / "journal").mkdir(parents=True)
    (state / "journal" / f"{campaign}.jsonl").write_text('{"seq": 1}\n')
    (state / "llm-proxy").mkdir()
    (state / "llm-proxy" / "llm_proxy.jsonl").write_text(
        f'{{"campaign": "{campaign}", "generation": "gen-1", "cost": 0.1}}\n'
        '{"campaign": "another", "generation": "gen-9", "cost": 9}\n')
    (state / "audit.jsonl").write_text(f'{{"campaign": "{campaign}", "seq": 1}}\n'
                                       '{"campaign": null, "seq": 2}\nnot json\n')
    (state / "campaigns").mkdir()
    (state / "campaigns" / f"{campaign}.json").write_text(json.dumps(
        {"title": "alcohol mixture", "slug": campaign, "created": "2026-12-01T12:29:21+00:00"}))
    (state / "ABOUT.json").write_text("{}\n")
    (state / "deployed.json").write_text('{"code": "abc"}\n')
    (data / "settings" / "ff6e35f" / "setups" / SETUP).mkdir(parents=True)
    (data / "settings" / "ff6e35f" / "setups" / SETUP / "setup.yaml").write_text("name: x\n")
    (data / "settings" / "in_effect.json").write_text("{}\n")
    (data / "settings" / "current").symlink_to("ff6e35f")
    (data / "exchange" / "runs" / campaign).mkdir(parents=True)
    (data / "exchange" / "runs" / campaign / "S1_001.log").write_text("log\n")
    return lab


@pytest.fixture
def gateway(tmp_path, tiled, monkeypatch):
    """The lab folder, and the gateway's part played by a fake `docker compose
    exec` that writes data.h5 from the test's Tiled."""
    campaign = unique("ZIP")
    uid, _ = write_run(tiled, campaign, 2)
    lab = lab_folder(tmp_path, campaign)
    monkeypatch.setattr(gc_agent, "lab", lambda: lab)
    monkeypatch.setattr(deploy, "deployed", lambda here, setup: {"code": "abc"})
    monkeypatch.setattr(deploy, "compose_command", lambda here, setup, docker: ["compose"])
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        out = export.exports_dir(lab.data(SETUP) / "state") / campaign
        out.mkdir(parents=True)
        counts = write_data(out / "data.h5", tiled, campaign=campaign, setup=SETUP, title="t",
                            campaign_dir=tmp_path / "none", tiled_uri="http://tiled:8000",
                            tiled_node="", code="abc")
        (out / "versions.txt").write_text("numpy==2.3.0\n")
        return subprocess.CompletedProcess(argv, 0, json.dumps({"folder": str(out), **counts}), "")

    monkeypatch.setattr(export.subprocess, "run", run)
    return lab, campaign, uid, calls


def test_the_zip_holds_the_parts_and_their_checksums(gateway):
    lab, campaign, uid, calls = gateway
    out = export.export(SETUP, campaign, docker=["docker"])
    target = lab.exports_dir / SETUP / f"{campaign}.zip"
    assert out[0].startswith(f"{target} (") and "2 injection rows from 1 runs" in out[0]
    assert calls == [["compose", "exec", "-T", "gateway", "gc-agent", "export-here", SETUP,
                      campaign]]
    assert not export.exports_dir(lab.data(SETUP) / "state").joinpath(campaign).exists()

    with zipfile.ZipFile(target) as z:
        names = {n.removeprefix(f"{campaign}/") for n in z.namelist()}

        def read(name):
            return z.read(f"{campaign}/{name}")

        sums = read("SHA256SUMS").decode().splitlines()
        for line in sums:
            digest, name = line.split("  ", 1)
            assert hashlib.sha256(read(name)).hexdigest() == digest
        assert {line.split("  ", 1)[1] for line in sums} == names - {"SHA256SUMS"}
        assert names == {
            "data.h5", "README.md", "SHA256SUMS",
            "agent/analysis/s3.py", "agent/report.md",
            "trace/sessions/main.jsonl", "trace/sessions/analysts/a.jsonl",
            "trace/llm_proxy.jsonl", "trace/audit.jsonl", "trace/notify.jsonl",
            "trace/journal.jsonl", "trace/steps.csv",
            "trace/instructions/AGENTS.md", "trace/instructions/hints/INDEX.md",
            "record/campaign.json", "record/ABOUT.json", "record/deployed.json",
            "record/settings/in_effect.json",
            f"record/settings/ff6e35f/setups/{SETUP}/setup.yaml",
            "record/runs/S1_001.log", "record/versions.txt"}
        assert read("trace/llm_proxy.jsonl").decode().count("\n") == 1
        assert read("trace/audit.jsonl") == f'{{"campaign": "{campaign}", "seq": 1}}\n'.encode()
        assert read("trace/notify.jsonl") == b""
        steps_ = pd.read_csv(z.open(f"{campaign}/trace/steps.csv"))
        assert list(steps_["cost"]) == [0.1]
        readme = read("README.md").decode()
        assert f"# Campaign `{campaign}`: alcohol mixture" in readme
        assert "the setup's own Tiled (http://tiled:8000)" in readme


def test_refused_unknown_campaign_setup_down_or_zip_there(gateway, monkeypatch):
    lab, campaign, _, calls = gateway
    with pytest.raises(ExportError, match="has no campaign 'nope'"):
        export.export(SETUP, "nope", docker=["docker"])
    target = lab.exports_dir / SETUP / f"{campaign}.zip"
    target.parent.mkdir(parents=True)
    target.write_text("earlier")
    with pytest.raises(ExportError, match="is already there"):
        export.export(SETUP, campaign, docker=["docker"])
    monkeypatch.setattr(deploy, "deployed", lambda here, setup: None)
    with pytest.raises(ExportError, match="isn't up"):
        export.export(SETUP, campaign, to=lab.root, docker=["docker"])
    assert calls == [] and target.read_text() == "earlier"


def test_a_gateway_that_fails_leaves_no_zip(gateway, monkeypatch):
    lab, campaign, _, _ = gateway
    monkeypatch.setattr(export.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(
        argv, 1, "", "gc-agent export-here: run(s) ['u'] are still going"))
    with pytest.raises(ExportError, match="couldn't write data.h5: .*still going"):
        export.export(SETUP, campaign, docker=["docker"])
    assert not (lab.exports_dir / SETUP).exists() or not list((lab.exports_dir / SETUP).iterdir())


def test_the_command_takes_the_setup_campaign_and_a_folder(tmp_path):
    args = gc_agent.build_parser().parse_args(["export", SETUP, "c1", "--to", str(tmp_path)])
    assert (args.setup, args.campaign, args.to) == (SETUP, "c1", tmp_path)
    args = gc_agent.build_parser().parse_args(["export-here", SETUP, "c1"])
    assert (args.cmd, args.setup, args.campaign) == ("export-here", SETUP, "c1")


# ---- the same zip for the lab page --------------------------------------------------


def built(tmp_path, lab, campaign, tiled, **options):
    target = tmp_path / "page" / f"{campaign}.zip"
    counts = export.build(export.Folders.of(lab.data(SETUP)), SETUP, campaign, tiled, target,
                          tiled_uri="http://tiled:8000", tiled_node="",
                          by="the web interface, for Anna", **options)
    return target, counts


def names_in(target, campaign):
    with zipfile.ZipFile(target) as z:
        return {n.removeprefix(f"{campaign}/") for n in z.namelist()}


def test_build_from_folders_makes_the_commands_zip_and_names_who(tmp_path, gateway, tiled):
    lab, campaign, uid, _ = gateway
    export.export(SETUP, campaign, docker=["docker"])
    by_command = lab.exports_dir / SETUP / f"{campaign}.zip"
    target, counts = built(tmp_path, lab, campaign, tiled)
    assert counts == {"injections": 2, "runs": 1, "results": []}
    assert names_in(target, campaign) == names_in(by_command, campaign)
    assert [p.name for p in target.parent.iterdir()] == [target.name]     # nothing partial left

    with zipfile.ZipFile(target) as z, zipfile.ZipFile(by_command) as zc:
        page_readme = z.read(f"{campaign}/README.md").decode()
        assert "by the web interface, for Anna, GC-agent code" in page_readme
        assert "by `gc-agent export`" in zc.read(f"{campaign}/README.md").decode()
        (tmp_path / "page.h5").write_bytes(z.read(f"{campaign}/data.h5"))
        (tmp_path / "command.h5").write_bytes(zc.read(f"{campaign}/data.h5"))
    with h5py.File(tmp_path / "page.h5") as f, h5py.File(tmp_path / "command.h5") as fc:
        # the setup's spelling, not the address the caller reached Tiled at
        assert (f.attrs["tiled_uri"], f.attrs["tiled_node"]) == ("http://tiled:8000", "")
        pd.testing.assert_frame_equal(read_table(f["injections"]), read_table(fc["injections"]))


def test_links_fifos_and_a_linked_folder_are_left_out(tmp_path, gateway, tiled):
    lab, campaign, _, _ = gateway
    scratch = lab.data(SETUP) / "scratch"
    key = tmp_path / "keys" / "key"
    key.parent.mkdir()
    key.write_text("TILED_API_KEY=not-for-the-zip\n")
    folder = scratch / "campaigns" / campaign
    (folder / "key.txt").symlink_to(key)
    (folder / "peaks.csv").symlink_to(key)      # its check would quote it: never read
    os.mkfifo(folder / "pipe.csv")
    (scratch / "tools").symlink_to(key.parent)
    (scratch / "sessions" / campaign / "analysts" / "b.jsonl").symlink_to(key)

    target, counts = built(tmp_path, lab, campaign, tiled)
    assert counts["results"] == []
    names = names_in(target, campaign)
    assert "agent/report.md" in names and "trace/sessions/main.jsonl" in names
    assert not {"agent/key.txt", "agent/peaks.csv", "agent/pipe.csv",
                "trace/sessions/analysts/b.jsonl"} & names
    assert not any(n.startswith(("agent/elsewhere", "trace/instructions/tools")) for n in names)
    assert b"not-for-the-zip" not in target.read_bytes()


def test_a_linked_campaign_folder_gives_no_agent_files(tmp_path, gateway, tiled):
    lab, campaign, _, _ = gateway
    campaigns_dir = lab.data(SETUP) / "scratch" / "campaigns"
    (campaigns_dir / campaign).rename(tmp_path / "moved")
    (campaigns_dir / campaign).symlink_to(tmp_path / "moved")
    target, _ = built(tmp_path, lab, campaign, tiled)
    assert not any(n.startswith("agent/") for n in names_in(target, campaign))


def test_past_2_gb_it_asks_first_naming_the_biggest_files(tmp_path, gateway, tiled, monkeypatch):
    lab, campaign, _, calls = gateway
    monkeypatch.setattr(export, "LARGE", 100)
    big = lab.data(SETUP) / "scratch" / "campaigns" / campaign / "analysis" / "pool.csv"
    big.write_bytes(b"x" * 5000)
    with pytest.raises(export.TooLarge, match=r"over 0 GB; the biggest files: agent/analysis/"
                                              r"pool.csv \(0 MB\)") as refused:
        built(tmp_path, lab, campaign, tiled)
    assert refused.value.biggest[0] == ("agent/analysis/pool.csv", 5000)
    assert len(refused.value.biggest) == export.BIGGEST
    assert not (tmp_path / "page").exists()
    target, _ = built(tmp_path, lab, campaign, tiled, large=True)
    assert "agent/analysis/pool.csv" in names_in(target, campaign)

    with pytest.raises(ExportError, match="Add --large to pack it anyway"):
        export.export(SETUP, campaign, docker=["docker"])
    assert calls == []                          # asked before the gateway's minute of work
    export.export(SETUP, campaign, large=True, docker=["docker"])
    assert (lab.exports_dir / SETUP / f"{campaign}.zip").is_file()
    args = gc_agent.build_parser().parse_args(["export", SETUP, "c1", "--large"])
    assert args.large is True


def test_the_final_tables_are_checked_on_their_copy(tmp_path, gateway, tiled):
    lab, campaign, uid, _ = gateway
    final_files(lab.data(SETUP) / "scratch" / "campaigns" / campaign, uid)
    target, counts = built(tmp_path, lab, campaign, tiled)
    assert counts["results"] == ["assignments", "peaks"]
    assert {"agent/peaks.csv", "agent/assignments.csv"} <= names_in(target, campaign)
