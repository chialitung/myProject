"""One-consent material workflow. Only the existing save endpoint writes board data."""
from collections import Counter
import re
import time
from uuid import uuid4

from pydantic import Field

from app.ai_analysis import Judgment, Strict, explicit_ids
from app.ai_sources import redact
from app.ai_material_fields import deadline
from app.domain.checks import BoardError, check, digest, dump


class Cluster(Strict):
    members: list[str] = Field(min_length=1)
    title: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=6000)
    reason: str = Field(min_length=1, max_length=500)


def same_action(rows):
    required = ("kind", "action", "field", "target", "value")
    return (len({tuple(x.get(k) for k in required) for x in rows}) == 1
            and all(len({x.get(k) for x in rows if x.get(k)}) <= 1
                    for k in ("day", "owner", "ownerSource", "due", "stage", "moduleId", "requester")))


def validate_merge(batch, rows):
    check(same_action(rows), "聚类", "分类、目标、字段、负责人或日期不一致")
    facts = [batch.facts[f] for row in rows for f in row["facts"]]
    check(not any(f["signal"] in ("撤回", "更正", "否定", "独立交付物") for f in facts),
          "聚类", "独立交付物、否定和更正须单列")
    texts = [x["title"] + " " + x["body"] for x in rows]
    for pattern in (r"P[0-9]+|U[a-f0-9]{8}|小[一-龥](?=负责|跟进|在)", r"(?:[0-9]+月)?[0-9]+[日号]|周[一二三四五六日]",
                    r"撤回|取消|更正|禁止|不得|不再"):
        for sources in (texts, [f["quote"] for f in facts]):
            known = {tuple(sorted(set(re.findall(pattern, t)))) for t in sources if re.search(pattern, t)}
            if "月" in pattern:
                dated = {v for values in known for v in values if "月" in v}
                known = {tuple(next((date for date in dated if date.endswith("月" + v)), v)
                               for v in values) for values in known}
            check(len(known) <= 1, "聚类", "责任、时限或更正信息不同")
    same_risk = rows[0]["kind"] == "risk" and any(
        re.search(r"同一(?:个)?(?:件事|风险|问题)", f["quote"]) for f in facts
    ) and not any(re.search("并非同一|不是同一|分开看|不同成因", f["quote"]) for f in facts)
    if rows[0]["action"] == "create" and not same_risk:
        titles = [r["title"] for r in rows]
        check(all(t == titles[0] or ngrams(t, 3) & ngrams(titles[0], 3)
                  or len(ngrams(t, 2) & ngrams(titles[0], 2)) >= 3
                  for t in titles[1:]), "聚类", "独立交付内容须保留")
    if rows[0]["kind"] == "risk":
        # Require overlapping evidence about the cause, not just a common outcome.
        causes = [re.split("导致|造成|可能导致", r["body"])[0] for r in rows]
        check(all(c == causes[0] or len(ngrams(c, 2) & ngrams(causes[0], 2)) >= 5
                  for c in causes[1:]), "聚类", "不同成因的风险须单列")


def ngrams(text, size):
    return set(re.findall(r"(?=([一-龥A-Za-z]{" + str(size) + r"}))", text))


def group(batch, rows, groups):
    lookup = {x["uid"]: x for x in rows}
    check(sorted(m for g in groups for m in g["members"]) == sorted(lookup),
          "聚类", "成员遗漏、重复或编号无效")
    result = []
    for g in groups:
        members = [lookup[m] for m in g["members"]]
        if len(members) == 1:
            item = members[0].copy()
            item["differences"] = item["reason"] + " · " + g["reason"]
            result.append(item)
            continue
        check(not re.search(r"不合并|不应合并|不能合并|不可合并|分开验收|分别验收|各自独立|分别保留|保持独立",
                            g["reason"]), "聚类", "分组理由要求单独保留")
        validate_merge(batch, members)
        x = combine_sources(members, "")
        for field in ("day", "owner", "ownerSource", "due", "dueSource", "stage", "moduleId", "requester"):
            known = next((r for r in members if r.get(field)), None)
            if known:
                x[field] = known[field]
        # Keep original text locally if the condensed wording drops constraints.
        original = "\n".join(dict.fromkeys(row["body"] for row in members))
        protected = r"\d+|未|否|不|撤回|取消|更正|禁止|仅|必须|待确认"
        merged = g["body"].strip() or original
        check(set(re.findall(protected, merged)) == set(re.findall(protected, original)),
              "聚类", "合并文案改变了约束")
        # Drop verbatim repeated clauses without trusting a generated paraphrase.
        x["body"] = "".join(dict.fromkeys(
            clause for row in members for clause in re.split(r"(?<=[。；])", row["body"]) if clause
        )) if all(r["body"].endswith(("。", "；")) for r in members) else original
        if x["action"] == "create" and g["title"].strip():
            original_titles = " ".join(row["title"] for row in members)
            title_constraints = r"(?<![A-Za-z])\b\d+|\d+(?=天|日|人|次|项|月|个)|未|否|不|撤回|取消|更正|禁止|仅|必须|待确认"
            check(set(re.findall(title_constraints, g["title"])) == set(re.findall(title_constraints, original_titles)),
                  "聚类", "合并标题改变了约束")
            x["title"] = g["title"]
        x["reason"] = x["differences"] = g["reason"] + "\n" + "\n".join(
            dict.fromkeys(row["reason"] for row in members)
        )
        result.append(x)
    return result


