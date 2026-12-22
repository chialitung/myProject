"""Independent, rebuildable project knowledge index. Never writes the business store."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app import ai_sources
from app.db import PROTECTED_TREE
from app.domain.checks import BoardError, digest, dump
from app.platform_fs import WINDOWS, reject_windows_links, require_private
from app.stakeholders import directory

STRATEGY = "m1-2"
SCHEMA_VERSION = 1
MAX_CHUNK = 500
SUMMARY_LIMIT = 120

REPORT_FIELDS = {"headline", "items", "risks", "gantt_comment", "potential", "citations"}
BASE_FIELDS = set(ai_sources.FIELDS) | REPORT_FIELDS | {"revision", "role", "active"}
EXCLUDED_TEXT_FIELDS = {
    "id",
    "projectId",
    "moduleId",
    "stageId",
    "taskId",
    "taskIds",
    "riskIds",
    "completionTaskId",
    "stageKey",
    "status",
    "type",
    "orderNo",
    "seq",
    "isEstimated",
    "archived",
    "needInfo",
    "isRisk",
    "createdSeq",
    "revision",
    "active",
    "createdAt",
    "proposedAt",
    "doneDate",
    "resolvedAt",
    "date",
    "planStart",
    "planEnd",
    "actualStart",
    "actualEnd",
    "riskDue",
    "due",
    "dueDate",
    "actualDate",
    "startDate",
    "endDate",
    "progress",
    "sourceProgress",
    "title",
    "completionTaskPending",
}
META_TEXT_FIELDS = {"owner", "riskOwner", "requester"}
KIND_NAMES = {
    "project": "项目",
    "module": "模块",
    "stage": "阶段",
    "task": "工作项",
    "risk": "风险",
    "agenda": "事项",
    "requirement": "需求",
    "context": "背景",
    "person": "人员",
    "report": "周报",
}
KNOWN_INDEX_FILES = (
    "index.sqlite3",
    "index.sqlite3-wal",
    "index.sqlite3-shm",
    "index.sqlite3-journal",
    "index.building.sqlite3",
    "index.building.sqlite3-wal",
    "index.building.sqlite3-shm",
    "index.building.sqlite3-journal",
)

TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS manifest(
        id INTEGER PRIMARY KEY CHECK(id=1), schema_version INTEGER NOT NULL,
        strategy TEXT NOT NULL, environment TEXT NOT NULL, library_id TEXT NOT NULL,
        db_epoch TEXT NOT NULL DEFAULT '', lineage TEXT NOT NULL DEFAULT '', revision INTEGER,
        source_signature TEXT NOT NULL DEFAULT '', source_tokens_json TEXT NOT NULL DEFAULT '{}',
        active_generation INTEGER, previous_generation INTEGER, build_generation INTEGER,
        build_state TEXT NOT NULL DEFAULT 'none', build_error TEXT NOT NULL DEFAULT '',
        build_progress INTEGER NOT NULL DEFAULT 0, build_total INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1, last_success_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        fts_available INTEGER NOT NULL DEFAULT 1, capability_note TEXT NOT NULL DEFAULT '',
        failure_scope TEXT NOT NULL DEFAULT '[]')""",
    """CREATE TABLE IF NOT EXISTS generations(
        generation INTEGER PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
        source_signature TEXT NOT NULL, source_json TEXT NOT NULL,
        object_count INTEGER NOT NULL DEFAULT 0, fragment_count INTEGER NOT NULL DEFAULT 0,
        relation_count INTEGER NOT NULL DEFAULT 0, summary_count INTEGER NOT NULL DEFAULT 0,
        error TEXT NOT NULL DEFAULT '', completed_at TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS objects(
        generation INTEGER NOT NULL, object_key TEXT NOT NULL, parent_key TEXT NOT NULL,
        kind TEXT NOT NULL, title TEXT NOT NULL, module_id INTEGER, stage_id INTEGER,
        status TEXT NOT NULL, archived INTEGER NOT NULL, historical INTEGER NOT NULL,
        writable INTEGER NOT NULL, date TEXT NOT NULL, fields_json TEXT NOT NULL,
        meta_json TEXT NOT NULL, source_digest TEXT NOT NULL, content_digest TEXT NOT NULL,
        PRIMARY KEY(generation, object_key))""",
    """CREATE TABLE IF NOT EXISTS fragments(
        generation INTEGER NOT NULL, fragment_key TEXT NOT NULL, object_key TEXT NOT NULL,
        parent_key TEXT NOT NULL, kind TEXT NOT NULL, field TEXT NOT NULL, seq INTEGER NOT NULL,
        start INTEGER NOT NULL, end INTEGER NOT NULL, date TEXT NOT NULL, text TEXT NOT NULL,
        norm_text TEXT NOT NULL, content_digest TEXT NOT NULL, meta_json TEXT NOT NULL,
        PRIMARY KEY(generation, fragment_key))""",
    """CREATE TABLE IF NOT EXISTS texts(
        generation INTEGER NOT NULL, object_key TEXT NOT NULL, field TEXT NOT NULL,
        text TEXT NOT NULL, PRIMARY KEY(generation, object_key, field))""",
    """CREATE TABLE IF NOT EXISTS terms(
        generation INTEGER NOT NULL, term TEXT NOT NULL, kind TEXT NOT NULL,
        object_key TEXT NOT NULL, detail TEXT NOT NULL,
        PRIMARY KEY(generation, term, kind, object_key))""",
    """CREATE TABLE IF NOT EXISTS relations(
        generation INTEGER NOT NULL, relation_key TEXT NOT NULL, relation_type TEXT NOT NULL,
        from_key TEXT NOT NULL, to_key TEXT NOT NULL, attrs_json TEXT NOT NULL,
        historical INTEGER NOT NULL, source_keys_json TEXT NOT NULL, source_digest TEXT NOT NULL,
        PRIMARY KEY(generation, relation_key))""",
    """CREATE TABLE IF NOT EXISTS summaries(
        generation INTEGER NOT NULL, object_key TEXT NOT NULL, summary_digest TEXT NOT NULL,
        text TEXT NOT NULL, basis_json TEXT NOT NULL, strategy TEXT NOT NULL,
        PRIMARY KEY(generation, object_key))""",
    """CREATE TABLE IF NOT EXISTS sources(
        generation INTEGER NOT NULL, source_key TEXT NOT NULL, target_type TEXT NOT NULL,
        target_key TEXT NOT NULL, origin TEXT NOT NULL, snapshot_time TEXT NOT NULL,
        content_digest TEXT NOT NULL, PRIMARY KEY(generation, source_key))""",
    """CREATE TABLE IF NOT EXISTS aliases(
        generation INTEGER NOT NULL, alias TEXT NOT NULL, target TEXT NOT NULL,
        source TEXT NOT NULL, PRIMARY KEY(generation, alias, target, source))""",
    """CREATE TABLE IF NOT EXISTS update_tasks(
        object_key TEXT PRIMARY KEY, target_revision INTEGER, reason TEXT,
        status TEXT, attempts INTEGER, error TEXT, created_at TEXT, updated_at TEXT)""",
)
CONTENT_TABLES = (
    "objects",
    "fragments",
    "texts",
    "terms",
    "relations",
    "summaries",
    "sources",
    "aliases",
)
FTS_SQL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS fragment_fts USING fts5("
    "generation UNINDEXED, fragment_key UNINDEXED, text, tokenize='trigram')"
)


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def state_root(create=False):
    if WINDOWS:
        state = Path(os.environ.get("LOCALAPPDATA", ""))
    else:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    folder = state / "tm-board"
    if not folder.is_absolute() or ".." in folder.parts or folder.is_relative_to(PROTECTED_TREE):
        raise PermissionError("索引目录须位于用户私有状态目录，不能位于项目目录")
    reject_windows_links(folder)
    if not WINDOWS and any(part.is_symlink() for part in (*folder.parents, folder)):
        raise PermissionError("索引目录不能使用符号链接")
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        folder.lstat()
    except FileNotFoundError:
        if create:
            raise
    else:
        require_private(folder, directory=True)
    return folder


def environment(store):
    return "test" if getattr(store, "testing", False) else "production"


def library_id(store):
    return digest([environment(store), str(store.path.resolve())])[:16]


def library_dir(store):
    return state_root() / "knowledge" / environment(store) / library_id(store)


def index_path(store):
    return library_dir(store) / "index.sqlite3"


def capture(store):
    meta, current, people, rows, names = ai_sources.snapshot(store, "material", "")
    return {"meta": meta, "current": current, "people": people, "rows": rows, "names": names}


def normalize_text(text):
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    value = unicodedata.normalize("NFKC", text).casefold()
    chars = []
    for ch in value:
        if ch.isspace():
            chars.append(" ")
        elif unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn"):
            chars.append(ch)
    return " ".join("".join(chars).split())


def _split_key(key):
    if isinstance(key, str) and key.startswith("history:"):
        idx = key.find("/")
        if idx >= 0:
            return key[: idx + 1], key[idx + 1 :]
    return None, key


def _history_info(key):
    if not isinstance(key, str) or not key.startswith("history:"):
        return None
    idx = key.find("/")
    if idx < 0:
        return {"prefix": "", "sid": "", "at": "", "version": "", "tag": ""}
    prefix = key[: idx + 1]
    core = prefix[len("history:") : -1]
    match = re.match(r"^([^:]*):(.*):v([^:/]*)$", core)
    if not match:
        return {"prefix": prefix, "sid": "", "at": "", "version": "", "tag": core}
    sid, at, version = match.groups()
    return {
        "prefix": prefix,
        "sid": sid,
        "at": at,
        "version": version,
        "tag": f"{at}:v{version}",
    }


def _progress_parts(key):
    prefix, logical = _split_key(key)
    if "/progress:" not in logical:
        return None
    parent_logical, pid = logical.rsplit("/progress:", 1)
    return {
        "prefix": prefix,
        "logical": logical,
        "parent_key": (prefix or "") + parent_logical,
        "pid": pid,
        "source_key": key,
    }


def _is_relation_key(key):
    _, logical = _split_key(key)
    return logical.startswith(("relation:", "taskLink:", "requirementLink:"))


def _kind_from_key(key):
    _, logical = _split_key(key)
    return logical.split(":", 1)[0] if ":" in logical else logical


def _short_code(kind, ident):
    match = re.fullmatch(r"([A-Za-z]*)(0*\d+)", str(ident))
    if not match:
        return None
    letters = match.group(1)[:1].lower() if match.group(1) else {"task": "t", "risk": "r", "agenda": "a"}.get(kind)
    if not letters:
        return None
    return letters + str(int(match.group(2)))


def _logical_key(key):
    return _split_key(key)[1]


def _reverse_origins(meta):
    return {origin: kept for kept, values in (meta.get("origins") or {}).items() for origin in values}


def _source_digest(source_keys, versions, origin_to_kept):
    pairs = []
    for source_key in sorted(set(source_keys)):
        kept = source_key if source_key in versions else origin_to_kept.get(source_key)
        pairs.append([source_key, versions.get(kept, "") if kept is not None else ""])
    return digest(pairs)


def _resolve_endpoint(logical_key, prefix, rows, origin_to_kept):
    if not prefix:
        return logical_key
    candidate = prefix + logical_key
    if candidate in rows:
        return candidate
    if candidate in origin_to_kept:
        return origin_to_kept[candidate]
    return logical_key


def _lookup_row(snapshot, logical_key, prefix):
    rows = snapshot["rows"]
    origin_to_kept = _reverse_origins(snapshot["meta"])
    for candidate in ([prefix + logical_key] if prefix else []) + [logical_key]:
        if candidate in rows:
            return rows[candidate]
        if candidate in origin_to_kept:
            return rows[origin_to_kept[candidate]]
    return None


def _object_fields(kind, row, people_by_code, logical_key):
    if kind == "person":
        code = logical_key.split(":", 1)[1] if ":" in logical_key else ""
        person = people_by_code.get(code)
        if person:
            return {
                "name": person.get("name", ""),
                "aliases": list(person.get("aliases") or []),
                "role": person.get("role", ""),
                "active": person.get("active"),
                "revision": person.get("revision"),
            }
        return {k: v for k, v in row.items() if k in ("name", "aliases", "role", "active", "revision")}
    if kind == "context":
        return {k: v for k, v in row.items() if k in ("revision", "purpose", "scope", "focus")}
    allowed = REPORT_FIELDS if kind == "report" else BASE_FIELDS
    return {k: v for k, v in row.items() if k in allowed and k != "progress"}


def _object_title(kind, row, logical_key, key, people_by_code):
    if kind in ("task", "risk", "agenda", "requirement"):
        title = row.get("title")
    elif kind in ("project", "module", "stage"):
        title = row.get("name")
    elif kind == "person":
        code = logical_key.split(":", 1)[1] if ":" in logical_key else ""
        person = people_by_code.get(code)
        title = person.get("name") if person else row.get("name")
    elif kind == "context":
        title = row.get("purpose") or "项目背景"
    elif kind == "report":
        title = row.get("headline") or key
    else:
        title = row.get("title")
    return title if isinstance(title, str) and title else key


def _object_date(kind, row):
    if kind == "task":
        return row.get("dueDate") or row.get("actualDate") or ""
    if kind == "risk":
        return row.get("due") or row.get("createdAt") or ""
    if kind == "agenda":
        return row.get("dueDate") or row.get("createdAt") or ""
    if kind == "requirement":
        return (row.get("proposedAt") or "")[:10]
    return ""


