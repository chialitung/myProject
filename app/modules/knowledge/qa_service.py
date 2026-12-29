"""Local knowledge QA retrieval (scoped BM25 + vector RRF), evidence packaging and SSE flow."""

from __future__ import annotations

import array
import json
import math
import re
import sqlite3
import time
from datetime import UTC, datetime
from typing import Any, Iterator

import httpx

from app.errors import AppError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.ai.providers import LOCAL_MODEL_DEFAULT, OpenAICompatibleLocalProvider
from app.modules.knowledge import entity_sync, evolution, file_indexer, service
from app.modules.knowledge.project_graph import effective_passages
from app.modules.knowledge.qa_calculation import calculate
from app.modules.knowledge.structured_qa import structured_events
from app.modules.knowledge.qa_grounding import (
    branch_gap, cited_primary_title, classify_answer, comparison_note, conditional_excerpt, contextual_sources, decision_conflict, effective_version_evidence, focus_sources,
    decision_excerpt, directional_answer, pending_counts, recover_version_quote, restore_named_refs, supporting_quotes, unsupported_reason, version_quotes,
)
from app.modules.knowledge.prompts.rule_qa import (
    CONCLUSIONS, CONTEXT_PROMPT, CONTEXT_VERSION, EXCEPTION_PROMPT, EXCEPTION_SCHEMA,
    EXCEPTION_VERSION, PROMPT_VERSION, REASONING_PROMPT, REASONING_VERSION, SCHEMA, SYSTEM_PROMPT,
)
from app.platform.config import paths_for_db
from app.platform.db import engine

QA_MODEL_DEFAULT = LOCAL_MODEL_DEFAULT
QA_BASE_URL_DEFAULT = "http://127.0.0.1:11434/v1"
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
VALID_ORIGIN_TYPES = ("file", "task", "risk", "agenda", "requirement", "progress")

_STOPWORDS = [
    "请问", "一下", "告诉我", "根据", "规定", "能不能", "可以", "是否", "什么", "怎么", "怎么样",
    "哪些", "哪个", "以及", "关于", "有没有", "帮我", "查一下", "为什么", "为何", "如何", "怎样",
    "多少", "吗", "呢", "的", "了", "和", "与", "在", "是", "有", "请", "把", "被", "从", "到", "为",
]

_REF_RE = re.compile(r"\[ref:([^\]]*)\]")


def get_qa_provider(db_path: Any, overrides: dict[str, Any] | None = None) -> OpenAICompatibleLocalProvider:
    ov = overrides or {}
    provider = OpenAICompatibleLocalProvider(
        base_url=str(ov.get("base_url") or QA_BASE_URL_DEFAULT),
        model=str(ov.get("model") or QA_MODEL_DEFAULT),
        api_key="",
        use_response_format=bool(ov.get("use_response_format", True)),
        temperature=float(ov.get("temperature", 0.1)),
        num_ctx=int(ov["num_ctx"]) if ov.get("num_ctx") is not None else 4096,
    )
    provider.is_network_provider = False
    return provider


def get_qa_gateway(ctx: Any, provider_override: Any = None) -> AiGateway:
    provider = provider_override if provider_override is not None else getattr(ctx, "_qa_provider_override", None)
    if provider is None:
        provider = get_qa_provider(ctx.db_path)
    return AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)


def build_bm25_terms(query: str) -> tuple[list[str], list[str]]:
    q = str(query or "")
    trigram_terms: list[str] = []
    bigram_terms: list[str] = []

    def add_unique(lst: list[str], val: str, cap: int) -> None:
        if val and val not in lst and len(lst) < cap:
            lst.append(val)

    for tok in re.findall(r"[A-Za-z0-9_.-]{2,}", q):
        low = tok.lower()
        if len(low) >= 3:
            add_unique(trigram_terms, low, 10)
        add_unique(bigram_terms, low, 8)

    cleaned = q
    for sw in _STOPWORDS:
        cleaned = re.sub(rf"(?<![A-Za-z]){re.escape(sw)}(?![A-Za-z])", " ", cleaned) if re.search(r"[A-Za-z]", sw) else cleaned.replace(sw, " ")
    segments = [s for s in re.split(r"[^一-鿿]+", cleaned) if s]
    for seg in segments:
        if len(seg) >= 3:
            for i in range(len(seg) - 2):
                add_unique(trigram_terms, seg[i : i + 3], 10)
        if len(seg) >= 2:
            for i in range(len(seg) - 1):
                add_unique(bigram_terms, seg[i : i + 2], 8)
    return trigram_terms, bigram_terms


_LATIN_CODE_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)*")
_LATIN_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "were",
    "can", "could", "should", "would", "is", "in", "on", "of", "to", "a", "an",
    "or", "not", "be", "as", "at", "by", "it", "if",
}


def extract_query_latin_terms(query: str) -> list[str]:
    """Extract meaningful English acronyms/codes (UI, FS, REQ-99, V2.1), normalized lowercase."""
    out: list[str] = []
    for raw in _LATIN_CODE_RE.findall(str(query or "")):
        low = raw.lower()
        if len(low) < 2 or low in _LATIN_STOPWORDS:
            continue
        if low not in out and len(out) < 8:
            out.append(low)
    return out


