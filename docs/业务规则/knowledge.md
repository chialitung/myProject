# 知识库索引、检索与向量进程隔离（第 10 节）

> 分片索引与维护规则见 [docs/业务规则.md](../业务规则.md)。

## 10. 知识库索引、检索与向量进程隔离

- **索引来源**：`knowledge_docs` 表包含手工文档（标题和正文均非空）、`source_type='record'`/`'module'` 的合成文档，以及资料库文件版本文档（`id='kb-file-v<version_id>'`、`source_type='file'`）、需求文档（`origin_kind='requirement'`）和独立进展文档（`origin_kind='progress'`）。原 `/api/v2/knowledge` 全量重建接口仍只遍历 `knowledge_docs`；问答索引的同步通过 `sync_qa_index`/`entity_sync`/`file_indexer` 增量构建。`entity_sync` 生成的任务/风险/事项正文含标题、类型、状态、所属模块/阶段、负责人、起止日期及详情/风险描述/结论等字段，历史进展拆为独立 `origin_kind='progress'` 文档（详见 [library-qa.md](library-qa.md) 第 12.3 节）；原 `_render_source_text` 的旧式含最近 5 条进展渲染保留给遗留路径使用。目标删除时删除对应合成文档和块。
- **增量同步**：后台线程每 5 秒跑一批（最多 500 个 outbox 事件），消费 `record.changed`、`module.changed`、`requirement.changed` 和 `library.version.changed`（`stage.changed` 仅推进游标），委托 `entity_sync` 与 `file_indexer` 处理；单类同步失败记日志并继续推进游标，避免毒丸事件卡死队列。内容 `sha256` 未变且已有块且状态为 `ready` 则跳过文本重写；实体元数据（`origin_kind/module_id/stage_id/in_qa_scope`）变更时仍更新元数据列。向量编码按 `content_sha256+model+dirty` 跳过未变块。
- **分块与代际原子切换**：分块目标 800 字（最小 80），按段落和句号切。全量构建在新 `generation` 旁路写入，通过 `integrity_check` 和块数核对后单事务切换 `active_generation` 并清理旧代际；构建失败清理新代际，旧代际持续可搜。
- **索引开关与检索关系**：默认 `index_enabled=1`、`index_paused=0`、`semantic_user_enabled=1`。停用/暂停索引后：重建接口返回 409（服务内返回 skipped），增量返回 0；恢复索引立即补跑一次增量。**检索接口不检查 `index_enabled/index_paused`**，仍搜索当前有效代际。
- **检索参数与排序**：`mode` 为 `hybrid`（默认）或 `keyword`；`limit` 默认 10、夹取 1～50。
  - 关键词侧只取当前代际 Top 30：≥3 字先 trigram 短语 MATCH，不足补最多 10 个三字词 OR，再不足用前 4 个空白分词做 `LIKE` 兜底。
  - 向量侧查询编码默认超时 3 秒，只按同维度余弦取 Top 30，**没有最低相似度阈值**，且只为前 1000 个有效块补编码。
  - 排序用 RRF `1/(60+rank)` 累加，同分按 `chunk_id` 字典序，截到 `limit`，无分数门槛。返回 `snippet`（查询词前后约 80 字）、RRF 分数、`source_ref/source_type`、`mode_used` 和 `degradation_reason`。
  - `mode=hybrid` 遇语义被用户关闭、向量未装、熔断、编码异常或无向量数据时，自动回退 BM25 并写明原因；显式 `mode=keyword` 直接关键词检索且无降级原因。
- **向量进程隔离与熔断**：主进程不 import `numpy/onnxruntime/fastembed`。未配置 `TM_BOARD2_VECTOR_PYTHON`（也未传解释器或 `worker_cmd`）时状态为 `not_installed`。worker 经 stdin/stdout JSONL 通信，环境强制 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`（不联网下载模型）；须配 `TM_BOARD2_VECTOR_MODEL_DIR` 且含 ONNX 和 `tokenizer.json`。握手超时 30 秒；编码单批最多 32 条，worker 单文本截 20000 字、token 默认截 512。向量存独立 `vectors.sqlite3`，不混入业务库文件。连续失败第 1～4 次分别退避 1/2/4/8 秒并重启进程；第 5 次进入 `circuit_open` 熔断 60 秒，期间检索降级 BM25；60 秒后下次请求半开重试，成功清零计数。

源码依据：`app/modules/knowledge/service.py`（`split_chunks`/`build_full_index`/`_render_source_text`/`run_incremental_once`/`_bm25_top30`/`search_knowledge`）、`app/modules/knowledge/entity_sync.py`、`app/modules/knowledge/file_indexer.py`、`app/modules/knowledge/infrastructure/vector_client.py`、`app/modules/knowledge/infrastructure/vector_worker.py`、`app/api/knowledge.py`、`app/modules/ai/integration.py`（`incremental_loop`）。
