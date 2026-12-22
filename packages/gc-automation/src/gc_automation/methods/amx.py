"""Unpack, repack and verify Agilent OpenLab .amx acquisition method files.

An .amx file is an OPC package (a zip written by .NET System.IO.Packaging).
Every part `X` that has a sibling `X.chk` entry is integrity-checked: the
.chk holds the raw 20-byte SHA-1 of the part's bytes. pack() recomputes all
.chk files, so parts can be edited freely between unpack() and pack().

Usage:
    uv run python -m gc_automation.methods.amx unpack METHOD.amx OUTDIR
    uv run python -m gc_automation.methods.amx pack   SRCDIR    METHOD.amx
    uv run python -m gc_automation.methods.amx verify METHOD.amx
"""

import argparse
import hashlib
import sys
import time
import zipfile
from pathlib import Path

# Entry order mirrors an original OpenLab-written package. Unknown entries
# sort just before the package metadata block.
_ORDER = [
    "Agilent/MethodType",
    "Agilent/ApprovalState",
    "Agilent/ApprovalState.chk",
    "DeviceMethodSettings/",
    "MethodProperties/MethodProperties",
    "MethodProperties/MethodProperties.chk",
    "SchemaVersion/SchemaVersion",
    "SchemaVersion/SchemaVersion.chk",
    "Agilent/AuditTrail",
    "Agilent/AuditTrailSettings",
    "Agilent/ReportableInformation",
    None,  # anything unmatched
    "package/services/metadata/core-properties/",
    "_rels/.rels",
    "[Content_Types].xml",
]

# OPC/package plumbing and hash parts are stored uncompressed in the
# original; actual method parts are deflated.
_STORED_SUFFIXES = (".chk", ".psmdcp", ".rels")
_STORED_NAMES = ("[Content_Types].xml",)


def _rank(name: str) -> tuple[int, str]:
    for i, pat in enumerate(_ORDER):
        if pat is None:
            continue
        if name == pat or (pat.endswith("/") and name.startswith(pat)):
            return (i, name)
    return (_ORDER.index(None), name)


def _compress_type(name: str) -> int:
    if name.endswith(_STORED_SUFFIXES) or name in _STORED_NAMES:
        return zipfile.ZIP_STORED
    return zipfile.ZIP_DEFLATED


def unpack(amx: Path, outdir: Path) -> None:
    with zipfile.ZipFile(amx) as z:
        z.extractall(outdir)
    print(f"extracted {amx} -> {outdir}")


def pack(srcdir: Path, amx: Path) -> None:
    files = sorted(
        (p for p in srcdir.rglob("*") if p.is_file()),
        key=lambda p: _rank(p.relative_to(srcdir).as_posix()),
    )
    names = {p.relative_to(srcdir).as_posix() for p in files}

    for required in ("[Content_Types].xml", "_rels/.rels"):
        if required not in names:
            sys.exit(f"error: {srcdir} is missing {required} at its root - "
                     "wrong directory level?")

    with zipfile.ZipFile(amx, "w") as z:
        for p in files:
            name = p.relative_to(srcdir).as_posix()
            if name.endswith(".chk"):
                # .chk content is derived, never trusted from disk: always
                # the fresh SHA-1 of the sibling part.
                part = srcdir / name[: -len(".chk")]
                if not part.is_file():
                    sys.exit(f"error: {name} has no matching part file")
                zi = zipfile.ZipInfo(
                    name, date_time=time.localtime(p.stat().st_mtime)[:6])
                z.writestr(zi, hashlib.sha1(part.read_bytes()).digest(),
                           compress_type=zipfile.ZIP_STORED)
            else:
                z.write(p, arcname=name, compress_type=_compress_type(name),
                        compresslevel=9)
    print(f"packed {len(files)} entries -> {amx}")


def verify(amx: Path) -> None:
    ok = True
    with zipfile.ZipFile(amx) as z:
        names = z.namelist()
        for name in names:
            if not name.endswith(".chk"):
                continue
            part = name[: -len(".chk")]
            if part not in names:
                print(f"FAIL {name}: no part {part}")
                ok = False
                continue
            want, got = z.read(name), hashlib.sha1(z.read(part)).digest()
            print(f"{'ok  ' if want == got else 'FAIL'} {part}")
            ok &= want == got
        for required in ("[Content_Types].xml", "_rels/.rels"):
            if required not in names:
                print(f"FAIL missing {required}")
                ok = False
    if not ok:
        sys.exit(1)
    print("all checks passed")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("unpack", help="extract .amx into a directory")
    p.add_argument("amx", type=Path)
    p.add_argument("outdir", type=Path)
    p = sub.add_parser("pack", help="build .amx from a directory, "
                                    "recomputing .chk hashes")
    p.add_argument("srcdir", type=Path)
    p.add_argument("amx", type=Path)
    p = sub.add_parser("verify", help="check .chk hashes and package layout")
    p.add_argument("amx", type=Path)
    args = ap.parse_args()

    if args.cmd == "unpack":
        unpack(args.amx, args.outdir)
    elif args.cmd == "pack":
        pack(args.srcdir, args.amx)
    else:
        verify(args.amx)


if __name__ == "__main__":
    main()
