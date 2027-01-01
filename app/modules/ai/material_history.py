"""Local, per-environment history of material attempts, revisions and assessments."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path

from app.modules.ai import adoption
from app.modules.ai.jsonutil import canonical_json as encode
from app.modules.ai.jsonutil import sha256_hex
from app.modules.ai.prompts import material_layered
from app.platform.db import engine
from app.platform.sandbox import ensure_private

LOG = logging.getLogger(__name__)
CHANGES = {
    "meeting-8": [
        "纪要对照同一发言人的明确承诺核对期限、转交和完成状态，按相同原话拆分涉及多个地点的背景归纳。",
        "保留原有生成次数，回放旧样本并用全新模拟会议做本地配对测试。见会议纪要期限与事实核验报告。",
    ],
    "meeting-7": [
        "跨段复核优先纳入承诺、决定及未引用的更正，按事项核对撤销和改口。保留首轮证据，复核不再整批覆盖。",
        "按原话补充明确承诺、时间、相邻异议和批量进度，恢复推断理由中的临时编号。仅做本地回归及独立验证，见会议纪要跨段复核与独立验证。",
    ],
    "meeting-6": [
        "会议纪要按发言 id 提醒复核承诺、时间状态、双方立场及明确答复，跨段复核沿用同一提示，不增加请求。",
        "纪要结构约束 speaker 为零，单独表述未定日期的议题改归待确认。仅用本地模拟发言对照，详见会议纪要完整性复测。",
    ],
    "meeting-5": [
        "会议纪要按最终状态区分决议、承诺、已完成事项及待确认请求，分歧需引用双方，保留数字、范围和时间限定。",
        "纪要校验识别相对周次和未知说话人。仅以本地模拟发言对比 meeting-4，详见会议纪要提示词对比与本地验证。",
    ],
    "material_pipeline.refactor.v1": [
        "P1 将分块、提取与召回、批处理、候选处理和任务存储从流程入口拆出。保留原算法、提示词和模型参数。",
        "使用隔离测试库比较均衡、高召回和分层路径的候选与证据，检查预算、恢复、取消和历史归档。",
    ],
    "material_apply.v7": [
        "旧回执中73项新需求缺模块被拒。导入预检和写入延后归类，允许空提出人，更新保留归属。",
        "提取提示词与模型不变。用测试库副本检查旧候选重试、已入库记录及关联完整性。",
    ],
    "material_events.v1.3": [
        "v1.2 星渡周会7/7已有变更可预览，但裸需求编号被拒导致有效关系4/5。保留原操作提示词。",
        "裸编号、前缀编号统一校验原句与库内需求，排除否定引用后交由原关系校验；验证实际采纳结果。",
    ],
    "material_events.v1.2": [
        "v1.1 复测4条明确转态被标进展，虽返回目标状态但实际状态更新0/4。要求操作互斥，以本对象原文校验转态。",
        "保留否定和状态未变时的真实进展。按相同17事件和5条有向边核查预览及落库。",
    ],
    "material_events.v1.1": [
        "v1 星渡周会 17 张卡，16 张通过预览。事项办结结论被字段白名单丢弃，事项类型误填默认值。",
        "增量仅保留显式变更字段，办结写入原文结论，编号与证据不一致时保留人工确认；支持进展日期复核。",
    ],
    "material_events.v1": [
        "星渡周会 v11 已有目标 0/7、状态 0/4、进展 0/2、关系 0/5。均衡短变更材料整篇提取事件及有向边，Flash 关闭思考。",
        "按证据编号及同类标题本地核对，状态最小更新、按发生日追加进展、保留需求原描述。",
    ],
    "layered.10.5": [
        "10.4严格95/170、语义37/38、标题12/12。核对同句转写的确认人，隔离无租赁上下文的租户直译。",
        "在首次归组前按可独立验收操作拆分引文，保留原坐标及来源编号，不改动条件与结果。",
    ],
    "layered.10.4": [
        "10.3严格92/159、语义36/38、标题11/12，修复已核条件授权和大会期间拟议会议的误降级。",
        "避免发言人编号被当成业务数字，保留委托方向，分开取证可独立验收的系统操作，继续核对延期与双岗位。",
    ],
    "layered.10.3": [
        "10.2 PEL 58/88。先行与暂缓已齐但标题重复，清单归属因前问缺失和整卡待核未进主单。",
        "依据紧邻原文补条件，逐字复核清单方向，保留原待核理由；跳过已含暂缓的标题，按局部上下文附加归组指引，降级未完问句。",
    ],
    "layered.10.2": [
        "10.1主单96/172，语义37/38，标题12/12。核对76张未匹配卡，区分额外线索、配对偏差和误报。",
        "相邻事实校验暂缓及先行对象，保留多岗位清单归属并排除含混停工推断；提示区分已答片段与独立规则。",
    ],
    "layered.10.1": [
        "基于10.0重核末端逐字区间，记录逐段来源、角色原词、时间短语及标题来源；严格等级回填原词，区分制定与执行",
        "保留严格一对一指标，增加证据多对多、源跨度、标注疑点和跨材料离线检查",
    ],
    "layered.10.0": [
        "基于9.9八条失配、六张未核卡，区分未决选型、沟通任务和分期规则，保留过滤例外原句",
        "重试明确指定原句编号，连续失败后隐藏旧标题独立重读一次，记录逐次失败类别；未通过仍备查",
    ],
    "layered.9.9": [
        "依据9.8补查同一讲话人连续反馈当前速度慢但首读及补查均未记录的原句，排除否定和恢复，原因留待核实",
        "三类合列支持前两项带尾注；范围猜测仅保留为待核实，禁止扩写为新增提议",
    ],
    "layered.9.8": [
        "复核9.7决定和进展重复提取造成的差异遗漏，补查适用门槛和支持文件。纯范围排除与已造成损害分开",
        "标题核对共同责任和执行动作，提议增加功能保留语气，继承会议关系和枚举修正",
    ],
    "layered.9.7": [
        "基于9.6复核条件交集与会议时点，同步校验标题和理由。原句有否定、另选或前后时间提示时不强制改写",
        "归组回看连续枚举，明确第三项与总数且范围一致时合列证据，单独保留追加提议。区分重复口述、插话和独立责任",
    ],
    "layered.9.6": [
        "复核9.5新增卡，忽略非编号占位符，保留真正覆盖关系校验。首次归组按独立验收区分选项列表与多种能力",
        "区分有截止条件的清单交付、一次性改版顺序与周期规则，排除否定和假设，复核提示压缩纯操作说明",
    ],
    "layered.9.5": [
        "以9.4为基线。拦截伪装成说明的覆盖判断，复述须指向保留主项，保护有证据的增删、分类变更及交付期限",
        "复核提示区分旧方案、插话和独立业务增量，摘要分别检查拥有责任、执行动作和拟议语气",
    ],
    "layered.9.4": [
        "继承9.3.1与9.3.2的短确认关联和责任方向复核。首次归组连读被断开的动作、宾语和接收方，复核本地与上级标准差异",
        "复核时提供全文章节，末轮逐卡判断；有日期的旁支须两轮各自引用原句，保留风险、明确角色及独立规则",
    ],
    "layered.9.3.2": [
        "继承9.3.1。结果输出前检查候选人和选择人、分发任务者和收件人，去除单凭收件信息推定的执行角色",
    ],
    "layered.9.3.1": [
        "继承9.3。同标题删除更正紧接无新增内容的短确认时，单独关联原卡，保留更正及确认各自原始证据",
    ],
    "layered.9.3": [
        "按本条原文校验线下联系主体，不能从同段拷贝责任人；保留沟通职责与自联路径",
        "同一范围内同标题短确认保留在主卡证据，检查明确版本、权限、范围和否定边界",
        "按原文顺序逐小组检查剩余的说明、断句和重复追问，保留证据明确的规则及主要风险",
    ],
    "layered.9.2": [
        "区分制度内经常性沟通和一次性改稿；共同执行须连读紧邻的共同承担条件，不凭代词补角色",
        "对单一二选一已答追问按原文距离、互斥选项和确认用语转备查并关联，保留复合疑问",
        "保护提议方与批准方方向，过滤纯缩写释义和无明确业务对象的应答；保留残缺角色的原始证据",
    ],
    "layered.9.1": [
        "将明确的工具能力与听写不清的使用者分开；具体会议提议按待确认事项保留，校准不推定审批",
        "区分可选分支、语言版本、取数、增删权限、阶段交付与纯演示；独立标记重复表达的速度担忧",
        "按证据拆分互斥确认路径，保护仅限查看与职责术语差异，限制重复和无对象的旁支",
    ],
    "layered.9.0": [
        "识别数量边界、检查次序、分页面板和可选确认等独立规则，防止解释性标签覆盖明确约束",
        "将紧邻的假设和请求共同取证，阻止把无现实损失的拟议能力写成风险",
        "区分受事、执行与最终批准，核对缩写和原文动作，重复的速度担忧不猜测原因",
    ],
    "layered.8.4.1": [
        "继承 8.4。合并时按原始区间重定位角色引文序号，重新核对原词，无法定位则保留两卡",
    ],
    "layered.8.4": [
        "原句明确不用再检查时保留豁免语气，避免改写为禁止或误隔离",
        "保护原句支持的可配参数、初稿、修改权限及交付物，谨慎补充数据人群",
        "备查标题同步复核错误审批主体和未证实的上线状态",
    ],
    "layered.8.3": [
        "禁止从相邻条复制人员范围，区分候选人与选择人，现有能力不推定为上线",
        "主清单与备查均校验资格条件，保留改写前标题及失败原因",
        "修正末轮旁支和断句绕过规则保护的问题，补查约定会议、工具输入及执行职责",
    ],
    "layered.8.2": [
        "纠正将特定岗位写成审批方的方向错误，避免转写说话人编号被写成负责人",
        "区分假设性需求和现实风险，保留跨分支条件及明确的数据操作与反馈",
        "结合相邻卡和章节过滤术语、串讲与无独立交付的例子，保留备查依据",
    ],
    "layered.8.1": [
        "对组织和名册的适用边界分组校验，要求模型逐组给出拆分决策",
        "角色原词进入固定输出结构，限制以残缺称呼分配工作",
        "对照原文检查人群、岗位、步骤和时间限定并单独修订摘要",
        "按独立验收条件精选，补查批准请求，缩小复核批次",
    ],
    "layered.8.0": [
        "首次归组后核查独立条件，拆分必须完整保留原事实且互斥",
        "校验角色原词和职位限定，区分审批人与适用对象",
        "摘要补全流程、数据范围与例外，保留明确的拟议能力",
        "按分层系列控制 Flash 非思考模式",
    ],
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
    text_hash TEXT PRIMARY KEY, source_text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions(
    revision TEXT PRIMARY KEY, version TEXT NOT NULL, code_hash TEXT,
    prompts_json TEXT, changes_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
    run_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, started TEXT NOT NULL, finished TEXT,
    origin TEXT NOT NULL, document TEXT, text_hash TEXT NOT NULL, chars INTEGER,
    revision TEXT NOT NULL REFERENCES revisions, status TEXT NOT NULL, settings_json TEXT NOT NULL,
    model TEXT, calls INTEGER, input_tokens INTEGER, output_tokens INTEGER, cost_yuan REAL,
    elapsed_ms REAL, primary_count INTEGER, reference_count INTEGER, isolated_count INTEGER,
    incomplete INTEGER, result_json TEXT, failure TEXT
);
CREATE INDEX IF NOT EXISTS run_time ON runs(started,run_id);
CREATE INDEX IF NOT EXISTS run_document ON runs(text_hash,started);
CREATE INDEX IF NOT EXISTS run_job ON runs(job_id);
CREATE TABLE IF NOT EXISTS observations(
    run_id TEXT NOT NULL REFERENCES runs, recorded TEXT NOT NULL, kind TEXT NOT NULL,
    digest TEXT NOT NULL, detail_json TEXT NOT NULL, PRIMARY KEY(run_id,kind,digest)
);
CREATE VIEW IF NOT EXISTS timeline AS
 SELECT runs.*,version,changes_json FROM runs JOIN revisions USING(revision);
CREATE VIEW IF NOT EXISTS measurements AS
 SELECT t.run_id,started,version,document,status,text_hash,primary_count,reference_count,
 isolated_count,model,calls,input_tokens,output_tokens,cost_yuan,elapsed_ms,incomplete,
 json_extract(score.detail_json,'$.gold') gold,
 json_extract(score.detail_json,'$.overall.tp') tp,
 json_extract(score.detail_json,'$.overall.precision') precision,
 json_extract(score.detail_json,'$.overall.recall') recall,
 json_extract(score.detail_json,'$.overall.f1') f1,
 json_extract(audit.detail_json,'$.score.covered') covered,
 json_extract(audit.detail_json,'$.score.cases') cases,changes_json
 FROM timeline t LEFT JOIN observations score ON score.run_id=t.run_id AND score.kind='strict'
 LEFT JOIN observations audit ON audit.rowid=(SELECT rowid FROM observations
 WHERE run_id=t.run_id AND kind='semantic' AND json_extract(detail_json,'$.audit.gold_sha256')=
 json_extract(score.detail_json,'$.gold') ORDER BY recorded DESC LIMIT 1);
CREATE VIEW IF NOT EXISTS cards AS
 SELECT run_id, coalesce(json_extract(c.value,'$.layer'),'primary') layer,
 json_extract(c.value,'$.candidate_id') candidate_id, json_extract(c.value,'$.kind') kind,
 json_extract(c.value,'$.title') title, json_extract(c.value,'$.demotion') demotion, c.value detail
 FROM runs, json_each(result_json,'$.candidates') c
 UNION ALL SELECT run_id,'isolated',json_extract(c.value,'$.candidate_id'),
 json_extract(c.value,'$.kind'),json_extract(c.value,'$.title'),json_extract(c.value,'$.demotion'),
 c.value FROM runs, json_each(result_json,'$.rejected_candidates') c;
"""


