"""pi-bridge with a fake pi (named so, as test file names are unique across the suites)."""

import asyncio
import json
import os
import re
import signal
import stat

import pytest

from pi_bridge.server import ALLOWED, Bridge, BridgeError

ANSWER = '{"chose": 1, "by": "Anna"}'


async def until(predicate, timeout=10.0):
    """Wait until predicate() is true (for what can only be seen in pi's log)."""
    async def poll():
        while not predicate():
            await asyncio.sleep(0.02)
    await asyncio.wait_for(poll(), timeout)


async def ask(client):
    """A question from the fake pi, as a client sees it: the dialog request."""
    await client.request({"type": "prompt", "message": "ask"})
    return await client.wait_for(lambda e: e["type"] == "extension_ui_request")


# --- 1. the allowlist ------------------------------------------------------------------

async def test_pi_gets_the_allowed_commands_and_nothing_else(bridge):
    async with bridge() as b:
        c = await b.client()
        for name in sorted(ALLOWED - {"prompt", "new_session", "switch_session"}):
            reply = await c.request({"type": name})
            assert reply["type"] == "response" and reply["success"], reply
        for name in ["bash", "abort_bash", "export_html", "fork", "clone", "get_commands",
                     "get_tree", "set_auto_retry", "no_such_command"]:
            reply = await c.request({"type": name, "command": "touch /tmp/x"})
            assert reply == {"type": "refused", "id": reply["id"], "command": name,
                             "reason": reply["reason"]}
            assert name in reply["reason"]
        for bad in [b"not json", b"[1, 2]", b'{"no": "type"}']:
            await c.send_raw(bad)
            assert (await c.wait_for(lambda e: e["type"] == "refused"))["command"] is None
        await c.request({"type": "ping"})   # everything before it has been handled
        reached = {r["type"] for r in b.got()}
        assert reached == ALLOWED - {"prompt", "new_session", "switch_session"}


async def test_the_allowlist_is_the_plans(bridge):
    assert ALLOWED == {
        "prompt", "steer", "follow_up", "abort", "new_session", "switch_session", "get_state",
        "get_entries", "get_messages", "get_session_stats", "get_available_models", "set_model",
        "set_thinking_level", "compact", "set_session_name", "clear_queue"}


# --- 2. two clients --------------------------------------------------------------------

async def test_each_client_gets_its_own_replies_and_every_event(bridge):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        r1, r2 = await asyncio.gather(one.request({"type": "get_messages", "id": "same"}),
                                      two.request({"type": "get_messages", "id": "same"}))
        assert r1["id"] == r2["id"] == "same"
        await one.request({"type": "prompt", "message": "stream"})
        for c in (one, two):
            e = await c.wait_for(lambda e: e["type"] == "message_update")
            assert e["assistantMessageEvent"]["delta"] == "Hel"
        # neither saw the other's reply
        assert not [e for c in (one, two) for e in c.pending_events() if e["type"] == "response"]


async def test_a_stalled_client_is_dropped_and_pi_keeps_running(bridge):
    async with bridge(queue_limit=2000) as b:   # above one read from pi (~380 records), below the flood
        stalled = await b.client()
        stalled.pause()                      # reads nothing more
        live = await b.client()
        await live.request({"type": "prompt", "message": "flood"})
        await until(lambda: len(b.bridge.clients) == 1)
        assert (await live.request({"type": "get_state"}))["success"]
        assert b.bridge.state == "running"


async def test_an_odd_record_from_pi_is_dropped_and_pi_still_watched(bridge, capsys):
    async with bridge() as b:
        c = await b.client()
        await c.request({"type": "prompt", "message": "odd"})
        assert (await c.request({"type": "get_state"}))["success"]
        assert "could not be used, dropped" in capsys.readouterr().err
        await ask(c)                         # a question still opens
        await c.send({"type": "prompt", "message": "die"})
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "restarting"


# --- 3. open questions -----------------------------------------------------------------

async def test_a_late_client_gets_the_open_question_and_the_turn_first(bridge):
    async with bridge() as b:
        early = await b.client()
        await early.request({"type": "prompt", "message": "stream"})
        request = await ask(early)
        late = await b.client()
        [dialog] = late.hello["dialogs"]
        assert dialog["request"] == request
        assert dialog["tool"]["type"] == "tool_execution_start"
        assert dialog["tool"]["toolCallId"] == json.loads(request["title"])["ask_operator"]
        deltas = [e["assistantMessageEvent"]["delta"] for e in late.hello["turn"]
                  if e["type"] == "message_update"]
        assert deltas == ["Hel", "lo"]
        assert late.pending_events() == []   # nothing live came before the snapshot


