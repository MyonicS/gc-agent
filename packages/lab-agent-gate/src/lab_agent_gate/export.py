"""`gc-agent export <setup> <campaign> [--to <folder>]`: one campaign in one
zip, to work with off the box and to publish with a paper.
The lab page's Export makes the same
zip (``build()``, gc_agent_web/exports.py).

**Two callers.** The setup's own Tiled has no port on the host, so for
`gc-agent export` ``data.h5`` is written in the setup's gateway, which reads
Tiled with the read-only key (``gc-agent export-here``, into
``state/exports/<campaign>/``), and the rest is packed on the host. The
page reaches each setup's Tiled itself, so ``build()`` does both in one go.
Both read the setup's folders through ``Folders``.

**The zip**, ``exports/<setup>/<campaign>.zip`` by default::

    <campaign>/
      data.h5         the measurements and the agent's final tables (campaign_data.py)
      agent/          the campaign folder as the agent left it, without cache/
      trace/          sessions/ (main, analysts/, reviewers/), this campaign's lines of
                      llm_proxy.jsonl, audit.jsonl and notify.jsonl, its journal.jsonl,
                      instructions/ (AGENTS.md, tools/, hints/, INCIDENTS.md), steps.csv
      record/         campaign.json, ABOUT.json, deployed.json, deploys.jsonl, settings/
                      (the copies of the settings `up` put into effect), runs/ (run logs
                      and sidecars), versions.txt (the image's packages)
      README.md, SHA256SUMS

Everything is copied as it is: the agent's container holds no secrets, and
the proxy and the audit write fixed fields without keys.

**The agent's folder is read as the page reads it** (gc_agent_web/files.py):
the agent can put a link, a FIFO or a huge file anywhere in it. So every
file beneath scratch is opened one component at a time with ``O_NOFOLLOW``
(``Under``): a link anywhere on the way is left out, and only regular files
are read. The final tables are checked on a copy taken the same way (their
check quotes what it reads). Over 2 GB to pack is refused until asked for
(``large``), naming the biggest files: a runaway script's output must not
fill the disk the journal and the audit are written on.

Refused, changing nothing: a campaign the setup has no record of, a setup
that isn't up (its gateway reads Tiled), a zip already there, and a run of
the campaign still going. Not refused while the campaign is active: the
logs are taken up to the export, and the README says when that was.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import BinaryIO

import pandas as pd

from . import campaigns, gc_agent
from ._files import now_iso

FILTERED_LOGS = {"llm_proxy.jsonl": Path("llm-proxy/llm_proxy.jsonl"),
                 "audit.jsonl": Path("audit.jsonl"), "notify.jsonl": Path("notify.jsonl")}
INSTRUCTIONS = ("AGENTS.md", "INCIDENTS.md", "tools", "hints")   # in the agent's scratch
SESSION_KINDS = {"analysts": "analyst", "reviewers": "reviewer"}  # subfolder: kind; else main
STEP_COLUMNS = ["time", "session", "kind", "what", "tool", "duration_s", "error", "model",
                "tokens_in", "tokens_out", "cache_read", "cache_write", "generation", "cost"]
FINAL_FILES = ("peaks.csv", "assignments.csv", "processing.py", "processing.json")
LARGE = 2_000_000_000          # bytes to pack, past which an export is asked for (``large``)
BIGGEST = 5                    # the files named when it is
CHUNK = 1 << 20


class ExportError(Exception):
    pass


class TooLarge(ExportError):
    """More than ``LARGE`` bytes to pack: ``total``, and the ``biggest``
    files (name in the zip, size). Packed when asked again with ``large``."""

    def __init__(self, total: int, biggest: list[tuple[str, int]]):
        self.total, self.biggest = total, biggest
        named = ", ".join(f"{name} ({size / 1e6:.0f} MB)" for name, size in biggest)
        super().__init__(f"{total / 1e9:.1f} GB to pack, over {LARGE / 1e9:.0f} GB; "
                         f"the biggest files: {named}")


@dataclass(frozen=True)
class Folders:
    """The setup's folders the zip is made from, at the caller's paths:
    `gc-agent export` on the host (``Folders.of(lab.data(setup))``), the page
    through its mounts. Only ``scratch`` is the agent's."""
    state: Path
    scratch: Path
    exchange: Path
    settings_copies: Path | None       # data/<setup>/settings/; None: not known, none packed

    @classmethod
    def of(cls, data: Path) -> "Folders":
        """From a setup's data folder, ``data/<setup>/``."""
        return cls(data / "state", data / "scratch", data / "exchange", data / "settings")


