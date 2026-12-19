"""Read-only checks against the caller's SQLite snapshot. No SQL, row text, or secrets in results."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.db.mapper import MAP
from app.db_catalog import EXPECTED_COLUMNS
from app.domain.checks import (
    DATES,
    REC,
    STAGE_NAMES,
    STATES,
    TABLES,
    BoardError,
    dump,
    ident,
    valid_creation,
    valid_date,
)
from app.legacy import signature

# A feature's tables are created together, lazily. Absence of the whole group
# is normal; a partially installed group is a problem, not a clean bill of health.
_OPTIONAL = {
    "stakeholders": ("项目联系人", {"stakeholders"}),
    "report_mail": ("周报默认名单", {"report_mail_defaults"}),
    "weekly_delivery": ("周报手动投递", {"report_mail_policy", "report_mail_deliveries"}),
    "report_context": ("周报背景", {"report_context"}),
    "reports": ("周报", {"report_snapshots", "report_runs", "report_receipts", "report_versions"}),
    "legacy": (
        "原邮件规则",
        {
            "notification_policies",
            "notification_recipients",
            "notification_cycles",
            "notification_events",
            "mail_outbox",
            "mail_attempts",
        },
    ),
    "plans": ("邮件计划", {"mail_plans", "mail_templates", "mail_contacts"}),
    "worker": ("计划投递", {"mail_plan_worker", "mail_plan_jobs"}),
}
_CORE = EXPECTED_COLUMNS.keys() - set().union(*(tables for _, tables in _OPTIONAL.values()))
_LABEL = {
    "project": "项目",
    "module": "模块",
    "stage": "阶段",
    "task": "工作项",
    "risk": "风险",
    "agenda": "事项",
    "progress": "进展",
}
_KEEP = "先保留现有数据库与备份，核对服务版本和最近一次可恢复的备份。"
_REVIEW = "在看板中按编号核对原始记录，确认事实后再修改。"


class _Checks:
    def __init__(self, conn):
        self.conn = conn
        self.results = []

    def add(self, key, title, detail, count=0, *, table=None, samples=(), level="error", advice=_KEEP):
        status = level if count or level == "skipped" else "pass"
        item = {"key": key, "title": title, "status": status, "count": count, "detail": detail}
        if count:
            item["suggestion"] = advice
        if table:
            item["table"] = table
        if samples:
            item["samples"] = samples
        self.results.append(item)

    def matches(self, key, title, detail, table, ids, **kw):
        # Only stable, safe integer board IDs are allowed out. Never rowids,
        # hashes, business strings, message identifiers, query errors or examples of text.
        count, samples = 0, []
        for value in ids:
            count += 1
            if len(samples) < 5 and ident(value) and value not in samples:
                samples.append(value)
        self.add(key, title, detail, count, table=table, samples=samples, **kw)

    def where(self, key, title, detail, table, condition, *, args=(), **kw):
        # Identifiers and predicates below are code constants. Values go through SQLite bindings.
        if table in TABLES.values():
            ids = self.conn.execute(f"SELECT legacy_id FROM main.{table} WHERE {condition}", args)
            self.matches(key, title, detail, table, (r[0] for r in ids), **kw)
        else:
            count = self.conn.execute(
                f"SELECT count(*) FROM main.{table} WHERE {condition}", args
            ).fetchone()[0]
            self.add(key, title, detail, count, table=table, **kw)


def _storage(check):
    c = check.conn
    ok = [r[0] for r in c.execute("PRAGMA main.integrity_check(20)")] == ["ok"]
    check.add(
        "integrity",
        "SQLite 完整性",
        "检查文件页、索引与表约束。按整库判断，不展示原始诊断。",
        int(not ok),
    )
    schema = c.execute("PRAGMA main.table_list")
    if not schema.description:
        raise sqlite3.OperationalError("SQLite 3.37+ required for safe table discovery")
    tables = {r[1] for r in schema if r[0] == "main" and r[2] == "table"}
    ready = set()
    core = _CORE
    if "alembic_version" in tables and c.execute(
        "SELECT 1 FROM alembic_version WHERE version_num='0001_board'"
    ).fetchone():
        core = core - {"requirements", "requirement_links", "requirement_progress"}
    for group, (title, names) in {"core": ("看板", core), **_OPTIONAL}.items():
        key = "schema." + group
        if group != "core" and not names.intersection(tables):
            check.add(
                key, title + "数据", "尚未创建这组表，无需初始化，已跳过相关检查。", level="skipped"
            )
            continue
        bad = {}
        for name in sorted(names):
            if name not in tables:
                bad[name] = "未找到表"
                continue
            columns = {r[1] for r in c.execute(f'PRAGMA main.table_info("{name}")')}
            missing = EXPECTED_COLUMNS[name] - columns
            if missing:
                bad[name] = "缺少 " + "、".join(sorted(missing))
        info = "；".join(f"{n}：{why}" for n, why in bad.items())
        check.add(
            key,
            title + "结构",
            info + "。该组业务检查未执行。" if bad else "所需表和字段均存在。",
            len(bad),
            table=next((n for n in bad if n in tables), None),
        )
        if not bad:
            ready.add(group)

    try:
        failed = Counter(
            r[0] if r[0] in EXPECTED_COLUMNS else None
            for r in c.execute("PRAGMA main.foreign_key_check")
        )
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_ERROR:
            raise  # Do not turn a timeout/lock into a completed diagnostic.
        check.add("foreign_keys", "外键引用", "外键结构无法核对，请先检查表和字段是否完整。", 1)
    else:
        if not failed:
            check.add("foreign_keys", "外键引用", "未发现违反数据库外键约束的引用。")
        for table, count in failed.items():
            check.add(
                "foreign_keys." + (table or "other"),
                "外键引用失效",
                "按外键计数，同一行可能有多处失效。",
                count,
                table=table,
                advice="比对导入源和备份中的父记录及关联编号，不要直接删除孤立记录。",
            )
    return ready


def _extra(field):
    return f"CASE WHEN json_valid(legacy_extra) THEN json_extract(legacy_extra,'$.{field}') END"


def _ref(field):
    # Reject a JSON string or boolean even when SQLite affinity would match an integer ID.
    return f"""CASE WHEN json_valid(legacy_extra) THEN CASE json_type(legacy_extra,'$.{field}')
            WHEN 'integer' THEN json_extract(legacy_extra,'$.{field}') WHEN 'null' THEN NULL
            ELSE CASE WHEN json_type(legacy_extra,'$.{field}') IS NOT NULL THEN -1 END END END"""


def _bad_dates(c, table, kind, fields):
    cols = [MAP[kind][k] if k in MAP[kind] else _extra(k) for k in fields]
    key = {"project": "id", "progress": "owner_id"}.get(kind, "legacy_id")
    for row in c.execute(f"SELECT {key},{','.join(cols)} FROM main.{table}"):
        values = dict(zip(fields, row[1:]))
        try:
            for k, v in values.items():
                (valid_creation if k == "createdAt" else valid_date)(v, k)
        except BoardError:
            yield row[0]
            continue
        pairs = (
            ("startDate", "endDate"),
            ("planStart", "planEnd"),
            ("actualStart", "actualEnd"),
            ("planStart", "dueDate"),
        )
        if any(values.get(a) and values.get(b) and values[a] > values[b] for a, b in pairs):
            yield row[0]


def _business(check):
    c = check.conn
    check.add(
        "migration",
        "迁移标记",
        "数据库迁移版本应与当前服务匹配。",
        int([r[0] for r in c.execute("SELECT version_num FROM main.alembic_version")] not in (["0001_board"], ["0002_requirements"])),
        table="alembic_version",
    )
    root = c.execute("SELECT timezone FROM main.projects WHERE id=1").fetchone()
    try:
        valid = bool(root and ZoneInfo(root[0]))
    except (TypeError, ValueError, ZoneInfoNotFoundError, OSError):
        valid = False
    check.add(
        "project", "项目与时区", "应存在项目 1，且业务时区可识别。", int(not valid), table="projects"
    )
    check.where(
        "project.fields",
        "项目基础信息",
        "项目名称不能为空，版本号应为非负整数。",
        "projects",
        "trim(name)='' OR typeof(board_revision)<>'integer' OR board_revision<0",
    )
    check.where(
        "module.names", "模块名称", "模块名称不能为空。", "modules", "trim(name)=''", advice=_REVIEW
    )

    kinds = {"project": "projects", **TABLES, "progress": "progress_entries"}
    for kind, table in kinds.items():
        label = _LABEL[kind]
        fields = ("date",) if kind == "progress" else DATES[kind]
        if fields:
            detail = (
                "已填写的日期须真实有效，起止日期不能倒置。"
                if kind in ("project", "task", "stage")
                else "已填写的日期须真实有效。"
            )
            if kind == "progress":
                detail += "编号指所属记录。"
            check.matches(
                "dates." + kind,
                label + "日期",
                detail,
                table,
                _bad_dates(c, table, kind, fields),
                advice=_REVIEW,
            )
        if kind in STATES:
            choices = STATES[kind]
            check.where(
                "status." + kind,
                label + "状态",
                "允许的状态：" + "、".join(choices) + "。",
                table,
                "status NOT IN (" + ",".join("?" for _ in choices) + ")",
                args=choices,
                advice=_REVIEW,
            )
        if kind in TABLES:
            check.where(
                "identity." + kind,
                label + "编号",
                "编号应是可以精确表示的正整数。",
                table,
                "typeof(legacy_id)<>'integer' OR legacy_id NOT BETWEEN 1 AND 9007199254740991",
            )
    bad_sequences = []
    for kind, table in TABLES.items():
        if not c.execute(
            f"""SELECT 1 FROM main.sequences WHERE kind=? AND typeof(next_id)='integer'
                             AND next_id > (SELECT coalesce(max(legacy_id),0) FROM main.{table})""",
            (kind,),
        ).fetchone():
            bad_sequences.append(_LABEL[kind])
    check.add(
        "sequences",
        "下一编号",
        "未找到可用的下一编号：" + "、".join(bad_sequences) + "。"
        if bad_sequences
        else "各类序列存在且大于当前最大编号。",
        len(bad_sequences),
        table="sequences",
    )
    check.where(
        "records.revision",
        "记录版本",
        "记录的写入版本不应晚于当前项目版本。",
        "records",
        """typeof(revision)<>'integer' OR revision<0 OR revision>(
                SELECT board_revision FROM main.projects WHERE id=records.project_id)""",
    )
    check.where(
        "stage.fields",
        "阶段类型与进度",
        "阶段类型须受支持，填写进度时应在 0 至 100 之间。",
        "stages",
        "stage_key NOT IN (" + ",".join("?" for _ in STAGE_NAMES) + ") OR "
        "(progress IS NOT NULL AND (typeof(progress) NOT IN ('real','integer') OR progress NOT BETWEEN 0 AND 100))",
        args=tuple(STAGE_NAMES),
        advice=_REVIEW,
    )
    check.where(
        "agenda.type",
        "事项分类",
        "事项只能归入待汇报、沟通或决策。",
        "agenda",
        "type NOT IN ('report','communicate','decide')",
        advice=_REVIEW,
    )
    check.where(
        "stage.span",
        "阶段计划待核实",
        "部分填写了计划起止日；两个日期均留空时不提示。",
        "stages",
        "(coalesce(plan_start,'')='')<>(coalesce(plan_end,'')='')",
        level="warning",
        advice="若已确定排期，请补齐另一端的日期；尚未确定可保留。",
    )
    for kind, field in (("stage", "actual_end"), ("task", "actual_date")):
        check.where(
            "completion." + kind,
            "已完成" + _LABEL[kind] + "的实际日期",
            "实际完成日期为空时，周报归周可能不准确。这不是数据库损坏。",
            TABLES[kind],
            f"status='done' AND coalesce({field},'')=''",
            level="warning",
            advice="根据实际完成记录补录；无法核实可保留空白，不要用计划日期代替。",
        )

    check.where(
        "progress.text",
        "进展标识与内容",
        "进展标识须为 1 至 160 字，正文不能留空。",
        "progress_entries",
        "length(progress_id)>160 OR trim(progress_id)='' OR trim(body, ' '||char(9,10,13))=''",
        advice="请核对进展记录或最近的导入文件。",
    )
    check.where(
        "titles",
        "记录标题",
        "工作项和事项需要标题；旧版风险允许缺少标题。",
        "records",
        "kind IN ('task','agenda') AND trim(coalesce(title,''), ' '||char(9,10,13))=''",
        advice="请在相应列表中核对并补齐标题。",
    )
    # An FK checks detail -> parent, not the opposite direction.
    absent = " AND ".join(
        f"NOT EXISTS (SELECT 1 FROM main.{TABLES[k]} d WHERE d.project_id=records.project_id "
        "AND d.legacy_id=records.legacy_id AND d.kind=records.kind)"
        for k in REC
    )
    check.where(
        "records.detail",
        "统一记录与明细",
        "每条统一记录应能找到同项目、同类型、同编号的明细。",
        "records",
        absent,
    )

    _metadata(check, kinds)


def _metadata(check, kinds):
    invalid = []
    for kind, table in kinds.items():
        columns = ["legacy_extra", "shape"] + (["envelope"] if kind == "project" else [])
        checks = [
            f"CASE WHEN json_valid({col}) THEN json_type({col})<>'object' ELSE 1 END" for col in columns
        ]
        fields = tuple(MAP[kind])
        unknown = ",".join("?" for _ in fields)
        checks.append(f"""CASE WHEN json_valid(shape) THEN json_type(shape,'$.fields') IS NOT 'array'
            OR json_type(shape,'$.bool') IS NOT 'array' OR json_type(shape,'$.blank') IS NOT 'array'
            OR EXISTS(SELECT 1 FROM json_each(shape,'$.fields') f
                      WHERE f.type<>'text' OR f.value NOT IN ({unknown})) END""")
        if kind in REC:
            checks.append("""CASE WHEN json_valid(shape) THEN json_type(shape,'$.progress') IS NULL
                           OR json_type(shape,'$.null_source') IS NULL END""")
        number = check.conn.execute(
            f"SELECT count(*) FROM main.{table} WHERE " + " OR ".join(checks), fields
        ).fetchone()[0]
        if number:
            invalid.append((table, number))
    if not invalid:
        check.add("metadata", "看板兼容字段", "扩展对象与字段映射可解析。")
    for table, number in invalid:
        check.add(
            "metadata." + table,
            "看板兼容字段异常",
            "扩展对象或字段映射无法按约定解析。",
            number,
            table=table,
        )


def _bad_edges(c):
    rows = c.execute("""SELECT from_kind,from_id,to_kind,to_id,type,progress_id,signature
                        FROM main.record_links""")
    for ak, a, bk, b, kind, progress, sig in rows:
        if ak not in REC or bk not in REC or not ident(a) or not ident(b) or (ak, a) == (bk, b):
            yield None
            continue
        if (
            kind not in ("next", "depends", "progress", "related")
            or (kind == "progress" and not (isinstance(progress, str) and progress.strip()))
            or (kind != "progress" and progress is not None)
        ):
            yield None
            continue
        edge = {"type": kind, "from": f"{ak}:{a}", "to": f"{bk}:{b}", "progressId": progress}
        if dump(signature(edge)) != sig:
            yield None


def _relations(check):
    c = check.conn
    for kind in REC:
        # moduleId for tasks, and both moduleId and stageId for agenda, are
        # mapper extensions, not FK columns. An unrelated cross-module link is valid.
        table = TABLES[kind]
        module = "module_id" if kind == "risk" else _ref("moduleId")
        stage = _ref("stageId") if kind == "agenda" else "stage_id"
        task = "task_id" if kind == "risk" else "NULL"
        rows = c.execute(f"""
            WITH source AS (
                SELECT project_id,legacy_id,{module} AS mid,{stage} AS sid,{task} AS tid FROM main.{table}
            )
            SELECT r.legacy_id FROM source r
            LEFT JOIN main.modules m ON r.project_id=m.project_id AND m.legacy_id=r.mid
            LEFT JOIN main.tasks t ON r.project_id=t.project_id AND t.legacy_id=r.tid
            LEFT JOIN main.stages s ON r.project_id=s.project_id AND s.legacy_id=coalesce(r.sid,t.stage_id)
            WHERE (r.mid IS NOT NULL AND m.legacy_id IS NULL)
               OR (r.sid IS NOT NULL AND s.legacy_id IS NULL)
               OR (r.mid IS NOT NULL AND s.legacy_id IS NOT NULL AND s.module_id<>r.mid)
               OR (r.tid IS NOT NULL AND (t.legacy_id IS NULL OR (r.sid IS NOT NULL AND r.sid IS NOT t.stage_id)))
        """)
        detail = "所选模块与阶段须存在且归属一致。"
        if kind == "risk":
            detail += "旧版归属工作项也应与阶段一致。"
        check.matches(
            "scope." + kind,
            _LABEL[kind] + "归属",
            detail,
            table,
            (r[0] for r in rows),
            advice="核对该条目的模块和阶段，无需更改普通跨模块关联。",
        )
    check.matches(
        "links",
        "关联类型与签名",
        "检查自关联、非法类型、进展引用格式和关联唯一签名。",
        "record_links",
        _bad_edges(c),
    )
    check.where(
        "progress.self",
        "来源进展",
        "来源进展不可属于记录自身。",
        "progress_record_links",
        "kind=source_kind AND legacy_id=source_id",
    )


def _reports(check):
    c = check.conn
    check.where(
        "reports.runs",
        "周报状态与版本",
        "草稿、已核准或已导出的周报必须指向已有版本。",
        "report_runs",
        """status NOT IN ('generating','failed','draft','approved','exported')
                OR (status IN ('generating','failed') AND version<>0)
                OR (status NOT IN ('generating','failed') AND (version<1 OR NOT EXISTS (
                    SELECT 1 FROM main.report_versions v
                    WHERE v.report_id=report_runs.report_id AND v.version=report_runs.version
                    AND (report_runs.status='draft' OR v.approved_at IS NOT NULL))))""",
    )
    check.where(
        "reports.snapshots",
        "周报快照",
        "周起始日应是有效周一，快照内容与数据源应可解析。",
        "report_snapshots",
        """date(week_start,'+0 days') IS NOT week_start
                OR strftime('%w',week_start)<>'1' OR NOT json_valid(facts_json) OR NOT json_valid(source_json)""",
    )
    check.where(
        "reports.versions",
        "周报版本与成品",
        "核准后应保留成品和校验值；叙述内容应可解析。",
        "report_versions",
        """version<1 OR NOT json_valid(narrative_json)
                OR (approved_at IS NOT NULL AND (coalesce(length(artifact),0)=0 OR coalesce(artifact_sha,'')=''))""",
    )
    # Read at most a bounded amount of historical content. Never return the
    # content or a hash. A large history is explicitly unverified, not 'pass'.
    for name, table, field, digest in (
        ("事实", "report_snapshots", "facts_json", "facts_sha256"),
        ("文案", "report_versions", "narrative_json", "content_sha"),
        ("成品", "report_versions", "artifact", "artifact_sha"),
    ):
        key, title = "digest." + field, "周报" + name + "校验值"
        size = c.execute(f"SELECT total(length(CAST({field} AS BLOB))) FROM main.{table}").fetchone()[0]
        if size > 24 * 1024 * 1024:
            check.add(
                key,
                title,
                "历史内容超过本次 24 MiB 校验上限，未完成此项核验。",
                table=table,
                level="skipped",
            )
            continue
        rows = c.execute(
            f"SELECT CAST({field} AS BLOB),{digest} FROM main.{table} WHERE {field} IS NOT NULL"
        )
        bad = sum(hashlib.sha256(data).hexdigest() != expected for data, expected in rows)
        check.add(
            key,
            title,
            "比对已保存内容与 SHA-256 校验值，不读取外部文件。",
            bad,
            table=table,
            advice="请先保留历史版本并核对备份，再决定是否重新生成；不要覆盖已交付文件。",
        )


def _delivery(check, table, label):
    allowed = (
        "claimed",
        "sending",
        "retry_wait",
        "paused",
        "accepted",
        "cancelled",
        "expired",
        "exhausted",
        "unknown",
    )
    if table == "mail_outbox":
        allowed += ("pending",)
    check.where(
        "delivery." + table,
        label + "状态",
        "核对状态、日期、处理凭证、重试和受理时间。",
        table,
        "status NOT IN ("
        + ",".join("?" for _ in allowed)
        + """)
                OR date(business_date,'+0 days') IS NOT business_date
                OR attempts NOT BETWEEN 0 AND 4
                OR (status='accepted' AND coalesce(accepted_at,'')='')
                OR (status='retry_wait' AND coalesce(next_retry_at,'')='')
                OR (status IN ('sending','claimed') AND (coalesce(lease_until,'')='' OR coalesce(lease_token,'')=''))""",
        args=allowed,
        advice="请先暂停受影响的计划，核对投递记录和服务端回执，避免重复发送。",
    )
    check.where(
        "unknown." + table,
        label + "待确认批次",
        "投递结果未知不代表投递失败。",
        table,
        "status='unknown'",
        level="warning",
        advice="先核对邮件服务器回执，确认是否已受理。不要直接重发。",
    )


def _mail(check, ready):
    c = check.conn
    if "weekly_delivery" in ready:
        check.where(
            "weekly_mail.policy", "周报手动开关", "开启时必须绑定发件账号，不联系邮件服务器。",
            "report_mail_policy", "revision<1 OR (enabled=1 AND coalesce(relay_identity,'')='')",
        )
        check.where(
            "weekly_mail.unconfirmed", "未确认的周报投递",
            "待核对或结果不明的附件不能重复投递。",
            "report_mail_deliveries", "status IN ('pending','unknown')", level="warning",
            advice="请先查看周报邮件状态，核对收件箱或邮件服务器日志，不要直接重发。",
        )
        if "reports" in ready:
            check.where(
                "weekly_mail.artifact", "周报投递与附件", "投递必须绑定同一份已核准的周报附件。",
                "report_mail_deliveries",
                """NOT EXISTS(SELECT 1 FROM main.report_versions v
                     WHERE v.report_id=report_mail_deliveries.report_id AND v.version=report_mail_deliveries.version
                     AND v.approved_at IS NOT NULL AND v.artifact_sha=report_mail_deliveries.artifact_sha)""",
            )
    for group, table, label in (
        ("legacy", "notification_recipients", "原规则收件人"),
        ("plans", "mail_contacts", "计划联系人"),
    ):
        if group in ready:
            check.where(
                "contacts." + table,
                label + "权限",
                "在用和允许展示标题的标记应为 0 或 1。",
                table,
                "active NOT IN (0,1) OR allow_titles NOT IN (0,1)",
                advice="请检查收件人名单和标题授权；核实前不要启用发送。",
            )
    if "legacy" in ready:
        _delivery(check, "mail_outbox", "原规则投递")
        check.where(
            "mail.legacy",
            "原规则核准信息",
            "核对是否启用、配置格式与必要核准标记，不连接邮件服务器。",
            "notification_policies",
            """enabled NOT IN (0,1) OR NOT json_valid(settings)
                    OR (enabled=1 AND (coalesce(approval,'')='' OR coalesce(approved_at,'')=''
                    OR coalesce(transport_id,'')='' OR paused_for IS NOT NULL))""",
            advice="请核对原规则与收件人，确认无误后再重新核准。",
        )
    if "worker" in ready:
        # Historical delivery reservations survive intentional plan deletion.
        _delivery(check, "mail_plan_jobs", "计划投递")
    if "plans" not in ready:
        return

    from app.reminders.plans import _validate
    from app.reminders.rules import digest

    legacy = "legacy" in ready
    rid_sql = "SELECT rid FROM main.mail_contacts m WHERE m.active=1"
    recipients = set()
    if legacy:
        check.where(
            "mail.mode",
            "邮件模式互斥",
            "新计划和原规则不应同时启用。",
            "mail_plans",
            "enabled=1 AND EXISTS(SELECT 1 FROM main.notification_policies WHERE enabled=1 AND project_id=1)",
            advice="先暂停投递，核对并只保留一种启用方式。",
        )
        # Match the app's active contact precedence without selecting mailbox text.
        source = "FROM main.notification_recipients r WHERE r.project_id=1 AND r.active=1"
        rid_sql += f" AND NOT EXISTS(SELECT 1 {source} AND r.email=m.email COLLATE NOCASE)"
        recipients.update(
            digest(["plan-recipient", True, r[0]])[:32]
            for r in c.execute("SELECT rid " + source)
            if isinstance(r[0], str)
        )
    recipients.update(
        digest(["plan-recipient", False, r[0]])[:32] for r in c.execute(rid_sql) if isinstance(r[0], str)
    )

    for table, label in (("mail_templates", "模板"), ("mail_plans", "计划")):
        template = table == "mail_templates"
        invalid = stale = 0
        rows = c.execute(f"""SELECT revision, CASE WHEN length(CAST(spec AS BLOB))<=131072
                             THEN spec END FROM main.{table}""")
        for revision, raw in rows:
            try:
                spec = json.loads(raw)
                if not ident(revision) or not isinstance(spec, dict) or "id" in spec:
                    invalid += 1
                    continue
                _validate(spec, template=template)
                if not template and not recipients.issuperset(spec["recipient_ids"]):
                    stale += 1
            except (BoardError, ValueError, TypeError, RecursionError):
                invalid += 1
        check.add(
            "mail." + table,
            "邮件" + label + "配置",
            "按保存规则检查条件、时间和内容格式，不发邮件。",
            invalid,
            table=table,
            advice="请在邮件中心重新核对相应配置；核对前保持暂停。",
        )
        if not template:
            check.add(
                "mail.recipients",
                "计划收件人",
                "已保存的计划应引用当前可选的收件人。",
                stale,
                table=table,
                level="warning",
                advice="打开计划，重新选择有效收件人并逐人预览。",
            )
    check.where(
        "mail.approval",
        "计划启用标记",
        "启用时应无暂停原因且保留核准标记，不验证外部凭据。",
        "mail_plans",
        """enabled NOT IN (0,1) OR (enabled=1 AND
                (coalesce(approval,'')='' OR paused_for IS NOT NULL))""",
        advice="暂停并核对计划，确认预览后再启用。",
    )


def health(conn: sqlite3.Connection) -> dict:
    """Caller owns the read-only snapshot, SQL timeout, and error redaction."""
    check = _Checks(conn)
    ready = _storage(check)
    if "core" in ready:
        _business(check)
        _relations(check)
    if "reports" in ready:
        _reports(check)
    if "report_context" in ready:
        check.where("reports.context", "周报背景配置", "核对版本和文本长度，不展示内容。",
                    "report_context", """id<>1 OR typeof(revision)<>'integer' OR revision<1
                    OR length(purpose)>240 OR length(scope)>400 OR length(focus)>280""")
    _mail(check, ready)
    return {"checks": check.results}
