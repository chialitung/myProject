"""M3 local candidate retrieval for material review (deep review)."""

from __future__ import annotations

from app import ai_sources
from app import knowledge_index as ki
from app import knowledge_retrieval as kr
from app.domain.checks import BoardError, digest

DEEP = {
    "top_fragments": 10,
    "rrf_k": 20,
    "candidates": 20,
    "review": 5,
    "relation_depth": 2,
    "relation_nodes": 50,
    "counter_top": 5,
    "deep_depth": 3,
    "deep_nodes": 80,
    "deep_fragments": 40,
}
RETRIEVAL_VERSION = "m3-d1-v1"


def _redact(value, names):
    if isinstance(value, str):
        return ai_sources.redact(value, names)
    if isinstance(value, dict):
        return {key: _redact(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, names) for item in value]
    return value


def _summary(status):
    return {
        "environment": status.get("environment", ""),
        "library_id": status.get("library_id", ""),
        "state": status.get("state", ""),
        "enabled": bool(status.get("enabled")),
        "generation": status.get("generation"),
        "objects": int(status.get("objects") or 0),
        "fragments": int(status.get("fragments") or 0),
        "relations": int(status.get("relations") or 0),
        "summaries": int(status.get("summaries") or 0),
        "pending": int(status.get("pending") or 0),
        "failed": int(status.get("failed") or 0),
        "failure_scope": status.get("failure_scope") or [],
        "reason": status.get("reason", ""),
        "capability": status.get("capability") or {},
    }


def index_status(store, *, build_missing=True):
    """Return a compact index status, building/refreshing the local index if needed."""
    try:
        status = ki.status(store)
        if status["state"] == "missing" and build_missing:
            try:
                ki.build_index(store)
            except BoardError:
                pass
            status = ki.status(store)
        elif status["state"] == "partial" and status.get("enabled"):
            try:
                ki.ensure_fresh(store)
            except Exception:  # noqa: BLE001 - retrieval reports the gap instead of failing analysis
                pass
            status = ki.status(store)
        return status
    except Exception as exc:  # noqa: BLE001
        return {
            "environment": "",
            "library_id": "",
            "state": "unavailable",
            "enabled": False,
            "objects": 0,
            "fragments": 0,
            "relations": 0,
            "summaries": 0,
            "pending": 0,
            "failed": 0,
            "failure_scope": [],
            "reason": "索引不可用：" + (str(exc) or "未知错误"),
            "capability": {},
        }


def _object_meta(conn, generation, keys):
    result = {}
    keys = sorted(set(keys))
    for start in range(0, len(keys), 400):
        chunk = keys[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"""SELECT object_key,kind,title,status,module_id,stage_id,historical,
                       writable,archived,date
                FROM objects WHERE generation=? AND object_key IN ({marks})""",
            (generation, *chunk),
        ):
            result[row["object_key"]] = dict(row)
    return result


def _enrich(key, meta, rows, names, pack_targets):
    row = rows.get(key) or {}
    info = meta.get(key) or {}
    title = row.get("title") or row.get("name") or info.get("title") or key
    module_id = row.get("moduleId") or info.get("module_id")
    module_row = rows.get(f"module:{module_id}") or {}
    module = module_row.get("name") or module_row.get("title") or (
        f"模块 {module_id}" if module_id else ""
    )
    status = row.get("status") or info.get("status") or ""
    kind = info.get("kind") or key.split(":", 1)[0]
    if kind == "agenda" and row.get("type"):
        kind = row.get("type")
    target = pack_targets.get(key) or {}
    return {
        "object_key": key,
        "title": ai_sources.redact(title, names),
        "kind": kind,
        "status": status,
        "module": ai_sources.redact(module, names) if module else "",
        "module_id": module_id,
        "historical": bool(info.get("historical") or str(key).startswith("history:")),
        "writable": bool(info.get("writable", True)),
        "archived": bool(info.get("archived", False)),
        "date": info.get("date") or row.get("date") or "",
        "summary": target.get("summary", ""),
        "fragments": target.get("fragments", []),
        "counter_fragments": target.get("counter_fragments", []),
        "version": row.get("version", ""),
    }