def checked_call(batch, label, step, data, schema, validate, attempts=2):
    for attempt in range(attempts):
        before = batch.calls
        try:
            return validate(batch.invoke(label, step, data, schema))
        except BoardError as exc:
            batch.cache.pop(label, None)
            batch.steps[label] = str(exc)
            # Only retry known, accounted-for invalid responses, never network ambiguity.
            if (attempt + 1 >= attempts or batch.calls == before or batch.stop.is_set()
                    or batch.attempts[-1]["status"] != "settled"):
                raise
            batch.rejected[label] = 1


def cluster(batch, rows, *, retry=True):
    if not rows:
        return []
    actions = {}
    for x in rows:
        info = {k: x[k] for k in ("kind", "action", "target", "day", "field", "value", "title", "body")}
        if x.get("due"):
            info["due"] = x["due"]
        if x["kind"] == "requirement" and x["action"] == "create":
            info.update(moduleId=x["moduleId"], requester=x["requester"])
        info["facts"] = {f: batch.facts[f]["meaning"][:140] for f in x["facts"][:5]}
        info["body"] = info["body"][:500]
        info["title"] = info["title"][:180]
        info["signals"] = sorted({batch.facts[f]["signal"] for f in x["facts"]})
        info["evidence"] = [e.get("text", "")[:100] for e in x["supports"][:2]]
        actions[x["uid"]] = redact(info, batch.names)
    if len(dump(actions)) > 57000 or len(rows) > 80:
        # Bounded first pass, then compare representatives across chunk boundaries.
        parts = [rows[i:i+20] for i in range(0, len(rows), 20)]
        check(len(parts) > 1, "聚类", "建议内容过长")
        reduced = [item for part in parts for item in cluster(batch, part)]
        if len(reduced) < len(rows):
            return cluster(batch, reduced)
        # No reduction. Compare each pair of chunks, preserving prior membership.
        for i, left in enumerate(parts):
            for j in range(i+1, len(parts)):
                combined = parts[i] + parts[j]
                if not combined:
                    continue
                check(len(dump({x["uid"]: actions.get(x["uid"], x["title"]) for x in combined})) < 57000,
                      "聚类", "跨组输入过长")
                merged = cluster(batch, combined)
                origins = {m for x in parts[i] for m in x["members"]}
                parts[i] = [x for x in merged if origins.intersection(x["members"])]
                parts[j] = [x for x in merged if not origins.intersection(x["members"])]
        return [x for part in parts for x in part]
    aliases = {f"A{i}": uid for i, uid in enumerate(actions, 1)}
    data = {"actions": {key: actions[uid] for key, uid in aliases.items()}}
    label = "聚类" + digest([list(actions), data])[:12]
    recovered = []

    def validate(groups):
        counts = Counter(k for g in groups for k in g["members"])
        accepted = []
        for g in groups:
            if any(k not in aliases or counts[k] != 1 for k in g["members"]):
                continue
            ids = [aliases[k] for k in g["members"]]
            try:
                accepted.extend(group(batch, [x for x in rows if x["uid"] in ids], [dict(g, members=ids)]))
            except BoardError:
                continue
        used = {m for x in accepted for m in x["members"]}
        fallback = [x for x in rows if not used.intersection(x["members"])]
        if fallback and accepted:
            batch.cache.pop(label, None)  # Never reuse a partially invalid response.
            # Retry only unassigned members. A singleton has no remaining peer.
            if retry and len(fallback) > 1 and batch.attempts[-1]["status"] == "settled":
                try:
                    return accepted + cluster(batch, fallback, retry=False)
                except (BoardError, TimeoutError):
                    if batch.stop.is_set():
                        raise
            batch.cluster_error = "部分分组未通过，已保留原建议。"
            return accepted + fallback
        recovered.append((len(fallback), accepted + fallback))
        check(not fallback and counts == Counter(aliases.keys()), "聚类", "分组不完整或不兼容")
        return accepted

    try:
        return checked_call(batch, label, "cluster", data, Cluster, validate, 2 if retry else 1)
    except (BoardError, TimeoutError):
        if not recovered or batch.stop.is_set():
            raise
        batch.cluster_error = "部分分组未通过，已保留原建议。"
        return min(recovered, key=lambda x: x[0])[1]