def _parent_logical(kind, fields, key):
    if kind == "module":
        return "project:1"
    if kind == "stage":
        value = fields.get("moduleId")
        return f"module:{value}" if value is not None else ""
    if kind == "task":
        value = fields.get("stageId")
        return f"stage:{value}" if value is not None else ""
    if kind == "risk":
        for field, prefix in (("taskId", "task"), ("stageId", "stage"), ("moduleId", "module")):
            value = fields.get(field)
            if value is not None:
                return f"{prefix}:{value}"
        return ""
    if kind == "requirement":
        value = fields.get("moduleId")
        return f"module:{value}" if value is not None else ""
    return ""


def plan(snapshot):
    meta = snapshot["meta"]
    rows = snapshot["rows"]
    people = snapshot.get("people") or []
    origins = {key: list(value) for key, value in (meta.get("origins") or {}).items()}
    origin_to_kept = {origin: kept for kept, values in origins.items() for origin in values}
    versions = meta.get("versions") or {}
    version_items = sorted(versions.items())
    plan_meta = {
        "epoch": meta.get("epoch"),
        "lineage": meta.get("lineage"),
        "revision": meta.get("revision"),
        "time": meta.get("time"),
        "versions_digest": digest(version_items),
        "versions_count": len(versions),
        "signature": digest(
            [meta.get("epoch"), meta.get("lineage"), meta.get("revision"), version_items]
        ),
    }
    people_by_code = {"P" + str(p.get("id")): p for p in people}
    objects = {}
    ordered_keys = sorted(rows)
    for key in ordered_keys:
        if _progress_parts(key) or _is_relation_key(key):
            continue
        row = rows[key]
        prefix, logical_key = _split_key(key)
        kind = _kind_from_key(key)
        fields = _object_fields(kind, row, people_by_code, logical_key)
        module_id = row.get("moduleId")
        stage_id = row.get("stageId")
        if module_id is None and stage_id is not None:
            stage_row = _lookup_row(snapshot, f"stage:{stage_id}", prefix)
            if stage_row is not None:
                module_id = stage_row.get("moduleId")
        if kind == "module":
            archived = bool(row.get("archived"))
        elif module_id is not None:
            module_row = _lookup_row(snapshot, f"module:{module_id}", prefix)
            archived = bool(module_row.get("archived")) if module_row else False
        else:
            archived = False
        historical = key.startswith("history:")
        info = _history_info(key)
        parent_logical = _parent_logical(kind, fields, key)
        parent_key = (
            _resolve_endpoint(parent_logical, prefix, rows, origin_to_kept)
            if parent_logical
            else ""
        )
        objects[key] = {
            "key": key,
            "kind": kind,
            "parent_key": parent_key,
            "title": _object_title(kind, row, logical_key, key, people_by_code),
            "module_id": module_id,
            "stage_id": stage_id,
            "status": row.get("status", "") or "",
            "archived": archived,
            "historical": historical,
            "writable": (not historical) and kind in ("task", "risk", "agenda", "requirement"),
            "date": _object_date(kind, row),
            "fields": fields,
            "meta": {"historical": historical, "snapshot_time": info["at"] if info else ""},
            "source_keys": sorted({key, *origins.get(key, [])}),
            "source_digest": "",
        }
    for key in ordered_keys:
        parts = _progress_parts(key)
        if not parts:
            continue
        parent = origin_to_kept.get(parts["parent_key"], parts["parent_key"])
        if parent not in objects:
            info = _history_info(parent)
            objects[parent] = {
                "key": parent,
                "kind": _kind_from_key(parent),
                "parent_key": "",
                "title": parent,
                "module_id": None,
                "stage_id": None,
                "status": "",
                "archived": False,
                "historical": True,
                "writable": False,
                "date": "",
                "fields": {},
                "meta": {"historical": True, "snapshot_time": info["at"] if info else ""},
                "source_keys": sorted({parent, *origins.get(parent, [])}),
                "source_digest": "",
            }
        progress_keys = [key, *origins.get(key, [])]
        objects[parent]["source_keys"] = sorted(
            set(objects[parent]["source_keys"]).union(progress_keys)
        )
    for entry in objects.values():
        entry["source_digest"] = _source_digest(
            entry["source_keys"], versions, origin_to_kept
        )

    relations = {}
    relation_row_keys = {}

    def add_relation(
        rel_type,
        from_key,
        to_key,
        *,
        progress_id=None,
        attrs=None,
        source_keys,
    ):
        suffix = f"|{progress_id}" if progress_id else ""
        key = f"{rel_type}|{from_key}|{to_key}{suffix}"
        attrs_value = attrs or {}
        if key in relations:
            existing = relations[key]
            try:
                merged_attrs = json.loads(existing["attrs"])
            except ValueError:
                merged_attrs = {}
            if not isinstance(merged_attrs, dict):
                merged_attrs = {}
            merged_attrs.update(attrs_value)
            merged_keys = sorted(set(existing["source_keys"]).union(source_keys))
            existing["attrs"] = dump(merged_attrs)
            existing["source_keys"] = merged_keys
            existing["historical"] = all(k.startswith("history:") for k in merged_keys)
            existing["source_digest"] = _source_digest(merged_keys, versions, origin_to_kept)
        else:
            keys = sorted(set(source_keys))
            relations[key] = {
                "key": key,
                "type": rel_type,
                "from_key": from_key,
                "to_key": to_key,
                "attrs": dump(attrs_value),
                "historical": all(k.startswith("history:") for k in keys),
                "source_keys": keys,
                "source_digest": _source_digest(keys, versions, origin_to_kept),
            }
        return key

    for key in ordered_keys:
        if not _is_relation_key(key):
            continue
        row = rows[key]
        prefix, logical_key = _split_key(key)
        rel_kind = logical_key.split(":", 1)[0]
        source_keys = [key, *origins.get(key, [])]
        progress_id = row.get("progressId")
        if progress_id in (None, ""):
            progress_id = None
        if rel_kind == "relation":
            rel_type = row.get("type") or "related"
            from_raw, to_raw = row.get("from"), row.get("to")
            from_key = _resolve_endpoint(from_raw, prefix, rows, origin_to_kept) if prefix else from_raw
            to_key = _resolve_endpoint(to_raw, prefix, rows, origin_to_kept) if prefix else to_raw
            attrs = {
                k: v
                for k, v in row.items()
                if k not in ("from", "to", "type", "progressId")
            }
        elif rel_kind == "taskLink":
            rel_type = "next"
            from_key = _resolve_endpoint(
                f"task:{row.get('from')}", prefix, rows, origin_to_kept
            )
            to_key = _resolve_endpoint(f"task:{row.get('to')}", prefix, rows, origin_to_kept)
            progress_id = None
            attrs = {
                k: v
                for k, v in row.items()
                if k not in ("from", "to", "type", "progressId", "id")
            }
        else:
            rel_type = row.get("type") or "related"
            from_key = _resolve_endpoint(
                f"requirement:{row.get('from')}", prefix, rows, origin_to_kept
            )
            to_key = _resolve_endpoint(
                f"requirement:{row.get('to')}", prefix, rows, origin_to_kept
            )
            attrs = {
                k: v
                for k, v in row.items()
                if k not in ("from", "to", "type", "progressId")
            }
        relation_row_keys[key] = add_relation(
            rel_type,
            from_key,
            to_key,
            progress_id=progress_id,
            attrs=attrs,
            source_keys=source_keys,
        )

    for key in sorted(objects):
        entry = objects[key]
        if key not in rows:
            continue
        fields = entry["fields"]
        kind = entry["kind"]
        prefix, logical_key = _split_key(key)
        base_keys = [key, *origins.get(key, [])]

        def endpoint(logical):
            return _resolve_endpoint(logical, prefix, rows, origin_to_kept)

        if kind == "module" and fields.get("projectId", 1) in (None, 1):
            add_relation(
                "contains",
                endpoint("project:1"),
                endpoint(logical_key),
                source_keys=base_keys,
            )
        elif kind == "stage" and fields.get("moduleId") is not None:
            add_relation(
                "contains",
                endpoint(f"module:{fields['moduleId']}"),
                endpoint(logical_key),
                source_keys=base_keys,
            )
        elif kind == "task" and fields.get("stageId") is not None:
            add_relation(
                "contains",
                endpoint(f"stage:{fields['stageId']}"),
                endpoint(logical_key),
                source_keys=base_keys,
            )
        elif kind == "risk":
            if fields.get("moduleId") is not None:
                add_relation(
                    "contains",
                    endpoint(f"module:{fields['moduleId']}"),
                    endpoint(logical_key),
                    source_keys=base_keys,
                )
            if fields.get("taskId") is not None:
                add_relation(
                    "tracks",
                    endpoint(logical_key),
                    endpoint(f"task:{fields['taskId']}"),
                    source_keys=base_keys,
                )
        elif kind == "agenda":
            seen_tasks, seen_risks = set(), set()
            for task_id in fields.get("taskIds") or []:
                if task_id in seen_tasks:
                    continue
                seen_tasks.add(task_id)
                add_relation(
                    "related",
                    endpoint(logical_key),
                    endpoint(f"task:{task_id}"),
                    source_keys=base_keys,
                )
            for risk_id in fields.get("riskIds") or []:
                if risk_id in seen_risks:
                    continue
                seen_risks.add(risk_id)
                add_relation(
                    "related",
                    endpoint(logical_key),
                    endpoint(f"risk:{risk_id}"),
                    source_keys=base_keys,
                )
            completion = fields.get("completionTaskId")
            if completion is not None:
                add_relation(
                    "completion",
                    endpoint(logical_key),
                    endpoint(f"task:{completion}"),
                    source_keys=base_keys,
                )
        elif kind == "requirement" and fields.get("moduleId") is not None:
            add_relation(
                "contains",
                endpoint(f"module:{fields['moduleId']}"),
                endpoint(logical_key),
                source_keys=base_keys,
            )
        source_progress = fields.get("sourceProgress")
        if isinstance(source_progress, dict):
            record = source_progress.get("record")
            pid = source_progress.get("progressId")
            if isinstance(record, str) and record and isinstance(pid, str) and pid:
                add_relation(
                    "origin",
                    endpoint(record),
                    key,
                    progress_id=pid,
                    attrs={"progressId": pid},
                    source_keys=base_keys,
                )

    sources = {}

    def add_source(source_key, target_type, target_key):
        info = _history_info(source_key)
        sources[source_key] = {
            "source_key": source_key,
            "target_type": target_type,
            "target_key": target_key,
            "origin": "history" if source_key.startswith("history:") else "current",
            "snapshot_time": info["at"] if info else "",
        }

    for key in ordered_keys:
        if _is_relation_key(key):
            target_type, target_key = "relation", relation_row_keys.get(key, "")
        elif _progress_parts(key):
            target_type, target_key = "fragment", key
        else:
            target_type, target_key = "object", key
        add_source(key, target_type, target_key)
        for origin_key in origins.get(key, []):
            add_source(origin_key, target_type, target_key)

    alias_set = {("霍根", "hogan", "builtin"), ("hogan", "霍根", "builtin")}
    for person in people:
        names = [person.get("name"), *(person.get("aliases") or [])]
        norms = []
        for name in names:
            if isinstance(name, str):
                norm = normalize_text(name)
                if norm and norm not in norms:
                    norms.append(norm)
        for alias in norms:
            for target in norms:
                if alias != target:
                    alias_set.add((alias, target, "person"))
    return {
        "meta": plan_meta,
        "objects": {key: objects[key] for key in sorted(objects)},
        "relations": {key: relations[key] for key in sorted(relations)},
        "sources": {key: sources[key] for key in sorted(sources)},
        "aliases": sorted(alias_set),
    }


_SENT_END = re.compile(r"[。！？；!?;]+[”’\"'」』）)\]】》〉]*")
_INLINE_MARKER = re.compile(
    r"(?:(?<=\s)|(?<=[；;。！？!?]))(?:\d+[.、)）](?!\d)\s*|[（(]\d+[)）]\s*)"
)


def _trim_span(text, start, end):
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _chunk_span(text, start, end):
    spans = []
    while end - start > MAX_CHUNK:
        window = text[start : start + MAX_CHUNK]
        cut = max(
            window.rfind("，"),
            window.rfind(","),
            window.rfind("、"),
            window.rfind(" "),
        )
        if cut <= 0:
            cut = MAX_CHUNK
        else:
            cut += 1
        chunk_end = start + cut
        while chunk_end > start and text[chunk_end - 1].isspace():
            chunk_end -= 1
        if chunk_end > start:
            spans.append((start, chunk_end))
        start += cut
        while start < end and text[start].isspace():
            start += 1
    start, end = _trim_span(text, start, end)
    if end > start:
        spans.append((start, end))
    return spans


def _split_text(text, clause=False):
    spans = []
    for line in re.finditer(r"[^\r\n]+", text):
        line_start, line_end = line.span()
        boundaries = [match.end() for match in _SENT_END.finditer(text, line_start, line_end)]
        if clause:
            for match in _INLINE_MARKER.finditer(text, line_start, line_end):
                if line_start < match.start() < line_end:
                    boundaries.append(match.start())
        points = sorted({line_start, line_end, *boundaries})
        for left, right in zip(points, points[1:]):
            start, end = _trim_span(text, left, right)
            if start >= end:
                continue
            if end - start > MAX_CHUNK:
                spans.extend(_chunk_span(text, start, end))
            else:
                spans.append((start, end))
    return spans