def _retrieve_one(store, conn, generation, fts_available, fact, *, rows, names, params, encoder=None):
    fid = fact["fact_id"]
    quote = fact.get("quote") or fact.get("meaning") or ""
    meaning = fact.get("meaning") or ""
    texts = [("quote", quote)]
    if meaning and meaning != quote:
        texts.append(("meaning", meaning))
    routes = {}
    seeds = []
    rule_meta = {}
    vector_error = ""
    vector_used = False
    for label, text in texts:
        if not text:
            continue
        rule = kr.rule_search_safe(
            conn, generation, text, mode="A1",
            top_fragments=params["top_fragments"], fts_available=fts_available,
        )
        mapping = kr._fragment_objects(conn, generation, rule["fragments"])
        items = [
            {"object_key": mapping[key], "fragment_key": key}
            for key in rule["fragments"] if key in mapping
        ]
        if items:
            routes[f"text_{label}"] = items
        for key in rule["exact_objects"] + rule["title_objects"] + list(mapping.values()):
            if key not in seeds:
                seeds.append(key)
        rule_meta[label] = {
            "missing_ids": rule["missing_ids"],
            "channels": {
                name: len(rule["channels"].get(name, []))
                for name in ("exact_id", "title", "fts", "short", "alias")
            },
        }
        if encoder is not None and not vector_error:
            from app import knowledge_vector as kv

            try:
                result = kv.search_vectors(
                    store, encoder, text, limit=params["top_fragments"], prefix=True
                )
                hits = [
                    {"object_key": hit["object_key"], "fragment_key": hit["fragment_key"]}
                    for hit in result.get("hits", [])
                ]
                if hits:
                    routes[f"vector_{label}"] = hits
                    vector_used = True
                    for item in hits:
                        key = item["object_key"]
                        if key not in seeds:
                            seeds.append(key)
            except Exception as exc:  # noqa: BLE001 - semantic failure degrades to rules
                vector_error = getattr(exc, "message", "") or str(exc) or "语义检索失败"
    resolution = kr.explicit_id_resolution(conn, generation, " ".join(t for _, t in texts))
    exact_objects = []
    for item in resolution.get("present", []):
        key = item.get("object_key")
        if key and key not in exact_objects:
            exact_objects.append(key)
    if exact_objects:
        routes["exact_id"] = [{"object_key": key} for key in exact_objects]
    for key in exact_objects:
        if key not in seeds:
            seeds.append(key)
    expanded = kr.expand_relations(
        conn, generation, seeds[:80], max_depth=params["relation_depth"],
        max_nodes=params["relation_nodes"], include_history=True,
    )
    if expanded:
        routes["relation"] = [{"object_key": item["object_key"]} for item in expanded]
    counters = []
    for _, text in texts:
        for item in kr.counter_evidence(conn, generation, text, top_k=params["counter_top"]):
            if item["fragment_key"] not in {x["fragment_key"] for x in counters}:
                counters.append(item)
    if counters:
        routes["counter"] = [
            {"object_key": item["object_key"], "fragment_key": item["fragment_key"]}
            for item in counters
        ]
    forced = list(exact_objects)
    for item in counters:
        if item["object_key"] not in forced:
            forced.append(item["object_key"])
    fused = kr.rrf_fuse(
        routes,
        rrf_k=params["rrf_k"],
        route_fragment_limit=params["top_fragments"],
        candidates=params["candidates"],
        review=params["review"],
        forced_objects=forced,
        route_offsets={
            "relation": max(0, params["review"] - 2),
            "counter": max(10, params["candidates"]),
        },
    )
    deep_info = kr.deep_check(
        store,
        {"fact_id": fid, "query": quote, "meaning": meaning},
        base_review=fused["review"],
        encoder=None if vector_error else encoder,
        prefix=True,
        max_depth=params["deep_depth"],
        top_fragments=params["deep_fragments"],
        max_nodes=params["deep_nodes"],
    )
    for key in deep_info.get("added", []):
        if key not in fused["review"]:
            fused["review"].append(key)
    for key in fused["review"]:
        if key not in fused["candidates"]:
            fused["candidates"].append(key)
    return {
        "fact_id": fid,
        "query": quote,
        "meaning": meaning,
        "routes": routes,
        "route_counts": {name: len(items) for name, items in routes.items()},
        "candidates": fused["candidates"],
        "review": fused["review"],
        "forced": fused["forced"],
        "scores": fused["scores"],
        "best_ranks": fused["best_ranks"],
        "conflicts": resolution.get("conflicts", []),
        "missing_ids": resolution.get("missing_ids", []),
        "rule_meta": rule_meta,
        "relation_paths": [
            {"object_key": item["object_key"], "distance": item["distance"], "path": item["path"]}
            for item in expanded
        ],
        "counters": [
            {"object_key": item["object_key"], "fragment_key": item["fragment_key"]}
            for item in counters
        ],
        "deep": deep_info,
        "vector_used": vector_used,
        "vector_error": vector_error,
    }


