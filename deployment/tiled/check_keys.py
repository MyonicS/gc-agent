"""Check that the Tiled keys do what they should (docs/agent/safety.md), and no more.

    uv run python deployment/tiled/check_keys.py URI --writer W --ro RO [--old OLD] [--write-test]

W, RO, OLD are key files (the bare key, or ``NAME=<key>``); OLD is the retired single-user key,
only after a migration. Without --write-test it changes
nothing on the server. --write-test also creates one empty container,
``_migration_check``, with the writer key and tries to delete it; run it only
on the rehearsal copy, never on the real server.

Prints one PASS/FAIL line per check and exits 1 if any fail.
"""

import argparse
import sys

import httpx
from tiled.client import from_uri
from tiled.client.utils import ClientError

REFUSED = (401, 403)
CHECK_NODE = "_migration_check"


def read_key(path: str) -> str:
    """The key in the file: the bare key, or ``NAME=<key>``."""
    key = open(path).read().strip().split("=", 1)[-1].strip()
    if not key:
        sys.exit(f"{path} holds no key")
    return key


def status_of_get(uri: str, key: str) -> int:
    headers = {"Authorization": f"Apikey {key}"}
    return httpx.get(f"{uri}/api/v1/metadata/", headers=headers).status_code


def status_of_delete(uri: str, key: str, path: str) -> int:
    headers = {"Authorization": f"Apikey {key}"}
    return httpx.delete(f"{uri}/api/v1/metadata/{path}", headers=headers).status_code


def status_of_create(uri: str, key: str, name: str) -> int:
    try:
        from_uri(uri, api_key=key).create_container(name)
    except ClientError as err:
        return err.response.status_code
    return 200


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("uri")
    parser.add_argument("--old", help="the retired single-user key, after a migration")
    parser.add_argument("--writer", required=True)
    parser.add_argument("--ro", required=True)
    parser.add_argument("--write-test", action="store_true")
    args = parser.parse_args()
    uri = args.uri.rstrip("/")
    writer, ro = read_key(args.writer), read_key(args.ro)

    # (name, observed status, allowed statuses)
    checks = []
    if args.old:
        checks.append(("old single-user key is refused", status_of_get(uri, read_key(args.old)), REFUSED))
    checks += [
        ("agent-ro can read", status_of_get(uri, ro), (200,)),
        ("bluesky-writer can read", status_of_get(uri, writer), (200,)),
        ("agent-ro cannot create", status_of_create(uri, ro, "_ro_must_not_exist"), REFUSED),
    ]
    if args.write_test:
        checks += [
            ("bluesky-writer can create", status_of_create(uri, writer, CHECK_NODE), (200,)),
            ("bluesky-writer cannot delete", status_of_delete(uri, writer, CHECK_NODE), REFUSED),
            ("agent-ro cannot delete", status_of_delete(uri, ro, CHECK_NODE), REFUSED),
        ]

    failed = 0
    for name, status, allowed in checks:
        ok = status in allowed
        if not ok:
            failed += 1
        print(f"{'PASS' if ok else 'FAIL'}  {name}  (HTTP {status}, want {allowed})")
    print(f"{len(checks) - failed}/{len(checks)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
