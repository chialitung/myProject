"""record_links endpoint, self-link, progress_id ownership and duplicate rules."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from app.domain_common import field_error, ident
from app.modules.records.domain.context import RecordContext

LINK_TYPES = ("related", "depends", "progress", "next")
ENDPOINT_KINDS = ("task", "risk", "agenda")


def parse_endpoint(value) -> tuple[str, int]:
    if isinstance(value, str) and ":" in value:
        kind, _, raw_id = value.partition(":")
        if kind in ENDPOINT_KINDS and raw_id.isdigit():
            uid = int(raw_id)
            if ident(uid):
                return kind, uid
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        kind, uid = value
        if kind in ENDPOINT_KINDS and ident(uid):
            return kind, uid
    raise field_error("endpoint", "无效关系端点，格式应为 kind:id")


def link_endpoints(edge: Mapping) -> tuple[str, int, str, int]:
    if all(k in edge for k in ("src_kind", "src_id", "dst_kind", "dst_id")):
        sk, si, dk, di = edge["src_kind"], edge["src_id"], edge["dst_kind"], edge["dst_id"]
        if isinstance(si, str) and si.isdigit():
            si = int(si)
        if isinstance(di, str) and di.isdigit():
            di = int(di)
        if sk not in ENDPOINT_KINDS or dk not in ENDPOINT_KINDS or not ident(si) or not ident(di):
            raise field_error("src_id", "无效关系端点")
        return sk, si, dk, di
    for pair in (("from", "to"), ("src", "dst")):
        if pair[0] in edge and pair[1] in edge:
            sk, si = parse_endpoint(edge[pair[0]])
            dk, di = parse_endpoint(edge[pair[1]])
            return sk, si, dk, di
    raise field_error("src_id", "缺少关系端点")


def edge_key(edge: Mapping) -> tuple[str, int, str, int, str, str]:
    sk, si, dk, di = link_endpoints(edge)
    rtype = edge.get("type")
    pid = edge.get("progress_id")
    return sk, si, dk, di, rtype, pid or ""


def validate_progress_id(progress_id: str | None, src_progress: Iterable[Mapping] | None) -> bool:
    if progress_id is None:
        return True
    if not isinstance(progress_id, str):
        raise field_error("progress_id", "progress_id 只能为 null 或字符串")
    ids = {
        e.get("id") for e in (src_progress or []) if isinstance(e, Mapping)
    }
    if progress_id not in ids:
        raise field_error("progress_id", "progress_id 不属于来源记录的进展")
    return True


def validate_link(
    link: Mapping,
    *,
    ctx: RecordContext | Mapping | None = None,
    existing_links: Iterable[Mapping] | None = None,
) -> dict:
    if not isinstance(link, Mapping):
        raise field_error("link", "关系须为对象")
    rctx = ctx if isinstance(ctx, RecordContext) else RecordContext(ctx)
    sk, si, dk, di = link_endpoints(link)
    rtype = link.get("type")
    if rtype not in LINK_TYPES:
        raise field_error("type", "未知或无效的关系类型")
    if sk == dk and si == di:
        raise field_error("src_id", "禁止自关联")
    for kind, uid, prefix in ((sk, si, "src_id"), (dk, di, "dst_id")):
        if not rctx.exists(kind, uid):
            raise field_error(prefix, "关系端点不存在")
    progress_id = link.get("progress_id")
    if progress_id is not None and not isinstance(progress_id, str):
        raise field_error("progress_id", "progress_id 只能为 null 或字符串")
    if rtype == "progress" and progress_id:
        known = rctx.progress_ids(sk, si)
        if known is None or progress_id not in known:
            raise field_error("progress_id", "progress_id 不属于来源记录的进展")

    source = existing_links if existing_links is not None else rctx.links
    if source is not None:
        new_key = (sk, si, dk, di, rtype, progress_id or "")
        for other in source:
            if not isinstance(other, Mapping):
                continue
            if link.get("id") is not None and other.get("id") == link.get("id"):
                continue
            try:
                other_key = edge_key(other)
            except Exception:
                continue
            if other_key == new_key:
                raise field_error("type", "关系已存在，不可重复插入")

    return {
        **dict(link),
        "src_kind": sk,
        "src_id": si,
        "dst_kind": dk,
        "dst_id": di,
        "type": rtype,
        "progress_id": progress_id,
        "progress_key": progress_id or "",
        "from": f"{sk}:{si}",
        "to": f"{dk}:{di}",
    }


def validate_links(
    links: Iterable[Mapping],
    *,
    ctx: RecordContext | Mapping | None = None,
    existing_links: Iterable[Mapping] | None = None,
) -> list[dict]:
    rctx = ctx if isinstance(ctx, RecordContext) else RecordContext(ctx)
    base_existing = list(existing_links) if existing_links is not None else (list(rctx.links) if rctx.links else [])
    result: list[dict] = []
    seen: set[tuple] = set()
    for item in links:
        normalized = validate_link(item, ctx=rctx, existing_links=base_existing)
        key = edge_key(normalized)
        if key in seen:
            raise field_error("type", "关系重复，不可重复插入")
        seen.add(key)
        result.append(normalized)
    return result