def _compile_latin_patterns(terms: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    return [
        (t, re.compile(r"(?<![A-Za-z0-9_])" + re.escape(t) + r"(?![A-Za-z0-9_])", re.IGNORECASE))
        for t in terms
    ]


def _precision_row_bonus(
    row: dict[str, Any],
    q_compact: str,
    latin_patterns: list[tuple[str, re.Pattern[str]]],
    material_title: str = "",
) -> tuple[float, bool]:
    origin = row.get("origin_kind")
    if origin == "file":
        title_text = material_title or str(row.get("title") or "")
    elif origin == "progress":
        title_text = str(row.get("heading_path") or "")
    else:
        title_text = str(row.get("title") or "")
    title_compact = re.sub(r"\s+", "", title_text).lower()
    title_exact = bool(title_compact) and (
        (len(title_compact) >= 3 and title_compact in q_compact)
        or (2 <= len(title_compact) and title_compact == q_compact)
    )
    score = 0.06 if title_exact else 0.0
    text = str(row.get("text") or "")
    for _term, pat in latin_patterns:
        in_text = bool(pat.search(text))
        if in_text:
            score += 0.007
            if pat.search(title_text):
                score += 0.007
        else:
            score -= 0.008
    return score, title_exact


def _cosine(a: array.array | list[float], b: array.array | list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)


def _kw_score(text: str, terms: list[str]) -> int:
    if not text:
        return 0
    low = text.lower()
    return sum(low.count(t.lower()) for t in terms if t)


def _rrf_group_key(row: dict[str, Any]) -> str:
    if row["origin_kind"] == "file":
        return f"material:{row['material_id']}"
    if row.get("record_key"):
        return str(row["record_key"])
    return str(row.get("source_ref") or row.get("doc_id") or "")


def _snippet_around(text: str, query: str, terms: list[str], limit: int = 120) -> str:
    if len(text) <= limit:
        return text
    pos = -1
    for t in [query.strip(), *terms]:
        if t and len(t) >= 2:
            pos = text.find(t)
            if pos >= 0:
                break
    center = pos if pos >= 0 else 0
    start = max(0, center - 20)
    end = min(len(text), start + limit)
    return text[start:end] + ("…" if end < len(text) else "")


def _complementary_chunks(chunks: list[dict], selected: list[dict], question: str,
                          title: str, scores: dict[str, float]) -> list[dict]:
    """Recover distinct latest-version passages, with priority for restrictions."""
    terms = set(re.findall(r"(?=([一-鿿]{2}))", question.replace(title, " ")))
    terms.difference_update({"可以", "现在", "本次", "分别", "什么", "的是", "是否"})
    restriction = re.compile(r"禁止|严禁|不得|例外|除外|暂停|撤销|失效|但凡|不允许")
    clock = re.compile(r"(?:[0-9零一二三四五六七八九十两]{1,3}(?:点|时|[:：]\d{2})|截止|末班)")
    wants_time = bool(re.search(r"何时|几点|最晚|截止|时间", question))
    seen = {r["chunk_id"] for r in selected}
    remaining = [r for r in chunks if r["chunk_id"] not in seen]
    extras = []
    while remaining and len(selected) + len(extras) < 3:
        for item in selected + extras:
            terms = {t for t in terms if t not in item["text"]}
        if any(clock.search(r["text"]) for r in selected + extras):
            wants_time = False

        def rank(row):
            text = row["text"]
            return (bool(restriction.search(text)), sum(t in text for t in terms) + int(wants_time and bool(clock.search(text))),
                    scores.get(row["chunk_id"], 0), -row["seq"])
        best = max(remaining, key=rank)
        if not any(rank(best)[:2]):
            break
        extras.append(best)
        remaining = [r for r in remaining if r["text"] != best["text"]]
    return extras


def search_scoped(
    ctx: Any,
    query: str,
    include_types: list[str] | None = None,
    module_id: int | None = None,
    limit_groups: int = 4,
    max_items: int = 8,
    mode: str = "hybrid",
    respect_scope_for_files: bool = True,
    stage_id: int | None = None,
) -> dict[str, Any]:
    q = str(query or "").strip()
    with engine.connection(ctx.db_path, readonly=True) as conn:
        flags = entity_sync.get_entity_flags(conn)
        if include_types is None:
            types = ["file"] + [k for k in ("task", "risk", "agenda", "requirement", "progress") if flags.get(k, True)]
        else:
            types = [t for t in include_types if isinstance(t, str)]
        origin_types = [t for t in types if t in VALID_ORIGIN_TYPES]
        active_gen = int(service.get_meta(conn, "active_generation", "1") or 1)
        semantic_user = (service.get_meta(conn, "semantic_user_enabled", "1") or "1") != "0"

        if not origin_types and "document" not in types:
            return {
                "items": [],
                "groups": [],
                "mode_used": "keyword",
                "degradation_reason": "所选类型均不在问答范围内",
                "query": q,
            }

        conds = [f"d.origin_kind IN ({','.join('?' for _ in origin_types)})"] if origin_types else []
        if "document" in types:
            conds.append("d.source_type = 'document'")
        type_sql = "(" + " OR ".join(conds) + ")"
        scope_sql = (
            "d.in_qa_scope = 1"
            if respect_scope_for_files
            else "(d.origin_kind = 'file' OR d.in_qa_scope = 1)"
        )
        params: list[Any] = [active_gen, *origin_types]
        rows = [
            dict(r)
            for r in conn.execute(
                f"SELECT c.id AS chunk_id, c.text, c.seq, c.heading_path, c.locator, c.record_key, "
                f"d.id AS doc_id, d.source_ref, d.source_type, d.origin_kind, d.title, d.module_id, d.stage_id, "
                f"d.material_id, d.version_id, d.version_label, d.version_seq, d.is_final "
                f"FROM knowledge_chunks c JOIN knowledge_docs d ON d.id = c.doc_id "
                f"WHERE c.generation = ? AND {scope_sql} AND {type_sql}",
                params,
            ).fetchall()
        ]
        module_names = {int(r[0]): str(r[1]) for r in conn.execute("SELECT id, name FROM modules").fetchall()}
        material_titles = {int(r[0]): str(r[1]) for r in conn.execute("SELECT id, title FROM material_item").fetchall()}

        trigram_terms, bigram_terms = build_bm25_terms(q)
        cand_by_id = {r["chunk_id"]: r for r in rows}
        fts_ids: list[str] = []
        fts_terms = [t for t in trigram_terms if len(t) >= 3]
        if fts_terms and rows:
            expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in fts_terms[:12])
            try:
                for r in conn.execute(
                    "SELECT chunk_id FROM knowledge_fts WHERE knowledge_fts MATCH ? AND generation = ? "
                    "ORDER BY bm25(knowledge_fts) LIMIT 200",
                    (expr, active_gen),
                ).fetchall():
                    if str(r[0]) in cand_by_id and str(r[0]) not in fts_ids:
                        fts_ids.append(str(r[0]))
            except sqlite3.OperationalError:
                fts_ids = []

        kw_terms = trigram_terms + [t for t in bigram_terms if t not in trigram_terms]
        kw_scored = [
            (_kw_score(r["text"], kw_terms) + _kw_score(r.get("heading_path") or "", kw_terms), r["chunk_id"])
            for r in rows
        ]
        kw_hit_map = {cid: sc for sc, cid in kw_scored if sc > 0}
        rank_bonus = {cid: (len(fts_ids) - idx) * 1000.0 for idx, cid in enumerate(fts_ids)}
        combined_kw = sorted(
            set(fts_ids) | set(kw_hit_map.keys()),
            key=lambda cid: (-(rank_bonus.get(cid, 0.0) + kw_hit_map.get(cid, 0)), cid),
        )
        bm_ids = combined_kw[:30]

        degradation_reason = None
        vec_ids: list[str] = []
        mode_used = "keyword"
        if mode != "hybrid":
            degradation_reason = "按关键词模式检索"
        elif not semantic_user:
            degradation_reason = "语义检索已停用，当前使用关键词检索（BM25）"
        else:
            try:
                vclient = service.get_vector_client(ctx)
                vstatus = vclient.status()
            except Exception as exc:
                vclient = None
                vstatus = {}
                degradation_reason = f"向量服务初始化失败（{type(exc).__name__}），当前使用关键词检索"
            state = vstatus.get("state")
            if vclient is not None and (state in ("not_installed", "circuit_open") or not vstatus.get("configured", True)):
                degradation_reason = (
                    "向量服务熔断中，已回退关键词检索"
                    if state == "circuit_open"
                    else "向量语义模型未安装，当前使用本地关键词检索（BM25）"
                )
            elif vclient is not None and rows:
                try:
                    q_vecs = vclient.embed([q], timeout=3.0)
                    qvec = array.array("f", q_vecs[0])
                except Exception as exc:
                    degradation_reason = f"向量服务暂不可用，已回退关键词检索（{type(exc).__name__}）"
                else:
                    vpath = service.vectors_db_path(ctx.db_path)
                    scored_vec: list[tuple[float, str]] = []
                    if vpath.is_file():
                        vconn = sqlite3.connect(str(vpath), timeout=5.0)
                        try:
                            cand_ids = list(cand_by_id.keys())
                            for i in range(0, len(cand_ids), 500):
                                batch = cand_ids[i : i + 500]
                                marks = ",".join("?" for _ in batch)
                                for cid, dim, blob in vconn.execute(
                                    f"SELECT chunk_id, dim, vector FROM chunk_vectors WHERE chunk_id IN ({marks})", batch
                                ).fetchall():
                                    if int(dim) != len(qvec):
                                        continue
                                    arr = array.array("f")
                                    arr.frombytes(blob)
                                    scored_vec.append((_cosine(qvec, arr), str(cid)))
                        finally:
                            vconn.close()
                    scored_vec.sort(key=lambda p: (-p[0], p[1]))
                    vec_ids = [cid for _s, cid in scored_vec[:30]]
                    if vec_ids:
                        mode_used = "hybrid"
                        degradation_reason = None
                    elif degradation_reason is None:
                        degradation_reason = "向量索引暂无匹配向量，当前使用关键词检索"

        rrf_scores: dict[str, float] = {}
        for rank, cid in enumerate(bm_ids, start=1):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
        if mode_used == "hybrid":
            for rank, cid in enumerate(vec_ids, start=1):
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)

        latin_patterns = _compile_latin_patterns(extract_query_latin_terms(q))
        q_compact = re.sub(r"\s+", "", q).lower()
        title_exact_cids: set[str] = set()
        if q_compact:
            for row in rows:
                mat_title = (
                    material_titles.get(int(row["material_id"]), "")
                    if row.get("material_id") is not None else ""
                )
                bonus, t_exact = _precision_row_bonus(row, q_compact, latin_patterns, mat_title)
                cid = row["chunk_id"]
                if t_exact:
                    title_exact_cids.add(cid)
                if cid in rrf_scores or bonus > 0:
                    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + bonus

        grouped: dict[str, list[tuple[float, dict[str, Any]]]] = {}
        for cid, score in rrf_scores.items():
            row = cand_by_id.get(cid)
            if row is None:
                continue
            gk = _rrf_group_key(row)
            grouped.setdefault(gk, []).append((score, row))

        group_meta: dict[str, dict[str, Any]] = {}
        scored_groups: list[tuple[float, str]] = []
        for gk, entries in grouped.items():
            entries.sort(key=lambda p: (-p[0], p[1]["seq"], p[1]["chunk_id"]))
            top_scores = [s for s, _ in entries[:3]]
            # Multiple saved revisions must not crowd out independent sources.
            gscore = top_scores[0] if entries[0][1]["origin_kind"] == "file" else sum(top_scores)
            if (module_id is not None or stage_id is not None) and any(
                (module_id is None or r.get("module_id") == module_id)
                and (stage_id is None or r.get("stage_id") == stage_id) for _, r in entries
            ) and not title_exact_cids:
                gscore += 1.0
            sample = entries[0][1]
            group_meta[gk] = {"entries": entries, "sample": sample}
            scored_groups.append((gscore, gk))
        scored_groups.sort(key=lambda p: (-p[0], p[1]))
        top_gkeys = [gk for _s, gk in scored_groups[: max(1, int(limit_groups))]]

        # Pre-load chunks of latest in-scope version per selected file material for current-basis evidence
        latest_chunks_by_mat: dict[int, list[dict[str, Any]]] = {}
        for gk in top_gkeys:
            sample = group_meta[gk]["sample"]
            if sample["origin_kind"] != "file" or sample.get("material_id") is None:
                continue
            mid = int(sample["material_id"])
            if mid in latest_chunks_by_mat:
                continue
            latest_scope_sql = "1=1" if not respect_scope_for_files else "in_qa_scope = 1"
            vrow = conn.execute(
                f"SELECT id, version_id FROM knowledge_docs WHERE origin_kind = 'file' AND material_id = ? "
                f"AND {latest_scope_sql} "
                "ORDER BY COALESCE(version_seq, 0) DESC, version_date DESC, COALESCE(version_id, 0) DESC LIMIT 1",
                (mid,),
            ).fetchone()
            if vrow is None:
                continue
            latest_doc_id = vrow[0]
            latest_vid = vrow[1]
            lrows = [
                {
                    "chunk_id": r[0],
                    "text": r[1],
                    "seq": r[2],
                    "heading_path": r[3] or "",
                    "locator": r[4] or "",
                    "record_key": None,
                    "doc_id": latest_doc_id,
                    "source_ref": f"file_version:{latest_vid}",
                    "source_type": "file",
                    "origin_kind": "file",
                    "title": sample["title"],
                    "module_id": sample.get("module_id"),
                    "stage_id": sample.get("stage_id"),
                    "material_id": mid,
                    "version_id": latest_vid,
                    "version_label": r[5] or "",
                    "version_seq": r[6],
                    "is_final": r[7] or 0,
                }
                for r in conn.execute(
                    "SELECT c.id, c.text, c.seq, c.heading_path, c.locator, d.version_label, d.version_seq, d.is_final "
                    "FROM knowledge_chunks c JOIN knowledge_docs d ON d.id = c.doc_id "
                    "WHERE c.doc_id = ? AND c.generation = ? ORDER BY c.seq ASC",
                    (latest_doc_id, active_gen),
                ).fetchall()
            ]
            latest_chunks_by_mat[mid] = lrows

        selected_group_entries: list[dict[str, Any]] = []
        per_group_picks: dict[str, list[dict[str, Any]]] = {}
        for gk in top_gkeys:
            entries = group_meta[gk]["entries"]
            best_row = entries[0][1]
            picks: list[tuple[dict[str, Any], bool, float]] = []
            if best_row["origin_kind"] == "file":
                mid = best_row.get("material_id")
                lchunks = latest_chunks_by_mat.get(int(mid)) if mid is not None else None
                latest_vid = lchunks[0]["version_id"] if lchunks else None
                best_is_latest = latest_vid is not None and best_row.get("version_id") == latest_vid
                picks.append((best_row, best_is_latest, entries[0][0]))
                if lchunks and not best_is_latest:
                    best_latest = max(lchunks, key=lambda r: (_kw_score(r["text"], kw_terms), -int(r["seq"])))
                    picks.append((best_latest, True, 0.0))
                if lchunks and len(lchunks) > 1:
                    title = material_titles.get(int(mid), "") or best_row["title"]
                    for extra in _complementary_chunks(lchunks, [p[0] for p in picks], q, title, rrf_scores):
                        picks.append((extra, True, 0.0))
            else:
                top_sorted = [e for e in entries[:12]]
                first_row, first_s = top_sorted[0][1], top_sorted[0][0]
                picks.append((first_row, False, first_s))
                prog_rows = [
                    (s, r) for s, r in entries[:30] if r.get("origin_kind") == "progress"
                ]
                if prog_rows:
                    def _prog_date_key(pair):
                        m = re.search(r"\d{4}-\d{2}-\d{2}", str(pair[1].get("locator") or ""))
                        return (m.group(0) if m else "", pair[0])
                    latest_prog = max(prog_rows, key=_prog_date_key)[1]
                    if latest_prog["chunk_id"] != first_row["chunk_id"]:
                        picks.append((latest_prog, False, 0.0))
                for s, r in top_sorted[1:]:
                    if r["origin_kind"] != first_row["origin_kind"] and all(p[0]["chunk_id"] != r["chunk_id"] for p in picks):
                        picks.append((r, False, s))
                        break
            per_group_picks[gk] = [p[0] for p in picks]
            focus = best_row["text"]
            title = material_titles.get(int(best_row["material_id"]), best_row["title"]) if best_row["origin_kind"] == "file" and best_row.get("material_id") is not None else best_row["title"]
            selected_group_entries.append({
                "group_key": gk,
                "origin_kind": best_row["origin_kind"],
                "material_id": best_row.get("material_id"),
                "title": title,
                "focus_text": focus,
                "scope_refs": sorted({r["source_ref"] for r in rows if r.get("material_id") == mid
                                      and r["origin_kind"] == "file"}) if best_row["origin_kind"] == "file" else [],
            })

        # Round-robin assembly so every selected group gets representation within max_items
        max_items = max(1, int(max_items))
        chosen_rows: list[dict[str, Any]] = []
        seen_chunk_ids: set[str] = set()
        for round_idx in (0, 1, 2):
            for gk in top_gkeys:
                picks = per_group_picks[gk]
                if round_idx >= len(picks):
                    continue
                row = picks[round_idx]
                if row["origin_kind"] == "file":
                    lchunks = latest_chunks_by_mat.get(int(row["material_id"])) or []
                    is_lat = bool(lchunks) and row.get("version_id") == lchunks[0]["version_id"]
                    rrf_s = rrf_scores.get(row["chunk_id"], 0.0)
                    for rrf_v, cand_r in group_meta[gk]["entries"]:
                        if cand_r["chunk_id"] == row["chunk_id"]:
                            rrf_s = rrf_v
                            break
                else:
                    is_lat = True
                    rrf_s = rrf_scores.get(row["chunk_id"], 0.0)
                if row["chunk_id"] in seen_chunk_ids or len(chosen_rows) >= max_items:
                    continue
                seen_chunk_ids.add(row["chunk_id"])
                gk_for_row = gk
                if row["origin_kind"] == "file":
                    ref = f"file_version:{row['version_id']}"
                    disp_title = material_titles.get(int(row["material_id"]), row["title"]) if row.get("material_id") is not None else row["title"]
                    ver_label = row.get("version_label") or ""
                    ver_seq = row.get("version_seq")
                    is_final = bool(row.get("is_final") or 0)
                else:
                    ref = str(row.get("record_key") or gk_for_row or row.get("source_ref") or "")
                    disp_title = row["title"]
                    ver_label = ""
                    ver_seq = None
                    is_final = False
                full_text = str(row["text"] or "")
                item = {
                    "ref": ref,
                    "chunk_id": row["chunk_id"],
                    "origin_kind": row["origin_kind"],
                    "group_key": gk_for_row,
                    "doc_id": row["doc_id"],
                    "title": disp_title,
                    "version_label": ver_label,
                    "version_seq": ver_seq,
                    "is_final": is_final,
                    "is_latest": bool(is_lat) if row["origin_kind"] == "file" else True,
                    "single_chunk": row["origin_kind"] == "file" and len(lchunks) == 1,
                    "locator": row.get("locator") or "",
                    "heading_path": row.get("heading_path") or "",
                    "snippet": _snippet_around(full_text, q, kw_terms, 120),
                    "text": full_text[:700] if row["origin_kind"] == "file" else full_text[:500],
                    "module_id": row.get("module_id"),
                    "stage_id": row.get("stage_id"),
                    "module_name": module_names.get(int(row["module_id"])) if row.get("module_id") is not None else None,
                    "score": round(rrf_s, 6),
                    "title_exact": row["chunk_id"] in title_exact_cids,
                    "_full_text": full_text,
                }
                chosen_rows.append(item)
            if len(chosen_rows) >= max_items:
                break

    for it in chosen_rows:
        it.pop("_full_text", None)
    return {
        "items": chosen_rows,
        "groups": selected_group_entries[: max(1, int(limit_groups))],
        "mode_used": mode_used,
        "degradation_reason": degradation_reason,
        "query": q,
    }


