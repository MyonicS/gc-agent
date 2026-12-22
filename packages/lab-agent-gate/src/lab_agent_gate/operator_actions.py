"""Operator commands, run on the host directly against a setup's state directory.

Until 2026-09-22 these were routes on a second gateway socket that only the
operator could reach. Each of them only reads or writes files in the state
directory (the kill switch, the audit log, the journal, the notifier's log),
which is never mounted into the agent container, so the host CLI (`gc-agent`)
does them itself and one gateway process serves the agent. Every action is
audited with role ``operator``; a journal entry written here is by
``human``.
"""

from __future__ import annotations

from pathlib import Path

from .config import GatewayConfig
from .journal import Journal
from .liveness import Watchdog
from .notify import build_notifier
from .safety.audit import AuditLog
from .safety.killswitch import KillSwitch

ROLE = "operator"


def engage(state_dir: Path, by: str) -> dict:
    """Engage a setup's kill switch: ``KILL`` written and audited. Needs
    nothing but the state directory, so it works whatever else is broken."""
    state_dir.mkdir(parents=True, exist_ok=True)
    switch = KillSwitch(state_dir / "KILL")
    switch.engage(by)
    AuditLog(state_dir / "audit.jsonl").append("kill.engage", role=ROLE, args={"by": by})
    return switch.status()


def clear(cfg: GatewayConfig, by: str) -> dict:
    """Clear the kill switch. Never touches the hardware; the next plan sets
    its own conditions."""
    cfg.ensure_dirs()
    return clear_in(cfg.state_dir, by)


def clear_in(state_dir: Path, by: str) -> dict:
    """``clear`` from the state directory alone (the lab page has no setup's
    configuration, only its folders)."""
    switch = KillSwitch(state_dir / "KILL")
    switch.clear(by)
    AuditLog(state_dir / "audit.jsonl").append("kill.clear", role=ROLE, args={"by": by})
    return switch.status()


def make_safe(setup_dir: Path, state_dir: Path, by: str) -> dict:
    """After ``engage``: every device of the manifest's ``safe_state`` to its
    safe value (the MFCs to 0), from this process, so it works while the
    gateway is busy, hung or dead. Reads only the setup's devices and their
    safe values (``set_safe_state``), so a setup that does not load as a
    whole still has its gas closed. A device that fails to load or to
    confirm does not stop the others; failures are in the result and
    audited. Raises ``ManifestError`` only when ``setup.yaml`` itself
    cannot be read."""
    from .instrument.devices import set_safe_state

    done, failed = set_safe_state(setup_dir)
    AuditLog(state_dir / "audit.jsonl").append("kill.safe_state", role=ROLE,
                                               args={"devices": done}, result={"failed": failed})
    return {"safe_state": {"set": done, "failed": failed}}


def alert_kill(cfg: GatewayConfig, by: str, failed: dict[str, str]) -> None:
    """The alerts of an engaged kill switch, sent after the gas is closed so
    a slow notifier cannot hold it up."""
    notifier = build_notifier(cfg)
    notifier.alert("kill_switch", f"engaged by {by}")
    if failed:
        notifier.alert("device_not_safe", f"kill switch: check {sorted(failed)} by hand")


def watchdog(cfg: GatewayConfig, campaign: str | None) -> dict:
    """The liveness sweep; with no active campaign, there is no session to
    watch, and only the model's outage is looked at."""
    cfg.ensure_dirs()
    sessions = cfg.scratch_dir / "sessions" / campaign if cfg.scratch_dir and campaign else None
    dog = Watchdog(build_notifier(cfg), AuditLog(cfg.audit_file), llm_flag=cfg.llm_flag_file,
                   state_file=cfg.state_dir / "watchdog.json", session_dir=sessions)
    return {"findings": dog.sweep(campaign, role=ROLE)}


def notify_test(cfg: GatewayConfig) -> dict:
    cfg.ensure_dirs()
    notifier = build_notifier(cfg)
    sent = notifier.alert("test", "notifier test from operator")
    AuditLog(cfg.audit_file).append("notify.test", role=ROLE, result={"sent": sent})
    return {"sent": sent, "backend": notifier.backend.name}


def journal_append(cfg: GatewayConfig, campaign: str, text: str, by: str | None = None) -> dict:
    """A note from the operator, which the agent reads with ``journal tail``;
    ``by`` names who wrote it (the page's login)."""
    cfg.ensure_dirs()
    entry = Journal(cfg.journal_dir).append(campaign, "human", text, by=by)
    AuditLog(cfg.audit_file).append("journal.append", role=ROLE, campaign=campaign,
                                    args={"seq": entry["seq"], "author": "human", "by": by})
    return {"seq": entry["seq"]}


def note(state_dir: Path, campaign: str, text: str, by: str) -> dict:
    """``journal_append`` from the state directory alone, for the lab page:
    a note under the person's name."""
    entry = Journal(state_dir / "journal").append(campaign, "human", text, by=by)
    AuditLog(state_dir / "audit.jsonl").append("journal.append", role=ROLE, campaign=campaign,
                                               args={"seq": entry["seq"], "author": "human", "by": by})
    return entry


def stop_plan(state_dir: Path, by: str) -> dict:
    """Stop the running plan before its next injection (never inside one),
    as the agent's ``plan stop`` does, with who asked in ``plan.json`` and
    the audit line. Needs only the state directory. No plan running is an
    answer, not an error."""
    from .instrument.plan_configs import PlanError
    from .instrument.runs import RunStatus

    try:
        state = RunStatus(state_dir / "plan.json").request_stop(by=by)
    except PlanError as e:
        if e.code == "no_plan_running":
            return {"stop_requested": False, "detail": "no plan is running"}
        raise
    AuditLog(state_dir / "audit.jsonl").append("plan.stop_requested", role=ROLE,
                                               campaign=state.get("campaign"),
                                               args={"tag": state.get("tag"), "by": by})
    return {"stop_requested": True, "tag": state.get("tag"),
            "detail": "the run ends before its next injection"}
