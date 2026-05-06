from __future__ import annotations

import asyncio
import json
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sse_starlette.sse import EventSourceResponse

from .config import get_settings
from .database import (
    find_project_by_key,
    get_project,
    init_db,
    list_projects,
    update_project,
    upsert_project,
)
from .events import broker
from .schemas import AnalyzeRequest, AnalyzeResponse, AskRequest, ProjectResponse
from .services.analyzer import analyze_source
from .services.qa_agent import stream_answer
from .services.repository import RepositoryError, clone_or_update, normalize_repo_url, project_id_for

app = FastAPI(title="project-helper API", version="0.1.0")
qa_jobs: dict[str, dict] = {}

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup() -> None:
    init_db()


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/projects/analyze", response_model=AnalyzeResponse)
async def analyze(request: AnalyzeRequest, background_tasks: BackgroundTasks) -> AnalyzeResponse:
    try:
        repo_url, repo_key = normalize_repo_url(str(request.repo_url))
    except RepositoryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = find_project_by_key(repo_key)
    if existing and existing["status"] == "completed" and existing.get("report"):
        return AnalyzeResponse(project_id=existing["id"], cached=True, status=existing["status"])
    if existing and existing["status"] == "analyzing":
        updated_at = datetime.fromisoformat(existing["updated_at"])
        age_seconds = (datetime.now(timezone.utc) - updated_at).total_seconds()
        if age_seconds < 60:
            return AnalyzeResponse(project_id=existing["id"], cached=False, status=existing["status"])

    project_id = project_id_for(repo_key)
    upsert_project(
        {
            "id": project_id,
            "repo_url": repo_url,
            "repo_key": repo_key,
            "status": "analyzing",
            "repo_path": None,
            "report": None,
            "summary": {},
            "error": None,
        }
    )
    background_tasks.add_task(analyze_project_task, project_id, repo_url)
    return AnalyzeResponse(project_id=project_id, cached=False, status="analyzing")


@app.get("/api/projects", response_model=list[ProjectResponse])
async def projects() -> list[dict]:
    return list_projects()


@app.get("/api/projects/{project_id}", response_model=ProjectResponse)
async def project_detail(project_id: str) -> dict:
    project = get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@app.get("/api/projects/{project_id}/events")
async def project_events(project_id: str, request: Request) -> EventSourceResponse:
    if not get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")

    async def generator():
        queue = await broker.subscribe(project_id)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield event.as_sse()
                    if event.type in {"completed", "failed"}:
                        break
                except asyncio.TimeoutError:
                    yield {"event": "heartbeat", "data": "{}"}
        finally:
            await broker.unsubscribe(project_id, queue)

    return EventSourceResponse(generator())


@app.post("/api/projects/{project_id}/ask")
async def ask(project_id: str, request: AskRequest) -> StreamingResponse:
    project = get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project["status"] != "completed" or not project.get("repo_path"):
        raise HTTPException(status_code=409, detail="项目尚未完成分析")
    repo_path = Path(project["repo_path"])
    return StreamingResponse(stream_answer(project_id, repo_path, request.question), media_type="text/event-stream")


@app.get("/api/projects/{project_id}/ask/stream")
async def ask_stream(project_id: str, question: str = Query(..., min_length=1)) -> StreamingResponse:
    project = get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project["status"] != "completed" or not project.get("repo_path"):
        raise HTTPException(status_code=409, detail="项目尚未完成分析")
    repo_path = Path(project["repo_path"])
    headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(stream_answer(project_id, repo_path, question), media_type="text/event-stream", headers=headers)


@app.websocket("/api/projects/{project_id}/ask/ws")
async def ask_ws(websocket: WebSocket, project_id: str, question: str = Query(..., min_length=1)) -> None:
    await websocket.accept()
    project = get_project(project_id)
    if not project:
        await websocket.send_json({"event": "error", "text": "项目不存在"})
        await websocket.close()
        return
    if project["status"] != "completed" or not project.get("repo_path"):
        await websocket.send_json({"event": "error", "text": "项目尚未完成分析"})
        await websocket.close()
        return

    repo_path = Path(project["repo_path"])
    async for item in stream_answer(project_id, repo_path, question):
        event, text = _parse_sse_item(item)
        await websocket.send_json({"event": event, "text": text})
        if event == "done":
            break
    await websocket.close()


@app.post("/api/projects/{project_id}/ask/jobs")
async def start_ask_job(project_id: str, request: AskRequest, background_tasks: BackgroundTasks) -> dict[str, str]:
    project = get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project["status"] != "completed" or not project.get("repo_path"):
        raise HTTPException(status_code=409, detail="项目尚未完成分析")

    job_id = uuid4().hex
    qa_jobs[job_id] = {"events": [], "done": False, "error": None}
    background_tasks.add_task(run_qa_job, job_id, project_id, Path(project["repo_path"]), request.question)
    return {"job_id": job_id}


@app.get("/api/ask/jobs/{job_id}")
async def ask_job_events(job_id: str, cursor: int = 0) -> dict:
    job = qa_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="问答任务不存在")
    events = job["events"][cursor:]
    return {
        "cursor": cursor + len(events),
        "events": events,
        "done": job["done"],
        "error": job["error"],
    }


async def run_qa_job(job_id: str, project_id: str, repo_path: Path, question: str) -> None:
    job = qa_jobs[job_id]
    try:
        async for item in stream_answer(project_id, repo_path, question):
            event, text = _parse_sse_item(item)
            job["events"].append({"event": event, "text": text})
            if event == "done":
                job["done"] = True
                break
    except Exception as exc:  # noqa: BLE001 - expose QA job failure to the UI
        job["error"] = str(exc)
        job["done"] = True


def _parse_sse_item(item: str) -> tuple[str, str]:
    event = "message"
    data = "{}"
    for line in item.splitlines():
        if line.startswith("event:"):
            event = line.removeprefix("event:").strip()
        if line.startswith("data:"):
            data = line.removeprefix("data:").strip()
    payload = json.loads(data or "{}")
    return event, str(payload.get("text") or "")


async def analyze_project_task(project_id: str, repo_url: str) -> None:
    try:
        await broker.publish(project_id, "progress", "准备克隆仓库", {"step": 1, "percent": 8})
        repo_path = await asyncio.to_thread(clone_or_update, repo_url, project_id)
        update_project(project_id, repo_path=str(repo_path))

        await broker.publish(project_id, "progress", "扫描目录、依赖和源码符号", {"step": 2, "percent": 32})
        summary, report = await analyze_source(repo_url, repo_path)

        await broker.publish(project_id, "progress", "生成通俗源码报告", {"step": 3, "percent": 78})
        update_project(project_id, status="completed", summary=summary, report=report, error=None, repo_path=str(repo_path))
        await broker.publish(project_id, "completed", "分析完成，报告已缓存", {"percent": 100})
    except Exception as exc:  # noqa: BLE001 - surface task errors to UI
        update_project(project_id, status="failed", error=str(exc))
        await broker.publish(project_id, "failed", f"分析失败：{exc}", {"percent": 100})
