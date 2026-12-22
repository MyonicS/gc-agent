"""The clients' group, the active campaign, switch_campaign
and the answer in dialog_closed,
with the fake pi."""

import asyncio
import json
import os
import re
import stat
from pathlib import Path

import pytest

from pi_bridge.active import read_active
from pi_bridge.server import Bridge, BridgeError

REPO = Path(__file__).resolve().parents[3]


async def until(predicate, timeout=10.0):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.02)
    await asyncio.wait_for(poll(), timeout)


async def ask(client):
    await client.request({"type": "prompt", "message": "ask"})
    return await client.wait_for(lambda e: e["type"] == "extension_ui_request")


# --- 1. the clients' group ---------------------------------------------------------------

async def test_with_a_client_gid_the_folder_and_socket_are_the_groups(bridge):
    gid = os.getgid()     # a group this user may give its own files
    async with bridge(client_gid=gid) as b:
        folder, sock = os.stat(b.socket.parent), os.stat(b.socket)
        assert stat.S_IMODE(folder.st_mode) == 0o750 and folder.st_gid == gid
        assert stat.S_IMODE(sock.st_mode) == 0o660 and sock.st_gid == gid


async def test_without_a_client_gid_the_folder_is_the_bridges_alone(bridge):
    async with bridge() as b:
        assert stat.S_IMODE(os.stat(b.socket.parent).st_mode) == 0o700
        assert stat.S_IMODE(os.stat(b.socket).st_mode) == 0o600


async def test_a_group_the_bridge_cannot_give_is_refused(root):
    if os.geteuid() == 0:
        pytest.skip("root gives any group")
    other = next(g for g in range(60000, 61000) if g not in os.getgroups())

    async def start(campaign):
        raise AssertionError("pi must not start")

    async def kill_agent():
        raise AssertionError("nothing may be killed")

    (root / "sock").mkdir(mode=0o700)
    b = Bridge(start=start, socket_path=root / "sock" / "bridge.sock", active_file=root / "none.json",
               sessions_dir=lambda c: root, kill_agent=kill_agent, client_gid=other)
    with pytest.raises(BridgeError, match="group"):
        await b.serve()


@pytest.mark.parametrize("value, gid", [(None, None), ("", None), ("1100", 1100)])
def test_the_client_gid_from_the_environment(value, gid):
    from pi_bridge.cli import client_gid
    env = {} if value is None else {"PI_BRIDGE_CLIENT_GID": value}
    assert client_gid(env) == gid


@pytest.mark.parametrize("value", ["abc", "0", "-5", "1100x"])
def test_a_client_gid_that_is_not_a_group_number_is_refused(value):
    from pi_bridge.cli import client_gid
    with pytest.raises(ValueError):
        client_gid({"PI_BRIDGE_CLIENT_GID": value})


# --- 2. no active campaign -----------------------------------------------------------------

def test_reading_the_active_campaign(root):
    path = root / "active" / "campaign.json"
    assert read_active(path)[0] is None and "no" in read_active(path)[1]
    path.parent.mkdir()
    path.write_text(json.dumps({"campaign": "2026-11-16-hexane", "since": "2026-11-16T14:03:00+00:00",
                                "by": "Anna"}))
    assert read_active(path) == ("2026-11-16-hexane", "")
    for bad in ["not json", "[]", '{"since": "x"}', '{"campaign": 5}', '{"campaign": "../x"}',
                '{"campaign": ""}', '{"campaign": ".hidden"}']:
        path.write_text(bad)
        campaign, why = read_active(path)
        assert campaign is None and why, bad
    path.unlink()
    path.mkdir()
    assert read_active(path)[0] is None
    path.rmdir()
    (root / "real.json").write_text(json.dumps({"campaign": "c1"}))
    path.symlink_to(root / "real.json")
    assert read_active(path)[0] is None    # a link is not the page's file