def retained_scope(row, quote):
    """Only a literal positive exception can narrow a withdrawal."""
    clauses = [s.strip() for s in re.split(r"[，。；！？\n]", quote) if s.strip()]
    keep = [s for s in clauses if re.search(r"仍然?需要|仍须|继续保留|不受影响|^不影响|照常保留", s)
            and not re.search(r"是否|可能|并非|不再|撤回|取消|待确认|不确定|禁止", s)]
    withdrawn = [s for s in clauses if re.search("撤回|取消|撤掉|作废", s)]
    if not keep or not withdrawn or re.search("全部撤回|一律取消|所有.+均取消", quote):
        return ""
    text = row["title"] + row["body"]
    removed = "".join(withdrawn)
    distinct = ngrams(removed, 3) - ngrams("".join(keep), 3)
    removed_terms = ngrams(removed, 2) - ngrams("".join(keep), 2)
    if distinct & ngrams(text, 3) or len(removed_terms & ngrams(text, 2)) >= 3:
        return ""
    for clause in keep:
        common = (ngrams(clause, 2) - ngrams(removed, 2)) & ngrams(text, 2)
        if len(common) >= 3 and ngrams(clause, 3) & ngrams(text, 3):
            return clause
    return ""


def combine_sources(rows, body):
    first = rows[0].copy()
    for key in ("members", "facts", "candidateKeys", "supports", "counter", "gaps"):
        first[key] = list({dump(v): v for row in rows for v in row[key]}.values())
    scope = {k: v for r in rows for k, v in r.get("scopeEvidence", {}).items()}
    if scope:
        first["scopeEvidence"] = scope
    first["uid"] = "G" + digest(sorted(first["members"]))[:20]
    first["body"] = body
    return first


def same_document(batch, left, right):
    """A named deliverable repeated with additional constraints is one task."""
    if not same_action([left, right]):
        return False
    a, b = (batch.local_facts[r["facts"][0]]["quote"] for r in (left, right))
    names = set(re.findall("《([^》]{3,50})》", a))
    if len(names) != 1 or re.search("另交|另做|分别交付|独立交付|分开验收|另行提交", b):
        return False
    name = next(iter(names))
    if name not in re.sub(r"[《》]", "", left["title"]) or re.search("另交|另做|分别交付", a):
        return False
    if name not in re.sub(r"[《》]", "", right["title"]):
        return False
    owner = left.get("ownerSource")
    return bool(owner and owner in b and (name in b or (
        (name[:-1] in b or left.get("due") and left["due"] == right.get("due"))
        and re.search("同一|还是|仍然|一个编号|只有一份", b))))


def join_deliverables(batch, rows):
    output = []
    for row in rows:
        if row["action"] == "create" and row["kind"] == "task":
            matches = [x for x in output if x["kind"] == "task" and x["action"] == "create"
                       and same_document(batch, x, row)]
            if len(matches) == 1:
                prior = matches[0]
                try:
                    grouped = group(batch, [prior, row], [dict(members=[prior["uid"], row["uid"]],
                                    title="", body="", reason="同一责任人和交付物，合并补充条件")])
                except BoardError:
                    pass
                else:
                    output[output.index(prior)] = grouped[0]
                    continue
        output.append(row)
    return output


