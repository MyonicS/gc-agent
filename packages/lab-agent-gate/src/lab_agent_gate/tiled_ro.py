"""tiled-ro: the agent's read-only way into Tiled (safety doc §4, §5).

Forwards GET and HEAD to Tiled with the ``agent-ro`` key, which the agent never
sees; every other method gets 405 and never reaches Tiled. Two layers, each
enough on its own: this method filter, and the key's scopes (read only).

The agent's Tiled client must still send *some* key, or it tries an
interactive login (tiled/client/constructors.py); it sends PLACEHOLDER_KEY
and this proxy replaces the header. Tiled builds the links in its responses
from X-Forwarded-Host (tiled/server/utils.py), so the proxy sets it to the
host the agent called and every link leads back through the proxy.

On an external Tiled, the lab's, which holds other groups' data too, it
forwards only what lies beneath the setup's node (``TILED_RO_NODE``), and
refuses the rest with 403 (``beneath_node``). Paths are checked, never
rewritten: the agent opens the node itself (``TILED_RO_URL`` is
``.../api/v1/metadata/<node>``), so Tiled's links already lead beneath it.

Configuration (environment):
  TILED_RO_UPSTREAM   Tiled's base URL: http://tiled:8000, the setup's own, or
                      the external server's root (required)
  TILED_RO_NODE       the setup's node on an external Tiled, e.g. gc-agent/bran;
                      empty or unset for the setup's own Tiled
  TILED_RO_KEY_FILE   the agent-ro key file, TILED_API_KEY=<key>
                      (default <secrets>/tiled_ro_key)

Requests are logged by uvicorn's access log (method, path, status), never bodies.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

from .config import load_env_file
from .llm_proxy import HOP_BY_HOP
from .manifest import TILED_NODE

# Letters, digits and underscores only: the client ignores a key that does not
# match r"^Apikey (\w+)$" (tiled/client/context.py) and then asks for a login.
PLACEHOLDER_KEY = "injected_by_tiled_ro"
# Also dropped: the client's cookies (Tiled's CSRF/session cookies mean nothing here).
DROPPED = HOP_BY_HOP | {"cookie"}
# Tiled 0.2.14's routes that read a node, each followed by the node's path
# (tiled/server/router.py); nothing else is forwarded on an external Tiled.
NODE_ROUTES = [route.split("/") for route in (
    "metadata", "search", "distinct", "revisions", "node/full", "container/full",
    "array/full", "array/block", "table/full", "table/partition", "awkward/full",
    "awkward/buffers", "ragged/full", "ragged/block", "asset/bytes", "asset/manifest")]


def beneath_node(path: str, node: str) -> bool:
    """Whether a request's path stays in ``node``: the server's info
    (``api/v1/``, which the client reads first and holds no data), or a node
    route naming ``node`` or something beneath it. Empty, ``.`` and ``..``
    segments are refused, not resolved, as is a doubly encoded one."""
    parts = path.strip("/").split("/")
    if parts == ["api", "v1"]:
        return True
    # A "%" left after decoding was encoded twice: Tiled might decode it again.
    if parts[:2] != ["api", "v1"] or any(p in ("", ".", "..") or "%" in p for p in parts):
        return False
    rest, want = parts[2:], node.split("/")
    for route in NODE_ROUTES:
        if rest[:len(route)] == route:
            return rest[len(route):len(route) + len(want)] == want
    return False


def read_tiled_key(path: Path) -> str:
    """The key from a Tiled key file, ``NAME=<key>`` (the format gc_ophyd/config.py reads)."""
    key = path.read_text().split("=", 1)[-1].strip()
    if not key:
        raise ValueError(f"{path} holds no key")
    return key


def tiled_server(uri: str) -> str:
    """The server's root for a Tiled address, which may name a node
    (``<server>/api/v1/metadata/<node>``: config.tiled_address)."""
    return uri.split("/api/v1", 1)[0].rstrip("/")


def key_expiry(uri: str, key: str, transport: httpx.BaseTransport | None = None) -> str | None:
    """When a Tiled key expires (ISO time), as the key itself can read it:
    Tiled 0.2.14's ``/api/v1/auth/whoami`` gives the key's principal with its
    keys, each with its first eight characters and ``expiration_time``
    (tiled/server/authentication.py, schemas.APIKey). For the lab page's
    month-ahead warning. None when the
    server doesn't say; raises on a refusal or no answer. The key is sent as a
    header only, never logged."""
    with httpx.Client(timeout=10.0, transport=transport) as client:
        r = client.get(f"{tiled_server(uri)}/api/v1/auth/whoami",
                       headers={"Authorization": f"Apikey {key}", "Accept": "application/json"})
        r.raise_for_status()
        principal = r.json() or {}
    for api_key in principal.get("api_keys", []):
        if api_key.get("first_eight") == key[:8]:
            return api_key.get("expiration_time")
    return None


def read_only_client():
    """A read-only Tiled client, in the agent's container: through tiled-ro
    (``TILED_RO_URL``) with the placeholder key, so the agent's code, a
    campaign's companion above all, never holds a key.

    Outside the container it refuses: a setup's own Tiled has no port on the
    host. A reader runs the companion on the campaign's export, where
    ``analysis.injections`` and ``trace`` read ``data.h5``. Without a key the
    client would ask for a login and hang.
    """
    from tiled.client import from_uri

    if not os.environ.get("TILED_RO_URL"):
        raise RuntimeError("no TILED_RO_URL: the read-only Tiled is reached from the agent's "
                           "container. To run a companion elsewhere: gc-agent export <setup> "
                           "<campaign>, then the zip's README.md")
    return from_uri(os.environ["TILED_RO_URL"], api_key=PLACEHOLDER_KEY)


@dataclass
class TiledRoConfig:
    upstream: str
    key_file: Path
    node: str = ""                # an external Tiled: only beneath this node
    timeout_s: float = 300.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "TiledRoConfig":
        e = load_env_file() if env is None else env
        upstream = e.get("TILED_RO_UPSTREAM", "").rstrip("/")
        if not upstream:
            raise ValueError("TILED_RO_UPSTREAM must be set (Tiled's base URL)")
        if e.get("TILED_RO_KEY_FILE"):
            key_file = Path(e["TILED_RO_KEY_FILE"])
        elif e.get("LAB_AGENT_GATE_SECRETS_DIR"):
            key_file = Path(e["LAB_AGENT_GATE_SECRETS_DIR"]) / "tiled_ro_key"
        else:
            raise ValueError("TILED_RO_KEY_FILE or LAB_AGENT_GATE_SECRETS_DIR must be set "
                             "(no default folder)")
        node = e.get("TILED_RO_NODE", "")
        if node and (not TILED_NODE.fullmatch(node)
                     or any(p in ("", ".", "..") for p in node.split("/"))):
            raise ValueError(f"TILED_RO_NODE {node!r} must be names joined by '/'")
        return cls(upstream=upstream, key_file=key_file, node=node)


def build_tiled_ro(cfg: TiledRoConfig, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    key = read_tiled_key(cfg.key_file)
    app = FastAPI(title="lab-agent-gate tiled-ro", docs_url=None, redoc_url=None, openapi_url=None)
    client = httpx.AsyncClient(transport=transport, timeout=cfg.timeout_s)

    @app.api_route("/{path:path}", methods=["GET", "HEAD"])
    async def forward(path: str, request: Request):
        if cfg.node and not beneath_node(path, cfg.node):
            return Response(content=b'{"error":"outside the setup\'s node in Tiled"}', status_code=403,
                            media_type="application/json")
        headers = {k: v for k, v in request.headers.items() if k.lower() not in DROPPED}
        headers["authorization"] = f"Apikey {key}"
        headers["x-forwarded-host"] = request.headers.get("host", "")
        url = f"{cfg.upstream}/{path}"
        if request.url.query:
            url += f"?{request.url.query}"
        try:
            upstream = await client.send(client.build_request(request.method, url, headers=headers),
                                         stream=True)
        except httpx.HTTPError as e:
            return Response(content=f'{{"error":"tiled unreachable: {type(e).__name__}"}}'.encode(),
                            status_code=502, media_type="application/json")
        resp_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_BY_HOP}

        async def body_iter():
            try:
                if upstream.is_stream_consumed:  # non-streaming transports (e.g. mocks)
                    yield upstream.content
                else:
                    async for chunk in upstream.aiter_raw():
                        yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(body_iter(), status_code=upstream.status_code,
                                 headers=resp_headers,
                                 media_type=upstream.headers.get("content-type"))

    @app.api_route("/{path:path}", methods=["POST", "PUT", "PATCH", "DELETE"])
    async def refuse(path: str):
        return Response(content=b'{"error":"tiled-ro is read-only"}', status_code=405,
                        media_type="application/json")

    return app