@pytest.mark.parametrize("content", [None, "not json", '{"campaign": "a/b"}'])
async def test_no_campaign_starts_no_pi_and_refuses_commands(bridge, content):
    b = bridge(campaign=None)
    if content is not None:
        b.active.parent.mkdir(exist_ok=True)
        b.active.write_text(content)
    async with b:
        c = await b.client()
        assert c.hello["bridge"]["state"] == "no_campaign"
        assert c.hello["bridge"]["campaign"] is None
        assert b.starts() == []
        assert (await c.request({"type": "ping"}))["state"] == "no_campaign"
        assert (await c.request({"type": "sessions"}))["sessions"] == []
        state = await c.request({"type": "get_state"})
        assert state["type"] == "response" and state["success"] is False
        for kind in ["prompt", "steer", "abort", "new_session", "compact", "set_model"]:
            reply = await c.request({"type": kind, "message": "hi"})
            assert reply["type"] == "refused" and reply["reason"] == "no active campaign", kind
        assert b.starts() == []


async def test_the_campaign_from_the_active_file_is_pis(bridge):
    b = bridge(campaign="2026-11-16-hexane")
    async with b:
        c = await b.client()
        assert c.hello["bridge"]["campaign"] == "2026-11-16-hexane"
        assert b.campaigns() == ["2026-11-16-hexane"]
        assert str(b.root / "sessions" / "2026-11-16-hexane") in b.starts()[0]


# --- 3. switch_campaign --------------------------------------------------------------------

async def test_switching_during_a_run_is_refused_and_pi_is_untouched(bridge):
    async with bridge() as b:
        c = await b.client()
        await c.request({"type": "prompt", "message": "busy"})
        await c.wait_for(lambda e: e["type"] == "agent_start")
        b.set_active("c2")
        reply = await c.request({"type": "switch_campaign"})
        assert reply["type"] == "refused" and "quiet" in reply["reason"]
        assert len(b.starts()) == 1 and b.kills == 0
        # agent_end alone is not the end of the run: pi may retry or go on
        await c.send({"type": "prompt", "message": "settle"})
        await c.wait_for(lambda e: e["type"] == "agent_settled")
        assert (await c.request({"type": "switch_campaign"}))["success"]


async def test_switching_with_a_question_open_is_refused(bridge):
    async with bridge() as b:
        c = await b.client()
        await ask(c)
        b.set_active("c2")
        reply = await c.request({"type": "switch_campaign"})
        assert reply["type"] == "refused" and "question" in reply["reason"]
        assert len(b.starts()) == 1 and b.kills == 0
        assert len(b.bridge.hello()["dialogs"]) == 1


async def test_switching_when_quiet_stops_pi_kills_the_agents_processes_and_starts_pi_again(bridge):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        old_pi = b.bridge.pi.proc.pid
        b.set_active("c2")
        reply = await one.request({"type": "switch_campaign"})
        assert reply == {"type": "response", "id": reply["id"], "command": "switch_campaign",
                         "success": True, "data": {"campaign": "c2"}}
        assert b.kills == 1
        for c in (one, two):
            changed = await c.wait_for(lambda e: e["type"] == "campaign_changed")
            assert changed["campaign"] == "c2"
            session = await c.wait_for(lambda e: e["type"] == "session_changed")
            assert session["session"]["sessionFile"]
        assert b.campaigns() == ["c1", "c2"]
        assert str(b.root / "sessions" / "c2") in b.starts()[1]
        assert b.bridge.pi.proc.pid != old_pi
        late = await b.client()
        assert late.hello["bridge"]["campaign"] == "c2"
        # the sessions and switch_session follow the new campaign
        (b.root / "sessions" / "c2").mkdir(exist_ok=True)
        (b.root / "sessions" / "c2" / "x.jsonl").write_text("")
        listed = await one.request({"type": "sessions"})
        assert [s["path"] for s in listed["sessions"]] == [str(b.root / "sessions" / "c2" / "x.jsonl")]
        (b.sessions / "old.jsonl").write_text("")
        refused = await one.request({"type": "switch_session", "sessionPath": str(b.sessions / "old.jsonl")})
        assert refused["type"] == "refused"


async def test_a_switch_kills_a_pi_that_does_not_stop(bridge):
    async with bridge(stop_wait=0.3) as b:
        c = await b.client()
        await c.request({"type": "prompt", "message": "linger"})
        b.set_active("c2")
        assert (await c.request({"type": "switch_campaign"}))["success"]
        await c.wait_for(lambda e: e["type"] == "bridge_state" and e["state"] == "running")
        assert b.campaigns() == ["c1", "c2"] and b.kills == 1