@dataclass(frozen=True)
class Under:
    """A regular file beneath ``root`` (a folder of ours), at ``parts``:
    opened one component at a time, never through a link (``open_under``)."""
    root: Path
    parts: tuple[str, ...]
    size: int


# A file for the zip: a file of ours, one beneath a folder the agent writes, or made here.
Source = Path | Under | bytes


def exports_dir(state_dir: Path) -> Path:
    """Where the gateway leaves data.h5 for the host: ``state/exports/``."""
    return state_dir / "exports"


# ---- in the gateway: data.h5 ---------------------------------------------------------------------

def export_here(setup: str, campaign: str) -> dict:
    """`gc-agent export-here <setup> <campaign>`, in the setup's gateway:
    ``state/exports/<campaign>/data.h5`` and ``versions.txt``."""
    from tiled.client import from_uri

    from .tiled_ro import read_tiled_key

    cfg = gc_agent.config_for(setup)
    record = campaigns.read(cfg.state_dir, campaign)
    if record is None:
        raise ExportError(f"{setup} has no campaign {campaign!r}")
    out = exports_dir(cfg.state_dir) / campaign
    out.mkdir(parents=True, exist_ok=True)
    client = from_uri(cfg.tiled_uri, api_key=read_tiled_key(cfg.tiled_ro_key_file))
    counts = write_here(out, client, cfg.scratch_dir, setup=setup, campaign=campaign,
                        record=record, tiled_uri=cfg.tiled_uri,
                        tiled_node=cfg.setup.tiled.node or "")
    return {"folder": str(out), **counts}


def write_here(folder: Path, client, scratch: Path, *, setup: str, campaign: str, record: dict,
               tiled_uri: str, tiled_node: str) -> dict:
    """``data.h5`` and ``versions.txt`` in ``folder``, from Tiled (``client``)
    and the campaign's final tables. ``tiled_uri`` and ``tiled_node`` are
    recorded as the setup names its Tiled, whatever address reached it."""
    with tempfile.TemporaryDirectory() as tables:
        copy_final_files(scratch, campaign, Path(tables))
        counts = write_data(folder / "data.h5", client, campaign=campaign, setup=setup,
                            title=record.get("title") or campaign, campaign_dir=Path(tables),
                            tiled_uri=tiled_uri, tiled_node=tiled_node, code=image_code())
    (folder / "versions.txt").write_text(versions())
    return counts


def copy_final_files(scratch: Path, campaign: str, into: Path) -> None:
    """The files the final tables' check reads (``FINAL_FILES``), copied
    without following a link: a link is as if the file weren't there."""
    for name in FINAL_FILES:
        found = tree(scratch, ("campaigns", campaign, name), name)
        for source in found.values():
            try:
                (into / name).write_bytes(read(source))
            except OSError:
                continue           # gone, or made a link, since it was found


def image_code() -> str:
    """The code this image was built from (a commit, "dev"), or "unknown"."""
    return os.environ.get("GC_AGENT_IMAGE_CODE", "unknown")


def versions() -> str:
    """Every installed package and its version, one ``name==version`` a line."""
    found = {(d.metadata["Name"] or "").lower(): d.version for d in metadata.distributions()}
    return "".join(f"{name}=={version}\n" for name, version in sorted(found.items()) if name)


