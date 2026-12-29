# 资料库与智能问答（第 12 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。本地知识检索通用机制见 [knowledge.md](knowledge.md)。

## 12. 资料库与智能问答

### 12.1 资料条目、分类与版本约束

- **原地引用不搬文件**：版本记录 `material_version.file_path` 只存磁盘原文件路径（入库时解析为真实绝对路径并校验存在且为普通文件），系统不复制文件进受管仓库；删除资料或版本只删数据库记录与检索索引，从不删除或移动磁盘原文件。
- **分类与类型**：分类 `material_category` 支持父子层级，删除分类时子分类与资料的 `category_id` 置空（不级联删资料）。资料类型 `kind` 仅允许 `prototype`（原型）、`deliverable`（签发交付物）、`screenshot`（截图）、`rule`（规则）、`other`（其他），默认 `other`。
- **版本序号与日期**：同一资料内 `version_seq` 整数唯一，未指定时取当前最大序号 + 1；手工指定冲突序号时其他版本顺延调整。`version_label` 未填时默认 `V<version_seq>`；`version_date` 未填时取文件修改时间日期（`YYYY-MM-DD`）。版本顺序一律按 `(version_seq, version_date, id)` 排，不按 `version_label` 字符串字典序排。
- **最终版唯一**：`is_final` 同一资料最多一条为 1（部分唯一索引 `uq_material_version_final` 保证）。设置某版本为最终版时同事务将同资料其他版本清 0。新建资料单版本默认标为最终版，多版本默认不自动指定。`最终版`（`is_final`）与`最新版`（按版本顺序最大）是两个独立概念，界面分别显示。
- **版本标签**：以 JSON 数组存 `tags_json`，去空白去重保序；资料列表的 `tags` 为该资料全部版本标签的并集。

源码依据：`app/modules/library/service.py`（`create_material`/`add_version`/`update_version`/`_insert_version_tx`/`_shift_for_update_seq`）、`migrations/versions/v008_library_qa.py`、`app/api/library.py`。

### 12.2 引用关联与打开本地位置规则

- **业务引用**：`material_biz_link` 的 `target_kind` 支持 `module/stage/task/risk/agenda/requirement`；`version_mode` 支持 `latest`（跟随最新）、`final`（最终版）、`pinned`（锁定版本，须指定属于本资料的 `pinned_version_id`）。同一目标重复添加幂等更新。
- **资料互链**：`material_rel` 禁止资料与自身互链，同一对资料同一 `rel_type` 唯一（`related/derived_from/supersedes/attachment`）。
- **打开所在文件夹与打开文件**：只允许对已登记在 `material_version` 中的文件，或位于 `library_root` 目录内的路径执行（越界返回 403 `path_forbidden`，文件不存在返回 404 `file_missing`）。后端以参数数组调用系统命令、不经 shell 拼接：`reveal` 在 Windows 调 `explorer /select,`、macOS 调 `open -R`、Linux 调 `xdg-open` 打开所在目录；`open` 用系统默认程序打开文件本体。

源码依据：`app/modules/library/file_ops.py`（`assert_reveal_allowed`/`reveal_path`/`open_file`）、`app/modules/library/service.py`、`app/api/library.py`。

### 12.3 问答范围、文本抽取与文件索引规则

