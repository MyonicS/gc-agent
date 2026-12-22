import json
import time

import httpx
import pytest
from starlette.testclient import TestClient

from lab_agent_gate._files import read_jsonl
from lab_agent_gate.llm_proxy import (MAX_LINE, QUIET_S, FailureCounter, ProxyConfig,
                                      UsageReader, build_proxy)

ROUTING = {"order": ["azure/eu"], "allow_fallbacks": False, "zdr": True}
# The proxy's view of models.toml (LLM_PROXY_MODELS).
VIEW = {
    "backends": {"institute": {"url": "https://tunnel.local/tenant/v1", "tls_name": "gate.example.org"},
                 "openrouter": {"url": "https://openrouter.ai/api/v1", "tls_name": ""}},
    "models": {"glm": {"backend": "institute", "id": "zai-org/GLM-5.3-Flash", "routing": None},
               "sol": {"backend": "openrouter", "id": "openai/gpt-6.1-sol", "routing": ROUTING}},
}
KEYS = {"institute": "sk-institute", "openrouter": "sk-or"}


@pytest.fixture
def cfg(tmp_path):
    keys = tmp_path / "keys"
    keys.mkdir()
    for backend, key in KEYS.items():
        (keys / backend).write_text(key + "\n")
    return ProxyConfig.from_view(VIEW, key_dir=keys, log_path=tmp_path / "llm_proxy.jsonl",
                                 flag_path=tmp_path / "LLM_DOWN", fail_n=2)


def make_upstream(handler):
    """An httpx MockTransport standing in for the backends."""
    seen = []

    async def _handle(request: httpx.Request):
        seen.append(request)
        return handler(request)

    return httpx.MockTransport(_handle), seen


def chat(c, model="glm", **extra):
    return c.post("/v1/chat/completions", json={"model": model, "messages": [], **extra})


def test_injects_key_strips_client_auth_and_streams(cfg):
    def handler(req):
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=b"data: {\"choices\":[]}\n\ndata: [DONE]\n\n")

    transport, seen = make_upstream(handler)
    c = TestClient(build_proxy(cfg, transport))
    r = c.post("/v1/chat/completions?x=1", json={"model": "glm", "messages": []},
               headers={"authorization": "Bearer dummy", "x-custom": "keep", "accept-encoding": "identity"})
    assert r.status_code == 200 and b"[DONE]" in r.content
    up = seen[0]
    assert str(up.url) == "https://tunnel.local/tenant/v1/chat/completions?x=1"
    assert up.headers["authorization"] == "Bearer sk-institute"
    assert up.headers["x-custom"] == "keep"
    assert up.headers["accept-encoding"] == "identity"  # no compression negotiated by the proxy
    assert json.loads(up.content) == {"model": "zai-org/GLM-5.3-Flash", "messages": []}
    log = read_jsonl(cfg.log_path)
    assert log[-1]["status"] == 200 and log[-1]["resp_bytes"] > 0 and "content" not in log[-1]
    assert log[-1]["model"] == "glm" and log[-1]["backend"] == "institute"


def test_each_name_goes_to_its_backend_with_its_id_key_tls_name_and_routing(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200, json={}))
    c = TestClient(build_proxy(cfg, transport))
    assert chat(c, "sol", provider={"zdr": False}).status_code == 200
    assert chat(c, "glm").status_code == 200
    sol, glm = seen
    assert str(sol.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert sol.headers["authorization"] == "Bearer sk-or"
    assert "sni_hostname" not in sol.extensions
    assert json.loads(sol.content) == {"model": "openai/gpt-6.1-sol", "messages": [],
                                       "provider": ROUTING}   # the agent's own is replaced
    assert glm.headers["authorization"] == "Bearer sk-institute"
    assert glm.extensions["sni_hostname"] == "gate.example.org"
    assert "provider" not in json.loads(glm.content)


def test_only_pis_own_fields_and_function_tools_are_sent_on(cfg):
    """With curl the agent can write any body, and the proxy adds the key to
    it: OpenRouter's other models, its web search (a plugin or a server tool)
    and its routing are left out, and the log says so."""
    transport, seen = make_upstream(lambda req: httpx.Response(200, json={}))
    c = TestClient(build_proxy(cfg, transport))
    read = {"type": "function", "function": {"name": "read", "parameters": {}}}
    pis = {"stream": True, "stream_options": {"include_usage": True}, "max_tokens": 100,
           "reasoning": {"effort": "high"}, "tools": [read]}
    assert chat(c, "glm", **pis).status_code == 200
    assert chat(c, "glm", **{**pis, "tools": [read, {"type": "openrouter:web_search"}, "web"]},
                models=["openai/gpt-6.1-sol"], route="fallback", plugins=[{"id": "web"}],
                web_search_options={}, provider={"zdr": False}, transforms=[]).status_code == 200
    sent = {"model": "zai-org/GLM-5.3-Flash", "messages": [], **pis}
    assert [json.loads(r.content) for r in seen] == [sent, sent]
    first, second = read_jsonl(cfg.log_path)
    assert "dropped" not in first
    assert second["dropped"] == ["models", "plugins", "provider", "route", "transforms",
                                 "web_search_options", "tools: openrouter:web_search", "tools: ?"]


def test_a_model_not_in_the_file_is_refused_and_never_sent(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_proxy(cfg, transport))
    for name in ("gpt-5", "zai-org/GLM-5.3-Flash"):   # a real id is not a name either
        r = chat(c, name)
        assert r.status_code == 400 and "glm, sol" in r.json()["error"]
    assert seen == []
    assert read_jsonl(cfg.log_path)[-1]["status"] == 400


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b'{"messages": []}', b'{"model": 3}'])
def test_a_body_without_a_model_name_is_refused(cfg, body):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_proxy(cfg, transport))
    r = c.post("/v1/chat/completions", content=body)
    assert r.status_code == 400 and seen == []
    assert read_jsonl(cfg.log_path)[-1]["status"] == 400