async def test_a_late_client_gets_the_messages_pi_has_not_read_yet(bridge):
    # the steers waiting for the agent's tool calls to end: the page shows them greyed
    async with bridge() as b:
        early = await b.client()
        assert (await b.client()).hello["queue"] == {"steering": [], "followUp": []}
        await early.request({"type": "prompt", "message": "queue"})
        await early.wait_for(lambda e: e["type"] == "queue_update")
        late = await b.client()
        assert late.hello["queue"] == {"steering": ["look at m07 again"], "followUp": []}
        assert all(e["type"] != "queue_update" for e in late.hello["turn"])
        await early.request({"type": "prompt", "message": "unqueue"})
        await early.wait_for(lambda e: e["type"] == "queue_update")
        assert (await b.client()).hello["queue"] == {"steering": [], "followUp": []}


async def test_the_turn_keeps_only_each_tool_calls_latest_update(bridge):
    # each update is the tool's whole progress: kept, analyze's filled the agent's memory
    async with bridge() as b:
        early = await b.client()
        await early.request({"type": "prompt", "message": "updates"})
        live = []

        def last(e):
            if e["type"] == "tool_execution_update":
                live.append(e["partialResult"]["content"][0]["text"])
            return live[-1:] == ["u2 50/50"]
        await early.wait_for(last)
        late = await b.client()
        kept = [(e["type"], e["toolCallId"], e.get("partialResult", {}).get("content", [{}])[0].get("text"))
                for e in late.hello["turn"]]
        assert kept == [("tool_execution_start", "u1", None), ("tool_execution_start", "u2", None),
                        ("tool_execution_update", "u1", "u1 50/50"), ("tool_execution_update", "u2", "u2 50/50")]
        assert len(live) == 100      # every client still gets every update live


async def test_the_first_answer_wins_and_every_client_sees_it_close(bridge):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        request = await ask(one)
        closed = await two.answer(request["id"], value=ANSWER)
        assert closed == {"type": "dialog_closed", "id": request["id"], "reason": "answered",
                          "toolCallId": "t1", "answer": {"chose": 1, "by": "Anna"}}
        again = await one.answer(request["id"], value='{"chose": 2, "by": "Ben"}')
        assert again["type"] == "refused" and "already answered" in again["reason"]
        assert (await one.wait_for(lambda e: e["type"] == "dialog_closed"))["reason"] == "answered"
        # get_state goes to pi, which takes its input in order: once it is
        # answered, every record before it is in pi's log (ping is the bridge's own)
        await one.request({"type": "get_state"})
        answers = [r for r in b.got() if r["type"] == "extension_ui_response"]
        assert answers == [{"type": "extension_ui_response", "id": request["id"], "value": ANSWER}]
        assert b.bridge.hello()["dialogs"] == []


async def test_the_tool_call_ending_closes_the_question_for_everyone(bridge):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        request = await ask(one)
        await one.request({"type": "prompt", "message": "end"})
        for c in (one, two):
            e = await c.wait_for(lambda e: e["type"] == "dialog_closed")
            assert e == {"type": "dialog_closed", "id": request["id"], "reason": "tool_ended",
                         "toolCallId": "t1"}
        late = await b.client()
        assert late.hello["dialogs"] == [] and late.hello["tools"] == []


# --- 4. switching chats with a question open -------------------------------------------

async def test_switching_with_a_question_open(bridge):
    async with bridge() as b:
        other = b.sessions / "other.jsonl"
        other.write_text("")
        one, two = await b.client(), await b.client()
        request = await ask(one)
        switch = {"type": "switch_session", "sessionPath": str(other)}
        refused = await one.request(switch)
        assert refused["type"] == "refused" and "question is open" in refused["reason"]
        assert not [r for r in b.got() if r["type"] == "switch_session"]

        reply = await one.request({**switch, "end_open_questions": True})
        assert reply["success"]
        for c in (one, two):
            assert (await c.wait_for(lambda e: e["type"] == "dialog_closed"))["reason"] == "cancelled"
            changed = await c.wait_for(lambda e: e["type"] == "session_changed")
            assert changed["session"]["sessionFile"] == str(other)
        got = [r for r in b.got() if r["type"] in ("extension_ui_response", "switch_session")]
        assert got == [{"type": "extension_ui_response", "id": request["id"], "cancelled": True},
                       {"type": "switch_session", "id": got[1]["id"], "sessionPath": str(other)}]