- **文件正文索引口径（当前）**：资料库中所有已登记文件的版本都纳入正文抽取与索引（不要求勾选问答范围），纳入哪些版本由资料自身的 `version_policy` 决定（默认 `'all'` 全部版本，可选 `'final'` 仅最终版）。文件文档的 `in_qa_scope` 恒写 `1`。`qa_enabled` 字段保留兼容旧接口，界面已不再展示「问答」开关，也不再决定文件正文是否入库索引。`.zip` 等不支持正文抽取的格式只登记元数据，通过元数据模糊搜索命中。
- **系统内五类数据索引口径**：项目系统内五类数据 `task`（工作项）、`risk`（风险项）、`agenda`（事项）、`requirement`（需求）、`progress`（进展，含 `progress_entries` 与 `requirement_progress` 全部历史条目，不再只取最近 5 条）仍按 `qa_scope_config.entity_flags_json` 开关控制 `in_qa_scope`（默认全开）。旧 `POST /api/v2/qa/ask` 检索只命中 `in_qa_scope=1` 的块；资料库模糊搜索检索文件正文时忽略 `in_qa_scope` 过滤（`respect_scope_for_files=False`），以覆盖全部已索引文件。
- **格式抽取**：`.txt/.md` 按 UTF-8（含 BOM）→ GB18030 回退解码，md 按 `#` 标题维护 `heading_path`；`.docx` 按 XML body 顺序抽取段落与表格（不丢表格规则），`Heading`/`标题` 样式维护 `heading_path`，表格转 ` | ` 分隔文本并在每个切分块重复表头；`.pdf` 逐页抽取并标 `locator='page:N'`，平均每页有效字符少于 20 判为扫描件（`index_status='scanned'`），不生成块和向量但如实记录状态供界面提示。
- **分块与增量**：文件块按结构块合并到约 700 字（`split_structured_blocks`），保留 `heading_path` 与 `locator`；文件版本文档 ID 固定为 `kb-file-v<version_id>`，`source_ref='file_version:<version_id>'`，`origin_kind='file'`。文件 `sha256` 未变且状态为 `ready` 且已有块时跳过重复抽取与向量编码。单版本更新只替换该文档在当前代际下的块，不触发全库代际重建。
- **变更触发**：资料或版本增删改会写入 `library.version.changed` outbox 事件，由 `run_incremental_once` 消费并调用文件索引同步；系统实体变更（含 `requirement.changed`）由实体同步器更新文档元数据（含真实 `module_id`/`stage_id` 与 `in_qa_scope`）。单文档抽取失败记 `index_status='error'` 与原因，不阻断 outbox 游标推进。

源码依据：`app/modules/knowledge/extractors.py`、`app/modules/knowledge/file_indexer.py`、`app/modules/knowledge/entity_sync.py`、`app/modules/knowledge/service.py`（`run_incremental_once`）、`app/modules/knowledge/qa_service.py`（`update_qa_scope`）。

### 12.4 两轮混合检索与上下文预算

- **两轮召回**：第一轮在范围内候选块（`in_qa_scope=1`、当前代际、`origin_kind` 在请求 `include_types` 内）上跑关键词 BM25/trigram + 二字词命中补充与 ONNX 向量余弦两路召回，用 RRF `1/(60+rank)` 融合。候选按逻辑组聚合（文件按 `material_id` 分组，系统数据按父记录 `ref` 分组，进展归入其父记录组），文件组按最高命中分排序，其他组取前 3 条 RRF 分之和。问答传入有效的 `context.module_id` 或 `context.stage_id` 且无精确标题匹配时，匹配上下文的组优先。取前 4 个逻辑组（`limit_groups=4`）进入第二轮证据组装，防止同一文件的多个相似版本刷屏。
- **证据组装**：入选文件组至少补充一条「最新版本」的代表命中块（`is_latest=true`）供当前结论使用；各组轮询组装证据卡片，总数不超过 `max_items=8`，单条文件文本最多 700 字，其他来源最多 500 字。对最新版本的多块文件，按限制条款、尚未覆盖的查询词、时间意图与检索得分补充不同片段。每组最多 3 块，总卡片上限不变。多组证据合计超过 2300 字时，为每组保留份额并再分配剩余空间。
- **精确英文缩写/编号与完整标题加权**：从问题中提取英文缩写/编号词（长度 ≥2、非英文停用词，支持字母数字及点/横线组合，如 `ui`、`fs`、`req-99`、`v2.1`，最多 8 个，统一转小写），按 ASCII 词边界（前后不能紧邻英文字母/数字/下划线，可紧贴中文）做大小写不敏感匹配：候选正文命中一个缩写加 `0.007`，同时命中标题再加 `0.007`，正文未命中该缩写扣 `0.008`。完整标题精确匹配按标题去空白小写串是否作为子串出现在去空白查询中判定（文件类取资料标题、进展类取父记录标题、其余取文档标题；长度 ≥3 直接匹配，长度 2 仅在与整句查询完全相等时匹配），命中额外加 `0.06`。这些分值在 BM25/向量 RRF 基础分之后叠加到块级 RRF 分上；正加分的精确标题候选即使未进两路前 30 名也会被纳入候选池。返回证据卡片附带 `title_exact` 布尔标记。
- **向量降级**：查询路径只读取已存向量计算余弦，不在用户提问请求里同步补算全库缺失向量。向量未安装、用户关闭、熔断或编码异常时自动降级为关键词检索，并在 `sources.degradation_reason` 返回原因。

