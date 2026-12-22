"""Human notification: gateway-built, rate-limited, publish-only.

A question is a card (a Mattermost message attachment): the gateway sets
its colour and its fixed lines (the campaign, blocking or timed, when a
timed one proceeds); the agent's header, question and options are rendered
as Markdown in it. The agent's text is refused, never truncated, if
it breaks a limit (``Question.problem``). That text leaving the lab is a
channel from the agent to the outside: safety doc §4 "Notifier" records it
and its controls. Alerts are a fixed template with no agent text. Every
attempt, sent or dropped, is logged to ``notify.jsonl`` with the message.
The one real backend is a Mattermost bot's direct message to one user; where
it goes is host configuration the agent never sees.
"""

from __future__ import annotations

import re
import time
import unicodedata
from urllib.parse import quote
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import httpx

from ._files import append_jsonl, now_iso

MAX_TITLE = 60
MAX_REASON = 300      # an alert's: room for every device's name and what to do


QUESTION_MODES = ("blocking", "timed")
# How long a timed question waits; the same constant as TIMED_WAIT_MS in
# pi-extensions/lab-agent-ask/logic.ts. The gateway computes the due time
# itself.
TIMED_WAIT_S = 15 * 60

# Limits on the agent's question text (safety doc §4 "Notifier"); the same
# numbers are in pi-extensions/lab-agent-ask/logic.ts.
MAX_HEADER = 24
MAX_QUESTION = 1000
MAX_LABEL = 60
MAX_DESCRIPTION = 200
MIN_OPTIONS, MAX_OPTIONS = 2, 4
_LINK = re.compile(r"://|www\.", re.IGNORECASE)


def _text_problem(name: str, text: str, limit: int, *, newlines: bool = False) -> str | None:
    """Why *text* may not be sent, or None. Control and format characters
    (hidden or reordering text) are refused, newlines only where allowed;
    backticks, so the text stays inside its code block; and links."""
    if len(text) > limit:
        return f"{name} is longer than {limit} characters"
    for c in text:
        if c == "\n" and newlines:
            continue
        if unicodedata.category(c) in ("Cc", "Cf"):
            return f"{name} contains a control character"
    if "`" in text:
        return f"{name} contains a backtick"
    if _LINK.search(text):
        return f"{name} contains a link"
    return None


@dataclass(frozen=True)
class Option:
    label: str
    description: str | None = None


@dataclass(frozen=True)
class Question:
    """What ``ask_operator`` asked, as the notification carries it."""

    mode: str
    header: str
    question: str
    options: tuple[Option, ...]
    recommended: int | None = None   # 1-based; required for a timed question

    def problem(self) -> str | None:
        """Why this question may not be sent, or None."""
        if self.mode not in QUESTION_MODES:
            return f"mode must be one of {QUESTION_MODES}"
        if not self.question.strip():
            return "question is empty"
        if not MIN_OPTIONS <= len(self.options) <= MAX_OPTIONS:
            return f"give {MIN_OPTIONS} to {MAX_OPTIONS} options"
        checks = [("header", self.header, MAX_HEADER, False),
                  ("question", self.question, MAX_QUESTION, True)]
        for i, o in enumerate(self.options, 1):
            if not o.label.strip():
                return f"option {i} has no label"
            checks.append((f"option {i} label", o.label, MAX_LABEL, False))
            if o.description is not None:
                checks.append((f"option {i} description", o.description, MAX_DESCRIPTION, False))
        for name, text, limit, newlines in checks:
            if problem := _text_problem(name, text, limit, newlines=newlines):
                return problem
        if self.recommended is not None and not 1 <= self.recommended <= len(self.options):
            return f"recommended must be an option number, 1 to {len(self.options)}"
        if self.mode == "timed" and self.recommended is None:
            return "a timed question needs recommended"
        return None


# The title's tag when the gateway serves no named setup (single-setup layout).
DEFAULT_TAG = "lab-agent-gate"


# The card's side bar: amber for a blocking question, blue for a timed one,
# red for an alert.
COLORS = {"blocking": "#E8A317", "timed": "#2F81F7", "alert": "#D24B4E"}


@dataclass(frozen=True)
class Message:
    """One notification: a title line and a card under it, in Markdown.

    ``heading`` and ``text`` carry the agent's text, rendered as Markdown
    (user decision 2026-10-14, safety doc §4 "Notifier").
    """

    title: str          # the gateway's; also what a phone notification shows
    text: str
    color: str
    heading: str = ""

    def record(self) -> str:
        """The whole message as one text, for ``notify.jsonl``."""
        return "\n".join(p for p in (self.title, self.heading, self.text) if p)