def now():
    return datetime.now(UTC).isoformat()


def history_path(db_path):
    path = Path(db_path).resolve()
    return path.with_name(path.name + ".material-history.sqlite3")


@contextmanager
def open_history(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("历史库不能是符号链接")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    ensure_private(path, is_dir=False)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA + adoption.SCHEMA)
        with db:
            yield db


def revision(db, version, changes, prompts=None, code_hash=None):
    bundle = encode(prompts) if prompts is not None else None
    key = sha256_hex(encode([version, changes, bundle, code_hash]))
    db.execute(
        "INSERT OR IGNORE INTO revisions VALUES (?,?,?,?,?)",
        (key, version, code_hash, bundle, encode(changes)),
    )
    return key


def current_revision(db, version):
    root = Path(__file__).parent
    paths = sorted((root / "prompts").glob("material_*.py"))
    prompts = {
        p.stem: p.read_text(encoding="utf8")
        for p in paths
        if (p.stem == "material_layered") == version.startswith("layered.")
    }
    sources = [
        *(p for p in sorted(root.glob("material_*.py")) if p.stem != "material_history"),
        root / "providers.py",
        *sorted((root / "pipeline").glob("material*.py")),
        root / "pipeline/layered.py",
        root / "adjudicator.py",
    ]
    fingerprint = sha256_hex(encode([sha256_hex(p.read_text(encoding="utf8")) for p in sources]))
    changes = [*CHANGES.get(version, []), *CHANGES["material_apply.v7"], *CHANGES["material_pipeline.refactor.v1"]]
    return revision(db, version, changes, prompts, fingerprint)