def write_data(path: Path, client, *, campaign: str, setup: str, title: str, campaign_dir: Path,
               tiled_uri: str, tiled_node: str, code: str) -> dict:
    """The campaign's ``data.h5`` (campaign_data.py's layout), from Tiled and
    the campaign folder; written whole, then renamed. The table is what
    ``injections()`` gives the agent, built in a cache of its own."""
    import h5py

    from . import analysis
    from .campaign_data import FORMAT, trace_key, write_table, write_trace
    from .instrument.inspect import RAW_ROOT, stream_table
    from gc_ophyd.reading import get_trace_metadata

    with tempfile.TemporaryDirectory() as cache:
        table = analysis.injections(campaign, campaign_dir=cache, setup=setup, client=client)
        going = sorted(set(table.loc[table["run_exit"].isna(), "run_uid"]))
        if going:
            raise ExportError(f"run(s) {going} of {campaign} are still going: export once they end")
        runs = analysis.campaign_runs(client, campaign, setup)
        results = final_tables(campaign_dir, table)
        partial = path.with_name(path.name + ".partial")
        with h5py.File(partial, "w") as f:
            f.attrs.update({"format": FORMAT, "campaign": campaign, "title": title,
                            "setup": setup, "tiled_uri": tiled_uri, "tiled_node": tiled_node,
                            "exported_at": now_iso(), "code": code})
            keys = []
            for _, row in table.iterrows():
                uid, channel, n = row["run_uid"], row["channel"], int(row["row"])
                meta = get_trace_metadata(client[RAW_ROOT][uid], channel, n)
                write_trace(f, uid, channel, n, *analysis.trace(row), meta)
                keys.append(trace_key(uid, channel, n))
            write_table(f.create_group("injections"), table.assign(trace_path=keys))
            for uid, start, stop in runs:
                group = f.create_group(f"runs/{uid}")
                group.attrs["start"] = json.dumps(start, default=str)
                group.attrs["stop"] = json.dumps(stop, default=str)
                not_tables = []
                for name in client[uid].keys():
                    try:
                        events = stream_table(client[uid], name)
                    except (KeyError, TypeError, AttributeError):
                        not_tables.append(name)
                        continue
                    write_table(group.create_group(name), events)
                group.attrs["not_tables"] = json.dumps(not_tables)
            for name, rows in results.items():
                write_table(f.create_group(f"results/{name}"), rows)
        os.replace(partial, path)
    return {"injections": len(table), "runs": len(runs), "results": sorted(results)}


