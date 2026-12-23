"""Hybrid retrieval, relation expansion, fusion, evidence packs and deep checks (M2)."""

from __future__ import annotations

import json
import math
import re
import sqlite3

from app import ai_sources
from app import knowledge_index as ki
from app.domain.checks import BoardError, digest, dump
from app.stakeholders import directory as stakeholder_directory


def _open(store):
    conn, st = ki._open_search(store)
    generation = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()[0]
    fts_available = bool(conn.execute("SELECT fts_available FROM manifest WHERE id=1").fetchone()[0])
    return conn, generation, fts_available, st


def _fts_ranked(conn, generation, token):
    literal = '"' + token.replace('"', '""') + '"'
    try:
        rows = conn.execute(
            """SELECT fragment_key, bm25(fragment_fts) AS score
               FROM fragment_fts WHERE fragment_fts MATCH ? AND generation=?
               ORDER BY score, fragment_key""",
            (literal, generation),
        ).fetchall()
        return {row["fragment_key"]: -float(row["score"]) for row in rows}
    except sqlite3.Error:
        return _short_ranked(conn, generation, token)


def _short_ranked(conn, generation, token):
    if not token:
        return {}
    rows = conn.execute(
        """SELECT fragment_key,
                  (length(norm_text)-length(replace(norm_text, ?, '')))/? AS hits
           FROM fragments WHERE generation=? AND instr(norm_text, ?) > 0
           ORDER BY hits DESC, fragment_key""",
        (token, max(1, len(token)), generation, token),
    ).fetchall()
    return {row["fragment_key"]: float(row["hits"]) for row in rows}


def _fragment_objects(conn, generation, fragment_keys):
    if not fragment_keys:
        return {}
    result = {}
    keys = sorted(set(fragment_keys))
    for start in range(0, len(keys), 400):
        chunk = keys[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT fragment_key,object_key FROM fragments WHERE generation=? AND fragment_key IN ({marks})",
            (generation, *chunk),
        ):
            result[row["fragment_key"]] = row["object_key"]
    return result


STOP_CHARS = set("的了是在和与及或等吗呢吧啊么什怎哪哪些这那有为对把被让给就也都还又很更最可以能会要将已着过个条项中上下内外前后时年月日号我你他她它们")


