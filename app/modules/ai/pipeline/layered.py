"""Evidence-first analysis. Only text from this material crosses the model boundary."""

from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import date

from app.modules.ai.adjudicator import adjudicate_item, counts_by_status
from app.modules.ai.errors import AiOutputInvalid, AiProviderError, BudgetExceededError
from app.modules.ai.evidence import make_evidence_id
from app.modules.ai.gateway import LlmRequest
from app.modules.ai.jsonutil import canonical_json, sha256_hex
from app.modules.ai.material_links import validate_material_relations
from app.modules.ai.prompts import material_layered as prompt
from app.platform.db import engine

ROLES = set(
    "action requirement decision risk agenda progress proposal correction withdrawal conflict background".split()
)
FIELDS = {
    "task": {"owner", "due_date"},
    "risk": {"owner", "action"},
    "requirement": {"requester", "proposed_at"},
    "agenda": {"owner"},
}
SIGNAL = re.compile(
    r"必须|不得|不再|否决|取消|改为|改到|确认|下次|下周|负责|承诺|决定|约定|只允许|交付|截止|例外|除非|前提|仅限|不能|需要|要求"
    r"|担心|阻塞|来不及|超时|(?:好|太|很|特别|非常)慢|无法(?:完成|使用|上线|交付)"
    r"|\b(?:must|shall|agreed|committed|deadline|next (?:week|time|meeting)|unless|except for"
    r"|no longer|cancel(?:led|ed)?|withdrawn|rescheduled|(?:pending|incoming|planned) changes?"
    r"|blocked|too slow|at risk|follow[ -]up)\b",
    re.IGNORECASE,
)
CHANGE = re.compile(r"改为|改到|更正|取代|变更|改成|调整为|改期|延期|提前到|推迟")
WITHDRAW = re.compile(r"否决|撤销|取消|作废|不再|收回|放弃|不做|驳回|撤回|不予|不同意|否定")
CRITICAL = re.compile(
    r"\d+(?:[./:-]\d+)*%?|(?:本|下|上)?周[一二三四五六日天]|不再|不得|必须|禁止|拒绝|取消|否决|未通过"
)


def batches(rows, size):
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def segments(text, offset=0):
    return [
        {"line": offset + m.start(), "text": m[0]}
        for m in re.finditer(r"[^。！？；!?\n]+[。！？；!?]*", text)
        if m[0].strip()
    ]


def gap_segments(batch, text):
    # The sentences in this batch can be far apart. Keep their contexts separate.
    return [
        {
            **line,
            "before": text[max(0, line["line"] - 90) : line["line"]],
            "after": text[line["line"] + len(line["text"]) : line["line"] + len(line["text"]) + 90],
        }
        for line in batch
    ]


def read_fact(row, lines, stage, chunk):
    if not isinstance(row, dict):
        return None
    line, quote, role = str(row.get("line", "")), row.get("quote"), row.get("role")
    line = int(line) if line.isdecimal() and len(line) < 15 else -1
    source = lines.get(line, "")
    if not isinstance(quote, str) or len(quote.strip()) < 2:
        return None
    if quote not in source:
        hits = [i for i, line_text in lines.items() if quote in line_text]
        if len(hits) != 1:
            return None
        line, source = hits[0], lines[hits[0]]
    if not isinstance(role, str) or role not in ROLES or source.count(quote) != 1:
        return None
    start = line + source.index(quote)
    end = start + len(quote)
    ev = {"quote": quote, "start": start, "end": end, "evidence_id": make_evidence_id(start, end, quote)}
    # A fragment inside a negated sentence must not reverse its meaning.
    prefix = source[: source.index(quote)].rsplit("，", 1)[-1]
    if re.search(r"不(?:再|能|用|得|要|会)?|未|禁止|否决|取消", prefix[-6:]):
        role = "conflict"
    topic = row.get("topic")
    scope = row.get("scope")
    return {
        "id": "f" + ev["evidence_id"][3:],
        "role": role,
        "evidence": ev,
        "stage": stage,
        "chunk": chunk,
        "topic": topic[:80] if isinstance(topic, str) and topic else quote[:30],
        "scope": scope[:60] if isinstance(scope, str) else "",
        "state": "current",
    }


