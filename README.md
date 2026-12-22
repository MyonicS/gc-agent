<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-white.svg">
  <img src="docs/assets/logo.svg" alt="" height="80">
</picture>

# GC-agent

**An LLM agent that develops gas chromatography methods on a real instrument.**

[![Tests](https://github.com/MyonicS/gc-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/MyonicS/gc-agent/actions/workflows/tests.yml)
[![Documentation](https://github.com/MyonicS/gc-agent/actions/workflows/docs.yml/badge.svg)](https://myonics.github.io/gc-agent/)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-006c66)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-006c66)](pyproject.toml)

[Documentation](https://myonics.github.io/gc-agent/) |
[Quickstart](https://myonics.github.io/gc-agent/start/quickstart/) |
[Set it up in your lab](https://myonics.github.io/gc-agent/lab/) |
[For coding agents](docs/lab/agent-brief.md) |
[Safety model](https://myonics.github.io/gc-agent/concepts/safety/) |
[Cite](#citation)

<img src="docs/assets/paper/fig3a-campaign.svg" width="620" alt="Two FID chromatograms of 16 oxygenates in water: the base method takes 40 minutes, the optimised method, found by the agent in 34 injections and 15.3 hours of instrument time, takes 11.2 minutes.">

</div>

You state the goal: which compounds to separate, how fast the method should
be and how much instrument time it may use. The agent plans a campaign, runs
the injections, writes its own peak processing, fits a retention model and
uses it to search for better methods in silico before testing them on the GC.
You approve the plan, the peak assignment and the final method.

## Get started

| You want to | Start here |
|---|---|
| **Try it without a GC** | [Quickstart with a simulator](https://myonics.github.io/gc-agent/start/quickstart/), then [Your first campaign](https://myonics.github.io/gc-agent/start/first-campaign/) |
| **Understand how it works** | [The system](https://myonics.github.io/gc-agent/concepts/overview/) and [the safety model](https://myonics.github.io/gc-agent/concepts/safety/) |
| **Set it up on your own GC** | [The lab guide](https://myonics.github.io/gc-agent/lab/) |
| **Let a coding agent adapt it to your lab** | [The brief for coding agents](docs/lab/agent-brief.md) |

For the last one, clone the repository, open Claude Code, Codex, pi or another
coding agent in it, and tell it for example:

> Read docs/lab/agent-brief.md. I want to connect my GC to GC-agent. Ask me
> what you need to know about the instrument, then propose a plan.

The brief tells the agent which parts to extend, in what order, and what to
leave to you, such as the limits.

## How it works

<img src="docs/assets/paper/fig2a-architecture.svg" width="100%" alt="The architecture: the scientist chats with the agent, which runs in an isolated sandbox. The agent sends plan requests to a safety gateway on the lab server. The gateway checks them against fixed limits, an orchestrator runs tested plans on the GC and the gas flows, and a database keeps all raw data, which the agent can only read. An emergency stop goes from the scientist to the gateway.">

1. **Define.** The agent turns your request into a written specification and
   a plan. Nothing runs before you approve them.
2. **Explore.** A space-filling set of runs covers the allowed settings.
3. **Identify.** The agent assigns every peak and shows you the evidence. Once
   you approve, the processing is locked.
4. **Model and optimise.** A retention model scores thousands of candidate
   methods, the best ones are measured, and the model is refitted.
5. **Validate.** Replicates of the best method and a report. You choose the
   final method.

You follow all of it in the browser or in a terminal chat. Every raw trace is
stored with its method and metadata, and a campaign exports as one zip.

## Try it with a simulator

No GC needed: a simulated on-line GC, fitted to 228 real injections, returns
each run within seconds.

**You need** a Linux PC (or Windows with WSL 2) where your account has uid
1000, [Docker Engine](https://docs.docker.com/engine/install/) 28 or later,
git, [uv](https://docs.astral.sh/uv/) and an
[OpenRouter](https://openrouter.ai) API key.

```bash
# the code and the gc-agent command
git clone https://github.com/MyonicS/gc-agent.git ~/gc-agent && cd ~/gc-agent
mkdir -p ~/.local/bin && ln -s "$PWD/deployment/gc-agent" ~/.local/bin/gc-agent

# the lab folder: settings, keys and data
sudo install -d -o "$USER" /srv/gc-agent
gc-agent init --local-page
gc-agent secret set llm/openrouter      # paste your key

# build and start (the first time takes a while)
gc-agent up sim-gc
```

Open http://localhost:8420, create a campaign and describe your problem, for
example:

> Find the shortest oven program that separates the C2 to C4 hydrocarbons on
> the FID with a resolution of at least 1.2 for every adjacent pair, in bypass
> mode only. Budget: 20 injections.

The simulated runs are free, the model calls are not. Set a credit limit on
your OpenRouter key. The
[quickstart](https://myonics.github.io/gc-agent/start/quickstart/) explains
every step, and
[Choosing a model](https://myonics.github.io/gc-agent/start/models/) how to use
another provider or a self-hosted model.

## Use it in your lab

| Your hardware | What it takes |
|---|---|
| **Agilent GC with OpenLab CDS ChemStation Edition** | supported: [connect it](https://myonics.github.io/gc-agent/lab/agilent-chemstation/) through a bridge macro and file shares |
| **Any other GC** | a small server that speaks [GC-agent's HTTP API](https://myonics.github.io/gc-agent/reference/gc-server-api/), usually on top of the vendor's SDK: [how to](https://myonics.github.io/gc-agent/lab/other-gc/) |
| **Mass flow controllers** | optional, through their vendor's control software over OPC: [gas devices](https://myonics.github.io/gc-agent/lab/gas/) |

You also describe your instrument to the agent and set its limits. The
[lab guide](https://myonics.github.io/gc-agent/lab/) goes through it in order,
and a coding agent can help with the [brief](docs/lab/agent-brief.md).

## What is in this repository

| Folder | |
|---|---|
| [`packages/lab-agent-gate`](packages/lab-agent-gate) | the gateway, the runner, the safety checks, the agent's instructions and the `gc-agent` command |
| [`packages/gc-agent-web`](packages/gc-agent-web) | the web interface |
| [`packages/pi-bridge`](packages/pi-bridge) | runs the agent and connects the chat to it |
| [`packages/gc-automation`](packages/gc-automation) | the GC server for Agilent ChemStation |
| [`packages/gc-sim`](packages/gc-sim) | the simulated GC |
| [`packages/gc-ophyd`](packages/gc-ophyd), [`packages/ophyd-opc-devices`](packages/ophyd-opc-devices) | the GC and the mass flow controllers as Bluesky devices |
| [`packages/gc-dash`](packages/gc-dash) | a read-only dashboard in the terminal |
| [`setups`](setups) | example setups: the simulator, an on-line GC, a liquid-injection GC |
| [`deployment`](deployment) | the Docker images and services |
| [`docs`](docs) | the documentation and the design decisions |

To work on the code:

```bash
uv sync --all-packages
uv run pytest        # no instrument, model or key needed
```

[Develop](https://myonics.github.io/gc-agent/develop/) has the rest, and
[`AGENTS.md`](AGENTS.md) the rules for coding agents.

## Built on

[Bluesky](https://blueskyproject.io/bluesky/) and
[ophyd](https://blueskyproject.io/ophyd/) for plans and devices,
[Tiled](https://blueskyproject.io/tiled/) for data,
[pi](https://github.com/earendil-works/pi) as the agent harness and
[ChromStream](https://github.com/MyonicS/ChromStream) for raw chromatograms.

## Citation

If GC-agent helps your work, please cite the paper. The preprint's link
follows here once it is out.

```bibtex
@article{rejman2026gcagent,
  title   = {Agentic Optimization of Gas Chromatography Methods},
  author  = {Rejman, Sebastian and Thümmler, Laurenz and Geske, Michael and
             Rosowski, Frank and Scheurer, Christoph and Reuter, Karsten and
             Ducci, Gianmarco and Kunkel, Christian},
  year    = {2026},
  note    = {Preprint}
}
```

## Licence

[MIT](LICENSE), except the ChemStation bridge macro `gc_talk.mac`, which is
under CC BY-NC 4.0 for non-commercial use
([`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)).

## Acknowledgements

GC-agent was developed at the Fritz Haber Institute of the Max Planck Society
in Berlin, with BasCat (UniCat BASF JointLab, TU Berlin), as part of the
[ASCEND](https://ascend-project.berlin/) project.

<p align="center">
<a href="https://www.fhi.mpg.de/"><img src="docs/assets/partners/fhi-tile.svg" height="44" alt="Fritz Haber Institute of the Max Planck Society"></a>
&nbsp;
<a href="https://ascend-project.berlin/"><img src="docs/assets/partners/ascend-tile.svg" height="44" alt="ASCEND"></a>
&nbsp;
<a href="https://www.tu.berlin/en/bascat"><img src="docs/assets/partners/bascat-tile.svg" height="44" alt="BasCat, UniCat BASF JointLab"></a>
</p>
