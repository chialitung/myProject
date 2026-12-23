"""Long-text material pipeline: semantic chunks, bounded asyncio, resplit, merge, clusters, gaps."""

from __future__ import annotations

import asyncio
import bisect
import difflib
import json
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from app.modules.ai.adjudicator import adjudicate_item, counts_by_status, load_whitelist
from app.modules.ai.evidence import find_deadline_words
from app.modules.ai.errors import AiOutputInvalid, BudgetExceededError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.prompts import material_extract, material_gap_fill, material_name_cluster
from app.platform.db import engine

DEFAULT_MAX_TOKENS = 4096
MAX_TOKENS_CAP = 8192
SPLIT_SIMILARITY_THRESHOLD = 0.78

_ACTION_VERB_RE = re.compile(r"完成|上线|交付|发布|评审|验收|修复|推进|确认|提交|跟进|排查|部署|联调|回归")
_PARA_SPLIT_RE = re.compile(r"\n\s*\n")
_SENTENCE_RE = re.compile(r"[^。！？!?\n]+[。！？!?]?")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    context_before: str
    context_after: str
    start_offset: int
    end_offset: int

    @property
    def step_key(self) -> str:
        return sha256_hex(self.text)


def _paragraph_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    pos = 0
    cur_start: int | None = None
    cur_end: int = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        line_end = pos + len(line)
        is_break = not stripped or (stripped.startswith("#") and cur_start is not None)
        if is_break and cur_start is not None:
            spans.append((cur_start, cur_end))
            cur_start = None
        if stripped and cur_start is None:
            start = pos + (len(line) - len(line.lstrip()))
            cur_start = start
        if stripped:
            cur_end = pos + len(line.rstrip())
        pos = line_end
    if cur_start is not None and cur_end > cur_start:
        spans.append((cur_start, cur_end))
    return spans or [(0, len(text))] if text else []


def _sentence_spans(text: str, base: int) -> list[tuple[int, int]]:
    out = []
    for m in _SENTENCE_RE.finditer(text):
        s, e = base + m.start(), base + m.end()
        if text[m.start() : m.end()].strip():
            out.append((s, e))
    return out or [(base, base + len(text))]


def chunk_material(text: str, max_chars: int = 1200) -> list[Chunk]:
    max_chars = max(20, int(max_chars))
    paras = _paragraph_spans(text)
    units: list[tuple[int, int]] = []
    for s, e in paras:
        if e - s > max_chars:
            sub = _sentence_spans(text[s:e], s)
            units.extend(sub)
        else:
            units.append((s, e))
    # Pack units into main chunks (target size max_chars) while tracking individual paragraph windows
    groups: list[tuple[int, int]] = []
    gs: int | None = None
    ge: int = 0
    for s, e in units:
        if gs is None:
            gs, ge = s, e
        elif (e - gs) <= max_chars:
            ge = e
        else:
            groups.append((gs, ge))
            gs, ge = s, e
    if gs is not None and ge > gs:
        groups.append((gs, ge))

    para_starts = [s for s, _e in paras]
    chunks: list[Chunk] = []
    for idx, (s, e) in enumerate(groups):
        p_idx = max(0, bisect.bisect_right(para_starts, s) - 1)
        before = text[paras[p_idx - 1][0] : paras[p_idx - 1][1]][-300:] if p_idx > 0 else ""
        after_p = p_idx + 1
        after = text[paras[after_p][0] : paras[after_p][1]][:300] if after_p < len(paras) and paras[after_p][0] >= e else ""
        chunks.append(
            Chunk(
                index=idx,
                text=text[s:e],
                context_before=before,
                context_after=after,
                start_offset=s,
                end_offset=e,
            )
        )
    return chunks


def split_in_half_with_pos(text: str) -> tuple[tuple[str, int], tuple[str, int]] | None:
    if len(text.strip()) < 12:
        return None
    mid = len(text) // 2
    best_cut = None
    for m in re.finditer(r"\n+|[。！？!?；;]", text):
        cut = m.end()
        if abs(cut - mid) < abs((best_cut or mid) - mid) and 0 < cut < len(text):
            best_cut = cut
    if best_cut is None:
        best_cut = mid
    if best_cut <= 0 or best_cut >= len(text):
        return None
    left = text[:best_cut]
    right = text[best_cut:]
    if not left.strip() or not right.strip():
        return None
    return (left, 0), (right, best_cut)


