"""Local maintenance API and background runner for the knowledge index."""

from __future__ import annotations

import logging
import threading
import time

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from app import knowledge_index as ki
from app.domain.checks import BoardError, check, decode


class Control:
    def __init__(self):
        self.cancelled_flag = False
        self.paused = False

    def cancelled(self):
        return self.cancelled_flag


class Manager:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.thread = None
        self.action = ""
        self.control = None
        self.error = ""
        self.worker = None
        self.worker_control = None
        self.worker_busy = False
        self.closed = False
        self.wake = threading.Event()
        self.listening = False

    def _running(self):
        return self.thread is not None and self.thread.is_alive()

    def _ensure_watcher(self):
        with self.lock:
            if self.closed or self.worker is not None:
                return
            if not self.listening:
                ki.register_listener(self.store, self.wake.set)
                self.listening = True
            self.worker = threading.Thread(target=self._watch, daemon=True)
            self.worker.start()

    def _watch(self):
        while not self.closed:
            self.wake.wait()
            if self.closed:
                break
            self.wake.clear()
            time.sleep(0.08)
            with self.lock:
                if self.closed or self._running() or self.worker_busy:
                    continue
            try:
                st = ki.status(self.store)
            except Exception:  # noqa: BLE001
                continue
            if st["state"] == "disabled":
                continue
            reason = st.get("reason", "")
            work = None
            if st["pending"] > 0:
                work = "update"
            elif st["state"] == "unavailable" and (
                "版本或沿革不符" in reason
                or "身份与当前库不符" in reason
                or "策略或结构版本" in reason
            ):
                work = "rebuild"
            if work is None:
                continue
            with self.lock:
                if self.closed or self._running() or self.worker_busy:
                    continue
                self.worker_busy = True
                self.worker_control = Control()
                control = self.worker_control
            try:
                if work == "update":
                    for _ in range(3):
                        result = ki.update_index(self.store, control=control)
                        if isinstance(result, dict) and result.get("state") == "stale":
                            continue
                        break
                else:
                    ki.build_index(self.store, rebuild=True, control=control)
            except BoardError as exc:
                if exc.code != "knowledge_busy":
                    logging.getLogger(__name__).warning("知识索引后台更新失败：%s", exc.code)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).warning("知识索引后台更新失败")
            finally:
                with self.lock:
                    self.worker_busy = False
                    self.worker_control = None

    def status(self):
        st = ki.status(self.store)
        try:
            from app import knowledge_vector as kv

            st["vector"] = kv.vector_status(self.store)
        except Exception:  # noqa: BLE001 - vector status never blocks index status
            st["vector"] = {"state": "unavailable", "sets": []}
        with self.lock:
            running = self._running()
            action = self.action if running else ("update" if self.worker_busy else "")
            busy = running or self.worker_busy
            error = self.error
        st["busy"] = busy
        st["action"] = action
        if error and not busy:
            st["last_error"] = error
        if busy and action in ("build", "rebuild", "resume", "update", "retry"):
            if st["state"] not in ("disabled", "paused"):
                if st["state"] not in ("building", "paused"):
                    st["state"] = "building"
                    st["reason"] = ""
        return st

    def _launch(self, action, fn):
        self._ensure_watcher()
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "索引任务正在进行，请先等待或暂停", 409)
            control = Control()
            self.control = control
            self.action = action
            self.error = ""

            def runner():
                try:
                    if action in ("update", "retry"):
                        for _ in range(3):
                            result = fn(control)
                            if isinstance(result, dict) and result.get("state") == "stale":
                                continue
                            break
                    else:
                        fn(control)
                except BoardError as exc:
                    self.error = exc.message
                except Exception:  # noqa: BLE001 - background failures stay local
                    logging.getLogger(__name__).warning("知识索引后台任务失败")
                    self.error = "索引任务失败，请查看状态后重试"
                finally:
                    with self.lock:
                        self.thread = None
                        self.action = ""
                    if not self.closed:
                        self.wake.set()

            thread = threading.Thread(target=runner, daemon=True)
            self.thread = thread
            thread.start()
        return self.status()

    def cancel(self):
        with self.lock:
            if self.control is not None:
                self.control.cancelled_flag = True
            if self.worker_control is not None:
                self.worker_control.cancelled_flag = True
        return self.status()

    def pause(self):
        with self.lock:
            if self._running() and self.control is not None:
                self.control.paused = True
                return self.status()
        raise BoardError("knowledge_idle", "当前没有可暂停的索引任务", 409)

    def build(self, rebuild=False, resume=False):
        with self.lock:
            if self._running():
                raise BoardError("knowledge_busy", "索引任务正在进行，请先等待或暂停", 409)
        st = ki.status(self.store)
        if resume:
            if st["state"] not in ("paused", "building"):
                raise BoardError("knowledge_state", "当前没有可继续的构建", 409)
            if st["generation"] is not None:
                return self._launch(
                    "resume",
                    lambda control: ki.update_index(
                        self.store, control=control, resume=True
                    ),
                )
            return self._launch(
                "resume",
                lambda control: ki.build_index(self.store, control=control, resume=True),
            )
        if st["state"] == "disabled":
            raise BoardError("knowledge_disabled", "索引已停用，请先启用", 409)
        if not rebuild and st["state"] == "complete":
            return self.status()
        action = "rebuild" if rebuild else "build"
        return self._launch(
            action,
            lambda control: ki.build_index(self.store, control=control, rebuild=rebuild),
        )

    def update(self):
        with self.lock:
            if self._running():
                raise BoardError("knowledge_busy", "索引任务正在进行，请先等待或暂停", 409)
        st = ki.status(self.store)
        if st["state"] == "missing":
            return self.build()
        if st["state"] == "disabled":
            raise BoardError("knowledge_disabled", "索引已停用，请先启用", 409)
        return self._launch(
            "update", lambda control: ki.update_index(self.store, control=control)
        )

    def retry(self):
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "索引任务正在进行，请先等待或暂停", 409)
        st = ki.status(self.store)
        if st["state"] == "missing":
            raise BoardError("knowledge_missing", "尚未建立索引", 404)
        ki.retry_failed(self.store)
        if st["generation"] is not None:
            return self._launch(
                "retry", lambda control: ki.update_index(self.store, control=control)
            )
        return self._launch(
            "retry", lambda control: ki.build_index(self.store, control=control, rebuild=True)
        )

    def disable(self):
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "请先等待索引任务结束或暂停", 409)
        return ki.set_enabled(self.store, False)

    def enable(self):
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "请先等待索引任务结束或暂停", 409)
        return ki.set_enabled(self.store, True)

    def build_vectors(self):
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "索引或向量任务正在进行，请稍后重试", 409)
        st = ki.status(self.store)
        if st["state"] == "disabled":
            raise BoardError("knowledge_disabled", "知识索引已停用", 409)
        if st["state"] != "complete":
            raise BoardError("knowledge_state", "请先完成知识索引构建或更新，再构建语义向量", 409)
        from app import knowledge_models as km
        from app import knowledge_vector as kv

        def run(control):
            encoder = km.load_build_encoder()
            result = kv.build_vectors(self.store, encoder, control=control)
            if result.get("state") != "complete":
                raise BoardError(
                    "vector_build",
                    f"向量构建未完成：{result.get('state')}（失败 {result.get('failed', 0)}）",
                    409,
                )

        return self._launch("vectors", run)

    def clear(self, body):
        check(isinstance(body, dict) and body.get("confirm") is True, "confirm", "清理索引须明确确认")
        library = body.get("library_id")
        if not isinstance(library, str) or library != ki.library_id(self.store):
            raise BoardError("knowledge_confirm", "当前库身份不符，请刷新后重试", 409)
        with self.lock:
            if self._running() or self.worker_busy:
                raise BoardError("knowledge_busy", "索引正在更新，请先暂停或取消后再清理", 409)
        ki.delete_index(self.store, confirm_library=library)
        return self.status()

    def diagnostics(self):
        st = self.status()
        vector = st.pop("vector", {})
        sets = vector.get("sets") or []
        active = next((item for item in sets if item.get("signature") == vector.get("active_signature")), None)
        capability = st.get("capability") or {}
        compact = {
            "state": st.get("state"),
            "enabled": bool(st.get("enabled")),
            "generation": st.get("generation"),
            "pending": int(st.get("pending") or 0),
            "failed": int(st.get("failed") or 0),
            "busy": bool(st.get("busy")),
            "action": st.get("action") or "",
            "last_error": st.get("last_error") or "",
            "size_bytes": int(st.get("size_bytes") or 0),
            "reason": st.get("reason") or "",
            "objects": int(st.get("objects") or 0),
            "fragments": int(st.get("fragments") or 0),
            "capability": {
                "fts": bool(capability.get("fts")),
                "note": capability.get("note") or "",
                "semantic": bool(capability.get("semantic")),
                "semantic_note": capability.get("semantic_note") or "",
            },
            "vector": {
                "state": vector.get("state"),
                "active_signature": vector.get("active_signature"),
                "complete": bool(vector.get("complete")),
                "failures": int(vector.get("failures") or 0),
                "vectors": int(vector.get("vectors") or 0),
                "expected_chunks": int(vector.get("expected_chunks") or 0),
                "valid_chunks": int(vector.get("valid_chunks") or 0),
                "failed_chunks": int(vector.get("failed_chunks") or 0),
                "failure_reason": vector.get("failure_reason") or "",
                "progress": vector.get("progress"),
                "candidate": active.get("candidate") if active else "",
                "status": active.get("status") if active else "",
                "sets": len(sets),
            },
        }
        return compact

    def shutdown(self):
        with self.lock:
            if self.control is not None:
                self.control.cancelled_flag = True
            if self.worker_control is not None:
                self.worker_control.cancelled_flag = True
            self.closed = True
            listening = self.listening
            self.listening = False
        if listening:
            ki.unregister_listener(self.store, self.wake.set)
        self.wake.set()
        worker = self.worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=0.5)

    def startup(self):
        try:
            ki.recover_after_restart(self.store)
            st = ki.status(self.store)
            if st["state"] != "missing":
                self._ensure_watcher()
            with self.lock:
                if self._running():
                    return
            reason = st.get("reason", "")
            if st["state"] == "partial":
                self._launch(
                    "update", lambda control: ki.update_index(self.store, control=control)
                )
            elif st["state"] == "building" and not self._running() and not self.worker_busy:
                if st.get("generation") is not None:
                    self._launch(
                        "resume",
                        lambda control: ki.update_index(
                            self.store, control=control, resume=True
                        ),
                    )
                else:
                    self._launch(
                        "resume",
                        lambda control: ki.build_index(
                            self.store, control=control, resume=True
                        ),
                    )
            elif st["state"] == "unavailable" and (
                "版本或沿革不符" in reason
                or "身份与当前库不符" in reason
                or "策略或结构版本" in reason
            ):
                self._launch(
                    "rebuild",
                    lambda control: ki.build_index(self.store, control=control, rebuild=True),
                )
        except Exception:  # noqa: BLE001 - startup check never blocks the board
            logging.getLogger(__name__).warning("知识索引启动核对失败")


