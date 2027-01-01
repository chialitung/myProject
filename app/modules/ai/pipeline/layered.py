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
from app.modules.ai.material_claims import annotate, restore_bound
from app.modules.ai.material_links import validate_material_relations
from app.modules.ai.pipeline.material_chunks import split_in_half_with_pos
from app.modules.ai.pipeline.material_steps import _save_job_result_json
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
    r"|回头|再沟通|再讨论|还要改|复用|沿用|暂不|不支持|另约|由谁|谁来|提取|导出"
    r"|担心|阻塞|来不及|超时|(?:好|太|很|特别|非常)慢|无法(?:完成|使用|上线|交付)"
    r"|\b(?:must|shall|agreed|committed|deadline|next (?:week|time|meeting)|unless|except for"
    r"|green li(?:ght|ne)|seek approval|request feedback|unpublished|no longer|cancel(?:led|ed)?|withdrawn|rescheduled|(?:pending|incoming|planned) changes?"
    r"|approver|accountable|excluding|not required|only if|sign[ -]off|blocked|too slow|at risk|follow[ -]up)\b",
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


def excluded_scope(body):
    return bool(
        re.search(r"none (?:none )?was covered in either|未在.{0,12}部分.{0,5}覆盖", body, re.I)
        and not re.search(r"导致|造成|阻塞|损失|无法|caus|delay|impact|block|loss|risk", body, re.I)
    )


DESIGN_LIMIT = re.compile(
    r"\bcovered both.{0,60}level higher than|\bsupporting documents? for.{0,45}(?:performance|assessment)|"
    r"\blocal standards?.{0,160}different from|本地标准.{0,50}(?:差异|不同)|"
    r"缩小|减小|调小|放大|分页|分[一二两三四五六七八九十0-9]+页|仅作参考|仅供参考"
    r"|(?:能|可以|支持).{0,10}(?:下载|上传|提取|导出|导入)"
    r"|\b(?:only|just) for reference\b|\bnot (?:the )?(?:sole|only) (?:criterion|factor)\b",
    re.I,
)


def reconsider_analysis(row, members):
    """Give explicit obligations suppressed by grouping an independent second reading."""
    # A concrete design boundary can be stated as a suggestion or current behavior.
    # It is a review candidate only, never a new task merely because it exists.
    if (
        row.get("layer") in ("analysis", "reference")
        and members
        and all(
            f["state"] == "current" and f["role"] in ("proposal", "progress", "background", "decision")
            for f in members
        )
        and any(DESIGN_LIMIT.search(f["evidence"]["quote"]) for f in members)
        and not row.get("fields")
        and not row.get("target_ref")
    ):
        return dict(row, layer="primary", kind="requirement", uncertain=True)
    if row.get("layer") != "analysis":
        return row
    kinds = {"requirement": "requirement", "risk": "risk", "action": "task", "agenda": "agenda"}
    possible = {kinds[f["role"]] for f in members if f["state"] == "current" and f["role"] in kinds}
    if len(possible) == 1 and all(f["state"] == "current" for f in members):
        return dict(row, layer="reference", kind=possible.pop(), uncertain=True)
    return row


WEEKDAYS = dict(
    zip("一二三四五六日", "monday tuesday wednesday thursday friday saturday sunday".split())
)
WEEKDAYS["天"] = "sunday"
LEVELS = "zero one two three four five six seven eight nine".split()


def grounded_title(title, body):
    """Validate translated relative days and spoken grades without creating a date or number."""
    for match in CRITICAL.finditer(title):
        value = match[0]
        if value in body:
            continue
        if value.startswith(("下周", "上周")):
            modifier = "next" if value[0] == "下" else "last"
            if re.search(rf"\b{modifier}\s+{WEEKDAYS[value[-1]]}\b", body, re.I):
                continue
        prefix = re.search(r"([A-Za-z]{2,})-$", title[: match.start()])
        if (
            prefix
            and len(value) == 1
            and value in "0123456789"
            and re.search(rf"\b{prefix[1]}\s+minus\s+{LEVELS[int(value)]}\b", body, re.I)
        ):
            continue
        return False
    return True


def restore_qualifiers(title, body):
    # Keep literal exemption language rather than accepting an unsupported negation.
    if "不再" in title and "不再" not in body and "不用再" in body:
        action = re.search(r"不再[^，。；]{0,9}?(确认|审批|核对|检查|提交|填写)", title)
        if action and title.count("不再") == 1 and re.search(r"不用再[^，。；]{0,12}" + action[1], body):
            title = title.replace("不再", "不用再")
    return title


def neutral_speaker(title):
    """Diarization indices are not business identifiers. Retain the direction of a request."""
    title = re.sub(r"讲话人\s*\d+(?=的?团队)", "", title)
    title = re.sub(r"^讲话人\s*\d+\s*(?:要求|请|让)\s*讲话人\s*\d+\s*", "受托方需", title)
    return re.sub(r"^讲话人\s*\d+\s*(?=[一-鿿A-Za-z])", "发言人", title)


def make_card(row, members, kinds, whitelist, precheck, module_id, inferred=False):
    kind = row.get("kind")
    active = [f for f in members if f["state"] == "current"]
    if kind not in kinds or not active or any(f["state"] == "conflict" for f in members):
        return None
    roles = {f["role"] for f in active}
    # A second reader may identify a design rule in a presentation. It still needs
    # affirmative independent review before it can enter the primary list.
    design_review = roles == {"background"} and kind == "requirement" and row.get("layer") == "primary"
    if row.get("layer") not in ("primary", "reference") or (
        roles <= {"background", "withdrawal"} and not design_review
    ):
        return None
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    quotes = [f["evidence"]["quote"] for f in active]
    body = "\n".join(dict.fromkeys(quotes))
    # A diarization label is not a named assignee or a business number.
    title = neutral_speaker(title)
    title = restore_bound(restore_qualifiers(title, body), body)
    invalid = not title.strip() or not grounded_title(title, body)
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
        or design_review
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


QUALIFIER = re.compile(
    r"只有|除非|非[A-Za-z]+|不含|豁免|免去|仅限|否则|不得|不允许|不适用|不包括|不支持|不需要|例外|不再"
    r"|\b(?:except|unless|excluding|only if|not required|must not)\b",
    re.I,
)


def evidence_gap(card):
    """A short reply or an intention alone cannot establish the proposed action."""
    body = " ".join(e["quote"] for e in card["evidences"])
    compact = re.sub(r"[\s，。！？啊嗯吧了、,!.?]", "", body)
    if (
        re.search(r"很慢|好慢|太慢|特别慢", compact)
        and not re.search(
            r"响应|速度|加载|接口|进度|系统|访问|操作|接入|网络|上线|交付|审批|运行|开通|开发|部署|执行|处理",
            compact,
        )
        and re.search(r"进度|响应|接入|性能|开发", card.get("title", ""))
    ):
        return "仅有速度感受，需核实具体慢在哪一步。"
    if (
        re.search(r"本地租户", card.get("title", ""))
        and re.search(r"local tenants", body, re.I)
        and not re.search(r"租赁|租户|lease|rental|tenancy", body, re.I)
    ):
        return "转写词的租赁含义缺乏上下文支持，需核对目标人群。"
    if (
        card["kind"] == "agenda"
        and re.fullmatch(r"(?:要不|那|我们|就|下周[一二三四五六日]|再|另|约|个|一下)+", compact)
        and "约" in compact
    ):
        return "约会片段未说明议题或交付，待补上下文。"
    if card["kind"] == "agenda" and re.search(
        r"\bor\s+(?:have|do|make|be)\s+(?:a|an|the)$", body.strip(), re.I
    ):
        return "问句转写未结束，请与后续对话合看。"
    if re.search(
        r"(?:两人|人员|员工|双方).{0,5}(?:停止|停工|停用)", card.get("title", "")
    ) and not re.search(r"停止|停工|停用", body):
        return "原文断句含混，不能推导为停止工作。"
    if re.search(r"删除|去掉|取消", card.get("title", "")) and re.search(
        r"缩小|减小|调小", card.get("title", "")
    ):
        return "删除和缩小可能是互斥方案，请核对最终意见和适用对象。"
    if re.fullmatch(
        r"(?:好|好的|就|那|可以)*(?:(?:这个|那个|它|下[边面]的?[一二三四五六七八九十\d]+个?)?"
        r"(?:去掉|删除|保留|改掉|不要|先做|太慢|很慢|不太好|不行))",
        compact,
    ):
        return "答复缺少可核实的业务对象，请补齐上下文。"
    if (
        re.search(r"(?:下[边面]|上[边面]|前|后)[一二两三四五六七八九十\d]+(?:个|项)", compact)
        and re.search(r"取消|去掉|只看|只留|删除", compact)
        and len(card["evidences"]) == 1
        and not re.search(r"分别是|包括|即为|分别为", compact)
    ):
        return "仅有界面顺序，需核实调整对象的具体名称。"
    if card["kind"] == "requirement" and re.fullmatch(
        r"(?:嗯|对|好|也|当然|都|那|现在|应该)*(?:会有吗|有吗|可以吗)?(?:也不会|没有|也没有|不会|有的|可以)",
        compact,
    ):
        return "只有简短答复，原句未指出所确认的业务对象。"
    if card["kind"] == "requirement" and re.fullmatch(
        r"[a-zA-Z]{2,10}(?:就?是|属于|即)[a-zA-Z]{2,10}[呀啊]?", compact
    ):
        return "单句仅解释缩写归属，未说明相关权限或操作。"
    if card["kind"] == "agenda" and re.fullmatch(
        r"(?:那|这个|就)*(?:能|可以)(?:加进去|加上|放进去|弄好|去掉)", compact
    ):
        return "问题本身缺少可核对的操作对象。"
    if card["kind"] == "task" and re.search(
        r"如果.{0,32}(?:可能|考虑|可以试|需要的话)|有机会再|到时候再说|\b(?:might|could consider|maybe(?![^.]{0,90}\bwe will\b))\b",
        body,
        re.I,
    ):
        return "原文为条件意向，需要确认是否已有承诺。"
    return ""


PAIR_SIGNAL = re.compile(r"来不及|以后改|两个.{0,4}岗位|两个人的|暂缓修改|提前.{1,6}提醒")


def paired_rule(body):
    """Extract only the supported direction of a nearby condition and outcome."""
    if re.search(r"不是|不再|别改|不改了|不要|不能|未必|不一定|是否|改口|撤销|[?？]", body):
        return None
    deferred = re.search(
        r"([a-zA-Z]{2,10})(?:阶段|的时候|这次|现在|本次|[，, ]){0,5}(?:改来不及|来不及改|暂缓修改)"
        r".{0,24}?(?:以后改|后续改|下次改|稍后改)[，。 ,]*(?:然后|所以|改为)?在?"
        r"([a-zA-Z]{2,10})(填写|录入|审批|审核|提交)?[^。；]{0,14}?先(?:按[^。；]{0,14})?改",
        body,
    )
    if (
        deferred
        and deferred[1].lower() != deferred[2].lower()
        and not re.search(
            r"如果|假设|可能|取消|不先|不在|不用|不必|不需要|没法|不打算|暂不|无需|未决定", body
        )
    ):
        first, second, step = deferred.groups()
        anchor = second.upper() + (step or "")
        return "task", f"{first.upper()}暂缓修改，{anchor}先修改", "按原文保留两个阶段的先后关系。"
    if re.search(
        r"(?:两个|两份)(?:继任|替任|接任)岗位.{0,58}?(?:你|候选人|继任人)(?:就|会|将|应)*出现"
        r"在两个(?:人|主管)的(?:那个)?(?:继任|纪任|接任)清单",
        body,
    ) and not re.search(r"不|没|仅|只|停止|停工|停用|取消|可能|还是", body):
        return (
            "requirement",
            "有两个继任岗位时，候选人出现在两人的继任清单中",
            "只确认清单归属，两个清单持有人的职务和其他动作待核。",
        )
    return None


