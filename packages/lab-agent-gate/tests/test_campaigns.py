"""The campaign record, the slug and the active campaign,
the journal's `by` and the operator's stop_plan."""

import json
import multiprocessing
import os
import stat
from datetime import datetime, timezone

import pytest

from lab_agent_gate import campaigns, operator_actions
from lab_agent_gate._files import read_jsonl
from lab_agent_gate.campaigns import CAMPAIGN_NAME, CampaignError, make_slug
from lab_agent_gate.instrument.runs import RunStatus
from lab_agent_gate.journal import Journal, JournalError

NOW = datetime(2026, 11, 16, 14, 3, tzinfo=timezone.utc)


def slug(text, taken=()):
    return make_slug(text, NOW, lambda s: s in taken)


# ---- the slug ------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Separate the C4 isomers", "2026-11-16-separate-the-c4-isomers"),
    ("Hexane/heptane: 40 °C, 2 bar!", "2026-11-16-hexane-heptane-40-c-2-bar"),
    ("Trennung von Ölen und Äthern", "2026-11-16-trennung-von-olen-und-athern"),
    ("  many\n\nlines\there ", "2026-11-16-many-lines-here"),
    ("我们的 method 1", "2026-11-16-method-1"),
])
def test_the_slug_is_the_date_and_the_first_words(text, expected):
    assert slug(text) == expected


def test_the_slug_is_cut_at_a_word_within_48():
    s = slug("one two three four five six seven eight nine ten eleven twelve")
    assert s == "2026-11-16-one-two-three-four-five-six-seven"
    assert len(s) <= 48
    long = slug("a" * 100 + " b")
    assert long == "2026-11-16-" + "a" * 37 and len(long) == 48


@pytest.mark.parametrize("text", ["", "   ", "!!! ???", "我们", "\u0007​"])
def test_no_usable_words_gives_the_date_and_time(text):
    assert slug(text) == "2026-11-16-1403"


def test_a_slug_taken_gets_a_number():
    base = "2026-11-16-hexane"
    assert slug("hexane", taken={base}) == base + "-2"
    assert slug("hexane", taken={base, base + "-2"}) == base + "-3"


@pytest.mark.parametrize("text", ["Separate the C4 isomers", "", "../../etc/passwd", ".hidden",
                                  "x" * 500, "-dash first", "ÄÖÜ ß"])
def test_a_slug_is_always_a_campaign_name(text):
    assert CAMPAIGN_NAME.fullmatch(slug(text))


# ---- the record ----------------------------------------------------------------------------

def test_a_record_from_its_name(tmp_path):
    name = "  C4 isomers on the PLOT  column "
    r = campaigns.create(tmp_path, name, "Anna", now=NOW)
    assert r == {"title": "C4 isomers on the PLOT column",
                 "slug": "2026-11-16-c4-isomers-on-the-plot-column",
                 "created": "2026-11-16T14:03:00+00:00", "created_by": "Anna",
                 "sessions": [], "uploads": []}
    assert campaigns.read(tmp_path, r["slug"]) == r
    again = campaigns.create(tmp_path, name, "Ben", now=NOW)
    assert again["slug"] == r["slug"] + "-2"
    assert [x["slug"] for x in campaigns.all_records(tmp_path)] == [r["slug"], again["slug"]] \
        or [x["slug"] for x in campaigns.all_records(tmp_path)] == [again["slug"], r["slug"]]


def test_a_slug_in_use_elsewhere_is_taken(tmp_path):
    r = campaigns.create(tmp_path, "hexane", "Anna", now=NOW,
                         also_taken=lambda s: s == "2026-11-16-hexane")
    assert r["slug"] == "2026-11-16-hexane-2"


@pytest.mark.parametrize("name", ["", "   ", "x" * 121, "tab\u0007bell"])
def test_a_name_that_is_no_title_is_refused_and_nothing_written(tmp_path, name):
    with pytest.raises(CampaignError):
        campaigns.create(tmp_path, name, "Anna", now=NOW)
    assert campaigns.all_records(tmp_path) == []


def test_a_long_name_makes_a_slug_cut_at_a_word(tmp_path):
    r = campaigns.create(tmp_path, "word " * 23, "Anna", now=NOW)
    assert r["title"] == ("word " * 23).strip()
    assert len(r["slug"]) <= 48 and r["slug"].endswith("-word")


def test_a_chat_is_named_in_the_record_and_its_name_taken_away(tmp_path):
    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    chat = f"/scratch/sessions/{s}/a.jsonl"
    campaigns.note_session(tmp_path, s, chat, "glm")
    campaigns.name_chat(tmp_path, s, chat, "  baseline   check ")
    assert campaigns.read(tmp_path, s)["sessions"] == [{"file": chat, "model": "glm", "since": campaigns.read(tmp_path, s)["sessions"][0]["since"],
                                                       "name": "baseline check"}]
    campaigns.name_chat(tmp_path, s, chat, "")
    assert "name" not in campaigns.read(tmp_path, s)["sessions"][0]
    other = f"/scratch/sessions/{s}/b.jsonl"
    assert campaigns.name_chat(tmp_path, s, other, "side question")["sessions"][1]["name"] == "side question"
    for bad in ["x" * 121, "bell\u0007"]:
        with pytest.raises(CampaignError):
            campaigns.name_chat(tmp_path, s, chat, bad)


