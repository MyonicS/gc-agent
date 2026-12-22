# `lab.yaml` and `models.toml`

Two files hold the settings shared by every setup in a lab:
`settings/lab.yaml` (the page, the notifier, the message rates) and
`settings/models.toml` (the LLM backends and the models the agent may use).
Both are loaded strictly: an unknown key, a missing required key or a value
of the wrong kind refuses the whole file, naming the file, the key and what
is wrong. This page lists every key. A setup's own file, `setup.yaml`, is on
[its own page](setup-yaml.md); choosing models is explained in
[Models](../start/models.md).

## How a change takes effect

Both files live in the settings repository, `settings/` in the
[lab folder](lab-folder.md). `gc-agent init` writes commented templates.
A saved edit changes nothing that runs:

```bash
$EDITOR /srv/gc-agent/settings/models.toml
git -C /srv/gc-agent/settings commit -am "Another model"
gc-agent up                       # checks the files, then puts them into effect
```

`gc-agent up` refuses a file that doesn't load and settings that aren't
committed (unless `--dev`). The services read the copy `up` saved
([ADR-0023](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0023-settings-take-effect-by-switching-to-a-saved-copy.md)).
The page shows each file and marks those changed since the last `up`.

---

## `lab.yaml`

Three sections, each required. Nothing else is allowed at the top level.

| Key | Type | Required | Default | What it does |
|---|---|---|---|---|
| `page.url` | URL | yes | | The web interface as the operator opens it, `http(s)://host[:port]`: the link in a question's message, and the `Host` every request to the page must carry. Kept as browsers send it: in lower case, without `:80` for `http` or `:443` for `https`. Through the usual SSH tunnel: `http://localhost:8420`. |
| `page.user` | name | yes | | The one user the page knows; whoever reaches the page (the tunnel, or the local port) acts as this user. Letters, digits and `._-`, at most 64. |
| `page.local_port` | port, 1024 to 65535 | no | not set | Also serve the page on this PC's `127.0.0.1` at this port, for a browser on the same PC (the simulator on a laptop). `page.url` must then be `http://localhost:<port>` (or `http://127.0.0.1:<port>`). Every account on the PC that reaches the port acts as `page.user`. Not set: the page has no port, only the tunnel's socket. `gc-agent init --local-page` sets it to 8420. |
| `page.edit_settings` | bool | no | `false` | Lets the page edit the settings files. The page saves; people still commit and run `gc-agent up`. A prototype ([ADR-0024](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0024-settings-edited-in-the-page-committed-and-applied-at-the-lab-pc.md)). |
| `notifier.kind` | `none` or `mattermost` | yes | | Where the agent's questions and the alerts go. |
| `notifier.url` | URL | with `mattermost` | | The Mattermost server, `http(s)://host[:port]`. The bot's token is the secret `mattermost_bot_token`; messages go to the setup's `operator`. |
| `rates.questions_per_hour` | whole number, 1 or more | yes | | At most this many questions an hour, per setup. |
| `rates.alerts_per_hour` | whole number, 1 or more | yes | | At most this many alerts an hour, per setup. |

**The loader refuses:**

- a missing file (`gc-agent init` makes one), a file that isn't YAML, or
  one that isn't a mapping;
- an unknown key at the top or in a section (the message lists the allowed
  ones);
- a missing section, or a section that isn't a mapping;
- `page.url` or `notifier.url` with a path, query, fragment, user name or
  password, a port that isn't a number, or a scheme other than `http` or
  `https`;
- `page.user` with other characters;
- `notifier.kind` empty or `null` (YAML reads `null` as nothing: write
  `none`) or anything but `none` and `mattermost`;
- `notifier.url` missing with `mattermost`, or present with `none`;
- `page.local_port` that isn't a whole number from 1024 to 65535, or with
  a `page.url` other than `http://localhost:<port>` or
  `http://127.0.0.1:<port>` at the same port;
- `page.edit_settings` that isn't `true` or `false`;
- a rate that isn't a whole number of at least 1 (`true` is not a number
  here);
- a key named like an old environment variable (`GC_AGENT_PAGE_URL`,
  `LAB_AGENT_GATE_NOTIFIER`, `CODE_REF` and others): the message says where
  that setting lives now.

### Example

```yaml
page:
  url: http://localhost:8420    # as you open it through the SSH tunnel
  user: operator                # the one user the page knows
  # edit_settings: true         # the page may edit these files (a prototype)

notifier:
  kind: none                    # or mattermost, with url and the secret mattermost_bot_token
  # url: https://mattermost.example.org:443

rates:
  questions_per_hour: 10
  alerts_per_hour: 30
```

---

## `models.toml`

