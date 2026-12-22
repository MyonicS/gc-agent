"""Who is asking, and whether they may.

- **The name comes only from `Remote-User`**, which Caddy sets on every
  request (and removes from any request that brings its own). The backend
  listens only on a socket that only Caddy reaches, so the header can't be
  faked. A request without it is refused (401). There is no cookie and no
  session of our own: a login service added later fills the same header.
- **`require(request, role)` is the one rights check.** Every action calls
  it; a table-driven test fails a new route that doesn't.
- **Host and origin** (`Guard`): every request's `Host` must be the page's,
  and every request that changes something, and the WebSocket's opening
  request, must carry an `Origin` equal to the page's. That is what stops
  another website open in the same browser from using the tunnel, and a
  name that resolves to 127.0.0.1 (DNS rebinding) from reading the page.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from fastapi import HTTPException, Request
from starlette.types import ASGIApp, Receive, Scope, Send

from lab_agent_gate.journal import short_name

from .settings import ROLES, Settings

SAFE_METHODS = {"GET", "HEAD"}


@dataclass(frozen=True)
class Person:
    name: str
    role: str


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value.decode("latin-1")
    return None


class Guard:
    """ASGI middleware: Host, Origin and the presence of `Remote-User`, for
    every HTTP request and WebSocket, before any route runs. `GET /health`
    (the container's health check, `gc-agent-web ping`) is answered here once
    the Host is right, before the rest: "ok", and nothing of users or
    setups."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if self.health_check(scope):
            return await answer(send, 200, b"text/plain", b"ok")
        problem = self.problem(scope)
        if problem is None:
            return await self.app(scope, receive, send)
        status, reason = problem
        if scope["type"] == "websocket":
            # closing before accepting: the server answers the upgrade with 403
            await send({"type": "websocket.close", "code": 1008, "reason": reason})
            return
        await answer(send, status, b"application/json", json.dumps({"error": reason}).encode())

    def health_check(self, scope: Scope) -> bool:
        """`GET /health` with the page's own Host."""
        return (scope["type"] == "http" and scope.get("method") == "GET" and scope.get("path") == HEALTH
                and _header(scope, b"host") == self.settings.host)

    def problem(self, scope: Scope) -> tuple[int, str] | None:
        """(status, why) for a request refused here, or None."""
        if _header(scope, b"host") != self.settings.host:
            return 403, "wrong host"
        changes = scope["type"] == "websocket" or scope.get("method", "GET") not in SAFE_METHODS
        if changes and _header(scope, b"origin") != self.settings.origin:
            return 403, "wrong origin"
        name = _header(scope, b"remote-user")
        if not name:
            return 401, "no Remote-User: the page is reached only through its front door"
        return None


HEALTH = "/health"


async def answer(send: Send, status: int, content_type: bytes, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", content_type), (b"content-length", str(len(body)).encode()),
                            (b"cross-origin-resource-policy", b"same-origin")]})
    await send({"type": "http.response.body", "body": body})


def person(request: Request) -> Person:
    """Who asks: the name from `Remote-User` and the role it has. A name that
    isn't a short name, or that the page doesn't know, is refused."""
    name = request.headers.get("remote-user")
    if not name or not short_name(name):
        raise HTTPException(401, "no usable Remote-User")
    role = request.app.state.settings.role_of(name)
    if role is None:
        raise HTTPException(403, f"{name} has no role on this page")
    return Person(name, role)


def require(request: Request, role: str) -> Person:
    """The one rights check: the person asking, if their role is `role` or
    higher; 403 otherwise."""
    who = person(request)
    if ROLES.index(who.role) < ROLES.index(role):
        raise HTTPException(403, f"{who.name} is {who.role}; this needs {role}")
    return who


def viewer(request: Request) -> Person:
    return require(request, "viewer")


def operator(request: Request) -> Person:
    return require(request, "operator")


def admin(request: Request) -> Person:
    return require(request, "admin")
