"""Final evidence checks for task timing, status and repeated site observations."""

import re
from collections import defaultdict

from app.modules.meetings.minute_review import (
    _SPECULATIVE,
    CHANGE,
    _clauses,
    _fact,
    _superseded,
    _topics,
)

_TIME = re.compile(
    r"(?:今天|今日|明天|明日|后天|今晚|明早|明晚|会后|[上下本这]?(?:周|星期)[一二三四五六日天]|"
    r"(?:\d+|[一二三四五六七八九十]+)月(?:\d+|[一二三四五六七八九十]+)[日号])"
    r"(?:早上|上午|中午|下午|晚上|午休|下班|早|晚)?(?:[零一二三四五六七八九十两\d]+点(?:半)?)?[前后内]?"
)
_DONE = re.compile(r"已经|已于|已完成|已全部|完毕|做完|完成了|已结束|已回收|已发出|已签收")
_SKIP = re.compile(
    r"已|了|过了|听到|发现|接到|刚才|问过|收到|未完成|尚未|没|不|无法|可能|想|打算|取消|撤销|改由|听说|预计|希望|计划|能否|吗|[？?]|[“”]"
)
_OWNER = re.compile(r"说话人\s*(\d+|待确认)")
_ASSIGN = re.compile(r"^([^，。；]{1,30})改由(说话人\s*\d{1,9})负责")
_COMMIT = re.compile(r"^(?:那)?我(?:来|负责|会后|今天|今日|明天|明早|今晚|明晚|下周|周|本周|星期|后天)")
_ACTION = re.compile(
    r"负责|提交|发放|联系|打印|发送|检查|核查|安排|回收|接待|整理|核对|通知|交付|交给|上传|寄出|接送|接手|清点|分发|去|接(?!到|受|过|近)|发(?!觉|现|生)|交(?!流|通)|估算|估一次|评估|确认|准备|测量|取回|带回|带|统计|导出|更新"
)


def _timed_action(row):
    """Use only a single, affirmative first-person commitment, never another turn's date."""
    text = row["text"].strip("。 ")
    if len(text) > 180 or _SKIP.search(text) or _SPECULATIVE.search(text) or _DONE.search(text):
        return None
    if not _COMMIT.match(text) or not _ACTION.search(text) or len(_TIME.findall(text)) != 1:
        return None
    if re.search(r"[。；]|[，,].*(?:我|另外|未定|待定)", text):
        return None
    speaker = row["speaker"] or "待确认"
    return _fact("行动项", re.sub(r"^(?:那)?我来?", f"说话人{speaker}", text), row["id"])


def _site_facts(rows):
    # Group only verbatim repeated descriptions. A shared place name alone
    # cannot support applying one site's attribute to every site in a summary.
    groups = defaultdict(list)
    for r in rows:
        name, sep, detail = r["text"].partition("，")
        if (
            sep
            and re.fullmatch(r"[一-龥A-Za-z·]{2,12}", name)
            and 12 <= len(detail) <= 240
            and not re.search(
                r"报一下|屏幕里|说话人|时间|日期|我|已|建议|决定|待定|取消|撤销|负责|[?？]", name
            )
            and not re.search(r"我|建议|决定|待定|取消|撤销|负责|[?？]", detail)
        ):
            groups[detail].append((name, r["id"]))
    result = []
    for detail, members in groups.items():
        sites = dict(members)
        if len(sites) < 3:
            continue
        for start in range(0, len(sites), 12):
            names = list(sites)[start : start + 12]
            result.append(_fact("议题", "、".join(names) + "：" + detail, *(sites[n] for n in names)))
    return result


def _restore_time(item, rows, actions):
    if item["category"] != "行动项":
        return item
    owners = _OWNER.findall(item["text"])
    candidates = [actions[r["id"]] for r in rows if r["id"] in actions]
    if len(candidates) != 1:
        return item
    direct = candidates[0]
    time = _TIME.search(direct["text"])[0]
    if owners and owners != _OWNER.findall(direct["text"]):
        return item
    shared = _topics(item["text"]) & _topics(direct["text"])
    if not shared or time in _TIME.findall(item["text"]):
        return item
    if len(rows) > 1 and any(_TIME.search(r["text"]) for r in rows if r["id"] not in direct["refs"]):
        return item
    # When several turns provide context, preserve the model's other details.
    if not _TIME.search(item["text"]) and len(owners) == 1:
        owner = _OWNER.search(item["text"])
        if item["text"].startswith(owner[0]) and len(item["text"]) + len(time) < 800:
            return dict(
                item, text="说话人" + owner[1] + time + item["text"][owner.end() :].lstrip(" ：")
            )
    if len(rows) == 1 and _topics(item["text"]) <= _topics(direct["text"]):
        return direct
    return item


