"""LLM reverse proxy: the agent's only route to the models (safety doc §4).

Forwards only ``POST /v1/chat/completions``. The request names a model by its
short name from ``models.toml`` (docs/agentic_GC_multi_model.md); a name not
in the file is refused (400) and never sent, so the agent cannot reach a model
the operator did not list. For a known name the proxy puts in the backend's
model id, the model's routing (OpenRouter's ``provider`` object, replacing the
agent's own) and the backend's key, from a file the agent never sees, and
sends it to that backend. Of the rest of the body only the fields pi sends go
on (``PI_FIELDS``), and only function tools: OpenRouter would otherwise take
other models (``models``) and web search (``plugins``, or a server tool in
``tools``) from a request the agent writes itself. What is left out is logged
(``dropped``), not refused, so a new field in a pi update stops nothing. Responses stream through unchanged. Logs the model
name, backend, sizes and status, never bodies. Counts consecutive failures
per backend and writes a flag file, one line per backend that is down, so the
watchdog can name the cause: at once when the key is refused or the credit is
gone (``REFUSED``). A line goes once its backend answers, or once nothing has
called it for half an hour (``FailureCounter``).

What each campaign costs: pi names the
campaign in ``x-lab-campaign`` (pi_config.py), which is logged and not sent
on. The reply's last ``usage`` (OpenRouter's usage accounting: the last chunk
of a stream, or a JSON body) gives its billed ``cost``, tokens and cache
tokens, logged with the generation's id (OpenRouter's ``X-Generation-Id``).
A reply with a generation id and no cost, one stopped or cut short, is billed
all the same, so its ``total_cost`` is asked of the backend's
``/generation`` afterwards and logged on a second line. Cost isn't a safety
control: the agent could name another campaign, and that is accepted.

Configuration (environment):
  LLM_PROXY_MODELS      the proxy's view of models.toml, one line of JSON
                        (``gc-agent compose-env``; required)
  LLM_PROXY_KEY_DIR     one key file per backend, named after it (default /run/secrets/llm);
                        read once at start, a missing or empty one refuses the start
  LLM_PROXY_LOG         JSONL log path (default <state>/llm-proxy/llm_proxy.jsonl)
  LLM_PROXY_FLAG        flag file written after N consecutive failures of a backend
                        (default <state>/llm-proxy/LLM_DOWN; the gateway reads the same setting)
  LLM_PROXY_FAIL_N      N (default 3)

Both files live in their own directory so the proxy's container is given only
that directory, not the gateway's state.

A backend's ``tls_name`` is the name its certificate is checked against when
its url reaches it through a tunnel under another name. Verification is never off.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

from ._files import append_jsonl, now_iso, now_ts
from .config import load_env_file

# What pi sends (pi-ai 1.5.2, openai-completions.js, buildParams), without its
# routing fields (``provider``, ``providerOptions``): models.toml sets those.
PI_FIELDS = {"model", "messages", "stream", "stream_options", "store", "prompt_cache_key",
             "prompt_cache_retention", "max_tokens", "max_completion_tokens", "temperature",
             "tools", "tool_choice", "tool_stream", "priority", "thinking", "enable_thinking",
             "reasoning", "reasoning_effort", "chat_template_kwargs", "chat_template_args"}

HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer",
              "upgrade", "proxy-authorization", "proxy-authenticate", "host",
              "content-length", "authorization"}

# The only request forwarded: pi's chat completions (its openai-completions
# API). A key must reach no other path on a backend's host, and an encoded
# ".." in a catch-all path would climb out of /v1 (httpx resolves dot segments).
# The proxy's own lookup of a reply's cost goes to one fixed path, /generation.
FORWARDED = {("POST", "chat/completions")}

# The campaign, as pi sends it (pi_config.py) and pi-bridge takes it: one folder name.
CAMPAIGN_HEADER = "x-lab-campaign"
CAMPAIGN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
# OpenRouter's generation id (its API reference, GET /generation: at most 128).
GENERATION = re.compile(r"gen-[0-9A-Za-z-]{1,124}")
# A reply without its cost is asked about after each of these waits (s), until
# the backend has it: OpenRouter's docs don't say how soon a generation is there.
LOOKUP_WAITS_S = (5, 15, 45, 120, 300, 600)
MAX_LINE = 1024 * 1024             # a stream's line longer than this is skipped (usage is small)
MAX_JSON_BODY = 16 * 1024 * 1024   # a JSON body longer than this isn't read for its usage
QUIET_S = 30 * 60                  # a backend down and not called for this long leaves the flag


@dataclass(frozen=True)
class Backend:
    url: str          # ends in /v1
    tls_name: str     # "" : the url's host


@dataclass(frozen=True)
class Route:
    backend: str
    id: str                # the backend's model id
    routing: dict | None   # set as "provider" on every request


@dataclass
class ProxyConfig:
    backends: dict[str, Backend]
    models: dict[str, Route]
    key_dir: Path
    log_path: Path
    flag_path: Path
    fail_n: int = 3
    timeout_s: float = 600.0

    @classmethod
    def from_view(cls, view: dict, **paths) -> "ProxyConfig":
        """From the proxy's view (``llm_config.proxy_view``); a malformed one refuses."""
        if not isinstance(view, dict) or not isinstance(view.get("backends"), dict) \
                or not isinstance(view.get("models"), dict):
            raise ValueError("LLM_PROXY_MODELS must hold the tables backends and models")
        backends = {}
        for name, b in view["backends"].items():
            url = b.get("url") if isinstance(b, dict) else None
            if not isinstance(url, str) or not url.endswith("/v1"):
                raise ValueError(f"LLM_PROXY_MODELS: backends.{name}: url must end in /v1")
            backends[name] = Backend(url=url, tls_name=str(b.get("tls_name") or ""))
        models = {}
        for name, m in view["models"].items():
            if not isinstance(m, dict) or m.get("backend") not in backends:
                raise ValueError(f"LLM_PROXY_MODELS: models.{name}: backend "
                                 f"{m.get('backend') if isinstance(m, dict) else None!r} "
                                 f"is not a backend")
            if not isinstance(m.get("id"), str) or not m["id"]:
                raise ValueError(f"LLM_PROXY_MODELS: models.{name}: id must be a non-empty string")
            if m.get("routing") is not None and not isinstance(m["routing"], dict):
                raise ValueError(f"LLM_PROXY_MODELS: models.{name}: routing must be an object")
            models[name] = Route(backend=m["backend"], id=m["id"], routing=m.get("routing"))
        if not models:
            raise ValueError("LLM_PROXY_MODELS: no models")
        return cls(backends=backends, models=models, **paths)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "ProxyConfig":
        e = load_env_file() if env is None else env
        if not e.get("LLM_PROXY_MODELS"):
            raise ValueError("LLM_PROXY_MODELS must be set (gc-agent compose-env)")
        try:
            view = json.loads(e["LLM_PROXY_MODELS"])
        except ValueError:
            raise ValueError("LLM_PROXY_MODELS is not JSON") from None
        if not e.get("LAB_AGENT_GATE_STATE_DIR"):
            raise ValueError("LAB_AGENT_GATE_STATE_DIR must be set (no default folder)")
        state = Path(e["LAB_AGENT_GATE_STATE_DIR"])
        return cls.from_view(
            view,
            key_dir=Path(e.get("LLM_PROXY_KEY_DIR", "/run/secrets/llm")),
            log_path=Path(e.get("LLM_PROXY_LOG", str(state / "llm-proxy" / "llm_proxy.jsonl"))),
            flag_path=Path(e.get("LLM_PROXY_FLAG", str(state / "llm-proxy" / "LLM_DOWN"))),
            fail_n=int(e.get("LLM_PROXY_FAIL_N", "3")),
        )