def install(app, prefix, store, read_body):
    manager = Manager(store)
    app.state.knowledge = manager
    app.state.cancel_knowledge = manager.shutdown
    app.router.add_event_handler("shutdown", manager.shutdown)
    path = prefix + "/knowledge"

    @app.get(path + "/status")
    def knowledge_status():
        return manager.status()

    @app.get(path + "/check")
    def knowledge_check(request: Request, q: str = ""):
        """Read-only local duplicate lookup for new manual records; never writes or calls out."""
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在本机使用", 403)
        query = q.strip() if isinstance(q, str) else ""
        check(1 <= len(query) <= 500, "query", "查重内容须为 1–500 字")
        st = ki.status(store)
        if st["state"] != "complete":
            return {
                "state": st["state"], "warning": st.get("reason") or "本地索引尚不可用",
                "total": 0, "hits": [], "local_only": True,
            }
        try:
            result = ki.search(store, query, limit=5)
        except BoardError as exc:
            return {
                "state": "unavailable", "warning": exc.message,
                "total": 0, "hits": [], "local_only": True,
            }
        hits = [
            {
                "object_key": hit.get("object_key") or hit.get("key") or "",
                "fragment_key": hit.get("fragment_key") or "",
                "title": hit.get("title") or "",
                "date": hit.get("date") or "",
                "text": (hit.get("text") or "")[:240],
            }
            for hit in result.get("hits", [])[:5]
        ]
        return {
            "state": "complete", "warning": result.get("warning") or "",
            "total": result.get("total", len(hits)), "hits": hits, "local_only": True,
        }

    @app.post(path + "/{action}")
    async def knowledge_action(action: str, request: Request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在本机使用", 403)
        body = decode(await read_body(request))

        def run():
            if action in (
                "build",
                "rebuild",
                "resume",
                "update",
                "pause",
                "cancel",
                "retry",
                "disable",
                "enable",
                "vectors",
            ):
                check(body == {}, "$", "请核对请求字段")
            if action == "build":
                return manager.build()
            if action == "rebuild":
                return manager.build(rebuild=True)
            if action == "resume":
                return manager.build(resume=True)
            if action == "update":
                return manager.update()
            if action == "pause":
                return manager.pause()
            if action == "cancel":
                return manager.cancel()
            if action == "retry":
                return manager.retry()
            if action == "disable":
                return manager.disable()
            if action == "enable":
                return manager.enable()
            if action == "vectors":
                return manager.build_vectors()
            if action == "clear":
                check(set(body) <= {"confirm", "library_id"}, "$", "请核对请求字段")
                return manager.clear(body)
            raise BoardError("action", "未知操作")

        try:
            return await run_in_threadpool(run)
        except (KeyError, TypeError, ValueError):
            raise BoardError("format", "输入格式或类型无效，请核对必填项和长度") from None

    manager.startup()