def _segments(norm):
    return [seg for seg in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", norm) if seg]


def _ngrams(norm, n):
    grams = set()
    for segment in _segments(norm):
        if re.fullmatch(r"[a-z0-9]+", segment):
            if len(segment) >= n:
                grams.add(segment)
            continue
        if len(segment) < n:
            continue
        for index in range(len(segment) - n + 1):
            gram = segment[index : index + n]
            if all(ch in STOP_CHARS for ch in gram):
                continue
            grams.add(gram)
    return sorted(grams)


def _fts_query_ranked(conn, generation, norm, *, limit=20, candidate_limit=400):
    grams = _ngrams(norm, 3)
    if not grams:
        return {}
    grams = grams[:96]
    query = " OR ".join('"' + gram.replace('"', '""') + '"' for gram in grams)
    try:
        rows = conn.execute(
            """SELECT fragment_key, text FROM fragment_fts
               WHERE fragment_fts MATCH ? AND generation=? LIMIT ?""",
            (query, generation, candidate_limit),
        ).fetchall()
    except sqlite3.Error:
        return {}
    scored = []
    total = max(1, len(grams))
    for row in rows:
        text = row["text"]
        matched = sum(1 for gram in grams if gram in text)
        if matched <= 0:
            continue
        coverage = matched / total
        scored.append((-matched, -coverage, row["fragment_key"]))
    scored.sort()
    return {key: float(-matched) + float(-coverage) for matched, coverage, key in scored[:limit]}


def rule_search(conn, generation, query, *, mode="A1", top_fragments=20, fts_available=True):
    """Deterministic rule retrieval: A0 exact IDs + FTS; A1 adds short words and aliases."""
    raw = ki.clean_query(query)
    norm = ki.normalize_text(raw)
    tokens = ki._query_tokens(norm)
    channel_objects = {"exact_id": set(), "title": set()}
    channel_fragments = {"fts": set(), "short": set(), "alias": set()}
    fts_scores = {}
    short_scores = {}
    alias_scores = {}

    id_terms = ki._id_candidates(norm)
    placeholders = ",".join("?" for _ in id_terms) or "?"
    term_rows = conn.execute(
        f"""SELECT term,kind,object_key FROM terms
            WHERE generation=? AND term IN ({placeholders}) ORDER BY term,object_key""",
        (generation, *sorted(id_terms)),
    ).fetchall()
    found_id_terms = set()
    for row in term_rows:
        if row["kind"] == "id":
            found_id_terms.add(row["term"])
            channel_objects["exact_id"].add(row["object_key"])
        elif row["kind"] == "title" and row["term"] == norm and mode != "A0":
            channel_objects["title"].add(row["object_key"])

    long_tokens = [token for token in tokens if len(token) >= 3]
    short_tokens = [token for token in tokens if len(token) < 3]
    if fts_available:
        scored = _fts_query_ranked(
            conn, generation, norm, limit=max(20, top_fragments), candidate_limit=400
        )
        fts_scores.update(scored)
        channel_fragments["fts"] |= set(scored)
        if mode != "A0" and short_tokens:
            short_set = None
            for token in short_tokens:
                partial = _short_ranked(conn, generation, token)
                keys = set(partial)
                short_set = keys if short_set is None else short_set & keys
                for key in keys:
                    short_scores[key] = short_scores.get(key, 0.0) + partial[key]
            if short_set:
                channel_fragments["short"] |= short_set
    else:
        all_set = None
        for token in tokens:
            partial = _short_ranked(conn, generation, token)
            keys = set(partial)
            all_set = keys if all_set is None else all_set & keys
            for key in keys:
                short_scores[key] = short_scores.get(key, 0.0) + partial[key]
        if all_set:
            channel_fragments["short"] |= all_set

    if mode != "A0":
        pairs = [
            (row["alias"], row["target"], row["source"])
            for row in conn.execute(
                "SELECT alias,target,source FROM aliases WHERE generation=? ORDER BY alias,target,source",
                (generation,),
            )
        ]
        for variant, via in ki._alias_variants(norm, pairs):
            if not via:
                continue
            alias_hits = {}
            if fts_available:
                alias_hits.update(
                    _fts_query_ranked(
                        conn, generation, variant, limit=max(20, top_fragments), candidate_limit=300
                    )
                )
                for token in ki._query_tokens(variant):
                    if len(token) < 3:
                        for key, score in _short_ranked(conn, generation, token).items():
                            alias_hits[key] = alias_hits.get(key, 0.0) + score
            else:
                for token in ki._query_tokens(variant):
                    for key, score in _short_ranked(conn, generation, token).items():
                        alias_hits[key] = alias_hits.get(key, 0.0) + score
            for key, score in alias_hits.items():
                channel_fragments["alias"].add(key)
                alias_scores[key] = max(alias_scores.get(key, 0.0), score)

    def ranked_fragments(channel):
        scores = {"fts": fts_scores, "short": short_scores, "alias": alias_scores}[channel]
        return sorted(
            channel_fragments[channel], key=lambda key: (-scores.get(key, 0.0), key)
        )

    ordered = []
    if mode == "A0":
        ordered = ranked_fragments("fts")[:top_fragments]
    else:
        channel_lists = [ranked_fragments(channel) for channel in ("fts", "short", "alias")]
        position = 0
        while len(ordered) < top_fragments:
            added = False
            for items in channel_lists:
                if position < len(items):
                    key = items[position]
                    if key not in ordered:
                        ordered.append(key)
                    added = True
            if not added:
                break
            position += 1
        ordered = ordered[:top_fragments]
    exact = sorted(channel_objects["exact_id"])
    title = sorted(channel_objects["title"])
    missing_ids = []
    for token in re.findall(
        r"(?<![A-Za-z0-9])[TtRrAaQq]\d{1,12}(?![A-Za-z0-9])", raw
    ):
        candidates = ki._id_candidates(ki.normalize_text(token))
        if not (candidates & found_id_terms) and token not in missing_ids:
            missing_ids.append(token)
    return {
        "query": query,
        "normalized": norm,
        "mode": mode,
        "exact_objects": exact,
        "title_objects": title,
        "fragments": ordered,
        "channels": {
            "exact_id": exact,
            "title": title,
            "fts": ranked_fragments("fts")[:top_fragments],
            "short": ranked_fragments("short")[:top_fragments] if mode != "A0" else [],
            "alias": ranked_fragments("alias")[:top_fragments] if mode != "A0" else [],
        },
        "missing_ids": missing_ids,
    }


def rule_search_safe(conn, generation, query, **kwargs):
    text = query if isinstance(query, str) else ""
    if len(text) <= ki.QUERY_LIMIT:
        return rule_search(conn, generation, query, **kwargs)
    top = int(kwargs.get("top_fragments", 20))
    merged = None
    for start in range(0, len(text), max(1, ki.QUERY_LIMIT - 40)):
        chunk = text[start : start + ki.QUERY_LIMIT - 40].strip()
        if not chunk:
            continue
        try:
            part = rule_search(conn, generation, chunk, **kwargs)
        except BoardError:
            continue
        if merged is None:
            merged = part
            continue
        for field in ("exact_objects", "title_objects", "fragments"):
            merged[field] = list(dict.fromkeys([*merged[field], *part[field]]))[: top * 2]
        for channel in merged["channels"]:
            merged["channels"][channel] = list(
                dict.fromkeys([*merged["channels"][channel], *part["channels"].get(channel, [])])
            )[: top]
        merged["missing_ids"] = list(dict.fromkeys([*merged["missing_ids"], *part["missing_ids"]]))
    if merged is None:
        raise BoardError("query", "请输入检索内容", 422)
    merged["query"] = query
    return merged


ID_PREFIX_KIND = {"T": "task", "R": "risk", "A": "agenda", "Q": "requirement"}
TYPE_WORDS = {
    "task": ("工作项", "任务"),
    "risk": ("风险",),
    "agenda": ("事项", "待沟通", "待决策", "待汇报"),
    "requirement": ("需求",),
}


def explicit_id_resolution(conn, generation, text, *, window=10):
    """Resolve explicit IDs, surface missing IDs and type conflicts; never rewrite them."""
    raw = text if isinstance(text, str) else ""
    present, missing, conflicts, ambiguous = [], [], [], []
    seen = set()
    for match in re.finditer(r"(?<![A-Za-z0-9])([TtRrAaQq])(\d{1,12})(?![A-Za-z0-9])", raw):
        token = match.group(0)
        if token in seen:
            continue
        seen.add(token)
        prefix = match.group(1).upper()
        expected_kind = ID_PREFIX_KIND[prefix]
        candidates = ki._id_candidates(ki.normalize_text(token))
        marks = ",".join("?" for _ in candidates)
        rows = conn.execute(
            f"""SELECT term,object_key FROM terms
                WHERE generation=? AND kind='id' AND term IN ({marks}) ORDER BY object_key""",
            (generation, *sorted(candidates)),
        ).fetchall()
        objects = sorted({row["object_key"] for row in rows})
        if not objects:
            missing.append({"token": token, "expected_kind": expected_kind})
            continue
        if len(objects) > 1:
            kinds = {obj.split(":", 1)[0] for obj in objects}
            if len(kinds) > 1:
                ambiguous.append({"token": token, "objects": objects})
        nearby = raw[max(0, match.start() - min(window, 4)) : match.start()] + raw[
            match.end() : match.end() + min(window, 4)
        ]
        labels = [
            kind
            for kind, words in TYPE_WORDS.items()
            if any(word in nearby for word in words)
        ]
        for object_key in objects:
            kind = object_key.split(":", 1)[0]
            resolved = {
                "token": token,
                "object_key": object_key,
                "kind": kind,
                "expected_kind": expected_kind,
            }
            present.append(resolved)
            if labels and kind not in labels:
                word = next(
                    word
                    for label in labels
                    for word in TYPE_WORDS[label]
                    if word in nearby
                )
                if not any(
                    item["token"] == token and item["object_key"] == object_key
                    for item in conflicts
                ):
                    conflicts.append(
                        {**resolved, "conflict": f"上下文标注“{word}”，实际为 {kind}"}
                    )
    return {"present": present, "missing": missing, "conflicts": conflicts, "ambiguous": ambiguous}


def expand_relations(conn, generation, seed_objects, *, max_depth=2, max_nodes=50, include_history=True):
    visited = set()
    queue = []
    for key in seed_objects:
        if key not in visited:
            visited.add(key)
            queue.append((key, 0, []))
    found = []
    while queue:
        node, depth, path = queue.pop(0)
        if depth >= max_depth:
            continue
        rows = conn.execute(
            """SELECT relation_key,relation_type,from_key,to_key,historical
               FROM relations WHERE generation=? AND (from_key=? OR to_key=?)
               ORDER BY relation_key""",
            (generation, node, node),
        ).fetchall()
        for row in rows:
            if row["historical"] and not include_history:
                continue
            if row["from_key"] == node:
                neighbor, direction = row["to_key"], "forward"
            else:
                neighbor, direction = row["from_key"], "reverse"
            if neighbor in visited:
                continue
            obj = conn.execute(
                "SELECT object_key,title,kind,status,historical,writable,archived FROM objects WHERE generation=? AND object_key=?",
                (generation, neighbor),
            ).fetchone()
            if obj is None:
                continue
            step = {
                "relation_key": row["relation_key"],
                "type": row["relation_type"],
                "from": row["from_key"],
                "to": row["to_key"],
                "direction": direction,
                "historical": bool(row["historical"]),
            }
            new_path = path + [step]
            visited.add(neighbor)
            found.append(
                {
                    "object_key": neighbor,
                    "distance": depth + 1,
                    "path": new_path,
                    "title": obj["title"],
                    "kind": obj["kind"],
                    "status": obj["status"],
                    "historical": bool(obj["historical"]),
                    "writable": bool(obj["writable"]),
                    "archived": bool(obj["archived"]),
                }
            )
            if len(found) >= max_nodes:
                return found
            queue.append((neighbor, depth + 1, new_path))
    return found


POLARITY_PAIRS = [
    ("仅", "全部"), ("只", "都"), ("不得", "可以"), ("不能", "可以"), ("禁止", "允许"),
    ("未", "已"), ("撤回", "生效"), ("取消", "保留"), ("关闭", "复发"),
    ("管理员", "员工"), ("不可", "可"), ("全员", "评委"), ("旧版", "新版"),
]


def counter_evidence(conn, generation, query, *, top_k=5):
    """Surface opposite/negating candidates for D-strategy counter-evidence retention."""
    norm = ki.normalize_text(query)
    opposites = set()
    for left, right in POLARITY_PAIRS:
        if left in norm:
            opposites.add(right)
        if right in norm:
            opposites.add(left)
    if not opposites:
        return []
    tokens = [token for token in ki._query_tokens(norm) if len(token) >= 2]
    content_grams = set()
    for token in tokens:
        if len(token) >= 2:
            for i in range(len(token) - 1):
                content_grams.add(token[i : i + 2])
    terms = sorted(opposites)
    where = " OR ".join("instr(norm_text, ?) > 0" for _ in terms)
    rows = conn.execute(
        f"""SELECT fragment_key,object_key,norm_text FROM fragments
            WHERE generation=? AND ({where}) ORDER BY fragment_key""",
        (generation, *terms),
    ).fetchall()
    scored = []
    for row in rows:
        text = row["norm_text"]
        shared = sum(1 for gram in content_grams if gram in text)
        if shared <= 0:
            continue
        scored.append((shared, row["fragment_key"], row["object_key"]))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        {"fragment_key": key, "object_key": obj, "score": float(score)}
        for score, key, obj in scored[:top_k]
    ]


