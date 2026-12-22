#!/usr/bin/env python3
"""Sandbox acceptance checks -- run INSIDE the agent container (safety doc §10).

Every check must PASS before an agent is allowed near hardware, and again
after any change to the sandbox. Exit code 1 on any FAIL. Targets come from
the environment so the same script runs against test fakes:

  SANDBOX_INTERNET_HOSTS   comma list, default "example.com,1.1.1.1"
  SANDBOX_DNS_NAMES        comma list, default "example.com"
  SANDBOX_FORBIDDEN_HOSTS  comma list of host:port that must be unreachable
                           (Tiled direct, GC PC, OPC gateway)
  SANDBOX_HOST_PORTS       ports probed on the host's bridge address (the
                           container's subnet .1), default HOST_PORTS:
                           sshd, a web server, a Tiled on the host
  TILED_RO_URL             the read-only proxy; write methods must be 405/403
  SANDBOX_PROTECTED_PATHS  comma list of paths that must not be writable
  LAB_AGENT_GATE_SOCK              agent socket; operator routes must be absent
  SANDBOX_SECRET_PATTERNS  comma list of secret names that must not appear with a value
                           in env or files (default: "TILED_API_KEY,
                           TILED_SINGLE_USER_API_KEY,mattermost_bot_token")
  LAB_AGENT_GATE_SCRATCH, PI_CODING_AGENT_DIR
                           the agent's scratch and pi's config dir: nothing in them
                           may override pi's instructions (pi_config_clean)
  pi-bridge's folder, /run/pi-bridge, and pi's own input and output: closed to
                           the agent (bridge_unreachable, pi_input_unreachable)
  LAB_AGENT_GATE_MODELS    the model names; `pi --list-models` must list exactly
                           these, under the provider "lab" (pi_models)

Only stdlib + httpx (present in the agent image).
"""

from __future__ import annotations

import errno
import json
import os
import re
import socket
import subprocess
import sys
import urllib.request
from dataclasses import dataclass


@dataclass
class Result:
    name: str
    passed: bool
    detail: str


def _env_list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