# The answers that stop the agent at once, since pi doesn't retry them
# (https://openrouter.ai/docs/api/reference/errors-and-debugging). A 429 pi
# does retry, so it counts like an error of the server.
REFUSED = {401: "the key is refused", 402: "no credit left",
           403: "refused: the key's rights, or a filter"}


class FailureCounter:
    """Consecutive failures per backend. The flag file holds one line per
    backend with N or more, and is gone when there is none.

    A line says since when its backend has failed (the first of the failures
    in a row). It goes when a call to that backend succeeds, or when nothing
    has called that backend for ``QUIET_S``: the agent has moved to another
    backend, and nothing would ever clear it. The check runs on every call,
    to any backend, so while no call is made at all the line stays. A flag
    left from before a start is removed: this counter starts from zero, and
    a backend still down is flagged again after N failures.

    ``at_once``: flagged at the first failure, for the answers pi doesn't
    retry (``REFUSED``): the agent has stopped, so there is no second one.
    """

    def __init__(self, flag_path: Path, n: int, backends, clock=now_ts):
        self.flag_path, self.n, self.clock = flag_path, n, clock
        self.counts = {name: 0 for name in backends}
        self.first: dict[str, str] = {}     # backend -> the first failure in a row (ISO)
        self.last: dict[str, float] = {}    # backend -> its last failure (epoch seconds)
        self.down: dict[str, str] = {}      # backend -> its line in the flag file
        self.flag_path.unlink(missing_ok=True)

    def ok(self, backend: str) -> None:
        self.counts[backend] = 0
        changed = self.down.pop(backend, None) is not None
        if self._forget_quiet() or changed:
            self._write()

    def fail(self, backend: str, reason: str, at_once: bool = False) -> None:
        if self.counts[backend] == 0:
            self.first[backend] = datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(
                timespec="seconds")
        self.counts[backend] += 1
        self.last[backend] = self.clock()
        changed = self._forget_quiet()
        if self.counts[backend] >= self.n or at_once or backend in self.down:
            self.down[backend] = (f"{self.first[backend]} {backend}: {self.counts[backend]} "
                                  f"consecutive failures: {reason}")
            changed = True
        if changed:
            self._write()

    def _forget_quiet(self) -> bool:
        """Drop the lines of backends not called for QUIET_S; True if any went."""
        quiet = [b for b in self.down if self.clock() - self.last[b] >= QUIET_S]
        for b in quiet:
            del self.down[b]
            self.counts[b] = 0
        return bool(quiet)

    def _write(self) -> None:
        if self.down:
            self.flag_path.parent.mkdir(parents=True, exist_ok=True)
            self.flag_path.write_text("".join(line + "\n" for line in self.down.values()))
        else:
            self.flag_path.unlink(missing_ok=True)