def test_only_v1_is_proxied(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_proxy(cfg, transport))
    assert c.get("/models").status_code == 404
    assert c.delete("/v1/models").status_code in (404, 405)  # DELETE is never forwarded
    assert c.get("/health").json()["ok"]
    assert seen == []


@pytest.mark.parametrize("method, path", [
    ("GET", "/v1/%2e%2e/%2e%2e/admin/keys"),   # would resolve to the backend's /admin/keys
    ("GET", "/v1/..%2f..%2fadmin"),
    ("POST", "/v1/embeddings"),
    ("GET", "/v1/chat/completions"),
    ("POST", "/v1/models"),
    ("GET", "/v1/models"),
])
def test_only_chat_completions_is_forwarded(cfg, method, path):
    transport, seen = make_upstream(lambda req: httpx.Response(200))
    c = TestClient(build_proxy(cfg, transport))
    assert c.request(method, path).status_code == 404
    assert seen == []   # no key left the proxy


def test_failure_flag_after_n_consecutive_failures(cfg):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(503, content=b"down")
        return httpx.Response(200, content=b"{}")

    transport, _ = make_upstream(handler)
    c = TestClient(build_proxy(cfg, transport))
    assert chat(c).status_code == 503
    assert not cfg.flag_path.exists()
    assert chat(c).status_code == 503
    assert cfg.flag_path.read_text().strip().endswith(
        "institute: 2 consecutive failures: HTTP 503")
    assert c.get("/health").json()["backends"]["institute"]["consecutive_failures"] == 2
    assert chat(c).status_code == 200
    assert not cfg.flag_path.exists()


@pytest.mark.parametrize("status, why", [
    (401, "HTTP 401 (the key is refused)"),
    (402, "HTTP 402 (no credit left)"),
    (403, "HTTP 403 (refused: the key's rights, or a filter)"),
])
def test_an_answer_pi_does_not_retry_is_flagged_at_once(cfg, status, why):
    answers = iter([httpx.Response(status, content=b"{}"), httpx.Response(200, content=b"{}")])
    transport, _ = make_upstream(lambda req: next(answers))
    c = TestClient(build_proxy(cfg, transport))
    assert chat(c).status_code == status              # the answer itself goes on to pi
    assert cfg.flag_path.read_text().strip().endswith(f"institute: 1 consecutive failures: {why}")
    assert chat(c).status_code == 200                 # credit added: the next call clears it
    assert not cfg.flag_path.exists()


def test_too_many_requests_is_flagged_after_n_in_a_row(cfg):
    transport, _ = make_upstream(lambda req: httpx.Response(429, content=b"{}"))
    c = TestClient(build_proxy(cfg, transport))
    chat(c)
    assert not cfg.flag_path.exists()                 # pi asks again, and often gets through
    chat(c)
    assert cfg.flag_path.read_text().strip().endswith(
        "institute: 2 consecutive failures: HTTP 429 (too many requests)")


def test_a_request_the_backend_finds_wrong_is_no_outage(cfg):
    transport, _ = make_upstream(lambda req: httpx.Response(400, content=b"{}"))
    c = TestClient(build_proxy(cfg, transport))
    for _ in range(3):
        chat(c)
    assert not cfg.flag_path.exists()


