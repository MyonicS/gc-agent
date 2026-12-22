# Choosing a model

GC-agent works with any language model behind an OpenAI-compatible chat
completions endpoint. This page explains how the agent reaches its models,
every key of `models.toml`, a full working file for
[OpenRouter](https://openrouter.ai) (the recommended start), how to add other
providers or a self-hosted model, how to check them, what campaigns cost,
and what the paper learned about small open-weight models.

## How the agent reaches a model

The agent never holds an API key and never talks to a provider directly.

```mermaid
flowchart LR
    subgraph sandbox["The agent's container: no network, no keys"]
        pi["pi, the agent's harness<br/>knows only short names:<br/>glm, opus"]
    end
    proxy["<b>llm-proxy</b><br/>knows what each name means;<br/>holds the keys"]
    or["OpenRouter"]
    self["a self-hosted server,<br/>or another provider"]

    pi -- "model: glm" --> proxy
    proxy -- "z-ai/glm-5.4<br/>+ the key, + routing" --> or
    proxy -- "the server's model id<br/>+ its key" --> self
```

- **`models.toml`** lists the **backends** (endpoints, each with a key) and
  the **models**, each under a **short name** of your choice (`glm`,
  `opus`). It is one file for the whole lab, in `/srv/gc-agent/settings/`.
- **The model proxy (`llm-proxy`)** is the agent's only way out of its
  container. It takes a request naming a short name, puts in the backend's
  real model id, the routing and the key, and sends it on. **A name that
  isn't in the file is refused** and never sent. It forwards one kind of
  request only, `POST /v1/chat/completions`.
- **pi**, the agent's harness, sees the short names and what it must know
  about each (context size, images, thinking), never an address, a model id
  or a key.

The keys live in `/srv/gc-agent/secrets/llm/<backend>`, one file per
backend, readable by your account only.

## The recommended start: OpenRouter

[OpenRouter](https://openrouter.ai) is one account and one key for many
providers' models, and it reports what each call cost, which GC-agent
records per campaign. It is the default: `gc-agent init` writes this
`models.toml` (with comments): an open-weight model as the lab's default, the
paper's model as the alternative, and a small one for technical checks:

```toml
start = "glm"               # the model a new campaign starts on
test = "glm-flash"          # the model for technical checks

[roles]                     # the model of each kind of subagent
analyst = "glm"
reviewer = "glm"

[backends.openrouter]       # its key: gc-agent secret set llm/openrouter
url = "https://openrouter.ai/api/v1"

[models.glm]
backend = "openrouter"
id = "z-ai/glm-5.4"         # OpenRouter's id of the model
context = 200000            # tokens of context pi may use
images = true               # the agent looks at its own plots
thinking = "high"           # reasoning effort
label = "GLM-5.4"           # how the page names it

[models.opus]               # the paper's model
backend = "openrouter"
id = "anthropic/claude-opus-5.5"
context = 200000
images = true
thinking = "high"
cache = "5m"                # prompt caching, for a Claude model: cheaper long chats
label = "Opus 5.5"

[models.glm-flash]
backend = "openrouter"
id = "z-ai/glm-5.3-flash"
context = 200000
images = true
label = "GLM-5.3-flash"
```

Then:

```bash
gc-agent secret set llm/openrouter          # the key, typed without echo
gc-agent check-models                       # each model: served or not
gc-agent up sim-gc                          # starts with these models
```

After any change to the file: commit it
(`git -C /srv/gc-agent/settings commit -am "Models: ..."`), then
`gc-agent up` puts it into effect.

On the page, a new campaign starts on `glm`, the lab's default; the picker
also offers `opus`, and `glm-flash`, marked as the test model. `check-models`
warns that OpenRouter reports a longer context (about 1,000,000 tokens) than
the file's 200000: that is on purpose, a shorter context keeps each call
cheaper.

## The keys of `models.toml`

`gc-agent up` refuses a file it can't load and names the entry and what is
wrong. Unknown keys are refused too, so a typo never goes unnoticed. Names
(of backends, models and roles) are lowercase letters, digits and `-`.

### The top level

| Key | Required | What it is |
|---|---|---|
| `start` | yes | the model a new campaign starts on: the lab's default, preselected on the new-campaign page |
| `test` | no | the model for checks and trials: the end-to-end check (`deployment/e2e.sh`) runs on it, and the page offers it for "a check or a trial". A chat on the test model runs its subagents on the test model too, so a trial never reaches another model. Without `test`, the end-to-end check needs a model named for it and never falls back to `start` |
| `[roles]` | no, but name both | the model of each kind of subagent (below) |
| `[backends.<name>]` | yes | one table per endpoint |
| `[models.<name>]` | yes | one table per model; the table's name is the model's short name |

### `[roles]`: the subagents' models

The agent hands work to **subagents**: separate model sessions with a fresh
context and a narrow task, which return only their result. There are two
kinds:

| Role | What it does |
|---|---|
| `analyst` | long analyses: getting a script or a fit to work, the same analysis over many runs, a proposal over many chromatograms |
| `reviewer` | checks the agent's work before you see it: the spec and plan, the peak assignment, the model and batch selection, the final report |

Each role takes one model name from the file. A role without a model is not
offered to the agent at all, and its instructions count on both, so name
both; the agent's own model is a good choice. The agent never picks a
subagent's model itself.

### `[backends.<name>]`

| Key | Required | What it is |
|---|---|---|
| `url` | yes | the endpoint, ending in `/v1` (`https://openrouter.ai/api/v1`) |
| `tls_name` | no | the name the server's certificate is checked against, when `url` reaches it through a tunnel under another name. Certificates are always checked |

The key is the file `secrets/llm/<name>`, set with
`gc-agent secret set llm/<name>`. The backend's name in `models.toml` is the
name of its key: `[backends.openrouter]` needs `llm/openrouter`.

### `[models.<name>]`

| Key | Required | What it is |
|---|---|---|
| `backend` | yes | a backend's name from the same file |
| `id` | yes | the model's id at the backend, as its `GET /v1/models` lists it (`anthropic/claude-opus-5.5`) |
| `context` | yes | the context window pi may use, in tokens. Required because backends don't report it reliably. Smaller than the model's real window is safe (pi compacts earlier); larger is not |
| `images` | no, default `false` | the model takes images. The agent looks at its own plots (peak assignment, chromatograms); without images pi drops them and says so. Set `true` wherever the model supports it |
| `thinking` | no | the reasoning effort a chat starts at: `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`. Without it, no reasoning setting is sent and the model thinks by its own default. Sent in OpenRouter's format (`reasoning.effort`) |
| `max_tokens` | no, default 65536 | the longest answer per call, reasoning included. pi lowers it to what is left of the context window |
| `cache` | no | prompt caching for a Claude model (an id starting with `anthropic/`): `5m` or `1h`, how long the cache lasts. Refused for any other id |
| `routing` | no | OpenRouter's provider routing for this model (below) |
| `label` | no | how the page names the model, up to 40 characters ("Opus 5.5"). The short name stays what the journal, `/model` and the records use |

!!! tip "Caching makes long chats cheaper"
    A campaign's chat grows long, and each call sends it again. With
    `cache`, pi marks the system prompt, the tool definitions and the latest
    message as cache breakpoints, and the provider bills the cached part at a fraction
    of the input price. `1h` costs more to write than `5m` but survives
    longer pauses, such as the wait for a run on a real GC. On the simulator
    runs are instant, so `5m` is enough.

### OpenRouter's routing

OpenRouter serves many models from several providers. `routing` is
OpenRouter's provider preferences object, which the proxy sets on every
request for that model, replacing anything the agent sent. For example, to
keep one model on providers that retain no data, in a fixed order, without
falling back to others:

```toml
[models.opus]
backend = "openrouter"
id = "anthropic/claude-opus-5.5"
context = 200000
images = true
routing = { order = ["anthropic"], allow_fallbacks = false, zdr = true }
```

The fields are OpenRouter's; its documentation on
[provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)
lists them all.

## Other endpoints and self-hosted models

Any server with an OpenAI-compatible `POST /v1/chat/completions` works as
a backend: another provider's API, an institute's gateway, or a model you
host yourself (vLLM, for example). It must support streamed answers and
tool calls (function calling), since the agent does all its work through
tools. A server on the lab PC itself is untested.

```toml
[backends.local]                    # its key: gc-agent secret set llm/local
url = "http://192.0.2.20:8000/v1"

[models.local-model]
backend = "local"
id = "the-model-id-the-server-lists"
context = 128000
images = false
max_tokens = 16384
```

- **A key is always required.** For a server without one, set any
  non-empty value with `gc-agent secret set llm/local`.
- **The proxy must reach the server.** The proxy runs in a container on the
  lab PC, so a server that listens only on the lab PC's `127.0.0.1` is out
  of its reach; give it an address on the lab network.
- **`thinking`** is sent in OpenRouter's format. Leave it out for a server
  that doesn't take it.
- **`max_tokens`**: for a model with a small window, lower it well below
  `context`, or a long answer leaves little room for the chat.
- **Cost** is counted only for backends that report it the way OpenRouter
  does (below). Calls to other backends show no cost.

Several backends can stand side by side in one file, each model on its own.

## Checking the models

```bash
gc-agent check-models
```

asks each backend for its model list (`GET /v1/models`, with the key) and
prints one line per model: `ok`, `not served` (no such id at the backend),
or why the backend gave no list (`HTTP 401` is a wrong key). When the
backend reports a context length (OpenRouter and vLLM do) that differs from
the file's, the line says so as a warning. It sends no prompt and costs
nothing. `gc-agent doctor <setup>` runs the same check among its lines.

## Changing models

- **A setting:** edit `models.toml`, commit, `gc-agent up`. Nothing changes
  until `up`: the services run on a copy of the settings that `up` put into
  effect. A change of settings alone takes seconds; `up` is refused while a
  plan runs.
- **A key:** `gc-agent secret set llm/<backend>` writes the new key. The
  proxy reads the keys when it starts, so restart it, best while the agent
  is idle: `gc-agent compose <setup> restart llm-proxy`. Each setup has its
  own proxy: restart each one.
- **In a chat:** the model picker in the message box (or `/model`) switches
  between the models in the file, from the agent's next turn. Every switch
  is journaled with who made it, since the model is part of what made the
  result. A new chat keeps its chat's model.

## What it costs

- **The proxy records the cost of every reply.** OpenRouter sends with each
  reply what it billed; the proxy logs it with the campaign's name. For a
  reply that was stopped or cut short, which is billed all the same, it
  asks OpenRouter for the cost afterwards.
- **The page shows the active campaign's cost** on the setup page, under
  "Active campaign:", subagents and context compaction included.
- **The export** of a campaign holds `steps.csv`: one row per message, with
  its tokens and billed cost.
- **The paper's campaigns**, on Opus 5.5 at high effort through OpenRouter:
  $64 for 16 oxygenated compounds on a liquid-injection GC (34
  injections, 15.3 instrument hours), and $125 for permanent gases and
  C1 to C4 hydrocarbons on the on-line GC (114 injections, 31.1 instrument
  hours).
- **The simulator saves the waiting, not the model's work.** Expect a
  campaign on `sim-gc` to cost about as much as the same campaign on the
  instrument.

!!! tip "Keep trials cheap"
    Set a credit limit on your OpenRouter key, try a small problem first,
    and use the `test` model to check that everything runs.
## Which model?

The paper's campaigns ran on **Opus 5.5 with high reasoning effort**. The
system was first developed and tested with **GLM 5.3 Flash**, a small
open-weight model, self-hosted (Supplementary Note S2 of the paper):

- It was enough for simple work: starting injections, simple analyses.
- It failed at the hard part, assigning many peaks across many
  chromatograms: it got stuck in loops until its context window was full.
  Tuning the instructions turned into whack-a-mole with new problems.
- Frontier models got the peak assignments right on the first try.
- With a smaller model the campaign can still reach a better method, but
  the way there is messier and needs far more of you, such as peak tables
  labelled by hand.

**The default is GLM-5.4**, a larger model with open weights: anyone can
host it, and through OpenRouter it costs about a third of Opus 5.5 per input
token and a fifth per output token (December 2026). In a small benchmark of
the hard part, assigning peaks in real chromatograms, one attempt per model,
it scored 0.98 out of 1, close to Opus 5.5 (0.99); GLM 5.3 Flash scored 0.24.

!!! warning "No full campaign has been run on GLM-5.4 yet"
    The benchmark covers one task, not a campaign. Try the model on the
    simulator before you trust it with your GC, and check its peak
    assignments with care. For what the paper did, use Opus 5.5.

So: GLM-5.4 or a frontier model for campaigns, a small model only as the
`test` model, to check that everything runs. The choice is a line in
`models.toml`; nothing else in GC-agent depends on it.

## Why the proxy refuses unknown names

Anything the agent can name, it can reach. pi's own configuration sits in
the agent's writable folder, and the agent could call the proxy directly
with any model name. So the list of allowed models lives outside the
agent's reach, in `models.toml`, and the proxy enforces it: the agent can
switch only between the models you listed, and can't reach another model
on a listed backend. The keys stay out of the agent's container. Adding a
model is an edit, a commit and `up`.
[ADR-0016](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0016-the-proxy-owns-the-model-list.md)
records the decision and the alternatives (pi's own providers with keys in
the container, a proxy per backend, LiteLLM).

## See also

- [lab.yaml and models.toml](../reference/settings.md): the reference.
- [Try it on the simulator](quickstart.md): a working `models.toml` in one
  step.
- [The safety model](../concepts/safety.md): why the agent has no keys and
  no network.
