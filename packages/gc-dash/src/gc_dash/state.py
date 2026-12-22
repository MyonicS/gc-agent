"""What a setup's files say: the setups in the lab folder, the kill switch, the
campaign and its journal.

Read only, with the gateway's own classes (lab_agent_gate); nothing here
engages, clears or appends. The kill switch is found from the setup's name
alone, as ``gc-agent kill`` does, so it shows even when the setup does not load.
"""

from __future__ import annotations

from lab_agent_gate.campaigns import active_campaign
from lab_agent_gate.config import setup_state_dir
from lab_agent_gate.journal import MAX_TAIL, Journal
from lab_agent_gate.lab import Lab
from lab_agent_gate.safety.killswitch import KillSwitch


def setups(lab: Lab | None = None) -> list[str]:
    """Every setup in the lab folder (as ``gc-agent kill all``)."""
    return (lab or Lab.here()).setups()


def kill_switch(setup: str, lab: Lab | None = None) -> dict:
    """``{"engaged": bool, "since": iso time or None}``."""
    return KillSwitch(setup_state_dir(setup, lab) / "KILL").status()


def campaign(setup: str, lab: Lab | None = None) -> str | None:
    """The setup's active campaign, which the page sets (lab_agent_gate.campaigns)."""
    return active_campaign(setup_state_dir(setup, lab))


def journal(setup: str, campaign: str, lab: Lab | None = None) -> list[dict]:
    """The campaign's last journal entries, oldest first."""
    return Journal(setup_state_dir(setup, lab) / "journal").tail(campaign, MAX_TAIL)
