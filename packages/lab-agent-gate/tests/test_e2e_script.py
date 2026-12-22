"""The e2e check's model: E2E_MODEL, else models.toml's `test`, else refused
(e2e/run_e2e.sh). Run with stand-ins for pi and lab-agent-gate that record
how they were called: no model is called."""

import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "e2e" / "run_e2e.sh"


@pytest.fixture
def bin_dir(tmp_path):
    """`pi` and `lab-agent-gate` that write their arguments to calls.log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("pi", "lab-agent-gate"):
        stub = bin_dir / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{tmp_path}/calls.log"\n')
        stub.chmod(0o755)
    return bin_dir


def run_e2e(tmp_path, bin_dir, view: dict, **env) -> tuple[subprocess.CompletedProcess, str]:
    full = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path),
            "LAB_AGENT_GATE_SOCK": "/nowhere/agent.sock",
            "LAB_AGENT_GATE_MODELS": json.dumps(view), "E2E_DIR": str(tmp_path / "work"), **env}
    result = subprocess.run(["bash", str(SCRIPT)], env=full, capture_output=True, text=True, timeout=60)
    log = tmp_path / "calls.log"
    return result, log.read_text() if log.exists() else ""


VIEW = {"start": "opus", "roles": {}, "models": {"opus": {}, "glm": {}}}


def test_without_a_test_model_or_e2e_model_nothing_runs(tmp_path, bin_dir):
    result, calls = run_e2e(tmp_path, bin_dir, {**VIEW, "test": None})
    assert result.returncode != 0
    assert "test" in result.stderr and "E2E_MODEL" in result.stderr
    assert "pi " not in calls          # never the start model by default


def test_the_test_model_is_used(tmp_path, bin_dir):
    _, calls = run_e2e(tmp_path, bin_dir, {**VIEW, "test": "glm"})
    assert "--model lab/glm " in calls


def test_e2e_model_wins_over_the_test_model(tmp_path, bin_dir):
    _, calls = run_e2e(tmp_path, bin_dir, {**VIEW, "test": "glm"}, E2E_MODEL="opus")
    assert "--model lab/opus " in calls