def observe(db, run_id, kind, detail):
    payload = encode(detail)
    db.execute(
        "INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?)",
        (run_id, now(), kind, sha256_hex(payload), payload),
    )


def finish(db, run_id, result, usage, *, failure=None, finished=None):
    counts = {"primary": 0, "reference": 0, "isolated": len(result.get("rejected_candidates") or [])}
    for c in result.get("candidates") or []:
        counts[c.get("layer", "primary")] += 1
    incomplete = bool(
        failure
        or result.get("status") != "succeeded"
        or (result.get("analysis") or {}).get("incomplete")
        or result.get("failed_chunks")
        or result.get("errors")
    )
    # Keep recoverable evidence, not a second copy of the submitted text or exception messages.
    snapshot = {
        k: v
        for k, v in result.items()
        if k not in ("text", "errors", "failed_chunks", "code_root", "budget_details")
    }
    db.execute(
        """UPDATE runs SET finished=?,status=?,model=?,calls=?,input_tokens=?,output_tokens=?,
        cost_yuan=?,elapsed_ms=?,primary_count=?,reference_count=?,isolated_count=?,incomplete=?,
        result_json=?,failure=? WHERE run_id=? AND finished IS NULL""",
        (
            finished or now(),
            result.get("status", "failed"),
            usage.get("model", result.get("model")),
            usage.get("llm_calls"),
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            usage.get("cost_yuan"),
            result.get("elapsed_ms", result.get("latency_ms")),
            *counts.values(),
            int(incomplete),
            encode(snapshot),
            failure,
            run_id,
        ),
    )
    if usage:
        observe(db, run_id, "usage", usage)