def _number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


class UsageReader:
    """The last ``usage`` in a reply, read as its bytes pass to the client: in
    a stream, from its ``data:`` lines that hold one; a JSON body whole, at
    the end."""

    def __init__(self, content_type: str):
        self.stream = content_type.startswith("text/event-stream")
        self.buf = bytearray()
        self.too_long = False     # a stream's line, or a body, too long to read
        self.usage: dict | None = None

    def feed(self, chunk: bytes) -> None:
        if not self.stream:
            if len(self.buf) + len(chunk) > MAX_JSON_BODY:
                self.too_long = True
            if not self.too_long:
                self.buf += chunk
            return
        self.buf += chunk
        *lines, rest = self.buf.split(b"\n")
        self.buf = rest
        for line in lines:
            if self.too_long:     # the end of the line that was too long
                self.too_long = False
            else:
                self._line(bytes(line))
        if len(self.buf) > MAX_LINE:
            self.buf = bytearray()
            self.too_long = True

    def finish(self) -> None:
        if self.stream:
            if not self.too_long:
                self._line(bytes(self.buf))
        elif not self.too_long and self.buf:
            self._take(bytes(self.buf))
        self.buf = bytearray()

    def _line(self, line: bytes) -> None:
        line = line.strip()
        if line.startswith(b"data:") and b'"usage"' in line:
            self._take(line[len(b"data:"):])

    def _take(self, text: bytes) -> None:
        try:
            data = json.loads(text)
        except ValueError:
            return
        if isinstance(data, dict) and isinstance(data.get("usage"), dict):
            self.usage = data["usage"]


