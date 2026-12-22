"""Local, explicit consent per batch. Drafts are opt-in and outside exports."""

import json
import os
import re
import threading
import time
from uuid import uuid4

from fastapi import Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app import ai_analysis, ai_material, ai_retrieval
from app.ai_analysis import CANDIDATE_PROMPT_VERSION, CANDIDATE_VERSION, VERSION, Batch
from app.ai_save import history, review, save
from app.ai_sources import epoch, lineage, records
from app.db import extract
from app.domain.checks import BoardError, check, decode, dump


def identifier(value):
    check(isinstance(value, str) and re.fullmatch("[a-zA-Z0-9_-]{1,48}", value), "编号", "编号无效")
    return value


def retain(path, b, full):
    data = {
        k: getattr(b, k)
        for k in (
            "results",
            "local_facts",
            "matches",
            "reviews",
            "receipts",
            "version",
            "meta",
            "rejected",
            "steps",
            "total",
            "done",
            "calls",
            "tokens",
            "fact_status",
            "coverage",
            "phase",
            "state",
            "token_budget",
            "summary_reserve",
            "output_limit",
            "used_tokens",
            "unsettled_tokens",
            "attempts",
            "expansions",
            "judgments",
            "assess_results",
            "budget",
            "cache",
            "cache_tokens",
            "cache_meta",
            "partial",
            "partial_final",
            "pause_reason",
            "budget_paused",
            "expansion_preview",
            "automatic", "result_version", "cluster_error", "failures", "atoms", "error", "stage_seconds",
            "verified_subset",
        )
        if hasattr(b, k)
    }
    data["format"] = "m3-1"
    data["prompt"] = VERSION
    data["candidatePrompt"] = CANDIDATE_PROMPT_VERSION
    data["candidateVersion"] = CANDIDATE_VERSION
    data["model"] = getattr(b.config, "model", "")
    data["retrievalVersion"] = ai_retrieval.RETRIEVAL_VERSION
    data["retrievalGeneration"] = (b.retrieval or {}).get("generation")
    data["candidatePreview"] = b.candidate_preview
    if b.candidate and full:
        data["retrieval"] = b.retrieval
    data["args"] = b.args.model_dump()
    if not full:
        data["args"]["text"] = ""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    check(not path.parent.is_symlink(), "暂存", "目录不能是链接")
    temp = path.with_suffix("." + uuid4().hex)
    try:
        with open(
            os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf8"
        ) as stream:
            stream.write(dump(data))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def restore(store, path):
    check(
        not path.parent.is_symlink() and path.is_file() and not path.is_symlink(), "暂存", "找不到批次"
    )
    saved = json.loads(path.read_text(encoding="utf8"))
    check(
        saved.get("prompt") in (VERSION, "review-3", "review-2"),
        "暂存",
        "批次格式已变化，请重新分析",
    )
    format_version = saved.get("format", "")
    check(not format_version or format_version == "m3-1", "暂存", "批次格式已变化，请重新分析")
    args = saved.pop("args")
    original = args.get("text", "")
    if args.get("mode") == "material" and (
        saved.get("review_mode", args.get("reviewMode")) != "deep"
        or any(item.get("executed") for item in saved.get("escalations", {}).values())
    ):
        # Recover the input only. Previous evidence and consent cannot be reused.
        return {
            "restartMaterial": {key: args.get(key, "") for key in ("source", "day", "text")},
            "receipts": saved.get("receipts", {}),
        }
    try:
        from app import knowledge_index

        knowledge_index.ensure_fresh(store)
    except Exception:  # noqa: BLE001 - index maintenance never blocks restore
        pass
    b = Batch(store, {**args, "text": original or "仅留摘录"})
    source_changed = (
        b.meta["epoch"] != saved["meta"]["epoch"]
        or b.meta["versions"] != saved["meta"]["versions"]
    )
    if source_changed and not format_version:
        raise BoardError("暂存", "来源版本变化，请重新分析", 409)
    if not original:
        b.parts = []
        b.args.text = ""
    for k in (
        "results",
        "local_facts",
        "matches",
        "reviews",
        "receipts",
        "version",
        "meta",
        "steps",
        "total",
        "done",
        "calls",
        "tokens",
    ):
        setattr(b, k, saved[k])
    for k in (
        "fact_status",
        "coverage",
        "phase",
        "token_budget",
        "summary_reserve",
        "output_limit",
        "used_tokens",
        "unsettled_tokens",
        "attempts",
        "expansions",
        "judgments",
        "assess_results",
        "budget",
        "partial",
        "partial_final",
        "automatic", "result_version", "cluster_error", "failures", "atoms", "error", "stage_seconds",
        "verified_subset",
    ):
        if k in saved:
            setattr(b, k, saved[k])
    b.cache = saved.get("cache", {}) if isinstance(saved.get("cache"), dict) else {}
    b.cache_tokens = saved.get("cache_tokens", {}) if isinstance(saved.get("cache_tokens"), dict) else {}
    b.cache_meta = saved.get("cache_meta", {}) if isinstance(saved.get("cache_meta"), dict) else {}
    b.pause_reason = saved.get("pause_reason", {}) if isinstance(saved.get("pause_reason"), dict) else {}
    b.budget_paused = bool(saved.get("budget_paused", False))
    b.expansion_preview = saved.get("expansion_preview")
    b.rejected = saved.get("rejected", {})
    b.facts = b.local_facts
    if b.automatic:
        b.result_version = uuid4().hex
    if b.candidate:
        for uid, entry in b.reviews.items():
            if uid not in b.receipts:
                entry.update(status="pending", token=uuid4().hex)
    b.candidate_preview = saved.get("candidatePreview")
    b.retrieval = saved.get("retrieval") or {}
    saved_state = saved.get("state", "ready")
    b.state = saved_state if saved_state in ("ready", "incomplete", "cancelled", "candidates_preview") else "incomplete"
    b.phase = saved.get("phase", "ready")
    # Restored batches never inherit outbound consent. Completed results stay readable;
    # intermediate candidate batches require re-verification and a new consent.
    if b.candidate:
        stale = []
        if source_changed:
            stale.append("来源")
        if saved.get("candidatePrompt") != CANDIDATE_PROMPT_VERSION:
            stale.append("提示词")
        if saved.get("retrievalVersion") != ai_retrieval.RETRIEVAL_VERSION:
            stale.append("检索策略")
        if saved.get("model") and saved.get("model") != getattr(b.config, "model", ""):
            stale.append("模型")
        if saved.get("retrievalGeneration") is not None and b.retrieval:
            try:
                status = ai_retrieval.index_status(store, build_missing=False)
                if status.get("generation") != saved.get("retrievalGeneration"):
                    stale.append("索引代次")
            except Exception:  # noqa: BLE001
                stale.append("索引")
        if stale:
            b.state = "incomplete"
            b.error = "暂存来源或配置已变化（" + "、".join(stale) + "），请重新核对或分析"
            b.pause_reason = {"reason": "stale_draft", "message": b.error}
        elif not original and b.state in ("candidates_preview",):
            b.state = "incomplete"
            b.error = "暂存仅保留摘录，缺少原文，无法继续提取或核对；已完成回执仍可查看"
            b.pause_reason = {"reason": "excerpt_only", "message": b.error}
        elif b.state == "candidates_preview" and not b.retrieval:
            b.state = "incomplete"
            b.error = "暂存未保留完整检索证据，请重新分析"
            b.pause_reason = {"reason": "excerpt_only", "message": b.error}
        if b.state == "candidates_preview" and b.candidate_preview:
            # Expired previews require a fresh local preview; never reuse old consent.
            if time.time() > float(b.candidate_preview.get("expiresAt") or 0):
                b.state = "incomplete"
                b.error = "候选预览已过期，请重新预览并核对"
                b.pause_reason = {"reason": "preview_expired", "message": b.error}
        if b.expansion_preview and time.time() > float(b.expansion_preview.get("expiresAt") or 0):
            b.expansion_preview = None
    elif saved_state == "ready":
        b.state = "ready"
    if source_changed and format_version and not b.candidate:
        b.state = "incomplete"
        b.error = "暂存来源已变化，请重新核对或分析"
        b.pause_reason = {"reason": "stale_draft", "message": b.error}
    return b