def sort_facts(facts):
    return sorted(facts, key=lambda f: f["evidence"]["start"])


def material_groups(facts, rows, errors):
    """Model proposes partitions. Enforce disjoint coverage and temporal direction locally."""
    available = {f["id"]: f for f in facts}
    groups = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("ids"), list):
            errors.append({"reason": "invalid_group"})
            continue
        ids = row["ids"]
        if (
            not ids
            or not all(isinstance(i, str) and i in available for i in ids)
            or len(set(ids)) != len(ids)
        ):
            errors.append({"reason": "unknown_or_duplicate_fact"})
            continue
        members = sort_facts([available.pop(i) for i in ids])
        replaced = row.get("replaces", [])
        bad = not isinstance(replaced, list) or not all(i in ids for i in replaced)
        if not bad:
            for i, fact in enumerate(members):
                if fact["id"] not in replaced:
                    continue
                if any(
                    (
                        later["role"] in ("correction", "withdrawal")
                        or CHANGE.search(later["evidence"]["quote"])
                    )
                    and (
                        CHANGE.search(later["evidence"]["quote"])
                        or WITHDRAW.search(later["evidence"]["quote"])
                    )
                    and (not later["scope"] or not fact["scope"] or later["scope"] == fact["scope"])
                    for later in members[i + 1 :]
                ):
                    fact["state"] = "superseded"
                else:
                    bad = True
        active = [f for f in members if f["state"] == "current"]
        roles = {f["role"] for f in active}
        if "conflict" in roles or bad:
            for fact in active:
                fact["state"] = "conflict"
        if "withdrawal" in roles:
            for f in active:
                if f["role"] == "withdrawal":
                    f["state"] = "withdrawn"
            if len(active) > 1 and not replaced:
                for f in active:
                    if f["state"] == "current":
                        f["state"] = "conflict"
        groups.append((row, members))
    for f in available.values():
        errors.append({"reason": "ungrouped_fact", "fact_id": f["id"]})
        groups.append(({"title": f["topic"], "layer": "analysis", "reason": "未完成归组"}, [f]))
    return groups


def sections(ordered, call, errors):
    """Build a document-wide subject index before resolving individual card boundaries."""
    if len(ordered) <= 12:
        return [("材料要点", ordered)]
    out = []
    for batch in batches(ordered, 240):
        lookup = {str(i): f for i, f in enumerate(batch, 1)}
        rows = call(
            "outline",
            prompt.OUTLINE,
            {
                "facts": [
                    [i, f["scope"], f["topic"], f["role"], f["evidence"]["quote"][:100]]
                    for i, f in lookup.items()
                ]
            },
        )
        for row in rows or []:
            if not isinstance(row, dict) or not isinstance(row.get("ids"), list):
                continue
            members = [lookup.pop(str(i)) for i in row["ids"] if str(i) in lookup]
            if members:
                out.append((str(row.get("heading") or members[0]["topic"])[:80], sort_facts(members)))
        if lookup:
            if not rows:
                errors.append({"stage": "outline", "reason": "outline_unavailable"})
            out.append(("其他待核对内容", list(lookup.values())))
    return out


def reconsider_analysis(row, members):
    """Give explicit obligations suppressed by grouping an independent second reading."""
    if row.get("layer") != "analysis":
        return row
    kinds = {"requirement": "requirement", "risk": "risk", "action": "task", "agenda": "agenda"}
    possible = {kinds[f["role"]] for f in members if f["state"] == "current" and f["role"] in kinds}
    if len(possible) == 1 and all(f["state"] == "current" for f in members):
        return dict(row, layer="reference", kind=possible.pop(), uncertain=True)
    return row