def test_failures_are_counted_per_backend(cfg):
    down = {"tunnel.local"}

    def handler(req):
        return httpx.Response(503 if req.url.host in down else 200, content=b"{}")

    transport, _ = make_upstream(handler)
    c = TestClient(build_proxy(cfg, transport))
    chat(c, "glm")
    chat(c, "sol")          # a success on another backend does not clear institute's count
    chat(c, "glm")
    assert [line.split(" ", 1)[1] for line in cfg.flag_path.read_text().splitlines()] == \
        ["institute: 2 consecutive failures: HTTP 503"]
    down.add("openrouter.ai")
    chat(c, "sol")
    chat(c, "sol")
    names = [line.split(" ")[1] for line in cfg.flag_path.read_text().splitlines()]
    assert names == ["institute:", "openrouter:"]
    down.discard("tunnel.local")
    chat(c, "glm")          # institute is back; openrouter still down
    assert [line.split(" ")[1] for line in cfg.flag_path.read_text().splitlines()] == \
        ["openrouter:"]
    health = c.get("/health").json()["backends"]
    assert health == {"institute": {"consecutive_failures": 0},
                      "openrouter": {"consecutive_failures": 2}}


def test_a_flag_from_before_the_start_is_removed(cfg):
    # The counter starts from zero, so nothing would ever clear the old line.
    cfg.flag_path.write_text("2026-11-29T18:53:02+00:00 institute: 24 consecutive failures: HTTP 503\n")
    transport, _ = make_upstream(lambda req: httpx.Response(200, content=b"{}"))
    build_proxy(cfg, transport)
    assert not cfg.flag_path.exists()


def test_the_line_says_since_the_first_failure_in_a_row(tmp_path):
    flag = tmp_path / "LLM_DOWN"
    now = {"t": 1764442382.0}           # 2025-11-29T18:53:02Z
    f = FailureCounter(flag, 2, ["institute"], clock=lambda: now["t"])
    f.fail("institute", "HTTP 503")
    assert not flag.exists()            # nothing written before N failures
    now["t"] += 60
    f.fail("institute", "HTTP 503")
    now["t"] += 60
    f.fail("institute", "HTTP 502")
    assert flag.read_text() == "2025-11-29T18:53:02+00:00 institute: 3 consecutive failures: HTTP 502\n"
    f.ok("institute")
    f.fail("institute", "HTTP 503")           # a new run of failures starts a new since
    f.fail("institute", "HTTP 503")
    assert flag.read_text().startswith("2025-11-29T18:55:02+00:00 institute: 2 ")


def test_a_backend_not_called_for_half_an_hour_leaves_the_flag(tmp_path):
    flag = tmp_path / "LLM_DOWN"
    now = {"t": 1000.0}
    f = FailureCounter(flag, 2, ["institute", "openrouter"], clock=lambda: now["t"])
    f.fail("institute", "HTTP 503")
    f.fail("institute", "HTTP 503")
    assert "institute:" in flag.read_text()
    now["t"] += QUIET_S - 1
    f.ok("openrouter")                  # the agent moved to openrouter
    assert "institute:" in flag.read_text()
    now["t"] += 1
    f.ok("openrouter")
    assert not flag.exists()
    assert f.counts["institute"] == 0         # a new outage needs N failures again


def test_a_quiet_backend_goes_while_another_is_still_down(tmp_path):
    flag = tmp_path / "LLM_DOWN"
    now = {"t": 1000.0}
    f = FailureCounter(flag, 2, ["institute", "openrouter"], clock=lambda: now["t"])
    f.fail("institute", "HTTP 503")
    f.fail("institute", "HTTP 503")
    now["t"] += QUIET_S
    f.fail("openrouter", "HTTP 503")    # checked on a failure too
    assert not flag.exists()
    f.fail("openrouter", "HTTP 503")
    assert [line.split(" ")[1] for line in flag.read_text().splitlines()] == ["openrouter:"]


def test_unreachable_backend_is_502_and_counted(cfg):
    def handler(req):
        raise httpx.ConnectError("no route")

    transport, _ = make_upstream(handler)
    c = TestClient(build_proxy(cfg, transport))
    for _ in range(2):
        assert chat(c).status_code == 502
    assert "institute: 2 consecutive failures: ConnectError" in cfg.flag_path.read_text()
    assert read_jsonl(cfg.log_path)[-1]["error"].startswith("ConnectError")