def install(app, prefix, store, read_body):
    sessions = {}
    mutex = threading.Lock()
    folder = store.path.with_name(store.path.name + ".reviews")

    def cancel_analysis():
        with mutex:
            for batch in sessions.values():
                batch.stop.set()
            sessions.clear()

    app.state.cancel_analysis = cancel_analysis

    def submit_task(name, target, uid, cancel):
        runner = getattr(app.state, "background", None)
        if runner is not None:
            runner.submit(
                name,
                target,
                kind="ai",
                key=f"ai:{uid}",
                cancel=cancel,
            )
            return
        threading.Thread(target=target, daemon=True).start()

    def process(action, body):
        if action == "history":
            with store.transaction() as c:
                return {"items": list(history(c, lineage(c)))}
        if action == "context":
            status = ai_retrieval._summary(ai_retrieval.index_status(store, build_missing=False))
            cfg = ai_analysis.get_config()
            return {
                "environment": status.get("environment", ""),
                "defaultMode": "deep",
                "modes": [
                    {"value": "deep", "label": "深度核查", "default": True},
                ],
                "index": status,
                "model": cfg.model,
                "enabled": bool(cfg.enabled and cfg.api_key),
                "budgetDefaults": {
                    "budget": 100,
                    "tokenBudget": 200000,
                    "summaryReserve": 2000,
                    "outputLimit": 8192,
                },
            }
        check(not folder.is_symlink(), "暂存", "目录不能是链接")
        if action == "drafts":
            return {"ids": [p.stem for p in folder.glob("*.json")]}
        uid = uuid4().hex if action == "preview" else identifier(body.get("id"))
        path = folder / (uid + ".json")
        with mutex:
            for key, b in list(sessions.items()):
                if b.state != "running" and time.monotonic() - b.touched > 7200:
                    sessions.pop(key)
            if action in ("preview", "restore"):
                check(len(sessions) < 24, "会话", "待处理批次过多，请关闭旧批次")
                b = Batch(store, body) if action == "preview" else restore(store, path)
                if isinstance(b, dict):
                    return b
                b.batch_id = uid
                if uid in sessions:
                    sessions[uid].stop.set()
                sessions[uid] = b
                return dict(id=uid, **b.view(True))
            if action == "delete":
                path.unlink(missing_ok=True)
                if uid in sessions:
                    sessions.pop(uid).stop.set()
                return {"ok": True}
            b = sessions.get(uid)
            check(b, "会话", "批次已失效，请重新预览或恢复")
            b.touched = time.monotonic()
            if action == "close":
                sessions.pop(uid).stop.set()
                return {"ok": True}
        with b.lock:
            if action == "status":
                return b.view()
            if action == "cancel":
                b.stop.set()
                return b.view()
            check(body.get("version") == b.version, "版本", "批次已变化")
            if action == "use-valid":
                check(not b.automatic, "分析", "自动分析请使用补查")
                b.use_valid()
                return b.view()
            if b.automatic and action in ("review", "save", "retry", "recluster", "refresh"):
                check(b.pause_reason.get("reason") != "stale_draft", "暂存", "材料或配置已变化，请重新分析")
                check(body.get("resultVersion") == b.result_version, "版本", "结果已更新，请重新选择")
            if b.automatic:
                check(action not in ("start-review", "expand", "expand-review", "use-valid"),
                      "分析", "请使用自动分析的补查或重新聚类")
            if action in ("retry", "recluster"):
                check(b.automatic and b.state in ("incomplete", "ready", "cancelled")
                      and body.get("consent") is True, "授权", "请核准本次重试")
                check(b.config == ai_analysis.get_config(), "模型", "配置变化，请重新分析")
                index = ai_retrieval.index_status(store)
                check(index.get("enabled") and index.get("state") == "complete", "知识索引", "请先恢复知识索引")
                check(action != "recluster" or b.cluster_error, "聚类", "没有需要重试的聚类")
                check(action != "retry" or b.state != "ready", "核查", "本批已经核查")
                if "budget" in body:
                    b.configure_budget(body)
                previous = b.state
                b.stop.clear()
                b.state = "running"
                b.phase = "clustering" if action == "recluster" else "retrieving"
                try:
                    submit_task(f"analysis:{uid}:{action}", lambda: ai_material.run(b, action), uid, b.stop.set)
                except BoardError:
                    b.state = previous
                    raise
                return b.view()
            if action == "start":
                check(not b.automatic, "任务", "请使用补查或重新聚类")
                check(
                    b.state in ("preview", "incomplete", "cancelled") and body.get("consent") is True,
                    "外发",
                    "须先核准本次外发",
                )
                if b.candidate:
                    index = ai_retrieval.index_status(store)
                    check(
                        index.get("enabled") and index.get("state") == "complete",
                        "知识索引",
                        "深度核查需要完整的知识索引，请在配置中心的数据管理中检查索引后重试。",
                    )
                b.configure_budget(body)
                check(
                    b.config.enabled and b.config.api_key, "DeepSeek", "请先在设置中启用模型并配置密钥"
                )
                previous = (b.state, b.phase, b.error, b.pause_reason.copy())
                b.state = "running"
                b.error = ""
                b.pause_reason = {}
                b.stop.clear()
                target = b.run_extract if b.candidate else b.run
                if b.candidate and body.get("automatic") is True:
                    b.automatic = True

                    def target():
                        ai_material.run(b, "start")
                if b.candidate:
                    b.phase = "extracting"
                try:
                    submit_task(f"analysis:{uid}:start", target, uid, b.stop.set)
                except BoardError:
                    b.automatic = False
                    b.state, b.phase, b.error, b.pause_reason = previous
                    raise
                return b.view()
            if action == "start-review":
                check(b.candidate, "核查方式", "仅AI资料录入支持候选复核")
                check(
                    b.state in ("candidates_preview", "incomplete", "cancelled")
                    and body.get("consent") is True,
                    "外发",
                    "须先核准候选复核外发",
                )
                check(
                    b.candidate_preview
                    and b.candidate_preview.get("status") == "ready"
                    and body.get("previewVersion") == b.candidate_preview.get("version"),
                    "授权",
                    "候选预览已变化，请重新预览",
                )
                b.configure_budget(body)
                check(
                    b.config.enabled and b.config.api_key, "DeepSeek", "请先在设置中启用模型并配置密钥"
                )
                previous = (b.state, b.phase, b.error, b.pause_reason.copy())
                b.state = "running"
                b.phase = "reviewing"
                b.error = ""
                b.pause_reason = {}
                b.stop.clear()
                try:
                    submit_task(f"analysis:{uid}:review", b.run_review, uid, b.stop.set)
                except BoardError:
                    b.state, b.phase, b.error, b.pause_reason = previous
                    raise
                return b.view()
            if action == "expand":
                check(
                    b.candidate and b.state in ("ready", "incomplete"),
                    "深查",
                    "请先完成本轮候选复核，再对单条事实深查",
                )
                fid = body.get("fact") or body.get("uid")
                check(isinstance(fid, str) and re.fullmatch(r"F\d{1,6}", fid), "事实", "事实编号无效")
                b.deepen_fact(fid)
                return b.view()
            if action == "expand-review":
                check(b.candidate and b.expansion_preview, "深查", "请先生成深查预览")
                check(b.state in ("ready", "incomplete"), "批次", "请先完成本轮候选复核")
                check(body.get("consent") is True, "外发", "须先核准深查新增证据外发")
                check(
                    body.get("expansionVersion") == b.expansion_preview.get("version"),
                    "授权",
                    "深查预览已变化，请重新请求",
                )
                b.configure_budget(body)
                check(
                    b.config.enabled and b.config.api_key, "DeepSeek", "请先在设置中启用模型并配置密钥"
                )
                fid = b.expansion_preview["fact_id"]
                version = body.get("expansionVersion")
                previous = (b.state, b.phase, b.error, b.pause_reason.copy())
                b.state = "running"
                b.phase = "expanding"
                b.error = ""
                b.pause_reason = {}
                b.stop.clear()
                try:
                    submit_task(
                        f"analysis:{uid}:expand:{fid}",
                        lambda: b.run_expansion(fid, version),
                        uid,
                        b.stop.set,
                    )
                except BoardError:
                    b.state, b.phase, b.error, b.pause_reason = previous
                    raise
                return b.view()
            if action == "retain":
                check(b.mode == "material", "暂存", "仅材料分析可暂存")
                check(b.state != "running", "暂存", "请等待分析完成")
                retain(path, b, body.get("full") is True)
                return {"ok": True}
            verified_partial = (
                b.state == "incomplete" and b.mode == "material" and b.candidate and b.verified_subset
            )
            check(
                (b.state == "ready" or verified_partial) and b.mode == "material",
                "批次",
                "仅完整材料分析或已核对的独立子集可保存",
            )
            if action == "refresh":
                item = identifier(body.get("uid"))
                entry = b.reviews.get(item)
                check(entry and item not in b.receipts, "记录", "无可重新核对的记录")
                choice = entry["choice"]
                target = choice["target"]
                with store.transaction() as c:
                    check(epoch(c, store) == b.meta["epoch"], "项目", "项目已替换，请重新分析")
                    row = dict(records(extract(c)[0])).get(target)
                check(row and choice["action"] == "update", "记录", "请重新分析")
                base = {
                    k: row.get(k)
                    for k in (
                        "title",
                        "stageId",
                        "moduleId",
                        "status",
                        "description",
                        "version",
                        "type",
                        choice["field"],
                    )
                }
                b.bases[item] = {(target, choice["field"]): base}
                entry["status"] = "pending"
                return {"current": base}
            if action == "review":
                return review(b, identifier(body.get("uid")), body)
            if action == "save":
                identifier(body.get("key"))
                return save(store, b, body)
        raise BoardError("action", "未知操作")

    @app.post(prefix + "/analysis/{action}")
    async def handle(action: str, request: Request):
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise BoardError("local_only", "请在本机使用", 403)
        try:
            return await run_in_threadpool(process, action, decode(await read_body(request)))
        except (KeyError, TypeError, ValidationError, ValueError):
            raise BoardError("format", "输入格式或类型无效，请核对必填项和长度") from None