async def test_switching_only_to_the_campaigns_own_sessions(bridge, root):
    async with bridge() as b:
        c = await b.client()
        outside = root / "outside.jsonl"
        outside.write_text("")
        (b.sessions / "link.jsonl").symlink_to(outside)
        for path in [str(outside), str(b.sessions / "missing.jsonl"), str(b.sessions / "link.jsonl"),
                     str(b.sessions / ".." / "outside.jsonl"), str(b.sessions), 5]:
            reply = await c.request({"type": "switch_session", "sessionPath": path})
            assert reply["type"] == "refused", path
        assert not [r for r in b.got() if r["type"] == "switch_session"]


async def test_new_session_is_seen_by_every_client(bridge):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        assert (await one.request({"type": "new_session"}))["success"]
        for c in (one, two):
            changed = await c.wait_for(lambda e: e["type"] == "session_changed")
            assert changed["session"]["sessionFile"] == "/sessions/new.jsonl"


async def test_sessions_lists_the_campaigns_chats_newest_first(bridge):
    async with bridge() as b:
        old, new = b.sessions / "a.jsonl", b.sessions / "b.jsonl"
        old.write_text(json.dumps({"type": "session"}) + "\n" + json.dumps(
            {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "first"}]}}) + "\n")
        new.write_text("")
        os.utime(old, (1_000_000, 1_000_000))
        (b.sessions / "notes.txt").write_text("")
        reply = await (await b.client()).request({"type": "sessions"})
        assert [s["path"] for s in reply["sessions"]] == [str(new), str(old)]
        assert reply["sessions"][1]["first_message"] == "first"


# --- 5. pi exits -----------------------------------------------------------------------

async def test_pi_exits_and_is_started_again(bridge):
    async with bridge() as b:
        c = await b.client()
        waiting = asyncio.create_task(c.request({"type": "prompt", "message": "slow"}))
        await until(lambda: any(r.get("message") == "slow" for r in b.got()))
        await c.send({"type": "prompt", "message": "die"})
        reply = await waiting
        assert reply["success"] is False and "boom: the fake pi dies" in reply["error"]
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "restarting"
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "running"
        assert len(b.starts()) == 2 and b.starts()[0] == b.starts()[1]
        assert "-c" in b.starts()[1]
        assert (await c.request({"type": "get_state"}))["success"]


async def test_the_log_says_the_start_each_pi_start_and_how_pi_ended(bridge, capfd):
    async with bridge(setup="sim-gc") as b:
        (b.sessions / "2026-11-16_a.jsonl").write_text("{}\n")
        c = await b.client()
        os.kill(b.bridge.pi.proc.pid, signal.SIGKILL)         # a crash
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "restarting"
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"))["state"] == "running"
    err = capfd.readouterr().err
    assert re.search(r"pi-bridge: started: setup sim-gc, socket \S+bridge.sock, .*active campaign c1", err), err
    assert "pi-bridge: starting pi: campaign c1, chat a new one" in err
    assert "pi-bridge: starting pi: campaign c1, chat 2026-11-16_a.jsonl (its latest)" in err
    assert "pi-bridge: pi was killed by SIGKILL" in err


async def test_a_question_open_when_pi_exits_is_closed(bridge):
    async with bridge() as b:
        c = await b.client()
        request = await ask(c)
        await c.send({"type": "prompt", "message": "die"})
        closed = await c.wait_for(lambda e: e["type"] == "dialog_closed")
        assert closed["id"] == request["id"] and closed["reason"] == "pi_exited"


# --- 5b. pi's process group killed -------------------------------------------------------