def test_rename_uploads_and_sessions(tmp_path):
    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    assert campaigns.rename(tmp_path, s, "  Hexane,  first try ")["title"] == "Hexane, first try"
    for bad in ["", "   ", "x" * 121, "a\u0007b", "a‮b", 5]:
        with pytest.raises(CampaignError):
            campaigns.rename(tmp_path, s, bad)
    up = {"name": "data.csv", "path": "/x/uploads/s/data.csv", "size": 3, "sha256": "ab",
          "at": "2026-11-16T14:04:00+00:00", "by": "Anna"}
    assert campaigns.add_upload(tmp_path, s, up)["uploads"] == [up]
    campaigns.note_session(tmp_path, s, "/scratch/sessions/s/a.jsonl", "glm")
    campaigns.note_session(tmp_path, s, "/scratch/sessions/s/a.jsonl", "opus")
    campaigns.note_session(tmp_path, s, "/scratch/sessions/s/b.jsonl", None)
    sessions = campaigns.read(tmp_path, s)["sessions"]
    assert [(x["file"], x["model"]) for x in sessions] == [
        ("/scratch/sessions/s/a.jsonl", "opus"), ("/scratch/sessions/s/b.jsonl", None)]
    with pytest.raises(CampaignError):
        campaigns.rename(tmp_path, "no-such-campaign", "x")
    with pytest.raises(CampaignError):
        campaigns.read(tmp_path, "../x")


def test_the_record_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    path = campaigns.record_file(tmp_path, s)
    before = path.read_text()

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken)
    monkeypatch.setattr(type(path), "replace", broken)
    with pytest.raises(OSError):
        campaigns.rename(tmp_path, s, "Another title")
    assert path.read_text() == before


def _add(state_dir, slug, n):
    for i in range(n):
        campaigns.add_upload(state_dir, slug, {"name": f"f{os.getpid()}-{i}"})


def test_the_lock_keeps_every_change(tmp_path):
    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    procs = [multiprocessing.Process(target=_add, args=(tmp_path, s, 20)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(30)
    assert len(campaigns.read(tmp_path, s)["uploads"]) == 80


def test_a_bad_name_is_refused(tmp_path):
    with pytest.raises(CampaignError):
        campaigns.create(tmp_path, "hexane", "Anna\u001b]0;x\u0007", now=NOW)


# ---- the active campaign -------------------------------------------------------------------

def test_the_active_campaign(tmp_path):
    assert campaigns.active(tmp_path) is None
    with pytest.raises(CampaignError):
        campaigns.set_active(tmp_path, "2026-11-16-none", "Anna")   # no record
    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    entry = campaigns.set_active(tmp_path, s, "Anna")
    assert entry["campaign"] == s and entry["by"] == "Anna" and entry["since"]
    assert campaigns.active(tmp_path) == entry
    assert campaigns.active_campaign(tmp_path) == s
    path = campaigns.active_file(tmp_path)
    assert json.loads(path.read_text()) == entry
    # root in the agent's container reads it without CAP_DAC_OVERRIDE
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o755


@pytest.mark.parametrize("content", ["not json", "[]", '{"campaign": "../x"}', '{"campaign": 5}'])
def test_an_active_file_that_is_not_one_is_no_campaign(tmp_path, content):
    path = campaigns.active_file(tmp_path)
    path.parent.mkdir()
    path.write_text(content)
    assert campaigns.active(tmp_path) is None


def test_an_active_file_that_is_a_link_is_no_campaign(tmp_path):
    (tmp_path / "elsewhere.json").write_text(json.dumps({"campaign": "c1"}))
    path = campaigns.active_file(tmp_path)
    path.parent.mkdir()
    path.symlink_to(tmp_path / "elsewhere.json")
    assert campaigns.active(tmp_path) is None


def test_the_bridge_reads_what_this_module_writes(tmp_path):
    from pi_bridge.active import read_active

    s = campaigns.create(tmp_path, "hexane", "Anna", now=NOW)["slug"]
    campaigns.set_active(tmp_path, s, "Anna")
    assert read_active(campaigns.active_file(tmp_path)) == (s, "")


# ---- the journal's by ----------------------------------------------------------------------

def test_a_journal_line_may_carry_who_wrote_it(tmp_path):
    j = Journal(tmp_path)
    assert "by" not in j.append("c1", "agent", "DECISION: go on")
    assert j.append("c1", "human", "use 40 C", by="Anna")["by"] == "Anna"
    for bad in ["", "x" * 41, "a/b", "Anna\u0007"]:
        with pytest.raises(JournalError, match="short name"):
            j.append("c1", "human", "x", by=bad)


# ---- stop_plan -----------------------------------------------------------------------------

def test_stop_plan_with_a_plan_running(tmp_path):
    status = RunStatus(tmp_path / "plan.json")
    status.path.write_text(json.dumps({"running": True, "phase": "running", "plan": "injections",
                                       "campaign": "c1", "tag": "t_001"}))
    result = operator_actions.stop_plan(tmp_path, "Anna")
    assert result["stop_requested"] is True and result["tag"] == "t_001"
    assert status.read()["stop_requested"]["by"] == "Anna"
    [line] = read_jsonl(tmp_path / "audit.jsonl")
    assert line["event"] == "plan.stop_requested" and line["role"] == "operator"
    assert line["args"] == {"tag": "t_001", "by": "Anna"} and line["campaign"] == "c1"


def test_stop_plan_with_no_plan_is_an_answer(tmp_path):
    assert operator_actions.stop_plan(tmp_path, "Anna") == {"stop_requested": False,
                                                            "detail": "no plan is running"}
    assert not (tmp_path / "audit.jsonl").exists()
