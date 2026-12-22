"""pi's command line in the agent container."""

import asyncio
import json
from pathlib import Path

import pytest

from lab_agent_gate.cli import setup_docs
from pi_bridge.pi import container_command, pi_argv, run_as_given

AS_AGENT = ["setpriv", "--reuid=agent", "--regid=agent", "--init-groups", "--inh-caps=-all"]
# into /scratch as the agent, not as root: root here can't enter a folder the
# agent closed (no CAP_DAC_OVERRIDE)
IN_SCRATCH = ["env", "-C", "/scratch"]
SKILLS = "/opt/gc-agent/agent-instructions/skills"
DEPLOYMENT = Path(__file__).resolve().parents[3] / "deployment"


def test_pi_argv_is_the_entrypoints_plus_rpc_mode():
    # deployment/entrypoint.sh at a59b8ca, for sim-gc: the skills and
    # strategies it gave pi in tmux, now with --mode rpc
    strategies = [f"{SKILLS}/strategy-standard", f"{SKILLS}/strategy-valves"]
    assert pi_argv("camp-1", "sim-gc", strategies) == [
        *AS_AGENT, *IN_SCRATCH, "pi", "--session-dir", "/scratch/sessions/camp-1", "-c", "--no-skills",
        "--skill", "/setups/sim-gc/gc",
        "--skill", f"{SKILLS}/method-development",
        "--skill", f"{SKILLS}/strategy-standard",
        "--skill", f"{SKILLS}/strategy-valves",
        "--skill", f"{SKILLS}/gc-retention-models",
        "--skill", f"{SKILLS}/gc-resolution",
        "--skill", f"{SKILLS}/gc-scoring",
        "--skill", f"{SKILLS}/gc-experiment-design",
        "--mode", "rpc"]


async def test_each_start_prepares_pi_as_the_agent_then_reads_the_strategies():
    calls = []
    TEST_SETUPS = Path(__file__).resolve().parents[3] / "packages/lab-agent-gate/tests/setups"

    docs = setup_docs("sim-gc", TEST_SETUPS)   # the real setup's, from this repo

    async def run(argv, env):
        calls.append((argv, env))
        return json.dumps(docs) if "setup-docs" in argv else ""

    cmd = await container_command("camp-1", "sim-gc", {"PATH": "/bin", "LAB_AGENT_GATE_MODELS": "m"}, run=run)
    assert [argv for argv, _ in calls] == [
        [*AS_AGENT, *IN_SCRATCH, "/opt/gc-agent/deployment/prepare_pi.sh"],
        [*AS_AGENT, *IN_SCRATCH, "lab-agent-gate", "setup-docs", "sim-gc", "--setups-dir", "/setups"]]
    for _, env in calls + [(None, cmd.env)]:
        assert env["LAB_AGENT_GATE_CAMPAIGN"] == "camp-1"
        assert env["LAB_AGENT_GATE_CAMPAIGN_DIR"] == "/scratch/campaigns/camp-1"
        assert env["PI_CACHE_RETENTION"] == "long"
        assert env["LAB_AGENT_GATE_MODELS"] == "m"
    assert cmd.argv == pi_argv("camp-1", "sim-gc", docs["strategies"])
    assert cmd.cwd == "/"
    # root here has no CAP_KILL: pi's group is signalled as the agent
    assert cmd.signal_as == AS_AGENT


async def test_the_preparation_starts_in_the_root_folder(monkeypatch):
    seen = {}

    async def exec_(*argv, **kw):
        seen["cwd"] = kw["cwd"]
        raise OSError("not run")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_)
    with pytest.raises(OSError):
        await run_as_given(["true"], {})
    assert seen["cwd"] == "/"


@pytest.mark.parametrize("campaign, instrument", [
    ("../x", "sim-gc"), ("", "sim-gc"), (".hidden", "sim-gc"), ("a/b", "sim-gc"),
    ("camp", "Sim_GC"), ("camp", "../bran"), ("camp", "")])
async def test_names_that_are_not_folder_names_are_refused(campaign, instrument):
    async def run(argv, env):
        raise AssertionError("nothing may run")

    with pytest.raises(ValueError):
        await container_command(campaign, instrument, {}, run=run)


@pytest.mark.parametrize("script", ["acceptance.sh", "e2e.sh"])
def test_the_deployment_scripts_act_as_pi_starts_the_agents_commands(script):
    # `exec --user agent` hands the process the container's group_add, the
    # bridge's clients' group 1100, which pi and its commands never have
    # (--init-groups): the acceptance checks then test someone who isn't the
    # agent. As root, dropped as pi.py drops.
    code = "\n".join(line for line in (DEPLOYMENT / script).read_text().splitlines()
                     if not line.lstrip().startswith("#"))
    words = code.replace("\\\n", " ").split()
    assert "--user" not in words and "-u" not in words
    line = " ".join(words)
    assert " exec --workdir / " in line
    assert f" agent {' '.join([*AS_AGENT, *IN_SCRATCH])} " in line
