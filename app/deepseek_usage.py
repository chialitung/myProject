"""Local per-user totals, shared by both board environments. No prompts or keys."""

import logging
import sqlite3
import threading
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

from app.db import _connect, _secure_path
from app.deepseek_config import _path

_STATE_LOCK = threading.Lock()
_STATE = {"ok": True, "last_error": "", "failures": 0, "last_write_at": ""}


def _mark_write(ok, error=""):
    with _STATE_LOCK:
        if ok:
            _STATE["ok"] = True
            _STATE["last_error"] = ""
            _STATE["last_write_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        else:
            _STATE["ok"] = False
            _STATE["last_error"] = error or "用量账本不可写"
            _STATE["failures"] += 1


def _is_busy(exc):
    message = str(exc).lower()
    return "locked" in message or "busy" in message


BEIJING = timezone(timedelta(hours=8))
# https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ (2026-12-20)
# Off-peak fen per million tokens: cached input, uncached input, output.
FLASH = (2, 100, 400)
RATES = {
    "deepseek-flash": FLASH,
    "deepseek-v4-flash": FLASH,
    "deepseek-v4-flash-vision-exp": FLASH,
    "deepseek-v4-pro": (15, 450, 1350),
}
# State Council holiday periods, inclusive MMDD (国办发明电〔2025〕7号、〔2026〕10号).
HOLIDAYS = {
    2026: [(101, 103), (215, 223), (404, 406), (501, 505), (619, 621), (925, 927), (1001, 1007)],
    2027: [(101, 103), (205, 213), (403, 405), (501, 505), (609, 609), (915, 915), (1001, 1007)],
}


def _peak(instant):
    bj = instant.astimezone(BEIJING)
    day = bj.month * 100 + bj.day
    return (
        bj.weekday() < 5
        and (9 <= bj.hour < 12 or 14 <= bj.hour < 18)
        and not any(start <= day <= end for start, end in HOLIDAYS.get(bj.year, ()))
    )


def _count(value):
    return value if type(value) is int and 0 <= value <= 100_000_000 else None


def _measure(usage, model, instant):
    # Keep integer millionths of a fen until display, including tiny cache hits.
    total = _count(usage.get("total_tokens"))
    prompt = _count(usage.get("prompt_tokens"))
    output = _count(usage.get("completion_tokens"))
    hit = _count(usage.get("prompt_cache_hit_tokens"))
    miss = _count(usage.get("prompt_cache_miss_tokens"))
    if any(
        usage.get(key) is not None and _count(usage[key]) is None
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "total_tokens",
        )
    ):
        return total or 0, 0, 1
    if prompt is None and hit is not None and miss is not None:
        prompt = hit + miss
    if prompt is None or output is None:
        return total or 0, 0, 1
    if total is not None and total != prompt + output:
        return total, 0, 1
    total = prompt + output
    if hit is None and miss is not None:
        hit = prompt - miss
    if hit is None and prompt == 0:
        hit = 0
    if (
        model not in RATES
        or hit is None
        or not 0 <= hit <= prompt
        or (miss is not None and miss != prompt - hit)
    ):
        return total, 0, 1
    cached, uncached, generated = RATES[model]
    cost = hit * cached + (prompt - hit) * uncached + output * generated
    return total, cost * (2 if _peak(instant) else 1), 0


def _database():
    path = _secure_path(_path(create=True, filename="deepseek-usage.sqlite3"))
    return _connect(path)


def record_usage(reply, model):
    """Count each upstream response before business validation or retries."""
    if not isinstance(reply, dict) or not isinstance(reply.get("usage"), dict):
        return
    try:
        created = reply.get("created")
        instant = (
            datetime.fromtimestamp(created, UTC)
            if type(created) is int and created > 0
            else datetime.now(UTC)
        )
        tokens, cost, unknown = _measure(reply["usage"], model, instant)
        with closing(_database()) as db:
            db.execute("PRAGMA busy_timeout=3000")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("""CREATE TABLE IF NOT EXISTS daily (
                day TEXT PRIMARY KEY, calls INTEGER, tokens INTEGER, cost INTEGER, unpriced INTEGER)""")
            db.execute(
                """INSERT INTO daily VALUES (?,1,?,?,?)
                ON CONFLICT(day) DO UPDATE SET calls=calls+1, tokens=tokens+excluded.tokens,
                cost=cost+excluded.cost, unpriced=unpriced+excluded.unpriced""",
                (instant.astimezone().date().isoformat(), tokens, cost, unknown),
            )
        _mark_write(True)
    except Exception:  # noqa: BLE001 - Accounting failures must never trigger a paid retry.
        _mark_write(False, "用量记录异常：本机状态目录不可写")
        logging.getLogger(__name__).warning("DeepSeek 用量记录失败，请检查本机状态目录。")


def daily_usage():
    now = datetime.now().astimezone()
    with closing(_database()) as db:
        rows = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily'").fetchone():
            rows = [dict(row) for row in db.execute("SELECT * FROM daily ORDER BY day DESC")]
    return {
        "today": now.date().isoformat(),
        "zone": now.strftime("%Z (UTC%z)"),
        "days": rows,
        "calendar_end": max(HOLIDAYS),
    }




_ATTEMPT_LOCK = threading.RLock()
_ATTEMPT_STATE = [None, None]


def _reset_attempt_connection():
    with _ATTEMPT_LOCK:
        if _ATTEMPT_STATE[1] is not None:
            try:
                _ATTEMPT_STATE[1].close()
            except sqlite3.Error:
                pass
        _ATTEMPT_STATE[0] = None
        _ATTEMPT_STATE[1] = None