async def test_switching_from_no_campaign_starts_pi(bridge):
    async with bridge(campaign=None) as b:
        c = await b.client()
        b.set_active("c2")
        assert (await c.request({"type": "switch_campaign"}))["success"]
        assert (await c.wait_for(lambda e: e["type"] == "campaign_changed"))["campaign"] == "c2"
        assert (await c.wait_for(lambda e: e["type"] == "bridge_state"
                                 and e["state"] == "running"))
        assert b.campaigns() == ["c2"]
        assert (await c.request({"type": "get_state"}))["success"]


async def test_switching_to_no_valid_campaign_is_refused(bridge):
    async with bridge() as b:
        c = await b.client()
        b.active.write_text('{"campaign": "../etc"}')
        reply = await c.request({"type": "switch_campaign"})
        assert reply["type"] == "refused" and reply["reason"]
        assert len(b.starts()) == 1 and b.kills == 0


# --- 4. the same campaign --------------------------------------------------------------------

async def test_switching_to_the_same_campaign_is_ok_and_restarts_nothing(bridge):
    async with bridge() as b:
        c = await b.client()
        reply = await c.request({"type": "switch_campaign"})
        assert reply["success"] and reply["data"] == {"campaign": "c1"}
        await c.request({"type": "get_state"})
        assert len(b.starts()) == 1 and b.kills == 0
        assert not [e for e in c.pending_events() if e["type"] == "campaign_changed"]


async def test_a_crash_restart_keeps_the_campaign_and_kills_nothing(bridge):
    async with bridge() as b:
        c = await b.client()
        b.set_active("c2")      # written, but nobody asked for the switch
        await c.send({"type": "prompt", "message": "die"})
        await c.wait_for(lambda e: e["type"] == "bridge_state" and e["state"] == "running")
        assert b.campaigns() == ["c1", "c1"] and b.kills == 0


# --- 5. the answer in dialog_closed ----------------------------------------------------------

@pytest.mark.parametrize("fields, answer", [
    ({"value": '{"chose": 2, "by": "Anna"}'}, {"chose": 2, "by": "Anna"}),
    ({"value": '{"wrote": "use 40 C", "by": "Anna"}'}, {"wrote": "use 40 C", "by": "Anna"}),
    ({"value": '{"dismissed": true, "by": "Anna"}'}, {"dismissed": True, "by": "Anna"}),
    ({"value": "B"}, {"label": "B"}),
    ({"cancelled": True}, {"dismissed": True}),
])
async def test_every_client_gets_the_answer_with_who_gave_it(bridge, fields, answer):
    async with bridge() as b:
        one, two = await b.client(), await b.client()
        request = await ask(one)
        closed = await two.answer(request["id"], **fields)
        assert closed["reason"] == "answered" and closed["answer"] == answer
        seen = await one.wait_for(lambda e: e["type"] == "dialog_closed")
        assert seen["answer"] == answer


async def test_a_hold_carries_no_answer(bridge):
    async with bridge() as b:
        c = await b.client()
        request = await ask(c)
        closed = await c.answer(request["id"], value='{"hold": true, "by": "Anna"}')
        assert closed["reason"] == "answered" and "answer" not in closed


async def test_a_dialog_closed_any_other_way_carries_no_answer(bridge):
    async with bridge() as b:
        c = await b.client()
        await ask(c)
        await c.request({"type": "prompt", "message": "end"})
        closed = await c.wait_for(lambda e: e["type"] == "dialog_closed")
        assert closed["reason"] == "tool_ended" and "answer" not in closed


# --- 6. the image's group has no member ------------------------------------------------------

def test_the_clients_group_is_made_empty_and_agent_never_joins_it():
    dockerfile = (REPO / "deployment" / "Dockerfile").read_text()
    lines = [" ".join(line.split()) for line in dockerfile.replace("\\\n", " ").splitlines()
             if not line.lstrip().startswith("#")]
    assert any(re.search(r"groupadd (--gid|-g) 1100 bridge-clients", line) for line in lines)
    for line in lines:
        # no user is put in a group by hand: not by useradd -G, usermod, gpasswd or adduser
        if re.search(r"\b(useradd|usermod|gpasswd|adduser)\b", line):
            assert not re.search(r"\s(-G|--groups|-a|--append)\b|bridge-clients|1100", line), line