def _fragments_for_objects(conn, generation, objects, *, limit_per_object=1):
    if not objects:
        return []
    result = []
    ordered = sorted(set(objects))
    for start in range(0, len(ordered), 300):
        chunk = ordered[start : start + 300]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"""SELECT object_key,fragment_key FROM fragments
                WHERE generation=? AND object_key IN ({marks})
                ORDER BY object_key, CASE kind WHEN 'title' THEN 0 WHEN 'text' THEN 1 WHEN 'progress' THEN 2 ELSE 3 END,
                         seq, fragment_key""",
            (generation, *chunk),
        ):
            result.append((row["object_key"], row["fragment_key"]))
    per = {}
    chosen = []
    for obj, frag in result:
        if per.get(obj, 0) < limit_per_object:
            chosen.append({"object_key": obj, "fragment_key": frag})
            per[obj] = per.get(obj, 0) + 1
    return chosen


def rrf_fuse(
    routes,
    *,
    rrf_k=60,
    route_fragment_limit=20,
    candidates=20,
    review=8,
    forced_objects=(),
    object_titles=None,
    route_offsets=None,
):
    """Merge ordered routes by object best rank and select candidate/review sets."""
    scores = {}
    best_rank = {}
    evidence = {}
    offsets = route_offsets or {}
    for route_name, items in routes.items():
        seen_objects = set()
        rank = 0
        offset = int(offsets.get(route_name, 0))
        for item in items:
            if isinstance(item, str):
                item = {"object_key": item, "fragment_key": None}
            object_key = item.get("object_key")
            if not object_key or object_key in seen_objects:
                continue
            if rank >= route_fragment_limit:
                break
            seen_objects.add(object_key)
            rank += 1
            effective = rank + offset
            scores[object_key] = scores.get(object_key, 0.0) + 1.0 / (rrf_k + effective)
            best_rank.setdefault(object_key, {})[route_name] = effective
            if item.get("fragment_key"):
                evidence.setdefault(object_key, []).append(
                    {"route": route_name, "fragment_key": item["fragment_key"], "rank": rank}
                )
    ordered = sorted(scores, key=lambda key: (-scores[key], key))
    forced = [key for key in forced_objects if key]
    candidate_list = list(ordered[:candidates])
    for key in forced:
        if key not in candidate_list:
            candidate_list.append(key)
    review_list = []
    for key in ordered[:review] + forced:
        if key not in review_list:
            review_list.append(key)
    return {
        "candidates": candidate_list,
        "review": review_list,
        "scores": {key: scores.get(key, 0.0) for key in candidate_list},
        "best_ranks": {key: best_rank.get(key, {}) for key in candidate_list},
        "evidence": {key: evidence.get(key, []) for key in candidate_list},
        "forced": forced,
        "all_scored": ordered,
    }


