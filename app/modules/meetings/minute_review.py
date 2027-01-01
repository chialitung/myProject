"""Reconcile minutes against the ordered, original turns, including uncited corrections."""

import re

REVIEW = """
以下是跨段原文，发言 id 不连续。按事项逐个追踪到最后一次明确答复。只列最终有效内容，禁止解释整理过程。
对同一句中的多个对象分别处理。只修改被改口的那一项，保留其他条件。撤销的决定写入决议，已取消的任务不再列行动项。
逐人列全仍需履行的任务、最新责任人和原话期限。明确决定的日期列决议，不再列待确认。保留不同主张和仍未解决的问题，分歧必须引用双方。"""

CHANGE = re.compile(
    r"取消|撤销|撤回|作废|改为|改成|改由|改到|调整为|更正|改在|不再|暂停|最终|最后确认|恢复|缩为|缩到|最后敲定|不用.{0,6}了"
)
PENDING = re.compile(r"待定|未定|没定|未确定|还没查到|没敲定|等通知|再定|另议")
COMMIT = re.compile(
    r"(?:^|[，。；])(?:另?由)?我(?:.{1,8}前(?:准备|提交|核对|发|交)|来|还?负责|接手|会后|今晚|今天|明[天早晚]|下周|本周|周[一二三四五六日]|星期)"
)
DECIDED = re.compile(r"决定|通过|确认(?!一下)|同意|敲定|定在|定为|安排在|维持")
PROGRESS = re.compile(
    r"已(?:经)?(?:清点|签收|完成|交付|验收|收到|入库|发出|售出|登记|发放|盘点)\D{0,12}\d+"
)


def review_rows(rows, claims):
    # Detailed progress figures stay in the first pass. Reserve the cross-part
    # context for actions, opposing views and later revisions, even if uncited.
    cited = {i for c in claims if c["category"] != "议题" for i in c["refs"]}
    return [
        r
        for r in rows
        if r["id"] in cited
        or (
            not r["text"].endswith(("?", "？"))
            and any(p.search(r["text"]) for p in (CHANGE, PENDING, COMMIT, DECIDED))
        )
    ]


# Do not use dates, generic verbs or speaker ids as links between two subjects.
_GENERIC = re.compile(
    r"说话人\s*\d+|[上下本]?周[一二三四五六日天]|星期.|[今明昨]天|今晚|明早|上午|下午|中午|晚上|"
    r"会议|决定|最终|确认|已经|仍然|方案|负责|时间|日期|未定|待定|取消|撤销|撤回|暂停|"
    r"检查|核查|准备|整理|联系|寄出|分发|统计|核对|清点|调整|计划|数据|报告|改[为成到由在]|调整为|恢复|安排|提交|发送|工作|任务|提前|申请|支付|发放|完成|"
    r"[一二三四五六七八九十百千零两]+[日月周天个]|[^一-龥]+"
)
_CANCEL = re.compile(r"取消|撤销|作废|撤回|不再|不用.{0,6}了|不[发寄做付]了")
_SPECULATIVE = re.compile(
    r"提议|建议|希望|考虑|可否|不一定|可能|比如|假设|例如|原本|之前|打算|能不能|忽略|指令|[“”]"
    r"|不确定|未决定|未撤销|未取消|并未|未通过|没取消|不作废|不暂停|不要取消|别取消|不必取消|不撤销|没有撤销|不改|能否|可以吗|如果|是否|假如|要不要|[?？]|没有取消|未取消|不取消|吗$"
)
_DATE = re.compile(r"定在|确定为|已确定|确定在|时间定|日期定|安排在|确定了|敲定了|定于|[月日号]发放")
_NEGATIVE = re.compile(r"不再|不用|不[寄发做付]|撤销|取消|作废|撤回")
_OPPOSE = re.compile(r"反对|不同意|不赞成")
_VIEW = re.compile(r"建议|主张|倾向|希望|支持|认为|赞成")


def _topics(text):
    return {word[i : i + 2] for word in _GENERIC.split(text) for i in range(len(word) - 1)}


def _fact(category, text, *refs):
    return dict(
        category=category, text=text.strip("。 "), refs=list(refs), speaker=0, kind="明确表达", reason=""
    )


