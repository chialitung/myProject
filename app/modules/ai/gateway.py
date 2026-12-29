"""Unified AI gateway: config/consent/SSRF gates, cache, budget ledger and providers."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.modules.ai.config import (
    AI_SCRIPT_ENV,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    is_loopback_url,
    load_ai_config,
    validate_base_url,
)
from app.modules.ai.errors import (
    AiDisabledError,
    AiOutputInvalid,
    AiProviderError,
    BudgetExceededError,
    ExternalConsentRequired,
)
from app.modules.ai.jsonutil import (
    canonical_json,
    parse_llm_json,
    sha256_hex,
    validate_root_structure,
)
from app.modules.ai.providers import (
    DeepSeekProvider,
    FakeProvider,
    OpenAICompatibleLocalProvider,
    ProviderPort,
    RawProviderResponse,
    ReplayProvider,
    estimate_tokens,
)
from app.platform.config import paths_for_db
from app.platform.db import engine

__all__ = [
    "LlmRequest",
    "LlmResult",
    "AiGateway",
    "AiDisabledError",
    "ExternalConsentRequired",
    "BudgetExceededError",
    "AiProviderError",
    "AiOutputInvalid",
    "ProviderPort",
    "RawProviderResponse",
    "DeepSeekProvider",
    "OpenAICompatibleLocalProvider",
    "FakeProvider",
    "ReplayProvider",
    "get_ai_gateway",
    "get_ai_provider",
    "recover_stale_reservations",
    "compute_cache_key",
]


@dataclass(frozen=True)
class LlmRequest:
    purpose: str
    prompt_version: str
    system_prompt: str
    user_payload: dict | str
    response_schema: dict
    max_tokens: int = 4096
    timeout_s: float = 60.0
    job_id: str | None = None
    step_key: str | None = None
    allow_external: bool = False


@dataclass(frozen=True)
class LlmResult:
    data: dict
    raw_text: str
    prompt_tokens: int
    completion_tokens: int
    model: str
    finish_reason: str
    repaired_syntax_only: bool
    cache_hit: bool
    latency_ms: float


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def compute_cache_key(model: str, req: LlmRequest) -> str:
    return sha256_hex(canonical_json([
        "gateway-2", model, req.purpose, req.prompt_version, req.system_prompt,
        req.response_schema, req.user_payload, req.max_tokens,
    ]))


def _ensure_db_migrated(db_path: Path) -> None:
    if not db_path.exists():
        from app.platform.db.migrate import migrate

        migrate(db_path)
        return
    conn = engine.connect(db_path, readonly=True)
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_usage_ledger'"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        from app.platform.db.migrate import migrate

        migrate(db_path)


class _TokenBucket:
    def __init__(self, capacity: float = 30.0, refill_per_s: float = 0.5) -> None:
        self.capacity = capacity
        self.refill = refill_per_s
        self.tokens = capacity
        self.updated = time.monotonic()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.refill)
            self.updated = now
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                return True
            return False


_EXTERNAL_RATE_LIMIT = _TokenBucket()


def get_ai_provider(ctx: Any, req_purpose: str) -> ProviderPort:
    overrides = getattr(ctx, "_ai_provider_overrides", None)
    if isinstance(overrides, dict):
        if req_purpose in overrides:
            return overrides[req_purpose]
        if "*" in overrides:
            return overrides["*"]
    direct = getattr(ctx, "_ai_provider", None)
    if direct is not None:
        return direct

    db_path = getattr(ctx, "db_path", ctx)
    cfg = load_ai_config(db_path)
    prov_kind = str(cfg.get("provider") or "deepseek").lower()
    model = cfg.get("model") or DEFAULT_MODEL
    base_url = cfg.get("base_url") or DEFAULT_BASE_URL
    if prov_kind == "local":
        local_url = base_url if is_loopback_url(base_url) else "http://127.0.0.1:11434/v1"
        return OpenAICompatibleLocalProvider(
            base_url=local_url,
            model=model,
            api_key=cfg.get("effective_api_key") or "",
        )
    return DeepSeekProvider(
        api_key=cfg.get("effective_api_key") or "",
        base_url=base_url,
        model=model,
        allowed_hosts=list(cfg.get("allowed_hosts") or []),
    )


class AiGateway:
    def __init__(
        self,
        db_path: str | Path,
        config_dir: str | Path,
        *,
        provider: ProviderPort | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.config_dir = Path(config_dir)
        self._provider = provider
        self.max_attempts = 2
        self.backoff_base_s = 0.05

    def _provider_for(self, req: LlmRequest, cfg: dict[str, Any]) -> ProviderPort:
        if self._provider is not None:
            return self._provider
        ctx = getattr(self, "_ctx", None)
        return get_ai_provider(ctx if ctx is not None else type("CtxView", (), {"db_path": self.db_path})(), req.purpose)

    @staticmethod
    def _is_network_provider(provider: ProviderPort) -> bool:
        return bool(getattr(provider, "is_network_provider", False))

    def _target_base_url(self, provider: ProviderPort, cfg: dict[str, Any]) -> str:
        return str(getattr(provider, "base_url", None) or cfg.get("base_url") or DEFAULT_BASE_URL)

    def _external_target(self, provider: ProviderPort, cfg: dict[str, Any]) -> bool:
        base_url = self._target_base_url(provider, cfg)
        is_network = self._is_network_provider(provider)
        flag_external = bool(getattr(provider, "is_external", False))
        if is_network or flag_external:
            return not is_loopback_url(base_url) or (flag_external and not is_network)
        return False

    def preflight(self, *, allow_external: bool, purpose: str = "preflight") -> None:
        """Config / consent / SSRF checks without cache or HTTP (used by job creation)."""
        cfg = load_ai_config(self.db_path)
        provider = self._provider_for(
            LlmRequest(purpose, "", "", {}, {}, allow_external=allow_external), cfg
        )
        self._check_config_consent_ssrf(provider, cfg, allow_external=allow_external)

    def external_target(self) -> bool:
        cfg = load_ai_config(self.db_path)
        provider = self._provider_for(
            LlmRequest("preflight", "", "", {}, {}), cfg
        )
        return self._external_target(provider, cfg)

    def _check_config_consent_ssrf(
        self, provider: ProviderPort, cfg: dict[str, Any], *, allow_external: bool
    ) -> None:
        is_network = self._is_network_provider(provider)
        base_url = self._target_base_url(provider, cfg)
        if is_network or self._provider is None:
            model = str(getattr(provider, "model", None) or cfg.get("model") or "").strip()
            key = getattr(provider, "api_key", None) or cfg.get("effective_api_key") or ""
            loopback = is_loopback_url(base_url)
            if not cfg.get("enabled", True):
                raise AiDisabledError("AI 功能已在设置中被停用")
            if not model:
                raise AiDisabledError("未配置模型名称，请在 AI 设置中配置模型")
            if not loopback and not key:
                raise AiDisabledError("未配置模型 API Key（TM_BOARD2_DEEPSEEK_API_KEY 或设置页密钥）")

        if self._external_target(provider, cfg) and not allow_external:
            raise ExternalConsentRequired()
        validate_base_url(base_url, cfg.get("allowed_hosts"))

    def _read_job_budget(self, conn: sqlite3.Connection, job_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan "
            "FROM ai_job_budgets WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            job_row = conn.execute(
                "SELECT payload_json, status FROM job_queue WHERE id = ?", (job_id,)
            ).fetchone()
            if job_row is None:
                return None
            payload = json.loads(job_row["payload_json"] or "{}")
            max_tok = payload.get("max_tokens")
            max_cost = payload.get("max_cost_yuan")
            conn.execute(
                "INSERT OR IGNORE INTO ai_job_budgets "
                "(job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
                "VALUES (?, ?, ?, 0, 0, ?)",
                (job_id, max_tok, max_cost, _utc_now()),
            )
            return {"max_tokens": max_tok, "max_cost_yuan": max_cost, "extra_tokens": 0, "extra_cost_yuan": 0.0}
        max_tok, max_cost, ex_tok, ex_cost = row
        return {
            "max_tokens": (int(max_tok) + int(ex_tok)) if max_tok is not None else (
                (int(ex_tok) if ex_tok else None)
            ),
            "max_cost_yuan": (float(max_cost) + float(ex_cost)) if max_cost is not None else (
                (float(ex_cost) if ex_cost else None)
            ),
            "extra_tokens": int(ex_tok or 0),
            "extra_cost_yuan": float(ex_cost or 0.0),
        }

    def _budget_precheck(
        self, req: LlmRequest, est_prompt_tokens: int, est_cost_yuan: float, reserve
    ) -> None:
        conn = engine.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            state = conn.execute("SELECT status FROM job_queue WHERE id=?", (req.job_id,)).fetchone()
            if state and state[0] == "paused_budget" and req.prompt_version.startswith("layered."):
                raise BudgetExceededError(details={"job_id": req.job_id, "reason": "paused_budget"})
            if state and state[0] in ("cancelled", "canceled"):
                from app.platform.jobs.runner import JobCancelled
                raise JobCancelled()
            budget = self._read_job_budget(conn, req.job_id) if req.job_id else None
            if budget is None:
                reserve(conn)
                conn.execute("COMMIT")
                return
            sums = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN status='settled' THEN prompt_tokens + completion_tokens "
                "ELSE MAX(COALESCE(reserved_tokens,0), prompt_tokens + completion_tokens) END), 0), "
                "COALESCE(SUM(CASE WHEN status='settled' THEN COALESCE(actual_cost_yuan, estimated_cost_yuan) "
                "ELSE estimated_cost_yuan END), 0) "
                "FROM ai_usage_ledger WHERE job_id = ? AND status IN ('settled', 'reserved', 'unsettled')",
                (req.job_id,),
            ).fetchone()
            used_tokens, used_cost = float(sums[0] or 0), float(sums[1] or 0)
            max_tokens = budget.get("max_tokens")
            max_cost = budget.get("max_cost_yuan")
            over_tokens = max_tokens is not None and (used_tokens + est_prompt_tokens + int(req.max_tokens)) > int(max_tokens)
            over_cost = max_cost is not None and (
                used_cost >= float(max_cost) or (used_cost + est_cost_yuan) > float(max_cost)
            )
            if over_tokens or over_cost:
                now = _utc_now()
                cur = conn.execute(
                    "UPDATE job_queue SET status = 'paused_budget', lease_token = NULL, "
                    "lease_until = NULL, updated_at = ? WHERE id = ? AND status IN ('running', 'queued')",
                    (now, req.job_id),
                )
                rev_row = conn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
                rev = int(rev_row[0]) if rev_row else 0
                payload = json.dumps(
                    {
                        "revision": rev,
                        "scopes": ["job"],
                        "ids": [req.job_id],
                        "job_id": req.job_id,
                        "status": "paused_budget",
                        "progress": None,
                        "reason": "budget_exceeded",
                    },
                    ensure_ascii=False,
                )
                conn.execute(
                    "INSERT INTO outbox_events (topic, payload_json, created_at) "
                    "VALUES ('job.changed', ?, ?)",
                    (payload, now),
                )
                conn.execute("COMMIT")
                raise BudgetExceededError(
                    details={
                        "job_id": req.job_id,
                        "reason": "max_tokens" if over_tokens else "max_cost_yuan",
                        "used_tokens": int(used_tokens),
                        "used_cost_yuan": round(used_cost, 6),
                        "max_tokens": max_tokens,
                        "max_cost_yuan": max_cost,
                    }
                )
            reserve(conn)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _cache_get(self, cache_key: str) -> dict[str, Any] | None:
        with engine.connection(self.db_path, readonly=True) as conn:
            row = conn.execute(
                "SELECT response_json FROM ai_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        if row is None:
            return None
        try:
            body = json.loads(row[0])
        except ValueError:
            return None
        return body if isinstance(body, dict) and "data" in body else None

    def complete_structured(self, req: LlmRequest, *, max_attempts: int | None = None) -> LlmResult:
        start = time.perf_counter()
        _ensure_db_migrated(self.db_path)
        cfg = load_ai_config(self.db_path)
        provider = self._provider_for(req, cfg)
        self._check_config_consent_ssrf(provider, cfg, allow_external=req.allow_external)

        model = str(getattr(provider, "model", None) or cfg.get("model") or "model")
        if req.prompt_version.startswith("layered.") and (self._is_network_provider(provider) or self._external_target(provider, cfg)):
            if model != "deepseek-flash" or self._target_base_url(provider, cfg).rstrip("/") not in (
                "https://api.deepseek.com", "https://api.deepseek.com/v1"
            ):
                raise AiDisabledError("分层分析仅允许 DeepSeek V4.1 Flash 官方接口")
        cache_key = compute_cache_key(canonical_json([
            model, self._target_base_url(provider, cfg), getattr(provider, "temperature", None),
            getattr(provider, "top_p", None), getattr(provider, "provider_name", type(provider).__name__),
            bool(getattr(provider, "native_json_schema", False)),
            *(provider.local_cache_identity() if isinstance(provider, OpenAICompatibleLocalProvider) else []),
        ]), req)
        cached = self._cache_get(cache_key)
        if cached is None and req.job_id and req.prompt_version.startswith("layered."):
            # Resume the already paid split/repair branch, without caching an invalid response.
            with engine.connection(self.db_path, readonly=True) as conn:
                branch = conn.execute(
                    "SELECT step_key FROM ai_job_steps WHERE job_id=? AND step_key IN (?,?) "
                    "AND input_hash=? AND status='succeeded'",
                    (req.job_id, "split:" + cache_key, "repair:" + cache_key, cache_key),
                ).fetchone()
            if branch and branch[0].startswith("repair:"):
                raise AiOutputInvalid("本步骤已记录格式错误，继续格式修复")
            if branch:
                return LlmResult({}, "", 0, 0, model, "length", False, True, 0)
        if cached is not None:
            return LlmResult(
                data=cached["data"],
                raw_text=str(cached.get("raw_text") or canonical_json(cached["data"])),
                prompt_tokens=int(cached.get("prompt_tokens") or 0),
                completion_tokens=int(cached.get("completion_tokens") or 0),
                model=str(cached.get("model") or model),
                finish_reason=str(cached.get("finish_reason") or "stop"),
                repaired_syntax_only=bool(cached.get("repaired_syntax_only", False)),
                cache_hit=True,
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        if req.prompt_version.startswith("layered.") and self._is_network_provider(provider):
            if any(type(cfg.get(k)) not in (int, float) or not 0 < cfg[k] < float("inf")
                   for k in ("input_price_yuan_per_million", "output_price_yuan_per_million")):
                raise AiDisabledError("缺少分层分析模型费率")
        price_in = float(cfg.get("input_price_yuan_per_million") or 2.0)
        price_out = float(cfg.get("output_price_yuan_per_million") or 8.0)
        est_prompt_tokens = estimate_tokens(
            req.system_prompt + canonical_json(req.response_schema) + canonical_json(req.user_payload)
        )
        est_cost_yuan = (est_prompt_tokens * price_in + int(req.max_tokens) * price_out) / 1_000_000.0
        ledger_id = uuid.uuid4().hex
        now = _utc_now()
        provider_name = str(getattr(provider, "provider_name", type(provider).__name__.lower()))

        def reserve(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO ai_usage_ledger "
                "(id, job_id, provider, model, purpose, status, prompt_tokens, completion_tokens, "
                "estimated_cost_yuan, attempts, reserved_tokens, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'reserved', ?, 0, ?, 1, ?, ?, ?)",
                (
                    ledger_id, req.job_id, provider_name, model, req.purpose,
                    est_prompt_tokens, est_cost_yuan, est_prompt_tokens + int(req.max_tokens), now, now,
                ),
            )

        self._budget_precheck(req, est_prompt_tokens, est_cost_yuan, reserve)

        is_external_target = self._external_target(provider, cfg)
        last_error: AiProviderError | None = None
        attempt_limit = max(1, int(max_attempts)) if max_attempts is not None else max(1, self.max_attempts)
        for attempt in range(1, attempt_limit + 1):
            if req.job_id and attempt > 1:
                with engine.connection(self.db_path, readonly=True) as conn:
                    state = conn.execute("SELECT status FROM job_queue WHERE id=?", (req.job_id,)).fetchone()
                if state and state[0] in ("cancelled", "paused_budget"):
                    self._release_ledger(ledger_id)
                    if state[0] == "paused_budget":
                        raise BudgetExceededError(details={"job_id": req.job_id, "reason": "paused_budget"})
                    from app.platform.jobs.runner import JobCancelled
                    raise JobCancelled()
            if is_external_target and not _EXTERNAL_RATE_LIMIT.allow():
                last_error = AiProviderError("外部模型调用频率已达本机安全上限（30 次/分钟），请稍后重试", retryable=True)
            else:
                try:
                    resp = provider.complete(req)
                    return self._handle_response(
                        req, resp, provider, model, ledger_id, price_in, price_out, cache_key, start
                    )
                except AiProviderError as exc:
                    exc.retryable = bool(exc.retryable)
                    last_error = exc
                except (httpx.TimeoutException, TimeoutError) as exc:
                    last_error = AiProviderError("模型服务请求超时", retryable=True)
                    last_error.__cause__ = exc

            if (req.prompt_version.startswith("layered.") and is_external_target
                    and isinstance(last_error.__cause__, (httpx.TimeoutException, TimeoutError, httpx.NetworkError))):
                # The remote endpoint may have processed the request. Preserve its reservation.
                with engine.connection(self.db_path) as conn:
                    conn.execute("UPDATE ai_usage_ledger SET status='unsettled',updated_at=? "
                                 "WHERE id=? AND status='reserved'", (_utc_now(), ledger_id))
                    conn.commit()
                raise last_error
            if last_error.retryable and attempt < attempt_limit:
                conn = engine.connect(self.db_path)
                try:
                    conn.execute(
                        "UPDATE ai_usage_ledger SET attempts = attempts + 1, updated_at = ? "
                        "WHERE id = ? AND status = 'reserved'",
                        (_utc_now(), ledger_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
                delay = min(2.0, self.backoff_base_s * (2 ** (attempt - 1)))
                if delay > 0:
                    time.sleep(delay)
                continue
            break

        self._release_ledger(ledger_id)
        if last_error is not None:
            raise last_error
        raise AiProviderError("模型调用失败", retryable=False)

    def _release_ledger(self, ledger_id: str) -> None:
        conn = engine.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE ai_usage_ledger SET status = 'released', prompt_tokens = 0, "
                "completion_tokens = 0, updated_at = ? WHERE id = ? AND status = 'reserved'",
                (_utc_now(), ledger_id),
            )
            conn.commit()
        finally:
            conn.close()

    def _handle_response(
        self,
        req: LlmRequest,
        resp: RawProviderResponse,
        provider: ProviderPort,
        model: str,
        ledger_id: str,
        price_in: float,
        price_out: float,
        cache_key: str,
        start: float,
    ) -> LlmResult:
        p_tok = max(0, int(resp.prompt_tokens or 0))
        c_tok = max(0, int(resp.completion_tokens or 0))
        cost = (p_tok * price_in + c_tok * price_out) / 1_000_000.0
        resp_model = resp.model or model
        finish_reason = str(resp.finish_reason or "stop")

        try:
            data, repaired = parse_llm_json(resp.text)
        except ValueError:
            data, repaired = None, False

        if finish_reason == "length":
            self._settle_ledger(ledger_id, p_tok, c_tok, cost, resp_model, req, cache_key, "split")
            return LlmResult(
                data=data if data is not None else {},
                raw_text=resp.text,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                model=resp_model,
                finish_reason="length",
                repaired_syntax_only=bool(repaired) if data is not None else False,
                cache_hit=False,
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        errors = validate_root_structure(data, req.response_schema) if data is not None else ["输出非合法 JSON"]
        if data is None or errors:
            self._settle_ledger(ledger_id, p_tok, c_tok, cost, resp_model, req, cache_key, "repair")
            raise AiOutputInvalid(
                "模型输出未通过 JSON 解析或根结构校验",
                details={"errors": errors[:8], "model": resp_model},
            )

        now = _utc_now()
        cache_body = json.dumps(
            {
                "data": data,
                "raw_text": resp.text,
                "finish_reason": finish_reason,
                "repaired_syntax_only": bool(repaired),
                "model": resp_model,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
            },
            ensure_ascii=False,
        )
        conn = engine.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE ai_usage_ledger SET status = 'settled', prompt_tokens = ?, "
                "completion_tokens = ?, actual_cost_yuan = ?, model = ?, updated_at = ? "
                "WHERE id = ?",
                (p_tok, c_tok, cost, resp_model, now, ledger_id),
            )
            conn.execute(
                "INSERT OR REPLACE INTO ai_cache "
                "(cache_key, kind, prompt_version, model, response_json, prompt_tokens, "
                "completion_tokens, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cache_key, req.purpose, req.prompt_version, resp_model, cache_body, p_tok, c_tok, now),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

        return LlmResult(
            data=data,
            raw_text=resp.text,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            model=resp_model,
            finish_reason=finish_reason,
            repaired_syntax_only=bool(repaired),
            cache_hit=False,
            latency_ms=(time.perf_counter() - start) * 1000.0,
        )

    def _settle_ledger(
        self, ledger_id: str, p_tok: int, c_tok: int, cost: float, model: str,
        req: LlmRequest, cache_key: str, branch: str,
    ) -> None:
        conn = engine.connect(self.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE ai_usage_ledger SET status = 'settled', prompt_tokens = ?, "
                "completion_tokens = ?, actual_cost_yuan = ?, model = ?, updated_at = ? "
                "WHERE id = ? AND status = 'reserved'",
                (p_tok, c_tok, cost, model, _utc_now(), ledger_id),
            )
            if (req.job_id and not req.job_id.startswith("adhoc-")
                    and req.prompt_version.startswith("layered.")
                    and (branch == "split" or not req.purpose.endswith("_repair"))):
                conn.execute(
                    "INSERT OR IGNORE INTO ai_job_steps "
                    "(job_id,step_key,status,input_hash,attempt,result_json,updated_at) "
                    "SELECT id,?,'succeeded',?,1,?,? FROM job_queue WHERE id=?",
                    (branch + ":" + cache_key, cache_key, canonical_json({branch: True}), _utc_now(), req.job_id),
                )
            conn.commit()
        finally:
            conn.close()


def recover_stale_reservations(
    db_path: str | Path, active_job_ids: set[str] | None = None
) -> int:
    path = Path(db_path)
    conn = engine.connect(path)
    recovered = 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        active = active_job_ids
        if active is None:
            active = {
                str(r[0])
                for r in conn.execute(
                    "SELECT id FROM job_queue WHERE status = 'running'"
                ).fetchall()
            }
        rows = conn.execute(
            "SELECT id, job_id FROM ai_usage_ledger WHERE status = 'reserved'"
        ).fetchall()
        now = _utc_now()
        affected_jobs: set[str] = set()
        for row in rows:
            lid, jid = str(row[0]), row[1]
            if jid is None or str(jid) not in active:
                cur = conn.execute(
                    "UPDATE ai_usage_ledger SET status = 'unsettled', updated_at = ? "
                    "WHERE id = ? AND status = 'reserved'",
                    (now, lid),
                )
                recovered += cur.rowcount
                if jid is not None:
                    affected_jobs.add(str(jid))
        for jid in affected_jobs:
            conn.execute(
                "UPDATE ai_job_steps SET status = 'needs_review', updated_at = ? "
                "WHERE job_id = ? AND status = 'running'",
                (now, jid),
            )
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return recovered


def get_ai_gateway(ctx: Any) -> AiGateway:
    cached = getattr(ctx, "_ai_gateway", None)
    if cached is not None:
        return cached
    script_path = os.environ.get(AI_SCRIPT_ENV)
    provider: ProviderPort | None = None
    if script_path and Path(script_path).is_file():
        provider = FakeProvider.from_script_file(script_path)
    elif getattr(ctx, "_ai_provider", None) is not None:
        provider = ctx._ai_provider
    paths = paths_for_db(ctx.db_path)
    gateway = AiGateway(ctx.db_path, paths.config_dir, provider=provider)
    gateway._ctx = ctx
    ctx._ai_gateway = gateway
    return gateway