源码依据：`app/modules/knowledge/qa_service.py`（`search_scoped`/`build_bm25_terms`/`extract_query_latin_terms`/`_precision_row_bonus`）。

### 12.5 版本与时间变化过程（evolution）

- **本地程序先算 diff，LLM 只归纳**：变化过程由后端纯 Python 计算，不交给模型猜差异。前端收到独立的 `evolution` SSE 事件直接渲染增删高亮，不等 LLM。
- **版本轴（文件类）**：取该资料所有已索引版本，按 `(version_seq, version_date, id)` 升序排列。先在各版本中与本次命中焦点文本对齐对应段落（优先相同 `heading_path`，其次字符重叠度最高块），再用 `difflib.SequenceMatcher` 对按中文句号/分号/换行切分的句子做逐句比对，得出相对上一版的 `added` 与 `removed` 原句；首节点增删为空并展示 `preview_text`。相邻内容无变化的版本折叠进 `collapsed_count`，但最新版本节点始终保留在末尾；每个节点标 `is_final` 与 `is_latest`。
- **日期轴（系统内数据）**：由 `audit_log` 的 `before_json/after_json` 提取字段级前后变化（跳过 `progress/revision/updated_at` 等内部字段，标签中文化，只列 from≠to 的字段），并合并 `progress_entries` / `requirement_progress` 进展节点，按时间字符串升序保留最后 20 个节点。`audit_log` 只能还原经系统 UoW 留痕的修改，更早未留痕历史以最早可追溯节点为起点。
- **当前结论基准与冲突提示**：回答当前结论区分最新记录与已批准的生效条款，以对应时点的证据为准；若存在 `is_final=true` 的非最新版本，提示词要求模型提示最终版与最新版的差异。非 file 的纯状态节点少于 2 且无变化的组不强制生成变化面板。

源码依据：`app/modules/knowledge/evolution.py`（`compute_file_evolution`/`compute_entity_evolution`）、`app/modules/knowledge/qa_service.py`（`build_evolution_groups`/`build_qa_context_text`）。

### 12.6 本地模型、SSE 顺序与引用白名单

