"""Project-scoped snapshots. No model access or business writes."""

import json
import re
from collections import deque
from datetime import date

from app.db import extract, now
from app.domain.checks import DATES, STRINGS, TABLES, check, digest, dump
from app.stakeholders import directory

FIELDS = {
    "id",
    "projectId",
    "moduleId",
    "stageId",
    "taskId",
    "taskIds",
    "riskIds",
    "stageKey",
    "status",
    "type",
    "orderNo",
    "seq",
    "isEstimated",
    "archived",
    "needInfo",
    "isRisk",
    "completionTaskId",
    "sourceProgress",
    "record",
    "progressId",
    "createdAt",
    "doneDate",
    "from",
    "to",
    "notes",
    "date",
    "body",
    "createdSeq",
    "requester",
    "proposedAt",
    "version",
    "reason",
    "title",
    "description",
    "role",
    "active",
    "revision",
    "purpose",
    "scope",
    "focus",
}
for group in STRINGS.values():
    FIELDS.update(group.split())
for group in DATES.values():
    FIELDS.update(group)

SENSITIVE = re.compile(
    r"(?i)[\w.+-]+@[\w.-]+|(?<!\d)1\d{10}(?!\d)|\bsk-[\w-]+|(?:password|secret|token|api[_ -]?key|密钥|密码|bearer)\s*[:=： ]\s*[^\s,，。]+"
)


def records(board):
    yield "project:1", board["project"]
    for kind, table in TABLES.items():
        for row in board.get(table, []):
            yield f"{kind}:{row['id']}", row
    pool = board.get("requirementPool", {})
    for row in pool.get("items", []):
        yield "requirement:" + row["id"], row
    for key, links in [
        ("relation", board.get("recordLinks", [])),
        ("taskLink", board.get("links", [])),
        ("requirementLink", pool.get("links", [])),
    ]:
        for i, row in enumerate(links):
            yield f"{key}:{i}", row


def paths(pool, root):
    queue = deque([root])
    found = {root: []}
    edges = {}
    for edge in pool.get("links", []):
        for side, other in [("from", "to"), ("to", "from")]:
            edges.setdefault(edge[side], []).append((edge[other], edge))
    while queue:
        item = queue.popleft()
        for target, edge in edges.get(item, []):
            if target not in found:
                found[target] = found[item] + [edge]
                queue.append(target)
    return found


def lineage(c):
    # Unlike file identity this survives restoring the database from a verified backup.
    return digest(
        [
            list(r)
            for r in c.execute("SELECT revision,normalized_sha256 FROM import_runs ORDER BY revision")
        ]
    )


def epoch(c, store):
    stat = store.path.stat()
    return digest([stat.st_dev, stat.st_ino, lineage(c)])


def snapshot(store, mode, root):
    with store.transaction() as c:
        board, rev, _ = extract(c)
        people = directory(c)
        stamp = epoch(c, store)
        origin = lineage(c)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        extra = {}
        history = []
        if mode == "material":
            if "report_context" in tables:
                for r in c.execute("SELECT revision,purpose,scope,focus FROM report_context"):
                    extra["context:1"] = dict(r)
            if "report_snapshots" in tables:
                for sid, at, version, data in c.execute(
                    "SELECT snapshot_id,captured_at_utc,project_revision,source_json FROM report_snapshots"
                ):
                    history.append((f"history:{sid}:{at}:v{version}/", json.loads(data)))
            if "report_versions" in tables:
                for rid, v, at, data in c.execute(
                    "SELECT report_id,version,edited_at,narrative_json FROM report_versions"
                ):
                    report = json.loads(data)
                    extra[f"report:{rid}:{v}:{at}"] = {
                        k: report[k]
                        for k in (
                            "headline",
                            "items",
                            "risks",
                            "gantt_comment",
                            "potential",
                            "citations",
                        )
                        if k in report
                    }
    current = dict(records(board))
    related = {}
    if mode == "fusion" and root:
        check(root in current and root.startswith("requirement:"), "root", "需求不存在")
        related = paths(board["requirementPool"], root.split(":")[1])
    if mode == "progress" and root:
        check(root in current and root.startswith("task:"), "root", "工作项不存在")
    rows = {}
    names = {}
    for person in people:
        code = "P" + str(person["id"])
        for name in [person["name"], *person["aliases"]]:
            if name:
                names[name] = code
        if mode == "material":
            extra["person:" + code] = {
                k: person[k] for k in ("name", "aliases", "role", "active", "revision")
            }

    def collect(key, row):
        clean = {k: v for k, v in row.items() if k in FIELDS and not isinstance(v, dict)}
        if isinstance(row.get("sourceProgress"), dict):
            clean["sourceProgress"] = {
                k: v
                for k, v in row["sourceProgress"].items()
                if k in ("record", "progressId") and isinstance(v, str)
            }
        for k in ("owner", "riskOwner", "requester"):
            if isinstance(clean.get(k), str) and clean[k]:
                names.setdefault(clean[k], "U" + digest(clean[k])[:8])
        entries = row.get("progress")
        if isinstance(entries, list):
            for i, p in enumerate(entries):
                rows[f"{key}/progress:{p.get('id', i)}"] = {
                    k: p[k] for k in ("id", "date", "body", "createdSeq") if k in p
                }
        elif isinstance(entries, (float, int)):
            clean["progress"] = entries
        rows[key] = clean

    for row in current.values():
        for key in ("owner", "requester", "riskOwner"):
            if isinstance(row.get(key), str) and row[key]:
                names.setdefault(row[key], "U" + digest(row[key])[:8])
    if mode == "material":
        for key, row in current.items():
            collect(key, row)
        for prefix, old in history:
            for key, row in records(old):
                collect(prefix + key, row)
        rows.update(extra)
    elif mode == "fusion":
        for uid, path in related.items():
            item = current.get("requirement:" + uid, {})
            rows["requirement:" + uid] = {
                **{k: item.get(k) for k in ("title", "version", "status", "description", "proposedAt")},
                "path": path,
            }
    elif mode == "progress" and root:
        links = [e for e in board["recordLinks"] if root in (e["from"], e["to"])]
        for key in {root, *(e[k] for e in links for k in ("from", "to"))}:
            collect(key, {k: v for k, v in current[key].items() if k != "progress"})
        for i, e in enumerate(links):
            collect(f"relation:{i}", e)
        for key, r in current.items():
            if (key.startswith("agenda:") and current[root]["id"] in r.get("taskIds", [])) or (
                key.startswith("risk:") and current[root]["id"] == r.get("taskId")
            ):
                collect(key, {k: v for k, v in r.items() if k != "progress"})
    origins = {}
    seen = {}
    for key, row in list(rows.items()):
        logical = key.split("/", 1)[1] if key.startswith("history:") else key
        signature = (logical, digest(row))
        if signature in seen:
            origins.setdefault(seen[signature], []).append(key)
            del rows[key]
        else:
            seen[signature] = key
    return (
        {
            "origins": origins,
            "epoch": stamp,
            "lineage": origin,
            "revision": rev,
            "time": now(),
            "versions": {k: digest(v) for k, v in rows.items()},
            "paths": related,
        },
        current,
        people,
        rows,
        names,
    )