def consolidate(rows):
    """Coalesce identical mutations and same-event progress, keeping each source."""
    edits = {}
    for row in rows:
        if row["action"] == "update":
            edits.setdefault((row["target"], row["field"], row["value"]), []).append(row)
    output = [combine_sources(grouped, grouped[0]["body"]) if len(grouped) > 1 else grouped[0]
              for grouped in edits.values()]
    changes = {r["target"]: r for r in output if r["field"] in ("due", "dueDate")}
    progress = {}
    for row in rows:
        if row["action"] in ("append", "fusion"):
            progress.setdefault((row["target"], row["day"]), []).append(row)
        elif row["action"] != "update":
            output.append(row)
    for (target, day), entries in progress.items():
        change = changes.get(target)
        by_body = {}
        for entry in entries:
            by_body.setdefault(entry["body"].strip(), []).append(entry)
        unique = [combine_sources(grouped, body) if len(grouped) > 1 else grouped[0]
                  for body, grouped in by_body.items()]
        if not change or not day:
            output.extend(unique)
            continue
        # Pure restatements of an authorized field change are evidence, not progress.
        pure = [r for r in unique if set(r["facts"]) <= set(change["facts"])
                and re.fullmatch(r"[^，。；、]{0,24}(?:截止日?期?|延期|改期)[调整改为至到延长了\s]*"
                                 r"[0-9年月日/-]+[。.]?", r["body"].strip())
                and change["value"] in r["body"]]
        if pure:
            joined = combine_sources([change, *pure], change["body"])
            output[output.index(change)] = joined
            changes[target] = change = joined
            unique = [r for r in unique if r not in pure]
        ordinary = [r for r in unique if not set(change["facts"]).intersection(r["facts"])]
        repeats = [r for r in unique if r not in ordinary]
        # A separate dated event is not collapsed just because its target matches.
        if len(ordinary) != 1 or not repeats:
            output.extend(unique)
            continue
        first = ordinary[0]
        content = [first["body"]]
        merged = [first]
        for extra in repeats:
            shared = ngrams(extra["body"], 2) & ngrams(first["body"], 2)
            if not re.search(r"截止|改期|延期|调整为|改为", extra["body"]) and len(shared) < 5:
                output.append(extra)
                continue
            for sentence in re.split(r"(?<=[。；])", extra["body"]):
                if not sentence or sentence in first["body"]:
                    continue
                if (re.fullmatch(r"[^，；。]{0,36}(?:截止日?期?|改期|延期)[调整改为至到延长了\s]*"
                                 r"[0-9年月日/-]+[。；]?", sentence)
                        and not re.search("收到|复核|未解|尚未|仍|不变|不调|新增|完成", sentence)):
                    continue
                content.append(sentence)
            merged.append(extra)
        output.append(combine_sources(merged, "\n".join(dict.fromkeys(content))) if len(merged) > 1 else first)
    return output