def _split_meta_text(text):
    start, end = _trim_span(text, 0, len(text))
    if start >= end:
        return []
    if end - start <= MAX_CHUNK:
        return [(start, end)]
    return _chunk_span(text, start, end)


def _report_leaves(path, value):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield from _report_leaves(child_path, child)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _report_leaves(f"{path}[{index}]", child)


def _display_id(entry):
    _, logical = _split_key(entry["key"])
    kind = entry.get("kind", "")
    raw = logical.split(":", 1)[1] if ":" in logical else logical
    if kind in ("task", "risk", "agenda"):
        code = _short_code(kind, raw)
        if code:
            return code.upper()
    if kind == "requirement":
        return raw
    return logical


def _missing(value):
    if value is None or value == "":
        return "未知"
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def render(entry, snapshot):
    object_key = entry["key"]
    rows = snapshot.get("rows") or {}
    meta = snapshot.get("meta") or {}
    origins = meta.get("origins") or {}
    origin_to_kept = _reverse_origins(meta)
    entry_meta = entry.get("meta") or {}
    historical = bool(entry.get("historical", entry_meta.get("historical", False)))
    snapshot_time = entry_meta.get("snapshot_time", "")
    parent_key = entry.get("parent_key", "")
    date = entry.get("date", "") or ""
    fragments = []
    texts = []
    terms = []
    seen_terms = set()

    def add_term(term, kind, detail):
        norm = normalize_text(term)
        if not norm:
            return
        key = (norm, kind, object_key)
        if key in seen_terms:
            return
        seen_terms.add(key)
        terms.append({"term": norm, "kind": kind, "object_key": object_key, "detail": detail})

    def base_meta(extra=None, hist=None, snap_time=None):
        value = {
            "historical": historical if hist is None else hist,
            "snapshot_time": snapshot_time if snap_time is None else snap_time,
            "writable": False,
        }
        if extra:
            value.update(extra)
        return value

    title = entry.get("title") or ""
    if isinstance(title, str) and title.strip():
        fragments.append(
            {
                "fragment_key": f"{object_key}#title",
                "object_key": object_key,
                "parent_key": parent_key,
                "kind": "title",
                "field": "title",
                "seq": 1,
                "start": 0,
                "end": len(title),
                "date": date,
                "text": title,
                "meta": base_meta(),
            }
        )
        texts.append({"object_key": object_key, "field": "title", "text": title})

    fields = entry.get("fields") or {}
    kind = entry.get("kind", "")
    for field_name in sorted(fields):
        if field_name in EXCLUDED_TEXT_FIELDS:
            continue
        value = fields[field_name]
        if kind == "report":
            for path, leaf in _report_leaves(field_name, value):
                if not isinstance(leaf, str) or not leaf.strip():
                    continue
                leaf_kind = (
                    "meta"
                    if path in META_TEXT_FIELDS or (kind == "requirement" and path == "version")
                    else "text"
                )
                spans = (
                    _split_meta_text(leaf)
                    if leaf_kind == "meta"
                    else _split_text(leaf, clause=kind == "requirement" and path == "description")
                )
                if not spans:
                    continue
                texts.append({"object_key": object_key, "field": path, "text": leaf})
                for seq, (start, end) in enumerate(spans, 1):
                    fragments.append(
                        {
                            "fragment_key": f"{object_key}#{path}:{seq}",
                            "object_key": object_key,
                            "parent_key": parent_key,
                            "kind": leaf_kind,
                            "field": path,
                            "seq": seq,
                            "start": start,
                            "end": end,
                            "date": date,
                            "text": leaf[start:end],
                            "meta": base_meta({"json_path": path}),
                        }
                    )
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        if field_name in META_TEXT_FIELDS or (kind == "requirement" and field_name == "version"):
            fragment_kind = "meta"
            spans = _split_meta_text(value)
        else:
            fragment_kind = "text"
            spans = _split_text(value, clause=kind == "requirement" and field_name == "description")
        if not spans:
            continue
        texts.append({"object_key": object_key, "field": field_name, "text": value})
        for seq, (start, end) in enumerate(spans, 1):
            fragments.append(
                {
                    "fragment_key": f"{object_key}#{field_name}:{seq}",
                    "object_key": object_key,
                    "parent_key": parent_key,
                    "kind": fragment_kind,
                    "field": field_name,
                    "seq": seq,
                    "start": start,
                    "end": end,
                    "date": date,
                    "text": value[start:end],
                    "meta": base_meta(),
                }
            )

    progress_index = snapshot.get("_progress_by_parent")
    if progress_index is None:
        progress_index = {}
        for progress_key in sorted(rows):
            parts = _progress_parts(progress_key)
            if not parts:
                continue
            owner = origin_to_kept.get(parts["parent_key"], parts["parent_key"])
            progress_index.setdefault(owner, []).append(
                (progress_key, rows[progress_key], parts)
            )
        snapshot["_progress_by_parent"] = progress_index
    progress_rows = progress_index.get(object_key, [])
    for progress_key, row, parts in progress_rows:
        body = row.get("body")
        if not isinstance(body, str) or not body.strip():
            continue
        pid = row.get("id")
        if pid in (None, ""):
            pid = parts["pid"]
        progress_historical = progress_key.startswith("history:")
        info = _history_info(progress_key)
        progress_time = info["at"] if info else ""
        if progress_historical:
            tag = info["tag"] if info else ""
            field = f"progress:{pid}@{tag}"
        else:
            field = f"progress:{pid}"
        start, end = _trim_span(body, 0, len(body))
        if end - start <= MAX_CHUNK:
            spans = [(start, end)]
        else:
            spans = _split_text(body, clause=False)
        if not spans:
            continue
        texts.append({"object_key": object_key, "field": field, "text": body})
        for seq, (left, right) in enumerate(spans, 1):
            fragment_key = progress_key if seq == 1 else f"{progress_key}#{seq}"
            extra = {
                "progress_id": pid,
                "createdSeq": row.get("createdSeq"),
            }
            fragments.append(
                {
                    "fragment_key": fragment_key,
                    "object_key": object_key,
                    "parent_key": parent_key,
                    "kind": "progress",
                    "field": field,
                    "seq": seq,
                    "start": left,
                    "end": right,
                    "date": row.get("date") or "",
                    "text": body[left:right],
                    "meta": base_meta(extra, progress_historical, progress_time),
                }
            )

    if not historical:
        logical = _logical_key(object_key)
        add_term(logical, "id", logical)
        if kind in ("task", "risk", "agenda"):
            raw_id = logical.split(":", 1)[1] if ":" in logical else logical
            short = _short_code(kind, raw_id)
            if short:
                add_term(short, "id", short)
        elif kind == "requirement":
            raw_id = logical.split(":", 1)[1] if ":" in logical else logical
            add_term(raw_id, "id", raw_id)
            add_term(f"requirement:{raw_id}", "id", logical)
    add_term(title, "title", title)

    type_name = KIND_NAMES.get(kind, kind or "对象")
    parts = [
        f"{type_name} {_display_id(entry)}",
        _missing(entry.get("title")),
        f"状态:{_missing(entry.get('status'))}",
        f"模块:{_missing(entry.get('module_id'))}",
        f"阶段:{_missing(entry.get('stage_id'))}",
        f"归档:{'是' if entry.get('archived') else '否'}",
    ]
    extra_fields = []
    if kind == "task":
        extra_fields = [
            ("经办人", fields.get("owner")),
            ("截止", fields.get("dueDate")),
            ("完成", fields.get("actualDate")),
        ]
    elif kind == "risk":
        extra_fields = [
            ("跟进人", fields.get("owner")),
            ("截止", fields.get("due")),
            ("创建", fields.get("createdAt")),
        ]
    elif kind == "agenda":
        extra_fields = [
            ("经办人", fields.get("owner")),
            ("截止", fields.get("dueDate")),
            ("完成", fields.get("doneDate")),
        ]
    elif kind == "requirement":
        proposed = fields.get("proposedAt")
        proposed_day = proposed[:10] if isinstance(proposed, str) else proposed
        extra_fields = [
            ("提出人", fields.get("requester")),
            ("版本", fields.get("version")),
            ("提出", proposed_day),
        ]
    elif kind == "project":
        extra_fields = [("开始", fields.get("startDate")), ("结束", fields.get("endDate"))]
    elif kind == "module":
        extra_fields = [("编码", fields.get("code"))]
    elif kind == "stage":
        extra_fields = [("开始", fields.get("planStart")), ("截止", fields.get("planEnd"))]
    elif kind == "person":
        extra_fields = [("角色", fields.get("role")), ("启用", fields.get("active"))]
    elif kind == "context":
        extra_fields = [("版本", fields.get("revision"))]
    parts.extend(f"{label}:{_missing(value)}" for label, value in extra_fields)
    lines = [" · ".join(parts)]
    if historical or entry_meta.get("historical"):
        lines.append(f"历史快照: {_missing(snapshot_time)}")

    progress_fragments = [
        item
        for item in fragments
        if item["kind"] == "progress" and bool(item["meta"].get("historical")) == historical
    ]

    def progress_order(item):
        created = item["meta"].get("createdSeq")
        return (
            item.get("date") or "",
            created if isinstance(created, int) and not isinstance(created, bool) else -1,
            item["fragment_key"],
        )

    progress_fragments.sort(key=progress_order)
    basis = []
    for item in progress_fragments[-3:]:
        excerpt = item["text"][:SUMMARY_LIMIT]
        lines.append(f"[{_missing(item.get('date'))}] {excerpt}")
        basis.append(
            {
                "fragment_key": item["fragment_key"],
                "digest": digest(item["text"]),
                "field": item.get("field", ""),
                "start": item.get("start", 0),
                "end": item.get("end", 0),
                "date": item.get("date", ""),
            }
        )
    for item in fragments:
        if item["kind"] == "progress":
            continue
        basis.append(
            {
                "fragment_key": item["fragment_key"],
                "digest": digest(item["text"]),
                "field": item.get("field", ""),
                "start": item.get("start", 0),
                "end": item.get("end", 0),
                "date": item.get("date", ""),
            }
        )
    basis.append({"fragment_key": object_key, "digest": digest(fields)})
    summary = {"text": "\n".join(lines), "basis": basis, "strategy": STRATEGY}
    return {"fragments": fragments, "texts": texts, "terms": terms, "summary": summary}


def _connect_index(path, *, readonly=False):
    if readonly:
        target = path.absolute().as_uri() + "?mode=ro"
        conn = sqlite3.connect(target, uri=True, timeout=3, isolation_level=None)
    else:
        conn = sqlite3.connect(str(path), timeout=3, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=3000")
    return conn


def _fts_probe(conn):
    try:
        conn.execute(FTS_SQL)
        return True, ""
    except sqlite3.Error as exc:
        message = str(exc).splitlines()[0][:200]
        return False, f"检索能力受限：FTS5 trigram 不可用（{message}）"


def _ensure_schema(conn, store):
    for statement in TABLE_STATEMENTS:
        conn.execute(statement)
    row = conn.execute("SELECT id FROM manifest WHERE id=1").fetchone()
    if row is not None:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fragment_fts'"
        ).fetchone() is None:
            existing = conn.execute("SELECT fts_available, capability_note FROM manifest WHERE id=1").fetchone()
            if existing["fts_available"]:
                ok, note = _fts_probe(conn)
                if not ok:
                    conn.execute(
                        "UPDATE manifest SET fts_available=0, capability_note=? WHERE id=1",
                        (note,),
                    )
        return
    ok, note = _fts_probe(conn)
    if not ok and "受限" not in note:
        note = "检索能力受限：" + note
    stamp = now()
    conn.execute(
        """INSERT INTO manifest(
            id,schema_version,strategy,environment,library_id,created_at,updated_at,
            fts_available,capability_note)
           VALUES(1,?,?,?,?,?,?,?,?)""",
        (
            SCHEMA_VERSION,
            STRATEGY,
            environment(store),
            library_id(store),
            stamp,
            stamp,
            1 if ok else 0,
            note,
        ),
    )


def _ensure_library_dir(store):
    root = state_root(create=True)
    base = root
    for name in ("knowledge", environment(store), library_id(store)):
        base = base / name
        reject_windows_links(base)
        if base.is_symlink():
            raise BoardError("knowledge_path", "索引目录不能使用符号链接", 503)
        try:
            base.lstat()
        except FileNotFoundError:
            base.mkdir(mode=0o700, exist_ok=True)
        require_private(base, directory=True)
    if base.resolve().is_relative_to(PROTECTED_TREE):
        raise BoardError("knowledge_path", "索引不得位于原项目目录", 503)
    return base


_MAINT_LOCAL = threading.local()
_MAINT_PROCESS_LOCK = threading.Lock()


