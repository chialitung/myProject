"""Live, value-free SQLite catalog. Caller owns the single read-only snapshot.

The dictionary describes business intent, never which tables actually exist.
Optional report, policy, plan and worker schemas are installed independently.
No DDL, default expressions, data samples, DB paths or generated SQL are returned.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict

_TABLES = {
    "requirements": ("需求池","产品需求","按模块管理的需求及最新描述。"),
    "requirement_progress": ("需求池","需求进展","初版及后续业务规则变更。"),
    "requirement_links": ("需求池","需求关系","需求间的五种有向关系。"),
    "projects": ("项目结构", "项目", "保存项目基础资料、业务时区和看板最新版本。"),
    "modules": ("项目结构", "模块", "组织项目的功能范围和甘特图行次。"),
    "stages": ("项目结构", "阶段", "记录模块各阶段的计划、实际日期和进度，驱动甘特图与到期提醒。"),
    "tasks": ("记录与关联", "工作项", "跟踪执行人、计划与完成结果；标题取自记录索引。"),
    "risks": ("记录与关联", "风险项", "跟踪风险描述、化解措施、责任人和解决状态。"),
    "agenda": ("记录与关联", "事项", "管理待汇报、沟通和决策事项，以及完成后补录的工作。"),
    "records": ("记录与关联", "记录索引", "统一三类记录的身份、标题和变更版本；不应与明细表相加统计。"),
    "progress_entries": ("记录与关联", "进展", "按日期追加工作项、风险项和事项的进展。"),
    "record_links": (
        "记录与关联",
        "记录关联",
        "连接工作项、风险和事项，支持前置依赖、下一步、其他及进展来源。",
    ),
    "progress_record_links": (
        "记录与关联",
        "进展来源",
        "记录某条记录由哪一条进展派生；不是完整的关联清单。",
    ),
    "agenda_tasks": ("记录与关联", "事项与工作项", "还原事项的工作项清单和原始顺序，兼容旧格式。"),
    "agenda_risks": ("记录与关联", "事项与风险", "还原事项的风险清单和原始顺序，兼容旧格式。"),
    "mail_plans": ("邮件计划", "发送计划", "保存独立的发送条件、时间、内容、收件人及核准状态。"),
    "mail_templates": (
        "邮件计划",
        "邮件模板",
        "保存自建模板和已修改的预设；新建计划时复制内容，不联动修改。",
    ),
    "mail_contacts": ("邮件计划", "计划联系人", "保存计划新增的收件人；原规则联系人仍由原表管理。"),
    "mail_plan_worker": ("邮件计划", "投递心跳", "记录后台投递任务最近一次扫描，不代表邮件已经寄出。"),
    "mail_plan_jobs": (
        "邮件计划",
        "计划投递记录",
        "按计划、邮箱与北京时间日期防重，保留投递结果与重试状态。",
    ),
    "notification_policies": (
        "原邮件规则",
        "提醒策略",
        "保存原摘要提醒规则和核准状态，与启用中的发送计划互斥。",
    ),
    "notification_recipients": (
        "原邮件规则",
        "订阅收件人",
        "维护原规则的收件人、订阅范围和标题权限，供发送计划复用。",
    ),
    "notification_cycles": (
        "原邮件规则",
        "提醒周期",
        "追踪每个提醒信号的发生轮次，避免重开记录沿用旧轮次。",
    ),
    "mail_outbox": ("原邮件规则", "摘要投递批次", "按收件人和业务日防止重复发送原规则摘要。"),
    "notification_events": (
        "原邮件规则",
        "提醒事件",
        "登记各提醒窗口已被哪一批邮件占用，避免同一提醒重复发送。",
    ),
    "mail_attempts": ("原邮件规则", "投递轨迹", "追加记录原摘要批次的领取、结果及人工核对过程。"),
    "report_snapshots": ("周报", "周报快照", "冻结指定周的单一数据源和统计事实，供生成和复核。"),
    "report_runs": ("周报", "周报任务", "跟踪每份周报的生成方式、所选内容、当前版本及审批状态。"),
    "stakeholders": ("看板", "项目联系人", "首位联系人为每周汇报人。"),
    "report_context": ("周报", "周报背景", "本机维护的汇报目的、交付范围和关注重点；不作为进展证据。"),
    "report_mail_defaults": ("周报", "周报默认名单", "保存手动投递使用的默认收件人和抄送人。"),
    "report_mail_policy": ("周报", "周报手动投递", "仅授权用户点击发送周报，不适用于邮件计划。"),
    "report_mail_deliveries": ("周报", "周报投递回执", "按定稿附件记录提交结果，防止重复投递，不保存邮箱或正文。"),
    "report_versions": ("周报", "周报版本", "保留每次编辑的文稿和批准后的离线 HTML 成品。"),
    "report_receipts": ("周报", "生成请求回执", "让重复生成请求返回原任务，避免重复调用模型。"),
    "audit_events": ("系统与审计", "看板变更", "按看板版本记录各次修改或导入，支持追溯。"),
    "import_runs": ("系统与审计", "导入记录", "记录实际写入看板的导入来源摘要、转换器和条数。"),
    "idempotency_keys": (
        "系统与审计",
        "写入请求回执",
        "重放相同看板写入时返回原版本和 ID 映射，防止重复提交。",
    ),
    "sequences": ("系统与审计", "编号序列", "分别维护五类对象的下一可用编号，删除后不回收旧号。"),
    "alembic_version": (
        "系统与审计",
        "迁移版本",
        "标记已应用的数据库迁移，与看板业务版本、SQLite 结构版本不同。",
    ),
}

_PID = ("所属项目", "当前仅支持项目 1；跨项目引用无效")
_LEGACY = ("业务编号", "同一项目、同一对象类型内唯一的正整数，导入保留原编号")
_POS = ("存储顺序", "从 0 起保留原数组的相对位置，不等同于业务排序号")
_SHAPE = ("字段还原信息", "JSON 对象；区分原字段缺失、空串、布尔值等，供无损导出")
_EXTRA = ("扩展字段", "JSON 对象；往返保留未拆列的原始字段")
_COMMON = {
    "project_id": _PID,
    "legacy_id": _LEGACY,
    "position": _POS,
    "shape": _SHAPE,
    "legacy_extra": _EXTRA,
}
_MODULE = ("所属模块", "关联同项目模块；同时选定阶段时须与阶段归属一致")
_STAGE = ("所属阶段", "关联同项目阶段；新建工作项时必选")
_ORDER = ("业务排序号", "整数；调整顺序时重排，区别于导入位置")
_KIND = ("记录类型", "task 工作项 · risk 风险 · agenda 事项")
_CREATION = ("创建时间", "项目日期或 ISO 日期时间；新建默认取项目当日，不反推历史日期")
_RID = ("收件人编号", "内部随机标识；不是邮箱，也不是计划选择器的派生 ID")
_ADDRESS = ("收件邮箱", "单一纯邮箱，最长 254 字符，忽略大小写去重；不展示地址")
_TITLE_FLAG = ("标题权限", "1 可包含标题，0 仅提供编号等基础信息")
_ACTIVE = ("名单状态", "1 在用，0 已停用但保留历史引用；不代表已核准投递")
_BATCH = ("批次编号", "按投递批次生成，重试沿用；人工核对须同时匹配邮件标识")
_JOB_STATE = (
    "投递状态",
    (
        "领取 claimed、提交 sending、受理 accepted、待重试 retry_wait、暂停 paused、"
        "到期 expired、耗尽 exhausted、取消 cancelled；unknown 须人工核对，禁止自动重发"
    ),
)
_JOB = {
    "batch_id": _BATCH,
    "rid": _RID,
    "business_date": ("投递业务日", "YYYY-MM-DD；新投递按北京时间分日，保留旧批次原日期"),
    "message_id": ("邮件标识", "邮件头 Message-ID；重试沿用，供核对服务器日志"),
    "status": _JOB_STATE,
    "attempts": ("尝试次数", "每次领取加 1；同轮最多 4 次，重试间隔为 5、15、60 分钟"),
    "next_retry_at": ("下次重试时间", "UTC；仅暂时失败且仍可重试时安排"),
    "lease_until": ("占用截止时间", "UTC；领取后保留 3 分钟，提交时续至 5 分钟；提交超时转为未知"),
    "lease_token": ("本次领取凭证", "随机生成；只有持有本轮凭证才能写回结果，结束时清空"),
    "accepted_at": ("服务器受理时间", "UTC；仅受理或人工确认受理时记录，不等于收件人已阅读"),
    "reason": ("状态原因", "记录失败、取消或核对原因代码，不存邮件正文"),
    "updated_at": ("最近更新时间", "UTC；用于按投递状态变更时间倒序查看"),
}
_SPEC = ("条件与内容", "JSON：名称、条件、星期 1–7、北京时间 HH:MM、主题 ≤180 字、正文 ≤8000 字")
_ENABLED = ("启用标记", "0 停用，1 标记为启用；实际投递还需有效核准及后台任务")
_SCAN = ("最近扫描时间", "UTC；表示最近检查过计划或规则，不证明持续运行")
_SIGNALS = {
    "project_id": _PID,
    "kind": ("对象类型", "task 工作项 · stage 阶段 · risk 风险 · agenda 事项"),
    "entity": ("对象编号", "以文本保存业务 ID，与对象类型一起定位；历史对象可已删除"),
    "rule": ("提醒规则", "due 到期 · start 应开工 · missing 待补信息 · weekly 每周事项"),
    "cycle": ("提醒轮次", "同一信号重启或内容变化时递增，不因修改标题而重置"),
}
_REPORT = ("周报编号", "同一生成任务及其所有编辑版本共用一个随机标识")
_SNAPSHOT = ("快照编号", "每次捕获独立生成，引用时锁定同一份事实")
_FIELDS = {
    "requirements": {
        "id": ("需求编号","项目内唯一，转移保留"),
        "project_id": _PID,
        "module_id": ("所属模块","可属于归档模块，删除模块时须转移"),
        "title": ("需求标题","功能名称，不能为空"),
        "requester": ("提出人","保留提出时的姓名"),
        "proposed_at": ("提出时间","实际提出日期和时间"),
        "description": ("最新描述","与进展独立保存"),
        "status": ("当前状态","待评估、暂缓、已进版或已废弃"),
        "target_version": ("目标版本","已进版必填"),
        "reason": ("废弃原因","已废弃必填"),
    },
    "requirement_progress": {
        "owner": ("所属需求","引用需求编号"),
        "id": ("进展编号","initial 表示初版"),
        "date": ("记录日期","YYYY-MM-DD"),
        "body": ("内容","手动记录业务规则"),
    },
    "requirement_links": {
        "source": ("来源需求","关系起点"),
        "target": ("目标需求","不能与起点相同"),
        "type": ("关系类型","分解、依赖、演进、替代或重复"),
    },
    "projects": {
        "id": ("项目编号", "单项目模式，固定为 1"),
        "name": ("项目名称", "必填文本，去空白后不能为空"),
        "description": ("项目简介", "可选说明文字，原样保存"),
        "status": ("项目状态", "自由文本，不套用工作项的三种状态"),
        "start_date": ("项目开始日", "YYYY-MM-DD；不晚于已填的结束日"),
        "end_date": ("项目结束日", "YYYY-MM-DD；不早于已填的开始日"),
        "timezone": ("项目时区", "可识别的 IANA 时区，用于业务日与周报归周；不同于邮件发送时区"),
        "board_revision": ("看板版本", "从 0 起，成功变更后递增；并发保存校验旧版本"),
        "shape": _SHAPE,
        "legacy_extra": _EXTRA,
        "envelope": ("顶层兼容信息", "JSON 对象；保留格式版本、迁移标记和其他非实体字段"),
    },
    "modules": {
        **_COMMON,
        "order_no": _ORDER,
        "name": ("模块名称", "必填文本，不能只有空白"),
        "note": ("模块备注", "可选说明，不参与编号或排序"),
        "code": ("模块编码", "可选文本，不替代业务编号"),
        "source": ("模块来源", "保留来源说明，不用作外键"),
        "func_count": ("功能点数", "整数；来源记录提供，不按阶段数推算"),
    },
    "stages": {
        **_COMMON,
        "module_id": _MODULE,
        "stage_key": (
            "阶段类型",
            "product 产品设计 · ui UI设计 · fs FS编写 · dev 开发 · st 测试 · uat 验收 · deploy 上线",
        ),
        "name": ("阶段名称", "可选展示名，类型由 stage_key 决定"),
        "seq": ("阶段顺序", "整数；用于模块内阶段排序"),
        "plan_start": ("计划开始日", "YYYY-MM-DD；新增须成对填写，不能晚于计划结束日"),
        "plan_end": ("计划结束日", "YYYY-MM-DD；用作阶段到期日，编辑时可同时清空两端"),
        "actual_start": ("实际开始日", "YYYY-MM-DD；不能晚于已填的实际结束日"),
        "actual_end": ("实际结束日", "YYYY-MM-DD；已完成但缺日期时提示复核，不按计划日补填"),
        "status": (
            "阶段状态",
            "not_started 未开始 · in_progress 进行中 · done 已完成 · blocked 受阻 · na 不适用",
        ),
        "progress": ("完成百分比", "数值范围 0–100，允许小数；不是工作项进展列表"),
        "is_estimated": ("估算排期", "1 估算，0 非估算；手动修改已有排期时重置为 0"),
        "next_action": ("下一步动作", "可选文字；不自动新建关联工作项"),
        "note": ("阶段备注", "可选说明，与下一步动作分开保存"),
    },
    "records": {
        "project_id": _PID,
        "legacy_id": _LEGACY,
        "kind": _KIND,
        "title": ("记录标题", "工作项、事项及新建风险必填；历史风险可缺标题"),
        "revision": ("最后写入版本", "对应记录最近一次写入的看板版本，不高于当前版本"),
        "modified_at": ("最后写入时间", "UTC；内容写入时更新，不作为创建时间"),
    },
    "tasks": {
        **_COMMON,
        "kind": ("明细类型", "固定为 task，与统一索引中的工作项匹配"),
        "stage_id": _STAGE,
        "detail": ("工作说明", "新建必填；保留历史说明及已转换的工作分解信息"),
        "owner": ("经办人", "新建通常必填；进展派生或待补信息的工作项可暂缺"),
        "plan_start": ("计划开始日", "YYYY-MM-DD；不晚于计划完成日，待开始时用于开工提醒"),
        "due_date": ("计划完成日", "YYYY-MM-DD；用于到期提醒，进展派生或待补记录可暂缺"),
        "actual_date": ("实际完成日", "YYYY-MM-DD；转为完成时必填，决定完成工作归周"),
        "result": ("完成结果", "转为已完成时必须填写非空内容"),
        "status": ("工作状态", "todo 待开始 · doing 进行中 · done 已完成；依赖未完成时需确认"),
        "order_no": _ORDER,
        "need_info": ("待补信息", "1 提示补充，0 或未设置表示未标记；经办人和截止日齐全后清除"),
        "legacy_extra": (
            "工作项扩展字段",
            "JSON 对象；保留 moduleId、createdAt 等，模块应与所属阶段一致",
        ),
    },
    "risks": {
        **_COMMON,
        "kind": ("明细类型", "固定为 risk，与统一索引中的风险匹配"),
        "module_id": _MODULE,
        "stage_id": ("所属阶段", "应与所选模块和归属工作项的阶段一致"),
        "task_id": ("归属工作项", "旧版所属关系，不等同于 record_links 中可跨模块的普通关联"),
        "description": ("风险描述", "新建风险必填，旧记录可保留缺项"),
        "action": ("应对措施", "可选处置方案，不替代风险状态"),
        "owner": ("责任人", "可选文本，不会自动加入收件人"),
        "due": ("应对截止日", "YYYY-MM-DD；仅待解决风险参与到期提醒"),
        "status": ("风险状态", "open 待解决 · resolved 已解决 · ignored 可忽略"),
        "note": ("风险备注", "可选背景说明，和应对措施分开保存"),
        "created_at": _CREATION,
        "resolved_at": ("解决日期", "YYYY-MM-DD；与风险应对截止日分开记录"),
    },
    "agenda": {
        **_COMMON,
        "kind": ("明细类型", "固定为 agenda，与统一索引中的事项匹配"),
        "type": ("事项子类", "report 待汇报 · communicate 沟通 · decide 决策"),
        "detail": ("事项详情", "可选文字，与结论分开保存"),
        "status": ("事项状态", "open 待处理 · done 已完成"),
        "owner": ("经办或联系人", "可选文本，不视为邮件授权"),
        "created_at": _CREATION,
        "done_date": ("完成日期", "YYYY-MM-DD；转为已完成时须填写"),
        "conclusion": ("处理结论", "转为已完成时同时填写结论和完成日期"),
        "completion_task_id": (
            "补录工作项",
            "新连入时工作须完成、经办人和结果齐全、实际与计划完成日相同",
        ),
        "completion_task_pending": ("待补工作标记", "1 待补，0 无待补；补录或重新打开事项后清除"),
        "legacy_extra": (
            "事项扩展字段",
            "JSON 对象；保留 moduleId、stageId 和 dueDate 等，不从关联记录猜测归属",
        ),
    },
    "agenda_tasks": {
        "project_id": _PID,
        "position": _POS,
        "agenda_id": ("事项编号", "同项目的事项，一条事项可关联多个工作项"),
        "task_id": ("工作项编号", "同一事项内不重复，可包含完成后补录的工作"),
    },
    "agenda_risks": {
        "project_id": _PID,
        "position": _POS,
        "agenda_id": ("事项编号", "同项目的事项，一条事项可关联多条风险"),
        "risk_id": ("风险编号", "同一事项内不重复，须存在于同项目风险表"),
    },
    "progress_entries": {
        "project_id": _PID,
        "position": _POS,
        "shape": _SHAPE,
        "legacy_extra": _EXTRA,
        "kind": ("所属记录类型", "task 工作项、risk 风险项、agenda 事项"),
        "owner_id": ("所属记录编号", "与 kind 联合定位记录，不是经办人编号"),
        "progress_id": ("进展标识", "同一所属记录内唯一的非空文本，最长 160 字符"),
        "date": ("进展日期", "YYYY-MM-DD；新增时应填写，旧版无日期记录可保留"),
        "body": ("进展内容", "必填，不能只有空白"),
        "created_seq": ("创建次序", "可选整数，区别于保存时的列表位置"),
    },
    "progress_record_links": {
        "project_id": _PID,
        "kind": _KIND,
        "legacy_extra": _EXTRA,
        "legacy_id": ("派生记录编号", "每条目标记录至多保留一条创建来源"),
        "source_kind": ("来源类型", "与来源编号一起定位原工作项、风险或事项"),
        "source_id": ("来源记录编号", "必须存在，不得以同一记录作为自身来源"),
        "progress_id": ("来源进展标识", "应属于指定的来源记录，不能只按进展标识跨记录匹配"),
    },
    "record_links": {
        "project_id": _PID,
        "position": _POS,
        "legacy_extra": _EXTRA,
        "from_kind": ("起点类型", "起点为 task、risk 或 agenda"),
        "from_id": ("起点编号", "与起点类型共同定位来源；与终点不得为同一记录"),
        "to_kind": ("终点类型", "终点为 task、risk 或 agenda"),
        "to_id": ("终点编号", "与终点类型共同定位目标；允许跨模块、跨阶段"),
        "type": ("关联方式", "depends 依赖终点 · next 终点为下一步 · related 其他 · progress 来源进展"),
        "progress_id": ("进展标识", "仅 progress 关联必填且属于起点，其他类型必须为空"),
        "signature": ("去重签名", "JSON 数组：类型、起点、终点、进展标识；related 两端先排序"),
    },
    "mail_plans": {
        "id": ("计划编号", "自动生成；删除计划不删除既有投递记录"),
        "revision": ("计划版本", "新建为 1；修改、暂停和核准递增，过期编辑不得覆盖"),
        "spec": ("计划配置", _SPEC[1] + "；另含 1–100 个不重复的收件人引用"),
        "enabled": _ENABLED,
        "paused_for": ("暂停原因", "新建为草稿；编辑、导入或授权条件变化后须重新核准"),
        "approval": ("计划核准摘要", "绑定本库、计划、收件范围、时区与发信配置；暂停时清空"),
    },
    "mail_templates": {
        "id": ("模板编号", "预设用 preset_ 前缀；自建模板单独编号，预设可改不可删"),
        "revision": ("模板版本", "预设初始版本为 1，保存修改时递增"),
        "spec": _SPEC,
    },
    "mail_contacts": {
        "rid": _RID,
        "email": _ADDRESS,
        "allow_titles": _TITLE_FLAG,
        "active": _ACTIVE,
    },
    "mail_plan_worker": {
        "id": ("任务心跳编号", "固定为 1，只保留最近状态"),
        "last_scan": _SCAN,
        "last_mode": ("扫描模式", "send 且最近 10 分钟内有扫描才显示运行证据，模拟运行不写入"),
    },
    "mail_plan_jobs": {
        **_JOB,
        "plan_id": ("来源计划", "引用计划编号；允许原计划已删除，历史防重记录仍保留"),
        "revision": ("领取时的计划版本", "提交前再次匹配；版本变化需重新核准"),
        "mailbox": ("邮箱去重摘要", "邮箱小写后生成的内部摘要，跨联系人来源共同防重"),
        "recipient": ("脱敏收件人", "只保存遮蔽后的展示文本，不是投递地址"),
    },
    "notification_policies": {
        "project_id": _PID,
        "version": ("配置版本", "首次保存为 1，更新规则时递增"),
        "settings": (
            "策略设置",
            "JSON 对象；北京时间星期与日内窗口、1–365 天的间隔等，不含凭据和收件人",
        ),
        "enabled": _ENABLED,
        "approved_at": ("核准时刻", "UTC；旧核准时间不代表当前仍有效"),
        "approval": ("核准摘要", "预览核对后写入，暂停时清除"),
        "transport_id": ("投递配置指纹", "绑定库实例、策略与 SMTP 身份，变化后须重新核准"),
        "paused_for": ("暂停原因", "标明手动、规则更改、导入或投递异常等，核准后清除"),
        "epoch": ("状态代次", "看板或授权状态变化时递增，防止用旧状态继续发送"),
        "last_scan": _SCAN,
    },
    "notification_recipients": {
        "project_id": _PID,
        "rid": _RID,
        "email": _ADDRESS,
        "allow_titles": _TITLE_FLAG,
        "active": _ACTIVE,
        "scope": ("订阅范围", "非空 JSON 数组：stage、task、risk、agenda 去重；计划沿用原权限"),
        "confirmed_at": ("名单核准时刻", "UTC；原规则投递前须确认，重新保存名单后清空"),
    },
    "notification_cycles": {
        **_SIGNALS,
        "signature": ("当前提醒信号", "到期日、开始日、missing 或 open；失效后置空，保留历史轮次"),
        "anchor": ("周期起算日", "YYYY-MM-DD；用于待补信息提醒，信号改变时重置"),
    },
    "mail_outbox": {
        **_JOB,
        "project_id": _PID,
        "channel": ("投递渠道", "当前为 smtp；与项目、收件人、业务日共同防重"),
        "status": ("批次状态", "pending 待领；" + _JOB_STATE[1]),
        "shasum": ("摘要正文校验值", "提交前按正文计算 SHA-256，不保存原邮件内容"),
    },
    "notification_events": {
        **_SIGNALS,
        "rid": _RID,
        "batch_id": _BATCH,
        "window": ("提醒窗口", "提前、当天、逾期区间、开工、待补区间或周次；同人同轮同窗防重"),
    },
    "mail_attempts": {
        "id": ("轨迹编号", "由数据库为每条轨迹分配，不等同于尝试次数"),
        "batch_id": _BATCH,
        "happened_at": ("记录时间", "UTC；按每次状态记录保留"),
        "state": ("事件状态", "记录领取、投递结果或人工核准后的状态；当前状态以批次表为准"),
        "reason": _JOB["reason"],
    },
    "report_snapshots": {
        "snapshot_id": _SNAPSHOT,
        "project_revision": ("来源版本", "捕获时的看板或来源版本；历史快照无需等于当前版本"),
        "week_start": ("报告周起始日", "YYYY-MM-DD，按项目时区锚定周一"),
        "captured_at_utc": ("捕获时刻", "UTC；用于区分同一周的多次快照"),
        "schema_version": ("事实格式版本", "识别周报事实结构，不是数据库版本"),
        "facts_sha256": ("事实校验值", "读取时复核规范化事实文本的 SHA-256"),
        "facts_json": ("周报事实", "JSON 对象；冻结分周、风险、甘特图和来源信息，供复核"),
        "source_json": ("来源数据快照", "按生成时的数据源保存 JSON，不与其他来源拼接"),
    },
    "report_runs": {
        "report_id": _REPORT,
        "snapshot_id": _SNAPSHOT,
        "fingerprint": ("生成指纹", "由事实、所选内容、生成方式与模板等计算，相同请求可复用任务"),
        "provider": ("请求的生成方式", "deepseek 模型 · local 历史本地模板"),
        "selected_json": ("选中内容", "JSON；引用该快照中选定的汇报条目"),
        "status": ("周报状态", "generating 生成中 · failed 失败 · draft 草稿 · approved 已批准 · exported 已导出"),
        "version": ("当前文稿版本", "生成中和失败为 0；首份草稿从 1 开始，编辑时递增"),
        "created_utc": ("创建时间", "UTC；历史清单按创建时间倒序展示"),
        "audit_json": ("生成审计", "JSON 对象；保存实际生成方式、尝试次数、重试和失败原因"),
    },
    "report_receipts": {
        "request_key": ("请求幂等键", "生成请求必填，长度不超过 128 字符"),
        "request_sha": ("请求摘要", "同一个请求键须匹配相同请求体，否则拒绝复用"),
        "report_id": _REPORT,
    },
    "stakeholders": {
        "id": ("联系人编号", "按首次添加顺序排列"),
        "name": ("英文姓名", "用于看板联系人选择"),
        "role": ("职责", "用于周报职责分析"),
        "active": ("启用", "停用后仅保留历史匹配"),
        "revision": ("修改版本", "并发编辑保护"),
        "aliases": ("历史姓名", "用于匹配改名前的记录"),
    },
    "report_context": {
        "id": ("配置标识", "固定为 1"),
        "revision": ("背景版本", "背景变更后作废旧的外发范围确认"),
        "purpose": ("汇报目的", "一次维护；非进展证据"),
        "scope": ("交付范围", "仅记录确认过的范围与分期说明"),
        "focus": ("关注重点", "帮助确定汇报优先级，不代表有待决策事项"),
    },
    "report_mail_defaults": {
        "id": ("模板编号", "固定为 1"),
        "revision": ("修改版本", "防止覆盖其他页面保存的修改"),
        "recipients": ("默认收件人", "手动周报的收件人列表"),
        "cc": ("默认抄送人", "手动周报的抄送人列表"),
    },
    "report_mail_policy": {
        "id": ("配置标识", "单一配置，固定为 1"),
        "revision": ("修改版本", "调整投递开关时递增，作废旧的发送预览"),
        "enabled": ("保存的手动开关", "默认关闭；仅当前 SMTP 身份仍相符时生效"),
        "relay_identity": ("发件账号标识", "启用时绑定的非密码标识，更换 SMTP 后须重新开启"),
    },
    "report_mail_deliveries": {
        "artifact_sha": ("附件校验标识", "同一份附件防重复；结果不明不重新提交"),
        "report_id": _REPORT,
        "version": ("周报版本", "与周报编号共同对应被冻结的附件版本"),
        "status": ("投递状态", "已登记待核对、服务器已接收、明确未接收或结果不明"),
        "message_id": ("邮件识别码", "每次明确提交生成，供核对服务商日志"),
        "updated_at": ("状态更新时间", "UTC；状态更改时记录"),
    },
    "report_versions": {
        "report_id": _REPORT,
        "version": ("版本号", "同一周报内从 1 起递增；编辑另存，不覆盖已有文稿"),
        "content_sha": ("文稿校验值", "读取时复核文稿 JSON 的 SHA-256"),
        "narrative_json": ("文稿内容", "JSON；保存此版摘要、点评和分区文字"),
        "template_version": ("渲染模板版本", "与文稿版本独立，标识生成版式"),
        "edited_at": ("编辑时间", "UTC；生成或另存本版时记录"),
        "approved_at": ("批准时间", "UTC；批准后才可导出该版"),
        "artifact": ("批准成品", "离线 HTML 二进制；批准时冻结，不在目录中展示"),
        "artifact_sha": ("成品校验值", "批准时记录 SHA-256，读取成品时复核"),
        "filename": ("导出文件名", "导出成功后记录；同周不同内容不覆盖已发布文件"),
    },
    "audit_events": {
        "project_id": _PID,
        "revision": ("变更后版本", "同项目每一版对应一次变更，随提交递增"),
        "at_utc": ("变更时刻", "UTC；与对应提交同一事务写入"),
        "actor": ("操作者来源", "当前记录为本机操作，不依据经办人推定身份"),
        "action": ("变更类型", "mutation 修改 · import 导入"),
        "changes": ("变更摘要", "JSON 对象；记录变更对象或导入数量，不是完整历史快照"),
    },
    "import_runs": {
        "project_id": _PID,
        "revision": ("导入后版本", "与同版本的导入审计记录对应"),
        "source_sha256": ("原文件摘要", "对导入源字节计算 SHA-256"),
        "normalized_sha256": ("规范化摘要", "对适配后的数据计算 SHA-256，用于识别相同内容"),
        "source_exported_at": ("来源导出时间", "原文件可缺省，仅供参考，不作为数据新旧的唯一依据"),
        "adapter": ("转换器版本", "标识归一化旧数据所用的规则版本"),
        "counts": ("导入数量", "JSON 对象；保存各类实体、关联和进展的计数"),
    },
    "idempotency_keys": {
        "project_id": _PID,
        "request_key": ("写入幂等键", "同一项目内唯一，重复请求沿用原键"),
        "request_digest": ("请求摘要", "操作、预期版本和负载须匹配，同键不同请求拒绝提交"),
        "committed_revision": ("已提交版本", "回放时保留首次提交版本，可早于当前版本"),
        "id_map": ("临时编号映射", "JSON 对象；记录创建时临时标识至实际类型和编号的映射"),
        "created_utc": ("登记时刻", "UTC；与成功写入或等价导入的回执同时记录"),
    },
    "sequences": {
        "kind": ("对象类别", "module、stage、task、risk、agenda 各自独立编号"),
        "next_id": ("下一编号", "正整数；大于该类已用编号，导入后不回退"),
    },
    "alembic_version": {
        "version_num": ("已应用迁移", "服务启动时核对迁移版本；无法识别时拒绝初始化"),
    },
}
EXPECTED_COLUMNS = {name: frozenset(fields) for name, fields in _FIELDS.items()}

# Only business links not already enforced by SQLite. Endpoint order is significant.
_LOGICAL = (
    ("tasks", "modules", "扩展字段 moduleId → 模块编号；有阶段时应与阶段所属模块一致"),
    ("agenda", "modules", "扩展字段 moduleId → 模块编号；允许只归类到模块"),
    ("agenda", "stages", "扩展字段 stageId → 阶段编号；归类不从其他关联推断"),
    ("records", "audit_events", "记录最后写入版本 → 对应项目的变更版本"),
    ("import_runs", "audit_events", "导入后版本 → 同项目、同版本的导入事件"),
    ("idempotency_keys", "audit_events", "提交版本 → 对应变更；重放不新增变更"),
    ("report_snapshots", "projects", "看板来源冻结当时版本；原 JSON 来源独立，不要求与当前版本相同"),
    ("report_runs", "report_versions", "周报编号和当前版本 → 最新文稿；生成中版本 0 尚无文稿"),
    ("mail_plans", "mail_templates", "从模板创建时复制配置，不保存强制引用，后续修改互不影响"),
    ("mail_plans", "mail_contacts", "配置中的收件人引用 → 在用计划联系人，由来源与编号派生"),
    ("mail_plans", "notification_recipients", "可复用原规则在用订阅，沿用订阅范围和标题权限"),
    ("mail_plan_jobs", "mail_plans", "计划编号 → 来源计划；保留已删除计划的历史"),
    ("mail_plan_jobs", "mail_contacts", "收件人编号可来自计划联系人，保留领取时的脱敏标记"),
    ("mail_plan_jobs", "notification_recipients", "收件人编号也可来自原规则的名单"),
    ("mail_plan_jobs", "mail_outbox", "切换新旧规则时按邮箱、业务日及受理时间交叉防重"),
    ("mail_plan_worker", "mail_plan_jobs", "后台扫描可产生多个投递批次，未命中也可更新心跳"),
    ("notification_policies", "projects", "项目编号 → 项目；邮件时区独立于项目时区"),
    ("notification_recipients", "notification_policies", "按项目编号读取在用的收件人名单"),
    ("notification_cycles", "notification_policies", "按项目编号追踪原规则的提醒周期"),
    ("notification_cycles", "records", "工作项、风险、事项按类型和业务编号识别；历史对象可已删除"),
    ("notification_cycles", "stages", "阶段按业务编号识别；信号失效后仍保留轮次"),
    (
        "notification_events",
        "notification_cycles",
        "按项目、类型、对象和规则定位周期；历史事件可属于先前轮次",
    ),
    ("notification_events", "notification_recipients", "项目与收件人编号 → 原规则名单中的订阅"),
    *(
        (table, "sequences", "新增对象从对应类别的编号序列分配 ID")
        for table in ("modules", "stages", "tasks", "risks", "agenda")
    ),
)

# Effective counts are about membership, not full business validation or open work.
# All predicates are constants: no SQL, parameters, paths or object names from the client.
_ENTITY = (
    "t.project_id=1 AND typeof(t.legacy_id)='integer' AND t.legacy_id BETWEEN 1 AND 9007199254740991"
)
_FILTERS = {
    "projects": ("项目 1 且名称非空", "t.id=1 AND trim(t.name)<>''"),
    "modules": ("项目 1 中编号为有效正整数、名称非空的模块", _ENTITY + " AND trim(t.name)<>''"),
    "stages": (
        "项目 1 中编号为有效正整数、类型与状态已识别的阶段，含完成和不适用",
        _ENTITY + " AND t.stage_key IN ('product','ui','fs','dev','st','uat','deploy')"
        " AND t.status IN ('not_started','in_progress','done','blocked','na')",
    ),
    "records": (
        "项目 1 中编号为有效正整数且有同类型明细的索引，不与明细重复相加",
        _ENTITY
        + " AND ("
        + " OR ".join(
            f"(t.kind='{kind}' AND EXISTS (SELECT 1 FROM main.{table} d"
            " WHERE d.project_id=t.project_id AND d.legacy_id=t.legacy_id AND d.kind=t.kind))"
            for kind, table in (("task", "tasks"), ("risk", "risks"), ("agenda", "agenda"))
        )
        + ")",
    ),
    "tasks": (
        "项目 1 中编号为有效正整数、状态已识别的工作项，含已完成",
        _ENTITY + " AND t.kind='task' AND t.status IN ('todo','doing','done')",
    ),
    "risks": (
        "项目 1 中编号为有效正整数、状态已识别的风险，含已解决与可忽略",
        _ENTITY + " AND t.kind='risk' AND t.status IN ('open','resolved','ignored')",
    ),
    "agenda": (
        "项目 1 中编号为有效正整数、子类与状态已识别的事项，含已完成",
        _ENTITY + " AND t.kind='agenda' AND t.type IN ('report','communicate','decide')"
        " AND t.status IN ('open','done')",
    ),
    "record_links": (
        "非自关联，类型和进展标识匹配的关联",
        (
            "(t.from_kind<>t.to_kind OR t.from_id<>t.to_id) AND"
            " ((t.type IN ('next','depends','related') AND t.progress_id IS NULL)"
            " OR (t.type='progress' AND t.progress_id IS NOT NULL))"
        ),
    ),
    "progress_entries": (
        "标识、内容非空的进展，含旧记录",
        "trim(t.progress_id)<>'' AND trim(t.body)<>''",
    ),
    "progress_record_links": ("非自身派生的来源", "t.kind<>t.source_kind OR t.legacy_id<>t.source_id"),
    "mail_contacts": ("在用联系人，不含已移除的历史条目", "t.active=1"),
    "notification_recipients": ("原规则在用订阅，不等同于已授权发送", "t.active=1"),
    "notification_cycles": ("仍有提醒信号的周期，不含已失效的历史轮次", "t.signature IS NOT NULL"),
}
_COUNT_NOTES = {
    "mail_plans": "已保存计划，含暂停和草稿，不等同于已启用",
    "mail_templates": "自建或已修改并保存的模板；未改动的内置预设不占行",
    "mail_plan_worker": "已保存的扫描状态，不代表在线任务数量",
    "mail_plan_jobs": "所有投递批次，含失败和已删除计划的历史，不代表成功数",
    "notification_policies": "已保存策略，含未启用的配置",
    "mail_outbox": "所有摘要批次，含未成功投递的批次",
    "stakeholders": "含停用的项目联系人",
    "report_context": "已保存的周报背景配置",
    "report_mail_defaults": "已保存的周报默认名单",
    "report_mail_policy": "已保存的手动开关配置，不代表已开启",
    "report_mail_deliveries": "各附件最近的提交状态，不等于成功投递数",
    "report_versions": "已存文稿版本，含历史版本与未批准草稿",
    "report_runs": "已建任务，含生成中的任务",
    "report_snapshots": "已捕获快照，含尚未生成周报的快照",
}


def _quote(name):
    """Quote an identifier from SQLite metadata, even if it contains a quote or a dot."""
    return '"' + name.replace('"', '""') + '"'


def _pragma(c, key, name):
    return c.execute(f"PRAGMA main.{key}({_quote(name)})").fetchall()


def _references(c, table, primary_keys):
    """Group composite foreign keys as one edge; implicit REFERENCES target its PK."""
    groups = defaultdict(list)
    for row in _pragma(c, "foreign_key_list", table):
        groups[row[0]].append(row)
    for rows in groups.values():
        rows.sort(key=lambda r: r[1])
        parent = rows[0][2]
        pk = primary_keys.get(parent, ())
        yield (
            parent,
            tuple(r[3] for r in rows),
            tuple(r[4] or (pk[r[1]] if r[1] < len(pk) else None) for r in rows),
        )


def _fields(c, table, columns, pk, refs):
    notes = defaultdict(list)
    indexes = _pragma(c, "index_list", table)
    integer_alias = len(pk) == 1 and all(i[3] != "pk" for i in indexes)
    for _, index, unique, origin, partial, *_ in indexes:
        if not unique or origin == "pk":
            continue
        keys = [r[2] for r in _pragma(c, "index_info", index)]
        if not keys or not all(keys):  # Do not interpret or expose expressions.
            continue
        rule = "唯一" if len(keys) == 1 else "联合唯一：" + "、".join(keys)
        for name in keys:
            notes[name].append(("满足索引条件时" if partial else "") + rule)
    for parent, sources, targets in refs:
        for source, target in zip(sources, targets):
            notes[source].append(f"外键 → {parent}.{target or '主键'}")
    result = []
    docs = _FIELDS.get(table, {})
    for _, name, declared, not_null, default, pos, hidden, *_ in columns:
        label, rule = docs.get(name, ("待补充字段说明", "新发现的字段，业务规则尚未登记"))
        nullable = not (not_null or (pos and integer_alias and declared.upper() == "INTEGER"))
        rules = [rule]
        if pos:
            rules.append("主键" if len(pk) == 1 else f"联合主键 {pos}/{len(pk)}")
        if not nullable:
            rules.append("不可为空")
        elif pos and name in docs:
            rules.append("业务要求非空，SQLite 允许空值")
        else:
            rules.append("库层允许空值")
        if default is not None:
            rules.append("已设默认值")
        if hidden in (2, 3):
            rules.append("生成列（虚拟）" if hidden == 2 else "生成列（存储）")
        # Do not output unexpected fragments embedded in a custom declared type.
        safe_type = (
            declared if re.fullmatch(r"[A-Za-z0-9_ ]+(\(\s*\d+(\s*,\s*\d+)?\s*\))?", declared) else ""
        )
        result.append(
            {
                "name": name,
                "type": safe_type or ("自定义" if declared else "未声明"),
                "purpose": label,
                "rules": rules + notes[name],
                "pk_position": pos,
                "nullable": nullable,
                "documented": name in docs,
            }
        )
    return result


def _counts(c, table, known, refs):
    source = "main." + _quote(table)
    total = c.execute(f"SELECT count(*) FROM {source}").fetchone()[0]
    if table not in _TABLES:
        return total, None, "未登记的表仅统计总行数，暂无有效量口径。"
    missing = "所需表或字段缺失，无法计算有效量，请运行自检。"
    if table not in known or (table == "records" and not {"tasks", "risks", "agenda"} <= known):
        return total, None, missing
    note, condition = _FILTERS.get(table, (_COUNT_NOTES.get(table, "已保存记录，含历史数据"), ""))
    clauses = [f"({condition})"] if condition else []
    for parent, sources, targets in refs:
        if (
            parent not in known
            or not set(targets) <= EXPECTED_COLUMNS[parent]
            or not set(sources) <= EXPECTED_COLUMNS[table]
        ):
            return total, None, missing
        # An optional FK with any NULL component does not require a matching row.
        empty = " OR ".join(f"t.{_quote(field)} IS NULL" for field in sources)
        match = " AND ".join(
            f"p.{_quote(right)}=t.{_quote(left)}" for left, right in zip(sources, targets)
        )
        clauses.append(f"({empty} OR EXISTS (SELECT 1 FROM main.{_quote(parent)} p WHERE {match}))")
    if refs:
        note += "；已填外键须有对应行"
    if not clauses:
        return total, total, note + "。"
    where = " AND ".join(clauses)
    count = c.execute(f"SELECT count(*) FROM {source} t WHERE {where}").fetchone()[0]
    return total, count, note + "。"


def catalog(conn: sqlite3.Connection) -> dict:
    """Describe ordinary main-schema tables without initializing optional components."""
    schema = conn.execute("PRAGMA main.table_list")
    if not schema.description:
        raise sqlite3.OperationalError("SQLite 3.37+ required for safe table discovery")
    names = {
        row[1]
        for row in schema
        if row[0] == "main" and row[2] == "table" and not row[1].lower().startswith("sqlite_")
    }
    columns = {table: _pragma(conn, "table_xinfo", table) for table in names}
    known = {
        table
        for table in names & EXPECTED_COLUMNS.keys()
        if EXPECTED_COLUMNS[table] <= {col[1] for col in columns[table]}
    }
    pk = {
        table: [r[1] for r in sorted(rows, key=lambda r: r[5]) if r[5]]
        for table, rows in columns.items()
    }
    edges = defaultdict(list)

    def connect(source, target, kind, detail):
        edges[source].append({"table": target, "kind": kind, "direction": "outgoing", "detail": detail})
        if target in names:
            edges[target].append(
                {"table": source, "kind": kind, "direction": "incoming", "detail": detail}
            )

    tables = []
    order = [table for table in _TABLES if table in names] + sorted(names - _TABLES.keys())
    for table in order:
        refs = list(_references(conn, table, pk))
        for target, left, right in refs:
            detail = f"({', '.join(left)}) → ({', '.join(x or '主键' for x in right)})"
            connect(table, target, "foreign_key", detail)
        category, label, purpose = _TABLES.get(
            table, ("其他", "未登记表", "在当前库中新发现的普通表；业务用途尚未登记。")
        )
        total, effective, rule = _counts(conn, table, known, refs)
        tables.append(
            {
                "name": table,
                "label": label,
                "purpose": purpose,
                "category": category,
                "row_count": total,
                "effective_count": effective,
                "count_rule": rule,
                "fields": _fields(conn, table, columns[table], pk[table], refs),
                "relations": edges[table],
                "documented": table in _TABLES,
            }
        )
    for source, target, detail in _LOGICAL:
        if source in names and target in names:
            connect(source, target, "logical", detail)
    return {
        "database": {
            "name": "main",
            "engine": "SQLite",
            "sqlite_version": sqlite3.sqlite_version,
            "schema_version": conn.execute("PRAGMA main.schema_version").fetchone()[0],
            "table_count": len(tables),
            "field_count": sum(len(t["fields"]) for t in tables),
        },
        "tables": tables,
    }