def test_config_from_env(tmp_path):
    env = {"LLM_PROXY_MODELS": json.dumps(VIEW), "LAB_AGENT_GATE_STATE_DIR": str(tmp_path / "s")}
    p = ProxyConfig.from_env(env)
    assert p.key_dir.as_posix() == "/run/secrets/llm"
    assert p.flag_path == tmp_path / "s" / "llm-proxy" / "LLM_DOWN"
    assert p.models["sol"].routing == ROUTING and p.backends["institute"].tls_name == "gate.example.org"
    assert ProxyConfig.from_env(env | {"LLM_PROXY_KEY_DIR": str(tmp_path)}).key_dir == tmp_path
    with pytest.raises(ValueError, match="LLM_PROXY_MODELS must be set"):
        ProxyConfig.from_env({})
    with pytest.raises(ValueError, match="LLM_PROXY_MODELS is not JSON"):
        ProxyConfig.from_env({"LLM_PROXY_MODELS": "{models"})


@pytest.mark.parametrize("change, message", [
    (lambda v: v.pop("models"), "models"),
    (lambda v: v["models"].clear(), "no models"),
    (lambda v: v["backends"]["institute"].update(url="https://x/api"), "backends.institute: url must end in /v1"),
    (lambda v: v["models"]["glm"].update(backend="azure"), "models.glm: backend 'azure'"),
    (lambda v: v["models"]["glm"].update(id=""), "models.glm: id"),
    (lambda v: v["models"]["sol"].update(routing=["azure"]), "models.sol: routing"),
])
def test_a_bad_view_refuses_to_start(cfg, tmp_path, change, message):
    view = json.loads(json.dumps(VIEW))
    change(view)
    with pytest.raises(ValueError, match=message):
        ProxyConfig.from_view(view, key_dir=cfg.key_dir, log_path=cfg.log_path,
                              flag_path=cfg.flag_path)


@pytest.mark.parametrize("content, message", [(None, "no key file"), ("", "is empty"),
                                              ("\n", "is empty")])
def test_a_missing_or_empty_key_refuses_to_start(cfg, content, message):
    key = cfg.key_dir / "openrouter"
    if content is None:
        key.unlink()
    else:
        key.write_text(content)
    with pytest.raises(ValueError, match=f"{message}"):
        build_proxy(cfg)


# What each campaign costs.
USAGE = {"prompt_tokens": 25257, "completion_tokens": 4, "cost": 0.1389883, "is_byok": False,
         "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 25245}}
LOGGED = {"cost": 0.1389883, "tokens_in": 25257, "tokens_out": 4, "cache_read": 0,
          "cache_write": 25245}
GEN = "gen-1796024064-Abc123"


def sse(*chunks) -> bytes:
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"


def stream_reply(content: bytes, generation=GEN):
    headers = {"content-type": "text/event-stream"}
    if generation:
        headers["x-generation-id"] = generation
    return httpx.Response(200, headers=headers, content=content)


def lines_with(log_path, key, timeout_s=5.0):
    """The log's lines that have `key`, waiting for a lookup that runs in the background."""
    deadline = time.monotonic() + timeout_s
    while True:
        found = [line for line in read_jsonl(log_path) if key in line]
        if found or time.monotonic() > deadline:
            return found
        time.sleep(0.02)


def test_the_campaign_is_logged_and_never_sent_on(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200, json={}))
    c = TestClient(build_proxy(cfg, transport))
    chat_with = lambda value: c.post("/v1/chat/completions", json={"model": "glm", "messages": []},
                                     headers={"x-lab-campaign": value})
    assert chat_with("CO2-hydro_1.v2").status_code == 200
    assert chat_with("../etc").status_code == 200        # not a campaign's name
    assert chat(c).status_code == 200                    # no header: checks, wizards
    assert all("x-lab-campaign" not in req.headers for req in seen)
    assert [line["campaign"] for line in read_jsonl(cfg.log_path)] == ["CO2-hydro_1.v2", None, None]


def test_the_backend_is_always_asked_for_identity(cfg):
    transport, seen = make_upstream(lambda req: httpx.Response(200, json={}))
    c = TestClient(build_proxy(cfg, transport))
    c.post("/v1/chat/completions", json={"model": "glm", "messages": []},
           headers={"accept-encoding": "gzip, deflate, br"})
    assert seen[0].headers["accept-encoding"] == "identity"


