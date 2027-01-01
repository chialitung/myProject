"""Reconcile minutes against the ordered, original turns, including uncited corrections."""

import re

REVIEW = """
以下是跨段原文，发言 id 不连续。按事项逐个追踪到最后一次明确答复。只列最终有效内容，禁止解释整理过程。
对同一句中的多个对象分别处理，不同责任人的任务各自单独一条行动项。只修改被改口的那一项，保留其他条件。撤销的决定写入决议，已取消的任务不再列行动项。
逐人列全仍需履行的任务、最新责任人和原话期限。已完成的既往进展不要写成行动项。明确决定的日期列决议，不再列待确认。保留不同主张和仍未解决的问题，分歧必须引用双方。"""

FLASH_REVIEW = """

以上是跨段原文，发言 id 不连续。现在只做跨段最终核对，不重写整份纪要：
1. 修正被后文改口、撤销、改派覆盖的旧结论；同一事项前文和后文重复时合并为最终版本。
2. 补齐前文遗漏、但跨段合并后才能看清且有原话直接支撑的决议、行动项、分歧或待确认；检查条件、例外与提议语气是否保留。
3. 只输出需要新增或替换的条目（不要重复输出无需改动的条目）；若没有需要改动或补充的内容，输出 {"items": []}。"""

CHANGE = re.compile(
    r"取消|撤销|撤回|作废|改为|改成|改由|改到|调整为|更正|改在|不再|暂停|最终|最后确认|恢复|缩为|缩到|最后敲定|不用.{0,6}了"
)
PENDING = re.compile(r"待定|未定|没定|未确定|还没查到|没敲定|等通知|再定|另议")
_PENDING_FULL = re.compile(
    r"待定|未定|没定|没确定|没敲定|尚未确定|未敲定|待确认|再定|另行确定|还没查到|等通知|另议|"
    r"留到|下次讨论|下次再|先不决定|不决定|不拍板|暂不决定|还没答应|没答应|未答应|再确认|需确认|需要确认|无人接|没人接|没有人接|无人认领|没人认领|"
    r"还没选|没选定|未选定|还没排|还没数|没回话|未回话|还没回话|找不到了|还没找到|没商量好|还没商量|没统一|未答复|没答复|未回复|没回复|没谈拢|没谈妥|没谈定|拿不准|没想好|还没想好"
)
_DECOR_POS = re.compile(r"挂着|摆着|放着|靠着|铺着|立着|贴着|摞|陈列|拉下来|放有")
_DECOR_LIGHT = re.compile(r"自然光|光线|采光|阳光洒在|阳光很好|很亮堂")
_DECOR_BIZ = re.compile(r"修|检|核|点|送|运|装|订|改|定|交|换|清|擦|测|问|算|批|审|验|发|产|销|支付|报销|签|做|完成|入库|出库|上线|切换|发布|培训|采购")
_DECOR_QTY = re.compile(r"[0-9]+|[零一二三四五六七八九十百千万两]+(?:个|只|本|台|件|套|处|株|次|条|份|元|块|箱|袋|卷|张|批|桶|升|米|斤|克|%)")


def _is_static_decor_topic(text):
    """Pure static furnishing or ambient-light description with no action or quantity."""
    return bool((_DECOR_POS.search(text) or _DECOR_LIGHT.search(text)) and not _DECOR_BIZ.search(text) and not _DECOR_QTY.search(text))
_XR_OPEN_WORDS = re.compile(r"待定|未定|尚未|还没|没定|不清楚|没确定|可能|待查")
_ANSWER_OPEN = re.compile(r"^(?:没有|不是|不用|不必|可以|同意|不需要|不会|对，|是的|已经|行，|颜色|这次|只是)")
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
_PLACE_DECISION = re.compile(r"(?:地点|位置|场地|会场|装车点|卸货点)[^，。；]{0,8}(?:改在|改到|定在|设在|位于)")
_PROGRESS_CLAUSE = re.compile(
    r"已经[^，。；]{0,12}(?:了|完|毕|好)|已[^，。；]{1,10}(?:完了?|好了|完毕|完成|(?<![通超经错胜改])过(?=[^了，。；]))|"
    r"(?:上周|昨天|昨晚|前天|上月|上次)[^，。；]{0,12}(?:了|完|毕|好)"
)
_NEG_PROGRESS = re.compile(r"(?:还没|尚未|还没有|未)(?:开始|做完|完成|分|做|换|装|贴|整理|检查)")
_DATA_CHANGE = re.compile(r"从[^，。；]{1,15}(?:升|降|增|减|涨|跌|变)(?:到|至)")
_RULE_FACT = re.compile(r"(?:一般|通常)[^，。；]{2,20}，不是[^，。；]{1,15}")
_ACTION_VERBS = ("改", "修", "写", "编", "做", "发", "交", "核", "查", "整理", "核对", "检查", "联系", "准备", "统计", "提交", "上传", "通知", "订")
_PAST_NEG = re.compile(r"尚未|还没|还没有|未(?:完成|核对|提交|交付)|没(?:有)?(?:询|做|交|发|核对)")
_NON_TIME_OPEN = re.compile(r"方案|方式|规则|标准|人选|颜色|对象|数量")
_ASSIGN_TASK_DEC = re.compile(r"^([^，。；]{1,15})由说话人\s*(\d{1,9})([^，。；]{0,30})$")
_ACTION_TIME = re.compile(
    r"明早|今晚|今天|今日|明天|明日|后天|昨晚|[上下本这]?(?:周|星期)[一二三四五六日天]?"
    r"|\d{1,2}(?:月\d{1,2}[日号]?|点(?:半)?)"
)
_NEGATIVE = re.compile(r"不再|不用|不[寄发做付]|撤销|取消|作废|撤回")
_OPPOSE = re.compile(r"反对|不同意|不赞成")
_VIEW = re.compile(r"建议|主张|倾向|希望|支持|认为|赞成")


def _topics(text):
    return {word[i : i + 2] for word in _GENERIC.split(text) for i in range(len(word) - 1)}


def _fact(category, text, *refs):
    return dict(
        category=category, text=text.strip("。 "), refs=list(refs), speaker=0, kind="明确表达", reason=""
    )


def _answered_question(refs, rows, sources):
    texts = [sources[i]["text"] for i in refs if i in sources]
    if not texts or any(_PENDING_FULL.search(t) for t in texts):
        return False
    qids = [i for i in refs if i in sources and re.search(r"[？?]|吗", sources[i]["text"])]
    if not qids:
        return False
    for qid in qids:
        qsp = sources[qid]["speaker"]
        answered = any(
            qid < r["id"] <= qid + 3 and r["speaker"] != qsp and _ANSWER_OPEN.match(r["text"].strip())
            for r in rows
        )
        if not answered:
            return False
    return True