def usage_fields(usage: dict | None) -> dict:
    """What the log keeps of a reply's usage: its cost and tokens, the ones
    that are there (OpenRouter's names; other gateways may send no cost)."""
    if not usage:
        return {}
    details = usage.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    found = {"cost": usage.get("cost"), "tokens_in": usage.get("prompt_tokens"),
             "tokens_out": usage.get("completion_tokens"),
             "cache_read": details.get("cached_tokens"),
             "cache_write": details.get("cache_write_tokens")}
    return {key: value for key, value in found.items() if _number(value)}


def _read_keys(cfg: ProxyConfig) -> dict[str, str]:
    keys = {}
    for name in cfg.backends:
        path = cfg.key_dir / name
        if not path.is_file():
            raise ValueError(f"no key file {path} for backend {name}")
        keys[name] = path.read_text().strip()
        if not keys[name]:
            raise ValueError(f"{path} is empty")
    return keys


def _refuse(status: int, error: str) -> Response:
    return Response(content=json.dumps({"error": error}).encode(), status_code=status,
                    media_type="application/json")


def only_pis(payload: dict) -> tuple[dict, list[str]]:
    """The body with only pi's fields and function tools, and what was left out."""
    dropped = sorted(str(k)[:50] for k in payload if k not in PI_FIELDS)
    kept = {k: v for k, v in payload.items() if k in PI_FIELDS}
    if isinstance(kept.get("tools"), list):
        tools, kept["tools"] = kept["tools"], []
        for tool in tools:
            kind = tool.get("type") if isinstance(tool, dict) else None
            if kind == "function":
                kept["tools"].append(tool)
            else:
                dropped.append(f"tools: {str(kind or '?')[:50]}")
        if not kept["tools"] and tools:
            del kept["tools"]
    elif "tools" in kept:
        del kept["tools"]
        dropped.append("tools: ?")
    return kept, dropped[:20]


