"""The one check every instrument action goes through (docs/agent/gateway.md).

Refuses while the kill switch is engaged. Every decision is audited. Nothing
here ever proceeds on doubt. Questions and the campaign budget used to be
checked here too; since 2026-09-22 they are not safety controls (safety doc
§7): questions live in pi, and the agent manages its own budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .audit import AuditLog
from .killswitch import KillSwitch


class Refused(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


@dataclass(frozen=True)
class Action:
    campaign: str
    name: str
    args: dict = field(default_factory=dict)


class Guard:
    def __init__(self, kill: KillSwitch, audit: AuditLog):
        self.kill, self.audit = kill, audit

    def refuse(self, action: Action, code: str, detail: str, role: str = "agent") -> Refused:
        """Audit a refusal and return the exception to raise."""
        self.audit.append("guard.refused", role=role, campaign=action.campaign,
                          args={"action": action.name, **action.args},
                          result={"code": code, "detail": detail})
        return Refused(code, detail)

    def check(self, action: Action, *, role: str = "agent") -> None:
        if self.kill.is_engaged():
            raise self.refuse(action, "kill_switch", "kill switch is engaged", role)
        self.audit.append("guard.allowed", role=role, campaign=action.campaign,
                          args={"action": action.name, **action.args})