def redact(value, names):
    pattern = (
        re.compile("|".join(map(re.escape, sorted(names, key=len, reverse=True)))) if names else None
    )

    def clean(v):
        if isinstance(v, list):
            return [clean(x) for x in v]
        if isinstance(v, dict):
            return {
                k: x
                if k
                in (
                    "id",
                    "segment",
                    "from",
                    "to",
                    "record",
                    "progressId",
                    "type",
                    "key",
                    "kind",
                    "field",
                )
                else clean(x)
                for k, x in v.items()
                if ":" in k
                or not re.search(r"(?i)email|secret|password|token|credential|api.?key|smtp|phone", k)
            }
        if isinstance(v, str):
            v = SENSITIVE.sub("[已隐藏]", v)
            return pattern.sub(lambda m: names[m.group()], v) if pattern else v
        return v

    return clean(value)


def locate(text, quote, names):
    """Map a redacted quote to a local span. Never send the restored text back upstream."""
    replacements = [(m.start(), m.end(), "[已隐藏]") for m in SENSITIVE.finditer(text)]
    if names:
        for match in re.finditer("|".join(map(re.escape, sorted(names, key=len, reverse=True))), text):
            if not any(start < match.end() and end > match.start() for start, end, _ in replacements):
                replacements.append((match.start(), match.end(), names[match[0]]))
    boundaries = {0: 0}
    cursor = 0
    public = ""
    for start, end, token in sorted(replacements):
        for i in range(cursor, start):
            public += text[i]
            boundaries[len(public)] = i + 1
        public += token
        boundaries[len(public)] = end
        cursor = end
    for i in range(cursor, len(text)):
        public += text[i]
        boundaries[len(public)] = i + 1
    left = public.find(quote)
    right = left + len(quote)
    check(left in boundaries and right in boundaries, "证据", "原句跨越脱敏边界，请重试")
    return boundaries[left], text[boundaries[left] : boundaries[right]]


def segments(text):
    parts = []
    for m in re.finditer(r"[^\r\n]{1,1800}", text):
        if m[0].strip():
            parts.append({"id": f"S{len(parts) + 1:02}", "start": m.start(), "text": m[0]})
    return parts


def groups(items, limit):
    batch = []
    size = 0
    for x in items:
        n = len(dump(x)) + 1
        if batch and size + n > limit:
            yield batch
            batch = []
            size = 0
        batch.append(x)
        size += n
    if batch:
        yield batch


def chunks(rows):
    for key, row in rows.items():
        text = dump(row)
        if len(text) <= 6000:
            yield {"key": key, "data": row}
        else:
            for i in range(0, len(text), 6000):
                yield {"key": key, "offset": i, "fragment": text[i : i + 6000]}


def valid_day(value):
    try:
        return bool(value and date.fromisoformat(value).isoformat() == value)
    except (ValueError, TypeError):
        return False
