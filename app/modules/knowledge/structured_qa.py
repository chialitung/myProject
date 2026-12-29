"""Narrow, read-only QA routes with explicit source references."""
from __future__ import annotations

import re

from app.errors import AppError
from app.modules.knowledge.project_graph import knowledge

_INTENTS = {
    "upstream": r"(?:前置依赖|前置任务|依赖哪些任务|依赖哪些工作项)",
    "downstream": r"(?:下游依赖|后续依赖|影响哪些工作项|被哪些任务依赖)",
    "relations": r"(?:关联对象|关联资料和对象|关联关系)",
    "versions": r"(?:当前|目前|现行)?(?:生效版本|有效版本|哪个版本生效|哪版有效)",
    "object": r"(?:对象信息|基本信息|结构化信息)",
}


def _request(question, context):
    mode = context.get("knowledge_mode")
    ref = context.get("object_ref")
    if mode is not None:
        if not isinstance(ref, str) or not isinstance(mode, str):
            raise AppError("invalid_request", "结构化查询须指定对象编号和查询模式")
        return mode, ref, None
    for key, pattern in _INTENTS.items():
        match = re.fullmatch(r"(?:《([^《》\n]+)》的?|([^《》\n？?]{2,80})的)" + pattern
                             + r"(?:有哪些|是什么|是哪一版|是哪个)?[？?]?", question.strip())
        if match:
            return key, "", match[1] or match[2]
    return None


def _describe(node):
    fields = {"status": "状态", "owner": "负责人", "due_date": "截止日期", "requester": "提出人",
              "plan_start": "计划开始", "plan_end": "计划结束", "actual_date": "实际日期", "version": "版本"}
    values = [label + "为" + str(node[k]) for k, label in fields.items() if node.get(k)]
    if node.get("is_estimated"):
        values.append("含推算日期")
    return "，".join([node["title"], *values])


def structured_events(ctx, question, context, include_types):
    try:
        req = _request(question, context or {})
    except AppError as exc:
        return _events([], None, exc.message, False)
    if req is None:
        return None
    mode, root, title = req
    options = context or {}
    scope = {k: options[k] for k in ("module_id", "stage_id") if k in options}
    try:
        graph = knowledge(ctx.db_path, root, mode, title=title, include_types=include_types,
                          scope=scope, as_of=options.get("as_of"), depth=options.get("depth", 1),
                          limit=options.get("limit", 50))
    except AppError as exc:
        return _events([], None, exc.message, False)
    nodes = graph["nodes"]
    root = nodes[0]
    sources = []
    def cite(ref, name, text):
        sources.append(dict(ref=ref, title=name, text=text, snippet=text[:120], doc_id=ref,
                            version_label="", version_seq=None, is_final=False, is_latest=False,
                            locator="", heading_path="", module_name=None, score=1.0,
                            group_key=ref, origin_kind="file" if ref.startswith("file_version:") else ref.split(":")[0]))
        return f"[ref:{ref}]"
    if mode == "versions":
        history = graph["timeline"]
        current = history["effective_ref"]
        states = {"invalid": "效力登记有误", "conflict": "存在多份同时生效的登记",
                  "unknown": "缺少完整效力登记", "none": "没有处在生效区间的登记", "active": "生效版本"}
        text = f"按《{root['title']}》的版本标签，截至{history['as_of']}，{states[history['state']]}。"
        for version in history["versions"]:
            ref = version["ref"]
            if current and current != ref:
                continue
            state_name = {"unknown":"未登记", "invalid":"登记错误", "draft":"草案", "rejected":"已否决",
                          "withdrawn":"已撤回", "scheduled":"尚未生效", "active":"处于登记区间",
                          "expired":"已失效", "superseded":"已被替代"}[version["state"]]
            description = version["label"] + " " + state_name
            if version.get("start"):
                description += " 自" + version["start"] + "起"
            tag = cite(ref, root["title"], description)
            sources[-1].update(version_label=version["label"], version_seq=version["seq"],
                               is_final=version["final"], is_latest=version == history["versions"][-1])
            if current:
                text += f"{version['label']}，自{version['start']}生效 {tag}。"
            else:
                text += f" {description} {tag}"
        return _events(sources, graph, text, bool(current))

    lines = []
    for node in nodes:
        text = _describe(node)
        ref = node.get("citation", node["ref"])
        linked = {e["version_ref"] for e in graph["edges"] if e["src"] == node["ref"] and "version_ref" in e}
        if len(linked) == 1:
            ref = next(iter(linked))
        label = cite(ref, node["title"], text)
        if node is root:
            lines.append(f"{text} {label}。")
        else:
            lines.append(f"第{node['distance']}层，{text} {label}。")
    if mode != "object":
        names = {n["ref"]: n["title"] for n in nodes}
        if mode == "relations":
            labels = {"depends":"依赖", "next":"下一步", "related":"关联", "progress":"共享进展",
                      "belongs_to":"归属", "references":"引用关联", "supersedes":"替代关系",
                      "derived_from":"派生自", "attachment":"附件", "contains":"包含",
                      "duplicate":"重复", "replaces":"替换", "evolves":"演进", "realizes":"实现关系",
                      "affects":"影响关系"}
            for edge in graph["edges"]:
                source = names[edge["src"]]
                if "version_ref" in edge:
                    bound = edge["version_ref"]
                    if not any(s["ref"] == bound for s in sources):
                        cite(bound, source, "关联指定版本")
                    source += f" [ref:{bound}]"
                lines.append(f"{source} → {labels.get(edge['type'], edge['type'])} → {names[edge['dst']]}。")
        else:
            for n in nodes[1:]:
                if n["distance"] > 1:
                    path = n["path"] if mode == "upstream" else n["path"][::-1]
                    lines.append("依赖路径：" + " 依赖 ".join(names[k] for k in path) + "。")
        lines.insert(1, {"relations": "按登记关系列出，关联不代表依赖。", "upstream": "以下为前置依赖。",
                         "downstream": "以下对象直接或间接依赖它，不一定已阻塞。"}[mode])
        if len(nodes) == 1:
            lines.append("当前问答范围未检索到对应关系。")
        if graph["truncated"]:
            lines.append("已达到查询上限，尚有路径未展开。")
    return _events(sources, graph, "\n".join(lines), True)


def _events(sources, graph, text, supported):
    return [
        {"event": "sources", "data": {"items": sources, "mode_used": "structured", "search_ms": 0, "degradation_reason": None}},
        {"event": "evolution", "data": {"groups": []}},
        {"event": "done", "data": dict(ok=True, text=text, knowledge=graph, answer_mode="structured",
                                       conclusion="情况说明" if supported else "未找到明确依据",
                                       refs=[x["ref"] for x in sources], current_basis_ref=sources[0]["ref"]
                                       if supported and sources else "", hallucinated_refs=[], evolution_summary="",
                                       cache_hit=False, latency_ms=0, search_ms=0)},
    ]
