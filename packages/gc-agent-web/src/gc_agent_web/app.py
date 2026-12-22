"""The lab page's backend: FastAPI on a unix socket only Caddy reaches.

- `GET` routes read (the viewer's role); `POST` routes act (the operator's),
  each through `identity.require` and with an audit line in the setup's
  `audit.jsonl` naming who.
- One `POST` is a viewer's too: starting a campaign's export (the operator,
  2026-12-04). It only reads the campaign and writes nothing but its own
  zip in `state/exports/` (exports.py); its audit line, `page.export`,
  names who.
- `/ws`: one WebSocket per tab, every setup's snapshot then its live events
  (hub.py). Actions never go over it.
- The agent's files come only through files.py; uploads go to the setup's
  exchange folder (`uploads/<campaign>/`), never into `/scratch`.
- The built React page is served from `static_dir`; any path that is not
  `/api/` or `/ws` gets its `index.html` (the page routes itself).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, Response
from fastapi.responses import JSONResponse as FastAPIJSONResponse
from starlette.websockets import WebSocketDisconnect

from lab_agent_gate import campaigns, operator_actions
from lab_agent_gate.campaigns import CampaignError
from lab_agent_gate.journal import Journal, JournalError
from lab_agent_gate.llm_config import THINKING
from lab_agent_gate.pi_config import PROVIDER
from lab_agent_gate.safety.audit import AuditLog
from pi_bridge.client import BridgeClient

from . import files, settings_edit, settings_form, settings_view
from .bridges import NoConnection, SetupLink
from .exports import Exports, open_tiled
from .files import FileRefused
from .hub import Hub
from .identity import Guard, Person, admin, operator, viewer
from .settings import Settings, Setup
from .watch import SettingsWatcher, Watcher, read_json

logger = logging.getLogger("gc_agent_web")

MAX_UPLOAD = 100 * 1024 * 1024
MAX_MESSAGE = 100_000
UPLOAD_NAME = re.compile(r"[^A-Za-z0-9._-]+")
HISTORY_PAGE = 200


class JSONResponse(FastAPIJSONResponse):
    """JSON in ASCII (\\u escapes): half of a cut emoji in a tool's output, or a
    file name that isn't UTF-8, can't be sent as UTF-8 and failed the whole reply."""

    def render(self, content) -> bytes:
        return json.dumps(content, allow_nan=False, separators=(",", ":")).encode("ascii")


# What every response carries: the page's own scripts only, no frames, no
# guessing of types (the agent's files are data).
SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; "
                                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    # no other website may load anything from here, or learn that it exists
    "Cross-Origin-Resource-Policy": "same-origin",
}


class Lab:
    """Everything the routes share: the settings, a link per setup, the
    watcher, the hub."""

    def __init__(self, settings: Settings, connect=BridgeClient.connect, reconnect=None):
        self.settings = settings
        self.hub = Hub()
        self.links: dict[str, SetupLink] = {}
        for setup in settings.setups.values():
            options = {"reconnect": reconnect} if reconnect else {}
            link = SetupLink(setup.name, setup.bridge_socket, self.hub.publish, connect=connect, **options)
            link.listeners.append(self._journal_answer)
            link.listeners.append(self._note_session)
            self.links[setup.name] = link
        self.watcher = Watcher(list(settings.setups.values()), self.hub.publish)
        self.settings_watcher = SettingsWatcher(settings, self.hub.publish)
        self.tasks: set[asyncio.Task] = set()

    def setup(self, name: str) -> Setup:
        if name not in self.settings.setups:
            raise HTTPException(404, f"no setup {name}")
        return self.settings.setups[name]

    def snapshots(self) -> list[dict]:
        out = [{"type": "lab", "setups": sorted(self.settings.setups)}]
        for name, link in self.links.items():
            out.append(link.snapshot())
            out.append(self.watcher.snapshot(name))
            if (shown := self.settings_watcher.snapshot(name)) is not None:
                out.append(shown)
        return out

    async def start(self) -> None:
        for link in self.links.values():
            link.start()
        self.watcher.start()
        self.settings_watcher.start()

    async def stop(self) -> None:
        await self.watcher.stop()
        await self.settings_watcher.stop()
        for link in self.links.values():
            await link.stop()
        for task in list(self.tasks):
            task.cancel()

    def background(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    # ---- from the bridges ---------------------------------------------------------------

    def _journal_answer(self, link: SetupLink, record: dict, dialog: dict | None) -> None:
        """Every answer, from any client, in the journal with who gave it.
        A backend that was down misses
        it; the session file still has it."""
        if record.get("type") != "dialog_closed" or not record.get("answer") or not link.campaign:
            return
        answer = record["answer"]
        args = ((dialog or {}).get("tool") or {}).get("args") or {}
        header = args.get("header") or "a question"
        options = args.get("options") or []
        if "chose" in answer:
            n = answer["chose"]
            label = options[n - 1].get("label") if isinstance(n, int) and 0 < n <= len(options) else None
            said = f"chose {n}" + (f" ({label})" if label else "")
        elif "wrote" in answer:
            said = f"wrote: {answer['wrote']}"
        elif "label" in answer:
            said = f"chose {answer['label']}"
        else:
            said = "dismissed it"
        by = answer.get("by")
        text = f"ANSWER to \"{header}\": {said}"[:7900]
        try:
            Journal(self.setup(link.name).state_dir / "journal").append(
                link.campaign, "human", text, by=by if isinstance(by, str) else None)
        except (JournalError, OSError) as e:
            logger.error("%s: the answer could not be journaled: %s", link.name, e)

    def _note_session(self, link: SetupLink, record: dict, dialog: dict | None) -> None:
        """Each chat of the campaign, with the model it runs on, in its record."""
        if record.get("type") in ("hello", "session_changed") or (
                record.get("type") == "bridge_state" and record.get("state") == "running"):
            self.background(self.record_session(link))

    async def record_session(self, link: SetupLink) -> None:
        """The current chat and its model, from pi's get_state, into the record."""
        try:
            state = await link.request({"type": "get_state"}, timeout=10)
        except (NoConnection, TimeoutError):
            return
        data = state.get("data") or {}
        model = data.get("model") or {}
        slug = link.campaign
        if not (state.get("success") and slug and data.get("sessionFile")):
            return
        try:
            if campaigns.read(self.setup(link.name).state_dir, slug) is not None:
                campaigns.note_session(self.setup(link.name).state_dir, slug, data["sessionFile"],
                                       model.get("id"))
        except (CampaignError, OSError) as e:
            logger.error("%s: the record's session could not be written: %s", link.name, e)