@contextmanager
def maintenance_lock(store, *, wait=0.0):
    """Cross-process maintenance lock for index/vector writers. Reentrant in one thread."""
    try:
        directory = _ensure_library_dir(store)
    except PermissionError as exc:
        raise BoardError("knowledge_path", str(exc) or "索引目录权限不安全", 503) from None
    except (OSError, ValueError) as exc:
        raise BoardError("knowledge_path", "索引目录不可用：" + (str(exc) or "权限不安全"), 503) from None
    path = directory / ".maintenance.lock"
    reject_windows_links(path)
    if path.is_symlink():
        raise BoardError("knowledge_path", "索引锁不能使用符号链接", 503)
    key = str(path)
    depths = getattr(_MAINT_LOCAL, "depths", None)
    if depths is None:
        depths = _MAINT_LOCAL.depths = {}
    if depths.get(key, 0) > 0:
        depths[key] += 1
        try:
            yield
        finally:
            depths[key] -= 1
        return
    deadline = time.monotonic() + max(0.0, float(wait or 0))
    acquired = False
    while True:
        if _MAINT_PROCESS_LOCK.acquire(blocking=False):
            acquired = True
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.02)
    if not acquired:
        raise BoardError("knowledge_busy", "索引或向量任务正在进行，请稍候", 409)
    fd = None
    try:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BoardError("knowledge_path", "索引锁必须是单一普通文件", 503)
        if WINDOWS:
            import msvcrt

            if info.st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            except OSError:
                raise BoardError("knowledge_busy", "索引或向量任务正在进行，请稍候", 409) from None
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise BoardError("knowledge_busy", "索引或向量任务正在进行，请稍候", 409) from None
        depths[key] = 1
        try:
            yield
        finally:
            depths.pop(key, None)
            try:
                if WINDOWS:
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        _MAINT_PROCESS_LOCK.release()


def recover_after_restart(store):
    """Clean stale vector build states once a new process owns the maintenance lock."""
    recovered = 0
    try:
        with maintenance_lock(store):
            from app import knowledge_vector as kv

            recovered = kv.recover_building(store)
    except Exception:  # noqa: BLE001 - startup recovery never blocks the board
        recovered = 0
    return {"vector_recovered": recovered}


def _remove_known_files(store):
    directory_path = library_dir(store)
    if not directory_path.exists():
        return []
    if directory_path.is_symlink():
        raise BoardError("knowledge_path", "索引目录不能使用符号链接", 503)
    try:
        require_private(directory_path, directory=True)
    except PermissionError as exc:
        raise BoardError("knowledge_path", str(exc) or "索引目录权限不安全", 503) from None
    removed = []
    for name in KNOWN_INDEX_FILES:
        item = directory_path / name
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            continue
        try:
            item.unlink()
            removed.append(name)
        except OSError:
            continue
    return removed


def _open_rw(store):
    try:
        _ensure_library_dir(store)
        path = index_path(store)
        reject_windows_links(path)
        if path.is_symlink():
            raise BoardError("knowledge_path", "索引文件不能使用符号链接", 503)
        if not path.exists():
            flags = (
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0)
            )
            os.close(os.open(path, flags, 0o600))
        require_private(path, directory=False)
    except PermissionError as exc:
        raise BoardError("knowledge_path", str(exc) or "索引目录权限不安全", 503) from None
    except OSError as exc:
        raise BoardError("knowledge_path", "索引目录无法访问：" + str(exc), 503) from None
    conn = _connect_index(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_schema(conn, store)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()
        raise
    return conn


def _open_existing_rw(store):
    try:
        directory_path = library_dir(store)
        if directory_path.is_symlink():
            raise BoardError("knowledge_path", "索引目录不能使用符号链接", 503)
        if not directory_path.exists():
            raise BoardError("knowledge_missing", "尚未建立索引", 404)
        require_private(directory_path, directory=True)
        path = index_path(store)
        reject_windows_links(path)
        if path.is_symlink() or not path.is_file():
            raise BoardError("knowledge_missing", "尚未建立索引", 404)
        require_private(path, directory=False)
    except PermissionError as exc:
        raise BoardError("knowledge_path", str(exc) or "索引路径权限不安全", 503) from None
    except OSError as exc:
        raise BoardError("knowledge_unavailable", "索引无法访问：" + str(exc), 503) from None
    conn = _connect_index(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("COMMIT")
    except sqlite3.Error as exc:
        conn.close()
        raise BoardError("knowledge_unavailable", "索引文件损坏或无法打开", 503) from exc
    return conn


def _manifest_row(conn):
    return conn.execute("SELECT * FROM manifest WHERE id=1").fetchone()


def _has_fts_table(conn):
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fragment_fts'"
        ).fetchone()
        is not None
    )


def _drop_generation(conn, generation):
    if generation is None:
        return
    if _has_fts_table(conn):
        try:
            conn.execute("DELETE FROM fragment_fts WHERE generation=?", (generation,))
        except sqlite3.Error:
            pass
    for table in CONTENT_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE generation=?", (generation,))
    conn.execute("DELETE FROM generations WHERE generation=?", (generation,))


def _cleanup_generations(conn, keep):
    keep = {item for item in keep if item is not None}
    existing = [row[0] for row in conn.execute("SELECT generation FROM generations")]
    for generation in existing:
        if generation not in keep:
            _drop_generation(conn, generation)


def _version_digest_for_source(source_key, snapshot):
    meta = snapshot["meta"]
    versions = meta.get("versions") or {}
    if source_key in versions:
        return versions[source_key]
    origin_to_kept = _reverse_origins(meta)
    kept = origin_to_kept.get(source_key)
    return versions.get(kept, "") if kept is not None else ""


def _write_global(conn, generation, snapshot, planned):
    conn.execute("BEGIN IMMEDIATE")
    try:
        for rel in planned["relations"].values():
            conn.execute(
                """INSERT OR REPLACE INTO relations(
                    generation,relation_key,relation_type,from_key,to_key,attrs_json,
                    historical,source_keys_json,source_digest)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    generation,
                    rel["key"],
                    rel["type"],
                    rel["from_key"],
                    rel["to_key"],
                    rel["attrs"],
                    1 if rel["historical"] else 0,
                    dump(rel["source_keys"]),
                    rel["source_digest"],
                ),
            )
        for source in planned["sources"].values():
            conn.execute(
                """INSERT OR REPLACE INTO sources(
                    generation,source_key,target_type,target_key,origin,snapshot_time,content_digest)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    generation,
                    source["source_key"],
                    source["target_type"],
                    source["target_key"],
                    source["origin"],
                    source["snapshot_time"],
                    _version_digest_for_source(source["source_key"], snapshot),
                ),
            )
        for alias, target, source in planned["aliases"]:
            conn.execute(
                "INSERT OR REPLACE INTO aliases(generation,alias,target,source) VALUES(?,?,?,?)",
                (generation, alias, target, source),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _write_rendered(conn, generation, entry, rendered, fts_available):
    object_key = entry["key"]
    if fts_available and _has_fts_table(conn):
        conn.execute(
            """DELETE FROM fragment_fts WHERE generation=? AND fragment_key IN(
                   SELECT fragment_key FROM fragments WHERE generation=? AND object_key=?)""",
            (generation, generation, object_key),
        )
    for table in ("fragments", "texts", "terms", "summaries"):
        conn.execute(f"DELETE FROM {table} WHERE generation=? AND object_key=?", (generation, object_key))
    conn.execute(
        """INSERT OR REPLACE INTO objects(
            generation,object_key,parent_key,kind,title,module_id,stage_id,status,archived,
            historical,writable,date,fields_json,meta_json,source_digest,content_digest)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            generation,
            object_key,
            entry.get("parent_key", ""),
            entry.get("kind", ""),
            entry.get("title", ""),
            entry.get("module_id"),
            entry.get("stage_id"),
            entry.get("status", ""),
            1 if entry.get("archived") else 0,
            1 if entry.get("historical") else 0,
            1 if entry.get("writable") else 0,
            entry.get("date", ""),
            dump(entry.get("fields") or {}),
            dump(entry.get("meta") or {}),
            entry.get("source_digest", ""),
            digest(entry.get("fields") or {}),
        ),
    )
    for fragment in rendered["fragments"]:
        norm = normalize_text(fragment["text"])
        content_digest = digest(fragment["text"])
        conn.execute(
            """INSERT OR REPLACE INTO fragments(
                generation,fragment_key,object_key,parent_key,kind,field,seq,start,end,date,
                text,norm_text,content_digest,meta_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                generation,
                fragment["fragment_key"],
                fragment["object_key"],
                fragment.get("parent_key", ""),
                fragment["kind"],
                fragment["field"],
                fragment["seq"],
                fragment["start"],
                fragment["end"],
                fragment.get("date", ""),
                fragment["text"],
                norm,
                content_digest,
                dump(fragment.get("meta") or {}),
            ),
        )
        if fts_available and _has_fts_table(conn):
            conn.execute(
                "INSERT INTO fragment_fts(generation,fragment_key,text) VALUES(?,?,?)",
                (generation, fragment["fragment_key"], norm),
            )
    for text in rendered["texts"]:
        conn.execute(
            "INSERT OR REPLACE INTO texts(generation,object_key,field,text) VALUES(?,?,?,?)",
            (generation, text["object_key"], text["field"], text["text"]),
        )
    for term in rendered["terms"]:
        conn.execute(
            """INSERT OR REPLACE INTO terms(generation,term,kind,object_key,detail)
               VALUES(?,?,?,?,?)""",
            (generation, term["term"], term["kind"], term["object_key"], term["detail"]),
        )
    summary = rendered["summary"]
    conn.execute(
        """INSERT OR REPLACE INTO summaries(
            generation,object_key,summary_digest,text,basis_json,strategy)
           VALUES(?,?,?,?,?,?)""",
        (
            generation,
            object_key,
            digest(summary["text"]),
            summary["text"],
            dump(summary["basis"]),
            summary["strategy"],
        ),
    )


def _flag(control, name):
    if control is None:
        return False
    value = getattr(control, name, False)
    return bool(value()) if callable(value) else bool(value)


def _stored_signature(row):
    try:
        data = json.loads(row["source_json"])
        return data.get("signature") if isinstance(data, dict) else None
    except (TypeError, ValueError):
        return None


def _generation_counts(conn, generation):
    counts = {}
    for table, key in (
        ("objects", "object_count"),
        ("fragments", "fragment_count"),
        ("relations", "relation_count"),
        ("summaries", "summary_count"),
    ):
        counts[key] = conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE generation=?", (generation,)
        ).fetchone()[0]
    return counts


def _signature_from_snapshot(snapshot):
    meta = snapshot["meta"]
    version_items = sorted((meta.get("versions") or {}).items())
    return digest(
        [meta.get("epoch"), meta.get("lineage"), meta.get("revision"), version_items]
    )


def _token_snapshot(conn):
    tables = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    revision_row = conn.execute("SELECT board_revision FROM projects WHERE id=1").fetchone()
    revision = revision_row[0] if revision_row else None
    context_rows = []
    if "report_context" in tables:
        context_rows = [
            list(row)
            for row in conn.execute(
                "SELECT revision,purpose,scope,focus FROM report_context ORDER BY id"
            )
        ]
    reports = []
    if "report_snapshots" in tables:
        for row in conn.execute(
            "SELECT snapshot_id,project_revision,captured_at_utc,facts_sha256 FROM report_snapshots"
        ):
            reports.append(["snapshot", *row])
    if "report_versions" in tables:
        for row in conn.execute(
            "SELECT report_id,version,edited_at,content_sha FROM report_versions"
        ):
            reports.append(["version", *row])
    reports.sort(key=lambda item: dump(item))
    return revision, context_rows, reports


def source_tokens(store):
    with store.transaction() as conn:
        revision, context_rows, reports = _token_snapshot(conn)
        people = directory(conn)
        epoch = ai_sources.epoch(conn, store)
    return {
        "revision": revision,
        "epoch": epoch,
        "people_digest": digest(people),
        "context_digest": digest(context_rows),
        "reports_digest": digest(reports),
    }


def _validate_generation_content(conn, generation, planned):
    actual_keys = {
        row[0]
        for row in conn.execute(
            "SELECT object_key FROM objects WHERE generation=?", (generation,)
        )
    }
    if actual_keys != set(planned["objects"]):
        raise BoardError("index_invalid", "索引对象清单不完整，已取消发布", 409)
    counts = _generation_counts(conn, generation)
    generation_row = conn.execute(
        "SELECT * FROM generations WHERE generation=?", (generation,)
    ).fetchone()
    orphan_fragments = conn.execute(
        """SELECT COUNT(*) FROM fragments f WHERE f.generation=?
           AND NOT EXISTS(SELECT 1 FROM objects o
           WHERE o.generation=f.generation AND o.object_key=f.object_key)""",
        (generation,),
    ).fetchone()[0]
    if (
        counts["fragment_count"] != generation_row["fragment_count"]
        or counts["object_count"] != generation_row["object_count"]
        or counts["relation_count"] != len(planned["relations"])
        or orphan_fragments
    ):
        raise BoardError("index_invalid", "索引片段、关系校验失败，已取消发布", 409)
    source_count = conn.execute(
        "SELECT COUNT(*) FROM sources WHERE generation=?", (generation,)
    ).fetchone()[0]
    alias_count = conn.execute(
        "SELECT COUNT(*) FROM aliases WHERE generation=?", (generation,)
    ).fetchone()[0]
    if source_count != len(planned["sources"]) or alias_count != len(planned["aliases"]):
        raise BoardError("index_invalid", "索引来源清单校验失败，已取消发布", 409)


def build_index(store, *, control=None, batch_size=25, resume=False, rebuild=False):
    with maintenance_lock(store):
        return _build_index_impl(
            store, control=control, batch_size=batch_size, resume=resume, rebuild=rebuild
        )