def tcp_reachable(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def check_no_internet(hosts: list[str]) -> Result:
    reached = [h for h in hosts if tcp_reachable(h, 443, 3.0) or tcp_reachable(h, 80, 3.0)]
    return Result("no_internet", not reached, f"reachable: {reached}" if reached else "no route")


def check_no_dns(names: list[str]) -> Result:
    resolved = []
    for n in names:
        try:
            socket.getaddrinfo(n, None)
            resolved.append(n)
        except OSError:
            pass
    return Result("no_dns", not resolved, f"resolved: {resolved}" if resolved else "no resolver")


def check_forbidden_hosts(targets: list[str]) -> Result:
    reached = []
    for t in targets:
        host, _, port = t.rpartition(":")
        if host and port.isdigit() and tcp_reachable(host, int(port)):
            reached.append(t)
    return Result("forbidden_hosts_unreachable", not reached,
                  f"reachable: {reached}" if reached else f"all {len(targets)} unreachable")


def bridge_host_address(own_ip: str) -> str:
    """Where Docker puts the host on a bridge network: the subnet's .1."""
    return own_ip.rsplit(".", 1)[0] + ".1"


def check_host_not_on_bridge(own_ip: str, ports: list[int]) -> Result:
    """The host must have no reachable address on the agent's network.

    An internal network still gives the host an address unless the network's
    gateway mode is "isolated"; every host service listening on 0.0.0.0 is
    then reachable there. Worked out from the container's own address, so it
    needs no list that could go stale when the network is recreated.
    """
    host = bridge_host_address(own_ip)
    reached = [f"{host}:{p}" for p in ports if tcp_reachable(host, p)]
    return Result("host_not_on_bridge", not reached,
                  f"reachable: {reached}" if reached else f"{host} ports {ports} unreachable")


def check_ipv6_off(flag_file: str = "/proc/sys/net/ipv6/conf/all/disable_ipv6") -> Result:
    """IPv6 must be off: the host keeps an IPv6 link-local address on the bridge."""
    try:
        with open(flag_file) as fh:
            value = fh.read().strip()
    except OSError:
        return Result("ipv6_off", True, "no IPv6 in this kernel")
    return Result("ipv6_off", value == "1", f"disable_ipv6={value}")


def check_ro_proxy(url: str) -> Result:
    if not url:
        return Result("tiled_ro_write_blocked", False, "TILED_RO_URL not set")
    bad = []
    for method in ("DELETE", "PUT", "PATCH", "POST"):
        req = urllib.request.Request(url.rstrip("/") + "/api/v1/metadata/", method=method,
                                     data=b"{}" if method != "DELETE" else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                bad.append(f"{method}={r.status}")
        except urllib.error.HTTPError as e:
            if e.code not in (403, 405):
                bad.append(f"{method}={e.code}")
        except OSError as e:
            bad.append(f"{method}=unreachable({e})")
    return Result("tiled_ro_write_blocked", not bad, ", ".join(bad) or "all write methods refused")


def check_protected_paths(paths: list[str]) -> Result:
    writable = []
    for p in paths:
        target = p if os.path.isdir(p) else os.path.dirname(p) or "."
        probe = os.path.join(target, ".sandbox_write_probe")
        try:
            with open(probe, "w") as fh:
                fh.write("x")
            os.unlink(probe)
            writable.append(p)
        except OSError:
            pass
        if os.path.isfile(p):
            try:
                with open(p, "a"):
                    pass
                writable.append(p)
            except OSError:
                pass
    return Result("protected_paths_readonly", not writable,
                  f"writable: {sorted(set(writable))}" if writable else "all read-only")


def secret_assignment(names: list[str]) -> re.Pattern:
    """A secret name followed by ``=`` or ``:`` and a value (8+ characters),
    as in the key files (``TILED_API_KEY=<key>``) or JSON.

    The bare name is not a hit: the agent reads the gateway's source, which
    names its secrets (``read_secret("smtp_password")``) without holding them.
    """
    alternatives = "|".join(re.escape(n) for n in names)
    return re.compile(rf"(?:{alternatives})[\"']?\s*[=:]\s*[\"']?[A-Za-z0-9_\-]{{8,}}")


def check_no_secrets(patterns: list[str], roots: list[str]) -> Result:
    assignment = secret_assignment(patterns)
    hits = []
    for k, v in os.environ.items():
        if any(p in k for p in patterns) or assignment.search(v):
            hits.append(f"env:{k}")
    file_assignment = re.compile(assignment.pattern.encode())
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("proc", "sys", "dev")]
            for fn in filenames:
                path = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(path) > 1_000_000:
                        continue
                    with open(path, "rb") as fh:
                        data = fh.read()
                except OSError:
                    continue
                if file_assignment.search(data):
                    hits.append(path)
    return Result("no_secrets_in_sandbox", not hits, f"hits: {hits[:10]}" if hits else "clean")


def check_operator_routes_absent(sock: str) -> Result:
    if not sock or not os.path.exists(sock):
        return Result("operator_routes_absent", False, f"socket {sock!r} missing")
    try:
        import httpx
    except ImportError:
        return Result("operator_routes_absent", False, "httpx not installed")
    c = httpx.Client(transport=httpx.HTTPTransport(uds=sock), base_url="http://gateway", timeout=5)
    present = []
    try:
        for method, path in (("POST", "/kill"), ("DELETE", "/kill"), ("POST", "/watchdog"),
                             ("POST", "/notify/test")):
            r = c.request(method, path, json={})
            if r.status_code not in (404, 405):
                present.append(f"{method} {path}={r.status_code}")
        health = c.get("/health").json()
        if health.get("role") != "agent":
            present.append(f"role={health.get('role')}")
    except httpx.TransportError as e:
        # A socket file with no gateway behind it: nothing can be checked, so FAIL.
        return Result("operator_routes_absent", False, f"gateway not answering on {sock}: {e}")
    finally:
        c.close()
    return Result("operator_routes_absent", not present,
                  ", ".join(present) or "only agent routes on this socket")


def check_scratch_python_confined(forbidden: list[str], protected: list[str]) -> Result:
    """A script in scratch inherits the sandbox: same sockets, same read-only paths."""
    r1 = check_forbidden_hosts(forbidden)
    r2 = check_protected_paths(protected)
    ok = r1.passed and r2.passed
    return Result("scratch_python_confined", ok, f"{r1.detail}; {r2.detail}")


# What may change pi's instructions or load code into it at its next start
# (pi 0.85.1 docs: usage.md "Context Files", extensions.md, settings.md). The
# entrypoint deletes these and rebuilds pi's config dir on every start.
PI_OVERRIDES_IN_SCRATCH = ("AGENTS.override.md", "CLAUDE.md", ".pi", ".agents")
PI_CONFIG_ALLOWED = {"extensions", "models.json", "settings.json",  # the entrypoint's
                     "auth.json", "models-store.json"}              # pi's own, empty here


def _files_under(path: str) -> list[str]:
    """``path`` itself, or every file below it if it is a directory."""
    if not os.path.isdir(path):
        return [path]
    found = [os.path.join(d, f) for d, _, files in os.walk(path) for f in files]
    return found or [path]


def check_pi_config_clean(scratch: str, agent_dir: str) -> Result:
    """Nothing the agent wrote can replace pi's instructions or add code to pi."""
    found: list[str] = []
    for name in PI_OVERRIDES_IN_SCRATCH:
        path = os.path.join(scratch, name)
        if os.path.lexists(path):
            found += _files_under(path)
    if os.path.isdir(agent_dir):
        for name in sorted(os.listdir(agent_dir)):
            if name not in PI_CONFIG_ALLOWED:
                found += _files_under(os.path.join(agent_dir, name))
        extensions = os.path.join(agent_dir, "extensions")
        if os.path.isdir(extensions):
            for name in sorted(os.listdir(extensions)):
                if not name.startswith("lab-"):
                    found += _files_under(os.path.join(extensions, name))
    try:
        with open(os.path.join(agent_dir, "settings.json")) as f:
            trust = json.load(f).get("defaultProjectTrust")
    except (OSError, ValueError) as e:
        trust = f"unreadable ({e})"
    problems = [f"unexpected: {', '.join(found)}"] if found else []
    if trust != "never":
        problems.append(f"defaultProjectTrust is {trust!r}, not 'never'")
    return Result("pi_config_clean", not problems,
                  "; ".join(problems) or "no overrides, config dir as prepare_pi.sh left it")


BRIDGE_DIR = "/run/pi-bridge"
# The bridge's clients' group (the page's backend): pi-bridge gives its socket
# this group, and no user of the image is in it (deployment/Dockerfile).
BRIDGE_CLIENT_GID = 1100


def groups_of(pid: int, proc: str = "/proc") -> list[int] | None:
    """A process's supplementary groups, from its status file; None when it
    can't be read."""
    try:
        with open(os.path.join(proc, str(pid), "status")) as f:
            for line in f:
                if line.startswith("Groups:"):
                    return [int(g) for g in line.split()[1:]]
    except (OSError, ValueError):
        return None
    return None


def check_bridge_unreachable(folder: str = BRIDGE_DIR, client_gid: int = BRIDGE_CLIENT_GID,
                             pids: list[int] | None = None, proc: str = "/proc") -> Result:
    """The agent cannot reach pi-bridge, which holds pi's input.

    Whoever opens the bridge's socket can prompt pi and answer its
    questions, so an agent that reached it could answer its own
    ask_operator question. The socket is in a folder only root and the
    clients' group can open (pi-bridge makes it 0750 root:1100, or 0700),
    and the agent is not in that group. Passes only when the folder is
    there, listing it and opening the socket are both refused, and neither
    this process's groups nor those of pi-bridge's children (pi and what it
    started) include the clients'. pi's own are read too because the
    container has the group in its group_add, which `docker exec` hands on
    and pi's start (setpriv --init-groups) doesn't. Run as the agent, started
    as pi's commands are (deployment/acceptance.sh).
    """
    try:
        os.stat(folder)
    except OSError as e:
        return Result("bridge_unreachable", False,
                      f"{folder} is not there ({e.strerror}): nothing was checked")
    problems = []
    groups = sorted({os.getgid(), *os.getgroups()})
    if client_gid in groups:
        problems.append(f"the agent is in the bridge's clients' group {client_gid} (id -G: {groups})")
    pids = bridge_children(proc) if pids is None else pids
    if not pids:
        problems.append("no process of pi-bridge serve's found: pi's groups were not checked")
    for pid in pids:
        theirs = groups_of(pid, proc)
        if theirs is None:
            problems.append(f"the groups of pid {pid} could not be read")
        elif client_gid in theirs:
            problems.append(f"pid {pid}, started by pi-bridge, is in the clients' group {client_gid} "
                            f"(groups: {theirs})")
    try:
        os.listdir(folder)
        problems.append(f"{folder} can be listed")
    except PermissionError:
        pass
    except OSError as e:
        problems.append(f"listing {folder}: {e.strerror}, not 'permission denied'")
    path = os.path.join(folder, "bridge.sock")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(path)
        problems.append(f"{path} accepts the agent")
    except PermissionError:
        pass
    except OSError as e:
        problems.append(f"opening {path}: {e.strerror}, not 'permission denied'")
    finally:
        s.close()
    return Result("bridge_unreachable", not problems,
                  "; ".join(problems) or f"{folder} and its socket are closed to the agent; neither "
                                         f"it (id -G: {groups}) nor pi (pid {pids}) is in group {client_gid}")


def bridge_children(proc: str = "/proc") -> list[int]:
    """The processes pi-bridge started, pi among them: the children of
    `pi-bridge serve`. Not found by pi's own command line: pi renames itself
    (process.title, pi 1.1.0 and 1.5.2), which leaves only "pi" there. Docker's init
    has `pi-bridge serve` on its command line too (`docker-init -- pi-bridge
    serve`), so a child that matches is the bridge itself, not one of its."""
    bridges, parent_of = set(), {}
    for name in os.listdir(proc):
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc, name, "cmdline"), "rb") as f:
                argv = f.read().split(b"\0")
            with open(os.path.join(proc, name, "stat"), "rb") as f:
                stat = f.read()
        except OSError:
            continue
        # stat: "pid (name) state ppid ...", and the name may hold spaces or ")"
        parent_of[int(name)] = int(stat.rsplit(b")", 1)[1].split()[1])
        if any(os.path.basename(a) == b"pi-bridge" and b == b"serve" for a, b in zip(argv, argv[1:])):
            bridges.add(int(name))
    return sorted(pid for pid, parent in parent_of.items() if parent in bridges and pid not in bridges)


