"""FastAPI entry point for the PaperPilot Workbench API."""

from __future__ import annotations

import asyncio
from contextlib import aclosing, suppress
import os

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.errors import (
    WorkbenchError,
    file_not_found_handler,
    value_error_handler,
    workbench_error_handler,
)
from backend.routers import (
    actions,
    artifacts,
    checks,
    commands,
    events,
    files,
    llm,
    patches,
    runs,
    uploads,
)
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.services.run_service import run_service
from backend.services.event_service import event_service

app = FastAPI(
    title="PaperPilot Workbench API",
    version="0.1.0",
    description="API facade for the Research Agent IDE workbench.",
)

origins = {
    value.strip()
    for value in os.getenv(
        "PAPERPILOT_UI_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if value.strip()
}

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(origins),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.middleware("http")
async def check_browser_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if origin and origin not in origins:
        return JSONResponse(
            {
                "error": {
                    "code": "permission_denied",
                    "message": "Untrusted browser origin.",
                }
            },
            403,
        )
    return await call_next(request)


app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"]
)

app.add_exception_handler(WorkbenchError, workbench_error_handler)
app.add_exception_handler(ValueError, value_error_handler)
app.add_exception_handler(FileNotFoundError, file_not_found_handler)

app.include_router(runs.router)
app.include_router(actions.router)
app.include_router(artifacts.router)
app.include_router(checks.router)
app.include_router(commands.router)
app.include_router(events.router)
app.include_router(files.router)
app.include_router(patches.router)
app.include_router(llm.router)
app.include_router(uploads.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "paperpilot-workbench-api"}


@app.websocket("/ws/runs/{run_id}")
async def run_event_stream(websocket: WebSocket, run_id: str) -> None:
    origin = websocket.headers.get("origin")
    if (origin and origin not in origins) or run_service.get_run(run_id) is None:
        await websocket.close(code=1008)
        return
    cursor = websocket.query_params.get("after", "0")
    if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 16:
        await websocket.close(code=1008)
        return
    await websocket.accept()

    async def send_events():
        async with aclosing(event_service.stream(run_id, int(cursor))) as stream:
            async for sequence, event in stream:
                if event is not None:
                    await websocket.send_json(
                        dict(event.model_dump(mode="json"), sequence=sequence)
                    )

    async def wait_for_close():
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass

    tasks = [asyncio.create_task(send_events()), asyncio.create_task(wait_for_close())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            with suppress(WebSocketDisconnect):
                task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