def normalize_title_key(title: str) -> str:
    s = unicodedata.normalize("NFKC", str(title or "")).lower()
    for mod in ("请尽快", "请", "务必", "需要", "需", "尽快", "及时", "后续"):
        if s.startswith(mod):
            s = s[len(mod) :]
            break
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat.startswith("P") or cat.startswith("Z") or ch.isspace():
            continue
        out.append(ch)
    return "".join(out)


def canonical_key(cand: dict[str, Any]) -> str:
    data = cand.get("data") or {}
    title = data.get("title") or cand.get("title") or ""
    kind = data.get("kind") or cand.get("kind") or ""
    module_id = data.get("module_id")
    due_date = data.get("due_date")
    return f"{normalize_title_key(title)}|{kind}|{module_id or ''}|{due_date or ''}"


def merge_canonical(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for cand in candidates:
        if cand.get("status") == "rejected":
            continue
        key = canonical_key(cand)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(cand)

    merged: list[dict[str, Any]] = []
    for key in order:
        items = groups[key]
        base = next((c for c in items if c.get("status") == "accepted"), items[0])
        out = dict(base)
        out["data"] = dict(base.get("data") or {})
        ev_list: list[dict] = []
        seen_quotes: set[str] = set()
        reason_map: dict[str, dict] = {}
        for item in items:
            for ev in item.get("evidences") or [{"quote": item.get("evidence_quote"), "start": item.get("evidence_start"), "end": item.get("evidence_end")}]:
                q = ev.get("quote")
                if q and q not in seen_quotes:
                    seen_quotes.add(q)
                    ev_list.append(dict(ev))
            for r in item.get("reasons") or []:
                rc = r.get("code")
                if rc not in reason_map:
                    reason_map[rc] = dict(r)
        any_review = any(c.get("status") == "needs_review" for c in items)
        out["evidences"] = ev_list
        out["evidence_quotes"] = [e["quote"] for e in ev_list]
        out["evidence_quote"] = ev_list[0]["quote"] if ev_list else out.get("evidence_quote")
        out["evidence_start"] = ev_list[0]["start"] if ev_list else out.get("evidence_start")
        out["evidence_end"] = ev_list[0]["end"] if ev_list else out.get("evidence_end")
        out["merged_count"] = len(items)
        out["reasons"] = list(reason_map.values())
        out["reason_codes"] = sorted({c for c in reason_map if c != "id_normalized"})
        if any_review and base.get("status") != "accepted":
            out["status"] = "needs_review"
            out["default_selected"] = False
        elif any_review and base.get("status") == "accepted":
            non_info_codes = [c for c in out["reason_codes"] if c != "id_normalized"]
            out["status"] = "needs_review" if non_info_codes else "accepted"
            out["default_selected"] = out["status"] == "accepted"
        merged.append(out)
    return merged


def _bigrams(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(max(1, len(text) - 1))} if text else set()


def title_similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    seq = difflib.SequenceMatcher(None, a, b).ratio()
    ga, gb = _bigrams(a), _bigrams(b)
    jac = len(ga & gb) / len(ga | gb) if (ga or gb) else 0.0
    return max(seq, jac)


def assign_clusters(candidates: list[dict[str, Any]]) -> dict[str, list[int]]:
    n = len(candidates)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    keys = [normalize_title_key((c.get("data") or {}).get("title") or c.get("title") or "") for c in candidates]
    for i in range(n):
        for j in range(i + 1, n):
            ci, cj = candidates[i], candidates[j]
            if (ci.get("data") or {}).get("kind") != (cj.get("data") or {}).get("kind"):
                continue
            mi, mj = (ci.get("data") or {}).get("module_id"), (cj.get("data") or {}).get("module_id")
            if mi is not None and mj is not None and mi != mj:
                continue
            if title_similarity(keys[i], keys[j]) >= SPLIT_SIMILARITY_THRESHOLD:
                union(i, j)
    groups: dict[int, list[int]] = {}
    for idx in range(n):
        groups.setdefault(find(idx), []).append(idx)
    cluster_map: dict[str, list[int]] = {}
    cid_seq = 1
    for members in groups.values():
        if len(members) >= 2:
            cid = f"CL{cid_seq}"
            cid_seq += 1
            cluster_map[cid] = members
            for idx in members:
                candidates[idx]["cluster_id"] = cid
                candidates[idx]["cluster_hint"] = "疑似重复/相关候选，可在预览中合并"
    return cluster_map


def find_uncovered_spans(text: str, candidates: list[dict[str, Any]], max_spans: int = 8) -> list[str]:
    spans: list[tuple[int, int]] = []
    for c in candidates:
        s, e = c.get("evidence_start"), c.get("evidence_end")
        if isinstance(s, int) and isinstance(e, int) and e > s:
            spans.append((s, e))
    uncovered: list[str] = []
    for m in _SENTENCE_RE.finditer(text):
        sent = m.group(0).strip()
        if len(sent) < 8:
            continue
        is_signal = (
            bool(re.search(r"\d", sent))
            or bool(find_deadline_words(sent))
            or bool(_ACTION_VERB_RE.search(sent))
            or any(w in sent for w in ("不得", "禁止", "暂缓", "风险", "需求"))
        )
        if not is_signal:
            continue
        s0, e0 = m.start(), m.end()
        overlap = sum(
            max(0, min(e0, be) - max(s0, bs)) for bs, be in spans
        )
        if overlap < (e0 - s0) * 0.5:
            uncovered.append(sent)
    return uncovered[:max_spans]


def emit_job_progress(
    db_path: str | Path,
    hub: Any,
    job_id: str,
    status: str,
    progress: float,
    message: str,
    *,
    persist_queue_progress: bool = True,
) -> None:
    now = datetime.now(UTC).isoformat()
    with engine.connection(db_path, readonly=True) as rconn:
        rev_row = rconn.execute("SELECT revision FROM workspace_meta WHERE id=1").fetchone()
        rev = int(rev_row[0]) if rev_row else 0
    payload = {
        "revision": rev,
        "scopes": ["job", "ai"],
        "ids": [job_id],
        "job_id": job_id,
        "status": status,
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
        "progress_message": message,
        "message": message,
    }
    if hub is not None:
        hub.publish(payload, event="job", event_id=rev)
    conn = engine.connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        if persist_queue_progress:
            conn.execute(
                "UPDATE job_queue SET progress = ?, progress_message = ?, updated_at = ? WHERE id = ?",
                (max(0.0, min(1.0, float(progress))), message, now, job_id),
            )
        conn.execute(
            "INSERT INTO outbox_events (topic, payload_json, created_at) VALUES ('job.changed', ?, ?)",
            (json.dumps(payload, ensure_ascii=False), now),
        )
        conn.commit()
    finally:
        conn.close()


def _read_step(db_path: str | Path, job_id: str, step_key: str, input_hash: str) -> dict | None:
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT status, input_hash, result_json FROM ai_job_steps WHERE job_id = ? AND step_key = ?",
            (job_id, step_key),
        ).fetchone()
    if row and row[0] == "succeeded" and row[1] == input_hash and row[2]:
        try:
            return json.loads(row[2])
        except ValueError:
            return None
    return None


