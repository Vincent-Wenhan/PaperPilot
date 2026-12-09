"""Durable run history shared by HTTP, WebSocket and SSE."""

from __future__ import annotations

import asyncio
import os
from itertools import islice
from pathlib import Path
from threading import RLock
from typing import Callable

from backend.schemas import WorkbenchEvent

STORAGE_DIR = Path(
    os.environ.get(
        "PAPERPILOT_STORAGE_DIR", Path(__file__).resolve().parents[1] / "storage"
    )
)


class EventService:
    """Persist and query workbench events via JSONL."""

    def __init__(self, storage_dir: Path | None = None) -> None:
        self._lock = RLock()
        self._dir = storage_dir or STORAGE_DIR
        self._subscribers: dict[str, list[Callable[[WorkbenchEvent], None]]] = {}

    def _events_path(self, run_id: str) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir / f"events_{run_id}.jsonl"

    def emit(self, event: WorkbenchEvent) -> WorkbenchEvent:
        path = self._events_path(event.run_id)
        with self._lock:
            with path.open("a", encoding="utf-8") as f:
                f.write(event.model_dump_json() + "\n")
            subscribers = list(self._subscribers.get(event.run_id, []))
        for cb in subscribers:
            try:
                cb(event)
            except Exception:
                pass
        return event

    def list_events(self, run_id: str, after_id: str = "") -> list[WorkbenchEvent]:
        path = self._events_path(run_id)
        if not path.is_file():
            return []
        events: list[WorkbenchEvent] = []
        skip = bool(after_id)
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = WorkbenchEvent.model_validate_json(line)
                except Exception:
                    continue
                if skip and after_id:
                    if event.event_id == after_id:
                        skip = False
                    continue
                events.append(event)
        return events

    def list_run_ids(self) -> list[str]:
        self._dir.mkdir(parents=True, exist_ok=True)
        run_ids: list[str] = []
        for path in sorted(self._dir.glob("events_*.jsonl")):
            run_id = path.stem.removeprefix("events_")
            if run_id:
                run_ids.append(run_id)
        return run_ids

    def subscribe(
        self, run_id: str, callback: Callable[[WorkbenchEvent], None]
    ) -> None:
        with self._lock:
            self._subscribers.setdefault(run_id, []).append(callback)

    def unsubscribe(
        self, run_id: str, callback: Callable[[WorkbenchEvent], None]
    ) -> None:
        with self._lock:
            subs = self._subscribers.get(run_id, [])
            if callback in subs:
                subs.remove(callback)
            if not subs:
                self._subscribers.pop(run_id, None)

    def _batch(self, run_id: str, offset: int) -> tuple[int, list[WorkbenchEvent]]:
        events = []
        path = self._events_path(run_id)
        with self._lock:
            if not path.is_file():
                return offset, events
            with path.open("rb") as stream:
                stream.seek(offset)
                for line in islice(stream, 128):
                    try:
                        events.append(WorkbenchEvent.model_validate_json(line))
                    except ValueError:
                        continue
                return stream.tell(), events

    async def stream(self, run_id: str, after: int = 0):
        """Replay and tail the same log as HTTP. A slow consumer only holds one batch."""
        wake = asyncio.Event()
        loop = asyncio.get_running_loop()

        def notify(_: WorkbenchEvent) -> None:
            loop.call_soon_threadsafe(wake.set)

        self.subscribe(run_id, notify)
        offset = sequence = 0
        try:
            while True:
                wake.clear()
                end, events = await asyncio.to_thread(self._batch, run_id, offset)
                for event in events:
                    sequence += 1
                    if sequence > after:
                        yield sequence, event
                if end != offset:
                    offset = end
                    continue
                try:
                    await asyncio.wait_for(wake.wait(), timeout=15)
                except TimeoutError:
                    yield sequence, None
        finally:
            self.unsubscribe(run_id, notify)


event_service = EventService()