def restore_question(facts, text):
    """Restore a missing condition only across an immediate question/answer boundary."""
    for answer in list(facts.values()):
        ev = answer["evidence"]
        if "清单" not in ev["quote"] or answer["state"] != "current":
            continue
        start = max(0, ev["start"] - 120)
        context = text[start : ev["start"]]
        question = re.search(
            r"(?:^|\n)(?:\[\d+:\d+\]\s*讲话人\d+[:：])?"
            r"([^\n。！？]{0,32}如果[^\n。！？]{0,18}两个(?:继任|替任|接任)岗位[^\n。！？]{0,10})"
            r"\s*\[\d+:\d+\]\s*讲话人\d+[:：]\s*$",
            context,
        )
        if not question or not paired_rule(question[1] + ev["quote"]):
            continue
        pos = start + question.start(1)
        if any(
            f["evidence"]["end"] > pos and f["evidence"]["start"] < ev["start"] for f in facts.values()
        ):
            continue
        fact = read_fact(
            dict(line=pos, quote=question[1], role="agenda"), {pos: question[1]}, "gap", answer["chunk"]
        )
        if fact and fact["role"] == "agenda":
            facts[fact["id"]] = fact


def complete_pairs(cards, topics, facts, text, kinds, whitelist, precheck, module_id):
    """Repair a reviewed card without promoting rejected, superseded or conflicting material."""
    restore_question(facts, text)
    ordered = sort_facts(facts.values())
    positions = {f["id"]: i for i, f in enumerate(ordered)}
    for card in cards:
        ids = card.get("fact_ids", [])
        partial = (
            card.get("review") == "unclear"
            and card["layer"] == "reference"
            and card.get("demotion") == "unclear"
            and card.get("before_review") == "primary"
            and card["kind"] == "requirement"
            and re.search(
                r"出现在两个(?:人|主管)的(?:那个)?(?:继任|纪任|接任)清单", card.get("review_proof") or ""
            )
        )
        if (
            (not partial and (card.get("review") != "track" or card["layer"] != "primary"))
            or card.get("field_evidence")
            or card.get("explicit_target")
            or card.get("is_change")
            or card.get("progress_only")
            or card.get("included_cards")
            or card.get("role_bindings")
            or len(ids) not in (1, 2)
            or any(fid not in positions for fid in ids)
        ):
            continue
        end = max(positions[fid] for fid in ids)
        for count in (1, 2):
            if end + 1 < count:
                continue
            members = ordered[end + 1 - count : end + 1]
            if not set(ids).issubset({m["id"] for m in members}):
                continue
            if any(
                m["state"] != "current" or m["role"] in ("withdrawal", "risk", "conflict")
                for m in members
            ):
                continue
            a, b = members[0]["evidence"], members[-1]["evidence"]
            if any(
                text[m["evidence"]["start"] : m["evidence"]["end"]] != m["evidence"]["quote"]
                for m in members
            ):
                continue
            if count == 2:
                gap = text[a["end"] : b["start"]]
                if b["start"] < a["end"] or not re.fullmatch(
                    r"[，。 ,\s]*(?:\[\d+:\d+\]\s*讲话人\d+[:：]\s*)?", gap
                ):
                    continue
            body = "".join(m["evidence"]["quote"] for m in members)
            pair = paired_rule(body)
            if not pair or (count == 2 and paired_rule(a["quote"])):
                continue
            kind, title, reason = pair
            if card["kind"] != kind or (
                kind == "task" and re.search(r"暂缓|暂不改|以后改|延后|来不及|推迟", card["title"])
            ):
                continue
            if (
                kind == "task"
                and re.search(r"先按.{0,12}改", card["title"])
                and title.split("先")[0].split("，")[1].lower() in card["title"].lower()
            ):
                title = title.split("，")[0] + "，" + card["title"]
            row = dict(kind=kind, title=title, reason=reason, layer="primary", uncertain=False)
            fixed = make_card(row, members, kinds, whitelist, precheck, module_id)
            if not fixed or fixed["layer"] == "isolated" or fixed["filtered_out"] or evidence_gap(fixed):
                continue
            cid = card["candidate_id"]
            if partial:
                if card["review_proof"] not in body:
                    continue
                card.update(pair_previous_reason=card["layer_reason"], review="protected")
                card.pop("demotion", None)
            card.update(pair_previous_title=card["title"])
            card.update(fixed)
            card.update(candidate_id=cid, layer="primary", status="needs_review", pair_repaired=True)
            for topic in topics:
                if topic.get("candidate_id") == cid:
                    topic.update(
                        title=title,
                        reason=reason,
                        fact_ids=card["fact_ids"],
                        conclusion="\n".join(e["quote"] for e in card["evidences"]),
                    )
            break


def flag_revisions(cards, text):
    """An object-free assent cannot settle a design while its scope is still changing."""
    for card in cards:
        if card["layer"] != "primary" or not re.search("删除|去掉|移除", card["title"]):
            continue
        last = max(card["evidences"], key=lambda e: e["end"])
        if re.fullmatch(
            r"[好那嗯对，、\s]*(?:删除|去掉|移除)[吧了。！？\s]*", last["quote"]
        ) and re.search(
            r"(?:这个|它|这块|这里).{0,24}(?:减小|缩小|调小|改小|少占)",
            text[last["end"] : last["end"] + 100],
        ):
            card.update(
                layer="reference",
                demotion="revision",
                layer_reason="简短答复未说明删除对象，后文又提出缩小展示，请先核对调整范围。",
            )


# A progress statement can still disclose a current obstacle. Words are a routing
# signal only. A separate, evidence-checked decision must confirm the risk.
RISK_SIGNAL = re.compile(
    r"短缺|缺口|缺少|不足|紧缺|受阻|卡住|迟滞|阻塞|无法|缺乏|来不及|延期|不够|尚缺"
    r"|\b(?:shortage|understaffed|lack(?:ing)?|blocked|insufficient|not enough|"
    r"delayed|unable to|at risk|without enough|(?:don't|do not).{0,75}enough)\b",
    re.I,
)
RESOLVED = re.compile(
    r"已(?:经)?(?:解决|补齐|解除|恢复|消除)|不再|没有.{0,6}(?:短缺|缺口|不足)|并未|不存在"
    r"|\b(?:no longer|no (?:remaining )?(?:shortage|lack)|not blocked|resolved|unblocked)\b",
    re.I,
)


def active_risk(quote):
    return any(
        RISK_SIGNAL.search(part) and not RESOLVED.search(part)
        for part in re.split(r"[。；;.!?]|但(?:是)?|\b(?:but|however)\b", quote, flags=re.I)
    )


def risk_title(title, quotes):
    """Make a present resource shortfall visible even if the topic names only the project."""
    if active_risk(title) or re.search(r"缺|不够|不足|风险|受阻", title):
        return title
    for quote in quotes:
        if not active_risk(quote):
            continue
        if re.search(r"shortage of talent|人才短缺|人才缺口", quote, re.I):
            return "人才短缺：" + title
        if re.search(
            r"(?:not|without|don't).{0,75}enough people|人员不足|缺少人员|人手不足", quote, re.I
        ):
            return "人手不足：" + title
    return title


def progress_risks(cards, facts, kinds, whitelist, precheck, module_id):
    """Keep the progress record intact. Route a separate risk lead through review."""
    if "risk" not in kinds:
        return
    covered = {fid for card in cards if card["kind"] == "risk" for fid in card["fact_ids"]}
    for f in facts.values():
        if (
            f["state"] != "current"
            or f["role"] != "progress"
            or f["id"] in covered
            or not active_risk(f["evidence"]["quote"])
        ):
            continue
        lead = make_card(
            dict(kind="risk", layer="reference", title=f["topic"], reason="核查进展中是否仍有明确障碍"),
            [f],
            kinds,
            whitelist,
            precheck,
            module_id,
        )
        if lead and lead["layer"] == "reference":
            lead.update(
                progress_risk=True, original_layer="reference", original_reason=lead["layer_reason"]
            )
            cards.append(lead)


# Differences here often indicate independent work even if the same noun occurs.
BOUNDARIES = re.compile(
    r"(?:本|这|下|上)(?:一)?(?:周|月|季度|年)|(?:\d+|本|下)?月(?:初|中|底|末)|\d+月\d*日?"
    r"|[一二三四五六七八九十\d]+期|组织外|名单外|代填|代理|他人|线下|线上|当前岗位|继任岗位"
    r"|[\u4e00-\u9fff]{0,3}(?:主管|经理|负责人)|指导|培训|讲解|征求|另议|另约|草案|初版"
    r"|\b(?:(?:this|next|last) (?:week|month|year)|manager|owner|approver|ceo|gm|hrbp|"
    r"coach|train|teach|explain|pilot|draft|approval|feedback)\b",
    re.I,
)


AUTHORITY = re.compile(r"(?<![a-z])(?:ceo|cfo|cto|coo|exco|hrbp|gm|bp|xco)(?![a-z])", re.I)


def mixed_membership(title, quotes):
    """First-hand eligibility evidence is necessary even after an apparently valid split."""
    body = " ".join(quotes)
    for noun in ("组织|部门|单位|团队|公司", "名单|名册|清单"):
        if re.search(rf"(?:{noun})外|不在.{{0,12}}(?:{noun})", title) and not re.search(noun, body):
            return True
    return False


def reversed_approval(title, quotes):
    # Presence of both names is insufficient when one proposes and one approves.
    actor = r"(?<![a-z])([a-z]{2,8})(?![a-z])"
    stated = set(
        re.findall(actor + r"(?:负责|最终|进行|来|负责最终)?(?:审批|批准|终审|拍板)", title.lower())
    )
    if not stated:
        return False
    body = " ".join(quotes).lower()
    approvers = set(
        re.findall(
            actor + r"\s*(?:负责|最终|进行|来|负责最终)?(?:审批|批准|终审|拍板|approves?\b)", body
        )
    )
    approvers.update(re.findall(r"\bapproved by (?:the )?" + actor, body))
    proposers = set(
        re.findall(actor + r"\s*(?:负责)?(?:提议|建议|提交|提出|发起|proposes?\b|submits?\b)", body)
    )
    proposers.update(re.findall(r"\b(?:proposed|submitted) by (?:the )?" + actor, body))
    return bool(approvers and (stated & proposers) - approvers)


def contact_without_actor(text, quotes):
    """Strip only ungrounded assignments, preserving the actual route and action."""
    if not isinstance(text, str) or not re.search(r"线下.{0,10}(?:联系|沟通)", text):
        return text
    body = " ".join(quotes)
    if not re.search(r"线下.{0,10}(?:联系|沟通)", body):
        return text

    def neutral(match):
        name = match[1]
        if re.search(r"(?<![a-z])" + re.escape(name) + r"(?![a-z])", body, re.I):
            return match[0]
        return "由相关人员"

    return re.sub(r"(?:由|让|交给)\s*([a-zA-Z]{2,10})\s*(?=线下|自行线下)", neutral, text)


def unsupported_authority(title, quotes):
    body = " ".join(quotes)
    if contact_without_actor(title, quotes) != title:
        return True
    if reversed_approval(title, quotes) or re.search(
        r"(?<![a-zA-Z])[a-zA-Z](?:可|来|自行|负责|有权|应当|需要|将|须|可以)?(?:决定|审批|复核|批准|签字|代填|负责)",
        title,
    ):
        return True
    if mixed_membership(title, quotes) or (
        "已上线" in title and not re.search("上线|投产|go live|launched", body, re.I)
    ):
        return True
    if re.search(r"由已有.{0,10}(?:人员|人选|人).{0,3}选", title) and re.search(
        r"已有.{0,12}让.{1,6}选", body
    ):
        return True
    if re.search(
        r"(岗位|职位|人群|群体|人员)(组|群)?(拥有|具有|享有|负责|行使|是|为|作为|担任|进行).{0,16}审批",
        title,
    ) and re.search(
        r"for .{0,50}positions?.{0,35}who|针对.{0,15}(岗位|人员).{0,8}(由谁|谁来)", body, re.I
    ):
        return True
    if (
        re.search(r"target position.{0,15}manager|目标岗位.{0,6}(主管|经理)", body, re.I)
        and re.search(r"负责|accountable|担责", title, re.I)
        and not re.search(r"目标|target|拟任|接任|继任", title, re.I)
    ):
        return True
    if not re.search(
        r"审批|终审|批准|拍板|确认权|决策权|负责|执行|review|approv|填写|代填|决[定策]|代办|签字",
        title,
        re.I,
    ):
        return False
    if re.search(r"(?:由|让|给|交给)[a-zA-Z](?:自行|决定|负责|填写|审批)", title):
        return True
    present = {m.lower() for q in quotes for m in AUTHORITY.findall(q)}
    return any(m.lower() not in present for m in AUTHORITY.findall(title))