- **本地模型与回退**。资料搜索和问答默认使用 `qwen3.5:4b`，显式发送 `reasoning_effort="none"`。若回复携带非空推理字段，按模型异常处理。允许在启动时用 `TM_BOARD2_LOCAL_MODEL=qwen2.5:7b-instruct-q4_k_m` 手动回退，7B 不发送思考参数。失败时沿用检索降级，不自动改用其他模型或外发。
- **缓存和运行配置**。看板托管的 Ollama 进程设置 `LLAMA_ARG_CACHE_RAM=512`（MiB）、上下文 4096、最多驻留 1 个模型。已有外部进程沿用自身配置。本地网关按模型名、服务、模型摘要、思考模式、上下文、采样参数、输出约束和请求内容隔离答案缓存。4B 和回退 7B 无法核实摘要时不复用旧结果。
- **只用本机回环 Ollama**：规则问答生成模型固定经 `OpenAICompatibleLocalProvider` 连接 `http://127.0.0.1:11434/v1`（强制回环地址，禁止外部 URL），默认模型 `qwen3.5:4b`，`temperature=0.1`、`num_ctx=4096`、`max_tokens=1024`、`timeout_s=90`，开启 JSON 输出约束，`allow_external=False`（不依赖外发许可）。
- **与全局材料提取配置隔离**：问答使用独立 Provider 实例并置 `is_network_provider=False`，不受全局材料提取 `enabled` 开关或 DeepSeek 配置影响，也不消耗外发预算门禁。测试可经 `ctx._qa_provider_override` 注入 `FakeProvider`。材料提取提示词与参数不受本功能改动影响。
- **SSE 事件顺序**：`POST /api/v2/qa/ask` 严格先发 `sources`（本地检索完成即推，含 `search_ms` 与命中卡片），再发 `evolution`（本地时间线算完即推），最后发 `done`。每题至多发起一次生成请求。无命中时明确缺少依据，不让模型猜测。符合下述确定性计算条件时由程序回答。
- **引用白名单与失败兜底**：引用必须同时在来源或时间线白名单内，且在实际传给模型的证据内。仅聚焦一个对象时限定为该对象及其时间线。回答与变化总结中的 `[ref:...]` 只有在白名单内才保留并进入 `refs`，编造的引用从正文剔除并记入 `hallucinated_refs`。`conclusion` 仅允许 `可以 / 不可以 / 有条件可以 / 情况说明 / 未找到明确依据`。Ollama 不可达或生成异常时返回 `done(ok=false, message=明确中文原因, error_code=...)`，已发出的 `sources` 与 `evolution` 保留在界面供用户直接核对原文。
- **问答证据范围**。基础提示词 `rule_qa.2.1.0`，涉及条件方向、同版补充或多份点名资料时使用 `rule_qa.2.2.0`。问题完整包含检索结果中唯一一个至少 3 字符的对象标题时，默认仅用该对象和对应版本生成。明显比较、汇总、同名或多标题问题保留多组。标题聚焦只影响生成；模块和阶段筛选发生在返回来源卡片与变化记录之前。最新版是最新文本，定稿标记与实际批准生效状态须区分。
- **上下文消歧**。问答接收正整数模块、阶段编号。未明确点名且不是跨模块提问时，两项均提供则须同时符合。无匹配时提示明确对象，不转用其他模块作答。未传上下文且使用指代词、多个模块匹配相同问题词时，可返回 `clarification` 请求指定模块。只使用当前请求的上下文，不推断历史聊天指向。显式点名优先。检索仍受问答索引范围限制。
- **分支与例外**。上下文、多版本、三份以上明确点名或含复杂限制的资料可用 `rule_qa.2.4.0`。部分单片例外题用 `rule_qa.2.5.0` 在同次本地生成中先摘录当前事实和适用条款，再回答。无附加上下文且唯一短文件明确缺失适用类别时，程序可保留原文并标为依据不足。此路径不直接放行。
- **版本与引用**。范围内的短版本在满足长度条件时按时间列出各自原文，记录日期与生效日期分开解释。旧版独有的数值、已撤销的依据可补充带编号的原文。只有模型明确选中且答案逐字引用的唯一版本才能补回对应引用。多资料联合判断需逐项核实，三至四份单片短文的遗漏证据可另列原文。缺引用的肯定许可仍须撤回；只有其他引用齐全且主依据编号、书名号标题和原句均吻合时才恢复唯一缺失的主引用。
- **条件方向**。单向充分条件未满足，不足以推出禁止。单向必要条件已满足，不足以推出许可。无额外上下文时，明确点名的单片最新短文件在条件、动作、事实和问法精确匹配后可直接标为依据不足或必要条件未满足，返回带引用的原文。该逻辑路径不直接批准。模型回答出现把充分条件强化为必要条件、虚构用户确认等风险措辞时，在限定情形用原文替代解释。
- **联合判断**。明确点名两个或更多标题，且不重名、不互相包含、未要求扩展对象时，按命中的标题共同组织证据。肯定许可须引用每个点名入选组。事实说明中，模型完整列出版本编号且正文中各唯一标题只出现一次时，允许按标题补回引用。对两个最新单片短文件中的待核同单位计数，若数字不同且用户询问能否确认唯一数值，可并列引用原文并返回依据不足，不自行加总或择一。
- **生效依据**。仅凭定稿标记推断提交、上线等业务许可的典型说法会触发撤答。问现行条款时，如果同组仅有旧定稿和新草案，草案明确待批且现行规定不变，旧定稿只有一条符合检查的简短生效条款，且其中带单位的数值均出现在答案中，则补引该条款。仅支持有限措辞与单位，不能据此自动批准业务操作。
- **多文档补引**。正文无行内引用，模型的依据字段明确列出 2 至 4 个不同文件版本，且正文中的书名号标题与实际提供的最新版文件一一对应时，按标题补回行内引用。多义、重复、越界或旧版本不补。不会仅按检索排名补引。
- **记录缺失与冲突**。无附加上下文时，对明确点名单份短文且仅引用该文的许可判断，识别记录缺失、双方说法不同且最终意见待定等有限情形。证据不足时保留原文并标为“未找到明确依据”。存在明确禁令或拒绝时，保留原否定并引用原文。追问多方状态而漏答未知项时可附原文。此步骤不会把否定或未知改为许可。问“能……了么”与“能……了吗”使用一致的意图判断。
- **到期边界**。同一最新单片证据只有一个明确含边界的到期窗口和一个相等的剩余天数时提供数值说明，最终结论仍由模型结合原文判断。
- **限定计算**。只有无额外上下文、单一命中对象的最新单片短文件，且标题、完整单条事实、问法均匹配明确模板时，才直接计算。覆盖两项并行后串行收尾、唯一串行前置延误扣除缓冲、有明确正反条款的金额免审判断。数字与单位须明确，金额用十进制比较，不自动换算单位，不从“超过需复审”单向推出“未超过可免审”。其他情况走本机生成。单条事实中的同单位阈值比较可附算术说明。
- **回答检查**。区分事实查询与许可判断，对明显未定的事实不作确定表态。唯一证据与模型指定依据一致时可补回缺失的行内引用，并规范完整的括号引用。遇到空正文、应有却没有可用引用、证据外版本、疑似虚构执行、已识别的冲突断言或前置未过却放行时，撤下可疑结论、清空生成依据，提示核对来源。规则检查不能证明全部事实成立。问答无写权限。正常返回的 `answer_mode` 可区分 `model`、`calculation`、`logic`、`clarification` 与 `withheld`。
- **Ollama 随后台服务启动与开机自启动跟随**：通过 `start_board2.py` 或直接 `python -m app ... serve` 启动项目后台时，先检查本机 Ollama 健康状态（`http://127.0.0.1:11434/api/tags`）。未运行且能找到 Ollama 可执行文件时自动执行 `ollama serve`（绑定回环地址，优先沿用本机 `tm-board2-ollama` 模型目录或显式配置的模型目录）；已在运行时接管复用，不重复启动。配置中心的三种开机自启动方式（Linux systemd 用户服务 `start-linux.sh`、XDG 桌面启动项 `start-linux.sh`、Windows 注册表运行键 `start_board2.py`）均经由该启动器拉起后台，因此开机自启动项目时 Ollama 自动一并启动，无需单独自启动项。由后台自行拉起的 Ollama 进程纳入周期巡检（默认每 3 秒检查），异常退出后按 15 秒退避自动重拉；后台服务退出时先停后端子进程，再终止本后台拉起的 Ollama 进程组。接管的外部 Ollama 进程在后台退出时保持运行不杀。未安装 Ollama 或启动超时只记录告警并自动重试，不阻塞项目后台启动；可通过 `--no-ollama` 参数或环境变量 `TM_BOARD2_OLLAMA_AUTOSTART=0` 关闭该行为。若系统已存在开机自启动配置，其启动脚本路径不变，下一次开机自动生效。