# ---- helpers ------------------------------------------------------------------------------

def audit(setup: Setup, event: str, who: Person, campaign: str | None = None, **args) -> None:
    AuditLog(setup.state_dir / "audit.jsonl").append(f"page.{event}", role="operator", campaign=campaign,
                                                    args={"by": who.name, **args})


def plan_running(setup: Setup) -> bool:
    return bool((read_json(setup.state_dir / "plan.json") or {}).get("running"))


def refuse_unless_quiet(lab: Lab, setup: Setup) -> None:
    """Switching campaigns only when the setup is quiet: no plan running, no
    open question, the agent not working."""
    if plan_running(setup):
        raise HTTPException(409, "a plan is running; stop it or wait for it to end first")
    if problem := lab.links[setup.name].quiet_problem():
        raise HTTPException(409, f"the setup is not quiet: {problem}")


def campaign_parts(slug: str) -> list[str]:
    if not campaigns.CAMPAIGN_NAME.fullmatch(slug or ""):
        raise HTTPException(404, "no such campaign")
    return ["campaigns", slug]


def hint_parts(slug: str) -> list[str]:
    """The folder of the hints the agent proposed in a campaign (its AGENTS.md, §8)."""
    return ["hints", "proposed", campaign_parts(slug)[1]]


def refused(e: FileRefused) -> JSONResponse:
    return JSONResponse({"refused": e.reason}, status_code=422)