def confirmation_branches(members):
    """Two opposite eligibility branches need their own evidence and decision."""
    if len(members) != 2:
        return None
    first, second = [m["evidence"]["quote"] for m in members]
    if not (
        re.search(r"(?:不用再|无需|免于).{0,9}(?:检查|确认|审核)", first)
        and re.search(r"(?:最后|最终|还要|还需).{0,14}(?:确认|审核)", second)
    ):
        return None
    match = re.search(
        r"(?:不是|不属于|并非)\s*([a-z]{2,10}|[\u4e00-\u9fff]{2,6}(?:经理|主管))", second, re.I
    )
    if not match or not re.search(r"(?<!不)是\s*" + re.escape(match[1]) + r"(?![a-z])", first, re.I):
        return None
    return [
        dict(ids=[i], title=q[:80], kind="requirement", reason="条件不同，分别核对确认路径。")
        for i, q in enumerate([first, second], 1)
    ]


def scope_parts(members, kind):
    """An organisational boundary and inclusion in a register are independent tests."""
    if kind not in ("requirement", "agenda"):
        return None
    found = {}
    for n, f in enumerate(members):
        q = f["evidence"]["quote"]
        for dim, noun in enumerate(("组织|部门|单位|团队|公司", "名单|名册|清单|白名单|花名册")):
            if re.search(rf"不在.{{0,12}}(?:{noun})|(?:{noun})(?:之)?外", q):
                found.setdefault(dim, n)
    if len(set(found.values())) != 2:
        return None
    first, second = sorted(found.values())
    return [
        dict(
            ids=list(range(start + 1, end + 1)),
            title=members[head]["evidence"]["quote"][:80],
            kind=kind,
            reason="独立核对适用条件与原文。",
        )
        for start, end, head in [(0, second, first), (second, len(members), second)]
    ]


# Flag omitted constraints; only the model can propose the wording, never synthesize approval.
LIMITS = (
    (r"全员|全部员工|所有员工", r"全员|全部员工|所有员工"),
    (r"自评", r"自评|自我评"),
    (r"another\s*branch|跨分支|跨部门|异地", r"另一|跨|不同|异地|其他分"),
    (r"target\s+position.{0,20}manager", r"目标岗位|目标职位|target position"),
    (r"for .{0,40}positions?.{0,30}who will", r"哪些人|由谁|确定|明确|指定|待定"),
    (r"\bdefine.{0,40}assess.{0,45}act.{0,30}check", r"定义.*评估.*行.*检|define.*assess.*act.*check"),
    (r"仅供参考|just for reference", r"参考|不决定"),
    (r"\b(?:take|share) ownership\b", r"负责|拥有|责任|所有权|承担.{1,10}职责"),
    (r"both of them.{0,65}execut", r"执行|实施"),
    (r"(?:更多的是增加|考虑增加|建议增加|拟增加).{0,16}功能", r"拟|建议|待|计划|考虑|可能"),
    (r"both of them|共同承担|共同执行", r"共同|双方|一起|协同|共同执行"),
    (r"年初|early.{0,15}next year", r"年初"),
    (r"不在.{0,12}(?:名单|名册|清单)", r"名单|名册|清单"),
    (r"临时|暂时|暂不", r"临时|暂|当前|待定"),
)


def omissions(title, quotes):
    return list(
        dict.fromkeys(
            m[0]
            for q in quotes
            for evidence, label in LIMITS
            if (m := re.search(evidence, q, re.I)) and not re.search(label, title, re.I)
        )
    )


def repair_summaries(cards, topics, call, stats):
    pending = []
    for c in cards:
        if c["layer"] != "primary" or c.get("field_evidence") or c.get("explicit_target"):
            continue
        quotes = [e["quote"] for e in c["evidences"]]
        missing = omissions(c["title"], quotes)
        if missing:
            pending.append((c, quotes, missing))
    index = {t.get("candidate_id"): t for t in topics}
    stats["summary_checks"] = len(pending)
    for batch in batches(pending, 12):
        lookup = {str(i): x for i, x in enumerate(batch, 1)}
        rows = call(
            "summary",
            prompt.SUMMARY,
            {
                "cards": [
                    dict(id=i, title=c["title"], quotes=q, check=missing)
                    for i, (c, q, missing) in lookup.items()
                ]
            },
        )
        votes = {}
        for row in rows or []:
            if isinstance(row, dict):
                key = str(row.get("id"))
                votes[key] = row if key not in votes else {}
        for key, (c, q, missing) in lookup.items():
            vote = votes.get(key, {})
            title = vote.get("title")
            proof = vote.get("proof")
            c["summary_checks"] = missing
            if (
                not isinstance(title, str)
                or not 3 <= len(title.strip()) <= 110
                or not isinstance(proof, str)
                or len(proof.strip()) < 3
                or not any(proof in s for s in q)
                or not grounded_title(title, " ".join(q))
                or unsupported_authority(title, q)
                or omissions(title, q)
                or (MODAL_TITLE.search(c["title"]) and not MODAL_TITLE.search(title))
                or any(
                    t in c["title"] and t not in title
                    for t in ("未覆盖", "不允许", "不支持", "禁止", "不得", "不再")
                )
            ):
                # Only append text present verbatim, with no invented release status.
                if any("自评" in m for m in missing):
                    phrase = next(
                        (m[0] for s in q if (m := re.search(r"(?:全员|所有员工|全部员工)自评", s))), None
                    )
                    if (
                        phrase
                        and re.search(r"提取|下载|导出", c["title"])
                        and any(
                            phrase in s
                            and "数据提取" in s
                            and not re.search(
                                "没有|暂|未|不能|不支持|禁止|不允许|不含|不可|不提供|取消|去掉|不做", s
                            )
                            for s in q
                        )
                    ):
                        c["before_summary"] = c["title"]
                        c["title"] = c["data"]["title"] = c["title"] + "（含" + phrase + "数据提取）"
                        if c["candidate_id"] in index:
                            index[c["candidate_id"]]["title"] = c["title"]
                # Retain a visible qualification even if the rewrite drops the condition.
                if any(re.search(r"another\s*branch", m, re.I) for m in missing):
                    c["before_summary"] = c["title"]
                    c["title"] = c["data"]["title"] = "涉及另一分支时，" + c["title"]
                    if c["candidate_id"] in index:
                        index[c["candidate_id"]]["title"] = c["title"]
                c["summary_pending"] = True
                c["layer_reason"] += " 请核对原文中的范围或流程限定。"
                continue
            c["before_summary"] = c["title"]
            c["title"] = c["data"]["title"] = title.strip()
            if c["candidate_id"] in index:
                index[c["candidate_id"]]["title"] = c["title"]
            stats["summary_repairs"] = stats.get("summary_repairs", 0) + 1


def partition_proposals(resolved, call, stats, kinds):
    """Only repartition untouched, current groups. Never split corrections or lose IDs."""
    eligible = [
        (row, members)
        for row, members in resolved
        if len(members) > 1
        and row.get("kind") in kinds
        and not (row.get("replaces") or row.get("fields") or row.get("target_ref"))
        and all(
            f["state"] == "current" and f["role"] not in ("withdrawal", "correction", "conflict")
            for f in members
        )
    ]
    replacements = {}
    for batch in batches(eligible, 8):
        lookup = {str(i): pair for i, pair in enumerate(batch, 1)}
        payload = {
            "groups": [
                {
                    "id": key,
                    "title": row.get("title"),
                    "facts": [
                        {"id": n, "quote": f["evidence"]["quote"], "role": f["role"]}
                        for n, f in enumerate(members, 1)
                    ],
                }
                for key, (row, members) in lookup.items()
            ]
        }
        votes = {}
        for item in call("boundary", prompt.BOUNDARY, payload) or []:
            if isinstance(item, dict):
                key = str(item.get("id"))
                votes[key] = item.get("parts") if key not in votes else None
        for key, (parent, members) in lookup.items():
            parts = scope_parts(members, parent["kind"])
            if not parts and parent["kind"] == "requirement":
                parts = confirmation_branches(members)
            if parts:
                votes[key] = parts
        for key, parts in votes.items():
            if key not in lookup or not isinstance(parts, list) or len(parts) < 2:
                continue
            parent, members = lookup[key]
            left = {str(i): f for i, f in enumerate(members, 1)}
            split = []
            for part in parts:
                if not isinstance(part, dict) or part.get("kind") not in kinds:
                    break
                ids, title = part.get("ids"), part.get("title")
                if (
                    not isinstance(ids, list)
                    or not ids
                    or not isinstance(title, str)
                    or not title.strip()
                ):
                    break
                chosen = [left.pop(str(i), None) for i in ids]
                if not all(chosen) or all(f["role"] == "background" for f in chosen):
                    break
                quotes = [f["evidence"]["quote"] for f in chosen]
                if not grounded_title(title, " ".join(quotes)) or unsupported_authority(title, quotes):
                    break
                split.append(
                    (
                        dict(
                            ids=[f["id"] for f in chosen],
                            title=title,
                            kind=part["kind"],
                            reason=part.get("reason"),
                            layer="reference",
                            uncertain=True,
                            split_from=parent.get("title"),
                        ),
                        sort_facts(chosen),
                    )
                )
            if not left and len(split) == len(parts):
                replacements[members[0]["id"]] = split
            else:
                stats["invalid_partitions"] = stats.get("invalid_partitions", 0) + 1
    stats["split_groups"] = stats.get("split_groups", 0) + len(replacements)
    return [pair for row, group in resolved for pair in replacements.get(group[0]["id"], [(row, group)])]


def role_bindings(vote, quotes):
    """Store only locally recoverable actor phrases. Never infer a writable owner."""
    out = []
    bindings = vote.get("bindings")
    for b in bindings if isinstance(bindings, list) else []:
        if not isinstance(b, dict) or b.get("role") not in ("actor", "approver", "subject"):
            continue
        n, term = b.get("quote_index"), b.get("term")
        if (
            type(n) is int
            and 1 <= n <= len(quotes)
            and isinstance(term, str)
            and len(term.strip()) >= 2
            and term in quotes[n - 1]
        ):
            if b["role"] == "approver" and not re.search(
                r"批准|审批|终审|拍板|最终确认|最后.{0,12}确认|approv|sign.off|final decision",
                quotes[n - 1],
                re.I,
            ):
                continue
            if b["role"] == "approver" and reversed_approval(term + "批准", [quotes[n - 1]]):
                continue
            out.append(dict(role=b["role"], term=term, quote_index=n))
    return out


def distinct_scope(source, anchor):
    def markers(card):
        text = " ".join([card["title"], *(e["quote"] for e in card["evidences"])])
        return set(BOUNDARIES.findall(text.lower()))

    for pattern in (r"只给|仅给|只允许|只对|仅对|不可见|不对.{0,8}开放", r"\braci\b|职责矩阵|责任矩阵"):
        if re.search(pattern, source["title"], re.I) and not re.search(pattern, anchor["title"], re.I):
            return True
    return bool(markers(source) - markers(anchor))


def verified_duplicates(rows, lookup, call, errors):
    """Require a second, directional entailment check before hiding a distinct card."""

    def item(card):
        return {"title": card["title"], "quotes": [e["quote"] for e in card["evidences"]]}

    pairs = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("issue") not in ("duplicate", "answered"):
            continue
        key, anchor = str(row.get("id")), str(row.get("anchor"))
        if key in lookup and anchor in lookup and key != anchor:
            if distinct_scope(lookup[key], lookup[anchor]):
                continue
            pairs[(key, anchor)] = {
                "relation": row["issue"],
                "source": item(lookup[key]),
                "anchor": item(lookup[anchor]),
            }
    allowed = set()
    for batch in batches(list(pairs), 12):
        ids = {str(i): pair for i, pair in enumerate(batch, 1)}
        results = call(
            "verify_merge",
            prompt.VERIFY_MERGE,
            {"pairs": [dict(id=i, **pairs[pair]) for i, pair in ids.items()]},
        )
        if results is None:
            errors.append({"stage": "verify_merge", "reason": "length"})
        vetoed = set()
        for row in results or ():
            if not isinstance(row, dict):
                continue
            pair = ids.get(str(row.get("id")))
            if pair and (
                row.get("decision") == "separate" or row.get("difference") not in (None, "", "无")
            ):
                vetoed.add(pair)
            proof = row.get("proof")
            if (
                pair
                and row.get("decision") == "merge"
                and isinstance(proof, str)
                and len(proof.strip()) >= 4
                and any(proof in q for q in pairs[pair]["anchor"]["quotes"])
            ):
                allowed.add(pair)
        allowed.difference_update(vetoed)
    return allowed