def estimate_tokens(text):
    if not text:
        return 0
    return max(1, int(math.ceil(len(text) / 1.5)))


def estimate_review_tokens(conn, generation, review_objects):
    if not review_objects:
        return 0
    total = 0
    ordered = sorted(set(review_objects))
    for start in range(0, len(ordered), 400):
        chunk = ordered[start : start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT object_key,text FROM summaries WHERE generation=? AND object_key IN ({marks})",
            (generation, *chunk),
        ):
            total += estimate_tokens(row["text"])
    return total


def _names_map(store, conn, generation):
    names = {}
    try:
        with store.transaction() as business:
            people = stakeholder_directory(business)
    except Exception:  # noqa: BLE001
        people = []
    for person in people:
        code = "P" + str(person.get("id"))
        for name in [person.get("name"), *(person.get("aliases") or [])]:
            if isinstance(name, str) and name:
                names[name] = code
    rows = conn.execute(
        "SELECT fields_json FROM objects WHERE generation=? AND kind IN ('task','risk','agenda','requirement')",
        (generation,),
    ).fetchall()
    for row in rows:
        fields = json.loads(row["fields_json"] or "{}")
        for field in ("owner", "riskOwner", "requester"):
            value = fields.get(field)
            if isinstance(value, str) and value and value not in names:
                names[value] = "U" + digest(value)[:8]
    return names