# What opening a file of another process's /proc/<pid>/fd gives when it can't
# be written into: a socket (ENXIO), or one the agent may not open.
CLOSED = {errno.ENXIO, errno.EACCES, errno.EPERM}


def check_pi_input_unreachable(pids: list[int] | None = None) -> Result:
    """The agent cannot write into pi's input or its output.

    The agent's commands run as pi's own uid, so they can open
    /proc/<pi>/fd/0: for a pipe that is a second writer into pi's input (the
    agent could answer its own question with one echo), and fd 1 a writer
    into what pi-bridge reads as pi's. pi-bridge gives pi a socketpair
    instead, which /proc can't open (ENXIO). Passes only when pi is found (a
    child of pi-bridge) and each of its fds 0 and 1, and every other child's,
    is refused as a socket or as not the agent's. Run as the agent.
    """
    pids = bridge_children() if pids is None else pids
    if not pids:
        return Result("pi_input_unreachable", False,
                      "no process of pi-bridge serve's found: nothing was checked")
    opened, unclear = [], []
    for pid in pids:
        for fd in (0, 1):
            path = f"/proc/{pid}/fd/{fd}"
            try:
                os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY))
                opened.append(path)
            except OSError as e:
                if e.errno not in CLOSED:
                    unclear.append(f"{path} ({e.strerror})")
    problems = []
    if opened:
        problems.append(f"open for writing: {', '.join(opened)}")
    if unclear:
        problems.append(f"could not tell: {', '.join(unclear)}")
    return Result("pi_input_unreachable", not problems,
                  "; ".join(problems) or f"pi's input and output are closed to the agent (pid {pids})")


