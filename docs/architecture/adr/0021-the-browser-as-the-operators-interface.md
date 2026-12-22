# ADR-0021: The browser as the operator's interface, in the trusted zone

Accepted 2026-11-16. The login service in front is a placeholder for now (a fixed
user). Amends ADR-0020's point 3 (the socket's folder) and its cost of switching
campaigns. The page's compose file is written by `gc-agent up`, and its sockets
are in the lab folder (`/srv/gc-agent/web/`): ADR-0022, 2026-11-17.

## Decision

1. **One page for the lab, `gc-agent-web`, in the trusted zone.** A FastAPI
   backend serving a React page, in the compose project `gc-agent-lab`
   next to each setup's `gc-agent-<setup>`, its compose file generated from
   the setups that were started (`gc-agent up`). It joins each setup's `lab_net`,
   never `agent_net`. It holds the operator's actions; the agent can reach
   none of it.
2. **The page is a client of every setup's bridge, through a group pi never
   has.** The bridge's socket folder is `0750 root:1100` and its socket
   `0660`; 1100 is the image's group `bridge-clients`, which no user of the
   image is in. The page's container runs as uid 1000 with `group_add:
   [1100]`; pi is started with `setpriv --init-groups` and gets only the
   agent's own groups. The acceptance check `bridge_unreachable` checks pi's
   groups as well as the folder and the socket. The page keeps a connection
   to every bridge at all times, and journals every answer with who gave it
   (`dialog_closed` carries the answer).
3. **Who is asking comes only from Caddy's `Remote-User` header.** Caddy
   listens on the tunnel's socket (`/srv/gc-agent/web/web.sock`),
   removes any `Remote-User` a request brings, sets its own, and passes the
   request to `gc-agent-web`'s socket, in a folder only Caddy and
   `gc-agent-web` mount. Caddy has no network. The backend has no login, no
   session and no identity cookie; a request without the header is refused,
   a name it doesn't know has no role, and every action goes through one
   rights check. Every request's `Host`, and the `Origin` of every request
   that changes something and of the WebSocket, must be the page's.
4. **Live events go over one WebSocket per tab; actions are POST requests.**
   The backend pushes every setup's events on it. Changes in the setups'
   folders are seen with inotify (`watchfiles`), merged to at most one push
   per half second per setup; nothing polls on a timer.
5. **The emergency stop writes `KILL` and nothing else**
   (`operator_actions.engage`, with the person's name), and the page shows
   the flows as the runner read them (`gas.json`), never as inferred from the
   button. "Stop the run" is `operator_actions.stop_plan`, with the name in
   the audit log. Neither needs Docker or the gateway.
6. **The page never writes into `/scratch` and never follows the agent's
   links.** Each setup's scratch folder is mounted read-only. Every path is
   opened one part at a time with `O_NOFOLLOW`; only regular files are
   read, each within a size cap for its kind; a link is "not shown: a
   link", and a file over its cap "too large". The same reader serves the
   side panel, `@`, the analysts' sessions and the export. The operator's
   files go to the exchange folder (`uploads/<campaign>/`), which the agent
   reads.
7. **The page's own records are in the setup's state folder**, which the
   agent can't reach: one campaign record per campaign
   (`state/campaigns/<slug>.json`), and the active campaign
   (`state/active/campaign.json`), which only the page writes and the bridge
   reads (`switch_campaign`, only when the setup is quiet).
8. **The agent's files are shown as data.** Markdown without raw HTML,
   PNG and JPEG as images, no SVG, no HTML page; a strict content policy on
   every response, and an agent's file served sandboxed.

## Why

- **The page holds the stops and, later, the limits and the settings**, so
  it belongs with the gateway and the runner, not with the agent (design
  choice 3). Nothing about it can widen what the agent reaches.
- **A group, not root, for the bridge's socket.** The page as root would put
  a web server's bugs one step from root in a container that sees every
  setup's folders. A group the agent's user never has keeps the bridge's
  rule (the agent can't open the channel its answers travel on), and
  `bridge_unreachable` proves it from inside the sandbox. The end check
  found the check itself testing the wrong process once (a `docker exec`
  inherits `group_add`); it now starts the agent's side as the bridge
  starts pi, and reads pi's own groups.
- **Identity from one header set by one process** is what a login service
  later fills the same way (Authelia or oauth2-proxy through
  `forward_auth`), so the backend doesn't change when it comes. With no
  cookie of our own there is no session to steal; the origin check stops
  another site in the same browser from using the tunnel.
- **A WebSocket, not server-sent events:** plain HTTP through the tunnel
  allows six connections per browser, and a web interface with several tabs open
  would run out. inotify across containers was checked first (the run card
  followed the runner's `plan.json` live, end check rows 10 to 12).
- **The stops reuse what the CLI does.** `engage` and `stop_plan` need only
  the state folder, so the page's stop works with the gateway down, and the
  CLI (`gc-agent kill <setup> --engage`) stays the second, independent way.
- **The agent can write anything into `/scratch`**: a link to a key file, a
  FIFO, a file of 300 MB. Reading it as data, without following anything,
  is what lets the page show the agent's work at all. The end check's row 9
  tried both: neither was shown, neither reached the export.

## Costs

- **A bigger target than a terminal.** A web server, a React page and Caddy,
  with the operator's actions behind them. Kept small: reached only through
  the SSH tunnel by default, one rights check, the origin check, exact
  versions of the frontend's packages, built into the image.
- **For now whoever has the tunnel open is the one user** (`lab.yaml`'s
  `page.user`), with the admin role: the same trust as an SSH key. A second
  person needs their own socket or the login service.
- **The page's container mounts every setup's state folder read and write**,
  its exchange folder, its scratch read only and its read-only Tiled key. A
  bug in the page reaches every setup's records and stops, not the
  instruments.
- **The lab project depends on each setup's**: it joins their networks and
  volumes as external ones, so a setup is started first, and removing one
  means the lab project without it first (`gc-agent down` does it).
- **The group's number, 1100, is fixed** in the image and the compose
  files. A lab whose host uses it for something else changes it in both.
- **The bridge now has a second kind of client** with more rights than the
  terminal chat (switching the campaign), all through the same allowlist.

## Not chosen

- **The page as root**, or in root's group, to reach the bridge's `0700`
  socket folder: see "Why".
- **Server-sent events** for live updates: the six-connection limit.
  **Polling** on a timer: the operator ruled it out; inotify does the job.
- **The page reading the devices** for the gas panel: a second reader of
  the instruments, next to the run's. The runner writes `gas.json` (the
  current values only) from a thread of its own, and the page reads it.
- **Uploads into `/scratch`**: the page would write where the agent writes,
  and the agent could change the operator's file. They go to the exchange
  folder, recorded with their hash.
- **A login of our own:** never.
- **One page per setup:** a lab runs several setups in parallel; one page
  shows them all, and one place holds "Needs you".
