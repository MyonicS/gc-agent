"""The setup's two Tiled keys: made at the first start, checked at every start.

    python deployment/tiled/make_keys.py --uri http://tiled:8000 \\
        --server-env /run/tiled-server/server.env --keys /run/keys \\
        [--keys-on-host <the same folder, as the operator sees it>]

Run by the one-shot service ``tiled-keys`` (deployment/compose.yaml) once
Tiled answers. The gateway, the runner and ``tiled-ro`` start only after it
has ended well. Nothing else makes keys.

- **No key files:** it logs in as Tiled's one admin (the password from
  ``server.env``, which ``start.sh`` made), makes two service principals and
  one key each, and logs out. Each key is written straight into its file
  (``TILED_API_KEY=<key>``, mode 0600), since Tiled keeps only a hash:
    writer/key   bluesky-writer: read, create, write; never delete (the runs)
    ro/key       agent-ro: read only (tiled-ro, the gateway's inspect)
  Each key expires after a year.
- **Both files there:** nothing is made; they are only checked.
- **Then the checks,** with ``check_keys.py``'s own functions: both keys
  read, the read-only key cannot create. On an empty catalog (the first
  start) also: the writer can create (one empty container, ``_key_check``)
  and cannot delete it, nor can the read-only key.
- **Anything else stops the setup:** a key the server refuses (expired,
  revoked, or a Tiled storage folder that was replaced), one file without the
  other, a failed check. It prints the line to type (remove both key files,
  then ``up`` again) and exits 1. A key is never remade by itself.

No key, password or token is ever printed. The admin's login is Tiled's own
HTTP routes, the ones ``tiled login`` and ``tiled admin`` call: ``tiled
login`` asks at a terminal, which a container does not have.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

import check_keys

SCOPES = {
    "writer": ["read:metadata", "read:data", "create:node", "write:metadata", "write:data"],
    "ro": ["read:metadata", "read:data"],
}
NOTES = {"writer": "bluesky-writer", "ro": "agent-ro"}
EXPIRES_IN_S = 31536000      # one year; a string such as "1y" fails with 422 in 0.2.14
CHECK_NODE = "_key_check"    # the writer's create-and-delete check, on an empty catalog only
ADMIN = "admin"              # config.multi-user.yml's one login


class KeyJobError(Exception):
    pass


def key_file(keys: Path, name: str) -> Path:
    return keys / name / "key"


def read_admin_password(server_env: Path) -> str:
    try:
        lines = server_env.read_text().splitlines()
    except OSError as e:
        raise KeyJobError(f"cannot read Tiled's server.env ({server_env}): {e.strerror}") from None
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == "TILED_ADMIN_PASSWORD" and value.strip():
            return value.strip()
    raise KeyJobError(f"{server_env} has no TILED_ADMIN_PASSWORD")


def write_key(path: Path, key: str) -> None:
    """A new file, only its owner can read it; never over an existing one."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"TILED_API_KEY={key}\n")


class Admin:
    """Tiled's admin login and the two admin routes the job needs (0.2.14)."""

    def __init__(self, client: httpx.Client, uri: str):
        self.client, self.uri = client, uri
        self.refresh_token: str | None = None

    def login(self, password: str) -> None:
        about = self.client.get(f"{self.uri}/api/v1/")
        about.raise_for_status()
        (provider,) = about.json()["authentication"]["providers"]
        r = self.client.post(provider["links"]["auth_endpoint"],
                             data={"grant_type": "password", "username": ADMIN,
                                   "password": password})
        if r.status_code == 401:
            raise KeyJobError("Tiled refused the admin login: the password in server.env is not "
                              "this Tiled's (was its storage folder replaced?)")
        r.raise_for_status()
        tokens = r.json()
        self.refresh_token = tokens["refresh_token"]
        self.client.headers["Authorization"] = f"Bearer {tokens['access_token']}"

    def create_service_principal(self) -> str:
        r = self.client.post(f"{self.uri}/api/v1/auth/principal", params={"role": "user"})
        r.raise_for_status()
        return r.json()["uuid"]

    def create_api_key(self, uuid: str, scopes: list[str], note: str) -> str:
        r = self.client.post(f"{self.uri}/api/v1/auth/principal/{uuid}/apikey",
                             json={"scopes": scopes, "expires_in": EXPIRES_IN_S, "note": note,
                                   "access_tags": None})
        r.raise_for_status()
        return r.json()["secret"]

    def logout(self) -> None:
        self.client.headers.pop("Authorization", None)
        if self.refresh_token is not None:
            self.client.post(f"{self.uri}/api/v1/auth/session/revoke",
                             json={"refresh_token": self.refresh_token})
            self.refresh_token = None