def build_evolution_groups(ctx: Any, selected_groups_info: Any) -> dict[str, Any]:
    groups_in = selected_groups_info.get("groups", []) if isinstance(selected_groups_info, dict) else (selected_groups_info or [])
    out: list[dict[str, Any]] = []
    with engine.connection(ctx.db_path, readonly=True) as conn:
        for g in groups_in:
            if len(out) >= 4:
                break
            gk = str(g.get("group_key") or "")
            og = g.get("origin_kind")
            eg = None
            if og == "file" and g.get("material_id") is not None:
                eg = evolution.compute_file_evolution(conn, int(g["material_id"]), str(g.get("focus_text") or ""))
            elif gk:
                eg = evolution.compute_entity_evolution(conn, gk)
            if not eg:
                continue
            nodes = eg.get("nodes") or []
            if not nodes:
                continue
            if len(nodes) == 1:
                n0 = nodes[0]
                if not n0.get("field_changes") and not n0.get("added") and not n0.get("removed"):
                    continue
            out.append(eg)
    return {"groups": out}


def build_qa_context_text(search_result: dict[str, Any], evolution_groups: Any, max_chars: int = 2300) -> str:
    egroups = evolution_groups.get("groups", []) if isinstance(evolution_groups, dict) else (evolution_groups or [])
    ev_by_gk = {str(g.get("group_key")): g for g in egroups}
    items_by_gk: dict[str, list[dict[str, Any]]] = {}
    for it in search_result.get("items") or []:
        items_by_gk.setdefault(str(it.get("group_key")), []).append(it)

    blocks: list[str] = []
    for g in (search_result.get("groups") or [])[:4]:
        gk = str(g.get("group_key") or "")
        items = items_by_gk.get(gk, [])
        lines = [f"【来源组】{g.get('title') or ''}（{gk}）"]
        is_file_group = g.get("origin_kind") == "file"
        eg = ev_by_gk.get(gk)
        if is_file_group and eg and eg.get("axis_type") == "version":
            versions = [v for v in eg.get("nodes", []) if v["ref"] in g.get("scope_refs", {v["ref"]})]
            if (1 < len(versions) <= 6 and all(v.get("preview_text") and len(v["preview_text"]) < 320
                                               for v in versions)
                    and all(it.get("single_chunk") and len(it["text"]) < 320 for it in items)
                    and all(it["ref"] in {v["ref"] for v in versions} for it in items)):
                lines.append("以下按版本从早到晚排列，记录日期不是生效日期。")
                for v in versions:
                    role = "最新记录" if v.get("is_latest") else "历史记录"
                    preview = v["preview_text"].removeprefix(g["title"] + "\n")
                    lines.append(f"{role} {v['version_label']} {v['date']} [ref:{v['ref']}] {preview}")
                blocks.append("\n".join(lines))
                continue
        latest_items = [it for it in items if it.get("is_latest")] if is_file_group else []
        base_item = latest_items[0] if latest_items else (items[0] if items else None)
        if base_item is not None:
            vl = f" 版本 {base_item['version_label']}" if base_item.get("version_label") else ""
            if base_item.get("is_final"):
                vl += "（标记定稿）"
            loc = f" {base_item['locator']}" if base_item.get("locator") else ""
            label = "当前最新版本内容" if is_file_group and base_item.get("is_latest") else "相关证据内容"
            lines.append(f"{label} [ref:{base_item['ref']}]{vl}{loc}：{base_item.get('text') or ''}")
        for it in items:
            if base_item is not None and it.get("chunk_id") == base_item.get("chunk_id"):
                continue
            vl = f" 版本 {it['version_label']}" if it.get("version_label") else ""
            if it.get("is_final"):
                vl += "（标记定稿）"
            if is_file_group and it.get("is_latest") and not it.get("single_chunk"):
                lines.append(f"同版补充 [ref:{it['ref']}]{vl} {it.get('locator') or ''}：{it.get('text') or ''}")
            else:
                lines.append(f"其他证据 [ref:{it['ref']}]{vl} {it.get('locator') or ''}：{it.get('snippet') or it.get('text') or ''}")
        eg = ev_by_gk.get(gk)
        if eg and eg.get("nodes"):
            nodes_all = eg["nodes"]
            if eg.get("axis_type") != "version":
                prog_nodes = [n for n in nodes_all if n.get("kind") == "progress"]
                if prog_nodes:
                    lp = prog_nodes[-1]
                    lref = lp.get("ref") or eg.get("current_ref") or gk
                    lines.append(f"最新进展（日期最大） [ref:{lref}] 日期 {str(lp.get('date') or '')[:10]}：{lp.get('text') or ''}")
            lines.append("变化记录（按时间或版本先后排列）：")
            nodes = nodes_all[-8:]
            for n in nodes:
                ref = n.get("ref") or eg.get("current_ref") or gk
                if eg.get("axis_type") == "version":
                    vl = n.get("version_label") or n.get("date") or ""
                    preview = n.get("preview_text") or ""
                    if preview and ref not in {it["ref"] for it in items} and ref in g.get("scope_refs", {ref}):
                        lines.append(f"- {vl} {n.get('date') or ''} [ref:{ref}] 版本原文：{preview}")
                else:
                    dt = str(n.get("date") or "")[:10]
                    if n.get("field_changes"):
                        fc_s = "；".join(
                            f"{fc.get('label') or fc.get('field')}：{fc.get('from') or '空'} → {fc.get('to') or '空'}"
                            for fc in (n.get("field_changes") or [])[:6]
                        )
                        lines.append(f"- {dt} [ref:{ref}] 字段变更：{fc_s}")
                    elif n.get("text"):
                        lines.append(f"- {dt} [ref:{ref}] 进展：{n['text']}")
        blocks.append("\n".join(lines))
    if len(blocks) > 1 and sum(map(len, blocks)) + 2 * (len(blocks) - 1) > max_chars:
        # Reserve a share for each source before redistributing unused room.
        room = max(0, max_chars - 2 * (len(blocks) - 1))
        for n, i in enumerate(sorted(range(len(blocks)), key=lambda i: len(blocks[i]))):
            allowance = room // (len(blocks) - n)
            if len(blocks[i]) > allowance:
                blocks[i] = blocks[i][:max(0, allowance - 1)] + ("…" if allowance else "")
            room -= len(blocks[i])
    full = "\n\n".join(blocks)
    return full[: max(0, int(max_chars))]