def test_a_streamed_replys_cost_and_tokens_are_logged_and_its_bytes_unchanged(cfg):
    content = sse({"id": GEN, "choices": [{"delta": {"content": "OK"}}], "usage": None},
                  {"id": GEN, "choices": [{"delta": {}, "finish_reason": "stop"}], "usage": USAGE})
    transport, seen = make_upstream(lambda req: stream_reply(content))
    c = TestClient(build_proxy(cfg, transport, lookup_waits_s=(0,)))
    r = c.post("/v1/chat/completions", json={"model": "sol", "messages": []},
               headers={"x-lab-campaign": "c1"})
    assert r.content == content
    (line,) = read_jsonl(cfg.log_path)
    assert {k: line[k] for k in LOGGED} == LOGGED
    assert line["generation"] == GEN and line["campaign"] == "c1"
    assert len(seen) == 1             # it had its cost: nothing looked up


def test_a_json_replys_usage_is_logged(cfg):
    transport, _ = make_upstream(lambda req: httpx.Response(
        200, json={"id": GEN, "choices": [], "usage": USAGE}, headers={"x-generation-id": GEN}))
    c = TestClient(build_proxy(cfg, transport))
    chat(c, "sol")
    (line,) = read_jsonl(cfg.log_path)
    assert {k: line[k] for k in LOGGED} == LOGGED


def test_a_gateways_tokens_are_logged_without_a_cost(cfg):
    content = sse({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2}})
    transport, seen = make_upstream(lambda req: stream_reply(content, generation=None))
    c = TestClient(build_proxy(cfg, transport, lookup_waits_s=(0,)))
    chat(c, "glm")
    (line,) = read_jsonl(cfg.log_path)
    assert line["tokens_in"] == 10 and line["tokens_out"] == 2
    assert "cost" not in line and "generation" not in line
    assert len(seen) == 1             # no generation id: nothing looked up


def test_usage_split_across_chunks_and_a_line_too_long_are_read():
    reader = UsageReader("text/event-stream")
    content = sse({"choices": [{"delta": {"content": "x" * (MAX_LINE + 10)}}]},
                  {"choices": [], "usage": USAGE})
    for i in range(0, len(content), 7000):
        reader.feed(content[i:i + 7000])
    reader.finish()
    assert reader.usage == USAGE
    reader = UsageReader("text/event-stream")
    reader.feed(b'data: {"usage": {"cost": 1}}')      # the last line, without its newline
    reader.finish()
    assert reader.usage == {"cost": 1}


def test_a_stopped_reply_is_looked_up_and_its_cost_logged(cfg):
    content = b'data: {"id": "' + GEN.encode() + b'", "choices": [{"delta": {"content": "1"}}]}\n\n'
    answers = iter([httpx.Response(404), httpx.Response(200, json={"data": {"total_cost": 0.0421}})])

    def handler(req):
        if req.method == "GET":
            return next(answers)
        return stream_reply(content)

    transport, seen = make_upstream(handler)
    with TestClient(build_proxy(cfg, transport, lookup_waits_s=(0, 0, 0))) as c:
        c.post("/v1/chat/completions", json={"model": "sol", "messages": []},
               headers={"x-lab-campaign": "c1"})
        (looked,) = lines_with(cfg.log_path, "cost_from")
    reply = read_jsonl(cfg.log_path)[0]
    assert "cost" not in reply and reply["generation"] == GEN
    assert looked["cost"] == 0.0421 and looked["cost_from"] == "generation"
    assert looked["campaign"] == "c1" and looked["model"] == "sol" and looked["generation"] == GEN
    lookup = seen[1]
    assert str(lookup.url) == f"https://openrouter.ai/api/v1/generation?id={GEN}"
    assert lookup.headers["authorization"] == "Bearer sk-or"
    assert len(seen) == 3             # the reply, the 404, the answer


def test_a_lookup_that_never_answers_logs_the_cost_unknown(cfg):
    def handler(req):
        if req.method == "GET":
            return httpx.Response(404)
        return stream_reply(b"data: {}\n\n")

    transport, seen = make_upstream(handler)
    with TestClient(build_proxy(cfg, transport, lookup_waits_s=(0, 0))) as c:
        chat(c, "sol")
        (unknown,) = lines_with(cfg.log_path, "cost_unknown")
    assert unknown["cost_unknown"] is True and unknown["error"] == "HTTP 404"
    assert len(seen) == 3


@pytest.mark.parametrize("generation", ["gen-../../keys", "chatcmpl-123", "gen-" + "a" * 125])
def test_an_id_that_isnt_a_generation_is_not_looked_up(cfg, generation):
    transport, seen = make_upstream(lambda req: stream_reply(b"data: {}\n\n", generation))
    with TestClient(build_proxy(cfg, transport, lookup_waits_s=(0,))) as c:
        chat(c, "sol")
        time.sleep(0.1)
    assert len(seen) == 1
    assert "generation" not in read_jsonl(cfg.log_path)[0]
