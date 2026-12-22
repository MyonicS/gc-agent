"""gc-agent-web's backend with fake bridges."""

import asyncio
import hashlib
import io
import json
import os
import tempfile
import time
import zipfile
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect

from lab_agent_gate import campaigns
from lab_agent_gate.journal import Journal
from lab_agent_gate._files import read_jsonl

from gc_agent_web.hub import Hub
from gc_agent_web.watch import Watcher
from page_fakes import PAGE, USER, Page, wait


def ws_until(ws, predicate, limit=200):
    """The WebSocket's messages until one matches; that one."""
    for _ in range(limit):
        message = ws.receive_json()
        if predicate(message):
            return message
    raise AssertionError("no such message")


def connected(page, name="sim-gc"):
    wait(lambda: page.lab.links[name].connected)


def start_campaign(page, slug="2026-11-16-hexane", name="sim-gc"):
    """A campaign with a record, active, the bridge on it."""
    setup = page.setup(name)
    record = campaigns.create(setup.state_dir, slug.split("-", 3)[-1], USER)
    campaigns.set_active(setup.state_dir, record["slug"], USER)
    page.bridge(name).campaign = record["slug"]
    return record["slug"]


# --- 1. who is asking, from where ---------------------------------------------------------

def test_without_remote_user_401(page):
    with page.client(user=None) as c:
        assert c.get("/api/me").status_code == 401
        assert c.post("/api/setups/sim-gc/pause").status_code == 401


def test_the_fixed_user_is_admin(page):
    with page.client() as c:
        assert c.get("/api/me").json() == {"name": USER, "role": "admin"}


@pytest.mark.parametrize("host", ["evil.example", "localhost:8421", "127.0.0.1:8420"])
def test_a_wrong_host_403(page, host):
    with page.client(host=host) as c:
        assert c.get("/api/me").status_code == 403


def test_the_health_check_needs_the_pages_host_and_no_user_and_says_only_ok(page):
    with page.client(user=None) as c:
        r = c.get("/health")
        assert r.status_code == 200 and r.text == "ok"
        assert c.post("/health").status_code != 200                  # GET only
    with page.client(user=None, host="localhost") as c:              # what the old ping sent
        assert c.get("/health").status_code == 403


def test_ping_asks_the_health_check_with_the_pages_host(tmp_path):
    import http.server
    import socketserver
    import threading

    from gc_agent_web.cli import ping

    seen = []

    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Host"), self.headers.get("Remote-User")))
            ok = self.path == "/health" and self.headers.get("Host") == "localhost:8420"
            body = b"ok" if ok else b'{"error": "wrong host"}'
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(socketserver.UnixStreamServer):
        def get_request(self):
            request, _ = super().get_request()
            return request, ("local", 0)       # BaseHTTPRequestHandler wants an address pair

    with tempfile.TemporaryDirectory(prefix="gaw-", dir="/tmp") as short:   # a unix socket's path is short
        path = Path(short) / "app.sock"
        with Server(str(path), Health) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                assert ping(path, "localhost:8420") == 0
                assert ping(path, "localhost") == 1
            finally:
                server.shutdown()
    assert seen[0] == ("/health", "localhost:8420", None)
    assert ping(tmp_path / "none.sock", "localhost:8420") == 1        # nothing answers


@pytest.mark.parametrize("origin", [None, "http://evil.example", "http://localhost:8421", "null"])
def test_a_post_without_or_with_a_wrong_origin_403(page, origin):
    with page.client(origin=origin) as c:
        r = c.post("/api/setups/sim-gc/emergency-stop")
        assert r.status_code == 403
    assert not (page.setup().state_dir / "KILL").exists()


def test_a_websocket_from_another_origin_403(page):
    with page.client(origin="http://evil.example") as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws") as ws:
                ws.receive_json()


def test_an_unknown_name_has_no_role(page):
    with page.client(user="Mallory") as c:
        assert c.get("/api/me").status_code == 403
    with page.client(user="Anna\u001b]0;x") as c:
        assert c.get("/api/me").status_code == 401


# --- 2. every action needs the operator's role --------------------------------------------

def post_routes(page):
    return sorted({(r.path, ) for r in page.app.app.routes if "POST" in getattr(r, "methods", set())})


# The one POST a viewer may make: an export only reads the campaign (app.py's header).
VIEWERS_POST = "/api/setups/{name}/campaigns/{slug}/export"


def test_every_post_route_is_refused_to_a_viewer(page):
    routes = [r for r in post_routes(page) if r != (VIEWERS_POST,)]
    assert len(routes) >= 15     # every POST route, a new one included
    with page.client(user="Vic") as c:
        for (path,) in routes:
            url = path.replace("{name}", "sim-gc").replace("{slug}", "2026-11-16-x")
            r = c.post(url, json={})
            assert r.status_code == 403, (path, r.status_code, r.text)
    assert not (page.setup().state_dir / "KILL").exists()
    assert [x for x in page.bridge().sent if x["type"] != "get_state"] == []


def test_an_operator_may_act(page):
    with page.client(user="Otto") as c:
        assert c.post("/api/setups/sim-gc/emergency-stop").status_code == 200
    assert json.loads((page.setup().state_dir / "KILL").read_text())["by"] == "Otto"


# --- 3. the agent's files ------------------------------------------------------------------

@pytest.fixture
def folder(page, tmp_path):
    slug = start_campaign(page)
    root = page.setup().scratch_dir / "campaigns" / slug
    (root / "plots").mkdir(parents=True)
    (root / "spec.md").write_text("# Spec\n")
    (root / "plots" / "a.png").write_bytes(b"\x89PNG fake")
    outside = tmp_path / "outside.txt"
    outside.write_text("the Tiled key")
    (root / "notes.md").symlink_to(outside)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "x.md").write_text("secret")
    (root / "linked").symlink_to(tmp_path / "elsewhere")
    os.mkfifo(root / "pipe.md")
    with open(root / "big.md", "wb") as f:
        f.truncate(6 * 1024 * 1024)
    return slug


def test_a_real_file_is_served_and_the_rest_refused(page, folder):
    base = f"/api/setups/sim-gc/campaigns/{folder}"
    with page.client() as c:
        assert c.get(f"{base}/file", params={"path": "spec.md"}).text == "# Spec\n"
        image = c.get(f"{base}/file", params={"path": "plots/a.png"})
        assert image.headers["content-type"] == "image/png"
        for path, reason in [("notes.md", "not shown: a link"), ("linked/x.md", "not shown: a link"),
                             ("pipe.md", "not a file"), ("big.md", "too large"), ("plots", "not a file"),
                             ("../../../outside.txt", "not found"), ("/etc/passwd", "not found"),
                             ("missing.md", "not found")]:
            r = c.get(f"{base}/file", params={"path": path})
            assert r.status_code == 422 and r.json() == {"refused": reason}, path


