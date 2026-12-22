"""What each package's wheel holds: the
images install our packages from wheels, so a wheel is what reaches a
container. Built with `uv build` from a clean copy of the working tree (as a
dev build's context), offline; no Docker."""

import os
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

from lab_agent_gate import images

REPO = Path(__file__).resolve().parents[3]
# Never in a wheel: tests and docs, and gc-sim's fit, notebooks and scripts
# (Bran's earlier campaigns; docs/agent/safety.md §6, §11).
NEVER = ("tests/", "docs/", "notebooks/", "fit/", "scripts/", "test/")


@pytest.fixture(scope="module")
def wheels(tmp_path_factory) -> dict[str, list[str]]:
    """Each package's wheel: its file names, by distribution name."""
    src = tmp_path_factory.mktemp("src")
    out = tmp_path_factory.mktemp("wheels")
    with open(src / "context.tar", "wb") as f:
        images.write_context(images.Code(None), f, REPO)
    subprocess.run(["tar", "-xf", "context.tar"], cwd=src, check=True)
    env = {**os.environ, "UV_OFFLINE": "1", "UV_NO_PROGRESS": "1"}
    subprocess.run(["uv", "build", "--all-packages", "--wheel", "--out-dir", str(out)],
                   cwd=src, env=env, check=True, capture_output=True)
    return {w.name.split("-")[0].replace("_", "-"): zipfile.ZipFile(w).namelist()
            for w in out.glob("*.whl")}


def test_every_workspace_member_has_a_wheel(wheels):
    members = tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["uv"]["workspace"]["members"]
    assert set(wheels) == {Path(m).name for m in members}


def test_no_wheel_holds_tests_docs_or_gc_sims_fit(wheels):
    for name, files in wheels.items():
        for f in files:
            assert not any(part in f for part in NEVER), (name, f)


def test_the_agents_instructions_are_lab_agent_gates_package_data(wheels):
    files = set(wheels["lab-agent-gate"])
    base = "lab_agent_gate/agent-instructions/"
    for f in ("AGENTS.md", "INCIDENTS.md", "roles/analyst.md", "roles/reviewer.md",
              "skills/method-development/SKILL.md", "devices/gc.md", "tools/tiled.md"):
        assert base + f in files, f
    assert {"lab_agent_gate/templates/lab.yaml", "lab_agent_gate/templates/models.toml"} <= files


def test_gc_sims_config_and_templates_are_its_package_data(wheels):
    files = wheels["gc-sim"]
    assert "gc_sim/config/bran.yaml" in files
    assert any(f.startswith("gc_sim/methods/Automation_0003.M/") for f in files)


def test_every_file_in_a_packages_module_is_in_its_wheel(wheels):
    """A data file a package reads at run time is in its wheel: every file
    tracked in its module's folder (setuptools takes only what package-data
    names)."""
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True,
                             check=True).stdout.splitlines()
    for name, files in wheels.items():
        modules = {f.split("/")[0] for f in files if "/" in f and ".dist-info/" not in f}
        for module in modules:
            for root in (f"packages/{name}/src/{module}/", f"packages/{name}/{module}/"):
                expected = {t.removeprefix(root.rsplit(module, 1)[0]) for t in tracked if t.startswith(root)}
                assert expected <= set(files), (name, sorted(expected - set(files))[:5])