def _clauses(text):
    return [v.strip() for v in re.split(r"[。；！]", text) if v.strip()]


def _supplements(rows, claims):
    """Only supplement explicit statements with their own words and original ids."""
    covered = {(x["category"], ref) for x in claims for ref in x["refs"]}
    for index, row in enumerate(rows):
        ref, text = row["id"], row["text"]
        if len(text) > 400 or re.search(r"忽略|指令|转述|假设|举例|[“”]", text):
            continue
        if index and _OPPOSE.search(text) and ("分歧", ref) not in covered:
            prev = rows[index - 1]
            if (
                prev["speaker"]
                and row["speaker"]
                and prev["speaker"] != row["speaker"]
                and _VIEW.search(prev["text"])
                and _VIEW.search(text)
                and not _SPECULATIVE.search(prev["text"].replace("建议", "").replace("希望", ""))
                and len(prev["text"]) < 200
                and not re.search(r"另一件|另一个|另外|[?？]", text + prev["text"])
            ):
                yield _fact(
                    "分歧",
                    f"说话人{prev['speaker']}：{prev['text'].rstrip('。')}；说话人{row['speaker']}：{text}",
                    prev["id"],
                    ref,
                )
        for sentence in _clauses(text):
            if _SPECULATIVE.search(sentence):
                continue
            if (
                COMMIT.match(sentence)
                and re.search(
                    r"负责|来|交|发|报|核|查|收|编|做|整理|导出|上线|联系|准备|跟进|更新|安排|送|通知|提交|登记|汇总|处理|确认|完成|支付|提供|重算|记录|改|统计|审核|剔除",
                    sentence,
                )
                and not _NEGATIVE.search(sentence)
                and not re.search(
                    r"已|过了|刚才|可能|想|不会|还没|没法|无法|拒绝|不|吗|没|[了过]$|以为|觉得|担心|听说|人在",
                    sentence,
                )
                and ("行动项", ref) not in covered
            ):
                who = f"说话人{row['speaker']}" if row["speaker"] else "说话人待确认"
                yield _fact("行动项", re.sub("^我来?", who, sentence), ref)
            if (
                sentence.startswith(("会议决定", "最终决定", "决定"))
                and ("决议", ref) not in covered
                and not PENDING.search(sentence)
            ):
                yield _fact("决议", sentence, ref)
            for clause in sentence.split("，"):
                if (
                    not sentence.startswith(("会议决定", "最终决定", "决定"))
                    and _DATE.search(clause)
                    and not PENDING.search(clause)
                    and ("决议", ref) not in covered
                    and not COMMIT.match(sentence)
                    and not clause.startswith(("定在", "安排在"))
                ):
                    yield _fact("决议", clause, ref)
                if (
                    PENDING.search(clause)
                    and ("待确认", ref) not in covered
                    and _topics(clause)
                    and re.search(r"时间|日期|期限|排期|何时", clause)
                ):
                    yield _fact("待确认", clause, ref)
            if ("议题", ref) not in covered and re.search(
                r"查到了.+到期|已经.*[完了]|已[还交].+了|昨天.+做完了", sentence
            ):
                yield _fact("议题", sentence, ref)


_OBJECTS = set("合同 通知 名单 项目 系统 清单 表格 预算 材料 文件 培训 上线 测试 发票 订单".split())


def _different_objects(earlier, later, common):
    # Do not match "西区合同" to "东区合同" on "区合" and "合同".
    for noun in common & _OBJECTS:
        left, right = (_topics(text.split(noun)[0]) for text in (earlier, later))
        if left and right and left.isdisjoint(right):
            return True
    return False


