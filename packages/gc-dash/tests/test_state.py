import json

from lab_agent_gate import campaigns
from lab_agent_gate.journal import Journal
from lab_agent_gate.lab import Lab
from lab_agent_gate.safety.killswitch import KillSwitch

from gc_dash import state


def instance(tmp_path, **setups):
    """A lab folder with these setups (a folder each under setups/); each
    setup's active campaign in its state folder, as the page writes it."""
    lab = Lab(tmp_path / "lab")
    for name, campaign in setups.items():
        lab.setup_dir(name).mkdir(parents=True)
        if campaign:
            active = lab.data(name) / "state" / "active" / "campaign.json"
            active.parent.mkdir(parents=True)
            active.write_text(json.dumps({"campaign": campaign, "since": "2026-11-16T14:03:00+00:00",
                                          "by": "test"}))
    return lab


def test_the_setups_are_the_lab_folders_setups(tmp_path):
    lab = instance(tmp_path, bran="c1", **{"liquid-gc": "c2"})
    assert state.setups(lab) == ["bran", "liquid-gc"]


def test_the_kill_switch_off_and_engaged(tmp_path):
    lab = Lab(tmp_path / "lab")
    root = lab.data_dir
    assert state.kill_switch("bran", lab) == {"engaged": False, "since": None}
    KillSwitch(root / "bran" / "state" / "KILL").engage(by="test")
    status = state.kill_switch("bran", lab)
    assert status["engaged"] and status["since"]


def test_a_bare_touch_is_engaged(tmp_path):
    lab = Lab(tmp_path / "lab")
    kill = lab.data_dir / "bran" / "state" / "KILL"
    kill.parent.mkdir(parents=True)
    kill.touch()
    assert state.kill_switch("bran", lab) == {"engaged": True, "since": None}


def test_the_campaign_is_the_active_one(tmp_path):
    lab = Lab(tmp_path / "lab")
    root = lab.data_dir
    bran = root / "bran" / "state"
    campaigns.create(bran, "molsieve check", "Anna")
    slug = campaigns.all_records(bran)[0]["slug"]
    campaigns.set_active(bran, slug, "Anna")
    assert state.campaign("bran", lab) == slug
    assert state.campaign("other", lab) is None


def test_the_journal_of_a_campaign(tmp_path):
    lab = Lab(tmp_path / "lab")
    root = lab.data_dir
    journal = Journal(root / "bran" / "state" / "journal")
    journal.append("c1", "agent", "PHASE: one")
    journal.append("c1", "human", "two")
    journal.append("c2", "agent", "elsewhere")
    assert [e["text"] for e in state.journal("bran", "c1", lab)] == ["PHASE: one", "two"]
    assert state.journal("bran", "none-yet", lab) == []