# A tool call's id as pi gives it; anything else gets no link.
MAX_TOOL_CALL_ID = 128


def question_link(page_url: str | None, setup: str | None, campaign: str,
                  tool_call_id: str | None) -> str | None:
    """The question's card on the lab page,
    built from trusted values: the page's address and the setup's name
    from the configuration, the campaign as ``plain_name`` passed it, and the
    tool call's id percent-encoded whole. None when any is missing, or the id
    isn't printable ASCII of at most 128 characters."""
    if not (page_url and setup and tool_call_id):
        return None
    if len(tool_call_id) > MAX_TOOL_CALL_ID or not all(33 <= ord(c) < 127 for c in tool_call_id):
        return None
    return (f"{page_url}/setups/{quote(setup, safe='')}/campaigns/{quote(campaign, safe='')}"
            f"#q-{quote(tool_call_id, safe='')}")


def question_message(campaign: str, q: Question, due_ts: float | None,
                     tag: str = DEFAULT_TAG, link: str | None = None) -> Message:
    """The card for a question: the agent's header as its title, then the
    gateway's line on waiting, the question, and the options as a list.

    ``due_ts`` is when a timed question proceeds with the recommendation.
    ``tag`` is the setup's name, so the operator sees which setup asks.
    Call only with a question whose ``problem()`` is None, and a campaign that
    passed ``plain_name`` (no backticks, so it stays in its inline code).
    """
    if q.mode == "timed" and due_ts is not None:
        due = datetime.fromtimestamp(due_ts, tz=timezone.utc).strftime("%H:%M UTC")
        wait = (f":alarm_clock: Without an answer in pi by **{due}** "
                f"the agent takes option **{q.recommended}**.")
    else:
        wait = ":hourglass_flowing_sand: The agent waits in pi until you answer."
    text = [wait, "", q.question, ""]
    for i, o in enumerate(q.options, 1):
        mark = " _(recommended)_" if i == q.recommended else ""
        text.append(f"{i}. **{o.label}**{mark}" + (f" — {o.description}" if o.description else ""))
    if link:
        text += ["", f"[Answer in the web interface]({link})"]
    return Message(title=f"[{tag}] question ({q.mode}) · campaign `{campaign[:MAX_TITLE]}`",
                   text="\n".join(text), color=COLORS[q.mode], heading=q.header)


def alert_message(kind: str, reason: str, tag: str = DEFAULT_TAG) -> Message:
    return Message(title=f"[{tag}] alert", text=f"{kind}: {reason[:MAX_REASON]}",
                   color=COLORS["alert"])


class RateLimiter:
    """Token bucket: *rate* tokens per hour, burst = rate."""

    def __init__(self, rate_per_hour: int, clock=time.monotonic):
        self.rate = max(1, int(rate_per_hour))
        self.tokens = float(self.rate)
        self.clock = clock
        self.last = clock()

    def allow(self) -> bool:
        now = self.clock()
        self.tokens = min(self.rate, self.tokens + (now - self.last) * self.rate / 3600.0)
        self.last = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False


class Backend(Protocol):
    name: str

    def post(self, msg: Message) -> bool: ...


class NullBackend:
    """Records only. The default when no notifier is configured."""

    name = "null"

    def __init__(self):
        self.sent: list[Message] = []

    def post(self, msg: Message) -> bool:
        self.sent.append(msg)
        return True


class MattermostBackend:
    """A Mattermost bot account's direct message to one user (REST API v4).

    Verified against the API's OpenAPI source (api/v4/source): the first send
    looks up the bot (``GET /users/me``) and the user
    (``GET /users/username/{username}``) and opens their direct channel
    (``POST /channels/direct``, the two ids); every send is one
    ``POST /posts {channel_id, message, props}``: the title as the post's
    text, so notifications show it, and the rest as one message attachment
    (``props.attachments``; fields as in the server's ``MessageAttachment``,
    a colour is ``#`` and six hex digits). Any non-2xx raises, which the
    Notifier logs as failed. ``transport`` is for tests.
    """

    name = "mattermost"

    def __init__(self, url: str, username: str, token: str, *, timeout_s: float = 10.0,
                 transport: httpx.BaseTransport | None = None):
        self.url, self.username = url.rstrip("/"), username
        self._token = token
        self.timeout_s, self.transport = timeout_s, transport
        self.channel_id: str | None = None

    def _get_id(self, client: httpx.Client, method: str, path: str, **kw) -> str:
        r = client.request(method, path, **kw)
        r.raise_for_status()
        return r.json()["id"]

    def post(self, msg: Message) -> bool:
        card = {"fallback": msg.title, "color": msg.color, "title": msg.heading,
                "text": msg.text}
        with httpx.Client(base_url=f"{self.url}/api/v4", timeout=self.timeout_s,
                          headers={"Authorization": f"Bearer {self._token}"},
                          transport=self.transport) as c:
            if self.channel_id is None:
                bot = self._get_id(c, "GET", "/users/me")
                user = self._get_id(c, "GET", f"/users/username/{self.username}")
                self.channel_id = self._get_id(c, "POST", "/channels/direct", json=[bot, user])
            r = c.post("/posts", json={"channel_id": self.channel_id,
                                       "message": f"**{msg.title}**",
                                       "props": {"attachments": [card]}})
            r.raise_for_status()
        return True