def make_card(row, members, kinds, whitelist, precheck, module_id, inferred=False):
    kind = row.get("kind")
    active = [f for f in members if f["state"] == "current"]
    if kind not in kinds or not active or any(f["state"] == "conflict" for f in members):
        return None
    roles = {f["role"] for f in active}
    if row.get("layer") not in ("primary", "reference") or roles <= {"background", "withdrawal"}:
        return None
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    quotes = [f["evidence"]["quote"] for f in active]
    body = "\n".join(dict.fromkeys(quotes))
    invalid = any(value not in body for value in CRITICAL.findall(title))
    fields = row.get("fields") or {}
    clean = {}
    pending_date = False
    if isinstance(fields, dict):
        for key, val in fields.items():
            if key not in FIELDS[kind] or not val:
                continue
            if key in ("due_date", "proposed_at"):
                try:
                    if (
                        not isinstance(val, str)
                        or date.fromisoformat(val).isoformat() != val
                        or val not in body
                    ):
                        pending_date = True
                        continue
                except ValueError:
                    pending_date = True
                    continue
            if isinstance(val, str) and val.strip() and val in body:
                clean[key] = val
            else:
                invalid = True
    mapped = {"task": "detail", "requirement": "statement", "risk": "desc", "agenda": "detail"}
    item = {
        "kind": kind,
        "title": title.strip(),
        "quotes": quotes,
        **clean,
        mapped[kind]: body,
        "origin": "inferred" if inferred else "explicit",
    }
    if module_id is not None:
        item["module_id"] = module_id
    if kind == "task" and "progress" not in roles and "action" in roles:
        item["fact_role"] = "action"
    if kind == "requirement" and "requirement" in roles:
        item["fact_role"] = "new_requirement"
    ids = [f["id"] for f in members]
    cid = "c_" + sha256_hex(canonical_json([kind, ids, inferred]))[:16]
    cand = adjudicate_item(
        item,
        source_text=body,
        whitelist=whitelist,
        candidate_id=cid,
        precheck_fn=precheck,
        chunk_index=members[0]["chunk"],
        requested_kinds=kinds,
    )
    evs = [f["evidence"] for f in active]
    progress = (
        kind == "task"
        and "progress" in roles
        and not roles.intersection({"action", "requirement", "agenda", "risk"})
    )
    independent = (kind == "requirement" and "decision" in roles) or (
        kind == "agenda"
        and bool(re.search(r"下次|另约|再约|专门|next time|another meeting", body, re.I))
    )
    reference = (
        inferred
        or row.get("layer") != "primary"
        or progress
        or row.get("uncertain") is not False
        or (roles <= {"background", "decision", "proposal"} and not independent)
        or cand.get("filtered_out")
    )
    layer = "reference" if reference else "primary"
    reason = str(row.get("reason") or "需要确认独立跟踪价值")
    if pending_date and cand["status"] != "rejected":
        cand["status"] = "needs_review"
        reason += " 原文没有可直接填写的有效日期，请核对后补充。"
    if invalid or cand["status"] == "rejected":
        layer, reason = "isolated", "字段或标题缺少原文依据"
        cand["status"] = "rejected"
    ref = row.get("target_ref")
    if not isinstance(ref, str) or not ref or ref not in body:
        ref = ""
    cand.update(
        layer=layer,
        layer_reason=reason,
        fact_ids=ids,
        evidences=evs,
        evidence_start=evs[0]["start"],
        evidence_end=evs[0]["end"],
        evidence_quote=quotes[0],
        default_selected=False,
        progress_only=progress,
        explicit_target=ref,
        is_change="correction" in roles or bool(CHANGE.search(body)),
        field_evidence={
            k: [e["evidence_id"] for e in evs if val in e["quote"]] for k, val in clean.items()
        },
    )
    return cand