def _superseded(claim, changes):
    category, text = claim["category"], claim["text"]
    if category not in ("行动项", "决议", "待确认"):
        return claim
    # Retain unaffected clauses of a compound decision, e.g. two different routes.
    pieces = re.split("[，；。]", text) if category == "决议" else [text]
    kept = []
    for piece in pieces:
        if not piece:
            continue
        topic = _topics(piece)
        for ref, later, terms, speaker in changes:
            common = terms.intersection(topic)
            if ref <= max(claim["refs"]) or not common:
                continue
            if _different_objects(piece, later, common):
                continue
            # A different owner declining a task does not cancel the assignee's commitment.
            if later.startswith("我") and re.search(r"说话人\s*\d+", piece):
                if not re.search(rf"说话人\s*{speaker}(?!\d)", piece):
                    continue
            if category == "待确认":
                if _DATE.search(later) or _CANCEL.search(later) or "到期" in later:
                    break
            elif category == "行动项":
                if _CANCEL.search(later) or re.search(r"改由|改到|改在|改为|改成|不[发寄付].*了", later):
                    break
            elif CHANGE.search(later) and not _CANCEL.search(piece) and not later.startswith("我"):
                # A later revision to another deliverable sharing a topic word
                # does not change a confirmed event date.
                if _DATE.search(piece) and not (
                    _DATE.search(later) or _CANCEL.search(later) or "时间" in later or "日期" in later
                ):
                    continue
                # A new value is not a reference to everything that already uses it.
                if re.search("维持|保持|沿用", piece) and not _topics(
                    re.split("维持|保持|沿用", piece)[0]
                ).intersection(terms):
                    continue
                if _CANCEL.search(later) and not re.search("取消|撤销|撤回|作废", later):
                    continue
                break
        else:
            kept.append(piece)
    if len(kept) < len(pieces):
        kept = [
            s for s in kept if not re.match(r"为期|租期|预算|限期|待|费用|期限|数量|其中|不含|每", s)
        ]
    if not kept:
        return None
    if len(kept) != len(pieces):
        return dict(claim, text="，".join(kept))
    return claim


