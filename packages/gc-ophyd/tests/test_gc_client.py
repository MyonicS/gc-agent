"""HTTPGCClient.get_method_parameters() -- the production half of

GCDetector.set_method()'s guard + parameter-recording (one request doubles as
existence check: None means "doesn't exist"). ReplayGCClient's known_methods/
method_parameters (test_device_method.py) exercise the same
GCDetector.set_method() contract without a real server; this covers the HTTP
translation itself via httpx.MockTransport.
"""

from __future__ import annotations

import json

import httpx
import pytest

from gc_ophyd.gc_client import HTTPGCClient


def make_client(handler, method_dir: str | None = None) -> HTTPGCClient:
    return HTTPGCClient(
        base_url="http://gc-pc:8000",
        method="TEMPLATE",
        data_dir=r"C:\cs_data\1\Data",
        experiment_name="exp",
        method_dir=method_dir,
        transport=httpx.MockTransport(handler),
    )


def test_get_method_parameters_returns_body_on_200():
    expected = {"oven": {"initial_temp_c": 40}, "valve_events": []}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/methods/PRES_2_5/parameters"
        return httpx.Response(200, json={"parameters": expected})

    client = make_client(handler)
    assert client.get_method_parameters("PRES_2_5") == expected


def test_get_method_parameters_none_on_404():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "not found"})

    client = make_client(handler)
    assert client.get_method_parameters("PRES_2_5") is None


def test_get_method_parameters_raises_on_other_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"detail": "boom"})

    client = make_client(handler)
    with pytest.raises(httpx.HTTPStatusError):
        client.get_method_parameters("PRES_2_5")


def test_get_method_parameters_sends_configured_method_dir():
    """Regression for the 2026-08 PRES_1_5_inlet1 incident: a method created

    in a subdirectory (.../Methods/Automation) was reported as not existing
    because the lookup queried the server's default directory instead.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["method_dir"] == "C:/cs_data/1/Methods/Automation"
        return httpx.Response(200, json={"parameters": {}})

    client = make_client(handler, method_dir="C:/cs_data/1/Methods/Automation")
    assert client.get_method_parameters("PRES_1_5_inlet1") == {}


def test_get_method_parameters_omits_method_dir_when_unset():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "method_dir" not in request.url.params
        return httpx.Response(200, json={"parameters": {}})

    client = make_client(handler)
    assert client.get_method_parameters("TEMPLATE") == {}


def test_start_sends_configured_method_dir():
    """Regression for the 2026-08-21 DOE incident: /run carried no method_dir,

    so the server's LoadMethod resolved through ChemStation's live _MethPath$
    (the library root) while set_method's lookup used .../Methods/Automation.
    The methods were found and recorded but never loaded, and 54 injections ran
    the previously loaded method. The lookup and the load must name the same
    directory.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/run"
        assert json.loads(request.content)["method_dir"] == "C:/cs_data/1/Methods/Automation"
        return httpx.Response(200, json={"run_id": "r1", "phase": "starting"})

    client = make_client(handler, method_dir="C:/cs_data/1/Methods/Automation")
    assert client.start("label") == "r1"


def test_start_sends_null_method_dir_when_unset():
    """Unset means "let the server's own default apply", not "omit the key"."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["method_dir"] is None
        return httpx.Response(200, json={"run_id": "r1", "phase": "starting"})

    client = make_client(handler)
    assert client.start("label") == "r1"


# -- autosampler vial (gc-automation NEW_GC.md) ------------------------------------


def test_start_sends_the_vial_and_accepts_the_echo():
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["vial"] == 2
        return httpx.Response(200, json={"run_id": "r1", "phase": "starting", "vial": 2})

    client = make_client(handler)
    client.vial = 2
    assert client.start("label") == "r1"


def test_start_omits_the_vial_when_unset():
    """Unset means the key is left out: the GC has no autosampler."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert "vial" not in json.loads(request.content)
        return httpx.Response(200, json={"run_id": "r1", "phase": "starting"})

    assert make_client(handler).start("label") == "r1"


def test_start_stops_the_run_when_the_server_ignores_the_vial():
    """A server older than gc-automation 0.3 drops the field and would inject
    from whatever vial ChemStation still has selected."""
    stopped = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/run":
            return httpx.Response(200, json={"run_id": "r1", "phase": "starting"})
        stopped.append(request.url.path)
        return httpx.Response(200, json={"run_id": "r1", "phase": "stopped"})

    client = make_client(handler)
    client.vial = 3
    with pytest.raises(RuntimeError, match="did not confirm vial 3"):
        client.start("label")
    assert stopped == ["/runs/r1/stop"]


# -- ready(): the GC can take the next run (gc-automation 0.7) -------------------------


@pytest.mark.parametrize("busy, ready", [(True, False), (False, True)])
def test_ready_is_the_servers_busy_flag(busy, ready):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"ok": True, "busy": busy, "status": "finishing" if busy else "PRERUN"})

    assert make_client(handler).ready() is ready


def test_ready_raises_when_the_server_does_not_answer():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "share not mounted"})

    with pytest.raises(httpx.HTTPStatusError):
        make_client(handler).ready()


def test_replay_is_not_ready_while_the_oven_cools():
    import time

    from gc_ophyd.gc_client import ReplayGCClient

    client = ReplayGCClient("unused.D", run_seconds=0.0, settle_seconds=0.2)
    assert client.ready() is True
    run_id = client.start("inj0001")
    assert client.poll(run_id)["phase"] == "done"
    assert client.ready() is False
    time.sleep(0.25)
    assert client.ready() is True