def test_a_listing_shows_links_as_links_and_skips_fifos(page, folder):
    with page.client() as c:
        listed = {f["path"]: f["kind"] for f in c.get(f"/api/setups/sim-gc/campaigns/{folder}/files").json()["files"]}
    assert listed["spec.md"] == "text" and listed["plots/a.png"] == "image"
    assert listed["notes.md"] == "link" and listed["linked"] == "link"
    assert "pipe.md" not in listed and "linked/x.md" not in listed


def test_a_listing_says_which_files_are_too_large(page, folder):
    # the panel says "too large" from the listing, before anyone opens or downloads it
    with open(page.setup().scratch_dir / "campaigns" / folder / "big.bin", "wb") as f:
        f.truncate(300 * 1024 * 1024)
    with page.client() as c:
        listed = {f["path"]: f for f in c.get(f"/api/setups/sim-gc/campaigns/{folder}/files").json()["files"]}
    assert listed["big.md"]["too_large"] is True and listed["big.bin"]["too_large"] is True
    assert listed["spec.md"]["too_large"] is False and listed["plots/a.png"]["too_large"] is False
    assert listed["notes.md"]["too_large"] is False and listed["plots"]["too_large"] is False


def test_a_campaigns_proposed_hints_are_listed_and_served(page, tmp_path):
    # outside the campaign's folder: hints/proposed/<campaign>/ (the agent's AGENTS.md, §8)
    slug = start_campaign(page)
    base = f"/api/setups/sim-gc/campaigns/{slug}"
    with page.client() as c:
        assert c.get(f"{base}/hints").json() == {"hints": []}
    proposed = page.setup().scratch_dir / "hints" / "proposed"
    (proposed / slug / "sub").mkdir(parents=True)
    (proposed / slug / "standards-first.md").write_text("# Run the standards first\n")
    (proposed / "2026-01-01-other").mkdir()
    (proposed / "2026-01-01-other" / "theirs.md").write_text("another campaign's")
    (tmp_path / "outside.md").write_text("the Tiled key")
    (proposed / slug / "linked.md").symlink_to(tmp_path / "outside.md")
    with page.client() as c:
        listed = {h["path"]: h["kind"] for h in c.get(f"{base}/hints").json()["hints"]}
        assert listed == {"standards-first.md": "text", "linked.md": "link"}
        assert c.get(f"{base}/hint", params={"path": "standards-first.md"}).text == "# Run the standards first\n"
        for path, reason in [("linked.md", "not shown: a link"), ("../2026-01-01-other/theirs.md", "not found"),
                             ("sub", "not a file"), ("missing.md", "not found")]:
            r = c.get(f"{base}/hint", params={"path": path})
            assert r.status_code == 422 and r.json() == {"refused": reason}, path


def test_a_campaign_folder_that_is_a_link_is_refused(page, tmp_path):
    slug = start_campaign(page)
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "spec.md").write_text("x")
    (page.setup().scratch_dir / "campaigns").mkdir()
    (page.setup().scratch_dir / "campaigns" / slug).symlink_to(tmp_path / "real")
    with page.client() as c:
        r = c.get(f"/api/setups/sim-gc/campaigns/{slug}/file", params={"path": "spec.md"})
        assert r.json() == {"refused": "not shown: a link"}
        assert c.get(f"/api/setups/sim-gc/campaigns/{slug}/files").json() == {"refused": "not shown: a link"}


def test_session_files_through_the_reader(page):
    slug = start_campaign(page)
    sessions = page.setup().scratch_dir / "sessions" / slug
    sessions.mkdir(parents=True)
    lines = [{"type": "session", "id": "s"}] + [
        {"type": "message", "id": f"e{i}", "message": {"role": "user", "content": f"m{i}"}} for i in range(5)]
    (sessions / "one.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (sessions / "evil.jsonl").symlink_to(page.setup().state_dir / "audit.jsonl")
    with page.client() as c:
        chats = c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats").json()["chats"]
        assert [x["file"] for x in chats] == ["one.jsonl"] and chats[0]["first_message"] == "m0"
        page_ = c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats/one.jsonl/entries", params={"limit": 2}).json()
        assert [e["id"] for e in page_["entries"]] == ["e3", "e4"] and page_["start"] == 3
        earlier = c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats/one.jsonl/entries",
                        params={"limit": 2, "before": 3}).json()
        assert [e["id"] for e in earlier["entries"]] == ["e1", "e2"]
        r = c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats/evil.jsonl/entries")
        assert r.json() == {"refused": "not shown: a link"}



def test_the_runs_from_their_sidecars(page):
    slug = start_campaign(page)
    folder = page.setup().exchange_dir / "runs" / slug
    folder.mkdir(parents=True)
    row = {"method_id": "m07", "row_key": 1, "run_id": "r", "injection_time": "2026-11-16T14:02:00+00:00"}
    (folder / "injections_t_001.json").write_text(json.dumps(
        {"plan": "injections", "tag": "t_001", "uid": "u1", "written": "2026-11-16T14:30:00+00:00",
         "error": None, "injections": [row], "raw_rows_missing": None, "config": {"x": 1}}))
    with page.client() as c:
        runs = c.get(f"/api/setups/sim-gc/campaigns/{slug}/runs").json()["runs"]
    assert runs == [{"tag": "injections_t_001", "plan": "injections", "uid": "u1",
                     "written": "2026-11-16T14:30:00+00:00", "error": None, "injections": [row],
                     "raw_rows_missing": None}]


def test_how_each_analyst_ended(page):
    slug = start_campaign(page)
    folder = page.setup().scratch_dir / "sessions" / slug / "analysts"
    folder.mkdir(parents=True)

    def session(name, *messages):
        lines = [{"type": "session"}] + [{"type": "message", "message": m} for m in messages]
        (folder / name).write_text("".join(json.dumps(x) + "\n" for x in lines))

    task = {"role": "user", "content": "Integrate the peaks"}
    session("a.jsonl", task, {"role": "assistant", "content": [{"type": "text", "text": "ok"}], "stopReason": "stop"})
    session("b.jsonl", task, {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "429"})
    session("c.jsonl", task, {"role": "assistant", "content": [], "stopReason": "aborted"})
    session("d.jsonl", task, {"role": "assistant", "content": [], "stopReason": "toolUse"})
    with page.client() as c:
        found = c.get(f"/api/setups/sim-gc/campaigns/{slug}/analysts").json()["analysts"]
    ended = {a["name"]: a["ended"] for a in found}
    assert ended == {"a.jsonl": "done", "b.jsonl": "failed: 429", "c.jsonl": "stopped", "d.jsonl": "unfinished"}
    assert {a["task"] for a in found} == {"Integrate the peaks"}

# --- 4. uploads ----------------------------------------------------------------------------