def served(name: str, data: bytes) -> Response:
    """A file read through the reader, as the page gets it: an image or text
    shown, anything else downloaded, never run as a page."""
    kind = files.kind_of(name)
    headers = {"Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "no-store"}
    if kind == "image":
        media = files.IMAGES[Path(name).suffix.lower()]
    elif kind in ("text", "session"):
        media = "text/plain; charset=utf-8"
    else:
        media = "application/octet-stream"
        headers["Content-Disposition"] = "attachment"
    return Response(data, media_type=media, headers=headers)


def upload_name(original: str, folder: Path) -> str:
    """A file's name in the uploads folder: its base name in ASCII letters,
    digits and `._-`, never starting with a dot, `-2`, `-3` if taken."""
    base = UPLOAD_NAME.sub("_", Path(original or "file").name).strip("._") or "file"
    base = base[:100]
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    name, n = base, 2
    while (folder / name).exists():
        name = f"{stem}-{n}{'.' + ext if ext else ''}"
        n += 1
    return name


async def save_upload(setup: Setup, slug: str, upload: UploadFile, who: Person) -> dict:
    """A file the operator gives, into the exchange folder the agent reads
    (`uploads/<campaign>/`), recorded with its hash. Never into /scratch."""
    folder = setup.exchange_dir / "uploads" / slug
    folder.mkdir(parents=True, exist_ok=True)
    name = upload_name(upload.filename or "file", folder)
    digest, size = hashlib.sha256(), 0
    path = folder / name
    with open(path, "xb") as out:
        while chunk := await upload.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD:
                out.close()
                path.unlink()
                raise HTTPException(413, f"{upload.filename}: larger than {MAX_UPLOAD // (1024 * 1024)} MB")
            digest.update(chunk)
            out.write(chunk)
    path.chmod(0o644)
    entry = {"name": files.shown_name(upload.filename or name), "path": str(path), "size": size,
             "sha256": digest.hexdigest(), "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "by": who.name}
    campaigns.add_upload(setup.state_dir, slug, entry)
    return entry


def with_files(text: str, uploads: list[dict]) -> str:
    if not uploads:
        return text
    lines = "\n".join(f"- {u['path']}" for u in uploads)
    return f"{text}\n\nFiles I gave you (read only; copy what you need into your campaign folder):\n{lines}"


CLEAR_QUEUE_S = 5.0    # what stopping the agent waits for its queue, twice at most


async def ask(link: SetupLink, record: dict, timeout: float = 30.0) -> dict:
    try:
        reply = await link.request(record, timeout=timeout)
    except NoConnection as e:
        raise HTTPException(503, str(e)) from None
    except TimeoutError:
        raise HTTPException(504, f"{record['type']}: no answer from the agent in time") from None
    if reply.get("type") == "refused":
        raise HTTPException(409, reply.get("reason") or "refused by the bridge")
    if reply.get("success") is False:
        raise HTTPException(409, reply.get("error") or f"{record['type']} failed")
    return reply


def first_message(root: Path, parts: list[str]) -> str | None:
    """The first thing the operator wrote in a chat, shortened: the chat's name."""
    try:
        for i, line in enumerate(files.read_lines(root, parts)):
            if i > 200:
                break
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("message") if isinstance(entry, dict) else None
            if isinstance(message, dict) and message.get("role") == "user":
                content = message.get("content")
                if isinstance(content, list):
                    content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
                if isinstance(content, str) and content.strip():
                    text = files.shown_name(" ".join(content.split()))
                    return text if len(text) <= 80 else text[:79] + "…"
    except FileRefused:
        return None
    return None


def how_it_ended(root: Path, parts: list[str]) -> str:
    """How a subagent's session ended, from its last answer: "done",
    "failed: <why>", "stopped", or "unfinished" (still running, or cut off)."""
    last = None
    try:
        for line in files.read_lines(root, parts):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("message") if isinstance(entry, dict) else None
            if isinstance(message, dict) and message.get("role") in ("assistant", "toolResult", "user"):
                last = message
    except FileRefused as e:
        return e.reason
    reason = (last or {}).get("stopReason") if (last or {}).get("role") == "assistant" else None
    if reason == "stop":
        return "done"
    if reason == "error":
        return f"failed: {files.shown_name(str(last.get('errorMessage') or 'an error'))[:200]}"
    if reason == "aborted":
        return "stopped"
    return "unfinished"


def chromatogram_json(chrom) -> dict | None:
    if chrom is None:
        return None
    return {"run_uid": chrom.run_uid, "tag": chrom.tag, "row_key": chrom.row_key, "method": chrom.method,
            "injected": chrom.injected.isoformat() if chrom.injected else None,
            "units": chrom.units,
            "traces": {ch: {"t": [float(x) for x in t], "y": [float(x) for x in y]}
                       for ch, (t, y) in chrom.traces.items()}}


# ---- the app ------------------------------------------------------------------------------

def create_app(settings: Settings, *, connect=BridgeClient.connect, static_dir: Path | None = None,
               reconnect=None, chromatograms=None, gc_health=None, tiled=open_tiled) -> FastAPI:
    """`chromatograms(setup) -> ChromatogramReader`, `gc_health(setup) -> dict`
    and `tiled(setup) -> a Tiled client` (an export's) are for the tests; by
    default Tiled and the GC server are asked."""
    lab = Lab(settings, connect=connect, reconnect=reconnect)
    exports = Exports(tiled)
    for setup in settings.setups.values():
        exports.clean(setup)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await lab.start()
        try:
            yield
        finally:
            await lab.stop()

    app = FastAPI(title="GC-agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  default_response_class=JSONResponse)
    app.state.settings = settings
    app.state.lab = lab
    readers: dict[str, object] = {}

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    def link_of(name: str) -> tuple[Setup, SetupLink]:
        setup = lab.setup(name)
        return setup, lab.links[name]

    def reader(setup: Setup):
        if chromatograms is not None:
            return chromatograms(setup)
        if setup.name not in readers:
            from gc_dash.chromatogram import ChromatogramReader
            readers[setup.name] = ChromatogramReader(setup.name, setup.tiled_uri, setup.tiled_ro_key_file)
        return readers[setup.name]

    # ---- reading ----------------------------------------------------------------------------

    @app.get("/api/me")
    def me(who: Person = Depends(viewer)):
        return {"name": who.name, "role": who.role}

    @app.get("/api/setups/{name}/campaigns")
    def list_campaigns(name: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        return {"campaigns": campaigns.all_records(setup.state_dir),
                "active": campaigns.active(setup.state_dir)}

    @app.get("/api/setups/{name}/campaigns/{slug}/chats")
    def chats(name: str, slug: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        parts = ["sessions", campaign_parts(slug)[1]]
        try:
            found = files.listing(setup.scratch_dir, parts, depth=1)
        except FileRefused as e:
            if e.reason == files.NOT_FOUND:
                return {"chats": []}
            return refused(e)
        record = campaigns.read(setup.state_dir, slug) or {}
        names = {str(s.get("file", "")).rsplit("/", 1)[-1]: s.get("name") for s in record.get("sessions", [])}
        out = [{"file": e.path, "modified": e.modified, "size": e.size, "name": names.get(e.path),
                "first_message": first_message(setup.scratch_dir, [*parts, e.path])}
               for e in found if e.kind == "session"]
        return {"chats": sorted(out, key=lambda c: c["modified"], reverse=True)}

    @app.get("/api/setups/{name}/campaigns/{slug}/chats/{file}/entries")
    def chat_entries(name: str, slug: str, file: str, before: int | None = None,
                     limit: int = HISTORY_PAGE, who: Person = Depends(viewer)):
        """A chat's entries from its session file, the latest `limit` before
        `before` (an index), for loading as you scroll."""
        setup = lab.setup(name)
        parts = ["sessions", campaign_parts(slug)[1], *files.parts_of(file)] if "/" not in file else None
        if parts is None or not file.endswith(".jsonl"):
            raise HTTPException(404, "no such chat")
        limit = max(1, min(limit, 1000))
        entries = []
        try:
            for line in files.read_lines(setup.scratch_dir, parts):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("type") != "session":
                    entries.append(entry)
        except FileRefused as e:
            return refused(e)
        end = len(entries) if before is None else max(0, min(before, len(entries)))
        start = max(0, end - limit)
        return {"entries": entries[start:end], "start": start, "total": len(entries)}

    @app.get("/api/setups/{name}/campaigns/{slug}/files")
    def campaign_files(name: str, slug: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        try:
            return {"files": [e.as_dict() for e in files.listing(setup.scratch_dir, campaign_parts(slug))]}
        except FileRefused as e:
            if e.reason == files.NOT_FOUND:
                return {"files": []}
            return refused(e)

    @app.get("/api/setups/{name}/campaigns/{slug}/file")
    def campaign_file(name: str, slug: str, path: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        try:
            parts = [*campaign_parts(slug), *files.parts_of(path)]
            data = files.read_file(setup.scratch_dir, parts)
        except FileRefused as e:
            return refused(e)
        return served(parts[-1], data)

    @app.get("/api/setups/{name}/campaigns/{slug}/hints")
    def proposed_hints(name: str, slug: str, who: Person = Depends(viewer)):
        """The hints the agent proposed in this campaign, outside its folder:
        `hints/proposed/<campaign>/`. None proposed is an empty list."""
        setup = lab.setup(name)
        try:
            listed = files.listing(setup.scratch_dir, hint_parts(slug), depth=1)
        except FileRefused as e:
            if e.reason == files.NOT_FOUND:
                return {"hints": []}
            return refused(e)
        return {"hints": [e.as_dict() for e in listed if e.kind != "folder"]}

    @app.get("/api/setups/{name}/campaigns/{slug}/hint")
    def proposed_hint(name: str, slug: str, path: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        try:
            parts = [*hint_parts(slug), *files.parts_of(path)]
            data = files.read_file(setup.scratch_dir, parts)
        except FileRefused as e:
            return refused(e)
        return served(parts[-1], data)

    @app.get("/api/setups/{name}/campaigns/{slug}/analysts")
    def analysts(name: str, slug: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        out = []
        for kind in ("analysts", "reviewers"):
            parts = ["sessions", campaign_parts(slug)[1], kind]
            try:
                found = files.listing(setup.scratch_dir, parts, depth=1)
            except FileRefused:
                continue
            for e in found:
                if e.kind == "session":
                    out.append({"kind": kind, "file": f"{kind}/{e.path}", "name": e.name,
                                "modified": e.modified, "size": e.size,
                                "task": first_message(setup.scratch_dir, [*parts, e.path]),
                                "ended": how_it_ended(setup.scratch_dir, [*parts, e.path])})
        return {"analysts": sorted(out, key=lambda a: a["modified"], reverse=True)}

    @app.get("/api/setups/{name}/campaigns/{slug}/analysts/{kind}/{file}")
    def analyst_entries(name: str, slug: str, kind: str, file: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        if kind not in ("analysts", "reviewers") or not file.endswith(".jsonl"):
            raise HTTPException(404, "no such session")
        parts = ["sessions", campaign_parts(slug)[1], kind, *files.parts_of(file)]
        entries = []
        try:
            for line in files.read_lines(setup.scratch_dir, parts):
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
        except FileRefused as e:
            return refused(e)
        return {"entries": [e for e in entries if isinstance(e, dict) and e.get("type") != "session"]}

    @app.get("/api/setups/{name}/campaigns/{slug}/journal")
    def journal(name: str, slug: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        return {"entries": Journal(setup.state_dir / "journal").tail(campaign_parts(slug)[1], 200)}

    @app.get("/api/setups/{name}/campaigns/{slug}/runs")
    def runs(name: str, slug: str, who: Person = Depends(viewer)):
        """The campaign's runs: the sidecars the runner writes (the agent
        can't), each with its injections (method, row, time); not the config."""
        setup = lab.setup(name)
        folder = setup.exchange_dir / "runs" / campaign_parts(slug)[1]
        out = []
        for path in sorted(folder.glob("*_*.json")) if folder.is_dir() else []:
            sidecar = read_json(path)
            if sidecar is not None:
                out.append({"tag": path.stem, **{k: sidecar.get(k) for k in
                            ("plan", "uid", "written", "error", "injections", "raw_rows_missing")}})
        return {"runs": out}

    @app.get("/api/setups/{name}/chromatogram")
    def chromatogram(name: str, run: str | None = None, row: int | None = None,
                     who: Person = Depends(viewer)):
        """One injection's chromatogram, every channel, read on the server with
        the read-only key; the setup's last one without `run`."""
        setup = lab.setup(name)
        try:
            r = reader(setup)
            chrom = r.latest() if run is None else r.injection(run, row)
        except Exception as e:  # noqa: BLE001 -- Tiled unreachable: say so
            raise HTTPException(503, f"Tiled: {type(e).__name__}: {e}") from None
        return {"chromatogram": chromatogram_json(chrom)}

    @app.get("/api/setups/{name}/gc")
    def gc(name: str, who: Person = Depends(viewer)):
        """The GC server's own status (busy, its status), or why there is none."""
        setup = lab.setup(name)
        if gc_health is not None:
            return gc_health(setup)
        if not setup.gc_server_url:
            return {"error": "no GC server known for this setup"}
        try:
            r = httpx.get(f"{setup.gc_server_url.rstrip('/')}/health", timeout=3.0)
            r.raise_for_status()
            data = r.json()
            return {"busy": bool(data.get("busy")), "status": data.get("status")}
        except (httpx.HTTPError, ValueError) as e:
            return {"error": f"no answer from the GC server ({type(e).__name__})"}

    @app.get("/api/setups/{name}/tiled-key")
    def tiled_key(name: str, who: Person = Depends(viewer)):
        """When the read-only key expires (the month-ahead warning)."""
        setup = lab.setup(name)
        if not (setup.tiled_uri and setup.tiled_ro_key_file):
            return {"expires": None}
        from lab_agent_gate.tiled_ro import key_expiry, read_tiled_key
        try:
            return {"expires": key_expiry(setup.tiled_uri, read_tiled_key(setup.tiled_ro_key_file))}
        except (httpx.HTTPError, OSError, ValueError) as e:
            return {"expires": None, "error": type(e).__name__}

    @app.get("/api/setups/{name}/stats")
    async def stats(name: str, who: Person = Depends(viewer)):
        _, link = link_of(name)
        return (await ask(link, {"type": "get_session_stats"})).get("data")

    @app.get("/api/setups/{name}/state")
    async def state(name: str, who: Person = Depends(viewer)):
        _, link = link_of(name)
        return (await ask(link, {"type": "get_state"})).get("data")

    @app.get("/api/models")
    def models(who: Person = Depends(viewer)):
        """What a new campaign may pick: the names, the start model
        (the lab's default), the test model, each one's thinking level (null:
        none), each one's backend by name, and the subagents' roles (each
        role's model; a chat on the test model runs them on it), and how
        the page names each one that has a label. The same for every setup."""
        if settings.models is None:
            return {"start": None, "test": None, "thinking": {}, "backends": {}, "roles": {}, "labels": {}}
        return {"start": settings.models.start, "test": settings.models.test, "thinking": settings.models.thinking,
                "backends": settings.models.backends, "roles": settings.models.roles,
                "labels": settings.models.labels}

    # ---- the settings, read only ----------------------------

    def settings_path(setup: Setup, path: str) -> str:
        try:
            if settings_view.allowed(setup, path):
                return path
        except FileRefused:
            pass
        raise HTTPException(404, "not a settings file of this setup")

    @app.get("/api/settings")
    def lab_settings(who: Person = Depends(viewer)):
        """lab.yaml and models.toml: their text, each one's status against
        every setup's copy in effect, the verdict; `editable`: whether this
        person may edit them here."""
        return {**settings_view.lab_view(settings), "editable": may_edit(who)}

    @app.get("/api/settings/diff")
    def lab_settings_diff(path: str, setup: str, who: Person = Depends(viewer)):
        if path not in settings_view.LAB_FILES:
            raise HTTPException(404, "not a lab-wide settings file")
        return settings_view.diff(settings, lab.setup(setup), path)

    @app.get("/api/setups/{name}/settings")
    def setup_settings(name: str, who: Person = Depends(viewer)):
        """The setup's files and the lab-wide ones, each against its copy in
        effect; the verdict; in_effect.json; the fresh start's record."""
        return {**settings_view.setup_view(settings, lab.setup(name)), "editable": may_edit(who)}

    @app.get("/api/setups/{name}/settings/diff")
    def setup_settings_diff(name: str, path: str, who: Person = Depends(viewer)):
        setup = lab.setup(name)
        try:
            return settings_view.diff(settings, setup, settings_path(setup, path))
        except FileRefused as e:
            return refused(e)

    # ---- editing the settings, a prototype (settings_edit.py) ----------------------

    def may_edit(who: Person) -> bool:
        return settings.edit_settings and who.role == "admin"

    def edit_args(body: dict) -> tuple[Setup | None, str, str]:
        """The setup (null for the Settings page's lab-wide files), the path and the text."""
        name, path, text = body.get("setup"), body.get("path"), body.get("text")
        if not isinstance(path, str) or not isinstance(text, str) or not (name is None or isinstance(name, str)):
            raise HTTPException(400, "setup (a name or null), path and text")
        return (lab.setup(name) if name is not None else None), path, text

    @app.post("/api/settings/check")
    def settings_check(body: dict = Body(...), who: Person = Depends(admin)):
        """The loaders' verdict on an unsaved edit, as `up` would give it."""
        setup, path, text = edit_args(body)
        try:
            return settings_edit.check(settings, setup, path, text)
        except settings_edit.EditRefused as e:
            return JSONResponse(e.body(), status_code=e.status)

    @app.post("/api/settings/save")
    def settings_save(body: dict = Body(...), who: Person = Depends(admin)):
        """Save an edit into the settings folder: refused unless it loads and
        the file is still the one the editor opened (`base`, its hash)."""
        setup, path, text = edit_args(body)
        base = body.get("base")
        if not isinstance(base, str):
            raise HTTPException(400, "base: the hash of the text the edit started from")
        try:
            return settings_edit.save(settings, setup, path, text, base, who.name)
        except settings_edit.EditRefused as e:
            return JSONResponse(e.body(), status_code=e.status)

    @app.get("/api/settings/form")
    def settings_form_view(path: str, setup: str | None = None, who: Person = Depends(viewer)):
        """A settings file as the form's fields (lab.yaml, models.toml, a setup.yaml)."""
        try:
            out = settings_form.form(settings, lab.setup(setup) if setup else None, path)
        except settings_edit.EditRefused as e:
            return JSONResponse(e.body(), status_code=e.status)
        editable = may_edit(who)
        return {**out, "editable": editable,
                "settings_dir": str(settings.settings_dir) if editable and settings.settings_dir else None}

    @app.post("/api/settings/form/apply")
    def settings_form_apply(body: dict = Body(...), who: Person = Depends(admin)):
        """The file's text with the form's changes, and the loaders' verdict;
        nothing saved (the page saves the text through /api/settings/save)."""
        name, path, base, changes = body.get("setup"), body.get("path"), body.get("base"), body.get("changes")
        if not isinstance(path, str) or not isinstance(base, str) or not (name is None or isinstance(name, str)):
            raise HTTPException(400, "setup (a name or null), path, base and changes")
        try:
            return settings_form.apply(settings, lab.setup(name) if name else None, path, base, changes)
        except settings_edit.EditRefused as e:
            return JSONResponse(e.body(), status_code=e.status)

    @app.get("/api/setups/{name}/settings/file")
    def setup_settings_file(name: str, path: str, who: Person = Depends(viewer)):
        """A settings file's bytes, for an image: the settings folder's, or
        the copy's for a file deleted since."""
        setup = lab.setup(name)
        path = settings_path(setup, path)
        try:
            data = (settings_view.read(settings.settings_dir, path)
                    or settings_view.read(settings_view.copy_in_effect(setup), path))
        except FileRefused as e:
            return refused(e)
        if data is None:
            raise HTTPException(404, "not found")
        headers = {"Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "no-store"}
        kind = files.kind_of(path)
        media = (files.IMAGES[Path(path).suffix.lower()] if kind == "image"
                 else "text/plain; charset=utf-8" if kind == "text" else "application/octet-stream")
        if kind not in ("image", "text"):
            headers["Content-Disposition"] = "attachment"
        return Response(data, media_type=media, headers=headers)

    def exported(name: str, slug: str) -> Setup:
        setup = lab.setup(name)
        campaign_parts(slug)
        if campaigns.read(setup.state_dir, slug) is None:
            raise HTTPException(404, "no such campaign")
        return setup

    @app.get("/api/setups/{name}/campaigns/{slug}/export")
    def export_state(name: str, slug: str, who: Person = Depends(viewer)):
        """The campaign's export: none, preparing, ready, refused or large (exports.py)."""
        return exports.state(exported(name, slug), slug)

    @app.post("/api/setups/{name}/campaigns/{slug}/export")
    def export_start(name: str, slug: str, body: dict = Body(default={}), who: Person = Depends(viewer)):
        """Builds the campaign's zip, unless a build of it is going on; past
        2 GB only with `large`. A viewer's too (the header)."""
        setup = exported(name, slug)
        large = body.get("large") is True
        if exports.claim(setup, slug, who.name):
            audit(setup, "export", who, slug, large=large)
            exports.start(setup, slug, who.name, large)
        return exports.state(setup, slug)

    @app.get("/api/setups/{name}/campaigns/{slug}/export/zip")
    def export_zip(name: str, slug: str, who: Person = Depends(viewer)):
        """The kept zip, downloaded, never shown."""
        setup = exported(name, slug)
        path = exports.zip_of(setup, slug)
        if not path.is_file():
            raise HTTPException(404, "no export of this campaign yet")
        return FileResponse(path, media_type="application/zip", filename=f"{slug}.zip",
                            headers={"Content-Security-Policy": "default-src 'none'; sandbox",
                                     "Cache-Control": "no-store"})

    # ---- acting -----------------------------------------------------------------------------

    @app.post("/api/setups/{name}/message")
    async def message(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        """A message to the agent: a prompt when it is idle, a steer while it
        works. With `new_chat`, the first message of a new chat: "+ New
        chat" makes nothing until then, so a new chat is only ever made with
        its first message. pi's new session (ending the open questions if
        `end_open_questions` says so), the model and thinking level the chat
        had (pi's new session would start on its start model), then the
        prompt; refused while the agent works."""
        setup, link = link_of(name)
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_MESSAGE:
            raise HTTPException(422, "a message is some text")
        uploads = [u for u in body.get("uploads") or [] if isinstance(u, dict) and isinstance(u.get("path"), str)]
        if body.get("new_chat") is True:
            if link.working:
                raise HTTPException(409, "the agent is working: start the new chat when its turn is done")
            await start_new_chat(setup, link, who, end_open_questions=body.get("end_open_questions") is True)
            kind = "prompt"
        else:
            kind = "steer" if link.working else "prompt"
        await ask(link, {"type": kind, "message": with_files(text, uploads)})
        audit(setup, "message", who, link.campaign, kind=kind, chars=len(text))
        return {"sent": kind}

    @app.post("/api/setups/{name}/campaigns")
    async def new_campaign(name: str, title: str = Form(...),
                           model: str | None = Form(default=None), thinking: str | None = Form(default=None),
                           who: Person = Depends(operator)):
        """A new campaign from its name: refused unless the setup is
        quiet and no plan runs. The record (its slug from the date and the
        name), the active file, switch_campaign, then the model and its
        thinking level if the operator picked others than the start model's,
        in that order. No message: the first one, and the files, come from
        the campaign's chat."""
        setup, link = link_of(name)
        if problem := campaigns.title_problem(title):
            raise HTTPException(422, f"the campaign's name: {problem}")
        offered = settings.models.thinking if settings.models else {}
        if model is not None and model not in offered:
            raise HTTPException(422, f"no model {model!r} on offer")
        if thinking is not None:
            chosen = model or (settings.models.start if settings.models else None)
            if thinking not in THINKING or offered.get(chosen) is None:
                raise HTTPException(422, f"{chosen or 'the model'} takes no thinking level {thinking!r}")
        refuse_unless_quiet(lab, setup)
        scratch = setup.scratch_dir

        def taken(slug: str) -> bool:
            return any(p.exists() for p in (scratch / "campaigns" / slug, scratch / "sessions" / slug,
                                            setup.exchange_dir / "runs" / slug,
                                            setup.state_dir / "journal" / f"{slug}.jsonl"))

        record = campaigns.create(setup.state_dir, title, who.name, also_taken=taken)
        slug = record["slug"]
        previous = campaigns.active(setup.state_dir)
        campaigns.set_active(setup.state_dir, slug, who.name)
        try:
            await ask(link, {"type": "switch_campaign"}, timeout=60)
        except HTTPException:
            campaigns.restore_active(setup.state_dir, previous)
            raise
        audit(setup, "new_campaign", who, slug, model=model, thinking=thinking)
        await wait_running(link, slug)
        if model is not None or thinking is not None:
            await set_model(link, model or settings.models.start, thinking)
        return {"campaign": record}

    async def wait_running(link: SetupLink, slug: str, timeout: float = 120.0) -> None:
        """After a switch: until pi runs on the new campaign."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not (link.campaign == slug and link.bridge.get("state") == "running"):
            if loop.time() > deadline:
                raise HTTPException(504, "the agent did not start on the new campaign in time")
            await asyncio.sleep(0.1)

    @app.post("/api/setups/{name}/uploads")
    async def upload(name: str, files_: list[UploadFile] = File(..., alias="files"),
                     who: Person = Depends(operator)):
        setup, link = link_of(name)
        slug = campaigns.active_campaign(setup.state_dir)
        if not slug or campaigns.read(setup.state_dir, slug) is None:
            raise HTTPException(409, "no active campaign to give files to")
        saved = [await save_upload(setup, slug, u, who) for u in files_]
        audit(setup, "upload", who, slug, files=[u["name"] for u in saved])
        return {"uploads": saved}

    @app.post("/api/setups/{name}/answer")
    async def answer(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        """An answer to a question, with who gave it; a hold
        stops a timed card's clock."""
        setup, link = link_of(name)
        dialog_id, given = body.get("dialog_id"), body.get("answer")
        if not isinstance(dialog_id, str) or not isinstance(given, dict) or len(given) != 1:
            raise HTTPException(422, "an answer is a dialog_id and one of chose, wrote, dismissed, hold")
        (key, value), = given.items()
        ok = ((key == "chose" and isinstance(value, int) and not isinstance(value, bool) and value >= 1)
              or (key == "wrote" and isinstance(value, str) and value.strip() and len(value) <= 4000)
              or (key in ("dismissed", "hold") and value is True))
        if not ok:
            raise HTTPException(422, "an answer is one of chose (a number), wrote (text), dismissed, hold")
        try:
            reply = await link.answer(dialog_id, value=json.dumps({key: value, "by": who.name}))
        except NoConnection as e:
            raise HTTPException(503, str(e)) from None
        except TimeoutError:
            raise HTTPException(504, "the answer: nothing back from the agent in time") from None
        if reply.get("type") == "refused":
            raise HTTPException(409, reply.get("reason") or "refused")
        audit(setup, "answer", who, link.campaign, kind=key)
        return {"answered": key}

    @app.post("/api/setups/{name}/pause")
    async def pause(name: str, who: Person = Depends(operator)):
        """Pause the agent: its turn is aborted; a running plan goes on. As
        Esc in pi: the messages still queued (steers) are taken off first,
        or pi would go on with them after the abort, and their text is
        given back for the box (pi's docs/rpc-commands.md, clear_queue).
        The abort is sent even when they can't be taken off, after a second
        try: `queue_kept` then says why, since pi may go on with them."""
        setup, link = link_of(name)
        queue, kept = {}, None
        for _ in range(2):
            try:
                queue = (await ask(link, {"type": "clear_queue"}, timeout=CLEAR_QUEUE_S)).get("data") or {}
            except HTTPException as e:
                kept = e.detail
            else:
                kept = None
                break
        queued = [t for t in [*queue.get("steering", []), *queue.get("followUp", [])] if isinstance(t, str)]
        await ask(link, {"type": "abort"})
        why = {} if kept is None else {"queue_kept": kept}
        audit(setup, "pause", who, link.campaign, queued=len(queued), **why)
        return {"paused": True, "queued": queued, **why}

    async def current_model(link: SetupLink) -> tuple[str | None, str | None]:
        """The chat's model and thinking level, as pi says (get_state)."""
        data = (await ask(link, {"type": "get_state"})).get("data") or {}
        return (data.get("model") or {}).get("id"), data.get("thinkingLevel")

    async def set_model(link: SetupLink, model: str, thinking: str | None) -> None:
        """pi's model from now on, then its thinking level (a model that has none gets none)."""
        await ask(link, {"type": "set_model", "provider": PROVIDER, "modelId": model})
        if thinking is not None:
            await ask(link, {"type": "set_thinking_level", "level": thinking})
        await lab.record_session(link)      # set_model raises no event of its own

    async def start_new_chat(setup: Setup, link: SetupLink, who: Person, end_open_questions: bool) -> None:
        """pi's new session, on the model and thinking level the chat had."""
        model, thinking = await current_model(link)
        record = {"type": "new_session"}
        if end_open_questions:
            record["end_open_questions"] = True
        await ask(link, record)
        offered = settings.models.thinking if settings.models else {}
        if model in offered:
            await set_model(link, model, thinking if offered[model] is not None else None)
        audit(setup, "new_chat", who, link.campaign, model=model, thinking=thinking)

    @app.post("/api/setups/{name}/model")
    async def switch_model(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        """The chat's model, and its thinking level, from the next turn on (
        the picker in the message box). Only a name models.toml offers, a level
        only for a model that has one; refused while the agent works. The
        switch goes into the journal under the person's name ("MODEL: glm,
        thinking off"): the model is part of what made a result."""
        setup, link = link_of(name)
        model, thinking = body.get("model"), body.get("thinking")
        offered = settings.models.thinking if settings.models else {}
        if model not in offered:
            raise HTTPException(422, f"no model {model!r} on offer")
        if thinking is not None and (thinking not in THINKING or offered[model] is None):
            raise HTTPException(422, f"{model} takes no thinking level {thinking!r}")
        slug = link.campaign
        if not slug:
            raise HTTPException(409, "no active campaign")
        if link.bridge.get("working"):
            raise HTTPException(409, "the agent is working: switch the model when its turn is done")
        level = thinking if thinking is not None else offered[model]
        await set_model(link, model, level)
        said = f"MODEL: {model}" + (f", thinking {level}" if level else ", no thinking")
        try:
            operator_actions.note(setup.state_dir, slug, said, who.name)
        except JournalError as e:
            raise HTTPException(422, str(e)) from None
        audit(setup, "model", who, slug, model=model, thinking=level)
        return {"model": model, "thinking": level}

    @app.post("/api/setups/{name}/campaigns/{slug}/chats/{file}/name")
    async def name_chat(name: str, slug: str, file: str, body: dict = Body(...), who: Person = Depends(operator)):
        """A chat's name in the campaign's record; an empty one takes it
        away, and the page names the chat by its first message again."""
        setup = lab.setup(name)
        campaign_parts(slug)
        if "/" in file or not file.endswith(".jsonl"):
            raise HTTPException(404, "no such chat")
        try:
            record = campaigns.name_chat(setup.state_dir, slug, f"/scratch/sessions/{slug}/{file}", body.get("name", ""))
        except CampaignError as e:
            raise HTTPException(422, str(e)) from None
        audit(setup, "name_chat", who, slug, file=file)
        return {"campaign": record}

    @app.post("/api/setups/{name}/chats/resume")
    async def resume_chat(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        setup, link = link_of(name)
        file, slug = body.get("file"), link.campaign
        if not slug or not isinstance(file, str) or "/" in file or not file.endswith(".jsonl"):
            raise HTTPException(422, "a chat of the active campaign")
        record = {"type": "switch_session", "sessionPath": f"/scratch/sessions/{slug}/{file}"}
        if body.get("end_open_questions") is True:
            record["end_open_questions"] = True
        await ask(link, record)
        audit(setup, "resume_chat", who, slug, file=file)
        return {"ok": True}

    @app.post("/api/setups/{name}/compact")
    async def compact(name: str, body: dict = Body(default={}), who: Person = Depends(operator)):
        setup, link = link_of(name)
        record = {"type": "compact"}
        instructions = body.get("instructions")
        if isinstance(instructions, str) and instructions.strip():
            record["customInstructions"] = instructions[:2000]
        await ask(link, record, timeout=600)
        audit(setup, "compact", who, link.campaign)
        return {"ok": True}

    @app.post("/api/setups/{name}/campaigns/{slug}/activate")
    async def activate(name: str, slug: str, who: Person = Depends(operator)):
        """Make another campaign the active one: only when the setup is quiet."""
        setup, link = link_of(name)
        campaign_parts(slug)
        if campaigns.read(setup.state_dir, slug) is None:
            raise HTTPException(404, "no such campaign")
        refuse_unless_quiet(lab, setup)
        previous = campaigns.active(setup.state_dir)
        campaigns.set_active(setup.state_dir, slug, who.name)
        try:
            await ask(link, {"type": "switch_campaign"}, timeout=60)
        except HTTPException:
            campaigns.restore_active(setup.state_dir, previous)
            raise
        audit(setup, "activate", who, slug)
        return {"active": slug}

    @app.post("/api/setups/{name}/campaigns/{slug}/title")
    async def rename(name: str, slug: str, body: dict = Body(...), who: Person = Depends(operator)):
        setup = lab.setup(name)
        campaign_parts(slug)
        try:
            record = campaigns.rename(setup.state_dir, slug, body.get("title"))
        except CampaignError as e:
            raise HTTPException(422, str(e)) from None
        audit(setup, "rename", who, slug)
        return {"campaign": record}

    @app.post("/api/setups/{name}/note")
    async def note(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        """A note in the journal under the person's name, without starting a
        turn; "also tell the agent" sends it as a message too."""
        setup, link = link_of(name)
        slug = campaigns.active_campaign(setup.state_dir)
        text = body.get("text")
        if not slug:
            raise HTTPException(409, "no active campaign")
        if not isinstance(text, str):
            raise HTTPException(422, "a note is some text")
        try:
            entry = operator_actions.note(setup.state_dir, slug, text, who.name)
        except JournalError as e:
            raise HTTPException(422, str(e)) from None
        told = None
        if body.get("tell_agent") is True:
            told = "steer" if link.working else "prompt"
            await ask(link, {"type": told, "message": f"A note from {who.name} in the journal: {text}"})
        return {"seq": entry["seq"], "told": told}

    @app.post("/api/setups/{name}/stop-run")
    async def stop_run(name: str, who: Person = Depends(operator)):
        """Stop the run before its next injection (`plan stop`), with the name."""
        setup = lab.setup(name)
        return operator_actions.stop_plan(setup.state_dir, who.name)

    @app.post("/api/setups/{name}/emergency-stop")
    async def emergency_stop(name: str, who: Person = Depends(operator)):
        """The kill switch: `KILL` written and audited, nothing else.
        The runner closes the gas; the page shows the flows as read."""
        setup = lab.setup(name)
        return operator_actions.engage(setup.state_dir, who.name)

    @app.post("/api/setups/{name}/emergency-stop/clear")
    async def clear_emergency_stop(name: str, body: dict = Body(...), who: Person = Depends(operator)):
        """Refused unless the body carries the setup's name, typed."""
        setup = lab.setup(name)
        if body.get("typed") != setup.name:
            raise HTTPException(422, f"type the setup's name, {setup.name}, to clear its emergency stop")
        return operator_actions.clear_in(setup.state_dir, who.name)

    @app.post("/api/stop-all")
    async def stop_all(who: Person = Depends(operator)):
        """The emergency stop of every setup; each one's failure doesn't stop the others."""
        out = {}
        for setup in settings.setups.values():
            try:
                out[setup.name] = operator_actions.engage(setup.state_dir, who.name)
            except Exception as e:  # noqa: BLE001 -- the next setup's switch must still be engaged
                out[setup.name] = {"error": f"{type(e).__name__}: {e}"}
        return out

    # ---- the tabs ---------------------------------------------------------------------------

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        tab = lab.hub.join(lab.snapshots)

        async def drain_incoming():
            # the browser sends nothing that matters here; reading notices it left
            try:
                while True:
                    await websocket.receive_text()
            except WebSocketDisconnect:
                tab.close()

        reading = asyncio.create_task(drain_incoming())
        try:
            while (message := await tab.next()) is not None:
                await websocket.send_text(json.dumps(message, default=str))     # ASCII, as JSONResponse
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            lab.hub.leave(tab)
            reading.cancel()
            with contextlib.suppress(Exception):
                await websocket.close()

    # ---- the page itself --------------------------------------------------------------------

    if static_dir is not None and (Path(static_dir) / "index.html").is_file():
        static_root = Path(static_dir).resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def page(path: str, who: Person = Depends(viewer)):
            if path.startswith("api/"):
                raise HTTPException(404, "no such route")
            candidate = (static_root / path).resolve()
            if path and candidate.is_relative_to(static_root) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(static_root / "index.html", headers={"Cache-Control": "no-store"})

    return Guard(app, settings)