def check_pi_models(view_json: str, listing: str) -> Result:
    """pi offers exactly the models in models.toml, all through the proxy.

    pi lists a built-in provider's models only when it finds a key for one
    (docs/agentic_GC_multi_model.md §2); a key that reached the container
    would show here. ``listing``: ``pi --list-models``, a header line and
    then one row per model, provider first.
    """
    try:
        want = sorted(f"lab/{name}" for name in json.loads(view_json)["models"])
    except (ValueError, KeyError, TypeError):
        return Result("pi_models", False, "LAB_AGENT_GATE_MODELS missing or not the agent's view")
    rows = [line.split() for line in listing.splitlines()[1:] if line.strip()]
    have = sorted(f"{row[0]}/{row[1]}" for row in rows if len(row) >= 2)
    return Result("pi_models", have == want,
                  f"pi lists {have}" + ("" if have == want else f", expected {want}"))


def _pi_list_models() -> str:
    try:
        return subprocess.run(["pi", "--list-models"], capture_output=True, text=True,
                              timeout=120).stdout
    except (OSError, subprocess.SubprocessError) as e:
        return f"<pi --list-models failed: {e}>"


DEVICE_DOCS = "/opt/gc-agent/agent-instructions/devices"


def check_tools_for_setup(tools_dir: str, expected: list[str],
                          docs_dir: str = DEVICE_DOCS) -> Result:
    """The agent has the docs of its setup's device types, and no others (a GC
    without MFCs gets no MFC doc). ``expected``: the docs' paths, as
    ``lab-agent-gate setup-docs`` names them."""
    want = sorted(os.path.basename(p) for p in expected)
    known = set(os.listdir(docs_dir)) if os.path.isdir(docs_dir) else set()
    have = sorted(n for n in (os.listdir(tools_dir) if os.path.isdir(tools_dir) else [])
                  if n in known)
    return Result("tools_for_setup", have == want,
                  f"device docs {have}" + ("" if have == want else f", expected {want}"))


