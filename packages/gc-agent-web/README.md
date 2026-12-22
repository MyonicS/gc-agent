# gc-agent-web

The web interface: one page for every setup on the box,
behind Caddy, reached through the SSH tunnel at `http://localhost:8420`.

- `src/gc_agent_web/`: the backend, FastAPI on a unix socket only Caddy
  reaches (`gc-agent-web serve`). It is a client of every setup's
  `pi-bridge`, through the group `bridge-clients` that pi never has; it
  reads the setups' state, their read-only `/scratch` and their Tiled with
  the read-only key, and does the operator's actions with the name Caddy
  puts in `Remote-User`.
- `frontend/`: the React page, built into the image and served by the
  backend.

Tests: `uv run pytest packages/gc-agent-web` (a fake bridge, FastAPI's
test client); the frontend's logic with `node --test` in `frontend/`; the
walk-through in a browser with `uv run pytest -m browser`.