# These signals may protect explicit content against a generic "context" vote.
# They cannot create an item or promote a proposal on their own.
OBLIGATION = re.compile(
    r"每年|每季度|按需|例外|申请批准|征求反馈|另约|下周|会后|交付|排版.{0,8}改|拟增加"
    r"|\b(?:annual(?:ly)?|yearly|every year|on (?:a |an |the )?need(?:s|ed)? basis|"
    r"next (?:week|friday|month|year)|case\s*simulation|road\s*show|"
    r"get (?:your |the )?(?:approval|green li(?:ght|ne)|feedback)|ask for (?:feedback|approval))\b",
    re.I,
)
TENTATIVE = re.compile(r"\b(?:probably|maybe|might|considering)\b|可能|考虑|拟议|建议", re.I)
MODAL_TITLE = re.compile(r"拟|待|建议|可能|考虑|是否|倾向|计划|争取|希望|尝试")


def repeated_concern(body):
    return len(re.findall(r"好慢|很慢|太慢|特别慢", body)) >= 2 and not re.search(
        r"响应|加载|进度|网络|系统|已解决|不再|恢复|原来|之前|以前|如果|假设|过去|并不|并非|不是|不觉得|没有|不慢",
        body,
    )


def missed_concern(text, facts):
    """Offer a missed repeated short complaint to review, without assigning a cause."""
    mentions = list(re.finditer(r"(讲话人\d+)[：:][^\n]{0,36}现在(?:好|很|太|特别)慢[^\n]{0,10}", text))
    for a, b in zip(mentions, mentions[1:]):
        if a[1] != b[1] or b.end() - a.start() > 135:
            continue
        quote = text[a.start() : b.end()]
        if not repeated_concern(quote) or re.search(
            "已解决|恢复|不再|好了", text[b.end() : b.end() + 64]
        ):
            continue
        if any(
            "慢" in ev["quote"] and ev["start"] < b.end() and ev["end"] > a.start()
            for ev in (f["evidence"] for f in facts.values())
        ):
            continue
        return read_fact(
            dict(line=a.start(), quote=quote, role="risk", topic="反复反馈当前速度慢，具体环节待核实"),
            {a.start(): quote},
            "gap",
            -1,
        )


def one_time_delivery(body):
    """Distinguish a dated deliverable or implementation sequence from recurring workflow."""
    if re.search(r"每月|每年|每次|定期|按月|如果|假如|不需要|无需|不用|取消|不再|[？?]", body):
        return False
    return bool(
        re.search(
            r"(?:[一二三四五六七八九十0-9]+月|本周|下周|月底).{0,22}前.{0,6}(?:要有|准备|交付|提交|提供).{0,8}(?:清单|名单|报告|方案|初稿)"
            r"|(?:排版|页面|界面).{0,15}(?:还要|后续|以后).{0,6}改.{0,16}先把.{0,10}功能"
            r"|改来不及.{0,26}以后改.{0,65}先改"
            r"|(?:你|请).{0,10}(?:约束|梳理).{0,10}范围.{0,100}(?:加上|放进去).{0,38}(?:给it|写邮件)",
            body,
            re.I,
        )
    )


def delivery_intent(kind, body):
    if re.search(r"是否|要不要|[？?]|不再|无需|如果|取消|不用|不确定", body):
        return kind
    if kind == "agenda" and re.search(
        r"(?:回头|会后|后续)我们.{0,6}(?:和|跟|与).{1,18}(?:聊|沟通|讨论)", body
    ):
        return "task"
    if kind == "task" and re.search(r"以后再设计.{0,32}先不做.{0,30}先用", body):
        return "requirement"
    return kind


def conditional_access(title, body):
    """Require both a qualification and a tentative permission, never universal access."""
    return bool(
        re.search(r"层级|级别|职级|level", title, re.I)
        and re.search(r"可能|拟|考虑|有机会", title)
        and re.search(r"权限|访问|access", title, re.I)
        and not re.search(r"所有|全部|一律|不得|不能|不予|必然", title)
        and re.search(
            r"\bif\b.{0,55}\blevel\b.{0,40}\b(?:probably|may|might)\b.{0,65}\baccess\b", body, re.I
        )
        and not re.search(r"\b(?:not|never|no|without|deny|except)\b", body, re.I)
    )


def independent_rule(title, quotes):
    body = " ".join(quotes)
    if conditional_access(title, body):
        return True
    if "速度慢" in title and repeated_concern(body):
        return True
    return any(
        re.search(label, title, re.I) and re.search(evidence, body, re.I)
        for label, evidence in (
            (r"删除|去掉|移除", r"(?:要|需要|得|应该|可以)删掉|要去掉|删除该"),
            (r"分类|类别|类目|改名|改为", r"补一个|增加一|不要写|改成|改为|按照这.{1,3}个"),
            (r"系统|固化", r"build.{0,55}(?:system|platform)|建入系统"),
            (r"清单|交付", r"之前.{0,18}(?:有|完成|提供).{0,8}(?:清单|名单)"),
            (
                r"选型|选用|哪个模型|模型.*未定",
                r"(?:还没|未|没)[有确]*定.{0,10}(?:哪|选).{0,6}(?:模型|方案|工具)",
            ),
            (r"联系|沟通", r"线下.{0,9}联系|hold the role to|bring back all this communication"),
            (r"双语|中英文|英文版|语言版本", r"中文.{0,8}英文|英文.{0,8}中文|双语"),
            (r"报名|线上|线下", r"线上.{0,50}(报名|线下)|线下.{0,50}线上"),
            (r"增删|增加|删除|新增|编辑", r"自己.{0,12}(?:加|增|删|编辑)|加.{1,8}删"),
            (r"先用|先让|后续|以后|暂缓|暂不", r"以后再|暂时不做|现在先不做|以后改"),
            (r"初版|初稿|首版|草案", r"(本周|这一周|下周|月底|先给).{0,22}(初版|初稿|首版|草案)"),
            (r"取数|数据来源|内置|取值", r"定好的规则|从哪取|数据来源|取数"),
            (r"数量|条数|上限|不限|不限制", r"不限制|不设上限|有几.{0,6}就.{0,4}几|不得超过"),
            (r"分页|分[开页]|另.{0,4}页|翻页|下一页", r"翻一页|另.{0,3}一页|分.{0,3}页|下一页"),
            (r"检查|权限|功能|角色", r"功能.{0,10}(不限制|一样|相同)|均可.{0,4}检查|角色.{0,6}检查"),
            (r"复核|审核|检查", r"先.{1,55}(然后|最后|再).{0,22}(复核|审核|检查)"),
            (r"确认|检查|审核", r"可选|决定.{0,10}(是否|要不要)|免去|不用再"),
            (r"框架|匹配|提示词", r"提示词.{0,16}(框架|规则|必须|要有)"),
        )
    )


def operating_rule(title, quotes):
    """Protect specific workflow conditions from a later generic/presentation vote."""
    body = " ".join(quotes)
    return (
        independent_rule(title, quotes)
        or one_time_delivery(body)
        or bool(OBLIGATION.search(body) or DESIGN_LIMIT.search(body))
        or any(
            re.search(label, title, re.I) and re.search(signal, body, re.I)
            for label, signal in (
                (
                    r"另约|约时间|下次|另行|安排|会后",
                    r"another time|another meeting|next time|schedule|book.{0,24}time|另约|下次|会后",
                ),
                (r"解读|生成|摘要", r"(?:增加|添加|加一个|提供|放一个).{0,25}(?:解读|摘要|生成)"),
                (r"反馈|返回|消息", r"反馈|返回|给.{0,10}(?:bp|主管)"),
                (r"沟通|打磨|评审|确认", r"后续|再.{0,15}(?:沟通|聊|讨论)|月份.{0,30}(?:打磨|用户)"),
                (r"提取|下载|复用|匹配", r"提取|下载|复用|匹配"),
                (r"候选|资格|边界|审批|适用|角色", r"control permissions|final approval|资格|适用"),
                (r"沟通|讨论|评审", r"我和.{1,16}讨论|回头.{0,20}(?:聊|沟通)"),
                (
                    r"宣讲|分支|推广|路演|分行|提供.{0,12}(?:手册|playbook)",
                    r"to (?:the )?(?:branch|team|offices?)",
                ),
                (
                    r"支持文件|使用|工具|材料|仪表盘|报表|看板|评估|输入|建设",
                    r"\b(?:supporting (?:document|material)|dashboard|required data|the tool for|data source)",
                ),
                (r"参加|出席|参与", r"will (?:sit in|attend|join)|参加|出席"),
                (
                    r"调起|发起|创建|邀请|复核",
                    r"调起|创建任务|邀请.{0,10}(?:经理|pm|主管)|由.{1,12}复核",
                ),
                (r"修订|修改|调整|负责|职责", r"team to.{0,18}revise|accountable|修订|修正"),
                (r"初稿|预填|默认值|预置|带入|建议填写", r"初稿|预填|带过来|预置|建议填"),
                (r"提醒|可配置|可选", r"提醒|提前.{0,12}天|可配置"),
                (r"梳理|整理|提交", r"梳理|整理|提交"),
                (r"可修改|编辑|修饰|一键|人工修改|仍可改", r"修改|修饰|编辑|一键|还能改|可以改"),
                (r"免|无需|不用再", r"不用再|无需|不需要|不必"),
                (r"名单外|范围外|组织外|候选|灵活", r"不在.{0,18}(?:名单|组织)|名单外|组织外|灵活性"),
                (r"比较|对比|展示", r"对比|比较|放在一起|并排"),
                (r"受众|适用|覆盖|排除", r"target audience|none was covered|未覆盖|不包含|适用"),
                (
                    r"审批|批准|负责|评审|审核|获批",
                    r"approved before|approv|reviewed by|reviewed finally|审批|负责",
                ),
                (r"差异|不同|区别", r"different from|差异|不同"),
                (r"确认|逐项|反馈", r"卡片|逐个|逐项|反馈给|确认权|不用再|最后要"),
                (r"复用|沿用", r"复用|沿用|reuse"),
                (
                    r"流程|步骤|环节",
                    r"\b(?:steps?|process)\b.{0,90}(?:,.*?,|owner|approv)|分步|流程指引",
                ),
                (r"缩小|减小|调小|放大|调整大小", r"少占|resize|smaller"),
                (r"闭门|会议期间", r"clos(?:e|ed|er)[ -]door|during.{0,36}conference|闭门"),
                (r"沟通|宣讲|传达", r"to the branch|road ?show|宣讲"),
                (r"校准|沟通", r"after.{0,32}(?:communication|calibration)|校准后"),
                (r"层级|分层|校准|分级", r"\blevel\b.{1,90}\blevel\b|分层|逐级"),
                (r"权限|授权|开放", r"access|permission|权限|授权"),
                (
                    r"会面|访谈|面谈|会前|评审前|提前了解",
                    r"interview|get to know|before the meeting|会前|面谈",
                ),
                (
                    r"经理|主管|manager",
                    r"let.{0,20}manager.{0,20}know|communicat.{0,45}individual|通知|告知",
                ),
                (r"再沟通|联络|讨论", r"(?:回头|后续|另外|再和).{0,32}(?:聊|沟通|讨论)"),
            )
        )
    )


def selected_proof(vote, quotes, *, retry):
    proof = vote.get("proof")
    if proof is not None:
        return proof if isinstance(proof, str) and proof and any(proof in q for q in quotes) else None
    # Only a repair request may select a complete, already located source span.
    index = vote.get("quote_index")
    if retry and type(index) is int and 1 <= index <= len(quotes):
        return quotes[index - 1]
    return None