def ledger(path, job):
    with engine.connection(path, readonly=True) as db:
        return {
            row[0]: tuple(row[1:])
            for row in db.execute(
                """SELECT id,model,status,prompt_tokens,completion_tokens,
            coalesce(actual_cost_yuan,estimated_cost_yuan),purpose,attempts FROM ai_usage_ledger
            WHERE job_id=? AND status IN ('settled','reserved','unsettled')""",
                (job,),
            )
        }


def summarize(rows):
    calls = list(rows)
    settled = [r for r in calls if r[1] == "settled"]
    return dict(
        model=",".join(sorted({r[0] for r in calls})) or None,
        llm_calls=len(settled),
        prompt_tokens=sum(r[2] for r in settled),
        completion_tokens=sum(r[3] for r in settled),
        cost_yuan=round(sum(r[4] for r in settled), 6),
        pending=len(calls) - len(settled),
        ledger=calls,
    )


def record_request(db_path, job_id, event, payload):
    """Preserve queued input even if cancelled before a worker starts."""
    try:
        settings = {
            k: payload[k]
            for k in (
                "module_id",
                "kinds",
                "max_tokens",
                "max_cost_yuan",
                "extra_tokens",
                "extra_budget_yuan",
                "max_cost_yuan_delta",
                "chunk_chars",
                "pipeline_version",
                "extraction_mode",
                "document_type",
                "force_extract",
                "allow_external",
                "do_infer_risk",
                "source_type",
            )
            if k in payload
        }
        with open_history(history_path(db_path)) as db:
            if event == "queued":
                text = payload["text"]
                digest = sha256_hex(text)
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (digest, text))
                db.execute(
                    "INSERT OR IGNORE INTO material_requests VALUES(?,?,?,?,?)",
                    (job_id, now(), payload.get("filename"), digest, encode(settings)),
                )
            db.execute(
                "INSERT INTO material_events VALUES(?,?,?,?)", (job_id, now(), event, encode(settings))
            )
    except Exception as exc:
        LOG.warning("材料请求留档失败 %s", type(exc).__name__)