_NUM_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(s):
    if "十" not in s and "百" not in s and "千" not in s:
        return int("".join(str(_NUM_CN[c]) for c in s))
    if "百" not in s and "千" not in s:
        l, _, r = s.partition("十")
        return (_NUM_CN.get(l, 1) if l else 1) * 10 + (_NUM_CN[r] if r else 0)
    total, cur = 0, 0
    for ch in s:
        if ch in _NUM_CN:
            cur = _NUM_CN[ch]
        else:
            unit = {"十": 10, "百": 100, "千": 1000}[ch]
            total += (cur or 1) * unit
            cur = 0
    return total + cur


def _num_values(text):
    vals = set(re.findall(r"\d+(?:\.\d+)?", text))
    unit = r"(?:分钟|公斤|千克|个|只|本|台|件|套|处|株|次|条|份|万|元|点|号|月|日|天|组|名|批|箱|袋|桶|块|顶|座|间|页|人|岁|斤|克|米|盒|包|张)"
    for m in re.finditer(r"[零一二三四五六七八九十百千两]{1,5}(?=" + unit + ")", text):
        try:
            vals.add(str(_cn_to_int(m[0])))
        except (ValueError, KeyError):
            pass
    return vals


def _clauses(text):
    return [v.strip() for v in re.split(r"[。；！]", text) if v.strip()]


def _action_covered(ref, speaker, sentence, items):
    """A ref covers a commitment unless the item assigns it to a different explicit owner."""
    who = str(speaker) if speaker else "待确认"
    for item in items:
        if item["category"] != "行动项" or ref not in item["refs"]:
            continue
        owners = re.findall(r"说话人\s*(\d+|待确认)", item["text"])
        if not owners or who in owners:
            return True
    return False


def _supplements(rows, claims):
    """Only supplement explicit statements with their own words and original ids."""
    covered = {(x["category"], ref) for x in claims for ref in x["refs"]}
    added = []
    progress_refs = set()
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
                and (_VIEW.search(text) or _OPPOSE.search(text))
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
            decision_refs = {i for x in claims + added if x["category"] == "决议" for i in x["refs"]}
            if (
                ("议题", ref) not in covered
                and ref not in decision_refs
                and ref not in progress_refs
                and re.search(r"查到了[^。]{0,40}到期", sentence)
                and not _PAST_NEG.search(sentence)
            ):
                progress_refs.add(ref)
                fact = _fact("议题", sentence, ref)
                added.append(fact)
                yield fact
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
                and not _action_covered(ref, row["speaker"], sentence, claims + added)
            ):
                who = f"说话人{row['speaker']}" if row["speaker"] else "说话人待确认"
                fact = _fact("行动项", re.sub("^我来?", who, sentence), ref)
                added.append(fact)
                yield fact
            if (
                sentence.startswith(("会议决定", "最终决定", "决定"))
                and ("决议", ref) not in covered
                and not PENDING.search(sentence)
            ):
                yield _fact("决议", sentence, ref)
            has_neg_prog = bool(_NEG_PROGRESS.search(sentence)) and not re.search(r"取消|撤销", sentence)
            if (
                ("议题", ref) not in covered or has_neg_prog
            ) and ref not in decision_refs and ref not in progress_refs and len(sentence) <= 150:
                has_change = bool(_DATA_CHANGE.search(sentence))
                has_rule = bool(_RULE_FACT.search(sentence))
                existing_topics = [x for x in claims + added if x["category"] == "议题" and ref in x["refs"]]
                neg_already = any(re.search(r"没|未", x["text"]) for x in existing_topics)
                if (has_neg_prog and not neg_already) or ((has_change or has_rule) and not existing_topics) or (
                    not has_neg_prog and not has_change and not has_rule and ("议题", ref) not in covered and _PROGRESS_CLAUSE.search(sentence) and not _PAST_NEG.search(sentence)
                ):
                    progress_refs.add(ref)
                    who = f"说话人{row['speaker']}" if row["speaker"] else "说话人待确认"
                    text_p = re.sub(r"^我", who, sentence) if sentence.startswith("我") else sentence
                    fact = _fact("议题", text_p, ref)
                    added.append(fact)
                    yield fact
            for clause_idx, clause in enumerate(sentence.split("，")):
                if (
                    clause_idx == 0
                    and re.search(r"维持|保持不变", clause)
                    and re.search(r"已经决定|已决定|已经通过|已通过", sentence)
                    and ("决议", ref) not in covered
                    and not PENDING.search(clause)
                    and not _SPECULATIVE.search(clause)
                    and not any(a["category"] == "决议" and a["text"] == clause for a in added)
                ):
                    fact = _fact("决议", clause, ref)
                    added.append(fact)
                    yield fact
                if (
                    not sentence.startswith(("会议决定", "最终决定", "决定"))
                    and (_DATE.search(clause) or _PLACE_DECISION.search(clause))
                    and not _PENDING_FULL.search(clause)
                    and not re.fullmatch(r"(?:确定了|确认了|敲定了)", clause)
                    and ("决议", ref) not in covered
                    and not COMMIT.match(sentence)
                    and not clause.startswith(("定在", "安排在"))
                    and not any(a["category"] == "决议" and a["text"] == clause for a in added)
                ):
                    fact = _fact("决议", clause, ref)
                    added.append(fact)
                    yield fact
                p_rest = re.sub(r"待定|未定|没定|还没|也没|仍|尚|未|下来|好了?|选定|决定|确定|确认|统一|商量好|商量|拿不准|拿不稳|大家", "", clause)
                p_rest = re.sub(r"[的了还\s，。；]", "", p_rest)
                p_text_clause = clause if len(p_rest) >= 2 else sentence
                if (
                    _PENDING_FULL.search(clause)
                    and not _resolved_by_decision_turn(p_text_clause, [ref], rows)
                    and not any(
                        x["category"] == "待确认" and ref in x["refs"]
                        and (_topics(re.sub(r"待定|未定|没定|还没|也没|仍|尚", "", p_text_clause)) & _topics(re.sub(r"待定|未定|没定|还没|也没|仍|尚", "", x["text"])))
                        for x in claims + added
                    )
                    and _topics(p_text_clause)
                    and (re.search(r"时间|日期|期限|排期|何时", p_text_clause) or _NON_TIME_OPEN.search(p_text_clause) or re.search(r"规则|范围|分组|对象", p_text_clause) or len(p_text_clause) <= 24)
                    and len(p_text_clause) <= 60
                    and not any(a["category"] == "待确认" and a["text"] == p_text_clause for a in added)
                ):
                    fact = _fact("待确认", p_text_clause, ref)
                    added.append(fact)
                    yield fact
                if (
                    ("议题", ref) not in covered
                    and ref not in decision_refs
                    and ref not in progress_refs
                    and len(clause) <= 120
                    and _PROGRESS_CLAUSE.search(clause)
                    and not _PAST_NEG.search(clause)
                    and not _is_static_decor_topic(clause)
                    and not re.search(r"(?:今天|今晚|明天|明早|下周)我?(?:来|要|将)", clause)
                ):
                    progress_refs.add(ref)
                    who = f"说话人{row['speaker']}" if row["speaker"] else "说话人待确认"
                    text = re.sub(r"^我", who, clause) if clause.startswith("我") else clause
                    fact = _fact("议题", text, ref)
                    added.append(fact)
                    yield fact