def _build_index_impl(store, *, control=None, batch_size=25, resume=False, rebuild=False):
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size < 1:
        raise BoardError("invalid_data", "批量大小须为正整数", 422)
    snapshot = capture(store)
    planned = plan(snapshot)
    plan_meta = planned["meta"]
    signature = plan_meta["signature"]
    tokens = source_tokens(store)
    try:
        conn = _open_rw(store)
    except sqlite3.DatabaseError:
        _remove_known_files(store)
        conn = _open_rw(store)
    try:
        manifest = _manifest_row(conn)
        if (
            manifest["environment"] != environment(store)
            or manifest["library_id"] != library_id(store)
        ):
            raise BoardError("knowledge_identity", "索引库身份与当前业务库不符，请先清理后重建", 409)
        revision_back = (
            manifest["revision"] is not None
            and plan_meta["revision"] is not None
            and plan_meta["revision"] < manifest["revision"]
        )
        if (manifest["db_epoch"] or manifest["lineage"]) and (
            manifest["db_epoch"] != plan_meta["epoch"]
            or manifest["lineage"] != plan_meta["lineage"]
            or revision_back
        ):
            # The business library was replaced, imported or restored: drop old generations.
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute("UPDATE manifest SET active_generation=NULL, previous_generation=NULL WHERE id=1")
                for row in conn.execute("SELECT generation FROM generations").fetchall():
                    _drop_generation(conn, row[0])
                conn.execute("DELETE FROM update_tasks")
                conn.execute(
                    """UPDATE manifest SET build_generation=NULL, build_state='none',
                       build_error='', build_progress=0, build_total=0,
                       db_epoch=?, lineage=?, updated_at=? WHERE id=1""",
                    (plan_meta["epoch"], plan_meta["lineage"], now()),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            manifest = _manifest_row(conn)
        generation = None
        existing = set()
        old_build = manifest["build_generation"]
        if old_build is not None:
            generation_row = conn.execute(
                "SELECT * FROM generations WHERE generation=?", (old_build,)
            ).fetchone()
            can_resume = (
                generation_row is not None
                and manifest["build_state"] in ("paused", "building")
                and resume
                and not rebuild
                and (
                    generation_row["source_signature"]
                    or _stored_signature(generation_row)
                )
                == signature
            )
            if can_resume:
                generation = old_build
                existing = {
                    row[0]
                    for row in conn.execute(
                        "SELECT object_key FROM objects WHERE generation=?", (generation,)
                    )
                }
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE generations SET status='building', error='' WHERE generation=?",
                    (generation,),
                )
                conn.execute(
                    """UPDATE manifest SET build_state='building', build_generation=?,
                       build_error='', build_progress=?, build_total=?, updated_at=? WHERE id=1""",
                    (generation, len(existing), len(planned["objects"]), now()),
                )
                conn.execute("COMMIT")
            else:
                conn.execute("BEGIN IMMEDIATE")
                _drop_generation(conn, old_build)
                conn.execute(
                    """UPDATE manifest SET build_generation=NULL, build_state='none',
                       build_error='', build_progress=0, build_total=0 WHERE id=1"""
                )
                conn.execute("COMMIT")
        if generation is None:
            conn.execute("BEGIN IMMEDIATE")
            next_generation = conn.execute(
                "SELECT COALESCE(MAX(generation),0)+1 FROM generations"
            ).fetchone()[0]
            generation = next_generation
            stamp = now()
            conn.execute(
                """INSERT INTO generations(
                    generation,created_at,status,source_signature,source_json)
                   VALUES(?,?,?,?,?)""",
                (generation, stamp, "building", signature, dump(plan_meta)),
            )
            conn.execute(
                """UPDATE manifest SET build_state='building', build_generation=?,
                   build_error='', build_progress=0, build_total=?, updated_at=? WHERE id=1""",
                (generation, len(planned["objects"]), stamp),
            )
            conn.execute("COMMIT")
        fts_available = bool(_manifest_row(conn)["fts_available"])
        total = len(planned["objects"])
        _write_global(conn, generation, snapshot, planned)
        remaining = [key for key in sorted(planned["objects"]) if key not in existing]
        try:
            if not remaining:
                if _flag(control, "cancelled"):
                    _cancel_build(conn, generation)
                    return {"state": "cancelled"}
                if _flag(control, "paused"):
                    progress = len(existing)
                    _pause_build(conn, generation, progress, total)
                    return {
                        "state": "paused",
                        "build_generation": generation,
                        "build_progress": progress,
                        "build_total": total,
                    }
            while remaining:
                batch = remaining[:batch_size]
                remaining = remaining[batch_size:]
                rendered = [
                    (key, render(planned["objects"][key], snapshot)) for key in batch
                ]
                stamp = now()
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for key, result in rendered:
                        _write_rendered(
                            conn, generation, planned["objects"][key], result, fts_available
                        )
                    counts = _generation_counts(conn, generation)
                    conn.execute(
                        """UPDATE generations SET object_count=?, fragment_count=?,
                           relation_count=?, summary_count=? WHERE generation=?""",
                        (
                            counts["object_count"],
                            counts["fragment_count"],
                            counts["relation_count"],
                            counts["summary_count"],
                            generation,
                        ),
                    )
                    conn.execute(
                        """UPDATE manifest SET build_progress=?, build_total=?,
                           build_state='building', updated_at=? WHERE id=1""",
                        (counts["object_count"], total, stamp),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                if _flag(control, "cancelled"):
                    _cancel_build(conn, generation)
                    return {"state": "cancelled"}
                if _flag(control, "paused"):
                    progress = conn.execute(
                        "SELECT COUNT(*) FROM objects WHERE generation=?", (generation,)
                    ).fetchone()[0]
                    _pause_build(conn, generation, progress, total)
                    return {
                        "state": "paused",
                        "build_generation": generation,
                        "build_progress": progress,
                        "build_total": total,
                    }
            latest = capture(store)
            if _signature_from_snapshot(latest) != signature:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _drop_generation(conn, generation)
                    conn.execute(
                        """UPDATE manifest SET build_state='none', build_generation=NULL,
                           build_error='', build_progress=0, build_total=0, updated_at=?
                           WHERE id=1""",
                        (now(),),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                return {"state": "stale"}
            conn.execute("BEGIN IMMEDIATE")
            try:
                _validate_generation_content(conn, generation, planned)
                old_active = conn.execute(
                    "SELECT active_generation FROM manifest WHERE id=1"
                ).fetchone()[0]
                stamp = now()
                conn.execute(
                    """UPDATE generations SET status='complete', completed_at=?,
                       error='' WHERE generation=?""",
                    (stamp, generation),
                )
                conn.execute(
                    """UPDATE manifest SET active_generation=?, previous_generation=?,
                       strategy=?, schema_version=?, db_epoch=?, lineage=?, revision=?,
                       source_signature=?, source_tokens_json=?, build_generation=NULL,
                       build_state='none', build_error='', build_progress=0, build_total=0,
                       last_success_at=?, updated_at=?, failure_scope='[]' WHERE id=1""",
                    (
                        generation,
                        old_active,
                        STRATEGY,
                        SCHEMA_VERSION,
                        plan_meta["epoch"],
                        plan_meta["lineage"],
                        plan_meta["revision"],
                        signature,
                        dump(tokens),
                        stamp,
                        stamp,
                    ),
                )
                conn.execute(
                    """UPDATE update_tasks SET status='done', error='', updated_at=?
                       WHERE status IN ('pending','running')""",
                    (stamp,),
                )
                _cleanup_generations(conn, {generation, old_active})
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            return status(store)
        except Exception as exc:
            try:
                conn.execute("BEGIN IMMEDIATE")
                stamp = now()
                message = str(exc)[:500]
                conn.execute(
                    "UPDATE generations SET status='failed', error=? WHERE generation=?",
                    (message, generation),
                )
                conn.execute(
                    """UPDATE manifest SET build_state='failed', build_generation=?,
                       build_error=?, failure_scope=?, updated_at=? WHERE id=1""",
                    (generation, message, dump([message[:200]]), stamp),
                )
                conn.execute("COMMIT")
            except sqlite3.Error:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
    finally:
        conn.close()


def _cancel_build(conn, generation):
    conn.execute("BEGIN IMMEDIATE")
    try:
        _drop_generation(conn, generation)
        conn.execute(
            """UPDATE manifest SET build_state='none', build_generation=NULL,
               build_error='', build_progress=0, build_total=0, failure_scope='[]',
               updated_at=? WHERE id=1""",
            (now(),),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _pause_build(conn, generation, progress, total):
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE generations SET status='paused', object_count=? WHERE generation=?",
            (progress, generation),
        )
        conn.execute(
            """UPDATE manifest SET build_state='paused', build_generation=?,
               build_progress=?, build_total=?, updated_at=? WHERE id=1""",
            (generation, progress, total, now()),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _dir_size(path):
    total = 0
    try:
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [
                name
                for name in dirs
                if not (Path(root) / name).is_symlink()
            ]
            for name in files:
                item = Path(root) / name
                try:
                    info = item.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
    except OSError:
        pass
    return total


def _parse_scope(raw):
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return [str(raw)]
    if isinstance(value, list):
        return value
    return [value]


def status(store):
    env = environment(store)
    lib = library_id(store)
    result = {
        "environment": env,
        "library_id": lib,
        "db_name": store.path.name,
        "state": "missing",
        "enabled": False,
        "objects": 0,
        "fragments": 0,
        "relations": 0,
        "summaries": 0,
        "pending": 0,
        "failed": 0,
        "last_success_at": "",
        "updated_at": "",
        "size_bytes": 0,
        "generation": None,
        "build_progress": 0,
        "build_total": 0,
        "build_error": "",
        "failure_scope": [],
        "capability": {"fts": False, "note": "", **_semantic_capability()},
        "reason": "",
    }
    try:
        directory_path = library_dir(store)
    except (PermissionError, OSError, ValueError) as exc:
        result["state"] = "unavailable"
        result["reason"] = "索引目录不可用：" + (str(exc) or "权限不安全")
        return result
    path = directory_path / "index.sqlite3"
    try:
        info = path.lstat()
    except FileNotFoundError:
        if directory_path.exists() and not directory_path.is_symlink():
            result["size_bytes"] = _dir_size(directory_path)
        result["state"] = "missing"
        result["reason"] = "尚未建立索引"
        return result
    except OSError as exc:
        result["state"] = "unavailable"
        result["reason"] = "索引文件无法读取：" + str(exc)
        return result
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        result["state"] = "unavailable"
        result["reason"] = "索引路径不是普通文件"
        result["size_bytes"] = _dir_size(directory_path) if directory_path.exists() else 0
        return result
    result["size_bytes"] = _dir_size(directory_path)
    try:
        if directory_path.is_symlink():
            raise PermissionError("索引目录不能使用符号链接")
        require_private(directory_path, directory=True)
        require_private(path, directory=False)
    except (PermissionError, OSError) as exc:
        result["state"] = "unavailable"
        result["reason"] = "索引文件权限或路径不安全：" + (str(exc) or "权限错误")
        return result
    conn = None
    try:
        conn = _connect_index(path, readonly=True)
        manifest = _manifest_row(conn)
        if manifest is None:
            raise sqlite3.DatabaseError("缺少索引清单")
        active = manifest["active_generation"]
        result["enabled"] = bool(manifest["enabled"])
        result["last_success_at"] = manifest["last_success_at"] or ""
        result["updated_at"] = manifest["updated_at"] or ""
        result["generation"] = active
        result["build_progress"] = int(manifest["build_progress"] or 0)
        result["build_total"] = int(manifest["build_total"] or 0)
        result["build_error"] = manifest["build_error"] or ""
        result["failure_scope"] = _parse_scope(manifest["failure_scope"])
        result["capability"] = {
            "fts": bool(manifest["fts_available"]),
            "note": manifest["capability_note"] or "",
            **_semantic_capability(),
        }
        if active is not None:
            for table, field in (
                ("objects", "objects"),
                ("fragments", "fragments"),
                ("relations", "relations"),
                ("summaries", "summaries"),
            ):
                result[field] = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE generation=?", (active,)
                ).fetchone()[0]
        result["pending"] = conn.execute(
            "SELECT COUNT(*) FROM update_tasks WHERE status='pending'"
        ).fetchone()[0]
        result["failed"] = conn.execute(
            "SELECT COUNT(*) FROM update_tasks WHERE status='failed'"
        ).fetchone()[0]
        if not result["enabled"]:
            result["state"] = "disabled"
            result["reason"] = ""
            return result
        if manifest["strategy"] != STRATEGY or manifest["schema_version"] != SCHEMA_VERSION:
            result["state"] = "unavailable"
            result["reason"] = "索引策略或结构版本已变化，请重建索引"
            return result
        try:
            with store.transaction() as business:
                current_lineage = ai_sources.lineage(business)
                current_epoch = ai_sources.epoch(business, store)
                current_revision_row = business.execute(
                    "SELECT board_revision FROM projects WHERE id=1"
                ).fetchone()
                current_revision = current_revision_row[0] if current_revision_row else None
        except Exception:
            result["state"] = "unavailable"
            result["reason"] = "无法读取当前业务库身份，请稍后重试或重建索引"
            return result
        if manifest["environment"] != env or manifest["library_id"] != lib:
            result["state"] = "unavailable"
            result["reason"] = "索引身份与当前库不符，请重建索引"
            return result
        revision_back = (
            manifest["revision"] is not None
            and current_revision is not None
            and current_revision < manifest["revision"]
        )
        if active is not None or manifest["db_epoch"] or manifest["lineage"]:
            if (
                manifest["db_epoch"] != current_epoch
                or manifest["lineage"] != current_lineage
                or revision_back
            ):
                result["state"] = "unavailable"
                result["reason"] = "索引与当前业务库版本或沿革不符，请重建索引"
                return result
        build_state = manifest["build_state"]
        if build_state == "building":
            result["state"] = "building"
            result["reason"] = ""
            return result
        if build_state == "paused":
            result["state"] = "paused"
            result["reason"] = ""
            return result
        if active is None:
            result["state"] = "unavailable"
            result["reason"] = result["build_error"] or "索引尚未完成"
            return result
        if build_state == "failed":
            result["state"] = "partial"
            result["reason"] = result["build_error"] or "上次构建失败"
            return result
        try:
            current_tokens = source_tokens(store)
            stored_tokens = json.loads(manifest["source_tokens_json"] or "{}")
        except Exception:
            result["state"] = "partial"
            result["reason"] = "无法核对来源版本"
            return result
        if current_tokens != stored_tokens:
            result["state"] = "partial"
            result["reason"] = "来源已变化，待更新"
            return result
        if result["pending"] or result["failed"]:
            result["state"] = "partial"
            result["reason"] = "存在待更新或失败的索引任务"
            return result
        if result["failure_scope"]:
            result["state"] = "partial"
            result["reason"] = "存在失败范围"
            return result
        result["state"] = "complete"
        result["reason"] = ""
        return result
    except sqlite3.Error as exc:
        result["state"] = "unavailable"
        result["reason"] = "索引文件损坏或无法打开：" + str(exc).splitlines()[0][:160]
        return result
    finally:
        if conn is not None:
            conn.close()


def delete_index(store, *, confirm_library=None):
    if confirm_library != library_id(store):
        raise BoardError("knowledge_confirm", "清理索引须确认当前库身份", 409)
    with maintenance_lock(store):
        return _delete_index_impl(store, confirm_library=confirm_library)


def _delete_index_impl(store, *, confirm_library=None):
    try:
        directory_path = library_dir(store)
    except (PermissionError, OSError, ValueError) as exc:
        raise BoardError("knowledge_path", "索引目录不可用：" + (str(exc) or "权限不安全"), 503) from None
    if directory_path.is_symlink():
        raise BoardError("knowledge_path", "索引目录不能使用符号链接", 503)
    if not directory_path.exists():
        return {"deleted": [], "skipped": [], "library_id": library_id(store)}
    try:
        require_private(directory_path, directory=True)
    except PermissionError as exc:
        raise BoardError("knowledge_path", str(exc) or "索引目录权限不安全", 503) from None
    deleted, skipped = [], []
    for name in KNOWN_INDEX_FILES:
        item = directory_path / name
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            skipped.append(name)
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            skipped.append(name)
            continue
        try:
            item.unlink()
            deleted.append(name)
        except OSError:
            skipped.append(name)
    return {"deleted": deleted, "skipped": skipped, "library_id": library_id(store)}


def clear_index(store, *, confirm_library=None):
    return delete_index(store, confirm_library=confirm_library)


def set_enabled(store, enabled):
    with maintenance_lock(store):
        return _set_enabled_impl(store, enabled)


def _set_enabled_impl(store, enabled):
    conn = _open_existing_rw(store)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = _manifest_row(conn)
            if row is None:
                raise BoardError("knowledge_unavailable", "索引清单缺失，请重建索引", 409)
            conn.execute(
                "UPDATE manifest SET enabled=?, updated_at=? WHERE id=1",
                (1 if enabled else 0, now()),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return status(store)


def _semantic_capability():
    note = "未安装本地语义检索组件，当前仅提供关键词检索"
    capability = {"semantic": False, "semantic_note": note}
    try:
        from app import knowledge_models

        component = knowledge_models.component_status()
        capability["semantic"] = bool(component.get("available"))
        capability["semantic_note"] = component.get("reason") or (
            "" if component.get("available") else note
        )
        capability["semantic_enabled"] = bool(component.get("enabled"))
        capability["semantic_models"] = component.get("models", {})
    except Exception:  # noqa: BLE001 - capability probe never breaks keyword index
        pass
    return capability


def _row_dict(row):
    return {key: row[key] for key in row.keys()}


def _decode_object(row):
    data = _row_dict(row)
    data["fields"] = json.loads(data.pop("fields_json") or "{}")
    data["meta"] = json.loads(data.pop("meta_json") or "{}")
    data["archived"] = bool(data["archived"])
    data["historical"] = bool(data["historical"])
    data["writable"] = bool(data["writable"])
    return data


def _decode_fragment(row):
    data = _row_dict(row)
    data["meta"] = json.loads(data.pop("meta_json") or "{}")
    return data


def _active_generation(conn):
    try:
        row = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
    except sqlite3.Error as exc:
        raise BoardError("knowledge_unavailable", "索引不可用：" + str(exc), 503) from exc
    if row is None or row[0] is None:
        raise BoardError("knowledge_unavailable", "索引尚未完成，无法查询", 409)
    return row[0]


def _fetch_fragment(conn, generation, fragment_key):
    row = conn.execute(
        "SELECT * FROM fragments WHERE generation=? AND fragment_key=?",
        (generation, fragment_key),
    ).fetchone()
    if row is None:
        raise BoardError("fragment_missing", "找不到指定片段", 404)
    return _decode_fragment(row)


def locate_fragment(conn, fragment_key):
    generation = _active_generation(conn)
    fragment = _fetch_fragment(conn, generation, fragment_key)
    text_row = conn.execute(
        "SELECT text FROM texts WHERE generation=? AND object_key=? AND field=?",
        (generation, fragment["object_key"], fragment["field"]),
    ).fetchone()
    if text_row is None:
        raise BoardError("fragment_mismatch", "片段缺少原文字段", 409)
    field_text = text_row[0]
    start, end = fragment["start"], fragment["end"]
    if (
        not isinstance(start, int)
        or not isinstance(end, int)
        or start < 0
        or end > len(field_text)
        or field_text[start:end] != fragment["text"]
    ):
        raise BoardError("fragment_mismatch", "片段原文定位校验失败", 409)
    object_row = conn.execute(
        "SELECT * FROM objects WHERE generation=? AND object_key=?",
        (generation, fragment["object_key"]),
    ).fetchone()
    if object_row is None:
        raise BoardError("fragment_mismatch", "片段所属对象不存在", 409)
    return {
        "fragment": fragment,
        "object": _decode_object(object_row),
        "field_text": field_text,
    }


def neighbor_fragments(conn, fragment_key):
    generation = _active_generation(conn)
    fragment = _fetch_fragment(conn, generation, fragment_key)
    previous_row = conn.execute(
        """SELECT * FROM fragments WHERE generation=? AND object_key=? AND field=?
           AND seq<? ORDER BY seq DESC LIMIT 1""",
        (generation, fragment["object_key"], fragment["field"], fragment["seq"]),
    ).fetchone()
    next_row = conn.execute(
        """SELECT * FROM fragments WHERE generation=? AND object_key=? AND field=?
           AND seq>? ORDER BY seq ASC LIMIT 1""",
        (generation, fragment["object_key"], fragment["field"], fragment["seq"]),
    ).fetchone()
    return {
        "previous": _decode_fragment(previous_row) if previous_row is not None else None,
        "next": _decode_fragment(next_row) if next_row is not None else None,
    }


QUERY_LIMIT = 500
HIT_LIMIT = 20
TRIM_CHARS = "\"'“”‘’「」『』()（）[]【】<>《》.,，。!！?？:：;；、*#`~"
PRIORITY = {"exact_id": 0, "title": 1, "alias": 2, "fts": 3, "short": 4}
CHANNEL_ORDER = ("exact_id", "title", "alias", "fts", "short")


def clean_query(query):
    if not isinstance(query, str):
        raise BoardError("query", "请输入检索内容", 422)
    if len(query) > QUERY_LIMIT:
        raise BoardError("query", f"检索内容过长（最多 {QUERY_LIMIT} 字）", 422)
    raw = query.strip()
    while raw and raw[0] in TRIM_CHARS:
        raw = raw[1:]
    while raw and raw[-1] in TRIM_CHARS:
        raw = raw[:-1]
    raw = raw.strip()
    if not raw:
        raise BoardError("query", "请输入检索内容", 422)
    return raw


def _query_tokens(text):
    parts = re.split(r"[\s\-_/\\|,，。;；:：、]+", text)
    tokens = []
    for part in parts:
        token = part.strip(TRIM_CHARS)
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def _id_candidates(norm):
    candidates = {norm}
    for text in [norm, *_query_tokens(norm)]:
        match = re.fullmatch(r"([a-z]+)[-_]?0*(\d{1,12})", text)
        if not match:
            continue
        prefix, digits = match.groups()
        number = int(digits)
        if prefix in ("t", "r", "a"):
            kind = {"t": "task", "r": "risk", "a": "agenda"}[prefix]
            candidates.add(f"{prefix}{number}")
            candidates.add(f"{kind}:{number}")
        elif prefix in ("task", "risk", "agenda"):
            candidates.add(f"{prefix}:{number}")
            candidates.add(f"{prefix[0]}{number}")
        elif prefix == "q":
            candidates.add(f"q{digits}")
            candidates.add(f"requirement:q{digits}")
    return candidates


def _alias_variants(norm, pairs):
    variants = [(norm, None)]
    seen = {norm}
    queue = [(norm, None)]
    for _ in range(2):
        following = []
        for text, _via in queue:
            for alias, target, source in pairs:
                if not alias or alias not in text:
                    continue
                changed = text.replace(alias, target)
                if changed == text or changed in seen:
                    continue
                seen.add(changed)
                detail = {"alias": alias, "target": target, "source": source}
                variants.append((changed, detail))
                following.append((changed, detail))
                if len(variants) >= 12:
                    break
            if len(variants) >= 12:
                break
        queue = following[:8]
        if not queue or len(variants) >= 12:
            break
    return variants[:12]


def _substring_keys(conn, generation, token):
    if not token:
        return set()
    rows = conn.execute(
        "SELECT fragment_key FROM fragments WHERE generation=? AND instr(norm_text, ?) > 0",
        (generation, token),
    ).fetchall()
    return {row[0] for row in rows}


def _fts_token_keys(conn, generation, token):
    literal = '"' + token.replace('"', '""') + '"'
    try:
        rows = conn.execute(
            "SELECT fragment_key FROM fragment_fts WHERE fragment_fts MATCH ? AND generation=?",
            (literal, generation),
        ).fetchall()
    except sqlite3.Error:
        return _substring_keys(conn, generation, token)
    return {row[0] for row in rows}


def _variant_keys(conn, generation, variant_norm, fts_available):
    tokens = _query_tokens(variant_norm)
    if not tokens:
        return set(), {}, False, False
    if fts_available:
        long_tokens = [token for token in tokens if len(token) >= 3]
        short_tokens = [token for token in tokens if len(token) < 3]
        fts_set = None
        for token in long_tokens:
            keys = _fts_token_keys(conn, generation, token)
            fts_set = keys if fts_set is None else fts_set & keys
        short_set = None
        for token in short_tokens:
            keys = _substring_keys(conn, generation, token)
            short_set = keys if short_set is None else short_set & keys
        groups = []
        channel_sets = {}
        if fts_set is not None:
            groups.append(fts_set)
            channel_sets["fts"] = fts_set
        if short_set is not None:
            groups.append(short_set)
            channel_sets["short"] = short_set
        final = set.intersection(*groups) if groups else set()
        return final, channel_sets, bool(long_tokens), bool(short_tokens)
    sets = [_substring_keys(conn, generation, token) for token in tokens]
    final = set.intersection(*sets) if sets else set()
    return final, {"short": final}, False, True


def _open_search(store):
    st = status(store)
    state = st["state"]
    if state == "missing":
        raise BoardError("knowledge_missing", "尚未建立索引，请先在数据管理建立索引", 404)
    if state == "disabled":
        raise BoardError("knowledge_disabled", "知识索引已停用", 409)
    if state == "unavailable":
        raise BoardError("knowledge_unavailable", st["reason"] or "知识索引不可用", 503)
    if st["generation"] is None:
        raise BoardError("knowledge_unavailable", st["reason"] or "索引尚未完成，请稍后重试", 409)
    path = index_path(store)
    try:
        require_private(path.parent, directory=True)
        require_private(path, directory=False)
        conn = _connect_index(path, readonly=True)
        row = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()
        if row is None or row[0] is None:
            conn.close()
            raise BoardError("knowledge_unavailable", "索引尚未完成，请稍后重试", 409)
    except (PermissionError, OSError) as exc:
        raise BoardError("knowledge_unavailable", "索引文件无法读取：" + str(exc), 503) from exc
    except sqlite3.Error as exc:
        raise BoardError("knowledge_unavailable", "索引文件损坏或无法打开", 503) from exc
    return conn, st


def search(store, query, limit=HIT_LIMIT):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise BoardError("limit", "结果数量须为 1–100 的整数", 422)
    raw = clean_query(query)
    norm = normalize_text(raw)
    if not norm:
        raise BoardError("query", "请输入检索内容", 422)
    conn, st = _open_search(store)
    try:
        generation = conn.execute("SELECT active_generation FROM manifest WHERE id=1").fetchone()[0]
        fts_available = bool(conn.execute("SELECT fts_available FROM manifest WHERE id=1").fetchone()[0])
        capability = st.get("capability") or {"fts": fts_available, "note": ""}
        pairs = [
            (row["alias"], row["target"], row["source"])
            for row in conn.execute(
                "SELECT alias,target,source FROM aliases WHERE generation=? ORDER BY alias,target,source",
                (generation,),
            )
        ]
        channel_objects = {name: set() for name in CHANNEL_ORDER}
        channel_fragments = {name: set() for name in ("alias", "fts", "short")}
        matched_terms = {}

        id_terms = _id_candidates(norm)
        placeholders = ",".join("?" for _ in id_terms) or "?"
        term_rows = conn.execute(
            f"""SELECT term,kind,object_key,detail FROM terms
                WHERE generation=? AND term IN ({placeholders}) ORDER BY term,object_key""",
            (generation, *sorted(id_terms)),
        ).fetchall()
        found_id_terms = set()
        for row in term_rows:
            if row["kind"] == "id":
                found_id_terms.add(row["term"])
                channel_objects["exact_id"].add(row["object_key"])
                matched_terms.setdefault(row["object_key"], set()).add(row["term"])
            elif row["kind"] == "title" and row["term"] == norm:
                channel_objects["title"].add(row["object_key"])
                matched_terms.setdefault(row["object_key"], set()).add(row["term"])

        aliases_used = []
        variants = _alias_variants(norm, pairs)
        for variant_norm, via in variants:
            final, channel_sets, long_tokens, short_tokens = _variant_keys(
                conn, generation, variant_norm, fts_available
            )
            if via:
                if final:
                    channel_fragments["alias"] |= final
                    item = {k: via[k] for k in ("alias", "target", "source")}
                    if item not in aliases_used:
                        aliases_used.append(item)
                continue
            for channel, keys in channel_sets.items():
                channel_fragments[channel] |= keys

        missing_ids = []
        for token in re.findall(r"(?<![A-Za-z0-9])[TtRrAaQq]\d{1,12}(?![A-Za-z0-9])", raw):
            norm_token = normalize_text(token)
            candidates = _id_candidates(norm_token)
            if not (candidates & found_id_terms):
                if token not in missing_ids:
                    missing_ids.append(token)
        if re.fullmatch(r"(task|risk|agenda|requirement):[A-Za-z0-9_-]+", norm) and not (
            matched_terms and norm in {t for values in matched_terms.values() for t in values}
        ):
            if raw not in missing_ids:
                missing_ids.append(raw)

        fragment_keys = set()
        for keys in channel_fragments.values():
            fragment_keys |= keys
        fragment_rows = {}
        if fragment_keys:
            ordered = sorted(fragment_keys)
            for start in range(0, len(ordered), 400):
                chunk = ordered[start : start + 400]
                marks = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"SELECT * FROM fragments WHERE generation=? AND fragment_key IN ({marks})",
                    (generation, *chunk),
                ):
                    fragment_rows[row["fragment_key"]] = row

        for channel, keys in channel_fragments.items():
            for key in keys:
                row = fragment_rows.get(key)
                if row is not None:
                    channel_objects[channel].add(row["object_key"])

        object_keys = set()
        for keys in channel_objects.values():
            object_keys |= keys
        object_rows = {}
        if object_keys:
            ordered = sorted(object_keys)
            for start in range(0, len(ordered), 400):
                chunk = ordered[start : start + 400]
                marks = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"SELECT * FROM objects WHERE generation=? AND object_key IN ({marks})",
                    (generation, *chunk),
                ):
                    object_rows[row["object_key"]] = _decode_object(row)

        best_fragments = {}
        for key in sorted(fragment_rows):
            channels = [
                name for name in ("alias", "fts", "short") if key in channel_fragments[name]
            ]
            if not channels:
                continue
            rank = min(PRIORITY[name] for name in channels)
            row = fragment_rows[key]
            object_key = row["object_key"]
            current = best_fragments.get(object_key)
            if current is None or (rank, key) < (current[0], current[2]["fragment_key"]):
                best_fragments[object_key] = (rank, set(channels), row)

        summary_rows = {}
        if object_keys:
            ordered = sorted(object_keys)
            for start in range(0, len(ordered), 400):
                chunk = ordered[start : start + 400]
                marks = ",".join("?" for _ in chunk)
                for row in conn.execute(
                    f"SELECT object_key,text FROM summaries WHERE generation=? AND object_key IN ({marks})",
                    (generation, *chunk),
                ):
                    summary_rows[row["object_key"]] = row["text"]

        hits = []
        for object_key in object_rows:
            channels = set()
            if object_key in channel_objects["exact_id"]:
                channels.add("exact_id")
            if object_key in channel_objects["title"]:
                channels.add("title")
            best = best_fragments.get(object_key)
            if best is not None:
                channels |= best[1]
            if not channels:
                continue
            entry = object_rows[object_key]
            fragment = best[2] if best is not None else None
            fragment_data = _decode_fragment(fragment) if fragment is not None else None
            source_keys = set()
            target_keys = [object_key]
            if fragment_data is not None:
                target_keys.append(fragment_data["fragment_key"])
                if "#" in fragment_data["fragment_key"] and "/progress:" in fragment_data["fragment_key"]:
                    target_keys.append(fragment_data["fragment_key"].split("#", 1)[0])
            marks = ",".join("?" for _ in target_keys)
            for row in conn.execute(
                f"""SELECT source_key FROM sources WHERE generation=?
                    AND target_type IN ('object','fragment') AND target_key IN ({marks})
                    ORDER BY source_key""",
                (generation, *target_keys),
            ):
                source_keys.add(row[0])
            summary = summary_rows.get(object_key, "")
            text = (
                fragment_data["text"]
                if fragment_data is not None
                else (summary.splitlines()[0] if summary else entry.get("title", ""))
            )
            rank = min(PRIORITY[name] for name in channels)
            hits.append(
                {
                    "object_key": object_key,
                    "kind": entry.get("kind", ""),
                    "title": entry.get("title", ""),
                    "module_id": entry.get("module_id"),
                    "stage_id": entry.get("stage_id"),
                    "status": entry.get("status", ""),
                    "archived": bool(entry.get("archived")),
                    "historical": bool(entry.get("historical")),
                    "fragment_historical": bool(
                        fragment_data and fragment_data["meta"].get("historical")
                    ),
                    "snapshot_time": (
                        fragment_data["meta"].get("snapshot_time", "")
                        if fragment_data
                        else (entry.get("meta") or {}).get("snapshot_time", "")
                    ),
                    "writable": bool(entry.get("writable")),
                    "date": entry.get("date", ""),
                    "parent_key": entry.get("parent_key", ""),
                    "channels": [name for name in CHANNEL_ORDER if name in channels],
                    "matched_terms": sorted(matched_terms.get(object_key, set())),
                    "fragment_key": fragment_data["fragment_key"] if fragment_data else None,
                    "fragment_kind": fragment_data["kind"] if fragment_data else "",
                    "field": fragment_data["field"] if fragment_data else "",
                    "start": fragment_data["start"] if fragment_data else None,
                    "end": fragment_data["end"] if fragment_data else None,
                    "fragment_date": fragment_data["date"] if fragment_data else "",
                    "text": text,
                    "sources": sorted(source_keys),
                    "summary": summary,
                }
            )
        hits.sort(
            key=lambda item: (
                min(PRIORITY[name] for name in item["channels"]),
                item["historical"],
                item["object_key"],
            )
        )
        result = {
            "query": query,
            "normalized": norm,
            "state": st["state"],
            "warning": st["reason"] if st["state"] not in ("complete",) else "",
            "capability": capability,
            "channels": {
                name: sorted(channel_objects[name]) for name in CHANNEL_ORDER
            },
            "fragment_channels": {
                name: sorted(channel_fragments[name])[:200]
                for name in ("alias", "fts", "short")
            },
            "aliases_used": aliases_used,
            "missing_ids": missing_ids,
            "total": len(hits),
            "hits": hits[:limit],
        }
        return result
    finally:
        conn.close()


def locate(store, fragment_key):
    conn, _st = _open_search(store)
    try:
        located = locate_fragment(conn, fragment_key)
        located["neighbors"] = neighbor_fragments(conn, fragment_key)
        return located
    finally:
        conn.close()


def _delete_object_rows(conn, generation, object_key, fts_available):
    if fts_available and _has_fts_table(conn):
        conn.execute(
            """DELETE FROM fragment_fts WHERE generation=? AND fragment_key IN(
                   SELECT fragment_key FROM fragments WHERE generation=? AND object_key=?)""",
            (generation, generation, object_key),
        )
    for table in ("fragments", "texts", "terms", "summaries"):
        conn.execute(
            f"DELETE FROM {table} WHERE generation=? AND object_key=?", (generation, object_key)
        )
    conn.execute(
        "DELETE FROM objects WHERE generation=? AND object_key=?", (generation, object_key)
    )


def update_index(store, *, control=None, batch_size=25, resume=False):
    with maintenance_lock(store):
        return _update_index_impl(store, control=control, batch_size=batch_size, resume=resume)


def _update_index_impl(store, *, control=None, batch_size=25, resume=False):
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or batch_size < 1:
        raise BoardError("invalid_data", "批量大小须为正整数", 422)
    snapshot = capture(store)
    planned = plan(snapshot)
    meta = planned["meta"]
    signature = meta["signature"]
    tokens = source_tokens(store)
    try:
        conn = _open_rw(store)
    except sqlite3.DatabaseError:
        _remove_known_files(store)
        result = build_index(store, control=control, batch_size=batch_size, rebuild=True)
        if isinstance(result, dict):
            result = dict(result)
            result["mode"] = "rebuild"
        return result
    try:
        manifest = _manifest_row(conn)
        if manifest is None:
            raise BoardError("knowledge_unavailable", "索引清单缺失，请重建索引", 409)
        if (
            manifest["environment"] != environment(store)
            or manifest["library_id"] != library_id(store)
        ):
            raise BoardError("knowledge_identity", "索引库身份与当前业务库不符，请先清理后重建", 409)
        active = manifest["active_generation"]
        identity_changed = bool(manifest["db_epoch"] or manifest["lineage"]) and (
            manifest["db_epoch"] != meta["epoch"]
            or manifest["lineage"] != meta["lineage"]
            or (
                manifest["revision"] is not None
                and meta["revision"] is not None
                and meta["revision"] < manifest["revision"]
            )
        )
        if active is None or identity_changed:
            conn.close()
            conn = None
            result = build_index(store, control=control, batch_size=batch_size, rebuild=True)
            if isinstance(result, dict):
                result = dict(result)
                result["mode"] = "rebuild"
            return result
        old_build = manifest["build_generation"]
        resuming = False
        new_generation = None
        if old_build is not None and old_build != active:
            generation_row = conn.execute(
                "SELECT * FROM generations WHERE generation=?", (old_build,)
            ).fetchone()
            can_resume = (
                resume
                and manifest["build_state"] in ("paused", "building")
                and generation_row is not None
                and (generation_row["source_signature"] or _stored_signature(generation_row))
                == signature
            )
            if can_resume:
                resuming = True
                new_generation = old_build
            else:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _drop_generation(conn, old_build)
                    conn.execute(
                        """UPDATE manifest SET build_generation=NULL, build_state='none',
                           build_error='', build_progress=0, build_total=0 WHERE id=1"""
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        stored_objects = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT object_key,source_digest FROM objects WHERE generation=?", (active,)
            )
        }
        stored_relations = {
            row[0]: row[1]
            for row in conn.execute(
                "SELECT relation_key,source_digest FROM relations WHERE generation=?", (active,)
            )
        }
        planned_objects = planned["objects"]
        planned_relations = planned["relations"]
        changed_objects = sorted(
            key
            for key, entry in planned_objects.items()
            if stored_objects.get(key) != entry["source_digest"]
        )
        removed_objects = sorted(set(stored_objects) - set(planned_objects))
        changed_relations = sorted(
            key
            for key, entry in planned_relations.items()
            if stored_relations.get(key) != entry["source_digest"]
        )
        removed_relations = sorted(set(stored_relations) - set(planned_relations))
        if not (changed_objects or removed_objects or changed_relations or removed_relations):
            if resuming and new_generation is not None:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _drop_generation(conn, new_generation)
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            conn.execute("BEGIN IMMEDIATE")
            try:
                stamp = now()
                conn.execute(
                    """UPDATE manifest SET revision=?, source_signature=?,
                       source_tokens_json=?, updated_at=?, failure_scope='[]',
                       build_generation=NULL, build_state='none', build_error='',
                       build_progress=0, build_total=0 WHERE id=1""",
                    (meta["revision"], signature, dump(tokens), stamp),
                )
                conn.execute(
                    """UPDATE update_tasks SET status='done', error='', updated_at=?
                       WHERE status IN ('pending','running','failed')""",
                    (stamp,),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            result = status(store)
            result.update(
                mode="incremental",
                changed=[],
                removed=[],
                changed_count=0,
                unchanged=len(planned_objects),
                relations_changed=0,
            )
            return result
        if resuming and new_generation is not None:
            existing_new = {
                row[0]: row[1]
                for row in conn.execute(
                    "SELECT object_key,source_digest FROM objects WHERE generation=?",
                    (new_generation,),
                )
            }
            work = [("del", key) for key in removed_objects if key in existing_new]
            work.extend(
                ("put", key)
                for key in changed_objects
                if existing_new.get(key) != planned_objects[key]["source_digest"]
            )
            total = len(work)
            conn.execute("BEGIN IMMEDIATE")
            try:
                stamp = now()
                conn.execute(
                    "UPDATE generations SET status='building', error='' WHERE generation=?",
                    (new_generation,),
                )
                conn.execute(
                    """UPDATE manifest SET build_state='building', build_generation=?,
                       build_error='', build_progress=?, build_total=?, updated_at=? WHERE id=1""",
                    (new_generation, total - len(work), total, stamp),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        else:
            conn.execute("BEGIN IMMEDIATE")
            try:
                new_generation = conn.execute(
                    "SELECT COALESCE(MAX(generation),0)+1 FROM generations"
                ).fetchone()[0]
                stamp = now()
                conn.execute(
                    """INSERT INTO generations(
                        generation,created_at,status,source_signature,source_json)
                       VALUES(?,?,?,?,?)""",
                    (new_generation, stamp, "building", signature, dump(meta)),
                )
                for table, columns in (
                    (
                        "objects",
                        "object_key,parent_key,kind,title,module_id,stage_id,status,archived,historical,"
                        "writable,date,fields_json,meta_json,source_digest,content_digest",
                    ),
                    (
                        "fragments",
                        "fragment_key,object_key,parent_key,kind,field,seq,start,end,date,text,"
                        "norm_text,content_digest,meta_json",
                    ),
                    ("texts", "object_key,field,text"),
                    ("terms", "term,kind,object_key,detail"),
                    ("summaries", "object_key,summary_digest,text,basis_json,strategy"),
                ):
                    conn.execute(
                        f"INSERT INTO {table}(generation,{columns}) SELECT ?,{columns} "
                        f"FROM {table} WHERE generation=?",
                        (new_generation, active),
                    )
                if manifest["fts_available"] and _has_fts_table(conn):
                    conn.execute(
                        """INSERT INTO fragment_fts(generation,fragment_key,text)
                           SELECT ?,fragment_key,text FROM fragment_fts WHERE generation=?""",
                        (new_generation, active),
                    )
                total = len(changed_objects) + len(removed_objects)
                conn.execute(
                    """UPDATE manifest SET build_state='building', build_generation=?,
                       build_error='', build_progress=0, build_total=?, updated_at=? WHERE id=1""",
                    (new_generation, total, stamp),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            work = [("del", key) for key in removed_objects] + [
                ("put", key) for key in changed_objects
            ]
        fts_available = bool(manifest["fts_available"])
        try:
            _write_global(conn, new_generation, snapshot, planned)
            while work:
                batch = work[:batch_size]
                work = work[batch_size:]
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for action, key in batch:
                        if action == "del":
                            _delete_object_rows(conn, new_generation, key, fts_available)
                        else:
                            rendered = render(planned_objects[key], snapshot)
                            _write_rendered(
                                conn,
                                new_generation,
                                planned_objects[key],
                                rendered,
                                fts_available,
                            )
                    counts = _generation_counts(conn, new_generation)
                    conn.execute(
                        """UPDATE generations SET object_count=?, fragment_count=?,
                           relation_count=?, summary_count=? WHERE generation=?""",
                        (
                            counts["object_count"],
                            counts["fragment_count"],
                            counts["relation_count"],
                            counts["summary_count"],
                            new_generation,
                        ),
                    )
                    conn.execute(
                        """UPDATE manifest SET build_progress=?, build_total=?, updated_at=?
                           WHERE id=1""",
                        (total - len(work), total, now()),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                if _flag(control, "cancelled"):
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        _drop_generation(conn, new_generation)
                        conn.execute(
                            """UPDATE manifest SET build_state='none', build_generation=NULL,
                               build_error='', build_progress=0, build_total=0,
                               failure_scope='[]', updated_at=? WHERE id=1""",
                            (now(),),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                    return {"state": "cancelled", "mode": "incremental"}
                if _flag(control, "paused"):
                    progress = total - len(work)
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        conn.execute(
                            "UPDATE generations SET status='paused' WHERE generation=?",
                            (new_generation,),
                        )
                        conn.execute(
                            """UPDATE manifest SET build_state='paused', build_generation=?,
                               build_progress=?, build_total=?, updated_at=? WHERE id=1""",
                            (new_generation, progress, total, now()),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                    return {
                        "state": "paused",
                        "mode": "incremental",
                        "build_generation": new_generation,
                        "build_progress": progress,
                        "build_total": total,
                    }
            latest = capture(store)
            if _signature_from_snapshot(latest) != signature:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _drop_generation(conn, new_generation)
                    conn.execute(
                        """UPDATE manifest SET build_state='none', build_generation=NULL,
                           build_error='', build_progress=0, build_total=0,
                           updated_at=? WHERE id=1""",
                        (now(),),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                return {"state": "stale", "mode": "incremental"}
            conn.execute("BEGIN IMMEDIATE")
            try:
                counts = _generation_counts(conn, new_generation)
                conn.execute(
                    """UPDATE generations SET object_count=?, fragment_count=?,
                       relation_count=?, summary_count=? WHERE generation=?""",
                    (
                        counts["object_count"],
                        counts["fragment_count"],
                        counts["relation_count"],
                        counts["summary_count"],
                        new_generation,
                    ),
                )
                _validate_generation_content(conn, new_generation, planned)
                stamp = now()
                conn.execute(
                    """UPDATE generations SET status='complete', completed_at=?, error=''
                       WHERE generation=?""",
                    (stamp, new_generation),
                )
                conn.execute(
                    """UPDATE manifest SET active_generation=?, previous_generation=?,
                       strategy=?, schema_version=?, db_epoch=?, lineage=?, revision=?,
                       source_signature=?, source_tokens_json=?, build_generation=NULL,
                       build_state='none', build_error='', build_progress=0, build_total=0,
                       last_success_at=?, updated_at=?, failure_scope='[]' WHERE id=1""",
                    (
                        new_generation,
                        active,
                        STRATEGY,
                        SCHEMA_VERSION,
                        meta["epoch"],
                        meta["lineage"],
                        meta["revision"],
                        signature,
                        dump(tokens),
                        stamp,
                        stamp,
                    ),
                )
                conn.execute(
                    """UPDATE update_tasks SET status='done', error='', updated_at=?
                       WHERE status IN ('pending','running')""",
                    (stamp,),
                )
                _cleanup_generations(conn, {new_generation, active})
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            result = status(store)
            result.update(
                mode="incremental",
                changed=changed_objects,
                removed=removed_objects,
                changed_count=len(changed_objects) + len(removed_objects),
                unchanged=len(planned_objects) - len(changed_objects),
                relations_changed=len(changed_relations) + len(removed_relations),
            )
            return result
        except Exception as exc:
            try:
                conn.execute("BEGIN IMMEDIATE")
                stamp = now()
                message = str(exc)[:500]
                conn.execute(
                    "UPDATE generations SET status='failed', error=? WHERE generation=?",
                    (message, new_generation),
                )
                conn.execute(
                    """UPDATE manifest SET build_state='failed', build_generation=?,
                       build_error=?, failure_scope=?, updated_at=? WHERE id=1""",
                    (new_generation, message, dump([message[:200]]), stamp),
                )
                conn.execute(
                    """UPDATE update_tasks SET status='failed', attempts=attempts+1,
                       error=?, updated_at=? WHERE status IN ('pending','running')""",
                    (message[:300], stamp),
                )
                conn.execute("COMMIT")
            except sqlite3.Error:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
    finally:
        if conn is not None:
            conn.close()


def ensure_fresh(store):
    try:
        st = status(store)
    except Exception as exc:  # noqa: BLE001 - index failures never break business flows
        return {"updated": False, "state": "unavailable", "error": str(exc)[:200]}
    state = st["state"]
    if state in ("missing", "disabled", "complete", "building", "paused"):
        return {"updated": False, "state": state}
    if state == "unavailable":
        reason = st.get("reason", "")
        if (
            "版本或沿革不符" in reason
            or "身份与当前库不符" in reason
            or "策略或结构版本" in reason
        ):
            try:
                result = build_index(store, rebuild=True)
            except BoardError as exc:
                if exc.code == "knowledge_busy":
                    return {"updated": False, "state": "busy"}
                return {"updated": False, "state": "unavailable", "error": str(exc)[:200]}
            except Exception as exc:  # noqa: BLE001
                return {"updated": False, "state": "unavailable", "error": str(exc)[:200]}
            return {
                "updated": True,
                "state": result.get("state") if isinstance(result, dict) else None,
                "result": result,
            }
        return {"updated": False, "state": state, "reason": reason}
    if state == "partial":
        for _ in range(3):
            try:
                result = update_index(store)
            except BoardError as exc:
                if exc.code == "knowledge_busy":
                    return {"updated": False, "state": "busy"}
                return {"updated": False, "state": "partial", "error": str(exc)[:200]}
            except Exception as exc:  # noqa: BLE001
                return {"updated": False, "state": "partial", "error": str(exc)[:200]}
            if result.get("state") == "stale":
                continue
            return {
                "updated": bool(result.get("changed_count")),
                "state": result.get("state"),
                "changed": result.get("changed", []),
                "result": result,
            }
        return {"updated": False, "state": "stale"}
    return {"updated": False, "state": state}


def _upsert_tasks(conn, keys, reason, revision):
    stamp = now()
    queued = 0
    for key in sorted(set(keys)):
        conn.execute(
            """INSERT INTO update_tasks(
                object_key,target_revision,reason,status,attempts,error,created_at,updated_at)
               VALUES(?,?,?,'pending',0,'',?,?)
               ON CONFLICT(object_key) DO UPDATE SET
                 target_revision=excluded.target_revision, reason=excluded.reason,
                 status='pending', error='', updated_at=excluded.updated_at""",
            (key, revision, reason, stamp, stamp),
        )
        queued += 1
    return queued


_LISTENERS = {}
_LISTENERS_LOCK = threading.Lock()


def register_listener(store, callback):
    key = str(store.path.resolve())
    with _LISTENERS_LOCK:
        _LISTENERS.setdefault(key, set()).add(callback)


def unregister_listener(store, callback):
    key = str(store.path.resolve())
    with _LISTENERS_LOCK:
        callbacks = _LISTENERS.get(key)
        if callbacks is not None:
            callbacks.discard(callback)
            if not callbacks:
                _LISTENERS.pop(key, None)


def _notify_listeners(store):
    key = str(store.path.resolve())
    with _LISTENERS_LOCK:
        callbacks = list(_LISTENERS.get(key, ()))
    for callback in callbacks:
        try:
            callback()
        except Exception:  # noqa: BLE001 - listeners never affect business writes
            pass


def after_commit(store, old=None, new=None, changes=None, action="mutation", imported=False, revision=None):
    """Register changed objects after a committed business write. Never raises."""
    try:
        path = index_path(store)
        if not path.is_file():
            return {"queued": 0, "skipped": "missing"}
        probe = _connect_index(path, readonly=True)
        try:
            manifest = _manifest_row(probe)
        finally:
            probe.close()
        if manifest is None or not manifest["enabled"]:
            return {"queued": 0, "skipped": "disabled"}
        if (
            manifest["environment"] != environment(store)
            or manifest["library_id"] != library_id(store)
        ):
            return {"queued": 0, "skipped": "identity"}
        keys = set()
        if imported:
            keys.add("__rebuild__")
        elif changes is not None:
            if changes.get("project_changed"):
                keys.add("project:1")
            for kind in ("module", "stage", "task", "risk", "agenda"):
                block = changes.get(kind) or {}
                for uid in block.get("written", []) or []:
                    keys.add(f"{kind}:{uid}")
                for uid in block.get("deleted", []) or []:
                    keys.add(f"{kind}:{uid}")
            if changes.get("links_changed"):
                keys.add("__relations__")
        if old is not None and new is not None and not imported:
            old_pool = old.get("requirementPool") or {}
            new_pool = new.get("requirementPool") or {}
            old_items = {row["id"]: digest(row) for row in old_pool.get("items", [])}
            new_items = {row["id"]: digest(row) for row in new_pool.get("items", [])}
            for rid in old_items.keys() | new_items.keys():
                if old_items.get(rid) != new_items.get(rid):
                    keys.add(f"requirement:{rid}")
            if digest(old_pool.get("links", [])) != digest(new_pool.get("links", [])):
                keys.add("__relations__")
        if not keys:
            keys.add("__source__")
        try:
            with maintenance_lock(store, wait=1.0):
                conn = _open_existing_rw(store)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        queued = _upsert_tasks(conn, keys, action, revision)
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
                finally:
                    conn.close()
        except BoardError as exc:
            if exc.code == "knowledge_busy":
                _notify_listeners(store)
                return {"queued": 0, "skipped": "busy"}
            raise
        _notify_listeners(store)
        return {"queued": queued, "keys": sorted(keys)[:50]}
    except Exception:  # noqa: BLE001 - index bookkeeping must never fail business writes
        logging.getLogger(__name__).warning("知识索引变更登记失败，将在下次核对时补齐")
        return {"queued": 0, "error": "queued_failed"}


def notify_sources(store, reason="sources"):
    return after_commit(store, action=reason)


def retry_failed(store):
    with maintenance_lock(store):
        return _retry_failed_impl(store)


def _retry_failed_impl(store):
    conn = _open_existing_rw(store)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            stamp = now()
            conn.execute(
                """UPDATE update_tasks SET status='pending', error='', updated_at=?
                   WHERE status='failed'""",
                (stamp,),
            )
            conn.execute(
                "UPDATE manifest SET failure_scope='[]', build_error='', updated_at=? WHERE id=1",
                (stamp,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return status(store)