class Notifier:
    def __init__(self, backend: Backend, log_path: Path, *,
                 question_rate_per_hour: int = 10, alert_rate_per_hour: int = 30,
                 tag: str = DEFAULT_TAG, clock=time.monotonic,
                 page_url: str | None = None, setup: str | None = None):
        self.backend = backend
        self.log_path = log_path
        self.tag = tag
        self.page_url, self.setup = page_url, setup    # for a question's link
        self.limits = {"question": RateLimiter(question_rate_per_hour, clock),
                       "alert": RateLimiter(alert_rate_per_hour, clock)}

    def _send(self, kind: str, msg: Message, ref: dict) -> str | None:
        """Send one message; None if it was sent, else why not (never raises)."""
        ref = {**ref, "message": msg.record()}   # the record of what left the lab
        if not self.limits[kind].allow():
            append_jsonl(self.log_path, {"ts": now_iso(), "kind": kind, "outcome": "dropped",
                                         "reason": "rate_limit", "backend": self.backend.name,
                                         **ref})
            return f"rate limit: at most {self.limits[kind].rate} {kind}s per hour"
        try:
            ok = self.backend.post(msg)
            err = None if ok else "the backend reported a failure"
        except Exception as e:  # network errors must never propagate into a tool call
            err = f"{type(e).__name__}: {e}"[:200]
        append_jsonl(self.log_path, {"ts": now_iso(), "kind": kind,
                                     "outcome": "failed" if err else "sent",
                                     "error": err, "backend": self.backend.name, **ref})
        return err

    def question(self, campaign: str, q: Question, due_ts: float | None = None,
                 tool_call_id: str | None = None) -> str | None:
        """None if the question was sent, else why not (the agent is told).
        With the tool call's id, the message ends with a link to its card."""
        link = question_link(self.page_url, self.setup, campaign, tool_call_id)
        msg = question_message(campaign, q, due_ts, self.tag, link)
        return self._send("question", msg, {"campaign": campaign, "mode": q.mode})

    def alert(self, kind: str, reason: str, campaign: str | None = None) -> bool:
        msg = alert_message(kind, reason, self.tag)
        return self._send("alert", msg, {"alert": kind, "campaign": campaign}) is None


def build_notifier_backend(cfg):
    """Pick the notifier from config; refuse a half-configured one loudly."""
    if cfg.notifier == "null":
        return NullBackend()
    if cfg.notifier == "mattermost":
        token = cfg.read_secret("mattermost_bot_token")
        if not (cfg.mattermost_url and cfg.mattermost_user and token):
            raise ValueError("mattermost notifier needs its URL (lab.yaml's notifier.url), "
                             "the recipient (the manifest's operator) and the secret "
                             "mattermost_bot_token (gc-agent secret set mattermost_bot_token)")
        return MattermostBackend(cfg.mattermost_url, cfg.mattermost_user, token)
    raise ValueError(f"unknown notifier {cfg.notifier!r}")


def build_notifier(cfg) -> Notifier:
    """The notifier the configuration asks for, with its rate limits; its
    messages are tagged with the setup's name (one gateway per setup, so the
    limits are per setup too)."""
    return Notifier(build_notifier_backend(cfg), cfg.notify_file,
                    question_rate_per_hour=cfg.question_rate_per_hour,
                    alert_rate_per_hour=cfg.alert_rate_per_hour,
                    tag=cfg.setup.name if cfg.setup else DEFAULT_TAG,
                    page_url=cfg.page_url, setup=cfg.setup.name if cfg.setup else None)