源码依据：`app/modules/knowledge/qa_service.py`（`get_qa_provider`/`get_qa_gateway`/`ask_qa_events`）、`app/modules/knowledge/prompts/rule_qa.py`、`app/modules/knowledge/qa_grounding.py`、`app/modules/knowledge/qa_calculation.py`、`app/api/qa.py`、`app/modules/ai/providers.py`（`OpenAICompatibleLocalProvider`）、`app/platform/ollama_runtime.py`（`OllamaSupervisor`/`resolve_ollama_binary`/`resolve_models_dir`）、`start_board2.py`（`Supervisor.run`）、`app/cli.py`（`serve`）、`app/platform/autostart.py`（`_unit_content`/`_desktop_content`/`_windows_command`）。

### 12.7 资料管理模糊搜索（含 Ollama 关键词扩展与候选筛选）

- **界面定位**：资料库 `/library` 只保留资料管理界面（H1「资料库」+ 右上返回），**不挂载「智能问答」页签**（`QaPanel.vue` 组件文件保留未引用，便于日后需要时恢复；后端 `POST /api/v2/qa/ask` 接口保留但不由资料库页调用）。资料管理顶部只有一个主模糊搜索框（输入变化 300ms 防抖自动搜索，点击「搜索」或 Enter 立即搜索；清空输入或点「返回资料浏览」立即中止当前请求并回到资料浏览视图）。请求设 60s 超时与中止保护，加载中「返回资料浏览」仍可点击。
- **检索范围与来源筛选**：支持 `source` 参数 `'all'|'file'|'task'|'risk'|'agenda'|'requirement'|'progress'`（非法值 422），对应前端「全部 / 资料原文 / 工作项 / 风险 / 事项 / 需求 / 进展」来源筛选。`limit` 默认 30、夹取 1～50；`query` 去空白后为空直接返回空结果，最长截断到 200 字。每次 `/api/v2/library/search` 先跑非强制增量 `file_indexer.sync_versions` 补齐新录入或变更的版本，保证刚加入的文件立刻可搜。
- **第一步：Ollama 语义关键词扩展**：调用本机回环 Ollama（`allow_external=False`、loopback-only，默认模型 `qwen3.5:4b`），`prompt_version='library_fuzzy_expand.1.2.0'`，只输出严格 JSON `{"keywords":[...]}`（要求 3～6 个 2～12 字同义词/相关术语，不写句子答案；`max_tokens=200`、`timeout_s=15`）。后端清洗去重去引号、限制词长与个数，合并本地 `build_bm25_terms` 提取的前 2 个核心词作为兜底；若 Ollama 扩展抛异常，自动回退为本地分词关键词继续检索。
- **第二步：多关键词混合召回与元数据合并**：用原查询、合并扩展词查询及最多 2 个重点扩展词单独检索（最多 4 路 `search_scoped(respect_scope_for_files=False)`）做 BM25+ONNX 向量混合召回，合并按 `version_id`（文件）或 `(source, ref)`（系统记录）去重并累计命中片段数 `hit_count`。同时元数据 `LIKE` 查询用原 query、本地 bigram 及 **Ollama 扩展关键词**匹配资料标题、备注、文件路径、版本标签与标签 JSON（标题权重最高），无正文抽取的格式也可由此命中。同一版本正文命中与元数据命中合并为一条（`match_kind='both'`）。
- **第三步：Ollama 候选筛选**：从合并候选取相关度最高的前 24 条，编号为 `C1`..`Cn`，送入本机 Ollama 做判别选择（`prompt_version='library_fuzzy_filter.1.3.0'`，`allow_external=False`，`temperature=0.0`，启用原生 JSON Schema 约束 `response_format=json_schema`（仅模糊搜索 provider 开启，材料提取仍走原 `json_object`），`max_tokens=150`，`timeout_s=25`）。送给模型的紧凑 JSON 总长度限制在 **1900 字符以内**（每条 snippet ≤90 字，超长自动减少候选条数），要求只输出 `{"selected":["C3","C1"]}` 编号数组（按匹配度从高到低最多 8 个；保留直接相关、同义和相关版本，不能仅凭宽泛词相同入选，不设最少条数，无匹配时给 `[]`，禁输出解释段落）。后端用编号白名单过滤（剔除模型编造或非法编号、去重保序，最多 8 个）映射回真实结果项作为主结果 `items`；候选池中未被选中的其余候选（最多 20 条）放进 `more_items`。若模型返回 `selected=[]`，尊重空筛选（`items=[]`），`more_items` 保留全部候选。
- **降级兜底**：若筛选阶段抛异常（Ollama 未就绪、超时或输出结构无效），`filter_applied=false`，`items` 直接取合并相关度前 `limit` 条，`more_items=[]`，`filter_note` 写简短降级说明；正常筛选成功 `filter_applied=true`。返回 `data` 固定包含 `query, source, total(=len(items)), took_ms, mode_used, degradation_reason, keywords, filter_applied, items, more_items, filter_note`。结果卡片只展示出处与原文片段（标题、版本徽标、定位、`<mark>` 纯插值高亮片段、文件路径或 `ref` 来源标识），**不让模型生成长文本答案**；模型幻觉的编号不会映射成任何结果。