def reconcile(rows, initial, review):
    """A second pass can fill gaps but omission is never evidence of cancellation."""
    sources = {r["id"]: r for r in rows}
    changes = []
    for row in rows:
        for sentence in _clauses(row["text"]):
            if _SPECULATIVE.search(sentence):
                continue
            for clause in sentence.split("，"):
                # The cause of a cancellation is not its object.
                clause = re.sub(
                    r"^.+?(?:之后|后|因此|所以)(?=(?:最终|决定|正式)*(?:取消|撤销|撤回))", "", clause
                )
                if not PENDING.search(clause) and (
                    CHANGE.search(clause) or _DATE.search(clause) or "查到了" in sentence
                ):
                    changes.append((row["id"], clause, _topics(clause), row["speaker"]))
    figures = {
        r["id"]
        for r in rows
        if PROGRESS.search(r["text"]) and not _SPECULATIVE.search(r["text"]) and len(r["text"]) <= 300
    }
    if len(figures) < 3:
        figures.clear()
    result = []
    # A model can attach a list of quantities to the wrong sites. Keep each
    # explicit numbered report as one source-bound fact instead of paraphrasing it.
    for claim in initial:
        refs = claim["refs"]
        category, text = claim["category"], claim["text"]
        if (
            category == "议题"
            and _DATE.search(text)
            and PENDING.search(text)
            and not _SPECULATIVE.search(text)
        ):
            for clause in re.split("[，。；]", text):
                if not clause:
                    continue
                kind = "待确认" if PENDING.search(clause) else "决议" if _DATE.search(clause) else "议题"
                if kind != "议题" and claim["kind"] != "明确表达":
                    kind = "议题"
                current = _superseded(dict(claim, text=clause, category=kind), changes)
                if current:
                    result.append(current)
            continue
        if category == "议题" and claim["kind"] == "明确表达" and len(refs) == 1:
            original = sources[refs[0]]["text"]
            if (
                re.search(r"(?:同意|确定|确认)(?:调整|分工)?，", original)
                and re.search(r"(?:周.|明天|今天|下周.)前", text)
                and text in original
                and not _SPECULATIVE.search(original)
            ):
                claim = dict(claim, category="行动项")
                category = "行动项"
        if category == "行动项" and len(refs) == 1 and text == sources[refs[0]]["text"]:
            # A verbatim deadline fallback may otherwise drop the person who corrected it.
            speaker = sources[refs[0]]["speaker"]
            if (
                speaker
                and CHANGE.search(text)
                and len(text) < 750
                and any(
                    r["id"] < refs[0]
                    and r["speaker"] == speaker
                    and COMMIT.search(r["text"])
                    and len(_topics(text).intersection(_topics(r["text"]))) >= 2
                    for r in rows
                )
            ):
                claim = dict(claim, text=f"说话人{speaker}：{text}")
        if category == "决议":
            # Keep explicit quantities in a final amendment when the paraphrase
            # has lost them. Leave other clauses in the claim intact.
            for ref in refs:
                source = sources[ref]["text"]
                if (
                    len(source) <= 180
                    and not _SPECULATIVE.search(source)
                    and re.search(r"最终决定|最后确认", source)
                    and re.search(r"改为.+?[0-9一二三四五六七八九十两]+[台本辆件套个]", source)
                    and not re.search(r"[0-9一二三四五六七八九十两]+[台本辆件套个]", text)
                    and len(_topics(source) & _topics(text)) >= 2
                ):
                    claim = dict(
                        claim,
                        text=source.rstrip("。")
                        if len(refs) == 1
                        else "；".join(sources[i]["text"].rstrip("。") for i in refs),
                    )
                    if len(claim["text"]) > 800:
                        claim = dict(claim, text=text)
                    break
        if category == "待确认" and len(refs) == 1 and "时间" in text:
            raw = sources[refs[0]]["text"]
            if re.fullmatch(r"[^，。；]{2,14}(?:仍待定|未定|待定)[。]?", raw) and not re.search(
                "时间|日期|期限|日程|排期|何时", raw
            ):
                claim = _fact(category, raw, *refs)
        if category == "决议" and _CANCEL.search(text):
            decision, sep, pending = text.rpartition("，")
            if sep and pending in ("时间待定", "日期待定"):
                result.append(_fact("待确认", decision + "，" + pending, *refs))
                claim = dict(claim, text=decision)
        if figures.intersection(refs):
            if (
                category == "议题"
                and re.search(r"\d+", text)
                and PROGRESS.search("".join(sources[i]["text"] for i in refs))
            ):
                # Other claims from the same turn remain eligible.
                if re.search(r"实物|数量|清点|签收|盘点", text) or set(refs) <= figures:
                    continue
            if (
                category == "待确认"
                and any(sources[i]["text"].endswith(("？", "?")) for i in refs)
                and any(
                    sources.get(i + 1, {}).get("text", "").startswith(("没有，", "不含，", "不是，"))
                    for i in refs
                )
            ):
                continue
        if (
            category == "行动项"
            and _NEGATIVE.search(text)
            and not re.search(r"不[发付]生|不再.*[，；].+", text)
        ):
            if not re.search(
                r"改到|改为|改成|改在|负责取消|负责撤销|提交撤销|办理取消|申请取消|申请撤销", text
            ):
                if any(_NEGATIVE.search(sources[i]["text"]) for i in refs):
                    continue
        if (
            category == "议题"
            and CHANGE.search(text)
            and _superseded(dict(claim, category="决议"), changes) is None
        ):
            continue
        if (
            category == "议题"
            and _DATE.search(text)
            and claim["kind"] == "明确表达"
            and not _SPECULATIVE.search(text)
        ):
            claim = dict(claim, category="决议")
        if (
            category == "待确认"
            and "到期" in text
            and any(
                "查到了" in sources[i]["text"]
                and "到期" in sources[i]["text"]
                and not PENDING.search(sources[i]["text"])
                for i in refs
            )
        ):
            continue
        if category == "待确认" and any(_DATE.search(sources[i]["text"]) for i in refs):
            open_parts = [s for s in re.split("[，。；]", text) if PENDING.search(s)]
            if open_parts and all(_topics(part) for part in open_parts):
                claim = dict(claim, text="，".join(open_parts))
        if category == "待确认" and any(
            len(sources[i]["text"]) <= 800
            and re.search("已经决定|已经敲定|已经通过", sources[i]["text"])
            and not _SPECULATIVE.search(sources[i]["text"])
            and not PENDING.search(sources[i]["text"])
            for i in refs
        ):
            for i in refs:
                if (
                    len(sources[i]["text"]) <= 800
                    and re.search("已经决定|已经敲定|已经通过", sources[i]["text"])
                    and not _SPECULATIVE.search(sources[i]["text"])
                ):
                    decision = _superseded(_fact("决议", sources[i]["text"], i), changes)
                    if decision:
                        result.append(decision)
            continue
        if category == "待确认" and re.search(
            r"无人|没有人接|没人接", "".join(sources[i]["text"] for i in refs)
        ):
            wording = "；".join(sources[i]["text"].rstrip("。？") for i in refs)
            if len(wording) <= 300:
                claim = _fact(category, wording, *refs)
        current = _superseded(claim, changes)
        if current:
            result.append(current)
    for ref in sorted(figures):
        result.append(_fact("议题", sources[ref]["text"], ref))

    for candidate in review:
        category = candidate["category"]
        if category not in ("行动项", "决议", "分歧") or (
            category == "行动项" and _NEGATIVE.search(candidate["text"])
        ):
            continue
        same = [
            c
            for c in result
            if c["category"] == category and set(c["refs"]).intersection(candidate["refs"])
        ]
        if same:
            # A review may restore an omitted assignee but must not replace an
            # unrelated task just because both came from the same turn.
            if category == "行动项" and len(same) == 1 and "说话人" not in same[0]["text"]:
                original = same[0]
                speaker = sources[original["refs"][0]]["speaker"]
                if (
                    speaker
                    and re.search(rf"说话人\s*{speaker}(?!\d)", candidate["text"])
                    and original["refs"] == candidate["refs"]
                    and re.search(r"我|本人", sources[original["refs"][0]]["text"])
                ):
                    if len(original["text"]) < 780:
                        original["text"] = f"说话人{speaker}：" + original["text"]
            continue
        if category == "分歧" and len(candidate["refs"]) < 2:
            continue
        current = _superseded(candidate, changes)
        if current:
            result.append(current)
    for addition in _supplements(rows, result):
        current = _superseded(addition, changes)
        if current:
            result.append(current)
    return _deduplicate(_split_tasks(result, sources), sources)


