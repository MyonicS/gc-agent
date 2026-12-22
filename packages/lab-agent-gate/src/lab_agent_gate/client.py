"""Python client for the gateway, over a unix socket (or any httpx transport)."""

from __future__ import annotations

import httpx


class GatewayError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(f"{status} {code}: {detail}")
        self.status, self.code, self.detail = status, code, detail


class GatewayClient:
    def __init__(self, sock: str | None = None, *, transport: httpx.BaseTransport | None = None,
                 timeout_s: float = 30.0):
        if transport is None:
            if sock is None:
                raise ValueError("sock or transport is required")
            transport = httpx.HTTPTransport(uds=sock)
        self._c = httpx.Client(transport=transport, base_url="http://gateway", timeout=timeout_s)

    @classmethod
    def from_http_client(cls, http_client: httpx.Client) -> "GatewayClient":
        """Wrap an existing httpx.Client (tests: starlette's TestClient)."""
        self = cls.__new__(cls)
        self._c = http_client
        return self

    def close(self) -> None:
        self._c.close()

    def _call(self, method: str, path: str, **kw):
        r = self._c.request(method, path, **kw)
        if r.status_code >= 400:
            code, detail = "error", r.text
            try:
                d = r.json().get("detail")
                if isinstance(d, dict):
                    code, detail = d.get("error", "error"), d.get("detail", r.text)
            except ValueError:
                pass
            if r.status_code in (404, 405) and code == "error":
                code = "not_on_this_socket"
                detail = f"{method} {path} is not available on this socket"
            raise GatewayError(r.status_code, code, detail)
        return r.json()

    # agent routes
    def health(self):
        return self._call("GET", "/health")

    def kill_status(self):
        return self._call("GET", "/kill")

    def journal_append(self, campaign, author, text):
        return self._call("POST", "/journal", json={"campaign": campaign, "author": author,
                                                     "text": text})

    def journal_tail(self, campaign, n=30):
        return self._call("GET", "/journal", params={"campaign": campaign, "tail": n})

    def status(self, campaign):
        return self._call("GET", "/status", params={"campaign": campaign})

    def devices(self):
        return self._call("GET", "/devices")

    def audit(self, n=50):
        return self._call("GET", "/audit", params={"tail": n})

    def inspect_runs(self, limit=20):
        return self._call("GET", "/inspect/runs", params={"limit": limit})

    def inspect_trace(self, run_uid, channel, row_key=None):
        return self._call("POST", "/inspect/trace",
                          json={"run_uid": run_uid, "channel": channel, "row_key": row_key})

    def plan_run(self, name, config_path):
        return self._call("POST", f"/plan/{name}", json={"config_path": config_path})

    def plan_list(self):
        return self._call("GET", "/plans")

    def plan_describe(self, name):
        return self._call("GET", f"/plans/{name}")

    def plan_status(self):
        return self._call("GET", "/plan/status")

    def notify_question(self, campaign, mode, question, tool_call_id=None):
        """*question*: {header, question, options: [{label, description?}], recommended?}."""
        return self._call("POST", "/notify/question",
                          json={"campaign": campaign, "mode": mode, **question,
                                **({"tool_call_id": tool_call_id} if tool_call_id else {})})

    def plan_stop(self):
        return self._call("POST", "/plan/stop", json={})

    def method_list(self):
        return self._call("GET", "/methods")

    def method_limits(self):
        return self._call("GET", "/limits")

    def method_show(self, name):
        return self._call("GET", f"/methods/{name}")

    def method_create(self, config_path):
        return self._call("POST", "/methods", json={"config_path": config_path})
