"""Server-Sent Events for the bot: GET /internal/events (D6).

The hub subscribes once to the in-process bus (app/base/events.py) and hands each
committed event to every open stream. The bus calls subscribers in whatever
thread committed: sync routes commit on a threadpool thread, the assistant on
the event loop. So events cross into asyncio with `call_soon_threadsafe`.

A stream starts with a `hello` (the community room, the current topic and the
newest due room line), then replays what the client missed (its `Last-Event-ID`),
then sends new `feed` items and `room` changes. Each post is written by COMMONS'
agent just before it goes out (app/notifications/feed.py), with ping comments while
it writes. Every published change wakes the stream; every 15 seconds it also looks
for posts held back during the quiet hours, or that the model could not write yet,
and a ping comment keeps the connection open. Each stream has a bounded queue; a client
that falls that far behind is cut off and catches up by replay on reconnect.
Streams also end after `events_stream_seconds`, and the bot just reconnects.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.base import community, events
from app.base.community_room import ROOM_KEY, ROOM_SET
from app.base.events import Event
from app.notifications import feed, outbox

log = logging.getLogger("commons.stream")

QUEUE_SIZE = 200
PING_SECONDS = 15.0
_OVERFLOW = ("overflow", {})
_WAKE = ("wake", {})


def sse(event: str, data: dict[str, Any], event_id: int | None = None) -> str:
    """One SSE message. JSON never contains a raw newline, so one data line is enough."""
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class EventHub:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: set[asyncio.Queue] = set()
        self._stop = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._stop = events.subscribe(self._on_event)

    def stop(self) -> None:
        if self._stop:
            self._stop()
        self._queues.clear()

    def open(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self._queues.add(q)
        return q

    def close(self, q: asyncio.Queue) -> None:
        self._queues.discard(q)

    @property
    def listeners(self) -> int:
        return len(self._queues)

    def _on_event(self, e: Event) -> None:
        # Any other change may have queued room lines.
        msg = ("room", {"room_id": e.data.get("room_id")}) if e.kind == ROOM_SET else _WAKE
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        for q in list(self._queues):
            loop.call_soon_threadsafe(self._put, q, msg)

    @staticmethod
    def _put(q: asyncio.Queue, msg: tuple[str, dict]) -> None:
        if msg == _WAKE and not q.empty():
            return  # whatever waits there makes the stream look for lines anyway
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            # Too far behind: end this stream; the client replays on reconnect.
            while not q.empty():
                q.get_nowait()
            q.put_nowait(_OVERFLOW)


def _start(
    sm: sessionmaker[Session], last_id: int | None, client_scope: str | None
) -> tuple[dict, int | None]:
    with sm() as db:
        scope = feed.scope(db)
        hello = {
            "room_id": community.get(db, ROOM_KEY),
            "topic": feed.topic(db),
            "latest_id": feed.latest_id(db),
            "feed_scope": scope,
        }
    if client_scope and client_scope != scope:
        last_id = None  # a position in another database's feed says nothing here
    return hello, last_id


def _due(sm: sessionmaker[Session], after: int) -> list[int]:
    with sm() as db:
        return feed.due_ids(db, after)


async def _posts(
    sm: sessionmaker[Session], writer: outbox.Writer, after: int
) -> AsyncIterator[dict | None]:
    """Due posts after `after`, written; None now and then while the agent writes, for
    a ping. Stops at a post the model can't write yet, so the order stays."""
    for notification_id in await run_in_threadpool(_due, sm, after):
        with sm() as db:
            writing = asyncio.ensure_future(feed.written(db, writer, notification_id))
            while not writing.done():
                await asyncio.wait({writing}, timeout=PING_SECONDS)
                if not writing.done():
                    yield None
            post = writing.result()
        if post is None:
            return
        yield post


async def stream(
    hub: EventHub,
    sm: sessionmaker[Session],
    writer: outbox.Writer,
    last_id: int | None,
    max_seconds: float,
    client_scope: str | None = None,
) -> AsyncIterator[str]:
    q = hub.open()  # before reading the database, so nothing falls in between
    try:
        hello, last_id = await run_in_threadpool(_start, sm, last_id, client_scope)
        yield sse("hello", hello)
        sent = last_id if last_id is not None else hello["latest_id"]
        kind = "replay"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_seconds
        while True:
            posted = False
            async for post in _posts(sm, writer, sent):
                if post is None:
                    yield ": ping\n\n"
                    continue
                sent, posted = post["id"], True
                yield sse("feed", post, post["id"])
            if kind == "ping" and not posted:
                yield ": ping\n\n"
            if (remaining := deadline - loop.time()) <= 0:
                return
            try:
                kind, data = await asyncio.wait_for(q.get(), min(PING_SECONDS, remaining))
            except TimeoutError:
                kind, data = "ping", {}
            if (kind, data) == _OVERFLOW:
                log.warning("event stream fell behind; closing it")
                return
            if kind == "room":
                yield sse(kind, data)
    finally:
        hub.close(q)


def parse_last_id(raw: str | None) -> int | None:
    if raw is None or not raw.strip().isdigit() or len(raw.strip()) > 18:
        return None
    return int(raw.strip())
