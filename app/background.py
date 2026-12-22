"""Bounded in-process background task registry with cancellation and safe status."""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import UTC, datetime

from app.domain.checks import BoardError


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


class BackgroundRunner:
    def __init__(self, *, max_ai=4, max_total=8):
        self.max_ai = int(max_ai)
        self.max_total = int(max_total)
        self._lock = threading.RLock()
        self._active = {}
        self._keys = set()
        self._recent = deque(maxlen=20)
        self._errors = deque(maxlen=10)
        self._next_id = 0
        self.closed = False

    def submit(self, name, fn, *, kind="general", key=None, cancel=None, on_error=None):
        name = str(name)[:80]
        kind = str(kind)[:24]
        key = None if key is None else str(key)[:128]
        with self._lock:
            if self.closed:
                raise BoardError("background_busy", "服务正在停止，请稍后再试", 409)
            if key is not None and key in self._keys:
                raise BoardError("background_busy", "该后台任务正在运行，请稍候", 409)
            total = len(self._active)
            if total >= self.max_total:
                raise BoardError("background_busy", "后台任务较多，请稍后再试", 409)
            if kind == "ai":
                ai_count = sum(1 for item in self._active.values() if item["kind"] == "ai")
                if ai_count >= self.max_ai:
                    raise BoardError("background_busy", "AI 任务较多，请稍后再试", 409)
            self._next_id += 1
            task_id = self._next_id
            info = {
                "id": task_id,
                "name": name,
                "kind": kind,
                "key": key,
                "started_at": _now(),
                "started": time.monotonic(),
                "cancel": cancel,
                "thread": None,
            }
            self._active[task_id] = info
            if key is not None:
                self._keys.add(key)

            def runner():
                error = ""
                try:
                    fn()
                except BoardError as exc:
                    error = str(exc.code)[:48] or "board_error"
                except Exception as exc:  # noqa: BLE001 - record only a safe category
                    error = type(exc).__name__[:48]
                finally:
                    with self._lock:
                        self._active.pop(task_id, None)
                        if key is not None:
                            self._keys.discard(key)
                        ended = _now()
                        record = {
                            "name": name,
                            "kind": kind,
                            "state": "failed" if error else "done",
                            "error": error,
                            "started_at": info["started_at"],
                            "ended_at": ended,
                            "duration_ms": int(1000 * (time.monotonic() - info["started"])),
                        }
                        self._recent.appendleft(record)
                        if error:
                            self._errors.appendleft(
                                {
                                    "name": name,
                                    "kind": kind,
                                    "category": error,
                                    "at": ended,
                                }
                            )
                    if callable(on_error) and error:
                        try:
                            on_error(error)
                        except Exception:  # noqa: BLE001 - callbacks never break cleanup
                            pass

            thread = threading.Thread(target=runner, name=f"bg-{kind}-{task_id}", daemon=True)
            info["thread"] = thread
            try:
                thread.start()
            except RuntimeError:
                self._active.pop(task_id, None)
                if key is not None:
                    self._keys.discard(key)
                raise BoardError("background_busy", "无法启动后台任务，请稍后再试", 503) from None
            return {"id": task_id, "name": name, "kind": kind}

    def _cancel_callbacks(self, predicate):
        with self._lock:
            callbacks = [
                item["cancel"]
                for item in self._active.values()
                if predicate(item) and callable(item["cancel"])
            ]
        for callback in callbacks:
            try:
                callback()
            except Exception:  # noqa: BLE001
                pass
        return len(callbacks)

    def cancel_kind(self, kind):
        return self._cancel_callbacks(lambda item: item["kind"] == kind)

    def cancel_all(self):
        return self._cancel_callbacks(lambda item: True)

    def shutdown(self, timeout=2.0):
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._lock:
            self.closed = True
            threads = [item["thread"] for item in self._active.values() if item["thread"] is not None]
        self.cancel_all()
        for thread in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=min(0.2, remaining))
        return self.status()

    def status(self):
        with self._lock:
            now = time.monotonic()
            active = [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "kind": item["kind"],
                    "started_at": item["started_at"],
                    "elapsed_ms": int(1000 * (now - item["started"])),
                }
                for item in self._active.values()
            ]
            by_kind = {}
            for item in active:
                by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
            return {
                "active": len(active),
                "by_kind": by_kind,
                "max_ai": self.max_ai,
                "max_total": self.max_total,
                "closed": self.closed,
                "tasks": active,
                "recent": list(self._recent),
                "recent_errors": list(self._errors),
            }