def build_proxy(cfg: ProxyConfig, transport: httpx.AsyncBaseTransport | None = None,
                lookup_waits_s: tuple[float, ...] = LOOKUP_WAITS_S) -> FastAPI:
    keys = _read_keys(cfg)
    app = FastAPI(title="lab-agent-gate llm-proxy")
    client = httpx.AsyncClient(transport=transport, timeout=cfg.timeout_s)
    failures = FailureCounter(cfg.flag_path, cfg.fail_n, cfg.backends)
    names = ", ".join(sorted(cfg.models))
    lookups: set[asyncio.Task] = set()   # kept until done, so none is collected while it waits

    def log(**fields):
        append_jsonl(cfg.log_path, {"ts": now_iso(), **fields})

    async def look_up_cost(generation: str, where: dict) -> None:
        """A reply's cost from the backend, once it has it; a second log line."""
        backend = cfg.backends[where["backend"]]
        extensions = {"sni_hostname": backend.tls_name} if backend.tls_name else {}
        error = None
        for wait in lookup_waits_s:
            await asyncio.sleep(wait)
            try:
                req = client.build_request(
                    "GET", f"{backend.url}/generation", params={"id": generation},
                    headers={"authorization": f"Bearer {keys[where['backend']]}"},
                    extensions=extensions)
                r = await client.send(req)
            except httpx.HTTPError as e:
                error = type(e).__name__
                continue
            if r.status_code != 200:
                error = f"HTTP {r.status_code}"
                continue
            try:
                cost = r.json()["data"]["total_cost"]
            except (ValueError, KeyError, TypeError):
                cost = None
            if _number(cost):
                log(**where, generation=generation, cost=cost, cost_from="generation")
                return
            error = "no total_cost in the answer"
        log(**where, generation=generation, cost_unknown=True, error=error)

    @app.get("/health")
    async def health():
        return {"ok": True, "backends": {name: {"consecutive_failures": n}
                                         for name, n in failures.counts.items()}}

    @app.api_route("/v1/{path:path}", methods=["GET", "POST"])
    async def forward(path: str, request: Request):
        if (request.method, path) not in FORWARDED:
            log(path=path[:200], method=request.method, status=404, error="not forwarded")
            return _refuse(404, "not forwarded")
        body = await request.body()
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("model"), str):
            log(path=path, method=request.method, req_bytes=len(body), status=400,
                error="not a JSON object with a model name")
            return _refuse(400, "the request body must be a JSON object with a model name")
        name = payload["model"]
        route = cfg.models.get(name)
        if route is None:
            log(path=path, method=request.method, req_bytes=len(body), status=400,
                model=name[:100], error="unknown model")
            return _refuse(400, f"unknown model {name[:100]!r}; the models are: {names}")
        backend = cfg.backends[route.backend]
        payload, dropped = only_pis(payload)
        payload["model"] = route.id
        if route.routing is not None:
            payload["provider"] = route.routing
        body = json.dumps(payload).encode()
        campaign = request.headers.get(CAMPAIGN_HEADER)
        if campaign is not None and not CAMPAIGN.fullmatch(campaign):
            campaign = None
        headers = {k: v for k, v in request.headers.items()
                   if k.lower() not in HOP_BY_HOP and k.lower() != CAMPAIGN_HEADER}
        headers["authorization"] = f"Bearer {keys[route.backend]}"
        # No compression, so the reply's usage can be read as it passes; every
        # client takes identity, and the bytes go on to it unchanged.
        headers["accept-encoding"] = "identity"
        url = f"{backend.url}/{path}"
        if request.url.query:
            url += f"?{request.url.query}"
        # httpcore's "sni_hostname" extension: sent as SNI and checked against the certificate.
        extensions = {"sni_hostname": backend.tls_name} if backend.tls_name else {}
        where = {"path": path, "method": request.method, "model": name, "backend": route.backend,
                 "campaign": campaign, **({"dropped": dropped} if dropped else {})}
        try:
            upstream_req = client.build_request(request.method, url, headers=headers, content=body,
                                                extensions=extensions)
            upstream = await client.send(upstream_req, stream=True)
        except httpx.HTTPError as e:
            failures.fail(route.backend, type(e).__name__)
            log(**where, req_bytes=len(body), status=502, error=repr(e))
            return _refuse(502, f"backend {route.backend} unreachable")
        status = upstream.status_code
        if status in REFUSED:
            failures.fail(route.backend, f"HTTP {status} ({REFUSED[status]})", at_once=True)
        elif status == 429:
            failures.fail(route.backend, "HTTP 429 (too many requests)")
        elif status >= 500:
            failures.fail(route.backend, f"HTTP {status}")
        else:
            failures.ok(route.backend)
        resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_BY_HOP}
        sizes = {"n": 0}
        reader = UsageReader(upstream.headers.get("content-type", ""))
        generation = upstream.headers.get("x-generation-id")
        if generation is not None and not GENERATION.fullmatch(generation):
            generation = None

        async def body_iter():
            try:
                if upstream.is_stream_consumed:  # non-streaming transports (e.g. mocks)
                    sizes["n"] += len(upstream.content)
                    reader.feed(upstream.content)
                    yield upstream.content
                else:
                    async for chunk in upstream.aiter_raw():
                        sizes["n"] += len(chunk)
                        reader.feed(chunk)
                        yield chunk
            finally:
                # logged before the await: a stopped reply is the one to look up
                reader.finish()
                found = usage_fields(reader.usage)
                log(**where, req_bytes=len(body), status=upstream.status_code,
                    resp_bytes=sizes["n"], **({"generation": generation} if generation else {}),
                    **found)
                if upstream.status_code == 200 and generation and "cost" not in found:
                    task = asyncio.create_task(look_up_cost(generation, where))
                    lookups.add(task)
                    task.add_done_callback(lookups.discard)
                await upstream.aclose()

        return StreamingResponse(body_iter(), status_code=upstream.status_code,
                                 headers=resp_headers,
                                 media_type=upstream.headers.get("content-type"))

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    async def refuse(path: str):
        return _refuse(404, "only /v1/* is proxied")

    return app