def _semantic_encoder(store):
    try:
        from app import knowledge_models as km

        return km.load_retrieval_encoder(store), ""
    except Exception as exc:  # noqa: BLE001 - semantic retrieval is optional
        return None, str(exc) or "本地语义检索组件不可用"


def retrieve(store, facts, *, mode="deep", rows=None, names=None, encoder=None, semantic_error=None):
    """Run local candidate retrieval for all facts. Never calls an external model."""
    if mode != "deep":
        raise BoardError("review_mode", "不支持的核查方式", 422)
    params = DEEP
    rows = rows or {}
    names = names or {}
    facts = list(facts)
    status = index_status(store)
    semantic_reason = semantic_error or ""
    if encoder is None and semantic_error is None:
        encoder, semantic_reason = _semantic_encoder(store)
    base = {
        "mode": mode,
        "version": RETRIEVAL_VERSION,
        "index": _summary(status),
        "available": False,
        "reason": "",
        "semantic": {
            "used": False,
            "model": getattr(encoder, "key", ""),
            "reason": semantic_reason,
        },
        "facts": {},
        "review_map": {},
        "evidence_pack": None,
        "token_estimate": 0,
        "candidate_objects": 0,
        "review_objects": 0,
    }
    if status.get("state") != "complete" or not status.get("enabled"):
        reason = status.get("reason") or {
            "disabled": "知识索引已停用",
            "missing": "尚未建立索引",
            "building": "索引正在构建",
            "paused": "索引构建已暂停",
            "partial": "索引存在待更新或失败范围",
        }.get(status.get("state"), "知识索引不可用")
        base["reason"] = reason
        base["facts"] = {
            fact["fact_id"]: {
                "fact_id": fact["fact_id"], "status": "failed", "error": reason,
                "candidates": [], "review": [],
            }
            for fact in facts
        }
        return base
    conn = None
    try:
        conn, generation, fts_available, _st = kr._open(store)
        per_fact = {}
        review_map = {}
        query_routes = {}
        counter_map = {}
        all_candidates = set()
        all_review = set()
        vector_used = False
        vector_errors = []
        vector_broken = False
        for fact in facts:
            fid = fact["fact_id"]
            try:
                item = _retrieve_one(
                    store, conn, generation, fts_available, fact,
                    rows=rows, names=names, params=params,
                    encoder=encoder if not vector_broken else None,
                )
                item["status"] = "ready"
                item["error"] = ""
                per_fact[fid] = item
                review_map[fid] = list(item["review"])
                query_routes[fid] = [
                    {"object_key": entry["object_key"], "fragment_key": entry["fragment_key"]}
                    for entries in item["routes"].values()
                    for entry in entries if entry.get("fragment_key")
                ]
                counter_map[fid] = list(item.get("counters", []))
                all_candidates.update(item["candidates"])
                all_review.update(item["review"])
                vector_used = vector_used or bool(item.get("vector_used"))
                if item.get("vector_error"):
                    vector_errors.append(item["vector_error"])
                    vector_broken = True
            except Exception as exc:  # noqa: BLE001 - isolate one fact
                reason = str(exc) if isinstance(exc, BoardError) else "本地检索失败"
                per_fact[fid] = {
                    "fact_id": fid, "query": fact.get("quote", ""), "meaning": fact.get("meaning", ""),
                    "status": "failed", "error": reason, "candidates": [], "review": [],
                    "routes": {}, "forced": [], "conflicts": [], "missing_ids": [],
                }
                review_map[fid] = []
                query_routes[fid] = []
                counter_map[fid] = []
        pack_facts = [
            {
                "fact_id": fact["fact_id"],
                "query": fact.get("quote", ""),
                "meaning": fact.get("meaning", ""),
            }
            for fact in facts
        ]
        try:
            pack = kr.build_evidence_pack(
                store, pack_facts, review_map,
                query_routes=query_routes, counter_map=counter_map,
            )
            kr.verify_evidence_pack(store, pack)
        except BoardError as exc:
            base["reason"] = str(exc)
            for item in per_fact.values():
                item["status"] = "failed"
                item["error"] = base["reason"]
            base["facts"] = per_fact
            return base
        meta = _object_meta(conn, generation, all_candidates | all_review)
        pack_targets = {}
        for entry in pack.get("facts", []):
            for target in entry.get("targets", []):
                pack_targets[target["object_key"]] = target
        for fid, item in per_fact.items():
            enriched = {}
            keys = set(item.get("candidates", [])) | set(item.get("review", []))
            for key in sorted(keys):
                info = _enrich(key, meta, rows, names, pack_targets)
                info["score"] = item.get("scores", {}).get(key, 0.0)
                info["best_ranks"] = item.get("best_ranks", {}).get(key, {})
                info["in_review"] = key in item.get("review", [])
                info["forced"] = key in item.get("forced", [])
                enriched[key] = info
            item["candidate_info"] = enriched
            item["review_info"] = [enriched[key] for key in item.get("review", []) if key in enriched]
            item["candidate_keys"] = list(item.get("candidates", []))
            item["review_keys"] = list(item.get("review", []))
            item["generation"] = generation
        semantic_reason = semantic_reason or (vector_errors[0] if vector_errors else "")
        base.update(
            {
                "available": True,
                "generation": generation,
                "fts_available": bool(fts_available),
                "facts": per_fact,
                "review_map": review_map,
                "evidence_pack": pack,
                "semantic": {
                    "used": vector_used,
                    "model": getattr(encoder, "key", ""),
                    "reason": semantic_reason,
                },
                "token_estimate": int(pack.get("token_estimate", 0)),
                "candidate_objects": len(all_candidates),
                "review_objects": len(all_review),
            }
        )
        return base
    except BoardError as exc:
        base["reason"] = str(exc)
        base["facts"] = {
            fact["fact_id"]: {
                "fact_id": fact["fact_id"], "status": "failed", "error": str(exc),
                "candidates": [], "review": [],
            }
            for fact in facts
        }
        return base
    finally:
        if conn is not None:
            conn.close()