def flag_possible_answers(cards, topics, facts):
    """Keep an earlier question searchable when a nearby answer may have settled it."""
    headings = {t["candidate_id"]: t["heading"] for t in topics if t.get("candidate_id")}
    answers = [
        c
        for c in cards
        if c["kind"] == "requirement"
        and c["layer"] == "primary"
        and re.search(r"决定|根据|取决于|统一为|设为|默认为|按照|不限制", c["evidence_quote"])
    ]
    for q in cards:
        if q["kind"] != "agenda" or q["layer"] != "primary" or len(q["fact_ids"]) != 1:
            continue
        if not re.search(r"是什么|怎么定|如何确定|按什么|由谁决定", q["evidence_quote"]):
            continue
        if re.search(r"再议|另约|下次|会后|待确认|需讨论", q["evidence_quote"]):
            continue
        qfact = facts[q["fact_ids"][0]]
        for answer in answers:
            if not 0 <= answer["evidence_start"] - q["evidence_end"] <= 800:
                continue
            if headings.get(q["candidate_id"]) != headings.get(answer["candidate_id"]):
                continue
            afact = facts[answer["fact_ids"][0]]
            if qfact["scope"] != afact["scope"]:
                continue
            # Require a shared subject at the beginning, not a general similarity of the two titles.
            noun = re.match(
                r"([\u4e00-\u9fffA-Za-z0-9]{2,15}?)(?:由|按照|根据|取决于|默认为|统一为|设为)",
                afact["topic"],
            )
            if (
                not noun
                or not qfact["topic"].startswith(noun[1])
                or noun[1] in ("这个", "我们", "系统", "用户")
            ):
                continue
            q.update(
                layer="reference",
                possible_answer=answer["candidate_id"],
                layer_reason=f"后文可能已答复，请对照「{answer['title']}」核实。",
            )
            for topic in topics:
                if topic.get("candidate_id") == q["candidate_id"]:
                    topic.update(state="possible_answer", reason=q["layer_reason"])
            break


def prioritize(cards, call, errors):
    pool = sorted((c for c in cards if c["layer"] == "primary"), key=lambda c: c["evidence_start"])
    if len(pool) < 12:
        return
    for batch in batches(pool, 120):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        rows = call(
            "prioritize",
            prompt.PRIORITIZE,
            {
                "cards": [
                    [key, c["kind"], c["title"], c["evidence_quote"][:120]] for key, c in lookup.items()
                ]
            },
        )
        if rows is None:
            errors.append({"stage": "prioritize", "reason": "length"})
            continue
        protected = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("reason"), str)
                or not row["reason"].strip()
            ):
                continue
            key = str(row.get("id"))
            c = lookup.get(key)
            if not c or c["layer"] != "primary" or key in protected or c.get("is_change"):
                continue
            # An explicit follow-up is independently reviewable even if the subject was answered.
            if c["kind"] in ("task", "agenda") and re.search(
                r"另约|下次.{0,32}(?:看|讨论|评审|再开)|(?:回头|会后|后续).{0,36}(?:聊|讨论|沟通|评审)"
                r"|我(?:会|要|再|和|跟).{1,18}(?:讨论一下|再确认|再沟通)"
                r"|\b(?:book|call|schedule|arrange)\b.{0,36}\b(?:meeting|time|session|review)\b",
                c["evidence_quote"],
                re.I,
            ):
                continue
            issue = row.get("issue")
            if issue in ("answered", "duplicate"):
                anchor = str(row.get("anchor"))
                other = lookup.get(anchor)
                if not other or anchor == key or other["layer"] != "primary":
                    continue
                if issue == "duplicate" and other["kind"] != c["kind"]:
                    continue
                if issue == "answered" and (
                    c["kind"] != "agenda" or other["evidence_start"] <= c["evidence_start"]
                ):
                    continue
                protected.add(anchor)
                c["related_primary"] = other["candidate_id"]
            elif issue not in ("generic", "presentation") or c.get("field_evidence"):
                continue
            c.update(layer="reference", layer_reason=row["reason"], demotion=issue)