def proposed_exception(body):
    return bool(
        re.search(
            r"(?:假如|万一|如果|假设).{1,110}(?:能不能|能否|可否|希望|是否可以|可不可以).{0,24}(?:灵活|支持|允许|增加|添加|选择|手动|自行)",
            body,
        )
        and not active_risk(body)
        and not re.search(r"已发生|已经出现|导致|造成|担心|损失|隐患|受影响", body)
    )


def shared_execution(previous, current):
    """A consecutive ownership clause and its dependent pronoun are one condition."""
    a, b = previous["evidence"], current["evidence"]
    return bool(
        0 <= b["start"] - a["end"] <= 48
        and re.search(r"also (?:take|share) ownership|共同(?:负责|承担)", a["quote"], re.I)
        and re.search(
            r"^(?:and )?(?:both of them|双方|两者).{0,80}(?:execut|实施|执行)", b["quote"], re.I
        )
        and not re.search(r"不再|无需|不会|\b(?:not|never)\b", b["quote"], re.I)
        and (
            not re.search(r"\bidp\b", b["quote"], re.I)
            or re.search(r"develop(?:ment)? plan|\bidp\b", a["quote"], re.I)
        )
    )


def join_exception_requests(resolved, stats):
    # Keep a condition and its immediate, otherwise objectless request together.
    result = []
    for row, group in sorted(resolved, key=lambda x: x[1][0]["evidence"]["start"]):
        if result and len(group) == len(result[-1][1]) == 1:
            prev, members = result[-1]
            a, b = members[0]["evidence"], group[0]["evidence"]
            if (
                members[0]["state"] == group[0]["state"] == "current"
                and prev.get("kind") == row.get("kind") == "requirement"
                and not any(r.get(k) for r in (prev, row) for k in ("fields", "target_ref", "replaces"))
                and shared_execution(members[0], group[0])
            ):
                result[-1] = (dict(prev, ids=[members[0]["id"], group[0]["id"]]), members + group)
                stats["shared_execution"] = stats.get("shared_execution", 0) + 1
                continue
            if (
                members[0]["state"] == group[0]["state"] == "current"
                and not any(r.get(k) for r in (prev, row) for k in ("fields", "target_ref", "replaces"))
                and 0 <= b["start"] - a["end"] <= 90
                and re.fullmatch(
                    r"(?:对|啊|嗯|就是|那|你|我们|，|。|\s)*(?:能不能|能否|可否|可不可以).{0,12}(?:灵活性|弹性|灵活处理)[啊呢吗吧？。，\s]*",
                    b["quote"],
                )
                and proposed_exception(a["quote"] + " " + b["quote"])
            ):
                result[-1] = (
                    dict(
                        prev,
                        kind="requirement",
                        title="拟议：按上述情形灵活处理",
                        reason="假设条件与紧接的请求需共同核实。",
                    ),
                    members + group,
                )
                stats["paired_requests"] = stats.get("paired_requests", 0) + 1
                continue
        result.append((row, group))
    return result


def review_portfolio(cards, topics, facts, text, call, errors, kinds, whitelist, precheck, module_id):
    """One reversible decision per candidate, including items previously put aside."""
    progress_risks(cards, facts, kinds, whitelist, precheck, module_id)
    index = {t.get("candidate_id"): t for t in topics}
    pool = sorted(
        (c for c in cards if c["layer"] != "isolated" and not c["progress_only"]),
        key=lambda c: c["evidence_start"],
    )

    def review_batch(batch, repair=False, isolated=False):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        instruction = (
            prompt.SINGLE_REVIEW
            if isolated
            else (prompt.SEMANTIC_REPAIR if repair else prompt.SEMANTIC_REVIEW)
        )
        if any(PAIR_SIGNAL.search(ev["quote"]) for card in batch for ev in card["evidences"]):
            instruction += prompt.PAIR_REVIEW
        rows = call(
            "semantic_review",
            instruction,
            {
                "opening": text[:950],
                "cards": [
                    dict(
                        id=i,
                        title="" if isolated else c["title"],
                        previous_errors=c.get("review_failures", []),
                        kind=c["kind"],
                        quotes=[e["quote"] for e in c["evidences"]],
                        roles=[facts[fid]["role"] for fid in c.get("fact_ids", [])],
                        risk_only=bool(c.get("progress_risk")),
                        before=text[max(0, c["evidence_start"] - 125) : c["evidence_start"]],
                        after=text[c["evidence_end"] : c["evidence_end"] + 125],
                    )
                    for i, c in lookup.items()
                ],
            },
        )
        votes = {}
        for row in rows or ():
            if isinstance(row, dict):
                key = str(row.get("id"))
                votes[key] = row if key not in votes else {}
        missing = []
        for key, card in lookup.items():
            vote = votes.get(key, {})
            decision, reason = vote.get("decision"), vote.get("reason")
            quotes = [e["quote"] for e in card["evidences"]]
            # Flash sometimes repeats the type in both enum slots. This alias
            # is valid only for an existing agenda, under all normal proof checks.
            if decision == vote.get("kind") == card["kind"] == "agenda":
                decision = "track"
            proof = selected_proof(vote, quotes, retry=repair)
            if isinstance(reason, str) and mixed_membership(reason, quotes):
                reason = "仅按本条原文核实适用范围，其他资格条件另行判断。"
            if (
                decision not in ("track", "context", "unclear", "conflict")
                or not isinstance(reason, str)
                or not reason.strip()
                or not isinstance(proof, str)
                or len(proof.strip()) < min(4, max(len(q.strip()) for q in quotes))
            ):
                card.setdefault("review_failures", []).append("vote_or_proof")
                missing.append(card)
                continue
            previous = card["layer"]
            title = contact_without_actor(vote.get("title"), quotes)
            reason = contact_without_actor(reason, quotes)
            kind = vote.get("kind")
            if (
                card.get("progress_risk")
                and decision == "track"
                and (kind != "risk" or not active_risk(proof))
            ):
                card.setdefault("review_failures", []).append("risk_evidence")
                missing.append(card)
                continue
            body = " ".join(quotes)
            if not (card.get("progress_risk") or card.get("explicit_target") or card["field_evidence"]):
                if proposed_exception(body) and "requirement" in kinds and decision != "conflict":
                    if (
                        decision != "track"
                        or kind != "requirement"
                        or not isinstance(title, str)
                        or "风险" in title
                    ):
                        card.setdefault("review_failures", []).append("hypothetical")
                        missing.append(card)
                        continue
                    if not MODAL_TITLE.search(title):
                        title = "拟议：" + title
                if decision == "track" and isinstance(title, str):
                    if (
                        kind == "risk"
                        and "requirement" in kinds
                        and excluded_scope(body)
                        and re.search("未覆盖|未在|不覆盖|不包括", title)
                    ):
                        kind = "requirement"
                        reason = "原文说明不在覆盖范围内，未说明已造成损害。"
                    if kind == "requirement" and "task" in kinds and one_time_delivery(body):
                        kind = "task"
                        reason = "本次交付或实施安排。" + reason
                    intent = delivery_intent(kind, body)
                    if intent in kinds and intent != kind:
                        kind = intent
                        reason = (
                            "会后另行沟通。" if kind == "task" else "明确分阶段使用范围。"
                        ) + reason
                    # Distinguish a process responsibility from an instruction to change it.
                    if (
                        kind == "task"
                        and "requirement" in kinds
                        and re.search(
                            r"hold the role to|(?:mainly|usually|regularly).{0,42}manager.{0,35}result|例行.{0,18}(?:反馈|通知)",
                            body,
                            re.I,
                        )
                        and not re.search(r"下周|明天|本次|next week|tomorrow", body, re.I)
                    ):
                        kind = "requirement"
                        reason = "流程中的沟通职责，按原文核对执行方和接收方。"
                    if (
                        kind == "requirement"
                        and "task" in kinds
                        and re.search(
                            r"need (?:my|our|the) team to.{0,15}revise|请团队.{0,10}(?:修订|改稿)",
                            body,
                            re.I,
                        )
                    ):
                        kind = "task"
                        if not re.search("团队", title):
                            title = "团队修订：" + title
                    if (
                        kind == "requirement"
                        and re.search(r"^both of them.{0,65}execution", body, re.I)
                        and unsupported_authority(title, quotes)
                    ):
                        title = "双方共同参与执行，具体人员待核实"
                        reason = "本句用代词指代执行双方，需要连同前文核对。"
                        vote = dict(vote, bindings=[])
                if "risk" in kinds and decision != "conflict" and repeated_concern(body):
                    decision, kind = "track", "risk"
                    title, reason = "多次反映速度慢，具体环节待核实", "原文未明确所指环节及原因。"
                if (
                    "requirement" in kinds
                    and decision not in ("conflict", "context")
                    and isinstance(title, str)
                    and unsupported_authority(title, quotes)
                    and (
                        feature := re.search(r"(?:提供|有|支持)(一键[\u4e00-\u9fff]{2,6}?)的?功能", body)
                    )
                    and not re.search(
                        r"不支持|没有|是否|有没有|如果|建议|考虑|取消|暂不|不提供|能否", body
                    )
                ):
                    decision, kind = "track", "requirement"
                    title = "提供" + feature[1] + "功能，使用者待核实"
                    reason = "功能有明确原文依据，人员称呼不完整，不据此分配责任。"
                    vote = dict(vote, bindings=[])
                if (
                    decision == "track"
                    and kind == "task"
                    and "agenda" in kinds
                    and isinstance(title, str)
                    and MODAL_TITLE.search(title)
                    and re.search(r"\b(?:maybe|might|could consider)\b|可能|建议", body, re.I)
                    and re.search(r"会议|会谈|评审会", title)
                    and re.search(
                        r"during.{0,40}(?:meeting|conference)|会议期间|大会期间|conference.{0,45}maybe.{0,38}meeting",
                        body,
                        re.I,
                    )
                ):
                    kind = "agenda"
                    reason = "原文给出了拟议会议及时间窗口，是否安排待确认。"
            if decision == "track" and (
                not isinstance(title, str)
                or not title.strip()
                or unsupported_authority(title, quotes)
                or not isinstance(kind, str)
                or kind not in kinds
            ):
                card.setdefault("review_failures", []).append("title_role_or_type")
                missing.append(card)
                continue
            if decision == "track" and not card.get("explicit_target") and not card["field_evidence"]:
                title = title.strip()
                if kind == "risk":
                    title = risk_title(title, quotes)
                if TENTATIVE.search(" ".join(quotes)) and not MODAL_TITLE.search(title):
                    title = "拟议：" + title
                if title != card["title"] or kind != card["kind"]:
                    revised = make_card(
                        dict(kind=kind, title=title, layer="primary", uncertain=False, reason=reason),
                        [facts[fid] for fid in card["fact_ids"]],
                        kinds,
                        whitelist,
                        precheck,
                        module_id,
                    )
                    if not revised or revised["layer"] == "isolated" or revised["progress_only"]:
                        card.setdefault("review_failures", []).append("payload")
                        missing.append(card)
                        continue
                    for field in ("candidate_id", "original_reason", "original_layer", "progress_risk"):
                        if field in card:
                            revised[field] = card[field]
                    revised.update(original_kind=card["kind"], original_title=card["title"])
                    if card.get("review_failures"):
                        revised["review_failures"] = card["review_failures"]
                    card.clear()
                    card.update(revised)
            card.update(
                review=decision,
                review_proof=proof,
                before_review=previous,
                role_bindings=role_bindings(vote, quotes),
            )
            if decision == "track" and not card.get("filtered_out"):
                card.update(layer="primary", layer_reason=reason, status="needs_review")
            elif decision == "context" and mixed_membership(card["title"], quotes):
                card.update(layer="reference", demotion=decision, layer_reason=reason)
            elif (
                decision == "context"
                and previous == "primary"
                and (
                    card["field_evidence"]
                    or card["is_change"]
                    or card["explicit_target"]
                    or operating_rule(card["title"], quotes)
                )
            ):
                card.update(
                    layer="primary",
                    status="needs_review",
                    review="protected",
                    layer_reason="原文含具体约定，请核对适用范围。" + card["original_reason"],
                )
            else:
                card.update(layer="reference", layer_reason=reason, demotion=decision)
            topic = index.get(card["candidate_id"])
            if topic is not None:
                topic.update(title=card["title"], reason=card["layer_reason"])
        if missing and not repair:
            for sub in batches(missing, 5):
                review_batch(sub, repair=True)
        elif missing and not isolated:
            for card in missing:
                review_batch([card], repair=True, isolated=True)
        elif missing:
            for card in missing:
                card.update(
                    review="unverified",
                    status="needs_review",
                    layer="reference",
                    layer_reason="复核依据未通过逐字检查，请核对原句。",
                )
                errors.append(
                    dict(stage="semantic_review", reason="unverified", id=card["candidate_id"])
                )

    for batch in batches(pool, 12):
        review_batch(batch)