源码依据：`app/modules/library/search.py`（`fuzzy_search_library`/`_clean_expand_keywords`/`_build_filter_candidates`/`_map_selected`）、`app/api/library.py`、`app/modules/knowledge/qa_service.py`（`search_scoped`）、`app/modules/knowledge/file_indexer.py`（`version_in_scope`）、`web/src/features/library/LibraryPanel.vue`、`web/src/features/library/FuzzySearchResults.vue`。

源码依据（模块级）：`app/modules/library/service.py`、`app/modules/library/search.py`、`app/modules/library/file_ops.py`、`app/modules/knowledge/extractors.py`、`app/modules/knowledge/file_indexer.py`、`app/modules/knowledge/entity_sync.py`、`app/modules/knowledge/evolution.py`、`app/modules/knowledge/qa_service.py`、`app/api/library.py`、`app/api/qa.py`。

### 12.8 项目知识与显式效力登记

- **只读查询**。GET `/api/v2/qa/knowledge` 必填 `ref`，返回同一只读事务的工作区修订号、对象、关系及截断标识。模式 `object`、`relations`、`upstream`、`downstream`、`versions` 分别查基本字段、邻接关系、上游依赖、下游影响和版本效力。默认一层、含根节点 50 个对象，允许 1 至 6 层及 2 至 100 个对象。按最短距离去重，保留一条最短路径。截断仅说明当前可见范围内还有路径。
- **可见范围**。从当前代际有可用索引片段且在问答范围内的对象取证，工作项、风险、事项、需求另核对类型开关。模块和阶段取自可见对象的归属或有效资料引用。编号引用显式选择对象，标题定位须唯一。查不到关系不能据此认定业务上不存在关系。结构化状态和负责人读取当前业务行，历史时点只用于资料版本。
- **方向和出处**。`depends` 从依赖方指向前置方。上游顺向走，下游反向走。工作项前置状态沿用原校验定义，关联、共享进展、下一步、需求实现和资料互链不推断阻塞。关系保留来源表及方向。资料绑定分别解析最新、定稿或锁定版本，指定版本不可见时不自动改绑。资料之间的替代连线不推导具体版本的生效日期。
- **标签登记**。复用资料版本标签，允许 `生效日=YYYY-MM-DD`、可选 `失效日=YYYY-MM-DD`、可选 `替代版本ID=正整数`。生效日含当天，失效日不含当天。替代必须指向同一资料序号更早且生效日期不晚于该版的已登记版本。替代自新版本生效当日起算，新版失效后旧版不会自动恢复。非生效声明 `效力=草案`、`效力=已撤回`、`效力=已否决` 不与上述日期、替代同时登记。已生效后撤销的版本用失效日保留历史。普通标签不参与判定。
- **效力判定**。按人工登记判断，不从记录日期、定稿、文件修改时间或文本关键词授予效力。缺登记、历史不完整、多个版本同时有效、日期或替代错误均不选唯一版本。未登记且未指定日期的普通资料提问仍保留既有生成流程。单份完整标题命中的明确现行查询在有登记时，或提供 `context.as_of` 时，只将生效版本正文交给本地模型。涉及冲突、缺失或无适用版本时提示不能确认。标签不等于审批记录。
- **问答接入**。问答上下文可指定 `object_ref`、`knowledge_mode`、`depth`、`limit`、`as_of`。支持完整标题的限定问句。结构化路径按既有三个 SSE 事件顺序返回，`answer_mode=structured`，图和时点依据见 `done.knowledge`。普通问答选取生效正文时，`done.effectivity` 返回版本登记依据。不触发业务写入。

实现见 [project_graph.py](../../app/modules/knowledge/project_graph.py)、[effectivity.py](../../app/modules/knowledge/effectivity.py)、[structured_qa.py](../../app/modules/knowledge/structured_qa.py) 和 [实测说明](../项目知识结构化与版本效力实测.md)。
