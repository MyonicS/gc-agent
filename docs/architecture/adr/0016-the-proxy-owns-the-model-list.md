# ADR-0016: The model proxy owns the model list and refuses unlisted models

Accepted 2026-11-03. The list as the lab folder's own `models.toml`, edited and
committed by people: 2026-11-17 (ADR-0022).

## Decision

1. **One list of models per lab, the same for every setup.** It holds the
   backends (address, `tls_name`; each key in its own secret file), the
   models under short names (backend, id, context size, images, max
   tokens, thinking, routing), the start model, and the model of each kind
   of subagent (`[roles]`). It is the lab folder's `models.toml`, with the
   keys in its `secrets/llm/<backend>` (`gc-agent secret set`); `gc-agent
   up` refuses a file that doesn't load. No model
   setting lives in the repo. `gc-agent check-models` checks that every
   model is served.
2. **The proxy (`llm-proxy`) knows what each name means and refuses any
   other.** pi knows only the short names, under one provider, `lab`. The
   proxy replaces the name with the backend's id, adds the routing and that
   backend's key, and sends the request on. A name not in the list is
   refused (400) and never sent. The agent's view of the list holds no
   address, id or routing.
3. **The operator fixes each subagent kind's model;** the agent never picks
   one. The agent's instructions count on every kind in the repo (the
   analyst and the reviewer), so the operator names a model for each, the
   agent's own if no other.

## Why

- **The operator wants to switch the agent's model** in a running session,
  and give each kind of subagent its own, across more than one backend (for
  example a self-hosted gateway and OpenRouter). pi switches models in a session by
  itself; only the wiring around it had room for one.
- **Whatever the agent can name, it can reach.** pi's config is in the
  agent's writable scratch, and it can call the proxy directly. So where
  the list lives decides what the agent can use: it has to be outside the
  agent's reach, and the proxy has to enforce it.
- **Keys stay out of the agent's container** (the safety doc's rule on
  secrets).

## Costs

- Changing, adding or removing a model or a backend is an edit to the list
  (and a key file) and a restart of the proxy.
- The agent can switch only between the listed models, which is the point;
  it can't reach another model on a listed backend.
- Failures are counted per backend, so the "model down" flag (`LLM_DOWN`)
  names the backend that is down.
- The context size is written in the list, not asked of the backend: the
  backends don't report it reliably, and a start no longer depends on the
  model being up.

## Not chosen

- **pi's own providers, one per backend, with keys in the container:** keys
  in the container, and the agent could reach any model of a provider.
- **A proxy per backend:** a service per backend, so adding one means
  editing the compose file, and still no refusal by model.
- **A model list per setup:** not needed; different lists per agent would
  need different containers anyway.
- **LiteLLM instead of `llm-proxy`:** a large dependency for what the proxy
  does in a few hundred lines, and these refusal rules would have to be
  rebuilt in its config.