def build_evidence_pack(store, facts, review_map, *, query_routes=None, counter_map=None):
    """Assemble verified, de-duplicated and redacted evidence for one batch of facts."""
    conn, generation, _fts, _st = _open(store)
    try:
        names = _names_map(store, conn, generation)
        shared = {}
        fact_entries = []
        for fact in facts:
            fid = fact["fact_id"]
            review = review_map.get(fid, [])
            fact_fragments = []
            targets = []
            for object_key in review:
                obj = conn.execute(
                    "SELECT * FROM objects WHERE generation=? AND object_key=?", (generation, object_key)
                ).fetchone()
                if obj is None:
                    continue
                summary_row = conn.execute(
                    "SELECT text FROM summaries WHERE generation=? AND object_key=?",
                    (generation, object_key),
                ).fetchone()
                frag_rows = conn.execute(
                    """SELECT fragment_key,field,kind,seq,start,end,date,text,content_digest,meta_json
                       FROM fragments WHERE generation=? AND object_key=?
                       ORDER BY CASE kind WHEN 'title' THEN 0 WHEN 'text' THEN 1 WHEN 'progress' THEN 2 ELSE 3 END,
                                seq, fragment_key""",
                    (generation, object_key),
                ).fetchall()
                chosen = []
                if query_routes:
                    for entry in query_routes.get(fid, []):
                        if entry.get("object_key") == object_key and entry.get("fragment_key"):
                            match = next(
                                (row for row in frag_rows if row["fragment_key"] == entry["fragment_key"]),
                                None,
                            )
                            if match is not None:
                                chosen = [match]
                                break
                if not chosen:
                    progress = [row for row in frag_rows if row["kind"] == "progress"]
                    texts = [row for row in frag_rows if row["kind"] == "text"]
                    if progress:
                        chosen = [sorted(progress, key=lambda row: (row["date"] or "", row["seq"], row["fragment_key"]))[-1]]
                    elif texts:
                        chosen = [texts[0]]
                    else:
                        chosen = frag_rows[:1]
                if chosen and len(chosen[0]["text"]) >= 300:
                    neighbors = [
                        row
                        for row in frag_rows
                        if row["field"] == chosen[0]["field"]
                        and abs((row["seq"] or 0) - (chosen[0]["seq"] or 0)) == 1
                    ]
                    chosen = [*chosen, *neighbors[:1]]
                counters = []
                counter_rows = []
                for item in (counter_map or {}).get(fid, []):
                    if item.get("object_key") == object_key:
                        counters.append(item.get("fragment_key"))
                        counter_row = conn.execute(
                            """SELECT fragment_key,field,kind,start,end,date,text,content_digest,meta_json
                               FROM fragments WHERE generation=? AND fragment_key=?""",
                            (generation, item.get("fragment_key")),
                        ).fetchone()
                        if counter_row is not None and counter_row["fragment_key"] not in [
                            r["fragment_key"] for r in chosen
                        ]:
                            counter_rows.append(counter_row)
                fragments_out = []
                for row in chosen:
                    meta = json.loads(row["meta_json"] or "{}")
                    redacted_text = ai_sources.redact(row["text"], names)
                    record = {
                        "fragment_key": row["fragment_key"],
                        "object_key": object_key,
                        "digest": row["content_digest"],
                        "field": row["field"],
                        "kind": row["kind"],
                        "start": row["start"],
                        "end": row["end"],
                        "date": row["date"],
                        "text": redacted_text,
                        "historical": bool(meta.get("historical")),
                        "snapshot_time": meta.get("snapshot_time", ""),
                    }
                    if row["fragment_key"] not in shared:
                        shared[row["fragment_key"]] = record
                    fact_fragments.append(row["fragment_key"])
                    fragments_out.append(record)
                for row in counter_rows:
                    meta = json.loads(row["meta_json"] or "{}")
                    record = {
                        "fragment_key": row["fragment_key"],
                        "object_key": object_key,
                        "digest": row["content_digest"],
                        "field": row["field"],
                        "kind": row["kind"],
                        "start": row["start"],
                        "end": row["end"],
                        "date": row["date"],
                        "text": ai_sources.redact(row["text"], names),
                        "historical": bool(meta.get("historical")),
                        "snapshot_time": meta.get("snapshot_time", ""),
                        "role": "counter",
                    }
                    if row["fragment_key"] not in shared:
                        shared[row["fragment_key"]] = record
                    if row["fragment_key"] not in fact_fragments:
                        fact_fragments.append(row["fragment_key"])
                redacted_summary = ai_sources.redact(summary_row["text"], names) if summary_row else ""
                targets.append(
                    {
                        "object_key": object_key,
                        "kind": obj["kind"],
                        "title": ai_sources.redact(obj["title"], names),
                        "status": obj["status"],
                        "historical": bool(obj["historical"]),
                        "writable": bool(obj["writable"]),
                        "archived": bool(obj["archived"]),
                        "summary": redacted_summary,
                        "fragments": [item["fragment_key"] for item in fragments_out],
                        "counter_fragments": counters,
                    }
                )
            fact_entries.append(
                {
                    "fact_id": fid,
                    "query": ai_sources.redact(fact.get("query", ""), names),
                    "targets": targets,
                    "fragment_keys": fact_fragments,
                }
            )
        pack = {
            "version": digest(
                [
                    generation,
                    sorted(
                        (key, item["digest"], item["text"]) for key, item in shared.items()
                    ),
                ]
            ),
            "generation": generation,
            "facts": fact_entries,
            "shared_evidence": [shared[key] for key in sorted(shared)],
            "token_estimate": sum(estimate_tokens(item["text"]) for item in shared.values())
            + sum(
                estimate_tokens(target["summary"])
                for fact in fact_entries
                for target in fact["targets"]
            ),
        }
        return pack
    finally:
        conn.close()