def expand_fact(store, fact, base_review, *, rows=None, names=None, encoder=None):
    """Deepen retrieval for one fact only; returns added/review/paths and estimates."""
    rows = rows or {}
    names = names or {}
    status = index_status(store)
    if status.get("state") != "complete" or not status.get("enabled"):
        raise BoardError("knowledge_unavailable", status.get("reason") or "知识索引不可用", 503)
    semantic_reason = ""
    if encoder is None:
        encoder, semantic_reason = _semantic_encoder(store)
    fact_id = fact.get("fact_id", "F1")
    result = kr.deep_check(
        store,
        {"fact_id": fact_id, "query": fact.get("quote", ""), "meaning": fact.get("meaning", "")},
        base_review=list(base_review or []),
        encoder=encoder,
        prefix=True,
        max_depth=DEEP["deep_depth"],
        top_fragments=DEEP["deep_fragments"],
        max_nodes=DEEP["deep_nodes"],
    )
    conn, generation, _fts, _st = kr._open(store)
    try:
        keys = set(result.get("review", [])) | set(result.get("added", []))
        meta = _object_meta(conn, generation, keys)
        try:
            pack = kr.build_evidence_pack(
                store,
                [{
                    "fact_id": fact_id,
                    "query": fact.get("quote", ""),
                    "meaning": fact.get("meaning", ""),
                }],
                {fact_id: list(result.get("review", []))},
                query_routes={fact_id: list(result.get("fragments") or [])},
            )
            kr.verify_evidence_pack(store, pack)
            pack_targets = {}
            for entry in pack.get("facts", []):
                for target in entry.get("targets", []):
                    pack_targets[target["object_key"]] = target
        except BoardError:
            raise
        except Exception as exc:  # noqa: BLE001 - surface a local pack failure for retry
            raise BoardError("deep_evidence", "深查证据生成失败，请重试") from exc
        result["evidence_pack"] = pack
        result["token_estimate"] = int(pack.get("token_estimate", result.get("token_estimate", 0)))
        result["candidate_info"] = {
            key: _enrich(key, meta, rows, names, pack_targets) for key in sorted(keys)
        }
        result["generation"] = generation
        result["semantic"] = {
            "used": any(
                item.get("fragment_key") in {ev["fragment_key"] for ev in pack.get("shared_evidence", [])}
                for item in result.get("fragments", [])
            ),
            "model": getattr(encoder, "key", ""),
            "reason": semantic_reason,
        }
    finally:
        conn.close()
    result["mode"] = "deep"
    result["version"] = digest(
        [
            RETRIEVAL_VERSION,
            result.get("fact_id"),
            result.get("review", []),
            (pack or {}).get("version", ""),
            getattr(encoder, "key", ""),
        ]
    )
    return result