def blockers(batch, rows):
    missing = {f for f in batch.facts if batch.fact_status.get(f) != "已核对"}
    approved = {x["target"] for x in rows if x["action"] == "update"
                and x["field"] in ("due", "dueDate") and not x["gaps"] and not x["counter"]}
    for x in rows:
        x["blocked"] = ""
        if x["action"] == "note" or x["increment"] == "conflict" or x["counter"] or x["gaps"]:
            x["blocked"] = "存在反证、疑点或无须行动"
        own = [batch.facts[f] for f in x["facts"]]
        if x["action"] == "note":
            continue
        if x["kind"] == "decide" and any(explicit_ids(f["quote"]) & approved for f in own) and re.search(
                "截止|改期|延期", x["title"]):
            x["blocked"] = "同一日期已有明确变更，请核实旧提议"
        if x["action"] in ("append", "fusion", "update"):
            source = " ".join(f["quote"] for f in own)
            record = batch.current.get(x["target"], {})
            title = record.get("title", "")
            if title and not explicit_ids(source) and not ngrams(source, 3) & ngrams(title, 3):
                competing = any(y["kind"] == x["kind"] and y["action"] == "create"
                                and not set(y["facts"]) & set(x["facts"])
                                and len(ngrams(source, 2) & ngrams(y["body"], 2)) >= 8 for y in rows)
                if competing or re.search("复述|重申|与.{1,16}不同|两个层次", source):
                    x["blocked"] = "原文没有明确编号，内容与已有目标缺少对应依据，请核实"
        if x["action"] == "create" and x["kind"] in ("communicate", "task") and not x["blocked"]:
            source = " ".join(f["quote"] for f in own)
            if (re.search("录音|转述|复述|语音", source)
                    and re.search("这是.{0,24}说的|就是.{0,25}说的|同一件事|要看那份|同一个问题", source)
                    and any(other["action"] == "create" and other["kind"] in ("task", "requirement")
                            and not set(other["facts"]) & set(x["facts"])
                            and any(f not in missing and len(ngrams(source, 2) &
                                    ngrams(batch.facts[f]["quote"], 2)) >= 5 for f in other["facts"])
                            for other in rows)
                    and not re.search("请|安排|要求|负责(?!人)|另需|需向|联系|询问|咨询|跟进|提交|交付|核实|确认一下", source)):
                x.update(action="note", blocked="复述已有内容", reason="原文为补充说明，未另行安排任务或沟通")
                continue
        if x["kind"] == "decide" and x["action"] == "create":
            source = " ".join(f["quote"] for f in own)
            if (re.search("没有决定|未决定|没有承诺|未承诺", source)
                    and not re.search("待决策|拍板|二选一|会上决定|再决定|再决策|请.{0,20}决定", source)):
                x.update(action="note", blocked="未安排决策", reason="原文仅说明未作承诺，不另建决策")
                continue
        for source_id, fact in zip(x["facts"], own):
            if fact["signal"] in ("否定", "撤回"):
                keep = retained_scope(x, fact["quote"]) if fact["signal"] == "撤回" else ""
                if keep:
                    x.setdefault("scopeEvidence", {})[source_id] = keep
                else:
                    x["blocked"] = "含否定或撤回信息，请核实"
        if any(y["target"] and y["target"] == x["target"] and
               (y["increment"] == "conflict" or
                (y["action"] == x["action"] == "update" and y["field"] == x["field"]
                 and y["value"] != x["value"])) for y in rows):
            x["blocked"] = "同一目标存在冲突，请核实"
        for fid, f in batch.facts.items():
            if fid in x["facts"]:
                continue
            failure = fid in missing
            if not failure and f["signal"] not in ("撤回", "更正", "否定"):
                continue
            keys = explicit_ids(f["quote"])
            words = f["quote"] + f["meaning"]
            target = x["target"]
            own_keys = {target} if target else {k for fact in own for k in explicit_ids(fact["quote"])}
            same_segment = any(a["segment"] == f["segment"] for a in own)
            related = bool(own_keys & keys) or same_segment
            signal = f["signal"]
            if signal == "撤回" and not failure and (not keys or not own_keys or keys & own_keys):
                retained = retained_scope(x, f["quote"])
                if retained:
                    x.setdefault("scopeEvidence", {})[fid] = retained
                    continue
            if not keys or not own_keys:
                if signal == "撤回":
                    words = re.split("不影响|不涉及", words)[0]
                    scope = re.search(r"(?:仅|只)涉及([^，。；]+)", words)
                    if scope:
                        words = scope[1]
                # A correction about a numbered record can share generic terms with
                # unrelated new actions. Require a subject match, not incidental prose.
                if keys and not own_keys and not failure and signal != "撤回" and not same_segment:
                    if not ngrams(words, 3) & ngrams(x["title"], 3):
                        continue
                focus = x["title"] + " " + x["body"]
                # A generated preposition before a numbered title ("在…下补充")
                # is not part of the subject of an unrelated withdrawal.
                if (signal == "撤回" and not failure and not same_segment and not keys
                        and target and x["title"] and x["body"].startswith("在" + x["title"])
                        and any(target in explicit_ids(a["quote"]) and "在" + x["title"] not in a["quote"]
                                for a in own)):
                    focus = x["title"] + " " + x["body"][1:]
                if signal != "撤回" and not same_segment and not (own_keys & keys):
                    # Shared roles and generic progress language are not topic matches.
                    focus = x["title"] or x["body"]
                    if (not failure and signal == "更正" and not keys
                            and re.search("验收条件补充|举例|复述", f["quote"])
                            and not re.search("更正|撤回|改为|作废|取消|以.+为准", f["quote"])):
                        continue
                overlap = ngrams(words, 2) & ngrams(focus, 2)
                # Four common characters alone do not establish an action dependency.
                if signal == "撤回" and re.search(r"(刚才|前面|上述|之前)(的)?(那|这)?(一)?(条|项|个)?(提议|方案|要求)?(取消|撤回)", words):
                    related = True
                if signal == "撤回" and (words in focus or ngrams(words, 3) & ngrams(focus, 3)):
                    related = True
                if (x["title"] and x["title"] in words) or (
                    len(overlap) >= 4 and ngrams(words, 3) & ngrams(focus, 3)
                ):
                    related = True
                if failure and not target and x["kind"] == "risk" and any(
                        len(ngrams(words, 2) & ngrams(a["quote"], 2)) >= 3 and
                        ngrams(words, 3) & ngrams(a["quote"], 3) for a in own):
                    related = True
            if (related and not failure and signal == "否定" and not keys and not same_segment
                    and x["action"] == "append" and x["kind"] == "communicate"
                    and re.search("未回复|未答|未获答复", f["quote"])
                    and re.search("未回复|未答|待.{0,10}答复|待.{0,10}回复|尚未回答", x["body"])
                    and not re.search("更正|撤回|答复有误|取消|作废|改为", f["quote"])
                    and any(j["fact"] == fid and j["action"] == "note" and not j["gaps"]
                            and not j["counter_evidence"] and re.search("复述|无新增|未新增", j["reason"])
                            for j in batch.judgments)):
                x.setdefault("supportingContext", {})[fid] = f["quote"]
                continue
            if related and keys and x["action"] in ("update", "append") and signal != "撤回":
                dates = re.search(r"截止|改期|延期|日期|期限", words)
                if x["action"] == "update":
                    related = bool(re.search(r"负责人|跟进人|经办|负责", words) if x["field"] == "owner" else dates)
                elif dates and target in approved and not failure:
                    related = False
            if related and not x["blocked"]:
                x["blocked"] = f"与{fid}的关系待核实，暂不能执行"
                break


