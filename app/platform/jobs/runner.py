"""Bounded thread-pool JobRunner with leases, heartbeats, cancel and recovery."""

from __future__ import annotations

import inspect
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.platform.jobs.queue import JobQueue


class JobCancelled(Exception):
    pass


@dataclass(slots=True)
class JobContext:
    job_id: str
    kind: str
    payload: dict[str, Any]
    cancel_event: threading.Event
    job: dict[str, Any]
    queue: JobQueue

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelled

    def set_progress(self, progress: float, message: str = "") -> None:
        self.queue.update_progress(self.job_id, progress, message)


@dataclass(slots=True)
class _ActiveJob:
    lease_token: str
    cancel_event: threading.Event
    ai: bool
    future: Future | None = None


class JobRunner:
    def __init__(
        self,
        db_path: str | Path,
        handlers: dict[str, Callable] | None = None,
        *,
        max_workers: int = 8,
        ai_max_workers: int = 4,
        lease_seconds: float = 15.0,
        heartbeat_interval: float = 2.0,
        poll_interval: float = 0.1,
        backoff_seconds: float = 2.0,
    ) -> None:
        self.queue = JobQueue(db_path)
        self.handlers: dict[str, Callable] = dict(handlers or {})
        self.max_workers = max(1, int(max_workers))
        self.ai_limit = max(1, min(4, int(ai_max_workers)))
        self.lease_seconds = float(lease_seconds)
        self.heartbeat_interval = float(heartbeat_interval)
        self.poll_interval = float(poll_interval)
        self.backoff_seconds = float(backoff_seconds)
        self._general_sem = threading.BoundedSemaphore(self.max_workers)
        self._ai_sem = threading.BoundedSemaphore(self.ai_limit)
        self._active: dict[str, _ActiveJob] = {}
        self._active_lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._stop = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._hb_thread: threading.Thread | None = None

    def register(self, kind: str, handler: Callable | None = None):
        if handler is None:
            def deco(fn: Callable) -> Callable:
                self.handlers[kind] = fn
                return fn
            return deco
        self.handlers[kind] = handler
        return handler

    def active_count(self) -> int:
        with self._active_lock:
            return len(self._active)

    def active_ai_count(self) -> int:
        with self._active_lock:
            return sum(1 for item in self._active.values() if item.ai)

    def recover(self) -> dict[str, int]:
        return self.queue.recover_expired()

    def _ensure_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self.max_workers, thread_name_prefix="tm2-job"
            )
        return self._executor

    def _allowed_kinds(self) -> list[str] | None:
        if "*" in self.handlers or not self.handlers:
            return None
        return sorted(self.handlers)

    def dispatch_once(self) -> int:
        if self._stop.is_set():
            return 0
        executor = self._ensure_executor()
        kinds = self._allowed_kinds()
        candidates = self.queue.peek_due(limit=64, kinds=kinds)
        tried: set[str] = set()
        claimed = 0
        for candidate in candidates:
            if self._stop.is_set() or self.active_count() >= self.max_workers:
                break
            jid = candidate["id"]
            if jid in tried:
                continue
            tried.add(jid)
            is_ai = str(candidate["kind"]).startswith("ai.")
            if not self._general_sem.acquire(blocking=False):
                break
            ai_acquired = False
            if is_ai:
                ai_acquired = self._ai_sem.acquire(blocking=False)
                if not ai_acquired:
                    self._general_sem.release()
                    continue
            job = self.queue.claim(jid, self.lease_seconds)
            if job is None:
                if ai_acquired:
                    self._ai_sem.release()
                self._general_sem.release()
                continue
            cancel_event = threading.Event()
            active = _ActiveJob(lease_token=job["lease_token"], cancel_event=cancel_event, ai=is_ai)
            with self._active_lock:
                self._active[jid] = active
            try:
                active.future = executor.submit(self._run_job, job, active)
            except BaseException:
                with self._active_lock:
                    self._active.pop(jid, None)
                if ai_acquired:
                    self._ai_sem.release()
                self._general_sem.release()
                self.queue.release_lease(jid, job["lease_token"])
                raise
            claimed += 1
        return claimed

    def _call_handler(self, handler: Callable, ctx: JobContext) -> Any:
        try:
            sig = inspect.signature(handler)
            positional = [
                p for p in sig.parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
            ]
            has_var = any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values())
        except (TypeError, ValueError):
            return handler(ctx)
        if has_var or len(positional) >= 2:
            return handler(ctx.payload, ctx.cancel_event)
        if len(positional) == 0:
            return handler()
        return handler(ctx)

    def _run_job(self, job: dict[str, Any], active: _ActiveJob) -> None:
        jid = job["id"]
        try:
            payload = json.loads(job["payload_json"] or "{}")
            ctx = JobContext(
                job_id=jid,
                kind=job["kind"],
                payload=payload if isinstance(payload, dict) else {"value": payload},
                cancel_event=active.cancel_event,
                job=job,
                queue=self.queue,
            )
            handler = self.handlers.get(job["kind"]) or self.handlers.get("*")
            if handler is None:
                self.queue.fail_or_retry(
                    jid, active.lease_token, {"code": "unknown_job_kind"}, retryable=False
                )
                return
            result = self._call_handler(handler, ctx)
            self.queue.complete(jid, active.lease_token, result if isinstance(result, (dict, list)) else ({"value": result} if result is not None else None))
        except JobCancelled:
            # A heartbeat also signals cancellation when the worker loses its lease.
            self.queue.cancel(jid, lease_token=active.lease_token)
        except Exception as exc:
            self.queue.fail_or_retry(
                jid,
                active.lease_token,
                {"code": "job_exception", "type": type(exc).__name__, "message": str(exc)[:1000]},
                backoff_seconds=self.backoff_seconds,
            )
        finally:
            with self._active_lock:
                self._active.pop(jid, None)
            if active.ai:
                self._ai_sem.release()
            self._general_sem.release()

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_interval):
            with self._active_lock:
                snapshot = list(self._active.items())
            for jid, active in snapshot:
                try:
                    ok = self.queue.heartbeat(jid, active.lease_token, self.lease_seconds)
                    if not ok:
                        active.cancel_event.set()
                except Exception:
                    pass

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            try:
                claimed = self.dispatch_once()
            except Exception:
                claimed = 0
            if claimed == 0:
                self._stop.wait(self.poll_interval)

    def start(self) -> None:
        self.recover()
        self._stop.clear()
        self._ensure_executor()
        if self._poll_thread is None or not self._poll_thread.is_alive():
            self._poll_thread = threading.Thread(target=self._poll_loop, name="tm2-job-poll", daemon=True)
            self._poll_thread.start()
        if self._hb_thread is None or not self._hb_thread.is_alive():
            self._hb_thread = threading.Thread(
                target=self._heartbeat_loop, name="tm2-job-heartbeat", daemon=True
            )
            self._hb_thread.start()

    def cancel(self, job_id: str) -> bool:
        with self._active_lock:
            active = self._active.get(job_id)
        if active is not None:
            active.cancel_event.set()
        return self.queue.cancel(job_id)

    def run_until_idle(self, timeout: float = 15.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.dispatch_once()
            counts = self.queue.counts(kinds=self._allowed_kinds())
            with self._active_lock:
                active_n = len(self._active)
            if counts.get("queued", 0) == 0 and counts.get("running", 0) == 0 and active_n == 0:
                return True
            time.sleep(0.03)
        return False

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        for t in (self._poll_thread, self._hb_thread):
            if t is not None and t is not threading.current_thread():
                t.join(timeout=timeout)
        self._poll_thread = None
        self._hb_thread = None
        if self._executor is not None:
            futures = []
            with self._active_lock:
                for active in self._active.values():
                    if active.future is not None:
                        futures.append(active.future)
            if futures:
                wait(futures, timeout=timeout)
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