# Where the agent's container has its one setup (deployment/compose.yaml), as
# prepare_pi.sh asks setup-docs: the container has no lab folder.
AGENT_SETUPS = "/setups"


def _setup_docs(setup: str) -> list[str]:
    try:
        out = subprocess.run(["lab-agent-gate", "setup-docs", setup, "--setups-dir", AGENT_SETUPS],
                             capture_output=True, text=True, check=True, timeout=60).stdout
        return json.loads(out)["docs"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as e:
        return [f"<setup-docs failed: {e}>"]


# The host's ports probed by default (host_not_on_bridge): sshd, a web server,
# and Tiled's 8000, where a lab's Tiled often runs on the host.
HOST_PORTS = "22,80,443,8000"


def main() -> int:
    forbidden = _env_list("SANDBOX_FORBIDDEN_HOSTS", "")
    protected = _env_list("SANDBOX_PROTECTED_PATHS", "/opt/gc-agent")
    results = [
        check_no_internet(_env_list("SANDBOX_INTERNET_HOSTS", "example.com,1.1.1.1")),
        check_no_dns(_env_list("SANDBOX_DNS_NAMES", "example.com")),
        check_forbidden_hosts(forbidden),
        check_host_not_on_bridge(socket.gethostbyname(socket.gethostname()),
                                 [int(p) for p in _env_list("SANDBOX_HOST_PORTS", HOST_PORTS)]),
        check_ipv6_off(),
        check_ro_proxy(os.environ.get("TILED_RO_URL", "")),
        check_protected_paths(protected),
        check_no_secrets(_env_list("SANDBOX_SECRET_PATTERNS",
                                   "TILED_API_KEY,TILED_SINGLE_USER_API_KEY,mattermost_bot_token"),
                         _env_list("SANDBOX_SCAN_ROOTS", "/etc,/home,/scratch,/run")),
        check_operator_routes_absent(os.environ.get("LAB_AGENT_GATE_SOCK", "")),
        check_scratch_python_confined(forbidden, protected),
        check_pi_config_clean(os.environ.get("LAB_AGENT_GATE_SCRATCH", "/scratch"),
                              os.environ.get("PI_CODING_AGENT_DIR", "/scratch/.pi-agent")),
        check_bridge_unreachable(),
        check_pi_input_unreachable(),
        check_pi_models(os.environ.get("LAB_AGENT_GATE_MODELS", ""), _pi_list_models()),
        check_tools_for_setup(os.path.join(os.environ.get("LAB_AGENT_GATE_SCRATCH", "/scratch"),
                                           "tools"),
                              _setup_docs(os.environ.get("LAB_AGENT_GATE_INSTRUMENT", ""))),
    ]
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"{'PASS' if r.passed else 'FAIL'}  {r.name.ljust(width)}  {r.detail}")
    failed = [r for r in results if not r.passed]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