def test_an_upload_lands_in_the_exchange_folder_with_its_hash(page):
    slug = start_campaign(page)
    before = sorted(p for p in page.setup().scratch_dir.rglob("*"))
    with page.client() as c:
        r = c.post("/api/setups/sim-gc/uploads",
                   files=[("files", ("../../mix ture.csv", b"a,b\n1,2\n", "text/csv"))])
    [up] = r.json()["uploads"]
    path = page.setup().exchange_dir / "uploads" / slug / "mix_ture.csv"
    assert up["path"] == str(path) and path.read_bytes() == b"a,b\n1,2\n"
    assert up["sha256"] == hashlib.sha256(b"a,b\n1,2\n").hexdigest() and up["by"] == USER
    assert campaigns.read(page.setup().state_dir, slug)["uploads"] == [up]
    assert sorted(p for p in page.setup().scratch_dir.rglob("*")) == before


# --- 5. a new campaign ---------------------------------------------------------------------

def test_a_new_campaign_while_a_plan_runs_is_refused_and_nothing_written(page):
    (page.setup().state_dir / "plan.json").write_text(json.dumps({"running": True}))
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": "Separate hexane"})
    assert r.status_code == 409 and "plan" in r.json()["detail"]
    assert campaigns.all_records(page.setup().state_dir) == []
    assert campaigns.active(page.setup().state_dir) is None
    assert [x for x in page.bridge().sent if x["type"] != "get_state"] == []


def test_a_new_campaign_with_a_question_open_is_refused(page):
    with page.client() as c:
        connected(page)
        page.bridge().ask()
        wait(lambda: page.lab.links["sim-gc"].dialogs)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": "Separate hexane"})
    assert r.status_code == 409 and "question" in r.json()["detail"]
    assert campaigns.all_records(page.setup().state_dir) == []


def test_a_new_campaign_from_its_name_starts_the_agent_and_sends_nothing(page):
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": "Hexane  and heptane"})
        assert r.status_code == 200, r.text
    record = r.json()["campaign"]
    assert record["slug"].endswith("-hexane-and-heptane") and record["title"] == "Hexane and heptane"
    assert campaigns.read(page.setup().state_dir, record["slug"])["created_by"] == USER
    assert campaigns.active_campaign(page.setup().state_dir) == record["slug"]
    sent = [x for x in page.bridge().sent if x["type"] != "get_state"]
    assert [x["type"] for x in sent] == ["switch_campaign"]      # the first message comes from the chat


@pytest.mark.parametrize("title", ["", "   ", "x" * 121])
def test_a_new_campaign_without_a_usable_name_is_refused_and_nothing_written(page, title):
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": title})
    assert r.status_code == 422, r.text
    assert campaigns.all_records(page.setup().state_dir) == []
    assert [x for x in page.bridge().sent if x["type"] != "get_state"] == []


def test_a_new_campaign_on_another_model_sets_it_before_the_first_message(page):
    with page.client() as c:
        connected(page)
        assert c.get("/api/models").json() == {"start": "glm", "test": "glm", "thinking": {"glm": None, "opus": "high"},
                                               "backends": {"glm": "institute", "opus": "anthropic"},
                                               "roles": {"analyst": "glm", "reviewer": "opus"},
                                               "labels": {"opus": "Opus 5.5"}}
        r = c.post("/api/setups/sim-gc/campaigns",
                   data={"title": "Separate hexane", "model": "opus", "thinking": "medium"})
        assert r.status_code == 200, r.text
    sent = [x for x in page.bridge().sent if x["type"] != "get_state"]
    assert [x["type"] for x in sent] == ["switch_campaign", "set_model", "set_thinking_level"]
    assert sent[1] == {"type": "set_model", "provider": "lab", "modelId": "opus"}
    assert sent[2]["level"] == "medium"
    record = campaigns.read(page.setup().state_dir, r.json()["campaign"]["slug"])
    assert [x["model"] for x in record["sessions"]] == ["opus"]


@pytest.mark.parametrize("extra", [{"model": "gpt-9"}, {"model": "opus", "thinking": "huge"},
                                   {"thinking": "high"}])
def test_a_model_or_level_not_offered_is_refused_and_nothing_written(page, extra):
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": "Separate hexane", **extra})
    assert r.status_code == 422, r.text
    assert campaigns.all_records(page.setup().state_dir) == []
    assert [x for x in page.bridge().sent if x["type"] != "get_state"] == []


# --- 5b. the model in the chat -----------------------------------------------------------

def test_switching_the_model_reaches_pi_the_record_and_the_journal(page):
    slug = start_campaign(page)
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/model", json={"model": "opus", "thinking": "medium"})
        assert r.status_code == 200, r.text
        assert r.json() == {"model": "opus", "thinking": "medium"}
        assert c.post("/api/setups/sim-gc/model", json={"model": "glm"}).json() == {"model": "glm", "thinking": None}
    sets = [x for x in page.bridge().sent if x["type"] in ("set_model", "set_thinking_level")]
    assert sets == [{"type": "set_model", "provider": "lab", "modelId": "opus"},
                    {"type": "set_thinking_level", "level": "medium"},
                    {"type": "set_model", "provider": "lab", "modelId": "glm"}]
    lines = read_jsonl(page.setup().state_dir / "journal" / f"{slug}.jsonl")
    assert [(x["text"], x["by"]) for x in lines] == [("MODEL: opus, thinking medium", USER), ("MODEL: glm, no thinking", USER)]
    assert campaigns.read(page.setup().state_dir, slug)["sessions"][-1]["model"] == "glm"


@pytest.mark.parametrize("body", [{"model": "gpt-9"}, {"model": "glm", "thinking": "high"},
                                  {"model": "opus", "thinking": "huge"}, {}])
def test_a_model_or_level_not_on_offer_is_refused(page, body):
    start_campaign(page)
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/model", json=body)
    assert r.status_code == 422, r.text
    assert not [x for x in page.bridge().sent if x["type"] in ("set_model", "set_thinking_level")]


def test_no_switch_while_the_agent_works(page):
    start_campaign(page)
    page.bridge().working = True
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/model", json={"model": "opus"})
    assert r.status_code == 409 and "working" in r.json()["detail"]
    assert "set_model" not in page.bridge().sent_types()


def test_a_new_chat_is_made_with_its_first_message_on_the_chats_model_and_level(page):
    start_campaign(page)
    page.bridge().model, page.bridge().thinking = "opus", "medium"
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/message", json={"text": "hello", "new_chat": True})
    assert r.status_code == 200 and r.json() == {"sent": "prompt"}, r.text
    sent = [x for x in page.bridge().sent if x["type"] in ("new_session", "set_model", "set_thinking_level", "prompt")]
    assert sent == [{"type": "new_session"}, {"type": "set_model", "provider": "lab", "modelId": "opus"},
                    {"type": "set_thinking_level", "level": "medium"}, {"type": "prompt", "message": "hello"}]
    assert (page.bridge().model, page.bridge().thinking) == ("opus", "medium")


def test_a_message_without_new_chat_makes_no_new_chat_and_the_old_route_is_gone(page):
    start_campaign(page)
    with page.client() as c:
        connected(page)
        assert c.post("/api/setups/sim-gc/message", json={"text": "hello"}).status_code == 200
        assert c.post("/api/setups/sim-gc/chats/new", json={}).status_code in (404, 405)
    assert "new_session" not in page.bridge().sent_types()