def record_review(db_path, job_id, event, detail):
    """Bind an explicit review or submission to the most recent completed attempt."""
    try:
        path = history_path(db_path)
        if not path.is_file():
            return False
        with open_history(path) as db:
            row = db.execute(
                """SELECT run_id FROM runs WHERE job_id=? AND finished IS NOT NULL
                AND status IN ('succeeded','paused_budget') ORDER BY started DESC LIMIT 1""",
                (job_id,),
            ).fetchone()
            if not row:
                return False
            observe(db, row[0], event, dict(detail, at=now()))
            return True
    except Exception as exc:
        LOG.warning("材料审阅留档失败 %s", type(exc).__name__)
        return False


def record_analysis(func):
    """A resume is a new attempt. Never replay a paid operation on archive failure."""

    @wraps(func)
    def recorded(ctx, **kwargs):
        started_clock = time.monotonic()
        source = kwargs.pop("archive_source", {})
        run = uuid.uuid4().hex
        job = kwargs["job_id"] = kwargs.get("job_id") or "adhoc-" + run[:12]
        path = history_path(ctx.db_path)
        version = (
            material_layered.VERSION
            if kwargs.get("pipeline_version") == "layered"
            else kwargs.get("prompt_version") or "v11"
        )
        text = kwargs["text"]
        from app.modules.ai.prompts import material_events
        from app.modules.ai.material_v5 import triage_document
        if material_events.enabled(**kwargs) and triage_document(
            text, kwargs.get("document_type"), force_extract=bool(kwargs.get("force_extract"))
        )["extract_enabled"]:
            version = material_events.VERSION
        settings = {
            k: v
            for k, v in kwargs.items()
            if k not in ("text", "gateway", "on_progress", "cancel_event", "job_id")
            and (
                k.startswith("do_")
                or k
                in (
                    "allow_external",
                    "atomic_max_parents",
                    "kinds",
                    "module_id",
                    "chunk_chars",
                    "max_tokens",
                    "extraction_mode",
                    "pipeline_version",
                    "full_review",
                    "document_type",
                    "timeout_s",
                    "force_extract",
                    "prompt_version",
                    "relevance_policy",
                    "atomic_split_policy",
                )
            )
        }
        settings.update(
            {
                k: source[k]
                for k in ("channel", "filename", "source_type", "max_cost_yuan")
                if k in source
            }
        )
        try:
            before = ledger(ctx.db_path, job)
        except Exception as exc:
            LOG.warning("材料初始用量读取失败 %s %s", run, type(exc).__name__)
            before = None
        try:
            with open_history(path) as db:
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (sha256_hex(text), text))
                rev = current_revision(db, version)
                db.execute(
                    """INSERT INTO runs(run_id,job_id,started,origin,text_hash,chars,revision,
                    status,settings_json,document) VALUES(?,?,?,'pipeline',?,?,?,'running',?,?)""",
                    (
                        run,
                        job,
                        now(),
                        sha256_hex(text),
                        len(text),
                        rev,
                        encode(settings),
                        settings.get("filename"),
                    ),
                )
        except Exception as exc:
            LOG.warning("材料历史初始化失败 %s %s", run, type(exc).__name__)
            return func(ctx, **kwargs)
        result = {}
        failure = None
        try:
            result = func(ctx, **kwargs)
            return result
        except BaseException as exc:
            failure = type(exc).__name__
            result = {"status": "cancelled" if failure == "JobCancelled" else "failed"}
            raise
        finally:
            try:
                result = dict(result)
                result.setdefault("elapsed_ms", round(1000 * (time.monotonic() - started_clock)))
                try:
                    after = ledger(ctx.db_path, job) if before is not None else {}
                    usage = (
                        summarize(v for k, v in after.items() if k not in before)
                        if before is not None
                        else {}
                    )
                except Exception as exc:
                    LOG.warning("材料用量读取失败 %s %s", run, type(exc).__name__)
                    usage = {}
                with open_history(path) as db:
                    finish(db, run, result, usage, failure=failure)
                    if result.get("failed_chunks") or result.get("errors"):
                        observe(
                            db,
                            run,
                            "issues",
                            [
                                {k: r[k] for k in ("stage", "index", "reason", "id") if k in r}
                                for r in [
                                    *(result.get("failed_chunks") or []),
                                    *(result.get("errors") or []),
                                ]
                                if isinstance(r, dict)
                            ],
                        )
            except Exception as exc:
                LOG.warning("材料历史归档失败 %s %s", run, type(exc).__name__)

    return recorded


