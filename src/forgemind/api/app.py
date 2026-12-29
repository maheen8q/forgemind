"""Routes. No workflow logic here.

There is no login, so the server is for this computer only: it refuses other Host names
(DNS rebinding) and cross-origin writes (a web page you visit cannot start runs).
Browser fix approval additionally requires FORGEMIND_ALLOWED_FOLDERS, exact diff_hash,
and a single-use approval code printed only to the server terminal.
"""

import asyncio
import base64
import binascii
import io
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import memory
from ..core import workflows
from ..core.runs import DONE, RunService, RunStore
from ..execution import fix
from ..execution.__main__ import load_proposal, record_apply
from ..execution.tasks import STATUSES, TaskStore
from ..hackathon import graph as session_graph, rules as session_rules
from ..rulebook.document import strip_headers
from ..hackathon.schemas import StageName
from ..hackathon.store import SessionStore
from ..memory.__main__ import propose_record
from ..memory.store import KINDS

LOCAL_HOSTS = ["127.0.0.1", "localhost", "testserver"]
UI = Path(__file__).parent / "static"  # built from web/
CODE_TTL_SECONDS = 600


class StartRun(BaseModel):
    workflow: str
    inputs: dict


class NewEntry(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: Literal[KINDS]
    project: str | None = None
    supersedes: int | None = None


class FromRun(BaseModel):
    run_id: str


class NewSession(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    project: str = Field(min_length=1, max_length=100)
    idea: str = Field("", max_length=50_000)
    members: int | None = Field(default=None, ge=1, le=100)
    hours: float | None = Field(default=None, gt=0, le=1000)
    deadline: str = Field("", max_length=120)
    repo_url: str = Field("", max_length=500)


class UpdateSession(BaseModel):
    idea: str | None = Field(default=None, max_length=50_000)
    members: int | None = Field(default=None, ge=1, le=100)
    hours: float | None = Field(default=None, gt=0, le=1000)
    deadline: str | None = Field(default=None, max_length=120)
    repo_url: str | None = Field(default=None, max_length=500)


class AttachRun(BaseModel):
    stage: StageName
    run_id: str
    input_run_ids: list[str] = Field(default_factory=list)


class RunStage(BaseModel):
    stage: StageName
    inputs: dict
    allow_in_flight: bool = False


class TaskStatusBody(BaseModel):
    status: Literal[STATUSES]


class ProposeFixBody(BaseModel):
    folder: str = Field(min_length=1, max_length=500)
    project: str | None = Field(default=None, max_length=100)


class ExtractDocumentBody(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1)


class ApplyFixBody(BaseModel):
    diff_hash: str = Field(min_length=64, max_length=64)
    code: str = Field(min_length=4, max_length=64)


def _allowed_roots() -> list[Path]:
    raw = os.getenv("FORGEMIND_ALLOWED_FOLDERS", "")
    roots: list[Path] = []
    # Split on semicolon or comma only (Windows drive letters contain ':').
    for chunk in raw.replace(";", ",").split(","):
        text = chunk.strip()
        if text:
            try:
                p = Path(text).resolve()
                if p.is_dir():
                    roots.append(p)
            except OSError:
                continue
    return roots


def _check_allowed(raw_folder: str) -> Path:
    roots = _allowed_roots()
    if not roots:
        raise HTTPException(
            403,
            "browser fixes are disabled: set FORGEMIND_ALLOWED_FOLDERS to allow-listed directories",
        )
    try:
        candidate = Path(raw_folder).resolve()
    except OSError:
        raise HTTPException(403, "folder is not in FORGEMIND_ALLOWED_FOLDERS") from None
    if not candidate.is_dir():
        raise HTTPException(422, "folder does not exist")
    if not any(candidate == r or r in candidate.parents for r in roots):
        raise HTTPException(403, "folder is not in FORGEMIND_ALLOWED_FOLDERS")
    return candidate


def create_app(service: RunService | None = None) -> FastAPI:
    service = service or RunService(RunStore(memory.default_path()))
    service.store.close_orphans()
    pending_codes: dict[str, tuple[str, str, float]] = {}
    code_lock = threading.Lock()

    app = FastAPI(title="ForgeMind", version="0.3.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
                return JSONResponse({"detail": "cross-origin request refused"}, 403)
            # A plain HTML form cannot send this type, so it cannot forge a write.
            if request.method != "DELETE" and not request.headers.get(
                    "content-type", "").startswith("application/json"):
                return JSONResponse({"detail": "send application/json"}, 415)
        return await call_next(request)

    def store() -> memory.Store:
        return memory.Store(service.store.path)

    def tasks_store() -> TaskStore:
        return TaskStore(service.store.path)

    def run_or_404(run_id: str) -> dict:
        row = service.store.get(run_id)
        if not row:
            raise HTTPException(404, "no such run")
        return row

    MAX_DOC_BYTES = 15 * 1024 * 1024
    ALLOWED_DOC_EXTS = {".pdf", ".md", ".txt"}

    @app.post("/api/documents/extract")
    def extract_document(body: ExtractDocumentBody):
        filename = Path(body.filename).name[:160] or "document.pdf"
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_DOC_EXTS:
            raise HTTPException(400, "Only .pdf, .md, and .txt files are supported.")
        try:
            raw = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "Invalid base64 file content.") from None
        if not raw:
            raise HTTPException(400, "Uploaded file is empty.")
        if len(raw) > MAX_DOC_BYTES:
            raise HTTPException(400, "File exceeds the 15 MB limit.")
        if ext == ".pdf":
            if not raw.startswith(b"%PDF-"):
                raise HTTPException(400, "File does not look like a valid PDF.")
            try:
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(raw))
                page_texts = [page.extract_text() or "" for page in reader.pages]
                pages = len(reader.pages) or 1
                extracted = strip_headers(page_texts).strip()
            except Exception as exc:
                raise HTTPException(400, f"Could not read PDF: {exc}") from None
            if not extracted:
                raise HTTPException(400, f"No text found in {filename} (a scanned PDF needs OCR).")
        else:
            if b"\0" in raw:
                raise HTTPException(400, "File appears to be binary rather than plain text.")
            extracted = raw.decode("utf-8-sig", errors="replace").strip()
            pages = 1
            if not extracted:
                raise HTTPException(400, f"No text found in {filename}.")
        return {"filename": filename, "pages": pages, "text": extracted, "chars": len(extracted)}

    @app.get("/api/workflows")
    def list_workflows():
        return [
            {
                "name": w.name,
                "title": w.title,
                "read_only": w.read_only,
                "requires_approval": w.requires_approval,
                "inputs": w.inputs.model_json_schema(),
            }
            for w in workflows.REGISTRY.values()
        ]

    @app.post("/api/runs", status_code=202)
    def start_run(body: StartRun):
        # A caller of the API must not be able to read arbitrary folders on this computer.
        if body.workflow in ("repository", "opensource") and not workflows.is_remote_target(
                str(body.inputs.get("target", ""))):
            raise HTTPException(422, "the API accepts GitHub URLs only")
        if body.workflow == "fix":
            raise HTTPException(422, "fix runs from the command line or /api/fixes/propose")
        try:
            return {"run_id": service.submit(body.workflow, body.inputs)}
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_url=False, include_context=False,
                                                include_input=False)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get("/api/runs")
    def list_runs(limit: int = 50):
        return service.store.recent(max(1, min(limit, 200)))

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        row = run_or_404(run_id)
        row["inputs"] = json.loads(row["inputs"])
        row["record"] = json.loads(row["record"]) if row["record"] else None
        row["events"] = service.store.events(run_id)
        return row

    @app.get("/api/runs/{run_id}/report", response_class=PlainTextResponse)
    def get_report(run_id: str):
        row = run_or_404(run_id)
        if not row["markdown"]:
            raise HTTPException(409, f"run is {row['status']}; there is no report")
        return row["markdown"]

    @app.get("/api/runs/{run_id}/events")
    async def stream_events(run_id: str, request: Request):
        """Typed SSE: stage | tool_call | error events, then end with is_error."""
        run_or_404(run_id)
        last = request.headers.get("last-event-id", "0")
        seen = int(last) if last.isdigit() else 0

        async def events():
            nonlocal seen
            while not await request.is_disconnected():
                row = service.store.get(run_id)  # read before the events
                if row is None:
                    end_data = {"status": "missing", "is_error": True}
                    yield f"event: end\ndata: {json.dumps(end_data)}\n\n"
                    return
                status = row["status"]
                for e in service.store.events(run_id, after=seen):
                    seen = e["seq"]
                    kind = e.get("kind") or "stage"
                    payload = {**e, "is_error": kind == "error"}
                    yield f"id: {seen}\nevent: {kind}\ndata: {json.dumps(payload)}\n\n"
                if status in DONE:
                    end_data = {"status": status, "is_error": status in ("failed", "interrupted")}
                    yield f"event: end\ndata: {json.dumps(end_data)}\n\n"
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/memory")
    def list_memory(project: str | None = None, history: bool = False):
        return store().entries(project, history=history)

    @app.post("/api/memory", status_code=201)
    def add_memory(body: NewEntry):
        try:
            return {"id": store().add(body.text, body.kind, body.project,
                                      supersedes=body.supersedes)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/memory/propose", status_code=201)
    def propose_memory(body: FromRun):
        row = run_or_404(body.run_id)
        if row["workflow"] != "scrutiny" or not row["record"]:
            raise HTTPException(422, "proposals come from a finished scrutiny run")
        try:
            record = json.loads(row["record"])
            return {"proposed": propose_record(store(), record, None)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/memory/{entry_id}/approve")
    def approve(entry_id: int):
        try:
            store().approve(entry_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"approved": entry_id}

    @app.delete("/api/memory/{entry_id}")
    def forget(entry_id: int):
        try:
            store().forget(entry_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        return {"forgotten": entry_id}

    # --- Tasks API ---
    @app.get("/api/tasks/projects")
    def list_task_projects():
        ts = tasks_store()
        with ts._db() as db:
            rows = db.execute("SELECT DISTINCT project FROM tasks ORDER BY project").fetchall()
        return [r[0] for r in rows]

    @app.get("/api/tasks")
    def list_tasks(project: str):
        return [t.model_dump() for t in tasks_store().tasks(project)]

    @app.patch("/api/tasks/{task_id}")
    def update_task_status(task_id: int, body: TaskStatusBody):
        try:
            tasks_store().set_status(task_id, body.status)
        except ValueError as exc:
            msg = str(exc)
            code = 404 if msg.startswith("no task ") else 409
            raise HTTPException(code, msg) from None
        return {"id": task_id, "status": body.status}

    # --- Allow-listed fix approval API (hash + server-printed one-time code) ---
    @app.get("/api/fixes/allowed-folders")
    def allowed_folders():
        return [str(p) for p in _allowed_roots()]

    @app.get("/api/fixes")
    def list_fixes(limit: int = 50):
        rows = [r for r in service.store.recent(max(1, min(limit, 200))) if r["workflow"] == "fix"]
        items: list[dict] = []
        for summary_row in rows:
            full = service.store.get(summary_row["id"]) or summary_row
            rec = json.loads(full["record"]) if full.get("record") else {}
            prop = rec.get("proposal") or {}
            applied = any(e["stage"] == "applied" for e in service.store.events(full["id"]))
            items.append({
                "run_id": full["id"],
                "status": full["status"],
                "project": full.get("project"),
                "created_at": full["created_at"],
                "root": rec.get("root"),
                "passed": rec.get("passed"),
                "diff_hash": rec.get("diff_hash"),
                "applied": applied,
                "diagnosis": prop.get("diagnosis"),
                "error": full.get("error"),
            })
        return items

    @app.post("/api/fixes/propose", status_code=202)
    def propose_fix_api(body: ProposeFixBody):
        folder = _check_allowed(body.folder)
        inputs: dict = {"folder": str(folder)}
        if body.project:
            inputs["project"] = body.project
        try:
            return {"run_id": service.submit("fix", inputs)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/fixes/{run_id}/request-code")
    def request_fix_code(run_id: str):
        run_or_404(run_id)
        try:
            proposal, expected_hash, _ = load_proposal(run_id, service.store)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        _check_allowed(proposal.root)
        try:
            actual_diff = fix.preview(proposal, expected_hash)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        code = secrets.token_urlsafe(9)
        with code_lock:
            pending_codes[run_id] = (code, expected_hash, time.monotonic() + CODE_TTL_SECONDS)
        # Printed ONLY on the server terminal — never returned in HTTP response.
        print(f"[ForgeMind approval] run={run_id} diff={expected_hash[:12]} code={code}",
              flush=True)
        return {
            "run_id": run_id,
            "diff_hash": expected_hash,
            "diff": actual_diff,
            "root": proposal.root,
            "expires_in_seconds": CODE_TTL_SECONDS,
        }

    @app.post("/api/fixes/{run_id}/apply")
    def apply_fix_api(run_id: str, body: ApplyFixBody):
        run_or_404(run_id)
        try:
            proposal, expected_hash, source_run_id = load_proposal(run_id, service.store)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        _check_allowed(proposal.root)
        if body.diff_hash != expected_hash:
            raise HTTPException(409, "diff_hash does not match the recorded proposal")
        with code_lock:
            entry = pending_codes.get(run_id)
            if not entry:
                raise HTTPException(403, "no pending approval code; request a code first")
            stored_code, stored_hash, expires_at = entry
            if time.monotonic() > expires_at:
                pending_codes.pop(run_id, None)
                raise HTTPException(403, "approval code expired; request a new code")
            if body.diff_hash != stored_hash or not secrets.compare_digest(
                    body.code.strip(), stored_code):
                raise HTTPException(403, "invalid approval code")
            pending_codes.pop(run_id, None)
        try:
            shown = fix.preview(proposal, expected_hash)
            changed = fix.apply(proposal, expected_hash)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        apply_id = record_apply(service.store, proposal, changed, fix.diff_hash(shown),
                                run_id, source_run_id)
        return {"run_id": run_id, "apply_id": apply_id, "changed": changed}

    # --- Hackathon session orchestration API ---
    def sessions() -> SessionStore:
        return SessionStore(service.store.path)

    def session_or_404(session_id: str):
        view = session_graph.load_session_view(session_id, sessions(), service.store)
        if view is None:
            raise HTTPException(404, "no such session")
        return view

    @app.get("/api/sessions")
    def list_sessions():
        store_s = sessions()
        return [
            session_graph.load_session_view(s.id, store_s, service.store).model_dump()
            for s in store_s.list()
        ]

    def _validate_repo_url(url: str) -> str:
        clean = url.strip()
        if clean and not workflows.is_remote_target(clean):
            raise HTTPException(422, "repo_url must be a GitHub URL")
        return clean

    @app.post("/api/sessions", status_code=201)
    def create_session(body: NewSession):
        repo_url = _validate_repo_url(body.repo_url)
        try:
            s = sessions().create(
                body.name,
                body.project,
                body.idea,
                members=body.members,
                hours=body.hours,
                deadline=body.deadline,
                repo_url=repo_url,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return session_graph.load_session_view(s.id, sessions(), service.store).model_dump()

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str):
        return session_or_404(session_id).model_dump()

    @app.patch("/api/sessions/{session_id}")
    def update_session(session_id: str, body: UpdateSession):
        session_or_404(session_id)
        updates: dict[str, object] = {}
        for field in ("idea", "members", "hours", "deadline", "repo_url"):
            if field in body.model_fields_set:
                val = getattr(body, field)
                if field == "repo_url":
                    val = _validate_repo_url(str(val or ""))
                elif field in ("idea", "deadline") and val is None:
                    val = ""
                updates[field] = val
        try:
            sessions().update_profile(session_id, **updates)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return session_or_404(session_id).model_dump()

    @app.post("/api/sessions/{session_id}/attach")
    def attach_session_run(session_id: str, body: AttachRun):
        session_or_404(session_id)
        run_or_404(body.run_id)
        try:
            sessions().attach(session_id, body.stage, body.run_id, body.input_run_ids)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return session_or_404(session_id).model_dump()

    @app.post("/api/sessions/{session_id}/run-stage", status_code=202)
    def run_session_stage(session_id: str, body: RunStage):
        view = session_or_404(session_id)
        effective_target = str(body.inputs.get("target") or "").strip()
        if not effective_target and body.stage == "repository":
            effective_target = view.session.repo_url
        if body.stage in ("repository", "opensource") and not workflows.is_remote_target(
                effective_target):
            raise HTTPException(422, "the API accepts GitHub URLs only")
        if body.stage == "fix":
            raise HTTPException(422, "fix runs from the command line or /api/fixes/propose")
        if not body.allow_in_flight:
            waiting = session_rules.in_flight_upstream(body.stage, view.runs)
            if waiting:
                labels = ", ".join(f"{r.stage} ({r.run_id})" for r in waiting)
                raise HTTPException(
                    409,
                    f"upstream stage(s) still running: {labels}. "
                    f"Wait for them to finish before running {body.stage}, "
                    f"or confirm allow_in_flight to run without their results.",
                )
        run_id: str | None = None

        def _rollback() -> None:
            if run_id is not None:
                try:
                    sessions().detach(session_id, run_id)
                except Exception:
                    pass
                service.store.delete_queued(run_id)

        try:
            inputs, used_ids = session_graph.prepare_stage_inputs(
                body.stage, body.inputs, session_id, sessions(), service.store
            )
            run_id, spec, parsed = service.prepare_for_session(
                session_id, body.stage, inputs, used_ids,
            )
            service.enqueue(run_id, spec, parsed)
            return {"run_id": run_id, "input_run_ids": used_ids}
        except ValidationError as exc:
            _rollback()
            raise HTTPException(422, exc.errors(include_url=False, include_context=False,
                                                include_input=False)) from None
        except ValueError as exc:
            _rollback()
            raise HTTPException(422, str(exc)) from None
        except Exception:
            _rollback()
            raise

    if UI.is_dir():  # mounted last, so it never shadows an API route
        app.mount("/", StaticFiles(directory=UI, html=True), name="ui")
    return app