def test_a_new_chat_ends_an_open_question_only_with_its_first_message(page):
    start_campaign(page)
    with page.client() as c:
        connected(page)
        page.bridge().ask()
        wait(lambda: page.lab.links["sim-gc"].dialogs)
        assert "new_session" not in page.bridge().sent_types()      # the click made nothing
        r = c.post("/api/setups/sim-gc/message",
                   json={"text": "start over", "new_chat": True, "end_open_questions": True})
    assert r.status_code == 200, r.text
    sent = [x for x in page.bridge().sent if x["type"] in ("new_session", "prompt")]
    assert sent == [{"type": "new_session", "end_open_questions": True}, {"type": "prompt", "message": "start over"}]


def test_no_new_chat_while_the_agent_works(page):
    start_campaign(page)
    page.bridge().working = True
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/message", json={"text": "hello", "new_chat": True})
    assert r.status_code == 409 and "working" in r.json()["detail"]
    assert not {"new_session", "prompt", "steer"} & set(page.bridge().sent_types())


def test_a_chat_is_named_and_listed_with_its_name(page):
    slug = start_campaign(page)
    sessions = page.setup().scratch_dir / "sessions" / slug
    sessions.mkdir(parents=True)
    (sessions / "a.jsonl").write_text(json.dumps({"type": "message", "message": {"role": "user", "content": "hello"}}) + "\n")
    with page.client() as c:
        connected(page)
        r = c.post(f"/api/setups/sim-gc/campaigns/{slug}/chats/a.jsonl/name", json={"name": "Baseline check"})
        assert r.status_code == 200, r.text
        chats = c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats").json()["chats"]
        assert [(x["name"], x["first_message"]) for x in chats] == [("Baseline check", "hello")]
        assert c.post(f"/api/setups/sim-gc/campaigns/{slug}/chats/a.jsonl/name", json={"name": "x" * 121}).status_code == 422
        assert c.post(f"/api/setups/sim-gc/campaigns/{slug}/chats/..%2Fa.jsonl/name", json={"name": "x"}).status_code == 404
        c.post(f"/api/setups/sim-gc/campaigns/{slug}/chats/a.jsonl/name", json={"name": ""})
        assert c.get(f"/api/setups/sim-gc/campaigns/{slug}/chats").json()["chats"][0]["name"] is None


def test_a_switch_the_bridge_refuses_leaves_the_active_campaign(page):
    old = start_campaign(page)
    page.bridge().refuse["switch_campaign"] = "the setup is not quiet: the agent is working"
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/campaigns", data={"title": "Another"})
    assert r.status_code == 409
    assert campaigns.active_campaign(page.setup().state_dir) == old
    assert "prompt" not in page.bridge().sent_types()


def test_making_another_campaign_active(page):
    old = start_campaign(page)
    other = campaigns.create(page.setup().state_dir, "other one", USER)["slug"]
    (page.setup().state_dir / "plan.json").write_text(json.dumps({"running": True}))
    with page.client() as c:
        connected(page)
        assert c.post(f"/api/setups/sim-gc/campaigns/{other}/activate").status_code == 409
        (page.setup().state_dir / "plan.json").write_text(json.dumps({"running": False}))
        assert c.post(f"/api/setups/sim-gc/campaigns/{other}/activate").json() == {"active": other}
    assert campaigns.active_campaign(page.setup().state_dir) == other != old


# --- 6. clearing the emergency stop --------------------------------------------------------

@pytest.mark.parametrize("typed", [None, "", "sim-gc-b", "SIM-GC", "sim-gc "])
def test_clearing_without_the_typed_name_is_refused(two, typed):
    for name in ("sim-gc", "sim-gc-b"):
        (two.setup(name).state_dir / "KILL").write_text("{}")
    with two.client() as c:
        body = {} if typed is None else {"typed": typed}
        assert c.post("/api/setups/sim-gc/emergency-stop/clear", json=body).status_code == 422
    assert (two.setup("sim-gc").state_dir / "KILL").exists()


def test_the_emergency_stop_and_clearing_it(page):
    with page.client() as c:
        assert c.post("/api/setups/sim-gc/emergency-stop").json()["engaged"] is True
        assert c.post("/api/setups/sim-gc/emergency-stop/clear", json={"typed": "sim-gc"}).json()["engaged"] is False
    events = [(x["event"], x["args"]["by"]) for x in read_jsonl(page.setup().state_dir / "audit.jsonl")]
    assert events == [("kill.engage", USER), ("kill.clear", USER)]


def test_stop_the_run_names_who(page):
    (page.setup().state_dir / "plan.json").write_text(json.dumps({"running": True, "tag": "t_001", "campaign": "c1"}))
    with page.client() as c:
        assert c.post("/api/setups/sim-gc/stop-run").json()["stop_requested"] is True
    plan = json.loads((page.setup().state_dir / "plan.json").read_text())
    assert plan["stop_requested"]["by"] == USER


def test_stop_all_engages_every_setup(two):
    with two.client() as c:
        out = c.post("/api/stop-all").json()
    assert set(out) == {"sim-gc", "sim-gc-b"}
    assert all((two.setup(n).state_dir / "KILL").exists() for n in out)


# --- 7. answers --------------------------------------------------------------------------

def test_an_answer_from_any_client_is_journaled_with_by(page):
    slug = start_campaign(page)
    with page.client() as c:
        connected(page)
        page.bridge().ask(header="Next phase")
        wait(lambda: page.lab.links["sim-gc"].dialogs)
        r = c.post("/api/setups/sim-gc/answer", json={"dialog_id": "d1", "answer": {"chose": 2}})
        assert r.status_code == 200
        wait(lambda: Journal(page.setup().state_dir / "journal").tail(slug))
        # an answer from another client (the terminal) is journaled too
        page.bridge().dialogs["d2"] = {"request": {"id": "d2"}, "tool": {"toolCallId": "t2", "args": {}}}
        page.bridge().emit({"type": "dialog_closed", "id": "d2", "reason": "answered", "toolCallId": "t2",
                            "answer": {"wrote": "use 40 C", "by": "operator"}})
        wait(lambda: len(Journal(page.setup().state_dir / "journal").tail(slug)) == 2)
    first, second = Journal(page.setup().state_dir / "journal").tail(slug)
    assert first["text"] == 'ANSWER to "Next phase": chose 2 (B)' and first["by"] == USER
    assert second["text"] == 'ANSWER to "a question": wrote: use 40 C' and second["by"] == "operator"
    answered = [x for x in page.bridge().sent if x["type"] == "extension_ui_response"]
    assert json.loads(answered[0]["value"]) == {"chose": 2, "by": USER}