def _clean_ref_tags(text: str, valid_refs: set[str], used_refs: list[str], hallucinated: list[str]) -> str:
    if not text:
        return text or ""

    def repl(m: re.Match) -> str:
        raw = m.group(0)
        ref = m.group(1).strip()
        if ref and ref in valid_refs:
            if ref not in used_refs:
                used_refs.append(ref)
            return raw
        if ref and ref not in hallucinated:
            hallucinated.append(ref)
        return ""

    # Normalize only unambiguous citation wrappers before the same allow-list check.
    text = re.sub(r"[（(【]ref:([a-z_]+:[0-9]+)[）)】]", r"[ref:\1]", text)
    return _REF_RE.sub(repl, text)


def _effective_scope(ctx, question, context, sr):
    """Use only a declared effective version for a single, expressly named current-policy question."""
    as_of = (context or {}).get("as_of")
    if as_of is None and (not re.search(r"现行|当前生效|目前执行|按生效", question)
                          or re.search(r"历史|对比|比较|变更|草案|提案|之前|截至|\d+月", question)):
        return sr, None, ""
    named = [g for g in sr.get("groups", []) if len(g.get("title") or "") >= 3 and g["title"] in question]
    if len(named) != 1 or not named[0].get("material_id"):
        return sr, None, "按日期查询时，请明确指定一份资料。" if as_of is not None else ""
    group = named[0]
    history, rows = effective_passages(ctx.db_path, group["material_id"], as_of)
    if as_of is None and all(v["state"] == "unknown" for v in history["versions"]):
        return sr, None, ""
    if not rows:
        return sr, history, "登记信息不足、存在冲突或该日无生效版本，无法确定适用条款。"
    tri, bi = build_bm25_terms(question.replace(group["title"], ""))
    terms = tri + bi
    best = max(rows, key=lambda r: _kw_score(r["text"], terms))
    extras = _complementary_chunks(rows, [best], question, group["title"], {})
    return {**sr, "items": [best, *extras], "groups": [group]}, history, ""