The agent knows models only by short names. `llm-proxy`, the agent's only
route to a model, knows what each name means (the backend, its URL and key,
the backend's model id, the routing) and refuses any other name
([ADR-0016](https://github.com/MyonicS/gc-agent/blob/main/docs/architecture/adr/0016-the-proxy-owns-the-model-list.md)).
The agent's container never sees a URL, a model id or a key. The file is
the same for every setup.

Any backend that speaks the OpenAI chat completions API (`POST
<url>/chat/completions`, `GET <url>/models`) can serve. OpenRouter is the
simplest start; a local vLLM server works the same way.

### Top level

| Key | Type | Required | What it does |
|---|---|---|---|
| `start` | model name | yes | The model a new campaign starts on (preselected on the page): the one production campaigns use. |
| `test` | model name | no | The model checks run on (`deployment/e2e.sh`, the end-to-end checks). Without it, `e2e.sh` needs `E2E_MODEL` and never falls back to `start`. A chat on this model also runs its subagents on it. |
| `roles` | table | no | Each kind of subagent and its model: `analyst` (the `analyze` tool) and `reviewer` (the `review` tool). A kind not listed is not offered to the agent. |
| `backends` | table of tables | yes | The backends, by short name. |
| `models` | table of tables | yes, at least one | The models, by short name. |

### `[backends.<name>]`

`<name>` is lowercase letters, digits and `-`. The backend's API key is the
secret `llm/<name>` (`gc-agent secret set llm/<name>`), the file
`secrets/llm/<name>`.

| Key | Type | Required | What it does |
|---|---|---|---|
| `url` | string | yes | The backend's API root; must end in `/v1`. |
| `tls_name` | string | no | Only when the URL reaches the backend through a tunnel under another name: the name its TLS certificate is checked against. Verification is never off. |

### `[models.<name>]`

`<name>` is lowercase letters, digits and `-`: the name pi shows, the
journal records and the page offers when a campaign starts.

| Key | Type | Required | Default | What it does |
|---|---|---|---|---|
| `backend` | backend name | yes | | The backend that serves it. |
| `id` | string | yes | | The backend's id for the model (for OpenRouter, such as `anthropic/...`). |
| `context` | whole number | yes | | Its context window in tokens. Required because backends don't report it reliably; `check-models` warns when a backend reports another value. |
| `images` | bool | no | `false` | Whether it reads images. With `true`, pi's read tool sends image files (plots) to it; without, pi drops the image and says so. |
| `max_tokens` | whole number | no | 65536 | The longest answer per call, reasoning included. pi lowers it to what is left of the context window. |
| `thinking` | `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` | no | not set | How hard it reasons. pi sends it as OpenRouter's `reasoning.effort` and starts the model at that level. Not set: no reasoning field is sent and the model uses its own default. |
| `routing` | table | no | not set | OpenRouter's `provider` object, which the proxy puts on every request to this model (replacing anything the agent sent). For pinning providers or refusing data collection. |
| `cache` | `5m` or `1h` | no | not set | Prompt caching for a Claude model (its `id` must start with `anthropic/`): pi marks the system prompt, the last tool and the last message as cache breakpoints. `1h` asks for the longer cache. |
| `label` | string, 1 to 40 characters | no | its short name | How the page names it. |

**The loader refuses:**

- a missing file or one that isn't TOML;
- an unknown key at any level, or a missing required one;
- a backend or model name with other characters than `a-z`, `0-9`, `-`;
- a backend `url` that doesn't end in `/v1`, a `tls_name` that isn't a
  string;
- a backend whose key file `secrets/llm/<backend>` is missing or empty
  (the loader checks the file exists; it never reads it);
- a model whose `backend` isn't in the file, an empty `id`, a `context` or
  `max_tokens` that isn't a positive whole number, `images` that isn't a
  bool, a `thinking` or `cache` value not in the list, a `routing` that
  isn't a table, `cache` on a model whose `id` doesn't start with
  `anthropic/`, a `label` that is empty or longer than 40 characters;
- no models;
- a `start` or `test` that isn't a model in the file;
- a role without an instructions file (`agent-instructions/roles/<role>.md`
  in the code: `analyst` and `reviewer` exist), or a role whose model isn't
  in the file.

`gc-agent check-models` goes further: it asks each backend whether it
serves each `id` ([command](command.md#check-models)).

### Example: OpenRouter

The file `gc-agent init` writes, without its comments: one backend,
OpenRouter; an open-weight model for campaigns and the subagents, the paper's
model as the alternative, and a small one for technical checks.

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


!!! tip "Finding model ids"
    OpenRouter lists its models and their ids at
    `https://openrouter.ai/models`; `gc-agent check-models` tells you
    whether each `id` in the file is served and whether its context length
    matches.

Then:

```bash
gc-agent secret set llm/openrouter     # paste the OpenRouter API key; not echoed
git -C /srv/gc-agent/settings commit -am "Models on OpenRouter"
gc-agent check-models                  # every id served?
gc-agent up
```


### Example: a second backend

A local or institutional server that speaks the same API sits beside
OpenRouter as a second backend:

```toml
[backends.local]          # key: secrets/llm/local
url = "https://llm.example.org/v1"
# tls_name = "llm.example.org"   # only when the url goes through a tunnel

[models.local-model]
backend = "local"
id = "<the server's model id>"
context = 128000
```

## Where else these values go

| Value | Who gets it |
|---|---|
| `models.toml`'s backends, ids, routing | `llm-proxy` only (`LLM_PROXY_MODELS`, one line of JSON). |
| `models.toml`'s names, `context`, `images`, `max_tokens`, `thinking`, `cache`, `start`, `test`, `roles` | The agent's container (`LAB_AGENT_GATE_MODELS`), from which `lab-agent-gate pi-config` writes pi's `models.json` and `settings.json` at each pi start. |
| `models.toml`'s names, labels, thinking levels, backends by name | The page, for choosing a campaign's model and saying which backend is down. Never a URL, id or key. |
| `lab.yaml`'s `page.url`, `page.user` | The page and Caddy. |
| `lab.yaml`'s notifier and rates | The gateway, the runner and the watchdog, which send questions and alerts. |