def test_a_hold_is_not_journaled(page):
    slug = start_campaign(page)
    with page.client() as c:
        connected(page)
        page.bridge().ask(timed=True)
        wait(lambda: page.lab.links["sim-gc"].dialogs)
        assert c.post("/api/setups/sim-gc/answer", json={"dialog_id": "d1", "answer": {"hold": True}}).status_code == 200
        time.sleep(0.2)
    assert Journal(page.setup().state_dir / "journal").tail(slug) == []


@pytest.mark.parametrize("answer", [{}, {"chose": 0}, {"chose": "2"}, {"chose": True}, {"wrote": ""},
                                    {"wrote": "x" * 4001}, {"dismissed": False}, {"chose": 1, "wrote": "x"},
                                    {"by": "Mallory"}])
def test_a_malformed_answer_is_refused(page, answer):
    with page.client() as c:
        connected(page)
        r = c.post("/api/setups/sim-gc/answer", json={"dialog_id": "d1", "answer": answer})
        assert r.status_code == 422
    assert not [x for x in page.bridge().sent if x["type"] == "extension_ui_response"]


# --- 8. a bridge that drops; a slow tab ----------------------------------------------------

def test_a_bridge_that_drops_shows_no_connection_and_comes_back(page):
    with page.client() as c:
        connected(page)
        with c.websocket_connect("/ws") as ws:
            ws_until(ws, lambda m: m["type"] == "bridge_snapshot" and m["connected"])
            page.bridge().drop()
            lost = ws_until(ws, lambda m: m["type"] == "connection")
            assert lost == {"seq": lost["seq"], "setup": "sim-gc", "type": "connection", "connected": False}
            r = c.post("/api/setups/sim-gc/pause")
            assert r.status_code == 503
            page.bridge().up = True
            back = ws_until(ws, lambda m: m["type"] == "bridge_snapshot")
            assert back["connected"] is True


def test_compacting_is_mirrored_and_a_compaction_in_a_run_keeps_it_working(tmp_path):
    from gc_agent_web.bridges import SetupLink

    link = SetupLink("sim-gc", tmp_path / "agent.sock", lambda name, m: None)
    link._hello({"bridge": {"state": "running", "working": True, "compacting": True}})
    assert link.snapshot()["bridge"]["compacting"] is True
    link._event({"type": "compaction_end"})
    assert link.bridge["working"] is False and link.bridge["compacting"] is False
    link._event({"type": "agent_start"})
    link._event({"type": "compaction_start", "reason": "overflow"})     # pi compacts within the run
    assert link.bridge["compacting"] is True
    link._event({"type": "compaction_end", "reason": "overflow"})
    assert link.bridge["working"] is True and link.bridge["compacting"] is False
    link._event({"type": "agent_settled"})
    assert link.bridge["working"] is False


def test_the_messages_pi_has_not_read_yet_are_mirrored(tmp_path):
    from gc_agent_web.bridges import SetupLink

    link = SetupLink("sim-gc", tmp_path / "agent.sock", lambda name, m: None)
    link._hello({"bridge": {"state": "running", "working": True}})
    assert link.snapshot()["queue"] == {"steering": [], "followUp": []}      # a bridge before the queue was sent
    link._hello({"bridge": {"state": "running", "working": True}, "queue": {"steering": ["a", 3], "followUp": []}})
    assert link.snapshot()["queue"] == {"steering": ["a"], "followUp": []}
    link._event({"type": "queue_update", "steering": ["a", "b"], "followUp": ["c"]})
    assert link.snapshot()["queue"] == {"steering": ["a", "b"], "followUp": ["c"]}
    link._event({"type": "bridge_state", "state": "restarting"})          # pi exited: its queue with it
    assert link.snapshot()["queue"] == {"steering": [], "followUp": []}


async def test_a_slow_tab_is_closed_and_publishing_never_waits():
    hub = Hub(tab_limit=10)
    slow = hub.join(lambda: [])
    fast = hub.join(lambda: [])
    started = time.monotonic()
    for i in range(1000):
        hub.publish("sim-gc", {"type": "event", "i": i})
        if not fast.closed:
            while not fast.queue.empty():
                fast.queue.get_nowait()
    assert time.monotonic() - started < 1.0
    assert slow.closed and slow not in hub.tabs
    assert not fast.closed and fast in hub.tabs


async def test_a_tab_gets_the_snapshots_first():
    hub = Hub()
    hub.publish("a", {"type": "event", "n": 1})          # before it joined: not for it
    tab = hub.join(lambda: [{"type": "bridge_snapshot", "setup": "a"}])
    hub.publish("a", {"type": "event", "n": 2})
    first, second = await tab.next(), await tab.next()
    assert first["type"] == "bridge_snapshot" and second["n"] == 2 and second["seq"] > first["seq"]


def test_stop_takes_the_queued_steers_off_first_and_gives_their_text_back(page):
    """As Esc in pi: a steer still queued would run after the abort."""
    with page.client() as c:
        connected(page)
        with c.websocket_connect("/ws") as ws:
            ws_until(ws, lambda m: m["type"] == "bridge_snapshot")
            page.bridge().emit({"type": "agent_start"})
            ws_until(ws, lambda m: m["type"] == "event")
        assert c.post("/api/setups/sim-gc/message", json={"text": "try 250 C"}).json() == {"sent": "steer"}
        assert c.post("/api/setups/sim-gc/pause").json() == {"paused": True, "queued": ["try 250 C"]}
        assert page.bridge().sent_types()[-2:] == ["clear_queue", "abort"]
        assert c.post("/api/setups/sim-gc/pause").json() == {"paused": True, "queued": []}


def test_stop_stops_the_agent_though_its_queue_cannot_be_cleared(page):
    with page.client() as c:
        connected(page)
        page.bridge().refuse["clear_queue"] = "busy"
        r = c.post("/api/setups/sim-gc/pause")
        assert r.json() == {"paused": True, "queued": [], "queue_kept": "busy"}
        assert page.bridge().sent_types()[-3:] == ["clear_queue", "clear_queue", "abort"]


def test_stop_asks_for_the_queue_a_second_time(page):
    with page.client() as c:
        connected(page)
        bridge = page.bridge()
        bridge.queued = ["try 250 C"]
        handle, asked = bridge.handle, []

        async def slow_once(record):
            if record["type"] == "clear_queue" and not asked:
                asked.append(1)
                raise TimeoutError
            return await handle(record)

        bridge.handle = slow_once
        assert c.post("/api/setups/sim-gc/pause").json() == {"paused": True, "queued": ["try 250 C"]}
        assert bridge.sent_types()[-2:] == ["clear_queue", "abort"]


def test_no_other_website_can_load_anything_here(page):
    """Not even learn from a 404 whether a plot exists."""
    with page.client() as c:
        for path in ("/api/me", "/api/setups/none", "/health", "/no/such/page"):
            assert c.get(path).headers["cross-origin-resource-policy"] == "same-origin", path


# --- 9. two setups -------------------------------------------------------------------------