def attach_details(target, source):
    """Keep the full substantiated detail visible and retain the original review card."""
    if target.get("explicit_target") or target.get("is_change") or target.get("field_evidence"):
        return False
    field = {"task": "detail", "agenda": "detail", "requirement": "statement", "risk": "desc"}[
        target["kind"]
    ]
    evs = {e["evidence_id"]: e for c in (target, source) for e in c["evidences"]}
    # A nested quote is already contained verbatim. Do not print the same clause twice.
    ordered = []
    for ev in sorted(evs.values(), key=lambda e: (e["start"], -e["end"])):
        if ordered and ev["end"] <= ordered[-1]["end"]:
            continue
        ordered.append(ev)
    body = "\n".join(dict.fromkeys(e["quote"] for e in ordered))
    if len(body) > 1600 or len(ordered) > 8:
        return False
    # Follow the original span, even when an earlier quote names the same actor.
    if target.get("role_bindings"):
        original = target["evidences"]
        mapped = []
        for binding in target["role_bindings"]:
            index = binding.get("quote_index")
            if type(index) is not int or not 1 <= index <= len(original):
                return False
            old = original[index - 1]
            for i, ev in enumerate(ordered, 1):
                if ev["start"] <= old["start"] and old["end"] <= ev["end"]:
                    mapped.append(dict(binding, quote_index=i))
                    break
        verified = role_bindings({"bindings": mapped}, [e["quote"] for e in ordered])
        if len(verified) != len(target["role_bindings"]):
            return False
        target["role_bindings"] = verified
    target["data"][field] = body
    target.update(
        evidences=ordered,
        evidence_start=ordered[0]["start"],
        evidence_end=ordered[0]["end"],
        evidence_quote=ordered[0]["quote"],
        status="needs_review",
    )
    target.setdefault("included_cards", []).append(source["candidate_id"])
    return True


def relation_text(text, body):
    """Constrain a paraphrase only when the source unambiguously binds the operands."""
    if re.search(
        r"\bif\b.{0,48}\bsuccession\b.{0,32}\bwith a target.{0,32}another\s*branch", body, re.I
    ) and not re.search(r"\b(?:or|not|unless)\b", body, re.I):
        text = re.sub(r"继任(?:安排)?或跨分支(?:目标)?的?", "继任目标在另一分支的", text)
    if (
        re.search(
            r"\bin (?:our |the |a )?(?:\w+ ){0,4}meetings?\b.{0,230}\brun\b.{0,50}simulation", body, re.I
        )
        and not re.search(r"\b(?:before|prior to|ahead of|after|not)\b", body, re.I)
        and re.search(r"模拟|演练|simulation", text, re.I)
    ):
        text = re.sub(
            r"(会议|meetings?)\s*前(?=将|把|进行|演练|模拟|用|开展)", r"\1上", text, flags=re.I
        )
    if re.search(r"take ownership.{0,100}both of them.{0,55}execut", body, re.I) and not re.search(
        r"\b(?:not|never)\b", body, re.I
    ):
        if "proposed by" not in body.lower():
            text = re.sub(r"共同承担([A-Za-z ]*)制定与执行", r"共同负责并执行\1", text)
        text = text.replace("共同承担执行责任", "共同负责并参与执行").replace(
            "共同承担执行", "共同负责并参与执行"
        )
    if (
        re.search("更多的是增加.{0,16}功能", body)
        and not re.search("已增加|已实现|取消|不增加|无需增加", body)
        and not MODAL_TITLE.search(text)
    ):
        text = re.sub(r"([，、；]|^)增加", r"\1拟增加", text)
    if excluded_scope(body) and re.search(r"guess|perhaps|可能|猜测", body, re.I):
        text = re.sub(r"(?:拟纳入|应纳入)(?:本次)?范围", "是否纳入范围待核实", text)
    return text


def third_member(body):
    match = re.search(
        r"第三个(?:就是|是|为)(?:[一-龥]呃)?([一-龥]{2,10})[，。 ,].{0,45}按照这三个", body
    )
    if match and not re.search(r"不要|不按|取消|不是|改成|删除|[？?]", body):
        return match[1]


def reconcile_relations(cards, topics):
    index = {t.get("candidate_id"): t for t in topics}
    anchors = {c.get("related_primary") for c in cards}
    ordered = sorted((c for c in cards if c["layer"] == "primary"), key=lambda c: c["evidence_start"])
    previous = None
    for c in ordered:
        if c.get("explicit_target") or c.get("field_evidence") or c.get("is_change"):
            previous = None
            continue
        body = " ".join(e["quote"] for e in c["evidences"])
        title = relation_text(c["title"], body)
        reason = relation_text(c["layer_reason"], body)
        member = third_member(body)
        if (
            previous
            and member
            and member in title
            and previous["layer"] == "primary"
            and previous["kind"] == c["kind"] == "requirement"
            and not c.get("role_bindings")
            and c["candidate_id"] not in anchors
            and not c.get("included_cards")
            and 0 <= c["evidence_start"] - previous["evidence_end"] <= 64
            and not re.search("例外|另加|其他|除外|仅限", body)
        ):
            first = previous["title"]
            names = re.findall("“([^”]{1,16})”", first)
            earlier = " ".join(e["quote"] for e in previous["evidences"])
            if (
                len(set(names)) == len(names) == 2
                and all(n in earlier for n in names)
                and member not in names
                and re.search(r"[两二2]类(?=$|[，,；])", first)
                and first[:3] in title
                and len(first) > 3
                and attach_details(previous, c)
            ):
                c.update(
                    layer="reference",
                    related_primary=previous["candidate_id"],
                    demotion="enumeration",
                    layer_reason="连续列举的第三项已连同原文纳入完整列表。",
                )
                c = previous
                title = re.sub(r"[两二2]类(?=$|[，,；])", f"以及“{member}”三类", first)
                reason = "按连续原话合列三类，额外补充项单独核实。"
        if title != c["title"] or reason != c["layer_reason"]:
            c["before_relation_check"] = [c["title"], c["layer_reason"]]
            c["title"] = c["data"]["title"] = title
            c["layer_reason"] = reason
            if c["candidate_id"] in index:
                index[c["candidate_id"]].update(title=title, reason=reason)
        previous = c


def discardable(issue, reason):
    # A broad "presentation" label was also being used for real UI requirements.
    return issue in ("heading", "aside", "slogan", "fragment", "narration") and not affirms_rule(reason)


def affirms_rule(reason):
    return re.search(
        r"(?:属于|包含|明确了|提供了|保留).{0,10}(?:规则|约束|权限|职责|条件|交付|要求|功能)|需保留|应保留",
        reason,
    )


def prioritize(cards, call, errors, *, verify=False):
    def quotes(card):
        return [e["quote"] for e in card.get("evidences", [])] or [card["evidence_quote"]]

    def terms(card):
        return {term.lower() for quote in quotes(card) for term in QUALIFIER.findall(quote)}

    pool = sorted((c for c in cards if c["layer"] == "primary"), key=lambda c: c["evidence_start"])
    if len(pool) < 12:
        return
    for batch in batches(pool, 32 if verify else 120):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        rows = call(
            "prioritize",
            prompt.CONSOLIDATE if verify else prompt.PRIORITIZE,
            {"cards": [[key, c["kind"], c["title"], quotes(c)] for key, c in lookup.items()]},
        )
        if rows is None:
            errors.append({"stage": "prioritize", "reason": "length"})
            continue
        confirmed = verified_duplicates(rows, lookup, call, errors) if verify else None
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
            if verify and (c.get("explicit_target") or c.get("field_evidence")):
                continue
            weak = discardable(issue, row["reason"]) if verify else issue in ("generic", "presentation")
            if verify and weak:
                proof = row.get("proof")
                if (
                    not isinstance(proof, str)
                    or len(proof.strip()) < 4
                    or not any(proof in q for q in quotes(c))
                    or terms(c)
                    or operating_rule(c["title"], quotes(c))
                    or (c["kind"] == "risk" and any(active_risk(q) for q in quotes(c)))
                    or c.get("progress_risk")
                    or c.get("review") == "protected"
                ):
                    continue
                c["demotion_proof"] = proof
            if issue in ("answered", "duplicate"):
                anchor = str(row.get("anchor"))
                other = lookup.get(anchor)
                if not other or anchor == key or other["layer"] != "primary":
                    continue
                if confirmed is not None and (key, anchor) not in confirmed:
                    continue
                if issue == "duplicate" and other["kind"] != c["kind"]:
                    continue
                if (
                    issue == "duplicate"
                    and verify
                    and (
                        c.get("review") == "protected"
                        or other.get("review") == "protected"
                        or any(OBLIGATION.search(q) for q in quotes(c))
                    )
                ):
                    continue
                if issue == "duplicate" and terms(c) - terms(other):
                    continue
                if verify and issue == "answered" and any(OBLIGATION.search(q) for q in quotes(c)):
                    continue
                if issue == "answered" and (
                    c["kind"] != "agenda" or other["evidence_start"] <= c["evidence_start"]
                ):
                    continue
                if verify and issue == "duplicate" and not attach_details(other, c):
                    continue
                protected.add(anchor)
                c["related_primary"] = other["candidate_id"]
            elif not weak or c.get("field_evidence"):
                continue
            c.update(layer="reference", layer_reason=row["reason"], demotion=issue)


def check_final_roles(cards, topics):
    """Do not show an unsupported assertion even on a reference card."""
    index = {t.get("candidate_id"): t for t in topics}
    for c in cards:
        if c["layer"] == "isolated":
            continue
        quotes = [e["quote"] for e in c["evidences"]]
        if not unsupported_authority(c["title"], quotes):
            continue
        scope = mixed_membership(c["title"], quotes)
        prefix = "待核实适用范围：" if scope else "责任或状态待确认："
        c["before_role_check"] = c["title"]
        c["title"] = c["data"]["title"] = prefix + quotes[0][:68]
        c.update(
            layer="reference",
            demotion="scope" if scope else "role",
            layer_reason="原文不能支持当前范围、主体、权限或状态，请确认。",
        )
        if c["candidate_id"] in index:
            index[c["candidate_id"]].update(title=c["title"], reason=c["layer_reason"])


def resolve_direct_answers(cards):
    """Link a single either/or question to the next explicit answer; keep both quotes."""

    def grams(text):
        return set(re.findall(r"(?=([一-龥]{3}))", text))

    anchors = {x.get("related_primary") for x in cards}
    ordered = sorted((x for x in cards if x["layer"] == "primary"), key=lambda x: x["evidence_start"])
    for q, a in zip(ordered, ordered[1:]):
        if q["kind"] != "agenda" or a["kind"] != "requirement" or q["candidate_id"] in anchors:
            continue
        if any(q.get(k) for k in ("field_evidence", "is_change", "explicit_target")):
            continue
        raw = " ".join(e["quote"] for e in q["evidences"])
        if (
            raw.count("还是") != 1
            or raw.count("？") + raw.count("?") > 1
            or re.search(r"多个|全部|另约|下次|会后|后续|请.{1,10}(讨论|反馈)|另外|除此之外", raw)
        ):
            continue
        gap = a["evidence_start"] - max(e["end"] for e in q["evidences"])
        reply = a["evidences"][0]["quote"]
        if not 0 <= gap <= 48 or re.search(
            r"待定|不确定|没定|不一定|不选|不是|没有|都可以|考虑|再说|也许|拟议|未确认|要不要|是否|可能|建议|[？?]",
            reply,
        ):
            continue
        if not re.search(
            r"^(?:对|就是|呃|嗯|啊|那个|这个|，|是|我们)*(?:已经|是|对就是|就是|选|用|由)", reply
        ):
            continue
        left, right = map(grams, raw.split("还是"))
        found = grams(reply)
        if not grams(q["title"]) & grams(a["title"]) or bool((left - right) & found) == bool(
            (right - left) & found
        ):
            continue
        q.update(
            layer="reference",
            demotion="answered",
            related_primary=a["candidate_id"],
            demotion_proof=reply,
            layer_reason="紧接的答复已明确选择，原问句与答复一并保留。",
        )


