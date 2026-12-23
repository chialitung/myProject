"""Minimal periodic scheduler tick hook (reminder expansion arrives in M4)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime


class Scheduler:
    def __init__(
        self,
        tick_callback: Callable[[datetime | None], object] | None = None,
        *,
        interval: float = 15.0,
    ) -> None:
        self.tick_callback = tick_callback
        self.interval = float(interval)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_result: object = None

    def tick(self, now: datetime | None = None) -> object:
        if self.tick_callback is None:
            return None
        self.last_result = self.tick_callback(now)
        return self.last_result

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            self.tick(None)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="tm2-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=timeout)
        self._thread = None