def run_layered(
    *,
    db_path,
    gateway,
    job_id,
    text,
    chunks,
    allow_external,
    kinds,
    module_id,
    triage,
    mode,
    whitelist,
    precheck,
    max_tokens,
    timeout_s,
    check_cancel,
    gap,
    review,
    full_review,
    infer,
    links,
    on_progress,
):
    from app.modules.ai.pipeline.material import _save_job_result_json, split_in_half_with_pos

    start = time.perf_counter()
    facts, topics, cards, errors, calls, quarantine = {}, [], [], [], [], []
    budget, relations = None, {}
    missing = []
    stats = {"chunks_total": len(chunks), "chunks_done": 0, "resplits": 0, "gap_added": 0}

    def call(stage, system, payload, index=0):
        check_cancel()
        key = sha256_hex(canonical_json([prompt.VERSION, stage, system, payload, max_tokens]))[:24]
        req = LlmRequest(
            purpose="material_" + stage,
            prompt_version=prompt.VERSION + "." + stage,
            system_prompt=system,
            user_payload=payload,
            response_schema=prompt.SCHEMA,
            max_tokens=min(8192, max_tokens),
            timeout_s=timeout_s,
            job_id=job_id,
            step_key=key,
            allow_external=allow_external,
        )
        try:
            try:
                result = gateway.complete_structured(req)
            except AiOutputInvalid:
                check_cancel()
                stats["format_retries"] = stats.get("format_retries", 0) + 1
                result = gateway.complete_structured(
                    replace(
                        req,
                        purpose=req.purpose + "_repair",
                        step_key=key + "-repair",
                        system_prompt=system
                        + "\n上次返回格式有误。请检查引号转义，严格使用 JSON 对象，items 为数组。",
                    )
                )
        except (AiOutputInvalid, AiProviderError) as exc:
            errors.append({"stage": stage, "index": index, "reason": type(exc).__name__})
            return []
        check_cancel()
        calls.append(
            {
                "stage": stage,
                "key": key,
                "model": result.model,
                "cache_hit": result.cache_hit,
                "tokens": result.prompt_tokens + result.completion_tokens,
                "ms": round(result.latency_ms),
                "finish": result.finish_reason,
            }
        )
        if result.finish_reason == "length":
            if stage == "infer":
                errors.append({"stage": stage, "index": index, "reason": "length"})
            return None
        items = result.data.get("items")
        if not isinstance(items, list):
            errors.append({"stage": stage, "index": index, "reason": "invalid_items"})
            return []
        return items

    def extract(lines, before, after, chunk, stage="facts", depth=0):
        if not lines:
            return
        payload = {"main": lines, "before": before, "after": after}
        items = call(stage, prompt.GAP if stage == "gap" else prompt.FACTS, payload, chunk)
        if items is None:
            if depth >= 8:
                errors.append({"stage": stage, "index": chunk, "reason": "length"})
                return
            mid = len(lines) // 2
            if mid:
                left, right = lines[:mid], lines[mid:]
            else:
                parts = split_in_half_with_pos(lines[0]["text"])
                if not parts:
                    errors.append({"stage": stage, "index": chunk, "reason": "length"})
                    return
                left, right = [[{"line": lines[0]["line"] + pos, "text": part}] for part, pos in parts]
            stats["resplits"] += 1
            extract(left, before, right[0]["text"][:300], chunk, stage, depth + 1)
            extract(right, left[-1]["text"][-300:], after, chunk, stage, depth + 1)
            return
        by_line = {line["line"]: line["text"] for line in lines}
        for row in items:
            f = read_fact(row, by_line, stage, chunk)
            if not f and isinstance(row, dict) and isinstance(row.get("quote"), str):
                # Only whitespace differences may be repaired, always restore the verbatim substring.
                normalized = re.sub(r"\s+", "", row["quote"])
                if 3 <= len(normalized) <= 1200:
                    hits = []
                    for pos, source in by_line.items():
                        indexes = [i for i, char in enumerate(source) if not char.isspace()]
                        compact = "".join(source[i] for i in indexes)
                        if compact.count(normalized) == 1:
                            start_at = compact.index(normalized)
                            hits.append(
                                (
                                    pos,
                                    source[
                                        indexes[start_at] : indexes[start_at + len(normalized) - 1] + 1
                                    ],
                                )
                            )
                    if len(hits) == 1:
                        f = read_fact(
                            dict(row, line=hits[0][0], quote=hits[0][1]), by_line, stage, chunk
                        )
            if not f:
                quarantine.append(
                    {"stage": stage, "chunk": chunk, "reason": "引文无法唯一定位或事实格式有误"}
                )
            elif f["id"] not in facts:
                facts[f["id"]] = f
                stats["gap_added"] += int(stage == "gap")

    def group(batch, heading, retry=True):
        # Batch-local short identifiers reduce errors when the model copies long hashes.
        names = {str(n): f["id"] for n, f in enumerate(batch, 1)}
        data = [
            {
                "id": str(n),
                "topic": f["topic"],
                "scope": f["scope"],
                "role": f["role"],
                "quote": f["evidence"]["quote"],
                "position": f["evidence"]["start"],
            }
            for n, f in enumerate(batch, 1)
        ]
        rows = call(
            "group",
            prompt.GROUP,
            {"heading": heading, "facts": data, "kinds": kinds, "opening": text[:900]},
        )
        if rows is None and len(batch) > 1:
            mid = len(batch) // 2
            group(batch[:mid], heading)
            group(batch[mid:], heading)
            return
        for r in rows or []:
            if isinstance(r, dict):
                for k in ("ids", "replaces"):
                    if isinstance(r.get(k), list):
                        r[k] = [names.get(str(i), "") for i in r[k]]
        issues = []
        resolved = material_groups(batch, rows or [], issues)
        missing_ids = {e["fact_id"] for e in issues if "fact_id" in e}
        if retry and rows and missing_ids and len(missing_ids) < len(batch):
            stats["regrouped"] = stats.get("regrouped", 0) + len(missing_ids)
            group([f for f in batch if f["id"] in missing_ids], heading, False)
            resolved = [(r, m) for r, m in resolved if m[0]["id"] not in missing_ids]
            issues = [e for e in issues if "fact_id" not in e]
        errors.extend(issues)
        for row, members in resolved:
            topic = {
                "heading": heading,
                "title": str(row.get("title") or members[0]["topic"]),
                "fact_ids": [f["id"] for f in members],
                "conclusion": "\n".join(
                    f["evidence"]["quote"] for f in members if f["state"] == "current"
                ),
                "reason": str(row.get("reason") or ""),
                "state": "current",
            }
            states = {f["state"] for f in members}
            if "conflict" in states:
                topic.update(state="conflict", conclusion="存在不同说法，待核实")
            elif "withdrawn" in states and not topic["conclusion"]:
                topic.update(state="withdrawn", conclusion="已撤销或否决")
            topics.append(topic)
            proposal = reconsider_analysis(row, members) if review else row
            cand = make_card(proposal, members, kinds, whitelist, precheck, module_id)
            if cand:
                cand["original_layer"] = row.get("layer")
                cand["original_reason"] = cand["layer_reason"]
                cards.append(cand)
                topic["candidate_id"] = cand["candidate_id"]

    def progress(amount, name):
        if on_progress:
            on_progress(amount, name)

    try:
        if triage["extract_enabled"]:
            for chunk in chunks:
                progress(0.55 * chunk.index / len(chunks), f"核对事实 {chunk.index + 1}/{len(chunks)}")
                extract(
                    segments(chunk.text, chunk.start_offset),
                    chunk.context_before,
                    chunk.context_after,
                    chunk.index,
                )
                stats["chunks_done"] += 1
            if not facts and not errors and SIGNAL.search(text) and not gap:
                errors.append({"stage": "facts", "reason": "empty_with_signals"})
            if gap:
                progress(0.56, "检查未覆盖的约束和承诺")
                spans = [f["evidence"] for f in facts.values()]
                for chunk in chunks:
                    for line in segments(chunk.text, chunk.start_offset):
                        if any(
                            not any(e["start"] <= line["line"] + m.start() < e["end"] for e in spans)
                            for m in SIGNAL.finditer(line["text"])
                        ):
                            missing.append(line)
                batch = []
                for line in missing:
                    if batch and (
                        len(batch) >= 12 or sum(len(r["text"]) for r in batch) + len(line["text"]) > 1800
                    ):
                        extract(gap_segments(batch, text), "", "", -1, "gap")
                        batch = []
                    batch.append(line)
                extract(gap_segments(batch, text), "", "", -1, "gap")
            if missing and not facts:
                errors.append({"stage": "gap", "reason": "empty_with_signals"})
            progress(0.66, "核对全文变化并整理独立事项")
            # Keep distant mentions of a subject together when the whole document exceeds one window.
            ordered = sort_facts(facts.values())
            for heading, members in sections(ordered, call, errors):
                for batch in batches(members, 32):
                    group(batch, heading)
            progress(0.81, "复核边界与证据")
            if review:
                pending = [
                    c
                    for c in cards
                    if c["layer"] != "isolated"
                    and (
                        full_review
                        or c["layer"] == "reference"
                        or c["is_change"]
                        or len(c["fact_ids"]) > 1
                        or any(
                            facts[i]["role"] in ("decision", "proposal", "background")
                            for i in c["fact_ids"]
                        )
                    )
                ]
                for batch in batches(pending, 8):
                    rows = call(
                        "check",
                        prompt.CHECK,
                        {
                            "opening": text[:900],
                            "groups": [
                                {
                                    "id": c["candidate_id"],
                                    "title": c["title"],
                                    "kind": c["kind"],
                                    "layer": c["layer"],
                                    "quotes": [e["quote"] for e in c["evidences"]],
                                    "context": [
                                        text[max(0, c["evidence_start"] - 150) : c["evidence_start"]],
                                        text[c["evidence_end"] : c["evidence_end"] + 150],
                                    ],
                                }
                                for c in batch
                            ],
                        },
                    )
                    verdicts = {
                        r["id"]: r
                        for r in rows or []
                        if isinstance(r, dict) and isinstance(r.get("id"), str)
                    }
                    for cand in batch:
                        verdict = verdicts.get(cand["candidate_id"], {})
                        cand["review"] = verdict.get("verdict")
                        if cand["review"] == "promote":
                            if (
                                cand["layer"] == "reference"
                                and not cand["progress_only"]
                                and verdict.get("reason")
                            ):
                                cand.update(
                                    layer="primary",
                                    status="needs_review",
                                    layer_reason=str(verdict["reason"]),
                                )
                            continue
                        if cand["review"] not in ("keep", "reference", "conflict"):
                            errors.append(
                                {"stage": "check", "reason": "unverified", "id": cand["candidate_id"]}
                            )
                        if cand["review"] != "keep":
                            cand.update(
                                layer="reference",
                                layer_reason=str(verdict.get("reason") or "复核未完成"),
                            )
            flag_possible_answers(cards, topics, facts)
            if review:
                prioritize(cards, call, errors)
            primary = [c for c in cards if c["layer"] == "primary"]
            if infer and "risk" in kinds:
                for batch in batches(
                    [f for f in ordered if f["state"] == "current" and f["role"] != "risk"], 40
                ):
                    rows = call(
                        "infer",
                        prompt.INFER,
                        {"facts": [{"id": f["id"], "quote": f["evidence"]["quote"]} for f in batch]},
                    )
                    for row in rows or []:
                        if (
                            isinstance(row, dict)
                            and isinstance(row.get("id"), str)
                            and row["id"] in facts
                        ):
                            cand = make_card(
                                dict(row, kind="risk", layer="reference", reason="推断风险，须人工确认"),
                                [facts[row["id"]]],
                                kinds,
                                whitelist,
                                precheck,
                                module_id,
                                True,
                            )
                            if cand and all(c["candidate_id"] != cand["candidate_id"] for c in cards):
                                cards.append(cand)
            if links and len(primary) > 1:
                progress(0.94, "检查事项间关系")
                raw = []
                for batch in batches(primary, 32):
                    rows = call(
                        "links",
                        prompt.LINKS,
                        {
                            "cards": [
                                {
                                    "id": c["candidate_id"],
                                    "title": c["title"],
                                    "kind": c["kind"],
                                    "evidence": c["evidences"],
                                }
                                for c in batch
                            ]
                        },
                    )
                    if rows is None:
                        errors.append({"stage": "links", "reason": "length"})
                    allowed = {c["candidate_id"] for c in batch}
                    raw.extend(
                        r
                        for r in rows or []
                        if isinstance(r, dict)
                        and all(isinstance(r.get(k), str) and r[k] in allowed for k in ("src", "dst"))
                    )
                relations = validate_material_relations(raw, primary, whitelist)
    except BudgetExceededError as exc:
        budget = exc.details or {"reason": "budget_exceeded"}
    check_cancel()
    covered = {i for topic in topics for i in topic["fact_ids"]}
    for fact in sort_facts(facts.values()):
        if fact["id"] not in covered:
            topics.append(
                {
                    "title": fact["topic"],
                    "fact_ids": [fact["id"]],
                    "state": "pending",
                    "conclusion": fact["evidence"]["quote"],
                    "reason": "尚未完成全文归组",
                }
            )
    stats.update(
        gap_windows=len(missing),
        tokens=sum(r["tokens"] for r in calls if not r["cache_hit"]),
        cache_hits=sum(r["cache_hit"] for r in calls),
        llm_calls=sum(not r["cache_hit"] for r in calls),
    )
    with engine.connection(db_path, readonly=True) as conn:
        usage = conn.execute(
            """SELECT purpose, model, status, COUNT(*), SUM(prompt_tokens+completion_tokens),
            SUM(COALESCE(actual_cost_yuan, estimated_cost_yuan)), SUM(attempts)
            FROM ai_usage_ledger WHERE job_id=? AND status IN ('settled','reserved','unsettled')
            GROUP BY purpose, model, status""",
            (job_id,),
        ).fetchall()
    stats["usage"] = [
        dict(zip(("purpose", "model", "status", "calls", "tokens", "yuan", "attempts"), row))
        for row in usage
    ]
    if any(u["status"] != "settled" for u in stats["usage"]):
        errors.append({"stage": "billing", "reason": "unsettled"})
    groups = {
        layer: [c["candidate_id"] for c in cards if c["layer"] == layer]
        for layer in ("primary", "reference", "isolated")
    }
    result = dict(
        status="paused_budget" if budget else "succeeded",
        job_id=job_id,
        pipeline_version="layered",
        analysis_version="layered.5.2",
        prompt_version=prompt.VERSION,
        module_id=module_id,
        extraction_mode=mode,
        requested_kinds=kinds,
        triage=triage,
        document_type=triage["document_type"],
        document_summary=triage["document_summary"],
        text=text,
        text_hash=sha256_hex(text),
        candidates=[c for c in cards if c["layer"] != "isolated"],
        rejected_candidates=[c for c in cards if c["layer"] == "isolated"],
        counts=counts_by_status(cards),
        stats=stats,
        review_groups=groups,
        failed_chunks=errors,
        budget_details=budget,
        analysis={
            "facts": sort_facts(facts.values()),
            "topics": topics,
            "calls": calls,
            "quarantine": quarantine,
            "incomplete": bool(errors or budget or quarantine),
        },
        relations=relations.get("relations", []),
        rejected_relations=relations.get("rejected", []),
        relation_conflicts_preview=relations.get("conflicts_preview", []),
        elapsed_ms=round((time.perf_counter() - start) * 1000),
    )
    if not job_id.startswith("adhoc-"):
        _save_job_result_json(db_path, job_id, result)
    return result