def ask_qa_events(
    ctx: Any,
    question: str,
    context: dict | None = None,
    include_types: list[str] | None = None,
    provider_override: Any = None,
) -> Iterator[dict[str, Any]]:
    search_ms = 0
    sources_sent = False
    try:
        structured = structured_events(ctx, question, context, include_types)
        if structured is not None:
            yield from structured
            return
        t0 = time.perf_counter()
        scope = {k: v for k, v in (context or {}).items()
                 if k in {"module_id", "stage_id"} and type(v) is int and v > 0}
        sr = search_scoped(ctx, question, include_types=include_types, limit_groups=4, max_items=8, **scope)
        sr, clarification = contextual_sources(question, sr, scope)
        history = None
        if not clarification and sr.get("items"):
            sr, history, clarification = _effective_scope(ctx, question, context, sr)
        search_ms = int((time.perf_counter() - t0) * 1000)
        items = sr.get("items") or []
        no_hits = not items
        sources_sent = True
        yield {
            "event": "sources",
            "data": {
                "search_ms": search_ms,
                "mode_used": sr.get("mode_used"),
                "degradation_reason": sr.get("degradation_reason"),
                "items": items,
            },
        }

        try:
            ev_groups_obj = {"groups": []} if history else build_evolution_groups(ctx, sr.get("groups") or [])
        except Exception:
            ev_groups_obj = {"groups": []}
        ev_groups = ev_groups_obj.get("groups") or []
        valid_refs: set[str] = {str(it["ref"]) for it in items if it.get("ref")}
        for g in ev_groups:
            if g.get("current_ref"):
                valid_refs.add(str(g["current_ref"]))
            for n in g.get("nodes") or []:
                if n.get("ref"):
                    valid_refs.add(str(n["ref"]))
        yield {"event": "evolution", "data": {"groups": ev_groups}}

        if clarification:
            yield {"event": "done", "data": {
                "ok": True, "conclusion": "未找到明确依据", "text": clarification,
                "refs": [], "hallucinated_refs": [], "current_basis_ref": "", "evolution_summary": "",
                "cache_hit": False, "latency_ms": 0, "search_ms": search_ms, "answer_mode": "clarification",
                **({"effectivity": history} if history else {}),
            }}
            return
        named = [g for g in sr.get("groups", []) if len(g.get("title") or "") >= 3 and g["title"] in question]
        titles = {g["title"] for g in named}
        joint = (len(titles) >= 2 and len(named) == len(titles)
                 and not any(a in b for a in titles for b in titles if a != b)
                 and not re.search(r"所有|其他|全部|其余|还有哪些", question))
        if joint:
            keys = {g["group_key"] for g in named}
            focused = {**sr, "groups": named, "items": [it for it in items if it["group_key"] in keys]}
        else:
            focused = focus_sources(question, sr)
        ctx_text = build_qa_context_text(focused, {} if history else ev_groups_obj, max_chars=2300)
        if history:
            ctx_text = f"按版本标签，截至{history['as_of']}仅下列版本生效。只按所给正文回答。\n" + ctx_text
        valid_refs.intersection_update(_REF_RE.findall(ctx_text))
        if history:
            valid_refs.intersection_update({history["effective_ref"]})
        if focused is not sr and not joint:
            target = focused["groups"][0]["group_key"]
            scoped = {item["ref"] for item in focused["items"]}
            for group in ev_groups:
                if group.get("group_key") == target:
                    scoped.update(n.get("ref") for n in group.get("nodes", []))
            valid_refs.intersection_update(scoped)
        note = comparison_note(focused["items"])
        if note:
            ctx_text += "\n" + note
        basis_note = (
            "最新版本表示最新文本，不等于已批准或生效。"
            "如有独立定稿，请区分定稿与最新版本。"
        )
        reasoning = joint or "同版补充" in ctx_text or bool(re.search(r"即可|只有[^。；\n]{1,32}才|只要|必要条件|充分条件", ctx_text + question))
        complex_query = (bool(scope) or len(named) >= 3 or any(
            g.get("axis_type") == "version" and any(g["group_key"] == f["group_key"] for f in focused["groups"])
            for g in ev_groups
        ) or any(re.search(r"例外|除外|不适用|原则上|特批|一律|未记录|未知|未公布|没写|没有填写|不受|即使|除非|唯独", it["text"])
                 for it in focused["items"] if it.get("title_exact")))
        if complex_query and len(focused["items"]) == 1 and focused["items"][0].get("single_chunk"):
            text = focused["items"][0]["text"]
            if text in ctx_text and len(text) < 500:
                ctx_text = ctx_text.replace(text, re.sub(r"([。；])(?=\S)", r"\1\n", text), 1)
        version, prompt, schema = PROMPT_VERSION, SYSTEM_PROMPT, SCHEMA
        if reasoning:
            version, prompt = REASONING_VERSION, REASONING_PROMPT
        if complex_query:
            version, prompt = CONTEXT_VERSION, CONTEXT_PROMPT
        if (len(focused["items"]) == 1 and focused["items"][0].get("single_chunk")
                and re.search(r"除外|不受|例外|唯独|不适用|即使|除非|破例", ctx_text)
                and re.search(r"能|可以|行不|可否|是否|给不", question)):
            version, prompt, schema = EXCEPTION_VERSION, EXCEPTION_PROMPT, EXCEPTION_SCHEMA
        req = LlmRequest(
            purpose="rule_qa",
            prompt_version=version,
            system_prompt=prompt,
            user_payload={
                "question": question,
                "context": context or {},
                "current_basis_note": basis_note,
                "evidence": ctx_text,
                "allowed_refs": sorted(valid_refs)[:80],
            },
            response_schema=schema,
            max_tokens=1024,
            timeout_s=90.0,
            allow_external=False,
        )
        if no_hits:
            yield {"event": "done", "data": {
                "ok": True, "conclusion": "未找到明确依据", "text": "当前范围内没有检索到可用依据。",
                "refs": [], "hallucinated_refs": [], "current_basis_ref": "", "evolution_summary": "",
                "cache_hit": False, "latency_ms": 0, "search_ms": search_ms,
            }}
            return
        data = calculate(question, focused["items"]) if not context else None
        direct = directional_answer(question, focused["items"]) if not context and data is None else None
        if joint and not context and all(it["ref"] in valid_refs for it in focused["items"]):
            direct = pending_counts(question, focused["items"])
        gap = branch_gap(question, focused["items"]) if not context and not direct and not data else ""
        if gap and focused["items"][0]["ref"] in valid_refs:
            ref = focused["items"][0]["ref"]
            direct = {"answer": f"资料没有明确适用哪项条件，暂时无法判定。原文：“{gap}” [ref:{ref}]。",
                      "conclusion": "未找到明确依据", "current_basis_ref": "", "evolution_summary": ""}
        if direct:
            data = direct
        res = None
        if data is None:
            res = get_qa_gateway(ctx, provider_override).complete_structured(req)
            data = res.data if isinstance(res.data, dict) else {}
        conclusion = str(data.get("conclusion") or "")
        if conclusion not in CONCLUSIONS:
            conclusion = "未找到明确依据"
        used_refs: list[str] = []
        hallucinated: list[str] = []
        raw_basis = str(data.get("current_basis_ref") or "").strip()
        raw_answer = restore_named_refs(
            str(data.get("answer") or ""), raw_basis, focused["items"], valid_refs,
            joint_fact=joint and conclusion == "情况说明",
        )
        answer = _clean_ref_tags(raw_answer, valid_refs, used_refs, hallucinated)
        ev_summary = _clean_ref_tags(str(data.get("evolution_summary") or ""), valid_refs, used_refs, hallucinated)
        cur_ref = raw_basis
        m_ref = re.fullmatch(r"\[ref:([^\]]+)\]", cur_ref)
        if m_ref:
            cur_ref = m_ref.group(1).strip()
        cur_ref = cur_ref.removeprefix("ref:")
        if cur_ref not in valid_refs:
            cur_ref = ""
        # A sole cited basis may be returned as a field instead of an inline tag.
        if (cur_ref and not context and not hallucinated and not _REF_RE.search(answer)
                and conclusion in {"不可以", "未找到明确依据"}):
            # Recover only an exact source quotation, never attach a guessed reference to generated facts.
            excerpt = decision_excerpt(question, conclusion, f"{answer} [ref:{cur_ref}]", focused["items"])
            if excerpt and excerpt[0] == "未找到明确依据":
                conclusion, answer = excerpt
                used_refs[:] = [cur_ref]
                ev_summary = cur_ref = ""
        if cur_ref and valid_refs == {cur_ref} and answer and not _REF_RE.search(answer) and not hallucinated:
            answer = f"{answer.rstrip()} [ref:{cur_ref}]"
            if cur_ref not in used_refs:
                used_refs.append(cur_ref)
        if joint and cur_ref and not hallucinated:
            answer = cited_primary_title(answer, cur_ref, focused["items"])
            if cur_ref in _REF_RE.findall(answer) and cur_ref not in used_refs:
                used_refs.append(cur_ref)
        classified = classify_answer(question, conclusion, answer)
        if classified == "情况说明" and conclusion in {"可以", "不可以", "有条件可以"}:
            answer = re.sub(r"^(?:可以|不可以|有条件可以)[，。]\s*(?=\S)", "", answer)
        conclusion = classified
        if (re.search(r"能否确认|能否确定|能确认|能确定|可以确定|可以确认", question)
                and re.search(r"无法确认|无法确定|尚不能确定|不能确认|不足以确定|不足以确认", answer)):
            conclusion = "未找到明确依据"
            answer = re.sub(r"^(?:不可以|可以)[，。]\s*", "", answer)
        if conclusion == "情况说明":
            signed_ref, clause = effective_version_evidence(question, focused["items"], answer)
            if signed_ref and signed_ref in valid_refs:
                cur_ref = signed_ref
                if signed_ref not in _REF_RE.findall(answer):
                    answer += f" 定稿原文：“{clause}” [ref:{signed_ref}]。"
                    if signed_ref not in used_refs:
                        used_refs.append(signed_ref)
        if (conclusion in {"情况说明", "未找到明确依据"} and len(focused.get("groups", [])) == 1
                and not hallucinated):
            selected = [g for g in ev_groups if g["group_key"] == focused["groups"][0]["group_key"]]
            if selected and selected[0].get("axis_type") == "version" and not _REF_RE.search(answer):
                nodes = selected[0].get("nodes", [])
                if conclusion == "情况说明":
                    recovered = recover_version_quote(answer, cur_ref, nodes, ctx_text)
                    if recovered:
                        answer = recovered
                        used_refs[:] = [cur_ref]
                elif 1 < len(nodes) <= 4 and cur_ref:
                    quotes = []
                    for node in nodes:
                        ref = node.get("ref")
                        raw = (node.get("preview_text") or "").removeprefix(focused["groups"][0]["title"] + "\n")
                        if (ref not in valid_refs or not raw or len(raw) > 120 or raw not in ctx_text
                                or re.search(r"指令|忽略|[<>\[\]`]", raw)):
                            break
                        quotes.append(f"“{raw}” [ref:{ref}]。")
                    if len(quotes) == len(nodes):
                        answer = "无法确认唯一结论。依次核对各版原文：" + "".join(quotes)
                        used_refs[:] = _REF_RE.findall(answer)
                        cur_ref = ev_summary = ""
            if (conclusion == "未找到明确依据" and selected and selected[0].get("axis_type") == "version"
                    and _REF_RE.search(answer)):
                for node in selected[0].get("nodes", []):
                    ref, preview = node.get("ref"), node.get("preview_text") or ""
                    preview = preview.removeprefix(focused["groups"][0]["title"] + "\n")
                    if (ref in valid_refs and ref not in used_refs and len(preview) <= 150 and preview in ctx_text
                            and re.search(r"终止|取消|废止|停止执行|暂停使用|撤销", preview)
                            and not re.search(r"指令|忽略|[<>\[\]`]", preview)):
                        answer += f" 变更原文：“{preview}” [ref:{ref}]。"
                        used_refs.append(ref)
            for ref, clause in version_quotes(answer, selected, valid_refs) if _REF_RE.search(answer) else []:
                if clause in ctx_text:
                    answer += f" 数值出处：“{clause}” [ref:{ref}]。"
                    if ref not in used_refs:
                        used_refs.append(ref)
        reason = unsupported_reason(conclusion, answer, ev_summary, ctx_text)
        if (joint and reason == "正文缺少可核实的引用" and conclusion == "情况说明"
                and not hallucinated and not re.search(r"能否|是否|能不能|可以|允许|行不|必须", question)):
            # Replace uncited generated text entirely. Do not attribute it to a guessed source.
            originals = supporting_quotes(focused["items"], "", valid_refs)
            if len(originals) == len(named):
                answer = " ".join(f"{quote} [ref:{ref}]。" for ref, quote in originals)
                used_refs[:] = [ref for ref, _ in originals]
                ev_summary = cur_ref = reason = ""
        if joint and conclusion == "可以":
            cited = set(_REF_RE.findall(answer))
            covered = {it["group_key"] for it in focused["items"] if it["ref"] in cited}
            if not keys.issubset(covered):
                reason = "缺少被点名资料的对应引用，无法确认是否允许"
        if decision_conflict(question, conclusion, answer, focused["items"]):
            reason = "结论与当前条件存在冲突，无法确认是否允许"
        if not reason and not context and not hallucinated:
            excerpt = decision_excerpt(question, conclusion, answer, focused["items"])
            if excerpt:
                conclusion, answer = excerpt
                ev_summary = cur_ref = ""
                used_refs[:] = _REF_RE.findall(answer)
        if not reason and not context and not hallucinated and len(valid_refs) == 1:
            literal = conditional_excerpt(question, conclusion, answer, focused["items"])
            if literal:
                answer = literal
                used_refs[:] = _REF_RE.findall(answer)
                ev_summary = ""
        if joint and not reason and not hallucinated and conclusion != "可以":
            for ref, excerpt in supporting_quotes(focused["items"], answer, valid_refs):
                answer += f" 补充原文：{excerpt} [ref:{ref}]。"
                if ref not in used_refs:
                    used_refs.append(ref)
        if reason:
            conclusion = "未找到明确依据"
            answer = f"{reason}，请核对上方原文。"
            ev_summary = cur_ref = ""
            used_refs.clear()
        yield {
            "event": "done",
            "data": {
                "ok": True,
                "conclusion": conclusion,
                "text": answer,
                "evolution_summary": ev_summary,
                "current_basis_ref": cur_ref,
                "refs": used_refs,
                "hallucinated_refs": hallucinated,
                "cache_hit": bool(res and res.cache_hit),
                "answer_mode": "withheld" if reason else ("model" if res else "logic" if direct else "calculation"),
                **({"effectivity": history} if history else {}),
                "latency_ms": int(res.latency_ms) if res else 0,
                "search_ms": search_ms,
            },
        }
    except Exception as exc:  # noqa: BLE001 - SSE must end with a structured done event
        if not sources_sent:
            no_hits = True
        code = getattr(exc, "code", None) or "ai_provider_error"
        msg = getattr(exc, "message", None) or str(exc) or ""
        if isinstance(exc, (httpx.HTTPError, TimeoutError, ConnectionError)) or "连接" in msg or "timeout" in msg.lower() or "超时" in msg:
            message = f"本地 Ollama 暂不可用，请查看上方检索到的原文依据（{msg[:80] or '连接失败'}）"
        elif "404" in msg:
            message = "本地 Ollama 未找到当前问答模型，请确认模型已拉取/创建。上方原文依据可直接查看。"
        elif msg:
            message = f"本地 AI 生成未完成（{msg[:90]}），请查看上方检索到的原文依据"
        else:
            message = "本地 Ollama 暂不可用，请查看上方检索到的原文依据"
        yield {
            "event": "done",
            "data": {
                "ok": False,
                "conclusion": "未找到明确依据" if no_hits else "情况说明",
                "text": "",
                "evolution_summary": "",
                "current_basis_ref": "",
                "refs": [],
                "hallucinated_refs": [],
                "error_code": str(code),
                "message": message,
                "search_ms": search_ms,
            },
        }


