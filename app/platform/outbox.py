"""Outbox background publisher: at-least-once broadcast after UoW commit."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.platform.db import engine
from app.platform.events.hub import EventHub


def publish_pending(
    db_path: str | Path,
    hub: EventHub,
    *,
    batch_size: int = 200,
    on_published: Callable[[str, dict], None] | None = None,
) -> int:
    conn = engine.connect(db_path)
    published = 0
    try:
        rows = conn.execute(
            "SELECT seq, topic, payload_json FROM outbox_events "
            "WHERE published_at IS NULL ORDER BY seq LIMIT ?",
            (batch_size,),
        ).fetchall()
        if not rows:
            return 0
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {"value": payload}
            scope = row["topic"].split(".", 1)[0]
            message = {
                "revision": int(payload.get("revision", 0)),
                "scopes": list(payload.get("scopes") or [scope]),
                "ids": list(payload.get("ids") or []),
            }
            hub.publish(message, event="revision", event_id=int(row["seq"]))
            if on_published is not None:
                on_published(row["topic"], payload)
            now = datetime.now(UTC).isoformat()
            cur = conn.execute(
                "UPDATE outbox_events SET published_at = ? WHERE seq = ? AND published_at IS NULL",
                (now, row["seq"]),
            )
            published += cur.rowcount
        return published
    finally:
        conn.close()


class OutboxPublisher:
    def __init__(
        self,
        db_path: str | Path,
        hub: EventHub,
        *,
        poll_interval: float = 0.2,
        batch_size: int = 200,
        on_published: Callable[[str, dict], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.hub = hub
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        self.on_published = on_published
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def wake(self) -> None:
        self._wake.set()

    def publish_once(self) -> int:
        return publish_pending(
            self.db_path,
            self.hub,
            batch_size=self.batch_size,
            on_published=self.on_published,
        )

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                count = self.publish_once()
                if count >= self.batch_size:
                    continue
            except Exception:
                pass
            self._wake.wait(self.poll_interval)
            self._wake.clear()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="tm2-outbox-publisher", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None