def phase(batch, name):
    now = time.monotonic()
    previous = batch.phase
    if previous in ("extracting", "retrieving", "reviewing", "clustering", "validating"):
        batch.stage_seconds[previous] = batch.stage_seconds.get(previous, 0) + now - batch.stage_started
    batch.stage_started = now
    batch.phase = name


def publish(batch):
    rows = batch._finalize_candidate_results(batch.judgments)
    saved = [x for x in batch.results if x["uid"] in batch.receipts]
    frozen = {m for x in saved for m in x["members"]}
    merged = {uid for x in saved for uid in batch.reviews[x["uid"]].get("merged", [])}
    frozen.update(m for x in batch.results if x["uid"] in merged for m in x["members"])
    rows = [x for x in rows if x["uid"] not in frozen]
    blockers(batch, rows)
    batch.atoms = rows
    eligible = join_deliverables(batch, consolidate([x for x in rows if not x["blocked"]]))
    phase(batch, "clustering")
    batch.cluster_error = ""
    output = [x for x in eligible if x["action"] != "create"]
    buckets = {}
    for row in eligible:
        if row["action"] == "create":
            buckets.setdefault(row["kind"], []).append(row)
    for kind, subset in buckets.items():
        if len(subset) < 2:
            output.extend(subset)
            continue
        check(not batch.stop.is_set(), "任务", "已取消")
        try:
            output.extend(cluster(batch, subset))
        except Exception as exc:  # noqa: BLE001 - keep other groups usable
            reason = str(exc) if isinstance(exc, BoardError) else "聚类调用未完成"
            label = "新增需求" if kind == "requirement" else "看板建议"
            batch.cluster_error += f"{label}：{reason} "
            output.extend(subset)
    output.extend(x for x in rows if x["blocked"])
    check(not batch.stop.is_set(), "任务", "已取消")
    phase(batch, "validating")
    batch.results = saved + output
    batch.reviews = {k: v for k, v in batch.reviews.items() if k in batch.receipts}
    batch.result_version = uuid4().hex
    batch.verified_subset = bool(batch.results)
    batch.error = "；".join(f"{label}（{'、'.join(ids)}）{reason}" for label, ids, reason in batch.failures)
    phase(batch, "ready")
    batch.state = "incomplete" if batch.failures else "ready"


