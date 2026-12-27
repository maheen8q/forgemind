"""Routes. No workflow logic here.

There is no login, so the server is for this computer only: it refuses other Host names
(DNS rebinding) and cross-origin writes (a web page you visit cannot start runs).
"""

import asyncio
import json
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
from ..hackathon import graph as session_graph
from ..hackathon.schemas import StageName
from ..hackathon.store import SessionStore
from ..memory.__main__ import propose
from ..memory.store import KINDS

LOCAL_HOSTS = ["127.0.0.1", "localhost", "testserver"]
UI = Path(__file__).parent / "static"  # built from web/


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
    idea: str = Field('', max_length=50_000)


class AttachRun(BaseModel):
    stage: StageName
    run_id: str
    input_run_ids: list[str] = Field(default_factory=list)


class RunStage(BaseModel):
    stage: StageName
    inputs: dict


def create_app(service: RunService | None = None) -> FastAPI:
    service = service or RunService(RunStore(memory.default_path()))
    service.store.close_orphans()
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
        return memory.Store(memory.default_path())

    def run_or_404(run_id: str) -> dict:
        row = service.store.get(run_id)
        if not row:
            raise HTTPException(404, "no such run")
        return row

    @app.get("/api/workflows")
    def list_workflows():
        return [{"name": w.name, "title": w.title, "inputs": w.inputs.model_json_schema()}
                for w in workflows.REGISTRY.values()]

    @app.post("/api/runs", status_code=202)
    def start_run(body: StartRun):
        # A caller of the API must not be able to read arbitrary folders on this computer.
        if body.workflow in ("repository", "opensource") and not workflows.is_remote_target(
                str(body.inputs.get("target", ""))):
            raise HTTPException(422, "the API accepts GitHub URLs only")
        if body.workflow == "fix":
            raise HTTPException(422, "fix runs from the command line")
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
        """Server-sent events: one per finished step, then the final status."""
        run_or_404(run_id)
        last = request.headers.get("last-event-id", "0")
        seen = int(last) if last.isdigit() else 0

        async def events():
            nonlocal seen
            while not await request.is_disconnected():
                status = service.store.get(run_id)["status"]  # read before the events
                for e in service.store.events(run_id, after=seen):
                    seen = e["seq"]
                    yield f"id: {seen}\nevent: stage\ndata: {json.dumps(e)}\n\n"
                if status in DONE:
                    yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(events(), media_type="text/event-stream")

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
        path = Path(".forgemind") / "propose.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(row["record"], encoding="utf-8")
        try:
            return {"proposed": propose(store(), path, None)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            path.unlink(missing_ok=True)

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

    @app.post("/api/sessions", status_code=201)
    def create_session(body: NewSession):
        try:
            s = sessions().create(body.name, body.project, body.idea)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return session_graph.load_session_view(s.id, sessions(), service.store).model_dump()

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str):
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
        session_or_404(session_id)
        if body.stage == "repository" and not workflows.is_remote_target(
                str(body.inputs.get("target", ""))):
            raise HTTPException(422, "the API accepts GitHub URLs only")
        if body.stage == "fix":
            raise HTTPException(422, "fix runs from the command line")
        try:
            inputs, used_ids = session_graph.prepare_stage_inputs(
                body.stage, body.inputs, session_id, sessions(), service.store
            )
            run_id = service.submit(body.stage, inputs)
            sessions().attach(session_id, body.stage, run_id, used_ids)
            return {"run_id": run_id, "input_run_ids": used_ids}
        except ValidationError as exc:
            raise HTTPException(422, exc.errors(include_url=False, include_context=False,
                                                include_input=False)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    if UI.is_dir():  # mounted last, so it never shadows an API route
        app.mount("/", StaticFiles(directory=UI, html=True), name="ui")
    return app