def make_both(admin: Admin, password: str, keys: Path) -> None:
    admin.login(password)
    try:
        for name in ("writer", "ro"):
            uuid = admin.create_service_principal()
            write_key(key_file(keys, name), admin.create_api_key(uuid, SCOPES[name], NOTES[name]))
            print(f"made the {NOTES[name]} key ({uuid}), in {name}/key")
    finally:
        admin.logout()


def catalog_is_empty(uri: str, key: str) -> bool:
    from tiled.client import from_uri

    return len(from_uri(uri, api_key=key)) == 0


def checks(uri: str, writer: str, ro: str) -> list[tuple[str, int, tuple[int, ...]]]:
    """(name, observed status, allowed statuses), as check_keys.py has them."""
    found = [
        ("agent-ro can read", check_keys.status_of_get(uri, ro), (200,)),
        ("bluesky-writer can read", check_keys.status_of_get(uri, writer), (200,)),
    ]
    if found[1][1] != 200:
        return found   # a writer the server refuses: nothing below means anything
    found.append(("agent-ro cannot create",
                  check_keys.status_of_create(uri, ro, "_ro_must_not_exist"), check_keys.REFUSED))
    if catalog_is_empty(uri, writer):
        found += [
            ("bluesky-writer can create", check_keys.status_of_create(uri, writer, CHECK_NODE),
             (200,)),
            ("bluesky-writer cannot delete", check_keys.status_of_delete(uri, writer, CHECK_NODE),
             check_keys.REFUSED),
            ("agent-ro cannot delete", check_keys.status_of_delete(uri, ro, CHECK_NODE),
             check_keys.REFUSED),
        ]
    return found


def run(uri: str, server_env: Path, keys: Path, client: httpx.Client) -> None:
    files = {name: key_file(keys, name) for name in ("writer", "ro")}
    there = [name for name, path in files.items() if path.exists()]
    if not there:
        make_both(Admin(client, uri), read_admin_password(server_env), keys)
    elif len(there) == 1:
        raise KeyJobError(f"only {there[0]}/key is there: the two keys are made together")
    else:
        print("the two key files are there: nothing is made, they are checked")
    writer = check_keys.read_key(str(files["writer"]))
    ro = check_keys.read_key(str(files["ro"]))
    failed = 0
    for name, status, allowed in checks(uri, writer, ro):
        ok = status in allowed
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name}  (HTTP {status}, want {allowed})")
    if failed:
        raise KeyJobError(f"{failed} check(s) failed: the server refuses a key (expired, revoked, "
                          "or a replaced storage folder), or a key can do more than its job")


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--uri", required=True, help="the setup's Tiled, e.g. http://tiled:8000")
    p.add_argument("--server-env", type=Path, required=True,
                   help="Tiled's server.env (start.sh makes it)")
    p.add_argument("--keys", type=Path, required=True,
                   help="the folder that holds writer/key and ro/key")
    p.add_argument("--keys-on-host", default=None,
                   help="the same folder as the operator sees it, for the line to type")
    args = p.parse_args(argv)
    uri = args.uri.rstrip("/")
    on_host = args.keys_on_host or str(args.keys)
    try:
        with client or httpx.Client(timeout=30) as c:
            run(uri, args.server_env, args.keys, c)
    except (KeyJobError, httpx.HTTPError, OSError) as e:
        # httpx's messages name the URL and the status, never a request's body.
        print(f"tiled-keys: {e}", file=sys.stderr)
        print("tiled-keys: nothing is remade by itself. To make both keys again (every "
              "service that uses them restarts with them), type:\n"
              f"  rm {on_host}/writer/key {on_host}/ro/key\n"
              "then `gc-agent up <setup>` again (deployment/README.md, \"A setup's own Tiled "
              "and its keys\").", file=sys.stderr)
        return 1
    print("tiled-keys: the two keys pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