def check(rows, items):
    sources = {r["id"]: r for r in rows}
    sites = _site_facts(rows)
    grouped = {ref for item in sites for ref in item["refs"]}
    # Rebuild only the observations implicated by a cross-site summary.
    cited = {
        i
        for x in items
        if x["category"] == "议题" and len(x["refs"]) > 1 and set(x["refs"]) <= grouped
        for i in x["refs"]
    }
    # Include the other repeated attributes of the same places too: a
    # multi-clause summary can cite just one of several supporting turns.
    named = {sources[ref]["text"].partition("，")[0] for ref in cited}
    sites = [
        x for x in sites if any(sources[ref]["text"].partition("，")[0] in named for ref in x["refs"])
    ]
    grouped = {i for x in sites for i in x["refs"]}
    actions = {r["id"]: task for r in rows if (task := _timed_action(r))}
    changes = [
        (r["id"], s, _topics(s), r["speaker"])
        for r in rows
        for s in _clauses(r["text"])
        if CHANGE.search(s) and not _SPECULATIVE.search(s)
    ]
    decisions = {
        (tuple(x["refs"]), re.sub(r"最终|决定|改为|。", "", x["text"]))
        for x in items
        if x["category"] == "决议"
    }
    result = []
    for item in items:
        refs = item["refs"]
        evidence = [sources[ref] for ref in refs]
        text = item["text"]
        if item["category"] == "议题":
            if len(refs) == 1 and not _SPECULATIVE.search(evidence[0]["text"]):
                source = evidence[0]["text"]
                if (
                    len(source) <= 180
                    and re.search(r"昨天|上周|上月|前天", source)
                    and _DONE.search(source)
                    and _DONE.search(text)
                    and not re.search(r"昨天|上周|上月|前天", text)
                ):
                    item = _fact("议题", source, refs[0])
            if (tuple(refs), re.sub(r"最终|决定|改为|。", "", text)) in decisions:
                continue
            if set(refs) <= grouped:
                continue
            if (
                _DONE.search(text)
                and any(ref in actions for ref in refs)
                and all(len(r["text"]) <= 400 and not _DONE.search(r["text"]) for r in evidence)
            ):
                # Keep the count/background and the future commitment separately.
                for r in evidence:
                    if r["id"] not in actions and len(r["text"]) <= 400:
                        result.append(_fact("议题", r["text"], r["id"]))
                continue
        if item["category"] in ("议题", "决议") and len(refs) == 1:
            original = evidence[0]["text"]
            match = _ASSIGN.search(original)
            if match and not _SPECULATIVE.search(original):
                owner = int(re.search(r"\d+", match[2])[0])
                confirmations = [
                    r
                    for r in rows
                    if r["speaker"] == owner
                    and r["id"] > refs[0]
                    and r["id"] in actions
                    and match[1] in r["text"]
                ]
                if any(_superseded(actions[r["id"]], changes) for r in confirmations):
                    # Assignment and other decisions (e.g. a changed venue) have different scopes.
                    rest = original[match.end() :].strip("，。； ")
                    if len(rest) > 300 or (rest and not re.search("改在|定在|定为|改为|确定", rest)):
                        result.append(item)
                        continue
                    if rest:
                        result.append(_fact("决议", rest, *refs))
                    continue
        result.append(_restore_time(item, evidence, actions))
    covered = {ref for x in result if x["category"] == "行动项" for ref in x["refs"]}
    for ref, task in actions.items():
        if ref not in covered and _superseded(task, changes):
            result.append(task)
    result.extend(sites)
    tasks = {
        (tuple(x["refs"]), re.sub(r"\s+|[。.]$", "", x["text"]))
        for x in result
        if x["category"] == "行动项"
    }
    result = [
        x
        for x in result
        if x["category"] != "议题"
        or (tuple(x["refs"]), re.sub(r"\s+|[。.]$", "", x["text"])) not in tasks
    ]
    unique = {(x["category"], x["text"], tuple(x["refs"])): x for x in result}
    return sorted(unique.values(), key=lambda x: min(x["refs"]))
