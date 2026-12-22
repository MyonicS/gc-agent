---
hide:
  - navigation
  - toc
---

<div class="gca-hero" markdown>

<div class="gca-hero__text" markdown>

# GC-agent

<p class="gca-hero__tagline">An LLM agent that develops gas chromatography methods on a real instrument, safely.</p>

You describe the separation you need. The agent plans the campaign, runs
the injections, writes its own peak processing, fits a retention model and
reports the method. You approve at fixed checkpoints.

<div class="gca-links" markdown>
[Try it on the simulator :octicons-arrow-right-24:](start/quickstart.md)
[Set it up in your lab :octicons-arrow-right-24:](lab/index.md)
[Read the preprint :octicons-arrow-right-24:](#licence-and-citation)
[The code on GitHub :octicons-arrow-right-24:](https://github.com/MyonicS/gc-agent)
</div>

<p class="gca-tags">MIT licence <span>|</span> any LLM <span>|</span> Agilent ChemStation</p>

</div>

<figure class="gca-hero__figure" markdown>
![Two FID chromatograms of 16 oxygenates in water: the base method takes 40 minutes; the optimised method, found by the agent in 34 injections and 15.3 hours of instrument time, takes 11.2 minutes.](assets/paper/fig3a-campaign.svg)
</figure>

</div>

## A new way to develop GC methods

Most laboratories still optimise GC methods by hand: an experienced operator
injects, inspects the chromatogram, changes a setting and injects again.
Automated optimisation, for example Bayesian optimisation, is well
established but rarely adopted. It needs an expert to implement the algorithm
and a scoring function that evaluates every chromatogram reliably.

**With GC-agent, you state the goal and the agent develops the method.** Tell
it which compounds to separate, how fast the method should be and how much
instrument time it may use. It runs the injections, writes its own peak
processing and scoring, and fits a retention model to search thousands of
methods in silico before testing the best ones on your GC. You review the
evidence and approve at fixed checkpoints.

<div class="gca-approaches" markdown>

<figure class="gca-approach gca-approach--old" tabindex="0" markdown>
<p class="gca-approach__label">Until now</p>
![Manual optimisation: an expert sets each method, injects and judges every chromatogram. Algorithmic optimisation: an expert formulates the objective and scorer once, and an optimiser such as Bayesian optimisation closes the loop.](assets/paper/fig1-until-now.svg){ loading=lazy }
</figure>

<figure class="gca-approach gca-approach--new" markdown>
<p class="gca-approach__label">With GC-agent</p>
![Agentic optimisation: the scientist gives goals and constraints; the AI agent, in an isolated sandbox with its analysis and modelling tools, starts injections through a safety gateway, reads the data from the database, and asks the scientist for approval at checkpoints.](assets/paper/fig1-with-gc-agent.svg){ loading=lazy }
</figure>

</div>

## Proven on two kinds of GC

The same agent, on two very different instruments: a lab GC for liquid
samples, and an on-line GC that analyses a reactor's gas, with valves, two
columns and two detectors.

<div class="gca-gcs" markdown>

<div class="gca-gc" markdown>
<p class="gca-gc__kind">Ex situ GC</p>
<p class="gca-gc__task">16 oxygenates in water, liquid injection</p>
<svg class="gca-sketch" viewBox="0 0 360 96" role="img" aria-label="Ex situ GC: a sample vial, the inlet, one column, an FID, and the chromatogram">
<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
<rect x="20" y="42" width="14" height="30" rx="3"/><rect x="17.5" y="35" width="19" height="7" rx="1.5"/>
<path d="M34 58H58"/><rect x="58" y="47" width="26" height="22" rx="3"/>
<path d="M84 58H180"/><ellipse cx="126" cy="45" rx="8" ry="13"/><ellipse cx="132" cy="45" rx="8" ry="13"/><ellipse cx="138" cy="45" rx="8" ry="13"/>
<rect x="180" y="47" width="38" height="22" rx="3"/>
<path d="M218 58H236"/>
<path class="acc" d="M240 58H254L257 36L260 58H276L279 26L282 58H302L305 44L308 58H350"/>
</g>
<g class="lbl"><text x="27" y="88">vial</text><text x="71" y="88">inlet</text><text x="132" y="88">column</text><text x="199" y="62.5" class="in">FID</text><text x="295" y="88">chromatogram</text></g>
</svg>
<figure class="gca-gc__figure" markdown>
![The base method takes 40 minutes; the optimised method separates the same 16 compounds in 11.2 minutes.](assets/paper/fig3a-ex-situ.svg){ loading=lazy }
</figure>
<figure class="gca-gc__figure gca-gc__figure--time" markdown>
![Time to a comparable method: an expert by hand needs 5 to 11 hours hands-on and 12 to 21 hours in total; with a method simulator 3 to 5.5 hours hands-on; with GC-agent the scientist spends 1 to 2 hours, while the agent works alone for about 14 hours.](assets/paper/fig3d-time.svg){ loading=lazy }
</figure>
<div class="gca-stats">
<div class="gca-stat"><span class="gca-stat__value">40 → 11.2 min</span><span class="gca-stat__unit">oven program, −72 %, critical resolution kept (1.73, n = 4)</span></div>
<div class="gca-stat"><span class="gca-stat__value">34</span><span class="gca-stat__unit">injections, 15.3 h of instrument time</span></div>
<div class="gca-stat"><span class="gca-stat__value">1–2 h</span><span class="gca-stat__unit">of the scientist's time; an expert by hand: 5–11 h</span></div>
<div class="gca-stat"><span class="gca-stat__value">$64</span><span class="gca-stat__unit">in model calls</span></div>
</div>
</div>

<div class="gca-gc" markdown>
<p class="gca-gc__kind">On-line GC</p>
<p class="gca-gc__task">Permanent gases and C1–C4 hydrocarbons, from a gas line</p>
<svg class="gca-sketch" viewBox="0 0 360 96" role="img" aria-label="On-line GC: gas from the reactor onto the PLOT Q column, a valve that switches the molsieve column in or bypasses it, then a TCD and an FID">
<g fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
<path d="M4 58H81"/><path d="M14 53L19 58L14 63"/><ellipse cx="46" cy="45" rx="8" ry="13"/><ellipse cx="52" cy="45" rx="8" ry="13"/><ellipse cx="58" cy="45" rx="8" ry="13"/>
<circle class="acc" cx="92" cy="58" r="11"/><path class="acc" d="M81 58Q88 58 88 51M103 58Q96 58 96 65"/>
<path d="M103 58H212"/><ellipse cx="140" cy="45" rx="8" ry="13"/><ellipse cx="146" cy="45" rx="8" ry="13"/><ellipse cx="152" cy="45" rx="8" ry="13"/>
<path d="M92 69V80H192V58" stroke-dasharray="3 3"/>
<rect x="212" y="47" width="36" height="22" rx="3"/>
<path d="M248 58H268"/><rect x="268" y="47" width="36" height="22" rx="3"/>
</g>
<g class="lbl"><text x="10" y="46">gas</text><text x="52" y="24">PLOT Q</text><text x="92" y="40">valve</text><text x="146" y="24">molsieve</text><text x="142" y="93">bypass</text><text x="230" y="62.5" class="in">TCD</text><text x="286" y="62.5" class="in">FID</text></g>
</svg>
<figure class="gca-gc__figure" markdown>
![The base method bypasses the molsieve and leaves Ar, N2 and CO unresolved in 11.97 minutes; the optimised method switches the molsieve in for a timed window and separates all 11 targets in 9.78 minutes.](assets/paper/fig4a-on-line.svg){ loading=lazy }
</figure>
<div class="gca-stats">
<div class="gca-stat"><span class="gca-stat__value">11 of 11</span><span class="gca-stat__unit">targets in one 9.78 min run, at the limit of the installed columns</span></div>
<div class="gca-stat"><span class="gca-stat__value">114</span><span class="gca-stat__unit">injections, 31.1 h of instrument time, within 48 h</span></div>
<div class="gca-stat"><span class="gca-stat__value">2–4 h</span><span class="gca-stat__unit">of the scientist's time; an expert by hand: 7.5–15 h</span></div>
<div class="gca-stat"><span class="gca-stat__value">$125</span><span class="gca-stat__unit">in model calls</span></div>
</div>
</div>

</div>

## Which GCs it runs on

<div class="grid cards gca-grid3" markdown>

-   :material-check-circle-outline:{ .lg .middle } **Agilent, with ChemStation**

    ---

    Supported out of the box: Agilent GCs run by **OpenLab CDS ChemStation
    Edition**, with an autosampler or gas-sampling valves.

    [:octicons-arrow-right-24: Connect an Agilent GC](lab/agilent-chemstation.md)

-   :material-puzzle-outline:{ .lg .middle } **Any other GC, with a small server**

    ---

    Other vendors, and OpenLab CDS 2.x: write a small server for GC-agent's
    HTTP API, usually on top of the vendor's SDK. A coding agent can help.

    [:octicons-arrow-right-24: Connect another GC](lab/other-gc.md)

-   :material-monitor-dashboard:{ .lg .middle } **No GC: the simulator**

    ---

    Try it without hardware: a simulated version of the paper's on-line GC,
    built from its real chromatograms. Runs a full campaign on a Linux PC
    (or Windows with WSL 2).

    [:octicons-arrow-right-24: Try it on the simulator](start/quickstart.md)

</div>

## Work with it in the browser or the terminal

<div class="gca-ui">

<div class="gca-ui__item" markdown>
<svg class="gca-ui__picto" viewBox="0 0 220 132" role="img" aria-label="The web interface: the chat with a run card on the left, a side panel with a chromatogram on the right, and a red emergency stop in the top bar">
<rect x="1.5" y="1.5" width="217" height="129" rx="8" class="frame"/>
<path d="M1.5 20H218.5" class="line"/>
<circle cx="12" cy="11" r="2.6" class="dot"/><circle cx="20" cy="11" r="2.6" class="dot"/><circle cx="28" cy="11" r="2.6" class="dot"/>
<rect x="168" y="6" width="42" height="10" rx="5" class="stop"/>
<path d="M12 32H96M12 39H108M12 46H80" class="text"/>
<rect x="66" y="53" width="58" height="11" rx="5.5" class="you"/>
<rect x="12" y="71" width="112" height="25" rx="4" class="card"/>
<path d="M18 80H70" class="text"/><rect x="18" y="86" width="100" height="4" rx="2" class="track"/><rect x="18" y="86" width="62" height="4" rx="2" class="bar"/>
<rect x="12" y="105" width="112" height="15" rx="7.5" class="line"/>
<path d="M134 20V130.5" class="line"/>
<path d="M142 30H154M160 30H172M178 30H190" class="text"/>
<path d="M142 74H152L155 50L158 74H168L171 42L174 74H186L189 60L192 74H206" class="acc"/>
<path d="M142 88H200M142 95H188M142 102H196M142 109H176" class="text"/>
</svg>
<p class="gca-ui__title">In the browser: custom frontend</p>

Chat with the agent and answer its questions, follow each run live, browse
its documents, figures and chromatograms, approve at checkpoints, and stop
it in two clicks. It is served by the computer GC-agent runs on, the lab PC.
</div>

<div class="gca-ui__item" markdown>
<svg class="gca-ui__picto" viewBox="0 0 220 132" role="img" aria-label="The terminal chat: gc-agent chat, the agent's latest message, and a question waiting for an answer">
<rect x="1.5" y="1.5" width="217" height="129" rx="8" class="frame term"/>
<path d="M1.5 20H218.5" class="line tline"/>
<circle cx="12" cy="11" r="2.6" class="dot"/><circle cx="20" cy="11" r="2.6" class="dot"/><circle cx="28" cy="11" r="2.6" class="dot"/>
<g class="mono">
<text x="12" y="36" class="prompt">$ gc-agent chat liquid-gc</text>
<text x="12" y="54" class="dim">Agent, 14:10</text>
<text x="12" y="66" class="out">Peaks assigned, model fitted.</text>
<text x="12" y="78" class="dim">▸ 4 steps</text>
<text x="12" y="96" class="ask">? Approve the next batch</text>
<text x="12" y="108" class="out">  yes / no / answer…</text>
<text x="12" y="124" class="prompt">&gt;</text>
</g>
</svg>
<p class="gca-ui__title">In the terminal: <code>gc-agent chat</code></p>

The same conversation in a terminal on the lab PC: read along, answer, send
messages, switch the model. Journal notes and the emergency stop work from
the command line too.
</div>

</div>

## How it is built

<figure class="gca-figure" markdown>
![The GC-agent architecture: the scientist talks to the GC-agent through a chat interface; the agent, with its analysis and review subagents, runs in an isolated sandbox without internet, with given knowledge (instrument, strategy, literature summaries) and its own code (peak processing, retention model, report); it talks to a language model, and it sends plan requests to the lab server, where a safety gateway checks every request against fixed limits, an orchestrator (Bluesky) runs tested plans on the GC and the gas flows, and a database (Tiled) keeps all raw data, which the agent reads read-only. An emergency stop goes from the scientist to the gateway. The GC has method limits and the gas flows hardware limits.](assets/paper/fig2a-architecture.svg){ loading=lazy }
<figcaption>The agent works in a sandbox and reaches the instruments only by asking a safety gateway to run pre-defined, tested plans. Red: safety controls outside the agent's reach.</figcaption>
</figure>

<div class="grid cards gca-grid2" markdown>

-   :material-shield-check-outline:{ .lg .middle } **Safe by construction**

    ---

    No internet, no hardware access, no keys in the sandbox. Every request
    is checked against limits the agent can't change; the GC server checks
    every new method again.

    [:octicons-arrow-right-24: The safety model](concepts/safety.md)

-   :material-flask-outline:{ .lg .middle } **A whole campaign, not one step**

    ---

    Specification, space-filling runs, peak assignment, retention models,
    in-silico search, tests and a report, with the scientist's approvals in
    between.

    [:octicons-arrow-right-24: Campaigns and the agent](concepts/campaigns.md)

-   :material-database-outline:{ .lg .middle } **Every raw trace kept**

    ---

    Bluesky runs the plans, Tiled stores every trace with its method and
    metadata; a campaign exports as one zip.

    [:octicons-arrow-right-24: Data](concepts/data.md)

-   :material-file-document-multiple-outline:{ .lg .middle } **Open instructions**

    ---

    Everything the agent is told is plain Markdown: the context file, the
    skills, the instrument's description. Read them in full.

    [:octicons-arrow-right-24: The agent's files](agent-files.md)

</div>

## Where to start

<div class="grid cards gca-grid2" markdown>

-   :material-rocket-launch-outline:{ .lg .middle } **Try it without hardware**

    ---

    The simulated on-line GC, a few commands and an OpenRouter key. Linux,
    or Windows with WSL.

    [:octicons-arrow-right-24: Try it on the simulator](start/quickstart.md)

-   :material-sitemap-outline:{ .lg .middle } **Understand how it works**

    ---

    The parts, the safety model, how a campaign goes, and why it is built
    this way.

    [:octicons-arrow-right-24: The system](concepts/overview.md)

-   :material-tools:{ .lg .middle } **Set it up in your lab**

    ---

    Install the lab PC, connect your GC and gas devices, describe the
    instrument to the agent, set the limits.

    [:octicons-arrow-right-24: Set up in your lab](lab/index.md)

-   :material-robot-happy-outline:{ .lg .middle } **Adapt it with a coding agent**

    ---

    A brief for Claude Code, Codex or pi: the API to implement for your
    GC, the extension points, and what to leave to you.

    [:octicons-arrow-right-24: Brief for a coding agent](lab/agent-brief.md)

</div>

## What you need

- A **Linux PC** with Docker (or Windows with WSL 2, to try it). It runs
  everything: the agent, the gateway, the database and the web interface.
  These pages call it the **lab PC**. It is a separate computer from the one
  that runs your GC's software.
- An **LLM account**. OpenRouter is the default; any OpenAI-compatible
  endpoint works, a vendor's API or a self-hosted model
  ([Choosing a model](start/models.md)).
- For real experiments, a **GC the lab PC can drive**. An Agilent GC with
  OpenLab CDS ChemStation Edition works out of the box
  ([Connect an Agilent GC](lab/agilent-chemstation.md)). Another GC needs a
  small server that speaks GC-agent's HTTP API
  ([Connect another GC](lab/other-gc.md)).

## Built on established open-source tools

<div class="gca-tools">
<a class="gca-tool" href="https://github.com/earendil-works/pi">
<img src="assets/tools/pi.svg" alt="">
<span class="gca-tool__name">pi</span>
<span class="gca-tool__role">The agent harness: the model's loop, its tools and its subagents, in the sandbox.</span>
</a>
<a class="gca-tool" href="https://blueskyproject.io/bluesky/">
<img src="assets/tools/bluesky.svg" alt="">
<span class="gca-tool__name">Bluesky</span>
<span class="gca-tool__role">Runs the experiment plans. Every injection is a Bluesky run, with its method and metadata recorded.</span>
</a>
<a class="gca-tool" href="https://blueskyproject.io/ophyd/">
<img src="assets/tools/ophyd.svg" alt="">
<span class="gca-tool__name">ophyd</span>
<span class="gca-tool__role">Describes the devices, the GC and the gas flows, so that plans can drive them.</span>
</a>
<a class="gca-tool" href="https://blueskyproject.io/tiled/">
<img src="assets/tools/tiled.svg" alt="">
<span class="gca-tool__name">Tiled</span>
<span class="gca-tool__role">Stores every raw trace with its metadata. The agent reads it with a read-only key.</span>
</a>
<a class="gca-tool" href="https://github.com/MyonicS/ChromStream">
<img src="assets/tools/chromstream.svg" alt="">
<span class="gca-tool__name">ChromStream</span>
<span class="gca-tool__role">Reads the vendor's raw chromatograms into one open format, before anything processes them.</span>
</a>
</div>

## Licence and citation

<div class="gca-license" markdown>

**Open source.** GC-agent is under the MIT licence (`LICENSE` in the
[repository](https://github.com/MyonicS/gc-agent)). One file is the exception: the ChemStation bridge macro, adapted from the
Cronin Group's AnalyticalLabware through the Hein Group's pychemstation, is
under CC BY-NC 4.0, for non-commercial use (`THIRD_PARTY_NOTICES.md`).

If GC-agent helps your work, please cite the paper (the preprint's link follows
here once it is out):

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

</div>

## Acknowledgements

<div class="gca-partners">
<a class="gca-partner" href="https://www.fhi.mpg.de/" title="Fritz Haber Institute of the Max Planck Society"><img src="assets/partners/fhi.svg" alt="Fritz Haber Institute of the Max Planck Society"></a>
<a class="gca-partner" href="https://ascend-project.berlin/" title="ASCEND: digital catalysis for a sustainable future"><img src="assets/partners/ascend.svg" alt="ASCEND"></a>
<a class="gca-partner" href="https://www.tu.berlin/en/bascat" title="BasCat, UniCat BASF JointLab, TU Berlin"><img src="assets/partners/bascat.png" alt="BasCat, UniCat BASF JointLab"></a>
</div>

GC-agent was developed at the Fritz Haber Institute of the Max Planck
Society in Berlin, with BasCat (UniCat BASF JointLab, TU Berlin), as part
of the [ASCEND](https://ascend-project.berlin/) project.