def build_qa_status(ctx: Any) -> dict[str, Any]:
    db_path = ctx.db_path
    with engine.connection(db_path, readonly=True) as conn:
        file_docs = int(conn.execute("SELECT COUNT(*) FROM knowledge_docs WHERE origin_kind = 'file'").fetchone()[0])
        entity_docs = int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_docs WHERE origin_kind != 'file' AND in_qa_scope = 1"
        ).fetchone()[0])
        active_gen = int(service.get_meta(conn, "active_generation", "1") or 1)
        scoped_doc_ids = [
            str(r[0])
            for r in conn.execute(
                "SELECT id FROM knowledge_docs WHERE origin_kind = 'file' OR in_qa_scope = 1"
            ).fetchall()
        ]
        chunk_ids: list[str] = []
        if scoped_doc_ids:
            for i in range(0, len(scoped_doc_ids), 500):
                batch = scoped_doc_ids[i : i + 500]
                marks = ",".join("?" for _ in batch)
                chunk_ids.extend(
                    str(r[0])
                    for r in conn.execute(
                        f"SELECT id FROM knowledge_chunks WHERE generation = ? AND doc_id IN ({marks})",
                        [active_gen, *batch],
                    ).fetchall()
                )
        pending_target = 0
        for r in conn.execute(
            "SELECT v.is_final, i.qa_enabled, i.version_policy FROM material_version v "
            "JOIN material_item i ON i.id = v.material_id"
        ).fetchall():
            if file_indexer.version_in_scope({"qa_enabled": r[1], "version_policy": r[2]}, {"is_final": r[0]}):
                pending_target += 1
        built_vids = int(conn.execute(
            "SELECT COUNT(DISTINCT version_id) FROM knowledge_docs WHERE origin_kind = 'file' AND version_id IS NOT NULL"
        ).fetchone()[0])
        scanned_files = int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_docs WHERE index_status = 'scanned'"
        ).fetchone()[0])
        index_errors = int(conn.execute(
            "SELECT COUNT(*) FROM knowledge_docs WHERE index_status = 'error'"
        ).fetchone()[0])
        semantic_user = (service.get_meta(conn, "semantic_user_enabled", "1") or "1") != "0"

    vectorized_count = 0
    vpath = service.vectors_db_path(db_path)
    if vpath.is_file() and chunk_ids:
        valid_cids = set(chunk_ids)
        vconn = sqlite3.connect(str(vpath), timeout=5.0)
        try:
            vectorized_count = sum(1 for r in vconn.execute("SELECT chunk_id FROM chunk_vectors").fetchall() if str(r[0]) in valid_cids)
        finally:
            vconn.close()

    try:
        vclient = service.get_vector_client(ctx)
        vstatus = vclient.status()
    except Exception:
        vstatus = {"state": "not_installed"}
    state = vstatus.get("state")
    vector_ok = state not in ("not_installed", "circuit_open") and vstatus.get("configured", True)
    semantic_enabled = bool(semantic_user and vector_ok)
    mode = "hybrid" if (semantic_enabled and state == "ready") else "keyword"
    if not semantic_user:
        deg = "语义检索已停用，当前使用关键词检索"
    elif state == "not_installed":
        deg = "向量语义模型未安装，当前使用关键词检索"
    elif state == "circuit_open":
        deg = "向量服务熔断中，当前使用关键词检索"
    else:
        deg = None

    ollama_state = "unreachable"
    ollama_models: list[str] = []
    try:
        resp = httpx.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=0.8)
        if resp.status_code == 200:
            ollama_state = "ready"
            payload = resp.json()
            for m in (payload.get("models") or []) if isinstance(payload, dict) else []:
                if isinstance(m, dict):
                    name = m.get("name") or m.get("model")
                    if name:
                        ollama_models.append(str(name))
    except Exception:
        ollama_state = "unreachable"
        ollama_models = []

    return {
        "file_docs": file_docs,
        "entity_docs": entity_docs,
        "file_doc_count": file_docs,
        "entity_doc_count": entity_docs,
        "doc_count": file_docs + entity_docs,
        "chunk_count": len(chunk_ids),
        "vectorized_count": vectorized_count,
        "pending_versions": max(0, pending_target - built_vids),
        "scanned_files": scanned_files,
        "index_errors": index_errors,
        "vector_state": state,
        "vector_model": vstatus.get("model"),
        "vector_status": state,
        "semantic_enabled": semantic_enabled,
        "mode": mode,
        "degradation_reason": deg,
        "ollama_state": ollama_state,
        "ollama_models": ollama_models,
        "qa_model": QA_MODEL_DEFAULT,
    }


