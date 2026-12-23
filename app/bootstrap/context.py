"""Single-process AppContext wiring database, events, jobs and outbox."""

from __future__ import annotations

from pathlib import Path

from app.platform.config import AppConfig
from app.platform.db.uow import UnitOfWork, uow_factory
from app.platform.events.hub import EventHub
from app.platform.jobs.queue import JobQueue
from app.platform.jobs.runner import JobRunner
from app.platform.outbox import OutboxPublisher


class AppContext:
    def __init__(
        self,
        db_path: str | Path,
        *,
        config: AppConfig | None = None,
        sse_heartbeat_seconds: float = 15.0,
        outbox_poll_seconds: float = 0.2,
        job_max_workers: int = 8,
        job_ai_workers: int = 4,
    ) -> None:
        self.config = config or AppConfig(
            db_path=Path(db_path),
            sse_heartbeat_seconds=sse_heartbeat_seconds,
            outbox_poll_seconds=outbox_poll_seconds,
            job_max_workers=job_max_workers,
            job_ai_workers=job_ai_workers,
        )
        self.db_path = Path(self.config.db_path)
        self.hub = EventHub()
        self.job_queue = JobQueue(self.db_path)
        self.job_runner = JobRunner(
            self.db_path,
            max_workers=self.config.job_max_workers,
            ai_max_workers=self.config.job_ai_workers,
        )
        self.outbox_publisher = OutboxPublisher(
            self.db_path, self.hub, poll_interval=self.config.outbox_poll_seconds
        )
        self.uow_factory = uow_factory(self.db_path)
        self._cleanups: list = []

    def add_cleanup(self, fn) -> None:
        self._cleanups.append(fn)

    def close_services(self) -> None:
        while self._cleanups:
            fn = self._cleanups.pop()
            try:
                fn()
            except Exception:
                pass

    def uow(self, *, actor: str = "user", source: str = "ui") -> UnitOfWork:
        return UnitOfWork(self.db_path, actor=actor, source=source)

    def start_background(self) -> None:
        self.outbox_publisher.start()
        self.job_runner.start()

    def stop_background(self) -> None:
        self.outbox_publisher.stop()
        self.hub.close()
        self.job_runner.stop()