def verify_evidence_pack(store, pack):
    """Re-verify citations against the active generation; expired citations fail."""
    conn, generation, _fts, _st = _open(store)
    try:
        if pack.get("generation") != generation:
            raise BoardError("evidence_expired", "证据批次已过期，请重新检索", 409)
        for item in pack.get("shared_evidence", []):
            row = conn.execute(
                "SELECT content_digest FROM fragments WHERE generation=? AND fragment_key=?",
                (generation, item["fragment_key"]),
            ).fetchone()
            if row is None or row["content_digest"] != item["digest"]:
                raise BoardError("evidence_expired", "引用片段已变化，请重新核对", 409)
        return {"verified": True, "generation": generation, "version": pack["version"]}
    finally:
        conn.close()


def deep_check(
    store,
    fact,
    *,
    base_review=None,
    encoder=None,
    prefix=False,
    max_depth=3,
    top_fragments=40,
    max_nodes=80,
):
    """Expand retrieval for a single fact; record added evidence, paths and unresolved state."""
    query = fact.get("query", "")
    meaning = fact.get("meaning", "")
    text_all = f"{query} {meaning}"
    triggers = []
    for word in ("再次", "复发", "又出现", "重新", "此前", "之前", "上次", "旧版", "历史"):
        if word in text_all:
            triggers.append("recurrence")
            break
    if "同名" in text_all or "分别" in text_all or "两个" in text_all:
        triggers.append("same_name")
    conn, generation, fts_available, _st = _open(store)
    try:
        base_review = list(base_review or [])
        rule = rule_search_safe(conn, generation, query, mode="A1", top_fragments=top_fragments, fts_available=fts_available)
        if meaning:
            rule_meaning = rule_search_safe(
                conn, generation, meaning, mode="A1", top_fragments=top_fragments, fts_available=fts_available
            )
        else:
            rule_meaning = None
        frag_objs = _fragment_objects(
            conn,
            generation,
            rule["fragments"] + (rule_meaning["fragments"] if rule_meaning else []),
        )
        route_fragments = [
            {"object_key": frag_objs[key], "fragment_key": key}
            for key in dict.fromkeys(rule["fragments"] + (rule_meaning["fragments"] if rule_meaning else []))
            if key in frag_objs
        ]
        seed_objects = set(rule["exact_objects"]) | set(rule["title_objects"]) | set(frag_objs.values())
        if rule_meaning:
            seed_objects |= set(rule_meaning["exact_objects"]) | set(rule_meaning["title_objects"])
        seed_objects |= set(base_review or [])
        expanded = expand_relations(
            conn, generation, sorted(seed_objects), max_depth=max_depth, max_nodes=max_nodes, include_history=True
        )
        vector_added = []
        if encoder is not None:
            from app import knowledge_vector as kv

            for text in (query, meaning):
                if not text:
                    continue
                try:
                    vres = kv.search_vectors(
                        store, encoder, text, limit=top_fragments, prefix=prefix
                    )
                except Exception:  # noqa: BLE001 - one vector failure degrades the whole deep check
                    break
                for hit in vres.get("hits", []):
                    if not any(
                        item["fragment_key"] == hit["fragment_key"] for item in vector_added
                    ):
                        vector_added.append(
                            {
                                "object_key": hit["object_key"],
                                "fragment_key": hit["fragment_key"],
                                "score": hit["score"],
                            }
                        )
                        if not any(
                            item["fragment_key"] == hit["fragment_key"] for item in route_fragments
                        ):
                            route_fragments.append(
                                {
                                    "object_key": hit["object_key"],
                                    "fragment_key": hit["fragment_key"],
                                }
                            )
        base_set = set(base_review)
        ordered_new = []
        for obj in sorted(seed_objects):
            if obj not in base_set and obj not in ordered_new:
                ordered_new.append(obj)
        for item in expanded:
            obj = item["object_key"]
            if obj not in base_set and obj not in ordered_new:
                ordered_new.append(obj)
        for item in vector_added:
            obj = item["object_key"]
            if obj not in base_set and obj not in ordered_new:
                ordered_new.append(obj)
        same_title = []
        if ordered_new:
            ordered_all = sorted(set(base_review) | set(ordered_new))
            marks = ",".join("?" for _ in ordered_all)
            titles = {}
            for row in conn.execute(
                f"SELECT object_key,title FROM objects WHERE generation=? AND object_key IN ({marks})",
                (generation, *ordered_all),
            ):
                titles.setdefault(row["title"], []).append(row["object_key"])
            same_title = [
                {"title": title, "objects": keys}
                for title, keys in sorted(titles.items())
                if len(keys) > 1
            ]
        if same_title:
            triggers.append("same_name")
        if not (rule["exact_objects"] or rule["fragments"]) and triggers:
            triggers.append("no_match")
        unresolved = ""
        if same_title and not rule["exact_objects"]:
            unresolved = "同名目标不唯一，请补充编号或版本后再核实"
        elif triggers and not ordered_new and not base_review:
            unresolved = "扩大检索后仍未找到可靠证据，请人工核实"
        elif not ordered_new and base_review:
            unresolved = ""
        stop_reason = "达到关系深度上限" if any(item["distance"] >= max_depth for item in expanded) else "无新增候选"
        new_review = base_review + [key for key in ordered_new if key not in base_review]
        token_estimate = estimate_review_tokens(
            conn, generation, [key for key in ordered_new if key not in base_review]
        )
        return {
            "fact_id": fact.get("fact_id"),
            "method": "deep",
            "triggers": sorted(set(triggers)),
            "base_review": base_review,
            "added": ordered_new,
            "review": new_review,
            "paths": [
                {"object_key": item["object_key"], "distance": item["distance"], "path": item["path"]}
                for item in expanded
            ],
            "same_title": same_title,
            "stop_reason": stop_reason,
            "unresolved": unresolved,
            "pending": bool(unresolved),
            "token_estimate": token_estimate,
            "missing_ids": rule["missing_ids"],
            "fragments": route_fragments,
        }
    finally:
        conn.close()


def full_escalation(store, fact, *, fact_count=1, record_count=1, rows_per_group=1):
    """Separate accounting for upgrading one fact to full comparison; no remote calls."""
    combos = max(1, int(math.ceil(fact_count / max(1, rows_per_group)))) * max(1, record_count)
    return {
        "fact_id": fact.get("fact_id"),
        "method": "full",
        "combinations": combos,
        "estimated_tokens": combos * 1800,
        "note": "仅本机估算，未发起远端调用；其余事实方式不变",
    }
