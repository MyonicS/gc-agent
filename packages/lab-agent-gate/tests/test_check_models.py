"""`gc-agent check-models`: every model id in models.toml is served by its backend.
The backends are httpx MockTransports."""

import httpx
import pytest

from lab_agent_gate import gc_agent, llm_config
from lab_agent_gate.llm_config import check_models, load

MODELS_TOML = """start = "glm"
[backends.institute]
url = "https://tunnel.local/tenant/v1"
tls_name = "real.example.org"
[backends.openrouter]
url = "https://openrouter.ai/api/v1"
[models.glm]
backend = "institute"
id = "zai-org/GLM-5.3-Flash"
context = 250000
[models.qwen]
backend = "institute"
id = "qwen/Qwen4"
context = 128000
[models.sol]
backend = "openrouter"
id = "openai/gpt-6.1-sol"
context = 272000
"""
KEYS = {"institute": "sk-institute-secret", "openrouter": "sk-or-secret"}


@pytest.fixture
def host(tmp_path):
    keys = tmp_path / "secrets" / "llm"
    keys.mkdir(parents=True)
    for backend, key in KEYS.items():
        (keys / backend).write_text(key + "\n")
    (tmp_path / "models.toml").write_text(MODELS_TOML)
    return load(tmp_path / "models.toml", keys, tmp_path / "roles"), keys


def backends(served: dict[str, object], seen: list | None = None):
    """served: host -> a model list (as the backend's JSON), an exception, or an httpx.Response."""
    def handle(request: httpx.Request):
        if seen is not None:
            seen.append(request)
        answer = served[request.url.host]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json={"object": "list", "data": answer})
    return httpx.MockTransport(handle)


FHI_ALL = [{"id": "zai-org/GLM-5.3-Flash"}, {"id": "qwen/Qwen4"}]
OPENROUTER = [{"id": "openai/gpt-6.1-sol", "context_length": 272000}, {"id": "other/x"}]


def test_all_served_asks_each_backend_once_with_its_key_and_tls_name(host):
    cfg, keys = host
    seen = []
    ok, lines = check_models(cfg, keys, backends({"tunnel.local": FHI_ALL,
                                                  "openrouter.ai": OPENROUTER}, seen))
    assert ok
    assert len(lines) == 3 and all(": ok" in line for line in lines)
    by_host = {r.url.host: r for r in seen}
    assert len(seen) == 2
    assert str(by_host["tunnel.local"].url) == "https://tunnel.local/tenant/v1/models"
    assert by_host["tunnel.local"].headers["authorization"] == "Bearer sk-institute-secret"
    assert by_host["tunnel.local"].extensions["sni_hostname"] == "real.example.org"
    assert by_host["openrouter.ai"].headers["authorization"] == "Bearer sk-or-secret"
    assert "sni_hostname" not in by_host["openrouter.ai"].extensions


def test_a_model_not_served_fails(host):
    cfg, keys = host
    ok, lines = check_models(cfg, keys, backends({"tunnel.local": FHI_ALL[:1],
                                                  "openrouter.ai": OPENROUTER}))
    assert not ok
    (qwen,) = [line for line in lines if line.startswith("qwen ")]
    assert "not served" in qwen and "qwen/Qwen4" in qwen
    assert sum(": ok" in line for line in lines) == 2


@pytest.mark.parametrize("answer, why", [
    (httpx.ConnectError("no route"), "unreachable (ConnectError)"),
    (httpx.Response(401, text="invalid key sk-or-secret, detail"), "HTTP 401"),
    (httpx.Response(200, text="<html>a login page</html>"), "no model list"),
    (httpx.Response(200, json={"models": []}), "no model list"),
])
def test_a_backend_that_gives_no_list_fails_its_models(host, answer, why):
    cfg, keys = host
    ok, lines = check_models(cfg, keys, backends({"tunnel.local": FHI_ALL, "openrouter.ai": answer}))
    assert not ok
    (sol,) = [line for line in lines if line.startswith("sol ")]
    assert f"backend openrouter: {why}" in sol
    text = "\n".join(lines)
    assert "detail" not in text and "login page" not in text   # never a response body


def test_a_context_difference_is_a_warning_not_a_failure(host):
    cfg, keys = host
    institute = [{"id": "zai-org/GLM-5.3-Flash", "max_model_len": 262144}, {"id": "qwen/Qwen4"}]
    ok, lines = check_models(cfg, keys, backends({"tunnel.local": institute,
                                                  "openrouter.ai": OPENROUTER}))
    assert ok
    (glm,) = [line for line in lines if line.startswith("glm ")]
    assert "ok" in glm and "context 250000 in the file, the backend reports 262144 (warning)" in glm
    (sol,) = [line for line in lines if line.startswith("sol ")]
    assert "warning" not in sol and "context 272000" in sol


def test_the_command_prints_lines_never_a_key_and_exits_1_on_a_failure(tmp_path, monkeypatch,
                                                                        capsys):
    config = tmp_path / "config"
    (config / "secrets" / "llm").mkdir(parents=True)
    for backend, key in KEYS.items():
        (config / "secrets" / "llm" / backend).write_text(key + "\n")
    (config / "settings").mkdir()
    (config / "settings" / "models.toml").write_text(MODELS_TOML)
    monkeypatch.setenv("GC_AGENT_LAB", str(config))
    served = {"tunnel.local": FHI_ALL, "openrouter.ai": OPENROUTER}
    real = llm_config.check_models
    monkeypatch.setattr(llm_config, "check_models",
                        lambda cfg, key_dir: real(cfg, key_dir, backends(served)))
    assert gc_agent.main(["check-models"]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 3 and "sk-" not in out

    served["openrouter.ai"] = httpx.Response(500, text="sk-or-secret")
    assert gc_agent.main(["check-models"]) == 1
    out = capsys.readouterr().out
    assert "sk-" not in out and "HTTP 500" in out


def test_the_command_refuses_a_bad_file(tmp_path, monkeypatch):
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setenv("GC_AGENT_LAB", str(config))
    with pytest.raises(SystemExit, match="no .*models.toml"):
        gc_agent.main(["check-models"])