_OBJECTS = set("合同 通知 名单 项目 系统 清单 表格 预算 材料 文件 培训 上线 测试 发票 订单".split())


def _different_objects(earlier, later, common):
    # Do not match "西区合同" to "东区合同" on "区合" and "合同".
    for noun in common & _OBJECTS:
        left, right = (_topics(text.split(noun)[0]) for text in (earlier, later))
        if left and right and left.isdisjoint(right):
            return True
    return False


def _superseded(claim, changes, sources=None):
    category, text = claim["category"], claim["text"]
    if category not in ("行动项", "决议", "待确认"):
        return claim
    # Retain unaffected clauses of a compound decision, e.g. two different routes.
    raw_pieces = [p for p in re.split("[，；。]", text) if p]
    pieces = [
        p for p in raw_pieces
        if not (category == "行动项" and re.fullmatch(r"(?:刚才|刚刚)?(?:讲错|说错)了?|别等[^，。]{1,10}", p.strip()))
    ] or raw_pieces
    changed = len(pieces) != len(raw_pieces)
    owner_prefix = ""
    if category == "行动项":
        m = re.match(r"^(说话人\s*(?:\d+|待确认))[：:]?", text)
        if m:
            owner_prefix = m.group(1)
    kept = []
    kept_refs = set()
    for piece in pieces:
        label = piece
        if sources:
            exact = [r for r in claim["refs"] if r in sources and piece.strip() in sources[r]["text"]]
            if exact:
                p_refs = exact
            else:
                p_refs = [r for r in claim["refs"] if r in sources and (_topics(piece) & _topics(sources[r]["text"]))]
        else:
            p_refs = []
        if not p_refs:
            p_refs = list(claim["refs"])
        if category == "行动项" and len(pieces) > 1 and not label.startswith("说话人") and not re.match(
            r"^(?:租期|期限|费用|预算|为期|数量|时间|日期|其中|每人|每天|价格|金额)", label
        ):
            who_s = owner_prefix
            if not who_s and sources:
                sp = next((sources[r]["speaker"] for r in p_refs if r in sources and sources[r]["speaker"] and sources[r]["text"].strip().startswith("我")), None)
                if sp:
                    who_s = f"说话人{sp}"
            if who_s:
                label = who_s + re.sub(r"^我(?:也)?(?:负责)?(?:来)?", "", label)
        topic = _topics(label)
        for ref, later, terms, speaker in changes:
            common = terms.intersection(topic)
            if ref <= max(p_refs) or not common:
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
            kept.append(label)
            kept_refs.update(p_refs)
    dropped = len(kept) != len(pieces)
    if dropped:
        kept = [
            s for s in kept if not re.match(r"为期|租期|预算|限期|待|费用|期限|数量|其中|不含|每", s)
        ]
        if category == "待确认" and sources:
            src_topics = set()
            for r_id in claim["refs"]:
                if r_id in sources:
                    src_topics |= _topics(sources[r_id]["text"])
            kept = [
                s for s in kept
                if (_topics(s) & src_topics)
                and not re.fullmatch(
                    r"(?:具体|其他|相关)?(?:安排|事宜|细节|方案|情况)(?:还没|尚未|未)?(?:定|确定|确认|安排)?|还没(?:选定|定)",
                    s.strip(),
                )
            ]
    if not kept:
        return None
    if dropped or changed:
        out_refs = sorted(kept_refs) or claim["refs"]
        return dict(claim, text="，".join(kept), refs=out_refs)
    return claim




_PARAM_KEYS = ("租期", "期限", "预算", "价格", "单价", "押金")


def _stale_param_resolved(text, refs, decisions, sources):
    """An old 议题 stating a parameter value is superseded by a later 决议 with a conflicting value."""
    src_nums = set().union(*(_num_values(sources[i]["text"]) for i in refs if i in sources)) if refs else set()
    for key in _PARAM_KEYS:
        if key not in text:
            continue
        m_old = re.search(key + r"[^，。；0-9一二三四五六七八九十百千万两]{0,6}([0-9一二三四五六七八九十百千万两]+)", text)
        for d in decisions:
            if d.get("category") != "决议" or not d.get("refs") or not refs:
                continue
            if max(d["refs"]) <= max(refs):
                continue
            if key not in d["text"]:
                continue
            if len(_topics(text) & _topics(d["text"])) < 2:
                continue
            m_new = re.search(key + r"[^，。；0-9一二三四五六七八九十百千万两]{0,8}([0-9一二三四五六七八九十百千万两]+)", d["text"])
            if m_old and m_new and m_old[1] != m_new[1] and (m_new[1] in d["text"] or m_new[1] != m_old[1]):
                # Confirm source of later decision also has different numeric value for this parameter
                later_src = " ".join(sources[i]["text"] for i in d["refs"] if i in sources)
                if m_new[1] in later_src and not PENDING.search(later_src):
                    return True
    return False


_DECISIVE_TURN = re.compile(
    r"那就定了|定了|决定了|决定(?:按|用|在|由|不|采|取)|敲定|最后确认|最终确认|就这么|照常|取消|"
    r"不用(?:再)?(?:办|做|去|借|买|送|纠结)|不再(?:办|做|议)"
)
_STILL_OPEN_RE = re.compile(r"还没定|没定|没决定|尚未|待定|未定|不清楚|再议|还在[^，。]{0,8}(?:讨论|商量|研究)|看看再说")
_CORE_SKIP = {"时间", "日期", "安排", "事宜", "具体", "是否", "回话", "尚未", "还没", "确认", "决定"}



def _lookup_action_answered_later(action, rows):
    """True if a later source turn explicitly states the lookup/measurement was completed with a finding."""
    last_ref = max(action["refs"]) if action["refs"] else 0
    for r in rows:
        if r["id"] <= last_ref:
            continue
        rt = r["text"]
        if _XR_OPEN_SRC.search(rt) and not re.search(r"已|刚|全部", rt):
            continue
        if not re.search(r"查到了|已查明|查清了|查清楚|已经测|刚.*(?:测|量)|已测完|测完了|核对完|已量|点清了|全部点", rt):
            continue
        if _PENDING_FULL.search(rt):
            continue
        if sum(len(s) for s in _xr_cores(action["text"], rt) if s not in _CORE_SKIP) >= 4:
            return True
    return False