def _write_step(
    db_path: str | Path,
    job_id: str,
    step_key: str,
    status: str,
    input_hash: str,
    result: dict | None = None,
    error: dict | None = None,
) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO ai_job_steps "
            "(job_id, step_key, status, input_hash, attempt, result_json, error_json, updated_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(job_id, step_key) DO UPDATE SET status = excluded.status, "
            "input_hash = excluded.input_hash, attempt = ai_job_steps.attempt + 1, "
            "result_json = excluded.result_json, error_json = excluded.error_json, updated_at = excluded.updated_at",
            (
                job_id, step_key, status, input_hash,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def run_material_pipeline(
    ctx: Any,
    *,
    text: str,
    job_id: str | None = None,
    gateway: AiGateway | None = None,
    allow_external: bool = False,
    kinds: list[str] | None = None,
    module_id: int | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    chunk_chars: int = 1200,
    cancel_event: Any = None,
    timeout_s: float = 60.0,
    do_gap_fill: bool = True,
    do_cluster_naming: bool = True,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    from app.modules.ai.gateway import get_ai_gateway

    db_path = Path(ctx.db_path)
    gateway = gateway or get_ai_gateway(ctx)
    job_id = job_id or "adhoc-" + uuid.uuid4().hex[:12]
    prompt_version = material_extract.PROMPT_VERSION
    schema = material_extract.SCHEMA

    with engine.connection(db_path, readonly=True) as conn:
        whitelist = load_whitelist(conn)
        module_name = None
        if module_id is not None:
            row = conn.execute("SELECT name FROM modules WHERE id = ?", (module_id,)).fetchone()
            module_name = row[0] if row else None

    def precheck_fn(kind: str, data: dict) -> dict:
        from app.modules.records.application.precheck_local import local_precheck

        candidate = {k: v for k, v in data.items() if v is not None}
        if kind == "task":
            candidate["detail"] = candidate.get("detail") or candidate.get("title") or ""
            if not candidate.get("owner") or not candidate.get("due_date"):
                candidate["need_info"] = 1
            if not candidate.get("stage_id"):
                candidate["stage_id"] = _default_stage_for(db_path, module_id, data.get("module_id"))
        elif kind == "risk":
            candidate["desc"] = candidate.get("desc") or candidate.get("description") or candidate.get("title") or ""
        return local_precheck(db_path, kind, candidate)

    chunks = chunk_material(text, max_chars=chunk_chars)
    stats: dict[str, int] = {"truncations": 0, "resplits": 0, "boosted_retries": 0, "chunks_done": 0}
    failed_chunks: list[dict[str, Any]] = []
    budget_state = {"paused": False, "details": None}
    sem = asyncio.Semaphore(4)

    def check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            from app.platform.jobs.runner import JobCancelled

            raise JobCancelled()

    async def extract_block(
        block_text: str,
        context_before: str,
        context_after: str,
        abs_offset: int,
        *,
        depth: int = 0,
        cur_max_tokens: int = max_tokens,
        boosted: bool = False,
        input_hash: str | None = None,
    ) -> tuple[list[dict], float]:
        check_cancel()
        if budget_state["paused"]:
            raise BudgetExceededError()
        step_key = sha256_hex(block_text)
        in_hash = input_hash or sha256_hex(
            canonical_json({
                "text": block_text, "before": context_before, "after": context_after,
                "pv": prompt_version, "kinds": kinds, "module_id": module_id, "mt": cur_max_tokens,
            })
        )
        # Root-level resume check (sub-blocks also cached by step_key)
        existing = await asyncio.to_thread(_read_step, db_path, job_id, step_key, in_hash)
        if existing is not None:
            if isinstance(existing.get("candidates"), list):
                return json.loads(json.dumps(existing["candidates"], ensure_ascii=False)), 0.0
            raw_items = existing.get("items") or []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, whitelist, precheck_fn, abs_offset
            )
            return cands, 0.0

        payload: dict[str, Any] = {
            "text": block_text,
            "context_before": context_before,
            "context_after": context_after,
            "kinds": kinds or ["task", "risk", "agenda"],
            "module_id": module_id,
            "module_name": module_name,
            "allowed_requirement_ids": sorted(whitelist["requirement_ids"])[:50],
        }
        system_prompt = material_extract.SYSTEM_PROMPT

        for json_attempt in range(2):
            if json_attempt == 1:
                payload["format_retry"] = True
                system_prompt = system_prompt + "\n注意：上次输出非法，本次只输出合法 JSON 对象，禁止 Markdown 围栏和解释文字。"
            req = LlmRequest(
                purpose="material_extract",
                prompt_version=prompt_version,
                system_prompt=system_prompt,
                user_payload=payload,
                response_schema=schema,
                max_tokens=int(cur_max_tokens),
                timeout_s=timeout_s,
                job_id=job_id,
                step_key=step_key,
                allow_external=allow_external,
            )
            try:
                async with sem:
                    check_cancel()
                    if budget_state["paused"]:
                        raise BudgetExceededError()
                    result = await asyncio.to_thread(gateway.complete_structured, req)
            except BudgetExceededError as exc:
                budget_state["paused"] = True
                budget_state["details"] = exc.details
                raise
            except AiOutputInvalid as exc:
                if json_attempt == 0:
                    continue
                await asyncio.to_thread(
                    _write_step, db_path, job_id, step_key, "failed", in_hash, None,
                    {"code": "failed_chunk", "reason": "invalid_json", "message": exc.message},
                )
                failed_chunks.append({"text": block_text[:200], "reason": "failed_chunk"})
                return [], 0.0

            if result.finish_reason == "length":
                stats["truncations"] += 1
                halves = split_in_half_with_pos(block_text)
                if halves is not None and depth < 12:
                    (left_t, left_off), (right_t, right_off) = halves
                    stats["resplits"] += 1
                    left_res, left_tok = await extract_block(
                        left_t, context_before, "", abs_offset + left_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                    )
                    right_res, right_tok = await extract_block(
                        right_t, "", context_after, abs_offset + right_off,
                        depth=depth + 1, cur_max_tokens=cur_max_tokens, boosted=boosted,
                    )
                    combined_cands = left_res + right_res
                    # Persist raw-like normalized candidates so root resume reuses directly without re-calls
                    await asyncio.to_thread(
                        _write_step, db_path, job_id, step_key, "succeeded", in_hash,
                        {"items": [], "candidates": combined_cands, "resplit": True},
                    )
                    return combined_cands, float(result.prompt_tokens + result.completion_tokens)
                if not boosted and cur_max_tokens < MAX_TOKENS_CAP:
                    stats["boosted_retries"] += 1
                    return await extract_block(
                        block_text, context_before, context_after, abs_offset,
                        depth=depth + 1, cur_max_tokens=min(MAX_TOKENS_CAP, cur_max_tokens * 2), boosted=True,
                        input_hash=sha256_hex(in_hash + "|boost"),
                    )
                await asyncio.to_thread(
                    _write_step, db_path, job_id, step_key, "failed", in_hash, None,
                    {"code": "truncated_length", "reason": "length"},
                )
                failed_chunks.append({"text": block_text[:200], "reason": "length"})
                return [], float(result.prompt_tokens + result.completion_tokens)

            data = result.data if isinstance(result.data, dict) else {}
            raw_items = data.get("items")
            if not isinstance(raw_items, list):
                raw_items = []
            cands = await asyncio.to_thread(
                _adjudicate_batch, raw_items, block_text, whitelist, precheck_fn, abs_offset
            )
            await asyncio.to_thread(
                _write_step, db_path, job_id, step_key, "succeeded", in_hash,
                {"items": [], "candidates": cands},
            )
            return cands, float(result.prompt_tokens + result.completion_tokens)

        return [], 0.0

    async def run_all() -> list[dict]:
        total = max(1, len(chunks))
        completed_count = 0

        async def task_for(chunk: Chunk) -> list[dict]:
            nonlocal completed_count
            cands, _tok = await extract_block(
                chunk.text, chunk.context_before, chunk.context_after, chunk.start_offset
            )
            completed_count += 1
            if on_progress:
                on_progress(0.05 + 0.8 * completed_count / total, f"已完成 {completed_count}/{len(chunks)} 块解析")
            return cands

        raw_results = await asyncio.gather(*(task_for(c) for c in chunks), return_exceptions=True)
        out: list[dict] = []
        for chunk_obj, r in zip(chunks, raw_results):
            if isinstance(r, BudgetExceededError):
                budget_state["paused"] = True
            elif isinstance(r, BaseException):
                from app.modules.ai.errors import AiDisabledError, ExternalConsentRequired
                from app.platform.jobs.runner import JobCancelled

                if isinstance(r, (JobCancelled, AiDisabledError, ExternalConsentRequired)):
                    raise r
                failed_chunks.append({
                    "text": chunk_obj.text[:200],
                    "reason": "chunk_exception",
                    "error": type(r).__name__,
                })
            elif isinstance(r, list):
                out.extend(r)
        return out

    started = time.perf_counter()
    check_cancel()
    if on_progress:
        on_progress(0.02, f"开始解析材料，共 {len(chunks)} 个分块")

    # Allow resuming a job previously marked paused_budget when invoked again
    if job_id and not job_id.startswith("adhoc-"):
        _prepare_budget_row(db_path, job_id)

    candidates_raw = asyncio.run(run_all()) if not _has_running_loop() else _run_coro_sync(run_all())

    check_cancel()
    if on_progress:
        on_progress(0.88, "候选合并与聚类中")

    non_rejected = [c for c in candidates_raw if c.get("status") != "rejected"]
    rejected_cands = [c for c in candidates_raw if c.get("status") == "rejected"]
    candidates = merge_canonical(non_rejected)

    # Gap fill on high-signal uncovered spans (at most 1 targeted round, non-blocking on failure)
    gap_fill_info: dict[str, Any] = {"attempted": False, "missing_spans": 0, "added": 0}
    if do_gap_fill and not budget_state["paused"]:
        gaps = find_uncovered_spans(text, candidates)
        if gaps:
            gap_fill_info["attempted"] = True
            gap_fill_info["missing_spans"] = len(gaps)
            try:
                req = LlmRequest(
                    purpose="material_gap_fill",
                    prompt_version=material_gap_fill.PROMPT_VERSION,
                    system_prompt=material_gap_fill.SYSTEM_PROMPT,
                    user_payload={"missing_spans": gaps},
                    response_schema=material_gap_fill.SCHEMA,
                    max_tokens=min(2048, max_tokens),
                    timeout_s=timeout_s,
                    job_id=job_id,
                    step_key="gap_fill_1",
                    allow_external=allow_external,
                )
                gres = gateway.complete_structured(req)
                graw = (gres.data or {}).get("items") if isinstance(gres.data, dict) else []
                if isinstance(graw, list):
                    gcands = _adjudicate_batch(graw, text, whitelist, precheck_fn, 0)
                    before_n = len(candidates)
                    candidates = merge_canonical(candidates + gcands)
                    gap_fill_info["added"] = max(0, len(candidates) - before_n)
            except Exception as exc:
                gap_fill_info["error"] = type(exc).__name__

    cluster_map = assign_clusters(candidates)
    cluster_names: dict[str, str] = {}
    if cluster_map:
        for cid, members in cluster_map.items():
            first_title = (candidates[members[0]].get("data") or {}).get("title") or candidates[members[0]].get("title") or ""
            cluster_names[cid] = str(first_title)
        if do_cluster_naming and not budget_state["paused"]:
            try:
                groups_payload = [
                    {"cluster_id": cid, "titles": [str((candidates[i].get("data") or {}).get("title") or candidates[i].get("title") or "") for i in members[:6]]}
                    for cid, members in list(cluster_map.items())[:20]
                ]
                nreq = LlmRequest(
                    purpose="material_name_cluster",
                    prompt_version=material_name_cluster.PROMPT_VERSION,
                    system_prompt=material_name_cluster.SYSTEM_PROMPT,
                    user_payload={"groups": groups_payload},
                    response_schema=material_name_cluster.SCHEMA,
                    max_tokens=512,
                    timeout_s=min(20.0, timeout_s),
                    job_id=job_id,
                    step_key="cluster_naming",
                    allow_external=allow_external,
                )
                nres = gateway.complete_structured(nreq)
                named = nres.data.get("groups") if isinstance(nres.data, dict) else None
                if isinstance(named, list):
                    valid_names = {
                        str(g.get("cluster_id")): str(g.get("name")).strip()
                        for g in named if isinstance(g, dict) and g.get("cluster_id") and str(g.get("name") or "").strip()
                    }
                    for cid in cluster_names:
                        if valid_names.get(cid):
                            cluster_names[cid] = valid_names[cid]
            except Exception:
                pass
    for cid, members in cluster_map.items():
        for idx in members:
            candidates[idx]["cluster_name"] = cluster_names.get(cid)

    counts = counts_by_status(candidates)
    new_tokens = 0
    with engine.connection(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM ai_usage_ledger "
            "WHERE job_id = ? AND status = 'settled'",
            (job_id,),
        ).fetchone()
        new_tokens = int(row[0] or 0)

    status_str = "paused_budget" if budget_state["paused"] else "succeeded"
    result = {
        "status": status_str,
        "job_id": job_id,
        "text": text,
        "text_hash": sha256_hex(text),
        "candidates": candidates,
        "rejected_candidates": rejected_cands,
        "counts": counts,
        "failed_chunks": failed_chunks,
        "stats": {**stats, "chunks_total": len(chunks), "tokens": new_tokens},
        "clusters": [
            {"cluster_id": cid, "name": cluster_names.get(cid, ""), "candidate_ids": [candidates[i]["candidate_id"] for i in idxs]}
            for cid, idxs in cluster_map.items()
        ],
        "gap_fill": gap_fill_info,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
    if budget_state["details"]:
        result["budget_details"] = budget_state["details"]

    if job_id and not job_id.startswith("adhoc-"):
        _save_job_result_json(db_path, job_id, result)

    return result


def _has_running_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _run_coro_sync(coro):
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _default_stage_for(db_path: Path, module_id: int | None, data_module_id: Any) -> int | None:
    mid = data_module_id if type(data_module_id) is int else module_id
    with engine.connection(db_path, readonly=True) as conn:
        if mid is not None:
            row = conn.execute(
                "SELECT id FROM stages WHERE module_id = ? AND archived = 0 ORDER BY order_no, id LIMIT 1",
                (mid,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM stages WHERE archived = 0 ORDER BY module_id, order_no, id LIMIT 1"
            ).fetchone()
    return int(row[0]) if row else None


def _adjudicate_batch(
    raw_items: list,
    source_text: str,
    whitelist: dict,
    precheck_fn: Callable[[str, dict], dict] | None,
    abs_offset: int,
) -> list[dict]:
    out = []
    for idx, item in enumerate(raw_items):
        try:
            cand = adjudicate_item(
                item,
                source_text=source_text,
                whitelist=whitelist,
                candidate_id=f"cand_{uuid.uuid4().hex[:16]}",
                precheck_fn=precheck_fn,
            )
            if cand.get("evidence_start") is not None and abs_offset:
                cand["evidence_start"] += abs_offset
                cand["evidence_end"] += abs_offset
                for ev in cand.get("evidences") or []:
                    if ev.get("start") is not None:
                        ev["start"] += abs_offset
                        ev["end"] += abs_offset
            out.append(cand)
        except Exception as exc:
            out.append({
                "candidate_id": f"cand_{uuid.uuid4().hex[:16]}",
                "status": "needs_review",
                "default_selected": False,
                "kind": None,
                "title": f"候选解析异常 {type(exc).__name__}",
                "data": {},
                "evidence_quote": "",
                "evidences": [],
                "evidence_start": None,
                "evidence_end": None,
                "reasons": [{"code": "item_exception", "severity": "warning", "message": str(exc)[:120]}],
                "reason_codes": ["item_exception"],
                "normalized": False,
                "cluster_id": None,
            })
    return out


def _prepare_budget_row(db_path: Path, job_id: str) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO ai_job_budgets (job_id, max_tokens, max_cost_yuan, extra_tokens, extra_cost_yuan, updated_at) "
            "SELECT id, json_extract(payload_json, '$.max_tokens'), json_extract(payload_json, '$.max_cost_yuan'), 0, 0, ? "
            "FROM job_queue WHERE id = ?",
            (now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def _save_job_result_json(db_path: Path, job_id: str, result: dict) -> None:
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute(
            "UPDATE job_queue SET result_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(result, ensure_ascii=False), now, job_id),
        )
        conn.commit()
    finally:
        conn.close()


def prepare_candidate_for_apply(candidate: dict, overrides: dict | None = None, db_path: Path | None = None, default_module_id: int | None = None) -> tuple[str, dict]:
    data = {k: v for k, v in (candidate.get("data") or {}).items() if v is not None}
    if overrides:
        for k, v in overrides.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
    kind = data.get("kind")
    data.pop("evidence_quote", None)
    data.pop("cluster_id", None)
    data.pop("id", None)
    data.pop("target_ref", None)
    data.pop("ref_id", None)
    data.pop("related_id", None)
    data.pop("requirement_id", None)
    if kind == "risk":
        if data.get("description") and not data.get("desc"):
            data["desc"] = data["description"]
        if not data.get("desc"):
            data["desc"] = str(data.get("title") or candidate.get("evidence_quote") or "")
    if kind == "task":
        if not data.get("stage_id") and db_path is not None:
            data["stage_id"] = _default_stage_for(db_path, data.get("module_id") or default_module_id, data.get("module_id"))
        if not data.get("module_id") and data.get("stage_id") and db_path is not None:
            with engine.connection(db_path, readonly=True) as conn:
                r = conn.execute("SELECT module_id FROM stages WHERE id=?", (data["stage_id"],)).fetchone()
                if r and r[0] is not None:
                    data["module_id"] = int(r[0])
        if not data.get("detail"):
            data["detail"] = str(candidate.get("evidence_quote") or data.get("title") or "")[:500]
        if not data.get("owner") or not data.get("due_date"):
            data.setdefault("need_info", 1)
        if not data.get("due_date"):
            data.pop("due_date", None)
    return str(kind or ""), data
