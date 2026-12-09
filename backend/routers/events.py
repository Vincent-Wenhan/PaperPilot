"""SSE replay and live updates from the workbench event log."""

import json
from contextlib import aclosing

from fastapi import APIRouter, Header, Query
from fastapi.responses import StreamingResponse

from backend.errors import NotFoundError
from backend.services.event_service import event_service
from backend.services.run_service import run_service

router = APIRouter(prefix="/api/runs", tags=["events"])


@router.get("/{run_id}/events/stream")
async def stream_run_events(
    run_id: str,
    after: int = Query(0, ge=0),
    last_event_id: int = Header(0, alias="Last-Event-ID", ge=0),
) -> StreamingResponse:
    if run_service.get_run(run_id) is None:
        raise NotFoundError("Run not found")

    async def iterator():
        async with aclosing(
            event_service.stream(run_id, max(after, last_event_id))
        ) as stream:
            async for sequence, event in stream:
                if event is None:
                    yield b": keep-alive\n\n"
                else:
                    data = dict(event.model_dump(), sequence=sequence)
                    yield f"id: {sequence}\nevent: {event.event_type}\ndata: {json.dumps(data)}\n\n"

    return StreamingResponse(
        iterator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