def test_two_setups_in_one_tab_and_actions_to_the_right_one(two):
    with two.client() as c:
        connected(two, "sim-gc")
        connected(two, "sim-gc-b")
        with c.websocket_connect("/ws") as ws:
            seen = set()
            while len(seen) < 2:
                m = ws.receive_json()
                if m["type"] == "bridge_snapshot":
                    seen.add(m["setup"])
            two.bridge("sim-gc-b").emit({"type": "agent_start"})
            event = ws_until(ws, lambda m: m["type"] == "event")
            assert event["setup"] == "sim-gc-b"
        assert c.post("/api/setups/sim-gc-b/message", json={"text": "hello b"}).json() == {"sent": "steer"}
        assert c.post("/api/setups/sim-gc/message", json={"text": "hello a"}).json() == {"sent": "prompt"}
    assert [x["message"] for x in two.bridge("sim-gc-b").sent if x["type"] in ("prompt", "steer")] == ["hello b"]
    assert [x["message"] for x in two.bridge("sim-gc").sent if x["type"] in ("prompt", "steer")] == ["hello a"]


# --- 10. a file change reaches the tab once, merged ----------------------------------------

def test_the_cost_log_sums_each_campaign_as_the_log_grows(tmp_path):
    from gc_agent_web.watch import CostLog

    path = tmp_path / "llm_proxy.jsonl"
    log = CostLog(path)
    assert log.campaign("c1") == {"usd": 0.0, "unknown": 0, "since": None}   # no log yet
    lines = [{"ts": "2026-11-30T08:00:00+00:00", "campaign": "c1", "status": 200},       # no cost
             {"ts": "2026-11-30T08:01:00+00:00", "campaign": "c1", "cost": 0.25},
             {"ts": "2026-11-30T08:02:00+00:00", "campaign": "c2", "cost": 1.0},
             {"ts": "2026-11-30T08:03:00+00:00", "campaign": None, "cost": 9.0},          # no campaign
             {"ts": "2026-11-30T08:04:00+00:00", "campaign": "c1", "cost": -1},           # not a cost
             {"ts": "2026-11-30T08:05:00+00:00", "campaign": "c1", "cost_unknown": True}]
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + "not json\n"
                    + '{"campaign": "c1", "cost": 5')      # a last line without its end
    assert log.campaign("c1") == {"usd": 0.25, "unknown": 1, "since": "2026-11-30T08:01:00+00:00"}
    assert log.campaign("c2")["usd"] == 1.0
    with open(path, "a") as f:
        f.write('0}\n{"campaign": "c1", "cost": 0.5}\n')   # its end, and one more
    assert log.campaign("c1")["usd"] == 50.75
    path.write_text(json.dumps({"campaign": "c1", "cost": 0.1}) + "\n")   # a new, shorter log
    assert log.campaign("c1")["usd"] == 0.1


def test_the_files_give_the_active_campaigns_cost(tmp_path):
    from page_fakes import make_setup
    from gc_agent_web.watch import SetupFiles

    setup = make_setup(tmp_path, "sim-gc")
    files = SetupFiles(setup)
    assert files.read()["cost"] is None                       # no active campaign
    slug = campaigns.create(setup.state_dir, "hexane", USER)["slug"]
    campaigns.set_active(setup.state_dir, slug, USER)
    assert files.read()["cost"] == {"usd": 0.0, "unknown": 0, "since": None}
    log = setup.state_dir / "llm-proxy" / "llm_proxy.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text(json.dumps({"ts": "2026-11-30T08:01:00+00:00", "campaign": slug, "cost": 0.5}) + "\n"
                   + json.dumps({"campaign": "other", "cost": 3.0}) + "\n")
    assert files.read()["cost"] == {"usd": 0.5, "unknown": 0, "since": "2026-11-30T08:01:00+00:00"}


def test_the_llm_proxys_flag_says_which_backends_are_down(tmp_path):
    from page_fakes import make_setup
    from gc_agent_web.watch import SetupFiles

    setup = make_setup(tmp_path, "sim-gc")
    files = SetupFiles(setup)
    assert files.read()["llm_down"] is None
    flag = setup.state_dir / "llm-proxy" / "LLM_DOWN"
    flag.parent.mkdir(parents=True)
    flag.write_text("2026-11-16T14:02:00+00:00 institute: 3 consecutive failures: ConnectError: connection refused\n"
                    "2026-11-16T14:05:10+00:00 anthropic: 5 consecutive failures: 529\n")
    assert files.read()["llm_down"] == [
        {"backend": "institute", "since": "2026-11-16T14:02:00+00:00", "failures": 3,
         "reason": "ConnectError: connection refused"},
        {"backend": "anthropic", "since": "2026-11-16T14:05:10+00:00", "failures": 5, "reason": "529"}]


def test_the_page_reads_the_flag_as_the_proxy_writes_it(tmp_path):
    from lab_agent_gate.llm_proxy import FailureCounter
    from gc_agent_web.watch import down_backends

    flag = tmp_path / "LLM_DOWN"
    counter = FailureCounter(flag, 2, ["institute", "anthropic"])
    for _ in range(3):
        counter.fail("institute", "ConnectError: connection refused")
    (down,) = down_backends(flag.read_text())
    assert (down["backend"], down["failures"], down["reason"]) == ("institute", 3, "ConnectError: connection refused")
    assert down["since"].startswith("20")


@pytest.mark.parametrize("text", ["", "the proxy wrote something else\n"])
def test_a_flag_the_page_cant_read_is_still_an_outage_of_no_backend_named(tmp_path, text):
    from page_fakes import make_setup
    from gc_agent_web.watch import SetupFiles

    setup = make_setup(tmp_path, "sim-gc")
    flag = setup.state_dir / "llm-proxy" / "LLM_DOWN"
    flag.parent.mkdir(parents=True)
    flag.write_text(text)
    (down,) = SetupFiles(setup).read()["llm_down"]
    assert down["backend"] is None and down["since"] and down["reason"] == text.strip()


async def test_a_change_in_a_watched_folder_is_pushed_once(tmp_path):
    from page_fakes import make_setup

    setup = make_setup(tmp_path, "sim-gc")
    pushed = []
    watcher = Watcher([setup], lambda name, m: pushed.append((name, m)), debounce_ms=300)
    watcher.start()
    try:
        await asyncio.sleep(0.3)        # the watch is set up
        for i in range(5):              # five quick writes, as a run's progress
            (setup.state_dir / "plan.json").write_text(json.dumps({"running": True, "iteration": i}))
            await asyncio.sleep(0.02)
        for _ in range(100):
            if pushed:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.6)
    finally:
        await watcher.stop()
    files = [m for _, m in pushed if m["type"] == "files"]
    assert len(files) == 1 and files[0]["plan"] == {"running": True, "iteration": 4}