def record_applied(db_path, job_id):
    """Read only committed edits. A replay of the same application adds no event."""
    path = history_path(db_path)
    if not path.is_file():
        return
    try:
        with engine.connection(db_path, readonly=True) as conn:
            edits = conn.execute(
                """SELECT candidate_id,target_kind,target_id,operation,created_at,
                candidate_snapshot FROM ai_material_applications WHERE job_id=?""",
                (job_id,),
            ).fetchall()
        with open_history(path) as db:
            attempts = db.execute(
                """SELECT run_id,finished,result_json FROM runs
                   WHERE job_id=? AND finished IS NOT NULL ORDER BY started DESC""",
                (job_id,),
            ).fetchall()
            cards = {}
            for run, finished, result in attempts:
                raw = json.loads(result or "{}")
                for c in (raw.get("candidates") or []) + (raw.get("rejected_candidates") or []):
                    cards.setdefault(c.get("candidate_id"), []).append((run, finished, c))
            for cid, kind, target, operation, created, snapshot in edits:
                attempt = next(
                    (
                        a
                        for a in cards.get(cid, [])
                        if datetime.fromisoformat(a[1]) <= datetime.fromisoformat(created)
                    ),
                    None,
                )
                if not attempt:
                    continue
                data = json.loads(snapshot)
                event = adoption.adoption_event(attempt[2], data, kind, target, operation, created)
                observe(db, attempt[0], "adoption", event)
                observe(
                    db,
                    attempt[0],
                    "applied",
                    dict(
                        candidate_id=cid,
                        kind=kind,
                        target=target,
                        operation=operation,
                        created=created,
                        applied_data=data.get("applied_data"),
                    ),
                )
    except Exception as exc:
        LOG.warning("材料采纳记录归档失败 %s", type(exc).__name__)
