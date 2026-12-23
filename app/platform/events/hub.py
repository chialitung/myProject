"""In-process SSE hub with bounded queues, slow-consumer eviction and clean close."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator

_CLOSE = object()
CLOSE_SENTINEL = _CLOSE
DEFAULT_QUEUE_SIZE = 200


def format_sse(payload: dict, *, event: str = "revision", event_id: int | str | None = None) -> str:
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    if event:
        lines.append(f"event: {event}")
    lines.append("data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return "\n".join(lines) + "\n\n"


class Subscription:
    def __init__(self, hub: EventHub, sub_id: int, queue: asyncio.Queue, loop: asyncio.AbstractEventLoop | None):
        self.hub = hub
        self.sub_id = sub_id
        self.queue = queue
        self.loop = loop
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self.hub.unsubscribe(self)

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *exc) -> bool:
        self.close()
        return False

    async def __aenter__(self) -> Subscription:
        return self

    async def __aexit__(self, *exc) -> bool:
        self.close()
        return False

    def __aiter__(self) -> AsyncIterator[str | object]:
        return self

    async def __anext__(self) -> str | object:
        item = await self.queue.get()
        if item is _CLOSE:
            raise StopAsyncIteration
        return item


class EventHub:
    def __init__(self, max_queue_size: int = DEFAULT_QUEUE_SIZE) -> None:
        self.max_queue_size = max_queue_size
        self._lock = threading.Lock()
        self._subs: dict[int, Subscription] = {}
        self._next_id = 1
        self._closed = False

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subs)

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def subscribe(self, *, maxsize: int | None = None) -> Subscription:
        loop: asyncio.AbstractEventLoop | None = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize or self.max_queue_size)
        with self._lock:
            if self._closed:
                raise RuntimeError("EventHub 已关闭")
            sub_id = self._next_id
            self._next_id += 1
            sub = Subscription(self, sub_id, queue, loop)
            self._subs[sub_id] = sub
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.pop(sub.sub_id, None)
            sub.closed = True

    @staticmethod
    def _drop_slow(sub: Subscription, _arg: object | None = None) -> None:
        sub.closed = True
        try:
            while True:
                sub.queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        sub.queue.put_nowait(_CLOSE)

    def _enqueue(self, sub: Subscription, item: str | object) -> None:
        if sub.closed:
            return
        try:
            sub.queue.put_nowait(item)
        except asyncio.QueueFull:
            with self._lock:
                self._subs.pop(sub.sub_id, None)
            self._drop_slow(sub)

    def _schedule(self, sub: Subscription, fn, arg) -> None:
        loop = sub.loop
        if loop is not None and loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                fn(sub, arg)
            else:
                try:
                    loop.call_soon_threadsafe(fn, sub, arg)
                except RuntimeError:
                    pass
        else:
            fn(sub, arg)

    def publish(
        self,
        payload: dict,
        *,
        event: str = "revision",
        event_id: int | str | None = None,
    ) -> int:
        eid = event_id if event_id is not None else payload.get("seq", payload.get("revision"))
        text = format_sse(payload, event=event, event_id=eid)
        with self._lock:
            if self._closed:
                return 0
            subs = list(self._subs.values())
        for sub in subs:
            self._schedule(sub, self._enqueue, text)
        return len(subs)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            subs = list(self._subs.values())
            self._subs.clear()
        for sub in subs:
            self._schedule(sub, self._drop_slow, None)