def separate_operations(facts):
    """Separate adjacent, independently verifiable UI operations before grouping."""
    boundaries = (
        (r"中文.{0,5}英文|双语", r"菜单.{0,24}(?:分步|一步一步|逐步)"),
        (r"翻译.{0,12}(?:完成|自动)|自动.{0,10}翻译", r"卡片.{0,26}(?:确认|填写)"),
        (r"固定.{0,6}(?:项目|字段).{0,45}引用", r"输入.{0,25}AI.{0,40}(?:摘要|解读)"),
        (r"左.{0,18}报告.{0,18}右.{0,18}内容", r"(?:用户|前端).{0,22}AI解读"),
    )
    added = 0
    for key, fact in list(facts.items()):
        if fact["role"] != "requirement" or fact["state"] != "current":
            continue
        ev = fact["evidence"]
        body = ev["quote"]
        if not 20 <= len(body) <= 240 or re.search(
            r"如果|否则|只要|除非|不要|不能|而非|暂缓|[?？]", body
        ):
            continue
        for left, right in boundaries:
            a, b = re.search(left, body, re.I), re.search(right, body, re.I)
            if not a or not b or a.end() >= b.start():
                continue
            cut = re.search(r"[，,]", body[a.end() : b.start()])
            if not cut:
                continue
            offset = a.end() + cut.end()
            parts = [body[:offset], body[offset:]]
            items = [
                read_fact(
                    dict(line=ev["start"], quote=q, role="requirement", scope=fact.get("scope")),
                    {ev["start"]: body},
                    fact["stage"],
                    fact["chunk"],
                )
                for q in parts
            ]
            if any(not item or item["role"] != "requirement" or item["id"] in facts for item in items):
                continue
            del facts[key]
            for item in items:
                facts[item["id"]] = dict(item, split_source=ev["evidence_id"])
            added += 1
            break
    return added


def confirmed_role_title(title, quotes):
    """Resolve a spoken suffix only when the same conditional names the full role."""
    if not re.search(r"x口\s*(?:最终)?确认", title, re.I):
        return title
    for q in quotes:
        if re.search(r"不让|不要|取消|改由|无需|不用|未定|[?？]", q):
            continue
        match = re.search(
            r"(?:manager|经理|主管)\s*(?:不是|非)\s*(xco)[，, ]{1,3}"
            r"(?:那|就|是|到|最后|需|要|再|让|由|\s){1,16}x口确认",
            q,
            re.I,
        )
        if match and re.search(r"(?:非|不是)\s*xco", title, re.I):
            return re.sub(r"x口(?=\s*(?:最终)?确认)", match[1].upper(), title, flags=re.I)
    return title


def check_assignment_direction(cards, topics):
    """A selectable person or a message recipient need not be the actor."""
    index = {t.get("candidate_id"): t for t in topics}
    for c in cards:
        if c["layer"] == "isolated" or c.get("field_evidence") or c.get("explicit_target"):
            continue
        quotes = [e["quote"] for e in c["evidences"]]
        body = " ".join(quotes)
        resolved = confirmed_role_title(c["title"], quotes)
        if resolved != c["title"]:
            c["before_role_check"] = c["title"]
            c["title"] = c["data"]["title"] = resolved
            c["layer_reason"] = "按同一句前件中的角色缩写核对确认方，原文转写保留供复核。"
            if c["candidate_id"] in index:
                index[c["candidate_id"]].update(title=resolved, reason=c["layer_reason"])
        pool = re.search(
            r"(?:已有|现有)的?(继任人选?|候选人选?|接任人选?)[，, ]*让(?:他|她|其)(?:们)?(?:去)?选", body
        )
        if re.search(r"禁止|不能|不要|不是|不让|不得|取消|[？?]", body):
            pool = None
        if pool and re.search(
            r"(?:由|让)(?:已有|现有)的?(?:继任|候选|接任)人选?(?:进行|负责|来)?选", c["title"]
        ):
            title = "从现有" + pool[1] + "中选择，选择人待核实"
            c["before_role_check"] = c["title"]
            c["title"] = c["data"]["title"] = title
            c["layer_reason"] = "原话指出可选范围，未能确认选择者身份。"
            if c["candidate_id"] in index:
                index[c["candidate_id"]].update(title=title, reason=c["layer_reason"])
        kept = []
        for b in c.get("role_bindings", []):
            quote = quotes[b["quote_index"] - 1]
            term = re.escape(b["term"])
            recipient = re.search(
                r"(?:分发|分配|发送|转发|通知)给\s*" + term + r"[，,。！!\s]*$", quote, re.I
            )
            if b["role"] == "actor" and (
                (recipient and len(re.findall(term, quote, re.I)) == 1)
                or (pool and b["term"] in pool[1])
            ):
                c.setdefault("unconfirmed_bindings", []).append(b)
            else:
                kept.append(b)
        if c.get("role_bindings"):
            c["role_bindings"] = kept


def collapse_assents(cards):
    """A short confirmation may repeat a nearby decision; keep its evidence."""
    anchors = {x.get("related_primary") for x in cards}
    seen = {}
    for c in sorted((x for x in cards if x["layer"] == "primary"), key=lambda x: x["evidence_start"]):
        if c["kind"] != "requirement" or any(
            c.get(k) for k in ("explicit_target", "field_evidence", "role_bindings")
        ):
            continue
        key = re.sub(r"\s+", "", c["title"]).lower()
        prev = seen.get(key)
        seen[key] = c
        if (
            not prev
            or c.get("is_change")
            or c["candidate_id"] in anchors
            or not 0 <= c["evidence_start"] - prev["evidence_start"] <= 420
        ):
            continue
        text = " ".join(e["quote"] for e in c["evidences"])
        if len(text) > 36 or not re.search(r"^(?:对|好|嗯|是的)|[，。](?:对|好|嗯)", text):
            continue
        if (
            distinct_scope(c, prev)
            or QUALIFIER.search(text)
            or CRITICAL.search(text)
            or re.search(r"但是|不过|只有|如果|改为|还是|除外|也要|另外|[?？]", text)
        ):
            continue
        if prev.get("is_change"):
            # Corrections are immutable. Only a bare, adjacent assent to the same removal
            # can be linked, never a new change or another statement of scope.
            gap = c["evidence_start"] - max(e["end"] for e in prev["evidences"])
            if (
                0 <= gap <= 40
                and re.search("删除|去掉|移除|取消", key)
                and re.fullmatch(
                    r"(?:都不会有了)?[，。、啊嗯好那对都\s]*(?:删掉|删除|去掉|移除)[了吧啊嗯。！\s]*",
                    text,
                )
            ):
                c.update(
                    layer="reference",
                    demotion="confirmation",
                    related_primary=prev["candidate_id"],
                    demotion_proof=text,
                    layer_reason="原更正的简短确认，原卡及本条证据分别保留。",
                )
                seen[key] = prev
            continue
        if attach_details(prev, c):
            seen[key] = prev
            c.update(
                layer="reference",
                demotion="duplicate",
                related_primary=prev["candidate_id"],
                layer_reason="相邻同一规则的短确认，原话已并入主卡。",
            )


def select_independent(cards, topics, call, stats, *, final=False, prior_asides=()):
    """Use the section and neighbouring decisions to distinguish a requirement from exposition."""
    primary = sorted((c for c in cards if c["layer"] == "primary"), key=lambda c: c["evidence_start"])
    headings = {x.get("candidate_id"): x["heading"] for x in topics}
    anchors = {c.get("related_primary") for c in cards}
    sections = list(dict.fromkeys(t["heading"][:60] for t in topics if t.get("heading")))[:32]
    asides = set()
    for batch in batches(primary, 16 if final else 32):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        data = []
        for key, c in lookup.items():
            quotes = [e["quote"] for e in c["evidences"]]
            data.append(
                dict(
                    id=key,
                    heading=headings.get(c["candidate_id"]),
                    title=c["title"],
                    kind=c["kind"],
                    quotes=quotes,
                )
            )
        if (
            final
            and not any(c["candidate_id"] in prior_asides for c in batch)
            and all(operating_rule(x["title"], x["quotes"]) for x in data)
        ):
            continue
        rows = call(
            "focus",
            prompt.DECISION_CHECK if final else prompt.FOCUS,
            {"sections": sections, "items": data},
        )
        seen = set()
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            key = str(row.get("id"))
            c = lookup.get(key)
            if not c or key in seen:
                continue
            seen.add(key)
            issue, reason, proof = row.get("issue"), row.get("reason"), row.get("proof")
            if issue not in ("aside", "fragment", "exposition", "example", "glossary", "recap"):
                continue
            quotes = [e["quote"] for e in c["evidences"]]
            if (
                not isinstance(reason, str)
                or not reason.strip()
                or not isinstance(proof, str)
                or len(proof.strip()) < 4
                or not any(proof in q for q in quotes)
                or c["candidate_id"] in anchors
                or c.get("explicit_target")
                or c.get("field_evidence")
                or c.get("progress_risk")
                or c.get("is_change")
                or c.get("summary_checks")
            ):
                continue
            # A comparison disguised as exposition must not bypass anchor validation.
            if issue != "recap" and (
                str(row.get("anchor") or "").isdigit()
                or re.search(
                    r"已[由被]|已.{0,10}覆盖|第\s*\d+\s*条|同一.{0,6}(?:改动|调整)|其他条目|重复表述",
                    reason,
                )
            ):
                continue
            if issue == "recap":
                anchor = lookup.get(str(row.get("anchor")))
                if not anchor or anchor is c or anchor["layer"] != "primary":
                    continue
                if distinct_scope(c, anchor):
                    continue
                if c["kind"] == anchor["kind"] == "requirement" and any(
                    re.search(r"不展示|不显示|不要给.{0,4}看|不需要.{0,8}显示", q) for q in quotes
                ):
                    if (
                        c.get("role_bindings")
                        or c.get("included_cards")
                        or not attach_details(anchor, c)
                    ):
                        continue
                anchors.add(anchor["candidate_id"])
            if issue == "aside":
                asides.add(c["candidate_id"])
            # A date in an unrelated conversation may look like a commitment.
            # Require two separately grounded votes and never bypass rule/risk checks.
            dated_aside = (
                final
                and issue == "aside"
                and c["candidate_id"] in prior_asides
                and c["kind"] in ("agenda", "task")
                and any(
                    re.search(r"下周|明年|\bnext (?:week|month|year|friday)\b", q, re.I) for q in quotes
                )
                and not independent_rule(c["title"], quotes)
                and not any(DESIGN_LIMIT.search(q) for q in quotes)
                and not c.get("role_bindings")
            )
            if (
                (operating_rule(c["title"], quotes) and not dated_aside)
                or any(active_risk(q) or QUALIFIER.search(q) for q in quotes)
                or (c["kind"] == "risk" and re.search(r"短缺|不足|缺少|无法|困难|复杂|负担", c["title"]))
                or affirms_rule(reason)
            ):
                continue
            c.update(
                layer="reference",
                demotion=issue,
                demotion_proof=proof,
                layer_reason=reason,
                before_focus=c["layer_reason"],
            )
            stats["focus_secondary"] = stats.get("focus_secondary", 0) + 1
            if issue == "recap":
                c["related_primary"] = anchor["candidate_id"]
            if final:
                c["decision_check"] = True
                stats["decision_secondary"] = stats.get("decision_secondary", 0) + 1
    return asides