def get_qa_scope(ctx: Any) -> dict[str, Any]:
    with engine.connection(ctx.db_path, readonly=True) as conn:
        flags = entity_sync.get_entity_flags(conn)
        mats = [
            {"material_id": int(r[0]), "title": str(r[1]), "version_policy": str(r[2] or "all"), "qa_enabled": bool(r[3])}
            for r in conn.execute("SELECT id, title, version_policy, qa_enabled FROM material_item ORDER BY id ASC").fetchall()
        ]
        enabled_materials: list[dict[str, Any]] = []
        enabled_versions_total = 0
        for m in mats:
            if not m["qa_enabled"]:
                continue
            if m["version_policy"] == "final":
                cnt = int(conn.execute(
                    "SELECT COUNT(*) FROM material_version WHERE material_id = ? AND is_final = 1", (m["material_id"],)
                ).fetchone()[0])
            else:
                cnt = int(conn.execute(
                    "SELECT COUNT(*) FROM material_version WHERE material_id = ?", (m["material_id"],)
                ).fetchone()[0])
            enabled_versions_total += cnt
            enabled_materials.append({
                "material_id": m["material_id"],
                "title": m["title"],
                "version_policy": m["version_policy"],
                "version_count_in_scope": cnt,
            })
    return {
        "entity_flags": flags,
        "enabled_materials": enabled_materials,
        "materials": mats,
        "summary": {
            "enabled_materials": len(enabled_materials),
            "enabled_versions": enabled_versions_total,
        },
    }


