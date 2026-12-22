"""Liveness: the operator-side watchdog sweep (safety doc §7).

The watchdog runs from the operator side on a timer, so it keeps working when
the agent has died. Each sweep sends at most one alert per finding through the
notifier, and never the same one twice:

- ``llm_down``: the LLM proxy's down flag. Once per outage (per flag text).
- ``agent_idle``: the agent ended a long turn with nothing pending and has
  been idle since (the Bran campaign stopped twice for ~21 h on a false
  belief that its context was full; round-2 review, H9). Read from pi's
  session file: roles, stop reasons and timestamps only, never the agent's
  text, so the notifier still carries nothing the agent wrote except
  questions. A short turn is a chat with the operator, who is there to see
  it; a question pending, a tool call running or a plan the agent is waiting
  on is not idle. Once per ended turn.

The state file (``watchdog.json``) keeps what was sent, so nothing is sent
twice, and what the last sweep found, with since when, for the lab page::

    {"sent": {"agent_idle": "<turn id>"},
     "findings": [{"kind": "agent_idle", "detail": "...", "since": "<ISO time>"}],
     "swept_at": "<ISO time>"}

(Until 2026-09-22 it also watched the gateway's question queue and the
agent's heartbeat; questions now live in pi, and an agent waiting for its
operator is not a fault.)
"""

from __future__ import annotations

import json
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from ._files import now_iso, now_ts, read_json, write_json

IDLE_AFTER_MIN = 15    # idle this long after its turn ended before it is a finding
LONG_TURN_MIN = 20     # a turn shorter than this is a chat with the operator


def _ts(entry: dict) -> float | None:
    try:
        return datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def last_turn(session_dir: Path) -> dict | None:
    """The end of the agent's last turn in its newest pi session, if the
    session ends with one: {"id", "ended", "started"} (epoch seconds), or
    None while it works, waits on a tool, or has nothing to read."""
    # Regular files only: the agent can write here, and a pipe or a dangling
    # link would stop the watchdog.
    sessions = sorted((p for p in session_dir.glob("*.jsonl") if stat.S_ISREG(p.lstat().st_mode)),
                      key=lambda p: p.lstat().st_mtime)
    if not sessions:
        return None
    end = start = None
    for line in reversed(sessions[-1].read_text(errors="replace").splitlines()):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = entry.get("message") if entry.get("type") == "message" else None
        if not isinstance(msg, dict):
            continue
        if end is None:
            # The last message must close a turn: an assistant reply that stopped
            # (not a tool call waiting for its result, not an error).
            if msg.get("role") != "assistant" or msg.get("stopReason") != "stop":
                return None
            end = entry
        elif msg.get("role") == "user":
            start = entry
            break
    ended, started = _ts(end), _ts(start) if start else None
    if ended is None:
        return None
    return {"id": end.get("id"), "ended": ended, "started": started}


def outages(flag: str) -> str:
    """What names the outages in llm-proxy's flag: each line's since and
    backend, without its count and reason, which change while it lasts."""
    return "\n".join(re.sub(r": \d+ consecutive failures: .*", "", line) for line in flag.splitlines())


def is_news(key: str, sent: str | None) -> bool:
    """Whether ``key`` names something no alert was sent for: one of two
    backends back is no news, a second one down is."""
    return not set(key.splitlines()) <= set((sent or "").splitlines())


class Watchdog:
    def __init__(self, notifier, audit, *, llm_flag: Path, state_file: Path,
                 session_dir: Path | None = None, clock=now_ts):
        self.notifier, self.audit = notifier, audit
        self.llm_flag, self.state_file, self.session_dir = llm_flag, state_file, session_dir
        self.clock = clock

    def _idle(self) -> dict | None:
        if self.session_dir is None or not self.session_dir.is_dir():
            return None
        turn = last_turn(self.session_dir)
        if turn is None or turn["started"] is None:
            return None
        now = self.clock()
        idle_min = (now - turn["ended"]) / 60
        turn_min = (turn["ended"] - turn["started"]) / 60
        if idle_min < IDLE_AFTER_MIN or turn_min < LONG_TURN_MIN:
            return None
        ended = datetime.fromtimestamp(turn["ended"]).astimezone().strftime("%Y-%m-%d %H:%M %Z")
        return {"kind": "agent_idle", "key": turn["id"], "since": _iso(turn["ended"]),
                "detail": f"the agent ended a {turn_min / 60:.1f} h turn at {ended} with nothing "
                          f"pending and has been idle {idle_min:.0f} min; look in pi"}

    def sweep(self, campaign: str, *, role: str = "operator") -> list[dict]:
        sent = read_json(self.state_file, {}).get("sent", {})
        findings: list[dict] = []
        if self.llm_flag.exists():
            detail = self.llm_flag.read_text().strip()
            findings.append({"kind": "llm_down", "key": outages(detail),
                             "since": _iso(self.llm_flag.stat().st_mtime),
                             "detail": f"{detail}; once it is back, type 'retry' in pi"})
        idle = self._idle()
        if idle:
            findings.append(idle)
        for f in findings:
            # not sent (the notifier is down, or the rate limit): the next sweep tries again
            if (not is_news(f["key"], sent.get(f["kind"]))
                    or self.notifier.alert(f["kind"], f["detail"], campaign=campaign)):
                sent[f["kind"]] = f["key"]
        if not self.llm_flag.exists():
            sent.pop("llm_down", None)   # the next outage alerts again
        out = [{"kind": f["kind"], "detail": f["detail"]} for f in findings]
        write_json(self.state_file, {
            "sent": sent, "swept_at": now_iso(),
            "findings": [{"kind": f["kind"], "detail": f["detail"], "since": f["since"]} for f in findings]})
        self.audit.append("watchdog.sweep", role=role, campaign=campaign,
                          result={"findings": out})
        return out