async def test_a_new_campaigns_files_are_seen_on_a_fresh_setup(tmp_path):
    """A fresh setup has no `campaigns/` in its scratch yet: the first
    campaign's folder, made after the watch began, and a file in it reach the
    tab; so does a hint it proposes, in folders made later still."""
    from page_fakes import make_setup

    from lab_agent_gate import campaigns

    setup = make_setup(tmp_path, "sim-gc")
    pushed = []
    watcher = Watcher([setup], lambda name, m: pushed.append((name, m)), debounce_ms=100)
    watcher.start()

    async def seen(test):
        for _ in range(100):
            if any(test(m) for _, m in pushed):
                return True
            await asyncio.sleep(0.05)
        return False

    try:
        await asyncio.sleep(0.3)        # the watch is set up
        slug = campaigns.create(setup.state_dir, "first message", "Anna")["slug"]
        campaigns.set_active(setup.state_dir, slug, "Anna")
        assert await seen(lambda m: m["type"] == "files" and (m["active"] or {}).get("campaign") == slug)
        folder = setup.scratch_dir / "campaigns" / slug
        folder.mkdir(parents=True)       # as pi's start does, after the switch
        await asyncio.sleep(0.3)
        pushed.clear()
        (folder / "spec.md").write_text("# Spec")
        assert await seen(lambda m: m == {"type": "files_changed", "campaign": slug})
        # a proposed hint, its folders made as the agent writes it, outside the campaign's folder
        proposed = setup.scratch_dir / "hints" / "proposed" / slug
        proposed.mkdir(parents=True)
        await asyncio.sleep(0.3)
        pushed.clear()
        (proposed / "standards-first.md").write_text("# Run the standards first")
        assert await seen(lambda m: m == {"type": "files_changed", "campaign": slug})
    finally:
        await watcher.stop()


def test_the_kill_and_the_flows_come_from_their_files_alone(page):
    (page.setup().state_dir / "KILL").write_text(json.dumps({"by": "Anna", "ts": "2026-11-16T14:02:00+00:00"}))
    with page.client() as c:
        with c.websocket_connect("/ws") as ws:
            files = ws_until(ws, lambda m: m["type"] == "files")
    assert files["kill"] == {"engaged": True, "since": "2026-11-16T14:02:00+00:00", "by": "Anna"}
    assert files["gas"] is None      # no gas.json: the page must say "flows unknown", never "safe"


def test_the_watchdogs_idle_finding_reaches_the_page(page):
    (page.setup().state_dir / "watchdog.json").write_text(json.dumps({
        "sent": {"agent_idle": "m2"}, "swept_at": "2026-11-16T14:20:00+00:00",
        "findings": [{"kind": "agent_idle", "detail": "idle 20 min", "since": "2026-11-16T14:00:00+00:00"}]}))
    with page.client() as c:
        with c.websocket_connect("/ws") as ws:
            files = ws_until(ws, lambda m: m["type"] == "files")
    assert files["idle"] == {"detail": "idle 20 min", "since": "2026-11-16T14:00:00+00:00"}


def test_no_watchdog_file_is_no_idle_finding(page):
    with page.client() as c:
        with c.websocket_connect("/ws") as ws:
            files = ws_until(ws, lambda m: m["type"] == "files")
    assert files["idle"] is None


# --- 11. the export: the campaign's zip ----------------------------------------

@pytest.fixture(scope="module")
def tiled():
    """One in-process Tiled for the module; each test its own campaign."""
    import secrets

    from tiled.client import from_uri
    from tiled.server import SimpleTiledServer

    server = SimpleTiledServer(api_key=os.environ.setdefault("GC_AGENT_TEST_TILED_KEY", secrets.token_hex(16)))
    yield from_uri(server.uri)
    server.close()


def write_run(tiled, campaign: str, n: int, stop: bool = True) -> str:
    """A run as the runner leaves it (lab-agent-gate's test_analysis.py): its
    start (and stop), ``n`` injections of one channel in gc_raw, no events."""
    import uuid

    import numpy as np
    import pandas as pd
    from gc_ophyd.parsing import ChannelData
    from gc_ophyd.store import PerInjectionChromatogramStore

    uid = str(uuid.uuid4())
    start = {"uid": uid, "gc_agent_gate_campaign": campaign, "tag": "s1_std_001", "plan_name": "injections",
             "setup": "sim-gc", "injections": [{"method": "M_A", "injection_type": "standard"}] * n,
             "time": pd.Timestamp("2026-11-16T13:00:00", tz="UTC").timestamp()}
    tiled.create_container(uid, metadata={"start": start, **({"stop": {"exit_status": "success"}} if stop else {})})
    store = PerInjectionChromatogramStore(tiled)
    store.open_campaign(uid)
    for i in range(n):
        signal = np.zeros(200)
        signal[50 + i] = 100.0
        store.append({"FID1A": ChannelData(
            channel="FID1A", signal=signal, retention_time=np.arange(200) / 100.0, sampling_rate_per_min=100.0,
            invariant_meta={"channel": "FID1A", "signal_unit": "pA", "time_unit": "min",
                            "sampling_rate_per_min": 100.0, "n_points": 200, "method_id": "M_A"},
            per_injection_meta={"injection_time": pd.Timestamp("2026-11-16T13:02:00") + pd.Timedelta(minutes=20 * i),
                                "method_id": "M_A", "method_parameters": "{}"})}, row_key=i + 1)
    return uid


def exporting(tmp_path, tiled, *, runs=1, stop=True, opens=None):
    """A page whose setup has a Tiled (``opens(setup)`` gives the client, by
    default ``tiled``), an active campaign of its own name with a report and
    ``runs`` runs: the page, its campaign, its export URL."""
    import uuid

    page = Page(tmp_path, with_tiled=True, tiled=opens or (lambda setup: tiled))
    slug = start_campaign(page, f"2026-11-16-export {uuid.uuid4().hex[:8]}")
    folder = page.setup().scratch_dir / "campaigns" / slug
    folder.mkdir(parents=True)
    (folder / "report.md").write_text("# Report\n")
    for _ in range(runs):
        write_run(tiled, slug, 2, stop=stop)
    return page, slug, f"/api/setups/sim-gc/campaigns/{slug}/export"


def ended(c, url, timeout=60.0):
    """The export's state once its build has ended."""
    wait(lambda: c.get(url).json()["state"] != "preparing", timeout=timeout)
    return c.get(url).json()


def export_lines(page):
    return [x for x in read_jsonl(page.setup().state_dir / "audit.jsonl") if x["event"] == "page.export"]