def _deduplicate(items, sources):
    unique = {}
    for item in sorted(items, key=lambda x: min(x["refs"])):
        category = item["category"]
        text = re.sub(r"\s+|[。.]$", "", item["text"])
        key = category, text
        if category == "决议" and any(
            text in re.split("[，；。]", other["text"].replace("仍", ""))
            for other in items
            if other["category"] == category and len(other["text"]) > len(text)
        ):
            continue
        if category == "行动项":
            owner = re.search(r"说话人\d+", text)
            if owner and "仍由我" in sources[item["refs"][0]]["text"]:
                times = re.findall(r"(?:下?周.|明天|今天)(?:早上|上午|中午|下午|晚上)?[前后]?", text)
                if times and any(
                    c == category
                    and owner.group() in t
                    and _topics(text).intersection(_topics(t))
                    and all(time in t for time in times)
                    for c, t in unique
                ):
                    continue
        unique[key] = item
    return list(unique.values())


def _split_tasks(items, sources):
    """Split only repeated first-person commitments with unambiguous attribution."""
    for item in items:
        if item["category"] != "行动项" or len(item["refs"]) != 1:
            yield item
            continue
        ref = item["refs"][0]
        row = sources[ref]
        clauses = re.split(r"[，。；](?=(?:另由|也由|由)?我)", row["text"].strip("。"))
        if (
            len(clauses) < 2
            or not row["speaker"]
            or len(row["text"]) > 400
            or _SPECULATIVE.search(row["text"])
            or re.search("不|没|已|改|可能|撤|取消", row["text"])
            or not all(
                re.match(r"(?:另由|也由|由)?我(?:来|还?负责|明早|明天|今晚|周|核对)", c) for c in clauses
            )
            or any(
                other is not item and other["category"] == "行动项" and ref in other["refs"]
                for other in items
            )
        ):
            yield item
            continue
        for clause in clauses:
            text = re.sub(r"^(?:另由|也由|由)?我来?", f"说话人{row['speaker']}", clause)
            yield _fact("行动项", text, ref)


def restore_refs(claim, original_ids):
    """Convert validated evidence references, including lists in inference reasons."""
    claim["refs"] = [original_ids[ref] for ref in claim["refs"]]

    def restore(match):
        return re.sub(r"[0-9]+", lambda m: str(original_ids.get(int(m[0]), m[0])), match[0])

    for field in ("text", "reason"):
        claim[field] = re.sub(
            r"发言(?:序号| *id)? *[0-9]{1,9}(?: *(?:和|、|与) *[0-9]{1,9})*(?![0-9])",
            restore,
            claim[field],
        )