def run(batch, action):
    started = batch.stage_started = time.monotonic()
    try:
        if action == "recluster":
            check(not batch.stop.is_set(), "任务", "已取消")
            publish(batch)
            return
        if action == "start" or not batch.facts:
            phase(batch, "extracting")
            batch.facts = batch.extract_facts()
            if not batch.facts:
                publish(batch)
                return
        check(not batch.stop.is_set(), "任务", "已取消")
        phase(batch, "retrieving")
        payloads = None
        if batch.candidate_preview and batch.candidate_preview.get("status") == "ready" and (
                "检索失败" not in batch.fact_status.values()):
            try:
                payloads = batch._review_precheck()
            except BoardError as exc:
                if exc.code not in ("evidence_expired", "preview_expired"):
                    raise
        if payloads is None:
            checked = {f for f, status in batch.fact_status.items() if status == "已核对"}
            previous = {e["fragment_key"]: e["digest"] for e in
                        (batch.retrieval.get("evidence_pack") or {}).get("shared_evidence", [])}
            check(batch.prepare_candidates(), "检索", "知识索引不可用，请检查后重试")
            payloads = batch._review_precheck()
            current = {e["fragment_key"]: e["digest"] for e in
                       (batch.retrieval.get("evidence_pack") or {}).get("shared_evidence", [])}
            for fid in checked:
                answers = batch.assess_results[fid]
                if batch.fact_status[fid] == "检索失败":
                    continue
                if any(previous[ref] != current.get(ref) for j in answers
                       for ref in j["evidence"] + j["counter_evidence"] if ref in previous):
                    continue
                data = batch._candidate_payloads([fid])[0]["data"]
                try:
                    for item in answers:
                        batch._validate_assess(data, item)
                except BoardError:
                    continue
                batch.fact_status[fid] = "已核对"
        phase(batch, "reviewing")
        batch.failures = []
        batch.total = len(payloads)
        batch.done = 0
        for i, payload in enumerate(payloads, 1):
            label = f"核查第{i}批"
            ids = [fid for fid in payload["fact_ids"] if batch.fact_status.get(fid) != "已核对"]
            reason = "模型漏答事实"
            for attempt in range(2):
                if not ids:
                    break
                check(not batch.stop.is_set(), "任务", "已取消")
                before = batch.calls
                try:
                    data = payload["data"] if ids == payload["fact_ids"] else batch._candidate_payloads(ids)[0]["data"]
                    if attempt:
                        data = dict(data, recheck=True)
                    items = batch.invoke(label, "assess", data, Judgment)
                    if batch.attempts[-1].get("errors"):
                        reason = batch.attempts[-1]["errors"][0]
                    for fid in ids:
                        answers = [j for j in items if j["fact"] == fid]
                        fact = batch.local_facts[fid]
                        if (not attempt and answers and all(j["action"] == "note" for j in answers)
                                and fact["signal"] in ("后续工作", "独立交付物", "承诺")
                                and re.search("《[^》]+》", fact["quote"])
                                and deadline(fact["quote"], batch.args.day)[0]):
                            reason = "明确的交付物和期限被判为背景，需复核"
                            continue
                        if answers:
                            batch.assess_results[fid] = answers
                            batch.fact_status[fid] = "已核对"
                    ids = [fid for fid in ids if batch.fact_status[fid] != "已核对"]
                except Exception as exc:  # noqa: BLE001 - isolate provider and validation failures
                    reason = str(exc) if isinstance(exc, BoardError) else "调用未完成，请补查"
                if ids:
                    batch.cache.pop(label, None)
                    batch.steps[label] = reason
                    if before == batch.calls or batch.attempts[-1]["status"] != "settled":
                        break
                    batch.rejected[label] = len(ids)
            check(not batch.stop.is_set(), "任务", "已取消")
            if ids:
                batch.failures.append((label, ids, reason))
                for fid in ids:
                    batch.fact_status[fid] = "失败"
            batch.done = i
        missing = [f for f, s in batch.fact_status.items() if s not in ("已核对", "失败")]
        if missing:
            batch.failures.append(("检索未完成", missing, "请补查"))
        batch.judgments = [j for f, items in batch.assess_results.items()
                           if batch.fact_status.get(f) == "已核对" for j in items]
        batch._build_coverage()
        publish(batch)
    except Exception as exc:  # noqa: BLE001 - isolate provider and validation failures
        phase(batch, batch.phase)
        batch._fail(exc)
    finally:
        batch.touched = time.monotonic()
        batch.elapsed = batch.touched - started
