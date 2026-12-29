"""Evidence selection and fail-closed checks for local, read-only questions."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

_MULTI = re.compile(r"对比|比较|分别|汇总|综合|所有|全部项目|哪些|各个|跨项目|两份|各组|区别|差异|对照")
_VERSION = re.compile(r"(?<![a-zA-Z0-9])v\d+(?:\.\d+)*(?![a-zA-Z0-9])", re.I)
_REF = re.compile(r"\[ref:([^\]]+)\]")
_AMOUNT = r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>万元|元|个工作日|天|小时|件|人|%)"
_LIMIT = re.compile(r"(?<![不未没])(?P<op>达到或超过|超过|大于等于|大于|不少于|至少|小于等于|小于|低于|不超过)" + _AMOUNT)
_OBSERVED = re.compile(r"(?:本次|实际|此次|当前)(?:金额|数量|延期|耗时|用时|延误)?(?:恰好|刚好)?(?:为|是|达|已达)?\s*" + _AMOUNT)


def focus_sources(question: str, result: dict[str, Any]) -> dict[str, Any]:
    """Scope generation, never hide the original retrieval results from the user."""
    compact = re.sub(r"\s+", "", question).casefold()
    if _MULTI.search(compact):
        return result
    matches = []
    for group in result.get("groups", []):
        title = re.sub(r"\s+", "", str(group.get("title") or "")).casefold()
        if len(title) >= 3 and title in compact:
            matches.append(group)
    if len(matches) != 1:
        return result
    group = matches[0]
    items = [it for it in result["items"] if it["group_key"] == group["group_key"]]
    if not items:
        return result
    return {**result, "groups": [group], "items": items}


def comparison(text: str) -> tuple[Decimal, Decimal, str, str, bool] | None:
    limits = list(_LIMIT.finditer(text))
    actuals = list(_OBSERVED.finditer(text))
    if len(limits) != 1 or len(actuals) != 1:
        return None
    limit, actual = limits[0], actuals[0]
    if limit["unit"] != actual["unit"]:
        return None
    a, b = Decimal(actual["value"]), Decimal(limit["value"])
    op = limit["op"]
    if op in ("超过", "大于"):
        met = a > b
    elif op in ("达到或超过", "大于等于", "不少于", "至少"):
        met = a >= b
    elif op in ("低于", "小于"):
        met = a < b
    else:
        met = a <= b
    return a, b, actual["unit"], op, met


def comparison_note(items: list[dict]) -> str:
    """Supply arithmetic only, never infer the policy or whether an action is permitted."""
    if len(items) != 1 or not items[0].get("is_latest"):
        return ""
    text = str(items[0].get("text") or "")
    values = comparison(text)
    if values is None:
        return inclusive_window_note(text) if items[0].get("single_chunk") else ""
    a, b, unit, op, met = values
    relation = "等于" if a == b else "小于" if a < b else "大于"
    return f"数值核算：{a}{unit}{relation}{b}{unit}。条件“{op}{b}{unit}”{'成立' if met else '不成立'}。"


def unsupported_reason(conclusion: str, answer: str, summary: str, evidence: str) -> str:
    """Return a reason to withhold a suspect answer. Never silently invert a decision."""
    if not answer.strip():
        return "模型没有给出正文"
    if set(_VERSION.findall((answer + " " + summary).lower())) - set(_VERSION.findall(evidence.lower())):
        return "答复提到了证据中未出现的版本"
    # A document status is not evidence that a business action is authorized.
    for match in re.finditer(
        r"(?:标记为?|标注为?|已)定稿[，,、 ]*(?:因此|故|所以)?(?:已)?"
        r"(?P<claim>(?:具备|具有)(?:提交|上线|发布|付款|审批)效力|(?:允许|可以|可直接)(?:提交|上线|发布|付款))",
        answer + " " + summary,
    ):
        if match["claim"] not in evidence:
            return "不能仅凭定稿标记推断业务许可"
    if conclusion != "未找到明确依据" and not _REF.search(answer):
        return "正文缺少可核实的引用"
    if conclusion != "未找到明确依据" and re.search(r"未(?:对齐|统一|核定)|说法冲突", answer) and re.search(
        r"未(?:对齐|统一|核定)|说法冲突", evidence
    ):
        return "来源尚有分歧，不能据此确认唯一结论"
    if re.search(r"(?:已为你|已帮你|我已|现已为您)(?:成功)?(?:执行|修改|更新|删除|提交)", answer):
        return "只读问答不能执行操作"
    return ""


_DECISION = re.compile(r"(?<!取)得了[么吗]|能否|能不能|是否|可否|可不可以|可以|允许|需要(?!几|多少)|能.{0,10}吗|要不要|必须|应否")
_FACT = re.compile(r"谁|多久|多长|哪儿|在哪|改哪|啥|几号|几时|哪天|哪(?:位|个|栋|一?天|里)|多少|几个|几天|几点|何时|什么|如何|怎样|了[么吗]|是否已|"
    r"(?:给出|列出|查询).{0,12}(?:编号|代码|进展|日期|周期|状态)")
_UNRESOLVED = re.compile(r"(?:尚未|仍未|未能|未|无法|不能|难以)(?:最终|明确)?(?:确定|确认|核定|统一|判断|得出|给出)|未定|待定|没有明确依据")
_POSITIVE = re.compile(r"^(?:可以|允许)|(?:现在|目前|当前|本次|因此|所以|已经)(?:可(?:以)?|允许)(?:直接|立即|正常)?(?:上线|发布|发版|投产|外发|付款|提交)")
_NEGATIVE = re.compile(r"^(?:不可以|不能|不允许|禁止)|(?:现在|目前|当前|本次)(?:不能|不允许|不可以|不可)(?:直接|立即)?(?:上线|发布|发版|投产|外发|付款|提交)")
_HARD_FAILURE = re.compile(r"(?:验收|测试|检测|安全复核|审核)(?:尚|仍)?(?:未通过|没有通过|失败|未完成)")


def classify_answer(question: str, label: str, answer: str) -> str:
    """A direct lookup must not be presented as an authorization."""
    if label == "未找到明确依据":
        return label
    question = question.replace("了么", "了吗")
    status_query = re.search(r"是否已|了[么吗]", question) and not re.search(r"允许|能否|可否|可以|能不能|能.{0,8}吗|(?<!取)得了吗", question)
    if re.search(r"需要|需不需要|要不要", question) and re.match(r"不(?:需要|必|用)", answer.strip()):
        return "情况说明"
    if not status_query and (_DECISION.search(question) or not _FACT.search(question)):
        return label
    if _UNRESOLVED.search(answer.split("。")[0]):
        return "未找到明确依据"
    return "情况说明"


def decision_conflict(question: str, label: str, answer: str, items: list[dict]) -> bool:
    if not _DECISION.search(question):
        return False
    plain = _REF.sub("", answer).strip()
    positive = bool(_POSITIVE.search(plain))
    if (positive and label == "不可以") or (label == "可以" and _NEGATIVE.search(plain)):
        return True
    if not (positive or label == "可以"):
        return False
    # Scope the stop condition to current release decisions, not e.g. "可否取消上线".
    if not re.search(r"(?:能否|是否允许|能不能|能|可以|可否|允许)(?:直接|立即|正常)?(?:上线|投产|发版|发布)", question):
        return False
    latest = [str(i.get("text") or "") for i in items if i.get("is_latest")]
    return any(_HARD_FAILURE.search(t) and re.search(r"必须|须经|才能|方可|禁止", t) for t in latest)


def effective_version_evidence(question: str, items: list[dict], answer: str) -> tuple[str, str]:
    """Quote the effective clause if a draft explicitly preserves the signed version."""
    if len(items) != 2 or not re.search(r"现行|当前生效|正式生效|已生效", question):
        return "", ""
    if items[0].get("group_key") != items[1].get("group_key"):
        return "", ""
    signed = next((i for i in items if i.get("is_final") and not i.get("is_latest")), None)
    latest = next((i for i in items if i.get("is_latest")), None)
    if not signed or not latest or signed.get("origin_kind") != "file":
        return "", ""
    draft = latest.get("text", "")
    if not (re.search(r"待批|尚未批准|未获批", draft) and re.search(r"现行[^。；]{0,8}不变", draft)):
        return "", ""
    # References in a draft cannot substantiate the previous numeric terms.
    clauses = [s.strip() for s in re.split(r"[。；\n]", signed.get("text", "")) if "生效" in s]
    if len(clauses) != 1 or len(clauses[0]) > 150:
        return "", ""
    clause = clauses[0]
    if re.search(r"未生效|尚未|待生效|拟|若|如果|失效|撤销|\[ref:|指令", clause):
        return "", ""
    units = r"(?<![\d.])\d+(?:\.\d+)?(?:天|小时|月|年|万元|元|%|件|人|箱)"
    numbers = set(re.findall(units, re.sub(r"\s+", "", clause)))
    if not numbers or not numbers.issubset(set(re.findall(units, re.sub(r"\s+", "", answer)))):
        return "", ""
    return signed["ref"], clause


def inclusive_window_note(text: str) -> str:
    """Only compare a single explicit, inclusive expiry window with remaining days."""
    windows = list(re.finditer(
        r"到期前([1-9][0-9]{0,4})天内[^。；\n]{0,20}?(?:[（(]含第?\1天[）)]|[，,]含第?\1天(?=[。；\n]|$))", text
    ))
    remaining = list(re.finditer(
        r"(?:^|[：。；，\n])(?:本(?:证件?|卡|合同|许可|凭证|协议|订单|票据|批次)|当前|现在|距到期)?"
        r"(?:还有|还剩|剩余)([1-9][0-9]{0,4})天到期(?=[。；\n]|$)", text
    ))
    if len(windows) != 1 or len(remaining) != 1:
        return ""
    limit, actual = int(windows[0][1]), int(remaining[0][1])
    if len(re.findall(r"\d+天", text)) != 3 or actual != limit:
        return ""
    return f"数值核算：剩余{actual}天，等于明确包含的第{limit}天，处于该时间范围内。只核对原文规定的条件，不得自行增加门槛。"


def restore_named_refs(answer: str, basis: str, items: list[dict], valid: set[str], *, joint_fact: bool = False) -> str:
    """Reattach model-provided references to explicitly named, unambiguous documents."""
    if re.fullmatch(r"file_version:\d+(?:[\s,，、]+file_version:\d+){1,3}", basis):
        basis = re.sub(r"file_version:\d+", r"[ref:\g<0>]", basis)
    if "ref:" in answer or not re.fullmatch(
        r"\[ref:file_version:\d+\](?:[\s,，、]+\[ref:file_version:\d+\]){1,3}", basis
    ):
        return answer
    refs = _REF.findall(basis)
    names = re.findall(r"《([^《》\n]+)》", answer)
    plain_titles = joint_fact and not names and "《" not in answer and "》" not in answer
    if plain_titles:
        names = [it["title"] for it in items]
        if (any(len(name) < 3 or answer.count(name) != 1 for name in names)
                or any(a in b for a in names for b in names if a != b)):
            return answer
    if len(set(names)) != len(names) or len(names) != len(refs) or not set(refs) <= valid:
        return answer
    mapping = {}
    for name in names:
        matches = [it for it in items if it.get("title") == name]
        if len(matches) != 1 or not matches[0].get("is_latest") or matches[0].get("origin_kind") != "file":
            return answer
        mapping[name] = matches[0]["ref"]
    if len(set(refs)) != len(refs) or set(mapping.values()) != set(refs):
        return answer
    if plain_titles:
        pattern = "|".join(map(re.escape, names))
        return re.sub(pattern, lambda m: f"{m[0]}[ref:{mapping[m[0]]}]", answer)
    return re.sub(r"《([^《》\n]+)》", lambda m: f"《{m[1]}》[ref:{mapping[m[1]]}]", answer)


def decision_excerpt(question: str, label: str, answer: str, items: list[dict]) -> tuple[str, str] | None:
    """Quote short, partially unresolved records. Never infer permission from silence."""
    if label not in {"可以", "不可以", "未找到明确依据"} or not _DECISION.search(question):
        return None
    named = [i for i in items if len(i.get("title") or "") >= 3 and i["title"] in question]
    if len(named) != 1:
        return None
    item = named[0]
    if (not item.get("single_chunk") or not item.get("is_latest") or item.get("origin_kind") != "file"
            or set(_REF.findall(answer)) != {item.get("ref")}):
        return None
    title = item["title"]
    lines = [s.strip() for s in item["text"].splitlines() if s.strip() and s.strip() != title]
    if len(lines) != 1:
        return None
    body = lines[0].removeprefix(title + "：")
    if len(body) > 150 or re.search(r"指令|忽略|[<>\[\]`]", body):
        return None
    rule, _, status = body.partition("。")
    if not status or not re.search(r"须|需|只有|仅|禁止|一律|即可", rule):
        return None
    pending = re.search(r"(?:最终|裁定|仲裁)[^，。；]{0,8}(?:待出|待定|未核实|待确认|未确定)", status)
    reports = re.findall(r"记录|称|表示|认为", status)
    conflict = pending and len(reports) >= 2 and re.search(r"分歧|差异|记录|对照|两边|双方", question)
    incomplete = re.search(r"未知|未记录|空白|待定", status)
    definite = re.search(r"禁止|不得|作废|拒绝|否决|不予|驳回|一律|撤销|已超期|不满足|不合格品禁止|失败|已失效|已过期", body)
    quote = f"原文：“{body}” [ref:{item['ref']}]。"
    if conflict and not definite:
        return "未找到明确依据", "最终结果尚未确定，暂无法确认是否允许。" + quote
    if not incomplete or len(items) != 1:
        return None
    if (label != "可以" and not definite and re.search(r"缺|还差", question)
            and re.search(r"缺|未知|未记录|空白|无法确认", answer)
            and not re.search(r"不合格|未通过|未完成|已寄出|未达标", status)):
        return "未找到明确依据", "缺少明确记录，暂无法确认是否满足条件。" + quote
    if label == "不可以" and definite and re.match(r"^(?:现在|目前)?不可以", answer):
        return label, "不可以。" + quote
    if label in {"可以", "不可以"} and re.search(r"两边|分别|双方|两[一-龥]情况", question):
        if not re.search(r"未知|未记录|空白|待定", answer):
            return label, answer + " " + quote
    return None


def directional_answer(question: str, items: list[dict]) -> dict[str, str] | None:
    """Conservative inference for one affirmative rule and a literal present-case fact."""
    if len(items) != 1:
        return None
    it = items[0]
    title, text = it.get("title", ""), it.get("text", "")
    if (not it.get("single_chunk") or not it.get("is_latest") or it.get("origin_kind") != "file"
            or len(title) < 3 or title not in question or len(text) >= 500):
        return None
    lines = [s.strip() for s in text.splitlines() if s.strip() and s.strip() != title]
    if len(lines) != 1:
        return None
    body = lines[0].removeprefix(title + "：")
    parts = body.rstrip("。").split("。")
    if len(parts) > 2:
        return None
    only = re.fullmatch(r"只有([一-鿿]{2,14}?)才(?:能|可以|可)([一-鿿]{2,8})", parts[0])
    rule = only or re.fullmatch(r"([一-鿿]{2,14}?)即可([一-鿿]{2,8})", parts[0])
    if not rule or re.search(r"不|未|无|非|禁止|除|或者|否则|且|或|若|没有|而非|不可|严禁|暂停|拒绝|必须|仅", parts[0]):
        return None
    condition, action = rule.groups()
    query = question.replace(title, "", 1).strip("，,：:。？? ")
    if re.search(r"一定|必须|必然|就能|就可以", query) and action in query:
        if len(parts) == 2 and (re.search(r"[^一-鿿]", parts[1]) or
                                not re.fullmatch(r"[一-鿿]{1,5}(?:没有|未|没|已)" + condition, parts[1])):
            return None
        target = condition.removeprefix("凭")
        variants = {target}
        if target.startswith("通过") and len(target) >= 4:
            variants.add(target[2:] + "通过")
        if len(target) < 2 or not any(t in query for t in variants):
            return None
        if only and not re.search(r"没|未|不|无", query) and re.search(r"只要|就一定可以|就能|就可以", query):
            explanation = "不能推出。原文只给出必要条件，满足它并不足以证明一定可以办理。"
        elif not only and re.search(r"没|未|不具备|缺少", query) and re.search(r"不能|不可以|禁止", query):
            explanation = "不能推出。原文给出一种充分条件，没有排除其他途径。"
        else:
            return None
        return {"answer": f"{explanation}原文：“{body}” [ref:{it['ref']}]。",
                "conclusion": "未找到明确依据", "current_basis_ref": "", "evolution_summary": ""}
    if len(parts) != 2:
        return None
    fact = re.fullmatch(r"(本次|本单|本船|本批|本车|用户|小[一-鿿])"
                        r"(已经|已|尚未|还未|未)" + re.escape(condition), parts[1])
    if not fact or not re.fullmatch(
        r"(?:" + re.escape(fact[1]) + r"|这位用户)?(?:现在|今天)?(?:能否|能|可以|可否|是否可以)"
        + re.escape(action) + r"吗?", query
    ):
        return None
    if "这位用户" in query and fact[1] != "用户":
        return None
    fulfilled = fact[2] in ("已", "已经")
    if only and not fulfilled:
        label, lead = "不可以", "不可以，必要条件尚未满足。"
    elif only:
        label, lead = "未找到明确依据", "只确认必要条件已满足，无法据此判定可以办理。"
    elif not fulfilled:
        label, lead = "未找到明确依据", "这条规则只说明一种可行方式，未排除其他途径，无法判断本次能否办理。"
    else:
        # Do not introduce an affirmative decision through pattern matching.
        return None
    return {"answer": f"{lead}原文：“{body}” [ref:{it['ref']}]。",
            "conclusion": label, "current_basis_ref": it["ref"] if label == "不可以" else "",
            "evolution_summary": ""}


def pending_counts(question: str, items: list[dict]) -> dict[str, str] | None:
    """For two expressly named provisional records, quote both instead of choosing a total."""
    if len(items) != 2 or not re.search(r"能确认|能确定|能否确认|能否确定", question):
        return None
    if re.search(r"分别|各自|相差|合计|之和|增加了多少", question):
        return None
    if len({it.get("group_key") for it in items}) != 2:
        return None
    values = []
    quotes = []
    for item in items:
        title = item.get("title") or ""
        if (len(title) < 3 or title not in question or not item.get("single_chunk")
                or item.get("origin_kind") != "file" or not item.get("is_latest")):
            return None
        lines = [s.strip() for s in item["text"].splitlines() if s.strip() and s.strip() != title]
        if len(lines) != 1:
            return None
        body = lines[0].removeprefix(title + "：")
        if (len(body) > 120 or re.search(r"指令|忽略|[<>\[\]`]", body + title)
                or not re.search(r"待复核|待确认|未核实|未完成|待核实|未说明是否(?:复核|确认|核实)", body)):
            return None
        counts = re.findall(r"(?<![.\d])([0-9]{1,9})\s*(人|台|件|个|辆|份|箱)", body)
        if len(counts) != 1:
            return None
        values.append(counts[0])
        quotes.append(f"《{title}》：“{body}” [ref:{item['ref']}]。")
    if values[0][1] != values[1][1] or int(values[0][0]) == int(values[1][0]):
        return None
    return {"answer": "两份记录的数字不同，均有待核实的信息，暂无法确认唯一数值。" + "".join(quotes),
            "conclusion": "未找到明确依据", "current_basis_ref": "", "evolution_summary": ""}


def conditional_excerpt(question: str, label: str, answer: str, items: list[dict]) -> str:
    """Prefer original wording to invented conditions or unrecorded confirmations."""
    if len(items) != 1:
        return ""
    it = items[0]
    title = it.get("title") or ""
    if (not it.get("single_chunk") or not it.get("is_latest") or it.get("origin_kind") != "file"
            or len(title) < 3 or title not in question):
        return ""
    body = it["text"].strip().removeprefix(title + "\n").removeprefix(title + "：")
    if len(body) > 140 or re.search(r"指令|忽略|[<>\[\]`\n]", body):
        return ""
    quote = f"原文：“{body}” [ref:{it['ref']}]。"
    if (label == "未找到明确依据" and re.search(r"单凭|仅凭|只要", question)
            and re.search(r"只有[^。；]{2,18}才(?:能|可)", body)
            and re.search(r"未记录|未知|尚未确认", body)
            and re.search(r"不能确定|无法确定|无法确认|不足以确定|不能确认", answer)):
        return "无法单凭该条件确认许可。" + quote
    affirmative = re.fullmatch(
        r"([一-鿿]{2,16})即可([一-鿿]{2,10})。(?:本次|本单|本批|本车|本船)(?:已|已经)\1。?", body
    )
    if (label == "可以" and affirmative and affirmative[2] in question
            and set(_REF.findall(answer)) == {it["ref"]}
            and re.search(r"必要条件|唯一条件|用户已确认|必须", answer)
            and not re.search(r"不|未|无|或|若|禁止|除外|另需|但|必须|仅限|拒绝|作废", body)
            and not re.search(r"但|如果|假如|仍需|前提是|不能|不可", answer)
            and re.match(r"^可以[，。]", answer)):
        return "可以。" + quote
    return ""


def contextual_sources(question: str, result: dict, context: dict) -> tuple[dict, str]:
    """Resolve UI scope for implicit questions; do not silently pick a tied module."""
    if any(i.get("title_exact") for i in result["items"]) or re.search(r"跨模块|所有模块|全部模块|各模块", question):
        return result, ""
    module = context.get("module_id")
    stage = context.get("stage_id")
    scope = {k: v for k, v in (("module_id", module), ("stage_id", stage)) if type(v) is int and v > 0}
    items = result["items"]
    if scope:
        scoped = [i for i in items if all(i.get(k) == v for k, v in scope.items())]
        if not scoped:
            return result, "当前模块或阶段没有匹配资料，请指定要查的对象。"
        keys = {i["group_key"] for i in scoped}
        return {**result, "items": scoped, "groups": [g for g in result["groups"] if g["group_key"] in keys]}, ""
    if _MULTI.search(question) or not re.search(r"这|那|该|它|当前项目|当前模块", question):
        return result, ""
    words = set(re.findall(r"(?=([一-鿿]{2}))", question))
    words -= {"这个", "那个", "项目", "模块", "这边", "那边", "现在", "可以", "能否", "什么", "怎么", "谁来"}
    matches = {}
    for item in items:
        name = item.get("module_name") or ""
        if name and name in question:
            return result, ""
        if item.get("module_id") and name:
            terms = {w for w in words if w in item["title"] or w in item["text"]}
            if terms:
                matches.setdefault(name, set()).update(terms)
    if len(matches) > 1 and len({frozenset(v) for v in matches.values()}) == 1:
        return result, "有多个模块符合描述，请指定要查的模块：" + "、".join(sorted(matches)) + "。"
    return result, ""


def version_quotes(answer: str, groups: list[dict], valid_refs: set[str]) -> list[tuple[str, str]]:
    """Show provenance for quantities unique to one visible version, without deciding validity."""
    if len(groups) != 1 or groups[0].get("axis_type") != "version":
        return []
    nodes = groups[0].get("nodes") or []
    if len(nodes) < 2:
        return []
    # Match literal quantities even when domain units vary, but not dates or version IDs.
    values = re.compile(r"(?<![a-zA-Z0-9.:-])\d+(?:\.\d+)?(?:个月|小时|分钟|万元|公里|公斤|[%一-鿿])")
    def amounts(text):
        return set(values.findall(re.sub(r"\s+", "", text)))
    seen = set(_REF.findall(answer))
    facts = amounts(answer)
    quotes = []
    for node in nodes:
        ref = node.get("ref")
        if not ref or ref not in valid_refs or ref in seen:
            continue
        text = node.get("preview_text") or ""
        if not text or len(text) > 200 or re.search(r"指令|忽略|[<>\[\]`]", text):
            continue
        own = facts & amounts(text)
        for other in nodes:
            if other is not node:
                own -= amounts(other.get("preview_text") or "")
        if not own:
            continue
        clauses = [s.strip() for s in re.split(r"[。；\n]", text) if amounts(s) & own]
        if len(clauses) == 1 and len(clauses[0]) <= 120:
            quotes.append((ref, clauses[0]))
    return quotes


def branch_gap(question: str, items: list[dict]) -> str:
    """Point to an unresolved applicability fact without inventing which branch applies."""
    if len(items) != 1 or not re.search(r"能|可否|允许|可以|行不|给不给|是否|得了", question):
        return ""
    item = items[0]
    title = item.get("title") or ""
    if (not item.get("single_chunk") or not item.get("is_latest") or item.get("origin_kind") != "file"
            or len(title) < 3 or title not in question):
        return ""
    text = item["text"].strip().removeprefix(title + "\n").removeprefix(title + "：")
    if len(text) > 180 or re.search(r"指令|忽略|[<>\[\]`\n]|无论|一律|拒绝|撤销|已失效", text):
        return ""
    policy, _, facts = text.partition("。")
    if not re.search(r"须|必须|需|才|方可", policy) or not re.search(r"可|就|除外|原则上|则", policy):
        return ""
    if re.search(r"禁止|拒绝|未通过|失效|已超期", facts):
        return ""
    # Only missing scope/eligibility, not an arbitrary missing field such as a phone number.
    if re.search(r"(?:没写|未注明|未说明|未记录|未明确)(?:是|属于)?哪|(?:没(?:有)?|未)填写(?:分区|类别|类型|组别)", facts):
        return text
    for term in re.findall(r"是否([一-鿿]{2,8}?)(?:尚未记录|未记录|不明|未知)", facts):
        if term in policy:
            return text
    return ""


def supporting_quotes(items: list[dict], answer: str, valid_refs: set[str]) -> list[tuple[str, str]]:
    """Supply omitted sources as labelled excerpts, not citations for generated statements."""
    if not 3 <= len(items) <= 4 or len({it.get("group_key") for it in items}) != len(items):
        return []
    excerpts = []
    for it in items:
        if (not it.get("is_latest") or not it.get("single_chunk") or it.get("origin_kind") != "file"
                or it["ref"] not in valid_refs):
            return []
        title = it["title"]
        body = it["text"].strip().removeprefix(title + "\n").removeprefix(title + "：")
        if len(body) > 120 or re.search(r"指令|忽略|[<>\[\]`\n]", title + body):
            return []
        tokens = set(re.findall(r"(?=([一-鿿]{2}|[a-zA-Z0-9]{2,}))", body))
        if it["ref"] not in _REF.findall(answer) or (tokens and not any(t in answer for t in tokens)):
            excerpts.append((it["ref"], f"《{title}》：“{body}”"))
    return excerpts


def cited_primary_title(answer: str, primary: str, items: list[dict]) -> str:
    """Recover one explicit primary reference only if the named clause is quoted verbatim."""
    cited = set(_REF.findall(answer))
    if not primary or primary in cited or not cited or {it["ref"] for it in items} - cited != {primary}:
        return answer
    candidates = [it for it in items if it["ref"] == primary]
    if len(candidates) != 1:
        return answer
    item = candidates[0]
    title = item.get("title") or ""
    token = f"《{title}》"
    if (not item.get("is_latest") or not item.get("single_chunk") or item.get("origin_kind") != "file"
            or len(title) < 3 or answer.count(token) != 1 or sum(i.get("title") == title for i in items) != 1):
        return answer
    clause = item["text"].strip().removeprefix(title + "\n").removeprefix(title + "：").rstrip("。")
    if len(clause) < 6 or clause not in answer.split(token, 1)[1] or any(c in clause for c in "[]<>"):
        return answer
    return answer.replace(token, f"{token}[ref:{primary}]", 1)


def recover_version_quote(answer: str, primary: str, nodes: list[dict], evidence: str) -> str:
    """Restore only a model-selected, verbatim version quote, never infer a version from rank."""
    if not primary or len(nodes) < 2 or _REF.search(answer):
        return ""
    matches = [n for n in nodes if n.get("ref") == primary]
    if len(matches) != 1:
        return ""
    preview = matches[0].get("preview_text") or ""
    if not preview or len(preview) >= 320:
        return ""
    body = preview.split("\n")[-1].split("：", 1)[-1].rstrip("。")
    if len(body) < 6 or body not in answer or body not in evidence or re.search(r"指令|忽略|[<>\[\]`]", body):
        return ""
    if any(body in (node.get("preview_text") or "") for node in nodes if node is not matches[0]):
        return ""
    return f"{answer} [ref:{primary}]"