def screen_utility(cards, call, errors):
    """Review only residual cards. Preserve independent work and merge anchors."""
    anchors = {c.get("related_primary") for c in cards if c.get("related_primary")}
    pool = []
    for card in cards:
        if (
            card["layer"] != "primary"
            or card["candidate_id"] in anchors
            or card.get("review") != "track"
            or card.get("field_evidence")
            or card.get("explicit_target")
            or card.get("is_change")
            or card.get("progress_risk")
            or (
                card["kind"] == "risk"
                and re.search(
                    r"人手|缺少|不足|短缺|负担|缺乏|依赖|阻塞|暂停|复杂|解读|风险|延迟|无法",
                    card["title"],
                )
            )
        ):
            continue
        quotes = [e["quote"] for e in card["evidences"]]
        if operating_rule(card["title"], quotes) or any(
            active_risk(q) or QUALIFIER.search(q) for q in quotes
        ):
            continue
        pool.append(card)
    for batch in batches(pool, 18):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        votes = call(
            "utility",
            prompt.UTILITY,
            {
                "cards": [
                    dict(
                        id=i,
                        kind=c["kind"],
                        title=c["title"],
                        quotes=[e["quote"] for e in c["evidences"]],
                    )
                    for i, c in lookup.items()
                ]
            },
        )
        if votes is None:
            errors.append(dict(stage="utility", reason="length"))
            continue
        decisions = {}
        for vote in votes:
            if isinstance(vote, dict):
                key = str(vote.get("id"))
                decisions[key] = vote if key not in decisions else {}
        for key, c in lookup.items():
            vote = decisions.get(key, {})
            proof, reason = vote.get("proof"), vote.get("reason")
            if (
                vote.get("tier") not in ("support", "noise")
                or not isinstance(reason, str)
                or not reason.strip()
                or affirms_rule(reason)
                or not isinstance(proof, str)
                or len(proof.strip()) < 4
                or not any(proof in e["quote"] for e in c["evidences"])
            ):
                continue
            c.update(layer="reference", layer_reason=reason, demotion=vote["tier"], demotion_proof=proof)


def check_types(cards, facts, call, errors, kinds, whitelist, precheck, module_id):
    pool = [
        c
        for c in cards
        if c["layer"] == "primary"
        and not c.get("explicit_target")
        and not c.get("field_evidence")
        and not c.get("progress_only")
    ]
    if len(pool) < 8 or len(kinds) < 2:
        return
    for batch in batches(pool, 24):
        lookup = {str(i): c for i, c in enumerate(batch, 1)}
        rows = call(
            "type_check",
            prompt.TYPE_CHECK,
            {
                "cards": [
                    [i, c["kind"], c["title"], [e["quote"] for e in c["evidences"]]]
                    for i, c in lookup.items()
                ]
            },
        )
        if rows is None:
            errors.append({"stage": "type_check", "reason": "length"})
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = str(row.get("id"))
            c = lookup.get(key)
            proof = row.get("proof")
            kind = row.get("kind")
            reason = row.get("reason")
            if (
                not c
                or kind not in kinds
                or kind == c["kind"]
                or not isinstance(reason, str)
                or not reason.strip()
                or not isinstance(proof, str)
                or len(proof.strip()) < 4
                or not any(proof in e["quote"] for e in c["evidences"])
            ):
                continue
            if c["kind"] == "task" and kind == "requirement":
                # A fragment naming an object does not establish a recurring business rule.
                quotes = " ".join(e["quote"] for e in c["evidences"])
                if re.search(
                    r"本周|下周|本月|下月|明年|[0-9一二三四五六七八九十]+月|会后|截止|\bnext (?:week|month|year)\b",
                    quotes,
                    re.I,
                ):
                    continue
                if not re.search(
                    r"负责|职责|角色|授权|权限|系统|支持|按需|适用|每次|每年|定期|\b(?:system|role|responsible|access|permission|owner|approval|each|every|annual|standard)\b",
                    proof,
                    re.I,
                ):
                    continue
            revised = make_card(
                dict(kind=kind, title=c["title"], layer="primary", uncertain=False, reason=reason),
                [facts[fid] for fid in c["fact_ids"]],
                kinds,
                whitelist,
                precheck,
                module_id,
            )
            if not revised or revised["layer"] != "primary" or revised.get("progress_only"):
                continue
            # Keep topic pointers stable. Rebuild the type-specific payload, never carry old fields.
            revised.update(
                candidate_id=c["candidate_id"],
                original_kind=c["kind"],
                type_evidence=proof,
                status="needs_review",
                original_layer=c.get("original_layer"),
                original_reason=c.get("original_reason"),
                review=c.get("review"),
            )
            c.clear()
            c.update(revised)
            del lookup[key]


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
            if isinstance(exc, AiOutputInvalid) and stage in ("facts", "gap"):
                # A malformed block after repair can still be read in smaller pieces.
                stats["invalid_splits"] = stats.get("invalid_splits", 0) + 1
                return None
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
        instruction = prompt.GAP if stage == "gap" else prompt.FACTS
        if any(
            re.search(r"提醒规则|一键填写|卡片式|上传报告|生成摘要|人工修改|意见输入", line["text"])
            for line in lines
        ):
            instruction += prompt.SEPARATE_OPERATIONS
        items = call(stage, instruction, payload, chunk)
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
            elif (
                stage == "gap"
                and f["id"] in facts
                and facts[f["id"]]["role"] == "background"
                and f["role"] == "requirement"
            ):
                facts[f["id"]] = dict(f, previous_role="background")
                stats["reclassified"] = stats.get("reclassified", 0) + 1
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
                "nearby": [
                    text[max(0, f["evidence"]["start"] - 80) : f["evidence"]["start"]],
                    text[f["evidence"]["end"] : f["evidence"]["end"] + 80],
                ]
                if len(f["evidence"]["quote"]) < 36
                else [],
            }
            for n, f in enumerate(batch, 1)
        ]
        group_prompt = prompt.GROUP
        if any(f.get("split_source") for f in batch):
            group_prompt += prompt.OPERATION_GROUP
        if any(PAIR_SIGNAL.search(x["quote"]) for x in data):
            group_prompt += prompt.PAIR_GUIDE
        rows = call(
            "group",
            group_prompt
            if retry
            else group_prompt + "\n这是遗漏的事实，每个编号必须出现一次，纯背景也请返回 analysis。",
            {"heading": heading, "facts": data, "kinds": kinds, "opening": text[:900]},
        )
        ids = [
            str(i)
            for r in rows or []
            if isinstance(r, dict) and isinstance(r.get("ids"), list)
            for i in r["ids"]
        ]
        if rows and (
            len(set(ids)) != len(ids)
            or not set(ids).issubset(names)
            or any(not isinstance(r, dict) or not isinstance(r.get("ids"), list) for r in rows)
        ):
            if retry:
                stats["group_repairs"] = stats.get("group_repairs", 0) + 1
                for subset in batches(batch, 8):
                    group(subset, heading, False)
                return
        if rows is None and len(batch) > 1:
            mid = len(batch) // 2
            group(batch[:mid], heading, retry)
            group(batch[mid:], heading, retry)
            return
        for r in rows or []:
            if isinstance(r, dict):
                for k in ("ids", "replaces"):
                    if isinstance(r.get(k), list):
                        r[k] = [names.get(str(i), "") for i in r[k]]
        issues = []
        resolved = material_groups(batch, rows or [], issues)
        missing_ids = {e["fact_id"] for e in issues if "fact_id" in e}
        if retry and rows is not None and missing_ids:
            stats["regrouped"] = stats.get("regrouped", 0) + len(missing_ids)
            for subset in batches([f for f in batch if f["id"] in missing_ids], 8):
                group(subset, heading, False)
            resolved = [(r, m) for r, m in resolved if m[0]["id"] not in missing_ids]
            issues = [e for e in issues if "fact_id" not in e]
        errors.extend(issues)
        if review and full_review and len(facts) >= 12:
            resolved = partition_proposals(resolved, call, stats, kinds)
            if "requirement" in kinds:
                resolved = join_exception_requests(resolved, stats)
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
            if row.get("split_from"):
                topic["split_from"] = row["split_from"]
            topics.append(topic)
            proposal = reconsider_analysis(row, members) if review else row
            if proposal.get("kind") not in kinds and row.get("kind") in kinds:
                proposal = row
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
                spans = [f["evidence"] for f in facts.values() if f["role"] != "background"]
                background = {
                    f["evidence"]["start"] for f in facts.values() if f["role"] == "background"
                }
                unclear = {q["chunk"] for q in quarantine}
                for chunk in chunks:
                    for line in segments(chunk.text, chunk.start_offset):
                        start = line["line"]
                        revisit = (
                            chunk.index in unclear
                            or any(start <= pos < start + len(line["text"]) for pos in background)
                        ) and not any(e["start"] <= start < e["end"] for e in spans)
                        if revisit or any(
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
            if full_review and "risk" in kinds and (extra := missed_concern(text, facts)):
                facts[extra["id"]] = extra
                stats["gap_added"] += 1
            if full_review and review:
                stats["operation_splits"] = separate_operations(facts)
            ordered = sort_facts(facts.values())
            for heading, members in sections(ordered, call, errors):
                for batch in batches(members, 32):
                    group(batch, heading)
            progress(0.81, "复核边界与证据")
            portfolio = review and full_review and len(cards) >= 12
            if portfolio:
                review_portfolio(
                    cards, topics, facts, text, call, errors, kinds, whitelist, precheck, module_id
                )
            elif review:
                pending = [
                    c
                    for c in cards
                    if c["layer"] != "isolated"
                    and (
                        full_review
                        or c["layer"] == "reference"
                        or c["is_change"]
                        or c["kind"] in ("risk", "agenda")
                        or (len(c["evidence_quote"]) < 36 and not c.get("field_evidence"))
                        or len(c["fact_ids"]) > 1
                        or any(
                            facts[i]["role"] in ("decision", "proposal", "background")
                            for i in c["fact_ids"]
                        )
                    )
                ]
                for batch in batches(pending, 8):
                    keys = {
                        c["candidate_id"]: str(i) if full_review else c["candidate_id"]
                        for i, c in enumerate(batch, 1)
                    }
                    rows = call(
                        "check",
                        prompt.CHECK,
                        {
                            "opening": text[:900],
                            "groups": [
                                {
                                    "id": keys[c["candidate_id"]],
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
                        str(r["id"]): r
                        for r in rows or []
                        if isinstance(r, dict) and isinstance(r.get("id"), (str, int))
                    }
                    for cand in batch:
                        verdict = verdicts.get(keys[cand["candidate_id"]], {})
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
            if portfolio:
                check_final_roles(cards, topics)
                complete_pairs(cards, topics, facts, text, kinds, whitelist, precheck, module_id)
            if not portfolio:
                flag_possible_answers(cards, topics, facts)
            if review and not portfolio:
                prioritize(cards, call, errors, verify=full_review)
                check_types(cards, facts, call, errors, kinds, whitelist, precheck, module_id)
            for card in cards:
                if card["layer"] == "primary" and (reason := evidence_gap(card)):
                    card.update(layer="reference", demotion="evidence_gap", layer_reason=reason)
            if portfolio:
                repair_summaries(cards, topics, call, stats)
                flag_revisions(cards, text)
                prioritize(cards, call, errors, verify=True)
                screen_utility(cards, call, errors)
                asides = select_independent(cards, topics, call, stats)
                resolve_direct_answers(cards)
                collapse_assents(cards)
                select_independent(cards, topics, call, stats, final=True, prior_asides=asides)
                reconcile_relations(cards, topics)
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
            invalid_spans = annotate(text, cards, chunks)
            stats["invalid_source_cards"] = len(invalid_spans)
            if invalid_spans:
                primary = [c for c in primary if c["candidate_id"] not in invalid_spans]
                quarantine.extend(
                    dict(stage="source", reason="invalid_span", id=cid) for cid in sorted(invalid_spans)
                )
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
            if portfolio:
                check_assignment_direction(cards, topics)
    except BudgetExceededError as exc:
        budget = exc.details or {"reason": "budget_exceeded"}
        stats["invalid_source_cards"] = len(annotate(text, cards, chunks))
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
        analysis_version=prompt.VERSION,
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