def _attempt_connection():
    path = _secure_path(_path(create=True, filename="deepseek-usage.sqlite3"))
    with _ATTEMPT_LOCK:
        if _ATTEMPT_STATE[0] == path and _ATTEMPT_STATE[1] is not None:
            return _ATTEMPT_STATE[1]
        if _ATTEMPT_STATE[1] is not None:
            try:
                _ATTEMPT_STATE[1].close()
            except sqlite3.Error:
                pass
        conn = sqlite3.connect(str(path), timeout=3, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=3000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS batch_attempts(
                batch_id TEXT NOT NULL, attempt INTEGER NOT NULL, step TEXT NOT NULL,
                category TEXT NOT NULL, model TEXT, status TEXT NOT NULL,
                reserved INTEGER, tokens INTEGER, prompt_tokens INTEGER,
                completion_tokens INTEGER, cache_hit_tokens INTEGER,
                cost_micros INTEGER, unpriced INTEGER, created_at TEXT NOT NULL,
                PRIMARY KEY(batch_id, attempt))"""
        )
        _ATTEMPT_STATE[0], _ATTEMPT_STATE[1] = path, conn
        return conn


def record_attempt(
    batch_id,
    attempt,
    step,
    *,
    category="analysis",
    model="",
    status="settled",
    reserved=0,
    tokens=None,
    usage=None,
    created=None,
):
    """Persist one batch attempt without touching the daily totals a second time."""
    try:
        usage = usage if isinstance(usage, dict) else {}
        prompt = _count(usage.get("prompt_tokens"))
        output = _count(usage.get("completion_tokens"))
        hit = _count(usage.get("prompt_cache_hit_tokens"))
        total = _count(usage.get("total_tokens"))
        measured, cost, unpriced = _measure(usage, model, datetime.now(UTC)) if usage else (tokens, 0, 1)
        if tokens is None and total is not None:
            tokens = total
        row = (
            str(batch_id),
            int(attempt),
            str(step),
            str(category),
            str(model or ""),
            str(status),
            int(reserved or 0),
            None if tokens is None else int(tokens),
            prompt,
            output,
            hit,
            int(cost or 0),
            int(unpriced or 0),
            str(created or datetime.now(UTC).isoformat()),
        )
        for retry in range(3):
            try:
                with _ATTEMPT_LOCK:
                    db = _attempt_connection()
                    db.execute(
                        """INSERT OR REPLACE INTO batch_attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        row,
                    )
                _mark_write(True)
                return True
            except sqlite3.OperationalError as exc:
                if _is_busy(exc) and retry < 2:
                    time.sleep((0.05, 0.1, 0.2)[retry])
                    continue
                raise
            except sqlite3.DatabaseError:
                _reset_attempt_connection()
                raise
    except Exception:  # noqa: BLE001 - Accounting failures must never trigger a paid retry.
        _mark_write(False, "用量记录异常：批次账本不可写")
        logging.getLogger(__name__).warning("DeepSeek 批次用量记录失败，请检查本机状态目录。")
        return False


def reconcile_inflight():
    """Turn stale inflight reservations into unsettled rows after a restart."""
    try:
        with _ATTEMPT_LOCK:
            db = _attempt_connection()
            cursor = db.execute(
                """UPDATE batch_attempts SET status='unsettled',
                   unpriced=CASE WHEN unpriced IS NULL OR unpriced=0 THEN 1 ELSE unpriced END
                   WHERE status='inflight'"""
            )
            changed = int(cursor.rowcount or 0)
        _mark_write(True)
        return changed
    except Exception:  # noqa: BLE001 - startup recovery never blocks the board
        _mark_write(False, "用量记录异常：无法核对在途账本")
        logging.getLogger(__name__).warning("DeepSeek 在途账本核对失败。")
        return 0


def diagnostics():
    """Safe read-only accounting status for diagnostics; never includes prompts or keys."""
    with _STATE_LOCK:
        result = {
            "ok": _STATE["ok"],
            "writable": _STATE["ok"],
            "state": "ok" if _STATE["ok"] else "write_failed",
            "last_error": _STATE["last_error"],
            "failures": _STATE["failures"],
            "last_write_at": _STATE["last_write_at"],
            "inflight": 0,
            "unsettled": 0,
            "total_attempts": 0,
        }
    try:
        path = _path(create=False, filename="deepseek-usage.sqlite3")
    except Exception:  # noqa: BLE001
        result.update(ok=False, writable=False, state="unavailable", last_error="用量账本状态不可用")
        return result
    try:
        if not path.is_file():
            result["state"] = "empty" if result["ok"] else result["state"]
            return result
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            conn.execute("PRAGMA busy_timeout=2000")
            table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_attempts'"
            ).fetchone()
            if table is not None:
                counts = {
                    row[0]: row[1]
                    for row in conn.execute("SELECT status, COUNT(*) FROM batch_attempts GROUP BY status")
                }
                result["inflight"] = int(counts.get("inflight", 0))
                result["unsettled"] = int(counts.get("unsettled", 0))
                result["total_attempts"] = int(sum(counts.values()))
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        result.update(
            ok=False, writable=False, state="corrupt",
            last_error="用量账本损坏或无法读取",
        )
    except Exception:  # noqa: BLE001
        result.update(
            ok=False, writable=False, state="unavailable",
            last_error="用量账本状态不可用",
        )
    return result


def batch_ledger(batch_id):
    """Read attempts for one batch; returns an empty list when nothing is recorded."""
    try:
        with _ATTEMPT_LOCK:
            db = _attempt_connection()
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_attempts'"
            ).fetchone():
                return []
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM batch_attempts WHERE batch_id=? ORDER BY attempt", (str(batch_id),)
                )
            ]
    except Exception:  # noqa: BLE001
        return []
