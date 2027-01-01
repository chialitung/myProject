"""Per-run bounded extraction, resplitting and compact recall."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.config import redact_secret
from app.modules.ai.errors import AiOutputInvalid, AiProviderError, BudgetExceededError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.pipeline.material_candidates import _adjudicate_batch
from app.modules.ai.pipeline.material_chunks import Chunk, split_in_half_with_pos
from app.modules.ai.pipeline.material_steps import _read_step, _write_step
from app.modules.ai.prompts import (
    material_extract,
    material_recall,
)

DEFAULT_MAX_TOKENS = 4096
MAX_TOKENS_CAP = 8192


@dataclass(kw_only=True)
class ExtractionSession:
    db_path: Path
    job_id: str
    gateway: AiGateway
    check_cancel: Callable[[], None]
    on_progress: Callable[[float, str], None] | None
    budget_state: dict[str, Any]
    stats: dict[str, Any]
    failed_chunks: list[dict[str, Any]]
    whitelist: dict
    precheck_fn: Callable[[str, dict], dict]
    requested_kinds: list[str]
    module_id: int | None
    module_name: str | None
    mode: str
    doc_type_code: str
    relevance_policy: str
    relevance_context_by_chunk: dict[int, dict[str, Any]]
    triage_info: dict[str, Any]
    schema: dict
    prompt_version: str
    legacy_v4_prompt: bool
    max_tokens: int
    timeout_s: float
    allow_external: bool
    sem: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(4), init=False)

    async def extract_block(
        self,
        block_text: str,
        context_before: str,
        context_after: str,
        abs_offset: int,
        *,
        depth: int = 0,
        cur_max_tokens: int,
        boosted: bool = False,
        input_hash: str | None = None,
        heading_path: str = "",
        chunk_index: int | None = None,
    ) -> tuple[list[dict], float]:
        self.check_cancel()
        if self.budget_state["paused"]:
            raise BudgetExceededError()
        step_key = sha256_hex(block_text)
        rel_hint = self.relevance_context_by_chunk.get(chunk_index) if chunk_index is not None else None
        rel_hint = rel_hint or {}
        in_hash = input_hash or sha256_hex(
            canonical_json({
                "text": block_text, "before": context_before, "after": context_after,
                "heading_path": heading_path, "pv": self.prompt_version,
                "kinds": self.requested_kinds, "module_id": self.module_id, "mt": cur_max_tokens,
                "extraction_mode": self.mode, "relevance_policy": self.relevance_policy,
                "document_type": self.doc_type_code, "rel_hint": rel_hint,
            })
        )
        # Root-level resume check (sub-blocks also cached by step_key)
        existing = await asyncio.to_thread(_read_step, self.db_path, self.job_id, step_key, in_hash)
        if existing is not None:
            if isinstance(existing.get("candidates"), list):
                cached_cands = json.loads(json.dumps(existing["candidates"], ensure_ascii=False))
                return [
                    {**c, "origin": "explicit" if not self.legacy_v4_prompt else c.get("origin", "explicit")}
                    for c in cached_cands
                    if not c.get("filtered_out")
                    and (c.get("kind") is None or c.get("kind") in self.requested_kinds)
                ], 0.0
            raw_items = existing.get("items") or []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, self.whitelist, self.precheck_fn, abs_offset,
                requested_kinds=self.requested_kinds, chunk_index=chunk_index,
                force_explicit_origin=not self.legacy_v4_prompt, document_type=self.doc_type_code,
            )
            return cands, 0.0

        doc_context: dict[str, Any] = {
            "heading_path": heading_path,
            "document_type": self.doc_type_code,
            "document_type_label": self.triage_info["label"],
            "extraction_mode": self.mode,
            "relevance_policy": self.relevance_policy,
        }
        if rel_hint:
            doc_context["relevance"] = rel_hint
        payload: dict[str, Any] = {
            "text": block_text,
            "context_before": context_before[-120:],
            "context_after": context_after[:120],
            "kinds": self.requested_kinds,
            "requested_kinds": self.requested_kinds,
            "module_id": self.module_id,
            "module_name": self.module_name,
            "allowed_requirement_ids": sorted(self.whitelist["requirement_ids"])[:50],
            "document_type": self.doc_type_code,
            "extraction_mode": self.mode,
            "document_context": doc_context,
        }
        system_prompt = material_extract.SYSTEM_PROMPT
        if self.legacy_v4_prompt:
            payload = {
                "text": block_text, "context_before": context_before, "context_after": context_after,
                "kinds": self.requested_kinds, "requested_kinds": self.requested_kinds,
                "module_id": self.module_id, "module_name": self.module_name,
                "allowed_requirement_ids": sorted(self.whitelist["requirement_ids"])[:50],
                "document_context": {"heading_path": heading_path},
            }
            system_prompt = material_extract.V4_SYSTEM_PROMPT

        for json_attempt in range(2):
            if json_attempt == 1:
                payload["format_retry"] = True
                system_prompt = system_prompt + "\n注意：上次输出非法，本次只输出合法 JSON 对象，禁止 Markdown 围栏和解释文字。"
            req = LlmRequest(
                purpose="material_extract",
                prompt_version=self.prompt_version,
                system_prompt=system_prompt,
                user_payload=payload,
                response_schema=self.schema,
                max_tokens=int(cur_max_tokens),
                timeout_s=self.timeout_s,
                job_id=self.job_id,
                step_key=step_key,
                allow_external=self.allow_external,
            )
            try:
                async with self.sem:
                    self.check_cancel()
                    if self.budget_state["paused"]:
                        raise BudgetExceededError()
                    result = await asyncio.to_thread(self.gateway.complete_structured, req)
            except BudgetExceededError as exc:
                self.budget_state["paused"] = True
                self.budget_state["details"] = exc.details
                raise
            except AiOutputInvalid as exc:
                if json_attempt == 0:
                    continue
                await asyncio.to_thread(
                    _write_step, self.db_path, self.job_id, step_key, "failed", in_hash, None,
                    {"code": "failed_chunk", "reason": "invalid_json", "message": exc.message},
                )
                self.failed_chunks.append({"text": block_text[:200], "reason": "failed_chunk"})
                return [], 0.0

            if result.finish_reason == "length":
                self.stats["truncations"] += 1
                halves = split_in_half_with_pos(block_text)
                if halves is not None and depth < 12:
                    (left_t, left_off), (right_t, right_off) = halves
                    self.stats["resplits"] += 1
                    left_res, left_tok = await self.extract_block(
                        left_t, context_before, (right_t + context_after)[:300], abs_offset + left_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                    right_res, right_tok = await self.extract_block(
                        right_t, (context_before + left_t)[-300:], context_after, abs_offset + right_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                    combined_cands = left_res + right_res
                    # Persist raw-like normalized candidates so root resume reuses directly without re-calls
                    await asyncio.to_thread(
                        _write_step, self.db_path, self.job_id, step_key, "succeeded", in_hash,
                        {"items": [], "candidates": combined_cands, "resplit": True},
                    )
                    return combined_cands, float(result.prompt_tokens + result.completion_tokens)
                if not boosted and cur_max_tokens < MAX_TOKENS_CAP:
                    self.stats["boosted_retries"] += 1
                    return await self.extract_block(
                        block_text, context_before, context_after, abs_offset,
                        depth=depth + 1, cur_max_tokens=min(MAX_TOKENS_CAP, cur_max_tokens * 2), boosted=True,
                        input_hash=sha256_hex(in_hash + "|boost"),
                        heading_path=heading_path, chunk_index=chunk_index,
                    )
                await asyncio.to_thread(
                    _write_step, self.db_path, self.job_id, step_key, "failed", in_hash, None,
                    {"code": "truncated_length", "reason": "length"},
                )
                self.failed_chunks.append({"text": block_text[:200], "reason": "length"})
                return [], float(result.prompt_tokens + result.completion_tokens)

            data = result.data if isinstance(result.data, dict) else {}
            raw_items = data.get("items")
            if not isinstance(raw_items, list):
                raw_items = []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, self.whitelist, self.precheck_fn, abs_offset,
                requested_kinds=self.requested_kinds, chunk_index=chunk_index,
                force_explicit_origin=not self.legacy_v4_prompt, document_type=self.doc_type_code,
            )
            await asyncio.to_thread(
                _write_step, self.db_path, self.job_id, step_key, "succeeded", in_hash,
                {"items": [], "candidates": cands},
            )
            return cands, float(result.prompt_tokens + result.completion_tokens)

        return [], 0.0

    async def run_all(self, target_chunks: list[Chunk]) -> list[dict]:
        total = max(1, len(target_chunks))
        completed_count = 0

        async def task_for(chunk: Chunk) -> list[dict]:
            nonlocal completed_count
            cands, _tok = await self.extract_block(
                chunk.text, chunk.context_before, chunk.context_after, chunk.start_offset,
                cur_max_tokens=self.max_tokens, heading_path=chunk.heading_path, chunk_index=chunk.index,
            )
            completed_count += 1
            if self.on_progress:
                self.on_progress(0.05 + 0.8 * completed_count / total, f"已完成 {completed_count}/{total} 块解析")
            return cands

        raw_results = await asyncio.gather(*(task_for(c) for c in target_chunks), return_exceptions=True)
        out: list[dict] = []
        for chunk_obj, r in zip(target_chunks, raw_results):
            if isinstance(r, BudgetExceededError):
                self.budget_state["paused"] = True
            elif isinstance(r, BaseException):
                from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
                from app.platform.jobs.runner import JobCancelled

                if isinstance(r, (JobCancelled, AiDisabledError, ExternalConsentRequired)):
                    raise r
                self.failed_chunks.append({
                    "text": chunk_obj.text[:200],
                    "reason": "chunk_exception",
                    "error": type(r).__name__,
                })
            elif isinstance(r, list):
                out.extend(r)
        return out

    async def run_recall_pass(
        self,
        recall_chunks: list[Chunk], existing_by_chunk: dict[int, list[dict[str, Any]]],
    ) -> tuple[list[dict], dict[str, Any]]:
        import inspect

        import httpx

        from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
        from app.platform.jobs.runner import JobCancelled

        counters: dict[str, Any] = {
            "llm_calls": 0, "provider_attempts": 0, "truncations": 0, "failed_chunks": 0,
            "invalid_evidence": 0, "cache_hits": 0, "retries": 0, "provider_retries": 0,
            "format_retries": 0, "retry_errors": 0, "errors": {}, "failed_error_types": {},
            "failures": [], "concurrency": 2, "max_concurrency_seen": 0,
        }
        recall_sem = asyncio.Semaphore(2)
        recall_max_tokens = min(MAX_TOKENS_CAP, max(2048, int(self.max_tokens or 4096)))
        recall_timeout = max(90.0, float(self.timeout_s or 90.0))
        secret_values = tuple(
            v for v in (os.environ.get("TM_BOARD2_DEEPSEEK_API_KEY"), os.environ.get("DEEPSEEK_API_KEY")) if v
        )
        try:
            supports_max_attempts = "max_attempts" in inspect.signature(self.gateway.complete_structured).parameters
        except (TypeError, ValueError):
            supports_max_attempts = False
        control_errors = (JobCancelled, AiDisabledError, ExternalConsentRequired)
        retryable_errors = (AiProviderError, TimeoutError, ConnectionError, httpx.TimeoutException, httpx.NetworkError)
        active_calls = 0

        def safe_message(exc: BaseException) -> str:
            raw = str(getattr(exc, "message", "") or exc or type(exc).__name__)
            safe = redact_secret(raw, *secret_values)
            safe = re.sub(r"sk-[A-Za-z0-9_\-]{4,}", "***REDACTED***", safe)
            safe = re.sub(r"(?i)bearer\s+\S+", "Bearer ***REDACTED***", safe)
            return safe[:200]

        def note_error(exc: BaseException) -> None:
            name = type(exc).__name__
            errors = counters["errors"]
            errors[name] = int(errors.get(name) or 0) + 1

        async def record_failure(chunk: Chunk, exc: BaseException, attempts: int, in_hash: str = "") -> list:
            name = type(exc).__name__
            code = str(getattr(exc, "code", "") or name.lower())
            msg = safe_message(exc)
            failed_types = counters["failed_error_types"]
            failed_types[name] = int(failed_types.get(name) or 0) + 1
            counters["failed_chunks"] += 1
            info: dict[str, Any] = {
                "chunk_index": chunk.index, "reason": "compact_recall_failed",
                "error_code": code, "error_type": name, "code": code, "type": name,
                "message": msg, "error": msg, "attempts": attempts,
            }
            details = getattr(exc, "details", None)
            if isinstance(details, dict) and details.get("http_status") is not None:
                info["http_status"] = details["http_status"]
            counters["failures"].append(info)
            await asyncio.to_thread(
                _write_step, self.db_path, self.job_id,
                sha256_hex(f"compact_recall|{chunk.text}"), "failed",
                in_hash or sha256_hex(canonical_json({"chunk": chunk.text, "failure": info})), None,
                {"code": code, "error_code": code, "type": name, "error_type": name, "message": msg},
            )
            return []

        async def task_for(chunk: Chunk) -> list[dict]:
            nonlocal active_calls
            self.check_cancel()
            if self.budget_state["paused"]:
                raise BudgetExceededError()
            existing = existing_by_chunk.get(chunk.index, [])
            existing_summary = [
                {
                    "title": str((c.get("data") or {}).get("title") or c.get("title") or "")[:120],
                    "quotes": [ev.get("quote") for ev in (c.get("evidences") or []) if isinstance(ev, dict) and ev.get("quote")][:4],
                }
                for c in existing[:40]
            ]
            doc_context: dict[str, Any] = {
                "heading_path": chunk.heading_path,
                "document_type": self.doc_type_code,
                "document_type_label": self.triage_info["label"],
                "extraction_mode": self.mode,
                "relevance_policy": self.relevance_policy,
            }
            if self.relevance_context_by_chunk.get(chunk.index):
                doc_context["relevance"] = self.relevance_context_by_chunk[chunk.index]
            base_payload: dict[str, Any] = {
                "text": chunk.text,
                "context_before": chunk.context_before[-120:],
                "context_after": chunk.context_after[:120],
                "existing_candidates": existing_summary,
                "requested_kinds": self.requested_kinds,
                "kinds": self.requested_kinds,
                "document_context": doc_context,
            }
            step_key = sha256_hex(f"compact_recall|{chunk.text}")
            in_hash = sha256_hex(
                canonical_json({
                    "pv": material_recall.PROMPT_VERSION, "text": chunk.text,
                    "existing": existing_summary, "kinds": self.requested_kinds,
                    "module_id": self.module_id, "mt": recall_max_tokens, "doc_context": doc_context,
                })
            )
            existing_step = await asyncio.to_thread(_read_step, self.db_path, self.job_id, step_key, in_hash)
            if existing_step is not None and isinstance(existing_step.get("candidates"), list):
                counters["cache_hits"] += 1
                return [
                    {**c, "origin": "explicit"} for c in json.loads(json.dumps(existing_step["candidates"], ensure_ascii=False))
                    if not c.get("filtered_out") and (c.get("kind") in self.requested_kinds)
                ]

            provider_retries = 0
            format_retries = 0
            attempt_num = 0
            was_retry = False
            cur_tokens = recall_max_tokens
            cur_payload = dict(base_payload)
            cur_system = material_recall.SYSTEM_PROMPT
            result = None
            while True:
                attempt_num += 1
                req = LlmRequest(
                    purpose="material_recall",
                    prompt_version=material_recall.PROMPT_VERSION,
                    system_prompt=cur_system,
                    user_payload=cur_payload,
                    response_schema=material_recall.SCHEMA,
                    max_tokens=cur_tokens,
                    timeout_s=recall_timeout,
                    job_id=self.job_id,
                    step_key=step_key,
                    allow_external=self.allow_external,
                )
                try:
                    async with recall_sem:
                        self.check_cancel()
                        if self.budget_state["paused"]:
                            raise BudgetExceededError()
                        active_calls += 1
                        counters["max_concurrency_seen"] = max(int(counters["max_concurrency_seen"]), active_calls)
                        counters["provider_attempts"] += 1
                        try:
                            if supports_max_attempts:
                                res = await asyncio.to_thread(self.gateway.complete_structured, req, max_attempts=1)
                            else:
                                res = await asyncio.to_thread(self.gateway.complete_structured, req)
                        finally:
                            active_calls -= 1
                    if res.finish_reason == "length":
                        counters["truncations"] += 1
                        raise AiOutputInvalid("补漏输出达到 length 上限，按格式重试一次")
                    result = res
                    counters["llm_calls"] += 1
                    break
                except BudgetExceededError as exc:
                    self.budget_state["paused"] = True
                    self.budget_state["details"] = exc.details
                    raise
                except control_errors:
                    raise
                except AiOutputInvalid as exc:
                    note_error(exc)
                    if was_retry:
                        counters["retry_errors"] += 1
                    if format_retries >= 1:
                        return await record_failure(chunk, exc, attempt_num, in_hash)
                    format_retries += 1
                    counters["format_retries"] += 1
                    counters["retries"] += 1
                    was_retry = True
                    cur_payload = {**base_payload, "format_retry": True, "retry_id": uuid.uuid4().hex[:12]}
                    cur_system = material_recall.SYSTEM_PROMPT + "\n上次输出非法或被截断，只输出合法 JSON items 对象，禁止解释。"
                    cur_tokens = min(MAX_TOKENS_CAP, max(recall_max_tokens, cur_tokens * 2))
                    await asyncio.sleep(0)
                except Exception as exc:
                    note_error(exc)
                    if was_retry:
                        counters["retry_errors"] += 1
                    if isinstance(exc, retryable_errors) and provider_retries < 3 and not self.budget_state["paused"]:
                        provider_retries += 1
                        counters["provider_retries"] += 1
                        counters["retries"] += 1
                        was_retry = True
                        await asyncio.sleep(min(1.0, 0.1 * (2 ** (provider_retries - 1))))
                        continue
                    return await record_failure(chunk, exc, attempt_num, in_hash)

            data = result.data if isinstance(result.data, dict) else {}
            raw_items = data.get("items") if isinstance(data.get("items"), list) else []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, chunk.text, self.whitelist, self.precheck_fn, chunk.start_offset,
                requested_kinds=self.requested_kinds, chunk_index=chunk.index,
                force_explicit_origin=True, document_type=self.doc_type_code,
            )
            valid_cands: list[dict] = []
            for c in cands:
                evs = c.get("evidences") or []
                if (
                    c.get("status") == "rejected" or not evs
                    or not all(ev.get("verified") for ev in evs)
                    or "evidence_not_found" in (c.get("reason_codes") or [])
                ):
                    counters["invalid_evidence"] += 1
                    continue
                c["origin"] = "explicit"
                valid_cands.append(c)
            await asyncio.to_thread(
                _write_step, self.db_path, self.job_id, step_key, "succeeded", in_hash,
                {"items": [], "candidates": valid_cands},
            )
            return valid_cands

        results = await asyncio.gather(*(task_for(c) for c in recall_chunks), return_exceptions=True)
        out: list[dict] = []
        for chunk_obj, r in zip(recall_chunks, results):
            if isinstance(r, BudgetExceededError):
                self.budget_state["paused"] = True
            elif isinstance(r, BaseException):
                if isinstance(r, (JobCancelled, AiDisabledError, ExternalConsentRequired)):
                    raise r
                note_error(r)
                await record_failure(chunk_obj, r, 1)
            elif isinstance(r, list):
                out.extend(r)
        return out, counters
