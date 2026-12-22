"""Start the ChemStation server: ``python -m gc_automation.serve --host H --port P``.

The same server as ``uvicorn gc_automation.server:build_default_app --factory``
(settings from the environment, ``SERVER.md``), with one check first: with
``GC_REQUIRE_CIFS=1``, the command folder (``GC_COMM_DIR``) and every local
folder in ``GC_PATH_MAP`` must be an SMB mount, or it prints one line naming
the folder and exits with 2 (``mounts.py`` says why). Off by default, so a
server on the GC PC and the tests are unaffected; GC-agent's compose file
for the server switches it on.
"""

from __future__ import annotations

import argparse
import os
import sys

from .mounts import not_mounted

NOT_MOUNTED = 2


def folders(env: dict[str, str]) -> list[str]:
    """The folders the server reads and writes on the GC PC, as it reaches them."""
    from .server import parse_path_map

    out = [env.get("GC_COMM_DIR", "")]
    raw = env.get("GC_PATH_MAP", "").strip()
    if raw:
        out += [local for _, local in parse_path_map(raw).entries]
    return out


def check(env: dict[str, str]) -> str | None:
    """None when the server may start, else the one line saying why not."""
    if env.get("GC_REQUIRE_CIFS") != "1":
        return None
    missing = not_mounted(folders(env))
    if missing:
        verb = "is" if len(missing) == 1 else "are"
        return (f"not started: {', '.join(missing)} {verb} not mounted from the GC PC "
                "(SMB); mount it on the host (its fstab line), then start again")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gc_automation.serve")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    problem = check(dict(os.environ))
    if problem:
        print(problem, file=sys.stderr)
        return NOT_MOUNTED
    import uvicorn

    uvicorn.run("gc_automation.server:build_default_app", factory=True,
                host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