def final_tables(campaign_dir: Path, table: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """``peaks.csv`` and ``assignments.csv``, checked, those that are there.
    A file that breaks its format is refused: the export says why."""
    from .analysis import CheckError, check_assignments, check_peaks

    out = {}
    try:
        if (campaign_dir / "peaks.csv").is_file():
            out["peaks"] = check_peaks(campaign_dir)
        if (campaign_dir / "assignments.csv").is_file():
            out["assignments"] = check_assignments(campaign_dir, table=table)
    except CheckError as e:
        raise ExportError(f"the campaign's final tables don't pass their check: {e}") from None
    return out


# ---- the zip ------------------------------------------------------------------------------------

def export(setup: str, campaign: str, to: Path | None = None, *, large: bool = False,
           docker: list[str] | None = None) -> list[str]:
    """`gc-agent export <setup> <campaign> [--to <folder>] [--large]`, on the host."""
    from . import deploy, images

    lab = gc_agent.lab()
    folders = Folders.of(lab.data(setup))
    record = campaigns.read(folders.state, campaign)
    folder = to or lab.exports_dir / setup
    target = folder / f"{campaign}.zip"
    problems = []
    if record is None:
        problems.append(f"{setup} has no campaign {campaign!r} (state/campaigns/)")
    if deploy.deployed(lab, setup) is None:
        problems.append(f"{setup} isn't up: its gateway reads Tiled (gc-agent up {setup})")
    if target.exists():
        problems.append(f"{target} is already there")
    if to is not None and not to.is_dir():
        problems.append(f"--to {to}: not a folder")
    if problems:
        raise ExportError("\n".join(problems))
    files = gather(folders, campaign)
    try:
        check_size(files, large)
    except TooLarge as e:
        raise ExportError(f"{e}. Add --large to pack it anyway") from None

    docker = docker or images.docker_command()
    r = subprocess.run([*deploy.compose_command(lab, setup, docker), "exec", "-T", "gateway",
                        "gc-agent", "export-here", setup, campaign],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise ExportError(f"the gateway couldn't write data.h5: {r.stderr.strip()[-600:]}")
    made = json.loads(r.stdout)
    from_gateway = Path(made["folder"])
    try:
        folder.mkdir(parents=True, exist_ok=True)
        pack(files, setup, campaign, record, from_gateway, target,
             by="`gc-agent export` (data.h5 written in the setup's gateway)")
    finally:
        shutil.rmtree(from_gateway, ignore_errors=True)
    size = target.stat().st_size / 1e6
    return [f"{target} ({size:.0f} MB): {made['injections']} injection rows from "
            f"{made['runs']} runs; final tables: {', '.join(made['results']) or 'none'}"]


def build(folders: Folders, setup: str, campaign: str, client, target: Path, *, tiled_uri: str,
          tiled_node: str, by: str, large: bool = False) -> dict:
    """The whole zip in one go, for a caller that reaches Tiled itself (the
    lab page): ``data.h5`` and ``versions.txt`` in a folder beside
    ``target``, then the zip, renamed into place when whole (a zip already
    there stays until then). ``tiled_uri`` and ``tiled_node`` as the setup
    names its Tiled; ``by`` says who made it, in the README."""
    record = campaigns.read(folders.state, campaign)
    if record is None:
        raise ExportError(f"{setup} has no campaign {campaign!r}")
    files = gather(folders, campaign)
    check_size(files, large)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=f"{campaign}-",
                                     suffix=".partial") as work:
        made = Path(work)
        counts = write_here(made, client, folders.scratch, setup=setup, campaign=campaign,
                            record=record, tiled_uri=tiled_uri, tiled_node=tiled_node)
        pack(files, setup, campaign, record, made, target, by=by)
    return counts


def gather(folders: Folders, campaign: str) -> dict[str, Source]:
    """The zip's files from the setup's folders, by their names in it:
    everything but data.h5, versions.txt, steps.csv and the README."""
    state, scratch = folders.state, folders.scratch
    files: dict[str, Source] = {}
    files |= tree(scratch, ("campaigns", campaign), "agent", skip={"cache"})
    files |= tree(scratch, ("sessions", campaign), "trace/sessions")
    for name, path in FILTERED_LOGS.items():
        files[f"trace/{name}"] = lines_of(state / path, campaign)
    journal = state / "journal" / f"{campaign}.jsonl"
    if journal.is_file():
        files["trace/journal.jsonl"] = journal
    for name in INSTRUCTIONS:
        files |= tree(scratch, (name,), f"trace/instructions/{name}")
    files["record/campaign.json"] = state / "campaigns" / f"{campaign}.json"
    for name in ("ABOUT.json", "deployed.json", "deploys.jsonl"):
        if (state / name).is_file():
            files[f"record/{name}"] = state / name
    if folders.settings_copies is not None:
        files |= tree(folders.settings_copies, (), "record/settings")
    files |= tree(folders.exchange, ("runs", campaign), "record/runs")
    return files


def check_size(files: dict[str, Source], large: bool = False) -> None:
    """Refused (TooLarge) past ``LARGE`` bytes, unless ``large``."""
    sizes = {name: size_of(source) for name, source in files.items()}
    total = sum(sizes.values())
    if total > LARGE and not large:
        biggest = sorted(sizes.items(), key=lambda item: item[1], reverse=True)[:BIGGEST]
        raise TooLarge(total, biggest)


def size_of(source: Source) -> int:
    if isinstance(source, bytes):
        return len(source)
    if isinstance(source, Under):
        return source.size
    return source.stat().st_size if source.is_file() else 0


def pack(files: dict[str, Source], setup: str, campaign: str, record: dict, made: Path,
         target: Path, *, by: str) -> None:
    """The zip of ``files`` (``gather``) and of ``made``'s data.h5 and
    versions.txt, with steps.csv, the README and SHA256SUMS; written to
    ``<target>.partial`` and renamed when whole. A file of the agent's that
    is gone, or became a link, since it was found is left out."""
    files = dict(files)
    files["data.h5"] = made / "data.h5"
    sessions = {name.removeprefix("trace/sessions/"): source for name, source in files.items()
                if name.startswith("trace/sessions/")}
    files["trace/steps.csv"] = steps(sessions, files["trace/llm_proxy.jsonl"]).to_csv(
        index=False).encode()
    files["record/versions.txt"] = made / "versions.txt"
    files["README.md"] = readme(setup, campaign, record, made / "data.h5", by).encode()

    partial = target.with_name(target.name + ".partial")
    sums = []
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
            for name, source in sorted(files.items()):
                try:
                    src = open_source(source)
                except OSError:
                    if isinstance(source, Under):
                        continue
                    raise
                digest = hashlib.sha256()
                big = size_of(source) > zipfile.ZIP64_LIMIT // 2
                with src, z.open(f"{campaign}/{name}", "w", force_zip64=big) as out:
                    while chunk := src.read(CHUNK):
                        digest.update(chunk)
                        out.write(chunk)
                sums.append(f"{digest.hexdigest()}  {name}\n")
            z.writestr(f"{campaign}/SHA256SUMS", "".join(sums))
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


# ---- reading the agent's folder without following a link -----------------------------------------

def tree(root: Path, parts: tuple[str, ...], prefix: str,
         skip: frozenset[str] = frozenset()) -> dict[str, Under]:
    """Every regular file beneath ``root/parts`` (or that file itself), as
    ``prefix/<its path>`` (``<its path>`` alone when ``prefix`` is empty).
    ``root`` is ours; beneath it nothing is followed through a link: a link
    on the way to ``parts`` gives nothing, and links, FIFOs and the top-level
    names in ``skip`` are left out."""
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return {}
    out: dict[str, Under] = {}
    try:
        for i, name in enumerate(parts):
            st = os.lstat(name, dir_fd=fd)
            if i == len(parts) - 1 and stat.S_ISREG(st.st_mode):
                return {prefix: Under(root, tuple(parts), st.st_size)}
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
        _walk(fd, root, tuple(parts), (), prefix, frozenset(skip), out)
    except OSError:
        return {}                  # not there, or a link on the way
    finally:
        os.close(fd)
    return out


def _walk(fd: int, root: Path, parts: tuple[str, ...], below: tuple[str, ...], prefix: str,
          skip: frozenset[str], out: dict[str, Under]) -> None:
    with os.scandir(fd) as entries:
        found = sorted(entries, key=lambda e: e.name)
    for entry in found:
        if not below and entry.name in skip:
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        here = (*below, entry.name)
        if stat.S_ISREG(st.st_mode):
            name = "/".join(here)
            out[f"{prefix}/{name}" if prefix else name] = Under(root, (*parts, *here), st.st_size)
        elif stat.S_ISDIR(st.st_mode):
            try:
                inner = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                dir_fd=fd)
            except OSError:
                continue
            try:
                _walk(inner, root, parts, here, prefix, frozenset(), out)
            finally:
                os.close(inner)


