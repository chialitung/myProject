"""Read-only projection of existing business records, not a separate knowledge store."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import date
from typing import Any

from app.domain_common import field_error
from app.errors import AppError
from app.modules.knowledge import entity_sync, service
from app.modules.knowledge.effectivity import parse_day, timeline
from app.modules.knowledge.file_indexer import version_in_scope
from app.modules.library.service import decode_tags
from app.modules.records.domain.validators import DONE_PREREQ_STATUSES
from app.modules.requirements.queries import list_requirement_links
from app.platform.db import engine

MODES = ("object", "relations", "upstream", "downstream", "versions")


def _material_links(conn, versions, bindings):
    visible = {ref: {f"file_version:{v['id']}" for v in rows} for ref, rows in versions.items()}
    for row in conn.execute("SELECT id,material_id,target_kind,target_id,version_mode,pinned_version_id "
                            "FROM material_biz_link ORDER BY id"):
        ref = f"material:{row['material_id']}"
        mode = row["version_mode"]
        bound = f"file_version:{row['pinned_version_id']}" if mode == "pinned" else bindings.get((ref, mode))
        if bound in visible.get(ref, ()):
            yield row, ref, bound


def _objects(conn, allowed):
    flags = entity_sync.get_entity_flags(conn)
    generation = int(service.get_meta(conn, "active_generation", "1"))
    visible = {r[0] for r in conn.execute(
        "SELECT d.source_ref FROM knowledge_docs d WHERE d.in_qa_scope=1 AND d.index_status='ready' "
        "AND EXISTS (SELECT 1 FROM knowledge_chunks c WHERE c.doc_id=d.id AND c.generation=?)",
        (generation,))}
    nodes = {}
    for row in conn.execute("SELECT id, kind, title, status, module_id, stage_id, owner, plan_start, "
                            "due_date, actual_date, revision FROM records"):
        ref = f"{row['kind']}:{row['id']}"
        if ref in visible and row["kind"] in allowed and flags.get(row["kind"]):
            nodes[ref] = dict(row, ref=ref, source="records")
    if "requirement" in allowed and flags.get("requirement"):
        for row in conn.execute("SELECT id,title,status,requester,module_id,version,updated_at FROM requirements"):
            ref = f"requirement:{row['id']}"
            if ref in visible:
                nodes[ref] = dict(row, ref=ref, kind="requirement", source="requirements")
    versions = defaultdict(list)
    bindings = {}
    incomplete = set()
    if "file" in allowed:
        for v in conn.execute(
            "SELECT v.id,v.material_id,v.version_label,v.version_seq,v.version_date,v.is_final,v.tags_json,"
            "m.title,m.version_policy FROM material_version v JOIN material_item m ON m.id=v.material_id "
            "ORDER BY v.material_id,v.version_seq,v.version_date,v.id"
        ):
            ref = f"material:{v['material_id']}"
            version_ref = f"file_version:{v['id']}"
            # Resolve the actual target before applying visibility: never substitute an older visible version.
            bindings[ref, "latest"] = version_ref
            if v["is_final"]:
                bindings[ref, "final"] = version_ref
            if version_ref not in visible or not version_in_scope(v, v):
                incomplete.add(ref)
                continue
            nodes[ref] = dict(ref=ref, title=v["title"], kind="material", id=v["material_id"],
                              source="material_item", citation=version_ref)
            versions[ref].append(dict(id=v["id"], label=v["version_label"], seq=v["version_seq"],
                                      recorded=v["version_date"], final=bool(v["is_final"]),
                                      tags=decode_tags(v["tags_json"])))
    # Modules and stages are structural parents only, exposed through visible members.
    for ref in incomplete.intersection(nodes):
        nodes[ref]["incomplete_history"] = True
    module_ids = {v.get("module_id") for v in nodes.values()}
    stage_ids = {v.get("stage_id") for v in nodes.values()}
    if versions:
        for row, _, _ in _material_links(conn, versions, bindings):
            kind, target = row["target_kind"], row["target_id"]
            if kind in ("module", "stage") and target.isdecimal() and len(target) < 20:
                (module_ids if kind == "module" else stage_ids).add(int(target))
    for row in conn.execute("SELECT id,name AS title,module_id,status,plan_start,plan_end,is_estimated FROM stages"):
        if row["id"] in stage_ids:
            ref = f"stage:{row['id']}"
            nodes[ref] = dict(row, ref=ref, kind="stage", source="stages")
            module_ids.add(row["module_id"])
    for row in conn.execute("SELECT id,name AS title FROM modules"):
        if row["id"] in module_ids:
            ref = f"module:{row['id']}"
            nodes[ref] = dict(row, ref=ref, kind="module", source="modules")
    return nodes, versions, bindings


def _edges(conn, nodes, versions, bindings, dependencies):
    for r in conn.execute("SELECT id,src_kind,src_id,dst_kind,dst_id,type FROM record_links ORDER BY id"):
        yield (f"{r[1]}:{r[2]}", f"{r[3]}:{r[4]}", r[5], f"record_links:{r[0]}", {})
    for r in list_requirement_links(conn):
        yield ("requirement:"+r["from"], "requirement:"+r["to"], r["type"], "requirement_links", {})
    if dependencies:
        return
    for ref, obj in nodes.items():
        for parent in ("module", "stage"):
            value = obj.get(parent+"_id")
            if value is not None:
                yield ref, f"{parent}:{value}", "belongs_to", obj["source"], {}
    for r in conn.execute("SELECT id,requirement_id,target_kind,target_id,type FROM requirement_record_links"):
        yield "requirement:"+r[1], f"{r[2]}:{r[3]}", r[4], f"requirement_record_links:{r[0]}", {}
    for r in conn.execute("SELECT id,src_material_id,dst_material_id,rel_type FROM material_rel"):
        yield f"material:{r[1]}", f"material:{r[2]}", r[3], f"material_rel:{r[0]}", {}
    for row, ref, bound in _material_links(conn, versions, bindings):
        yield ref, f"{row['target_kind']}:{row['target_id']}", "references", f"material_biz_link:{row['id']}", {
            "version_mode": row["version_mode"], "version_ref": bound}


def _walk(nodes, edges, root, mode, depth, limit):
    adjacency = defaultdict(list)
    for src, dst, kind, origin, extra in edges:
        if src not in nodes or dst not in nodes or (mode != "relations" and kind != "depends"):
            continue
        edge = dict(src=src, dst=dst, type=kind, source=origin, **extra)
        if kind == "depends" and nodes[src]["kind"] == "task":
            edge["prerequisite_closed"] = nodes[dst].get("status") in DONE_PREREQ_STATUSES
        if mode != "downstream":
            adjacency[src].append((dst, edge))
        if mode != "upstream":
            adjacency[dst].append((src, edge))
    paths = {root: [root]}
    queue = deque([root])
    kept = {}
    truncated = False
    while queue:
        current = queue.popleft()
        for target, edge in sorted(adjacency[current], key=lambda v: (v[0], v[1]["type"], v[1]["source"])):
            if len(paths[current]) > depth:
                truncated |= target not in paths
                continue
            if target not in paths:
                if len(paths) >= limit:
                    truncated = True
                    continue
                paths[target] = [*paths[current], target]
                queue.append(target)
            kept[edge["src"], edge["dst"], edge["type"], edge["source"]] = edge
    return [dict(nodes[k], distance=len(path)-1, path=path) for k, path in paths.items()], list(kept.values()), truncated


def knowledge(db_path, ref: str, mode: str = "object", *, depth: int = 1, limit: int = 50,
              as_of: str | None = None, include_types=None, title: str | None = None,
              scope: dict | None = None) -> dict[str, Any]:
    if mode not in MODES or type(depth) is not int or not 1 <= depth <= 6 or type(limit) is not int or not 2 <= limit <= 100:
        raise field_error("mode", "查询模式、层数或对象上限无效")
    if as_of is not None and mode != "versions":
        raise field_error("as_of", "仅版本效力支持时点查询")
    try:
        day = parse_day(as_of) if as_of is not None else date.today()
    except ValueError as exc:
        raise field_error("as_of", "请提供有效的 YYYY-MM-DD 日期") from exc
    allowed = {"task", "risk", "agenda", "requirement", "file"} if include_types is None else set(include_types)
    with engine.connection(db_path, readonly=True) as conn:
        conn.execute("BEGIN")
        nodes, versions, bindings = _objects(conn, allowed)
        if title:
            candidates = [k for k, n in nodes.items() if n["title"] == title and
                          (mode != "versions" or n["kind"] == "material") and
                          (mode not in ("upstream", "downstream") or n["kind"] in entity_sync.DEFAULT_ENTITY_FLAGS) and
                          all(n.get(key) == value for key, value in (scope or {}).items())]
            if len(candidates) != 1:
                raise AppError("ambiguous_object", "当前范围无法唯一定位，请指定对象编号", 422)
            ref = candidates[0]
        if ref not in nodes:
            raise AppError("unknown_object", "对象不在可查询范围内", 404)
        data = dict(root=ref, mode=mode, revision=engine.current_revision(conn), nodes=[nodes[ref]],
                    edges=[], truncated=False, scope="indexed")
        if mode == "versions":
            if ref not in versions:
                raise field_error("ref", "效力查询需要资料对象")
            data["timeline"] = timeline(versions[ref], day)
            if nodes[ref].get("incomplete_history"):
                data["timeline"].update(state="unknown", effective_ref=None)
        elif mode != "object":
            deps = mode != "relations"
            if deps and nodes[ref]["kind"] not in {"task", "risk", "agenda", "requirement"}:
                raise field_error("ref", "依赖查询需要工作项、风险、事项或需求")
            edges = _edges(conn, nodes, versions, bindings, deps)
            data["nodes"], data["edges"], data["truncated"] = _walk(nodes, edges, ref, mode, depth, limit)
        return data


def effective_passages(db_path, material_id: int, as_of: str | None):
    """Resolve tags and read the matching indexed text in one consistent snapshot."""
    try:
        day = parse_day(as_of) if as_of is not None else date.today()
    except ValueError as exc:
        raise field_error("as_of", "请提供有效的 YYYY-MM-DD 日期") from exc
    ref = f"material:{material_id}"
    with engine.connection(db_path, readonly=True) as conn:
        conn.execute("BEGIN")
        nodes, versions, _ = _objects(conn, {"file"})
        visible = versions.get(ref, [])
        outcome = timeline(visible, day)
        if nodes.get(ref, {}).get("incomplete_history"):
            outcome.update(state="unknown", effective_ref=None)
        if not outcome["effective_ref"]:
            return outcome, []
        generation = int(service.get_meta(conn, "active_generation", "1"))
        chunks = conn.execute(
            "SELECT c.id AS chunk_id,c.seq,c.text,c.locator,c.heading_path,d.id AS doc_id,"
            "d.source_ref AS ref,d.version_id,d.version_seq,d.version_label,d.is_final,d.origin_kind,"
            "d.module_id,d.stage_id,d.material_id FROM knowledge_docs d "
            "JOIN knowledge_chunks c ON c.doc_id=d.id WHERE d.in_qa_scope=1 AND d.origin_kind='file' "
            "AND d.material_id=? AND d.source_ref=? AND c.generation=? ORDER BY c.seq",
            (material_id, outcome["effective_ref"], generation)).fetchall()
        items = [dict(row, group_key=ref, title=nodes[ref]["title"], single_chunk=len(chunks)==1,
                      is_latest=row["version_id"] == visible[-1]["id"], is_effective=True,
                      title_exact=True, module_name=None, score=1.0, snippet=row["text"][:120])
                 for row in chunks]
        return outcome, items