def test_an_export_is_prepared_then_ready_and_downloads_the_whole_zip(tmp_path, tiled):
    import threading

    gate = threading.Event()

    def held(setup):
        gate.wait(10)
        return tiled

    page, slug, url = exporting(tmp_path, tiled, opens=held)
    with page.client() as c:
        assert c.get(url).json()["state"] == "none"
        first = c.post(url).json()
        assert (first["state"], first["by"], first["size"]) == ("preparing", USER, None)
        again = c.post(url).json()            # one build at a time: this one starts nothing
        assert (again["state"], again["since"]) == ("preparing", first["since"])
        assert len(export_lines(page)) == 1 and export_lines(page)[0]["args"] == {"by": USER, "large": False}
        gate.set()
        done = ended(c, url)
        assert done["state"] == "ready" and done["size"] > 0 and done["made"] and done["reason"] is None
        r = c.get(f"{url}/zip")
    assert r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == f'attachment; filename="{slug}.zip"'
    assert "sandbox" in r.headers["content-security-policy"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = {n.removeprefix(f"{slug}/") for n in z.namelist()}
        assert {"data.h5", "agent/report.md", "trace/audit.jsonl", "trace/steps.csv", "README.md",
                "SHA256SUMS"} <= names
        assert f"by the web interface, for {USER}" in z.read(f"{slug}/README.md").decode()
        assert b'"page.export"' in z.read(f"{slug}/trace/audit.jsonl")     # its own line
        (tmp_path / "data.h5").write_bytes(z.read(f"{slug}/data.h5"))
    import h5py
    with h5py.File(tmp_path / "data.h5") as f:
        assert f.attrs["tiled_uri"] == "http://tiled:8000" and len(f["injections/run_uid"]) == 2
    assert [p.name for p in (page.setup().state_dir / "exports").iterdir()] == [f"{slug}.zip"]


@pytest.mark.parametrize("case", ["run going", "bad table", "no tiled", "tiled down"])
def test_a_refused_export_says_why_and_leaves_the_kept_zip(tmp_path, tiled, case):
    import httpx

    def down(setup):
        raise httpx.ConnectError("connection refused")

    options = {"run going": {"stop": False}, "tiled down": {"opens": down}}.get(case, {})
    page, slug, url = exporting(tmp_path, tiled, **options)
    if case == "no tiled":
        page = Page(tmp_path / "plain")
        slug = start_campaign(page)
        url = f"/api/setups/sim-gc/campaigns/{slug}/export"
    if case == "bad table":
        folder = page.setup().scratch_dir / "campaigns" / slug
        (folder / "peaks.csv").write_text("compound,channel\nmethanol,FID1A\n")
    kept = page.setup().state_dir / "exports" / f"{slug}.zip"
    kept.parent.mkdir()
    kept.write_bytes(b"the last export")
    with page.client() as c:
        c.post(url)
        state = ended(c, url)
    want = {"run going": "still going", "bad table": "don't pass their check: ",
            "no tiled": "the page reaches no Tiled", "tiled down": "Tiled doesn't answer: ConnectError"}[case]
    assert state["state"] == "refused" and want in state["reason"], state
    assert state["size"] == len(b"the last export")          # still there to download
    assert kept.read_bytes() == b"the last export"
    assert [p.name for p in kept.parent.iterdir()] == [kept.name]


def test_past_2_gb_it_asks_naming_the_biggest_files_then_packs_when_asked(tmp_path, tiled, monkeypatch):
    from lab_agent_gate import export

    monkeypatch.setattr(export, "LARGE", 100)
    page, slug, url = exporting(tmp_path, tiled)
    (page.setup().scratch_dir / "campaigns" / slug / "pool.csv").write_bytes(b"x" * 5000)
    with page.client() as c:
        c.post(url)
        state = ended(c, url)
        assert state["state"] == "large" and state["total"] > 5000
        assert state["biggest"][0] == {"path": "agent/pool.csv", "size": 5000}
        assert "the biggest files: agent/pool.csv" in state["reason"]
        assert not (page.setup().state_dir / "exports" / f"{slug}.zip").exists()
        c.post(url, json={"large": True})
        assert ended(c, url)["state"] == "ready"
    assert [x["args"]["large"] for x in export_lines(page)] == [False, True]


def test_a_viewer_exports_reads_the_state_and_downloads(tmp_path, tiled):
    page, slug, url = exporting(tmp_path, tiled)
    with page.client(user="Vic") as c:
        assert c.get(f"{url}/zip").status_code == 404           # no zip yet
        assert c.post(url).json()["by"] == "Vic"
        assert ended(c, url)["state"] == "ready"
        assert c.get(f"{url}/zip").content[:2] == b"PK"
        assert c.get("/api/setups/sim-gc/campaigns/2026-01-01-none/export").status_code == 404
    assert export_lines(page)[0]["args"]["by"] == "Vic"


def test_what_a_build_left_behind_is_removed_when_the_page_starts(page):
    from gc_agent_web.app import create_app

    exports_dir = page.setup().state_dir / "exports"
    (exports_dir / "c1-x1y2.partial").mkdir(parents=True)
    (exports_dir / "c1-x1y2.partial" / "data.h5").write_bytes(b"half")
    (exports_dir / "c1.zip.partial").write_bytes(b"half")
    (exports_dir / "c1.zip").write_bytes(b"whole")
    (exports_dir / "c2").mkdir()                    # the gateway's export-here, for `gc-agent export`
    (exports_dir / "c2" / "data.h5.partial").write_bytes(b"its own")
    create_app(page.settings)                       # the page starting again
    assert sorted(p.name for p in exports_dir.iterdir()) == ["c1.zip", "c2"]
    assert (exports_dir / "c2" / "data.h5.partial").read_bytes() == b"its own"


# --- text that isn't UTF-8, and what a tab gets of a long tool call ------------------------

def test_half_an_emoji_and_a_latin1_file_name_dont_break_the_page(page, folder):
    os.close(os.open(os.fsencode(page.setup().scratch_dir / "campaigns" / folder) + b"/120\xb0C.csv", os.O_CREAT, 0o644))
    with page.client() as c:
        connected(page)
        listed = c.get(f"/api/setups/sim-gc/campaigns/{folder}/files")
        assert listed.status_code == 200 and "120\udcb0C.csv" in [f["path"] for f in listed.json()["files"]]
        with c.websocket_connect("/ws") as ws:
            ws_until(ws, lambda m: m["type"] == "bridge_snapshot" and m["connected"])
            page.bridge().emit({"type": "message_update", "text": "cut \ud83d"})
            assert ws_until(ws, lambda m: m["type"] == "event")["event"]["text"] == "cut \ud83d"


def test_the_snapshot_keeps_a_tools_newest_update_and_nothing_of_a_stopped_pi(page):
    with page.client():
        connected(page)
        link = page.lab.links["sim-gc"]
        page.bridge().emit({"type": "tool_execution_start", "toolCallId": "t1"})
        for n in range(3):
            page.bridge().emit({"type": "tool_execution_update", "toolCallId": "t1", "n": n})
        page.bridge().emit({"type": "tool_execution_update", "toolCallId": "t2", "n": 9})
        wait(lambda: len(link.turn) == 3 and link.turn[-1].get("n") == 9)
        assert [r.get("n") for r in link.turn] == [None, 2, 9]
        page.bridge().emit({"type": "bridge_state", "state": "restarting"})
        wait(lambda: link.bridge["state"] == "restarting")
        assert link.snapshot()["turn"] == [] and link.snapshot()["tools"] == []