def _resolved_by_decision_turn(p_text, p_refs, rows):
    """True when a later non-pending turn explicitly decides an earlier open question/pending.

    Two safe matching modes:
    (a) yes/no predicate answer: later turn says '不<谓词>' and that predicate appears in pending;
    (b) parameter/object pending: longest shared subject cores total >= 4 chars (excluding generic words).
    """
    if not p_refs:
        return False
    last_ref = max(p_refs)
    for r in rows:
        if r["id"] <= last_ref:
            continue
        rt = r["text"]
        if _PENDING_FULL.search(rt) or _STILL_OPEN_RE.search(rt):
            continue
        is_decisive = bool(_DECISIVE_TURN.search(rt))
        is_conclusive = bool(re.search(r"已经查清楚|已查明|查到了|查清楚了|已查清|刚[^，。]{0,8}(?:量|测|查|点)(?:过|了)|(?:已经|已)(?:量|测)(?:过|完|了)", rt)) and not _XR_OPEN_SRC.search(rt)
        if not is_decisive and not is_conclusive:
            continue
        # (a) explicit negated predicate answering an open predicate
        if "是否" in p_text or "不" in p_text or "回话" in p_text:
            for m in re.finditer(r"不([一-龥]{2,3})", rt):
                cand = m[1]
                if cand in p_text:
                    return True
        # (b) substantive multi-char object cores shared
        cores = [c for c in _xr_cores(p_text, rt) if c not in _CORE_SKIP]
        tot = sum(len(c) for c in cores)
        if (is_decisive and tot >= 4) or (is_conclusive and tot >= 3):
            return True
    return False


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
        if category == "决议" and re.search(r"(?:待定|未定)$", text.strip("。 ")) and not _DATE.search(text) and not _CANCEL.search(text):
            claim = dict(claim, category="待确认")
            category = "待确认"
        if category == "行动项" and len(refs) == 1:
            src0 = sources[refs[0]]
            named = re.search(r"(?:的事|的任务|工作)交给([^，。；]{1,5})", src0["text"])
            if named and named[1] not in claim["text"] and re.match(r"^说话人\s*\d+", claim["text"]):
                claim = dict(claim, text=re.sub(r"^说话人\s*\d+", named[1], claim["text"], count=1))
            if src0["speaker"] and src0["text"].strip().startswith("我") and not named:
                claimed_owner = re.search(r"说话人\s*(\d+|待确认)", claim["text"])
                if claimed_owner and claimed_owner[1] != str(src0["speaker"]):
                    claim = dict(
                        claim, text=re.sub(r"说话人\s*(?:\d+|待确认)", f"说话人{src0['speaker']}", claim["text"], count=1)
                    )
            if "我" not in src0["text"] and re.search(r"决定|最后确认|最终确认", src0["text"]):
                if any(c["category"] == "决议" and set(c["refs"]) & set(refs) for c in list(initial) + list(review)):
                    continue
                claim = dict(claim, category="决议")
                category = "决议"
        if category == "行动项" and re.match(r"^说话人\s*\d+", claim["text"]):
            named_turns = []
            for r in rows:
                m = re.search(r"改由([^，。；]{2,4})负责", r["text"])
                if m and not m[1].startswith("说话") and m[1] not in ("他人", "专人", "别人", "有人") and (_topics(r["text"]) & _topics(claim["text"])):
                    if r["id"] in refs or abs(r["id"] - refs[0]) <= 3 or r["id"] < refs[0]:
                        named_turns.append(m[1])
            if named_turns and named_turns[0] not in claim["text"]:
                claim = dict(claim, text=re.sub(r"^说话人\s*\d+", named_turns[0], claim["text"], count=1))
        if category == "行动项" and len(refs) >= 2:
            m_own = re.match(r"^说话人\s*(\d+)", claim["text"])
            # Only single-owner single-task items; compound multi-owner items go to _split_multi_owner.
            if m_own and not re.search(r"[，；、]\s*说话人\s*\d+", claim["text"][m_own.end():]):
                cur_owner = int(m_own[1])
                cur_own_topics = set()
                for i in refs:
                    if i in sources and sources[i]["speaker"] == cur_owner:
                        cur_own_topics |= _topics(sources[i]["text"])
                cur_commits = any(
                    i in sources and sources[i]["speaker"] == cur_owner
                    and re.search(r"我[^，。]{0,6}(?:来|负责|去|做|交|办)|没问题|好的", sources[i]["text"])
                    for i in refs
                )
                if not cur_commits:
                    accepters = [
                        sources[i]["speaker"] for i in refs
                        if i in sources and sources[i]["speaker"] and sources[i]["speaker"] != cur_owner
                        and re.search(r"没问题|我[^，。]{0,4}(?:来|负责|接|办)|交给我", sources[i]["text"])
                        and (_topics(sources[i]["text"]) & cur_own_topics)
                        and not re.search(r"我不管|我不做|我不负责", sources[i]["text"])
                    ]
                    if accepters and len(set(accepters)) == 1:
                        claim = dict(claim, text=re.sub(r"^说话人\s*\d+", f"说话人{accepters[0]}", claim["text"], count=1))
                        text = claim["text"]
        if category == "议题" and _is_static_decor_topic(text):
            continue
        if category == "议题" and len(refs) > 1 and figures and set(refs) <= figures:
            continue
        if category == "议题" and _stale_param_resolved(text, refs, list(initial) + list(review), sources):
            continue
        if category == "议题" and refs:
            src_nums = set().union(*(_num_values(sources[i]["text"]) for i in refs if i in sources))
            text_nums = _num_values(re.sub(r"(?:说话人|发言人)\s*\d+", "", text))
            if text_nums - src_nums:
                # A number in the summary that none of its cited turns states is ungrounded.
                continue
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
            category == "议题" and not re.search(r"原定|原本|曾经", text)
            and (CHANGE.search(text) or "决定" in text or CHANGE.search(" ".join(sources[i]["text"] for i in refs)))
            and _superseded(dict(claim, category="决议"), changes, sources) is None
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
        if category == "待确认" and len(refs) == 1 and "是否" in text and not re.search(r"[？?]", sources[refs[0]]["text"]):
            candidates = [
                c.strip("。 ")
                for c in re.split(r"[，。；]", sources[refs[0]]["text"])
                if PENDING.search(c) and len(c) <= 50 and not _SPECULATIVE.search(c)
            ]
            related = [c for c in candidates if _topics(c) & _topics(text)] or candidates
            if related:
                chosen = min(related, key=len)
                claim = _fact("待确认", chosen, refs[0])
        if category == "待确认" and len(refs) == 1:
            pend_clauses = [
                c.strip("。 ") for c in re.split(r"[，。；]", sources[refs[0]]["text"])
                if _PENDING_FULL.search(c) and len(c) <= 30 and _topics(c) and not _SPECULATIVE.search(c)
                and not re.match(r"^(?:日期|时间|期限|排期)", c.strip())
                and (_topics(c) & _topics(claim["text"]))
            ]
            missing_q = [c for c in pend_clauses if _topics(c) - _topics(claim["text"])]
            if missing_q:
                claim = _fact("待确认", min(missing_q, key=len), refs[0])
        if category == "决议" and len(refs) == 1 and len(sources[refs[0]]["text"]) <= 120:
            raw_src = sources[refs[0]]["text"]
            raw_parts = [p.strip() for p in re.split(r"[，。；]", raw_src) if p.strip()]
            if any(re.match(r"^(?:撤回|撤销|取消)[^，。]{1,18}$", p) and p[:2] not in text for p in raw_parts):
                claim = _fact("决议", "，".join(raw_parts), refs[0])
                text = claim["text"]
        if category == "决议":
            assign = _ASSIGN_TASK_DEC.match(text)
            has_reassign = any("改由" in sources[i]["text"] for i in refs)
            if assign and (_ACTION_TIME.search(assign[3]) or has_reassign):
                owner_num = int(assign[2])
                commits = [
                    r for r in rows
                    if r["speaker"] == owner_num and COMMIT.search(r["text"])
                    and r["id"] >= min(refs) and not _SPECULATIVE.search(r["text"]) and not re.search(r"我不", r["text"])
                ]
                if commits:
                    raw = commits[-1]["text"]
                    pieces = [
                        p.strip("。 ") for p in re.split(r"[，。；]", raw)
                        if p.strip("。 ") and p.strip("。 ") not in ("我接手", "我来", "好的")
                    ]
                    action_body = "".join(p for p in pieces if not re.fullmatch(r"我负责|我来|我接手", p))
                    if not action_body.startswith("说话人"):
                        action_body = re.sub(r"^我来?", "", action_body)
                    claim = _fact("行动项", f"说话人{owner_num}" + action_body, commits[-1]["id"])
                    category = "行动项"
        if category == "行动项" and len(refs) == 1:
            src_t = sources[refs[0]]["text"].strip()
            is_q_req = bool(src_t.endswith(("?", "？")) or re.match(r"^(?:能请|能否|能不能|谁能|请问)", src_t))
            non_commit = (
                is_q_req
                or re.match(r"^(?:没有|不是|不用|不必)[，,]", src_t)
                or ("我" not in src_t and _DATE.search(src_t) and not re.search(r"负责|改由|交给", src_t))
                or (re.search(r"说话人\s*\d+\s*不(?:联系|再|做|发|买|订|去|用)", claim["text"]) and not re.search(r"负责取消|办理取消", claim["text"]))
                or (re.search(r"已经[^，。]{0,8}(?:签完|做完|完成|办完|好了|完了)", src_t) and not re.search(r"已|完", claim["text"]))
                or (re.search(r"暂不决定", claim["text"]) and not re.search(r"我(?:来|负责)", src_t))
            )
            if non_commit:
                if is_q_req and not any(x["category"] == "待确认" and refs[0] in x["refs"] for x in result):
                    result.append(_fact("待确认", src_t.rstrip("。 "), refs[0]))
                continue
            if src_t.startswith("我") and "，" in src_t and len(src_t) <= 60:
                for clause0 in [c for c in re.split("[，。]", src_t) if c.startswith("我")]:
                    body0 = re.sub(r"^我(?:来|负责)?", "", clause0)
                    found_v = [(body0.find(w), w) for w in _ACTION_VERBS if body0.find(w) >= 0]
                    if not found_v or not (_topics(clause0) & _topics(claim["text"])):
                        continue
                    verb_word = min(found_v, key=lambda x: x[0])[1]
                    if verb_word not in claim["text"]:
                        who0 = f"说话人{sources[refs[0]]['speaker']}" if sources[refs[0]]["speaker"] else "说话人待确认"
                        claim = _fact("行动项", who0 + re.sub(r"^我(?:来|负责)?", "", src_t), refs[0])
                        break
        if category == "议题" and len(refs) == 1 and sources[refs[0]]["text"].strip().endswith(("?", "？")):
            ans = [
                r for r in rows
                if refs[0] < r["id"] <= refs[0] + 2 and not r["text"].strip().endswith(("?", "？"))
                and (_topics(r["text"]) & _topics(text))
            ]
            if ans:
                claim = dict(claim, refs=sorted(set(refs) | {ans[0]["id"]}))
                refs = claim["refs"]
            else:
                continue
        if category == "决议" and len(refs) == 1 and len(sources[refs[0]]["text"]) <= 60:
            src_d = sources[refs[0]]["text"]
            if "定在" in src_d and not re.search(r"周[一二三四五六日天]|[月号]|下午|晚上|早上|\d+号", text) and re.search(r"周[一二三四五六日天]|\d+[月号]", src_d):
                claim = _fact("决议", src_d.rstrip("。"), refs[0])
                text = claim["text"]
        if category == "待确认":
            if "（" in text and _PENDING_FULL.search(text.split("（", 1)[0]):
                stripped_t = re.sub(r"（[^）]{1,40}）", "", text).strip()
                if stripped_t:
                    claim = dict(claim, text=stripped_t)
                    text = stripped_t
            answered_by_ref = next(
                (
                    r_id for r_id in refs
                    if _DATE.search(sources[r_id]["text"]) and re.search(r"确定|定在|定为|敲定", sources[r_id]["text"])
                    and not _PENDING_FULL.search(sources[r_id]["text"])
                    and re.search(r"周[一二三四五六日天]|[月号日]|下午|晚上|\d+", sources[r_id]["text"])
                ),
                None,
            )
            if answered_by_ref is not None:
                claim = _fact("决议", sources[answered_by_ref]["text"].rstrip("。"), answered_by_ref)
                category = "决议"
        if category == "待确认":
            ref_texts = [sources[i]["text"] for i in refs if i in sources]
            has_pending = any(_PENDING_FULL.search(t) for t in ref_texts)
            has_q = any(re.search(r"[？?]|吗", t) for t in ref_texts)
            if (not has_pending and not has_q) or _answered_question(refs, rows, sources) or _resolved_by_decision_turn(text, refs, rows):
                continue
        current = _superseded(claim, changes, sources)
        if current:
            result.append(current)
    for ref in sorted(figures):
        result.append(_fact("议题", sources[ref]["text"], ref))

    for candidate in review:
        category = candidate["category"]
        if category not in ("行动项", "决议", "分歧", "待确认") or (
            category == "行动项" and _NEGATIVE.search(candidate["text"])
        ):
            continue
        if category == "决议" and re.search(r"(?:待定|未定)$", candidate["text"].strip("。 ")) and not _DATE.search(candidate["text"]):
            candidate = dict(candidate, category="待确认")
            category = "待确认"
        if category == "待确认":
            if not candidate["refs"] or not all(
                i in sources and _PENDING_FULL.search(sources[i]["text"]) and not _SPECULATIVE.search(sources[i]["text"])
                for i in candidate["refs"]
            ):
                continue
            if _resolved_by_decision_turn(candidate["text"], candidate["refs"], rows):
                continue
            if any(
                c["category"] == "待确认" and (_topics(c["text"]) & _topics(candidate["text"]))
                for c in result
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
        current = _superseded(candidate, changes, sources)
        if current:
            result.append(current)
    for addition in _supplements(rows, result):
        current = _superseded(addition, changes, sources)
        if current:
            result.append(current)
    # Cross-category exact-text dedupe: when a model emits the same pending wording as both 议题 and 待确认, keep 待确认.
    pend_texts_norm = {
        re.sub(r"\s+|[。.]$", "", c["text"])
        for c in result if c["category"] == "待确认"
    }
    result = [
        c for c in result
        if not (
            c["category"] == "议题"
            and PENDING.search(c["text"])
            and re.sub(r"\s+|[。.]$", "", c["text"]) in pend_texts_norm
        )
    ]
    # Conservative closure for pure lookup/measurement actions answered later with concrete results.
    result = [
        c for c in result
        if not (
            c["category"] == "行动项"
            and re.search(r"查询|查一下|去问|核实|测一下|去测|测试|测量", c["text"])
            and not re.search(r"查明|查到|已测|测完|核对完|量过|量完", c["text"])
            and _lookup_action_answered_later(c, rows)
        )
    ]
    # Drop stale open-state 议题 (e.g. "还没检查完") once a later item states the conclusive completed fact.
    drop_open_topic = set()
    replacement_facts = []
    for i, p in enumerate(result):
        if p["category"] != "议题" or not _OPEN_IN_TOPIC.search(p["text"]):
            continue
        for j, d in enumerate(result):
            if i == j or d["category"] not in ("议题", "决议") or max(d["refs"]) <= max(p["refs"]):
                continue
            src_d = " ".join(sources[rid]["text"] for rid in d["refs"] if rid in sources)
            if _OPEN_IN_TOPIC.search(d["text"]) and not re.search(r"已|全部", d["text"]):
                continue
            if not (_CONCLUSIVE_FACT.search(d["text"]) or _CONCLUSIVE_FACT.search(src_d)):
                continue
            if sum(len(s) for s in _xr_cores(p["text"], d["text"])) >= 3:
                drop_open_topic.add(i)
                break
        if i not in drop_open_topic:
            for sr in rows:
                if sr["id"] <= max(p["refs"]) or not _CONCLUSIVE_FACT.search(sr["text"]):
                    continue
                if _PENDING_FULL.search(sr["text"]) or (_XR_OPEN_SRC.search(sr["text"]) and "已" not in sr["text"]):
                    continue
                if sum(len(s) for s in _xr_cores(p["text"], sr["text"])) >= 4:
                    drop_open_topic.add(i)
                    replacement_facts.append((sr, p["text"]))
                    break
    result = [x for i, x in enumerate(result) if i not in drop_open_topic]
    for sr, ptxt in replacement_facts:
        rtxt = sr["text"].rstrip("。")
        if len(rtxt) <= 80 and not any(
            x["category"] in ("议题", "决议") and sum(len(s) for s in _xr_cores(x["text"], rtxt)) >= 4
            for x in result
        ):
            result.append(_fact("议题", rtxt, sr["id"]))
    # Drop pure task-assignment "决议" duplicates when the task is already an action item.
    actions_now = [c for c in result if c["category"] == "行动项"]
    filtered = []
    for c in result:
        if c["category"] == "决议" and _ASSIGN_TASK_DEC.match(c["text"]) and any(
            a["text"].startswith(c_owners.group(0)) and (_topics(a["text"]) & _topics(c["text"]))
            for a in actions_now
            for c_owners in [re.match(r"^说话人\s*\d+", c["text"].split("由")[-1] if "由" in c["text"] else c["text"])]
        ):
            owner_m = re.search(r"由说话人\s*(\d+)", c["text"])
            if owner_m and any(
                f"说话人{owner_m[1]}" in a["text"].replace(" ", "") and (_topics(a["text"]) & _topics(c["text"]))
                for a in actions_now
            ):
                continue
        filtered.append(c)
    return _merge_overlapping_actions(_deduplicate(_split_tasks(filtered, sources), sources), sources)


def _merge_overlapping_actions(items, sources=None):
    """Merge duplicate actions for same owner/object; drop stale deadlines before later commitment."""
    items = list(items)
    if sources:
        drop_idx = set()
        for i, a in enumerate(items):
            if a["category"] != "行动项" or not re.search(r"说话人\s*\d+", a["text"]):
                continue
            ta = set(_ACTION_TIME.findall(a["text"]))
            for j, b in enumerate(items):
                if i == j or b["category"] != "行动项" or not re.search(r"说话人\s*\d+", b["text"]):
                    continue
                oa = re.search(r"说话人\s*(\d+)", a["text"])[1]
                ob = re.search(r"说话人\s*(\d+)", b["text"])[1]
                tb = set(_ACTION_TIME.findall(b["text"]))
                if oa == ob and ta and tb and ta.isdisjoint(tb) and len(_topics(a["text"]) & _topics(b["text"])) >= 2:
                    if max(a["refs"]) < max(b["refs"]):
                        later_src = sources.get(max(b["refs"]))
                        if later_src and "我" in later_src["text"]:
                            drop_idx.add(i)
                            break
        items = [x for i, x in enumerate(items) if i not in drop_idx]
    out = []
    for item in items:
        if item["category"] != "行动项":
            out.append(item)
            continue
        owners = re.findall(r"说话人\s*(\d+|待确认)", item["text"])
        times = set(_ACTION_TIME.findall(item["text"]))
        terms = _topics(item["text"])
        merged = False
        for idx, prev in enumerate(out):
            if prev["category"] != "行动项":
                continue
            p_owners = re.findall(r"说话人\s*(\d+|待确认)", prev["text"])
            p_times = set(_ACTION_TIME.findall(prev["text"]))
            if not owners or owners != p_owners or (times and p_times and times != p_times):
                continue
            if bool(_NEGATIVE.search(item["text"])) != bool(_NEGATIVE.search(prev["text"])):
                continue
            if len(terms & _topics(prev["text"])) >= 1 and (times & p_times or set(item["refs"]) & set(prev["refs"])):
                keep, drop = (item, prev) if len(item["text"]) >= len(prev["text"]) else (prev, item)
                out[idx] = dict(keep, refs=sorted(set(keep["refs"]) | set(drop["refs"])))
                merged = True
                break
        if not merged:
            out.append(item)
    return out


def _deduplicate(items, sources):
    unique = {}
    for item in sorted(items, key=lambda x: min(x["refs"])):
        if item["category"] == "决议" and re.fullmatch(r"(?:确定了|确认了|敲定了)[。.]?", item["text"]):
            continue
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
    out = []
    pstem = lambda s: re.sub(r"待定|未定|尚未|仍|还|可能|的|也|都|没|未|确定|敲定|须|需", "", s)
    for item in unique.values():
        if item["category"] == "待确认":
            t = item["text"].replace("可能待定", "待定").replace("可能未定", "未定")
            item = dict(item, text=t)
            stem = pstem(t)
            dup = next((o for o in out if o["category"] == "待确认" and pstem(o["text"]) == stem and len(stem) >= 3), None)
            if dup is not None:
                dup["refs"] = sorted(set(dup["refs"]) | set(item["refs"]))
                continue
        out.append(item)
    return out


def _split_multi_owner(item, sources):
    """Split an action item only when every owner segment maps to that owner's source turns."""
    parts = [p.strip() for p in re.split(r"[，；。]", item["text"]) if p.strip()]
    groups = []
    for p in parts:
        m = re.match(r"^说话人\s*(\d+|待确认)(?![\d])", p)
        if m:
            groups.append((m[1], [p[m.end():].strip(" ：")]))
        elif groups and p.startswith(("并", "同时", "另", "还")):
            groups[-1][1].append(p.lstrip("并"))
        elif p in ("我们",):
            continue
        else:
            return None
    owners = [g[0] for g in groups]
    if len(owners) < 2 or len(set(owners)) != len(owners) or not all(len(g[1]) for g in groups):
        return None
    emitted = []
    for owner, bodies in groups:
        who_num = int(owner) if owner.isdigit() else 0
        body = "，".join(bodies)
        candidates = [
            sources[r] for r in item["refs"]
            if r in sources and sources[r]["speaker"] == who_num and not sources[r]["text"].endswith(("？", "?"))
            and (_topics(body) & _topics(sources[r]["text"]))
        ]
        preferred = [r for r in candidates if "我" in r["text"] and not _SPECULATIVE.search(r["text"])]
        chosen = preferred or candidates
        if not chosen or len(body) > 700:
            return None
        text = f"说话人{owner}" + body
        emitted.append(_fact("行动项", text, *(r["id"] for r in chosen[:3])))
    return emitted


def _split_tasks(items, sources):
    """Split repeated first-person or explicit multi-owner commitments with unambiguous attribution."""
    for item in items:
        if item["category"] != "行动项":
            yield item
            continue
        multi = _split_multi_owner(item, sources)
        if multi is not None:
            yield from multi
            continue
        if len(item["refs"]) != 1:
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


def reconcile_light(rows, initial, review):
    """Conservative cross-section merge for advanced summaries.

    Trusts the model's tone, condition and ownership wording instead of applying
    the regex-driven rewrites and supplements built for small local models.
    Review items replace a matching initial item (same category, shared refs or
    strong topic overlap) or are appended when new; exact duplicates collapse.
    """
    result = [dict(c, refs=list(c["refs"])) for c in initial]

    def overlap(c, cand):
        shared = len(set(c["refs"]) & set(cand["refs"]))
        topics = len(_topics(c["text"]) & _topics(cand["text"]))
        return shared, topics

    for cand in review:
        matches = [
            (overlap(c, cand), idx)
            for idx, c in enumerate(result)
            if c["category"] == cand["category"]
            and (set(c["refs"]) & set(cand["refs"]) or len(_topics(c["text"]) & _topics(cand["text"])) >= 3)
        ]
        if matches:
            _, best_idx = max(matches)
            result[best_idx] = dict(cand, refs=list(cand["refs"]))
        else:
            result.append(dict(cand, refs=list(cand["refs"])))

    ordered = sorted(result, key=lambda x: min(x["refs"]))
    unique, seen_keys = [], set()

    def compact(t):
        return re.sub(r"\s+|[。.]$", "", t)

    for item in ordered:
        key = (item["category"], compact(item["text"]))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        dup_of = next(
            (
                kept for kept in unique
                if kept["category"] == item["category"]
                and set(kept["refs"]) & set(item["refs"])
                and compact(item["text"]) in compact(kept["text"])
            ),
            None,
        )
        if dup_of is None:
            unique.append(item)
    unique = _split_compound_assignment_decisions(unique)
    return _cross_resolve_light(unique, {r["id"]: r for r in rows})


_ASSIGN_PIECE = re.compile(r"^(.+?)(?:改由|交给|交由)(说话人\s*\d+|[^，。；]{1,4})负责$")
_INCOMPLETE_UNSET = re.compile(
    r"还没[^，。；]{0,8}(?:设置好|装好|修好|弄好|改好|调完|做完|完成|弄完)|"
    r"尚未[^，。；]{0,8}(?:设置好|完成|确定|装好|弄好)|没(?:有)?(?:设置|安装|修|弄)好"
)
_OPEN_IN_TOPIC = re.compile(r"尚未|还没|未确认|待定|未定|待查|是否")
_CONCLUSIVE_FACT = re.compile(
    r"已查明|已点清|全部点|点清|查清了|查到了|核对完|已测完|清点完|已经全部|"
    r"已[^，。]{0,8}(?:检查完|点完|查完|测完)|全部[^，。]{0,8}(?:检查完|点完|查完|测完|完成|好了)|"
    r"已经[^，。]{0,8}(?:修好|装好|设置好|刷好|换好|检查完)"
)


def _split_compound_assignment_decisions(items):
    """Split a 决议 item only when it mixes a person assignment clause with other decisions."""
    out = []
    for item in items:
        if item["category"] != "决议":
            out.append(item)
            continue
        pieces = [p.strip("。 ") for p in re.split(r"[，；]", item["text"]) if p.strip("。 ")]
        assigns, rest = [], []
        for p in pieces:
            am = _ASSIGN_PIECE.match(p)
            if am:
                assigns.append((am[1].strip(), am[2].strip()))
            else:
                rest.append(p)
        if not assigns or not rest:
            # Pure assignment clauses are left to model/prompt convention and rule-2 supersession;
            # only split when another independent decision clause shares the 决议 item.
            out.append(item)
            continue
        for obj, owner in assigns:
            owner_norm = re.sub(r"\s+", "", owner)
            body = re.sub(r"^(?:现在|现|最终|决定)", "", obj).strip(" ：:")
            act_text = f"{owner_norm}{body}" if body.startswith("负责") else f"{owner_norm}负责{body}"
            cand = _fact("行动项", act_text, *item["refs"])
            dup = any(
                x["category"] == "行动项" and owner_norm in x["text"]
                and len(_topics(x["text"]) & _topics(act_text)) >= 2
                for x in out + items
            )
            if not dup:
                out.append(cand)
        if rest:
            out.append(dict(item, text="，".join(rest)))
    return out


_XR_STRIP_LABEL = re.compile(r"说话人\s*\d+|发言人\s*\d+")
_XR_REASSIGN = re.compile(r"改由|转由|交由[^，。；]{0,10}承担|改派|不再由|取消|撤销|不再做|不用再")
_XR_RESOLVED_Q = re.compile(r"查到了|已查明|查清了|已经查到|核对完了|查明白|查清楚了|(?:刚|已经|已)[^。；，]{0,12}(?:测|问|查)(?:过|了)")
_XR_OPEN_SRC = re.compile(r"不清楚|还没|尚未|没定|待定|未定")
_XR_PENDING_IN_DEC = re.compile(r"待定|未定|尚未确定|待查")
_XR_GENERIC_CORES = {
    "负责", "完成", "不要", "不再", "必须", "就是", "还是", "一个", "一下", "我们", "你们",
    "下周", "本周", "下午", "上午", "中午", "晚上", "早上", "小时", "分钟", "要求", "需要",
    "数量", "份数", "时间", "日期", "方案", "方式", "确认", "尚未", "回话", "回复",
}
_XR_QUERY_ACT = re.compile(r"查询|查一下|去查|现场查|去问|核实|测一下|测试|去测|打电话")


def _xr_cores(a, b):
    """Maximal non-nested shared Chinese substrings (>=2 chars), speaker labels stripped."""
    aruns = re.findall(r"[一-龥]{2,}", _XR_STRIP_LABEL.sub("，", a))
    bruns = re.findall(r"[一-龥]{2,}", _XR_STRIP_LABEL.sub("，", b))
    candidates = []
    for ar in aruns:
        for br in bruns:
            for i in range(len(ar)):
                for j in range(len(br)):
                    k = 0
                    while i + k < len(ar) and j + k < len(br) and ar[i + k] == br[j + k]:
                        k += 1
                    if k >= 2:
                        candidates.append((k, ar[i:i + k]))
    candidates.sort(key=lambda x: -x[0])
    found = []
    for _, s in candidates:
        if s in _XR_GENERIC_CORES or s in found:
            continue
        if any(s != f and s in f for f in found):
            continue
        found.append(s)
    return found


def _cross_resolve_light(items, sources):
    """Cross-category supersession for merged minutes.

    Only removes an item when a separate, clear resolution item covers it:
    (1) a pending item answered/superseded by a decision (ref superset or later
        decision turn with shared subject cores); (2) an action superseded by a
        later explicit reassignment/cancellation decision; (3) a lookup action
        answered by a later verified finding. Speaker labels never count as cores.
    """
    # Reclassify "not yet completed/set" items misfiled as 议题 so pending rules apply to them too.
    reclassed = []
    for it in items:
        if it["category"] == "议题":
            src_t = " ".join(sources[r]["text"] for r in it["refs"] if r in sources)
            if _INCOMPLETE_UNSET.search(src_t) and not re.search(r"已(?:经)?(?:设置好|装好|修好|弄好|完成)", it["text"]):
                it = dict(it, category="待确认")
        reclassed.append(it)
    out = reclassed

    drop = set()
    for i, p in enumerate(out):
        if p["category"] != "待确认":
            continue
        for j, d in enumerate(out):
            if i == j or d["category"] not in ("决议", "议题") or _XR_PENDING_IN_DEC.search(d["text"]):
                continue
            shared = _xr_cores(p["text"], d["text"])
            tot = sum(len(s) for s in shared)
            later_refs = max(d["refs"]) > max(p["refs"])
            if d["category"] == "决议":
                superset_refs = set(p["refs"]).issubset(set(d["refs"]))
                if (superset_refs and tot >= 2) or (later_refs and tot >= 4):
                    drop.add(i)
                    break
            else:
                # Confirmed factual topic note resolving an older pending; never when still open.
                src_d = " ".join(sources[r]["text"] for r in d["refs"] if r in sources)
                if _XR_OPEN_WORDS.search(d["text"]) or _XR_OPEN_SRC.search(src_d):
                    continue
                if later_refs and tot >= 4:
                    drop.add(i)
                    break
    out = [x for i, x in enumerate(out) if i not in drop]
    rows_list = [sources[k] for k in sorted(sources)]
    out = [
        p for p in out
        if not (p["category"] == "待确认" and _resolved_by_decision_turn(p["text"], p["refs"], rows_list))
    ]

    drop = set()
    for i, a in enumerate(out):
        if a["category"] != "行动项":
            continue
        m_a_owner = re.match(r"^说话人\s*(\d+)", a["text"])
        for j, d in enumerate(out):
            if i == j or d["category"] not in ("决议", "行动项") or max(d["refs"]) <= max(a["refs"]):
                continue
            if d["category"] == "行动项":
                m_d_owner = re.match(r"^说话人\s*(\d+)", d["text"])
                if m_a_owner and m_d_owner:
                    if m_a_owner[1] == m_d_owner[1]:
                        continue
                elif m_a_owner:
                    # Role/team owner (e.g. 计量院工程师负责…): supersede only when explicitly different from 说话人X
                    role_m = re.match(r"^([^，。；]{2,12}?)(?:负责|接手)", d["text"])
                    if not role_m or role_m[1] == f"说话人{m_a_owner[1]}" or "说话人" in role_m[1]:
                        continue
            src_d = " ".join(sources[r]["text"] for r in d["refs"] if r in sources)
            if not _XR_REASSIGN.search(src_d):
                continue
            shared = _xr_cores(a["text"], src_d)
            tot = sum(len(s) for s in shared)
            if any(len(s) >= 3 for s in shared) or (len(shared) >= 2 and tot >= 4):
                drop.add(i)
                break
    out = [x for i, x in enumerate(out) if i not in drop]

    drop = set()
    for i, a in enumerate(out):
        if a["category"] != "行动项" or not _XR_QUERY_ACT.search(a["text"]):
            continue
        for j, r in enumerate(out):
            if i == j or r["category"] not in ("议题", "决议") or max(r["refs"]) <= max(a["refs"]):
                continue
            src_r = " ".join(sources[rid]["text"] for rid in r["refs"] if rid in sources)
            if not _XR_RESOLVED_Q.search(src_r) or _XR_OPEN_SRC.search(src_r):
                continue
            if sum(len(s) for s in _xr_cores(a["text"], r["text"])) >= 4:
                drop.add(i)
                break
    out = [x for i, x in enumerate(out) if i not in drop]

    # Drop stale open-state 议题 (e.g. "尚未清点完") once a later item states the conclusive fact on the same subject.
    drop = set()
    for i, p in enumerate(out):
        if p["category"] != "议题" or not _OPEN_IN_TOPIC.search(p["text"]):
            continue
        for j, d in enumerate(out):
            if i == j or d["category"] not in ("决议", "议题") or max(d["refs"]) <= max(p["refs"]):
                continue
            src_d = " ".join(sources[rid]["text"] for rid in d["refs"] if rid in sources)
            if _OPEN_IN_TOPIC.search(d["text"]) and not re.search(r"已|全部", d["text"]):
                continue
            if not (_CONCLUSIVE_FACT.search(d["text"]) or _CONCLUSIVE_FACT.search(src_d)):
                continue
            if sum(len(s) for s in _xr_cores(p["text"], d["text"])) >= 3:
                drop.add(i)
                break
        if i not in drop:
            for sr in rows_list:
                if sr["id"] <= max(p["refs"]) or not _CONCLUSIVE_FACT.search(sr["text"]):
                    continue
                if _PENDING_FULL.search(sr["text"]) or (_XR_OPEN_SRC.search(sr["text"]) and "已" not in sr["text"]):
                    continue
                if sum(len(s) for s in _xr_cores(p["text"], sr["text"])) >= 4:
                    drop.add(i)
                    break
    out = [x for i, x in enumerate(out) if i not in drop]

    # Merge near-duplicate pending items of the same subject, unioning their evidence refs.
    merged = []
    for item in out:
        if item["category"] != "待确认":
            merged.append(item)
            continue
        target = None
        for m in merged:
            if m["category"] != "待确认":
                continue
            tot = sum(len(s) for s in _xr_cores(m["text"], item["text"]))
            shared_refs = bool(set(m["refs"]) & set(item["refs"]))
            if tot >= 4 or (shared_refs and tot >= 2):
                target = m
                break
        if target is None:
            merged.append(dict(item, refs=list(item["refs"])))
        else:
            if len(item["text"]) > len(target["text"]):
                target["text"] = item["text"]
                target["kind"] = item["kind"]
                target["reason"] = item["reason"]
            target["refs"] = sorted(set(target["refs"]) | set(item["refs"]))
    return merged