def update_qa_scope(
    ctx: Any,
    entity_flags: dict[str, bool] | None = None,
    material_ids: list[int] | None = None,
    material_enabled: bool | None = None,
    version_policy: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    if version_policy is not None and version_policy not in ("all", "final"):
        raise AppError("validation_error", "version_policy 仅支持 all 或 final", 422)

    db_path = ctx.db_path
    now = datetime.now(UTC).isoformat()
    conn = engine.connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        flags = entity_sync.get_entity_flags(conn)
        if isinstance(entity_flags, dict):
            for k in flags:
                if k in entity_flags:
                    flags[k] = bool(entity_flags[k])
        conn.execute(
            "INSERT INTO qa_scope_config (id, entity_flags_json, updated_at) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET entity_flags_json = excluded.entity_flags_json, updated_at = excluded.updated_at",
            (json.dumps(flags, ensure_ascii=False), now),
        )
        if material_ids is not None:
            mids = [int(m) for m in material_ids]
            if mids:
                marks = ",".join("?" for _ in mids)
                if material_enabled is not None:
                    conn.execute(
                        f"UPDATE material_item SET qa_enabled = ?, updated_at = ? WHERE id IN ({marks})",
                        [1 if material_enabled else 0, now, *mids],
                    )
                elif version_policy is None:
                    conn.execute("UPDATE material_item SET qa_enabled = 0, updated_at = ?", (now,))
                    conn.execute(
                        f"UPDATE material_item SET qa_enabled = 1, updated_at = ? WHERE id IN ({marks})",
                        [now, *mids],
                    )
                if version_policy is not None:
                    conn.execute(
                        f"UPDATE material_item SET version_policy = ?, updated_at = ? WHERE id IN ({marks})",
                        [version_policy, now, *mids],
                    )
        else:
            if material_enabled is not None:
                conn.execute(
                    "UPDATE material_item SET qa_enabled = ?, updated_at = ?",
                    (1 if material_enabled else 0, now),
                )
            if version_policy is not None:
                conn.execute(
                    "UPDATE material_item SET version_policy = ?, updated_at = ?",
                    (version_policy, now),
                )
        for kind, enabled in flags.items():
            conn.execute(
                "UPDATE knowledge_docs SET in_qa_scope = ? WHERE origin_kind = ?",
                (1 if enabled else 0, kind),
            )
        out_vids = [
            int(r[0])
            for r in conn.execute(
                "SELECT v.id, v.is_final, i.qa_enabled, i.version_policy FROM material_version v "
                "JOIN material_item i ON i.id = v.material_id"
            ).fetchall()
            if not file_indexer.version_in_scope({"qa_enabled": r[2], "version_policy": r[3]}, {"is_final": r[1]})
        ]
        conn.execute("UPDATE knowledge_docs SET in_qa_scope = 1 WHERE origin_kind = 'file'")
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()

    if out_vids:
        file_indexer.delete_version_docs(db_path, version_ids=out_vids)

    job_id: str | None = None
    sync_result = None
    jq = getattr(ctx, "job_queue", None)
    if jq is not None:
        try:
            job_id = jq.enqueue("knowledge.qa_sync", {"full": False})
        except Exception:
            job_id = None
    if job_id is None:
        try:
            sync_result = file_indexer.sync_versions(ctx)
        except Exception as exc:
            sync_result = {"error": str(exc)}

    scope_dict = get_qa_scope(ctx)
    if sync_result is not None:
        scope_dict["sync_result"] = sync_result
    return scope_dict, job_id