def gone(pid):
    """The process runs no more (a zombie counts as gone)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


async def lingering_pi_with_a_child(b):
    """The fake pi with a `sleep` in its group, set to ignore its input closing; their pids."""
    c = await b.client()
    await c.request({"type": "prompt", "message": "child"})
    await c.request({"type": "prompt", "message": "linger"})
    await until(lambda: b.children())
    return b.bridge.pi.proc.pid, b.children()[0]


async def test_what_pi_left_in_its_group_is_killed_when_it_exits(bridge):
    async with bridge() as b:
        c = await b.client()
        await c.request({"type": "prompt", "message": "child"})
        await until(lambda: b.children())
        await c.send({"type": "prompt", "message": "die"})
        await until(lambda: gone(b.children()[0]))


# signal_as ["env"]: the kill as pi's user, which here is the same user
@pytest.mark.parametrize("signal_as", [[], ["env"]], ids=["directly", "as_pis_user"])
async def test_a_pi_that_does_not_stop_is_killed_with_its_group(bridge, signal_as):
    b = bridge(stop_wait=0.3, signal_as=signal_as)
    async with b:
        pi, child = await lingering_pi_with_a_child(b)
    # stopped on leaving: pi's input closed, it lingers, its group is killed
    await until(lambda: gone(pi) and gone(child))


async def test_root_without_cap_kill_kills_pis_group_as_pis_user(bridge, monkeypatch):
    # root in the agent's container can't signal pi (no CAP_KILL): with
    # signal_as, the bridge never tries itself
    def refused(*_):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "killpg", refused)
    b = bridge(stop_wait=0.3, signal_as=["env"])
    async with b:
        pi, child = await lingering_pi_with_a_child(b)
    await until(lambda: gone(pi) and gone(child))


@pytest.mark.parametrize("signal_as", [[], ["false"]], ids=["directly", "as_pis_user"])
async def test_a_kill_that_fails_is_logged(bridge, monkeypatch, capfd, signal_as):
    killpg = os.killpg
    if not signal_as:
        def refused(*_):
            raise PermissionError(1, "Operation not permitted")
        monkeypatch.setattr(os, "killpg", refused)
    b = bridge(stop_wait=0.3, signal_as=signal_as)
    try:
        async with b:
            pi, _ = await lingering_pi_with_a_child(b)
        assert "could not kill pi's process group" in capfd.readouterr().err
        assert not gone(pi)
    finally:
        killpg(pi, 9)


# --- 6. framing ------------------------------------------------------------------------

async def test_a_line_separator_inside_a_string_stays_one_record(bridge):
    async with bridge() as b:
        c = await b.client()
        reply = await c.request({"type": "get_messages", "note": "a b c"})
        assert reply["data"]["echo"]["note"] == "a b c"


# --- 7. who answered -------------------------------------------------------------------

@pytest.mark.parametrize("by", ["", "x" * 41, "Anna\u001b]0;title\u0007", "a/b", 7])
async def test_an_answer_whose_by_is_not_a_short_name_is_refused(bridge, by):
    async with bridge() as b:
        c = await b.client()
        request = await ask(c)
        reply = await c.answer(request["id"], value=json.dumps({"chose": 1, "by": by}))
        assert reply["type"] == "refused" and "short name" in reply["reason"]
        assert not [r for r in b.got() if r["type"] == "extension_ui_response"]
        assert len(b.bridge.hello()["dialogs"]) == 1


async def test_an_answer_must_be_one_value_a_confirmation_or_a_cancel(bridge):
    async with bridge() as b:
        c = await b.client()
        request = await ask(c)
        for bad in [{}, {"value": 5}, {"value": "A", "cancelled": True}, {"cancelled": False},
                    {"value": "A", "extra": 1}]:
            reply = await c.answer(request["id"], **bad)
            assert reply["type"] == "refused", bad
        assert (await c.answer(request["id"], cancelled=True))["reason"] == "answered"


# --- the socket's folder ---------------------------------------------------------------

async def test_the_socket_folder_is_made_ours_only(bridge):
    b = bridge()
    os.chmod(b.socket.parent, 0o755)
    async with b:
        assert stat.S_IMODE(os.stat(b.socket.parent).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(b.socket).st_mode) == 0o600


async def test_the_bridge_refuses_a_socket_folder_that_is_a_link(root):
    (root / "real").mkdir()
    (root / "link").symlink_to(root / "real")

    async def start(campaign):
        raise AssertionError("pi must not start")

    async def kill_agent():
        raise AssertionError("nothing may be killed")

    b = Bridge(start=start, socket_path=root / "link" / "bridge.sock", active_file=root / "none.json",
               sessions_dir=lambda campaign: root, kill_agent=kill_agent)
    with pytest.raises(BridgeError, match="not a folder"):
        await b.serve()
