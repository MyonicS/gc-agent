import pytest

from lab_agent_gate.safety.guard import Action, Refused


def action():
    return Action(campaign="c1", name="inject")


def test_allows_and_audits(services):
    services.guard.check(action())
    assert services.audit.tail(1)[0]["event"] == "guard.allowed"


def test_refuses_on_kill_switch(services):
    services.kill.engage("alice")
    with pytest.raises(Refused) as e:
        services.guard.check(action())
    assert e.value.code == "kill_switch"
    assert services.audit.tail(1)[0]["event"] == "guard.refused"


def test_questions_and_budget_are_not_checked(services):
    """Since 2026-09-22 neither is a safety control (safety doc §7): a fresh
    campaign with no budget and no answered question may act."""
    services.guard.check(Action(campaign="never-seen-before", name="inject"))