def open_under(source: Under) -> int:
    """The file's descriptor, opened from its root one component at a time
    with ``O_NOFOLLOW``; OSError for a link on the way or anything but a
    regular file (``O_NONBLOCK``: a FIFO doesn't wait for a writer)."""
    fd = os.open(source.root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in source.parts[:-1]:
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
        opened = os.open(source.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(opened).st_mode):
        os.close(opened)
        raise OSError(f"{'/'.join(source.parts)}: not a regular file")
    return opened


def open_source(source: Source) -> BinaryIO:
    if isinstance(source, bytes):
        return io.BytesIO(source)
    if isinstance(source, Under):
        return os.fdopen(open_under(source), "rb")
    return open(source, "rb")


def read(source: Source) -> bytes:
    with open_source(source) as f:
        return f.read()


def lines_of(path: Path, campaign: str) -> bytes:
    """The lines of a JSONL log that name ``campaign``, as they are."""
    if not path.is_file():
        return b""
    out = []
    for line in path.read_bytes().splitlines(keepends=True):
        try:
            if json.loads(line).get("campaign") == campaign:
                out.append(line)
        except (ValueError, AttributeError):
            continue               # a partial last line, or not an object
    return b"".join(out)


def steps(sessions: dict[str, Source], proxy_log: bytes) -> pd.DataFrame:
    """One row per message in the campaign's sessions (``tree``'s files, by
    their paths in the sessions folder): each model reply, tool result and
    user message, with its time, session and kind (main, analyst, reviewer),
    tool, duration, tokens, and the cost OpenRouter billed for the reply (the
    proxy's line with its generation id)."""
    cost = {}
    for line in proxy_log.splitlines():
        entry = json.loads(line)
        if entry.get("generation") and entry.get("cost") is not None:
            cost[entry["generation"]] = cost.get(entry["generation"], 0.0) + entry["cost"]
    rows = []
    for session, source in sorted(sessions.items()):
        if not session.endswith(".jsonl"):
            continue
        kind = SESSION_KINDS.get(PurePosixPath(session).parent.name, "main")
        try:
            text = read(source).decode(errors="replace")
        except OSError:
            continue               # gone, or made a link, since it was found
        for line in text.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("message") or {}
            role = message.get("role")
            if entry.get("type") != "message" or role not in ("assistant", "toolResult", "user"):
                continue
            row = {"time": entry.get("timestamp"), "session": session, "kind": kind}
            if role == "assistant":
                usage = message.get("usage") or {}
                generation = message.get("responseId")
                row |= {"what": "reply", "duration_s": _seconds(message.get("durationMs")),
                        "model": message.get("model"), "tokens_in": usage.get("input"),
                        "tokens_out": usage.get("output"), "cache_read": usage.get("cacheRead"),
                        "cache_write": usage.get("cacheWrite"), "generation": generation,
                        "cost": cost.get(generation)}
            elif role == "toolResult":
                row |= {"what": "tool", "tool": message.get("toolName"),
                        "duration_s": _seconds(message.get("durationMs")),
                        "error": message.get("isError")}
            else:
                row |= {"what": "user"}
            rows.append(row)
    return pd.DataFrame(rows, columns=STEP_COLUMNS)


def _seconds(ms) -> float | None:
    return None if ms is None else ms / 1000


def readme(setup: str, campaign: str, record: dict, data_h5: Path, by: str) -> str:
    import h5py

    with h5py.File(data_h5, "r") as f:
        attrs = {k: f.attrs[k] for k in ("tiled_uri", "tiled_node", "code", "exported_at")}
    tiled = (f"the setup's own Tiled ({attrs['tiled_uri']})" if not attrs["tiled_node"]
             else f"node {attrs['tiled_node']} of {attrs['tiled_uri']}")
    return README.format(campaign=campaign, title=record.get("title") or campaign, setup=setup,
                         created=record.get("created", "?"), tiled=tiled, by=by, **attrs)


README = """\
# Campaign `{campaign}`: {title}

An agent's campaign on the setup `{setup}`, started {created}, exported
{exported_at} by {by}, GC-agent code `{code}`. The runs were read from
{tiled}; each keeps its run uid.

## What is here

| Path | What |
|---|---|
| `data.h5` | the measurements and the agent's final tables (below) |
| `agent/` | the campaign folder as the agent left it: its scripts, processing, figures, report, `report/companion.py`; without `cache/`, which `data.h5` replaces |
| `trace/sessions/` | the agent's sessions as pi wrote them: the main ones, `analysts/`, `reviewers/` |
| `trace/llm_proxy.jsonl` | each model call: model, tokens, the cost OpenRouter billed |
| `trace/audit.jsonl` | each action at the gateway, allowed or refused, and the watchdog's sweeps. A selection (this campaign's lines), so the hash chain can't be checked on it |
| `trace/journal.jsonl`, `trace/notify.jsonl` | the campaign's journal; the questions and notices sent to the operator |
| `trace/instructions/` | `AGENTS.md`, the tool notes, the hints, as at the export |
| `trace/steps.csv` | one row per reply, tool result and user message of the sessions: time, session, kind, tool, duration, tokens, cost |
| `record/` | the campaign's record, the period's `ABOUT.json`, each `up` (`deploys.jsonl`, from 2026-12-04 on), the settings in effect, the run logs, `versions.txt` (the packages in the image) |
| `SHA256SUMS` | every file's checksum: `sha256sum -c SHA256SUMS` |

The logs are taken up to the export. Links in the agent's folders, and
anything there that isn't a regular file, are left out.

## data.h5

```
/                               attrs: format, campaign, title, setup, tiled_uri, tiled_node,
                                exported_at, code
/injections/<column>            one row per injection and channel (run_uid, row, channel, tag,
                                method_id, vial, times, the method's parameters, ...)
/traces/<uid>/<channel>/<row>/  retention_time (min), signal; attrs: the trace's metadata
/runs/<uid>                     attrs: start, stop (the Bluesky documents, JSON text)
/runs/<uid>/<stream>/<column>   each event stream's table
/results/peaks/<column>         peaks.csv and assignments.csv, as checked at the export
/results/assignments/<column>
```

The traces are compressed without loss (shuffle and gzip, filters every
HDF5 reader has built in): they read back as they were, with no plugin.

A table is a group with one dataset per column; its `columns` attr (JSON)
gives their order. Each dataset's `kind`: `number`, `text` (UTF-8, empty
when missing) or `time` (ISO 8601 in UTC, empty when missing). In Python:

```python
import h5py, json, pandas as pd
with h5py.File("data.h5") as f:
    g = f["injections"]
    table = pd.DataFrame({{c: g[c].asstr()[()] if g[c].attrs["kind"] != "number" else g[c][()]
                          for c in json.loads(g.attrs["columns"])}})
    rt = f[table.trace_path[0]]["retention_time"][()]
    signal = f[table.trace_path[0]]["signal"][()]
```

## Running the agent's scripts

They read the data through `lab_agent_gate.analysis` (`injections()`,
`trace()`), which reads `data.h5` when `LAB_AGENT_GATE_DATA` names it.
With GC-agent's `lab-agent-gate` installed (`record/versions.txt` gives
the versions the campaign ran with), on a copy of `agent/` named after the
campaign (`companion.py` takes the campaign's name from its folder's), so
the scripts write their figures there and `agent/` stays as it was:

```
mkdir work && cp -r agent work/{campaign}
export LAB_AGENT_GATE_DATA=$PWD/data.h5 LAB_AGENT_GATE_CAMPAIGN_DIR=$PWD/work/{campaign}
cd work/{campaign}/report && python companion.py
```
"""
