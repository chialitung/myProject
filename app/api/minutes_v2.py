"""Meeting minutes v2 HTTP endpoints (isolated from v1 analysis endpoints)."""
from __future__ import annotations

import asyncio
import copy
import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, StrictBool

from app.api.meetings import recorded
from app.errors import AppError
from app.modules.ai.gateway import AiGateway, LlmRequest
from app.modules.meetings import behavior_v2 as bmod
from app.modules.meetings import minutes_v2 as gmod
from app.modules.meetings import summary_tiers
from app.modules.meetings.minutes_v2_llm import MinutesV2Cancelled, MinutesV2LocalProvider
from app.modules.meetings.service import load, save
from app.platform.config import paths_for_db

router = APIRouter(prefix="/api/v2/meetings")

MAX_DRAFTS = 30


class BehaviorOptions(BaseModel):
    target_speaker: int
    speaker_labels: dict[str, str] = Field(default_factory=dict)
    confirmed_mapping: StrictBool = False
    dimensions: list[str] = Field(default_factory=list)
    min_turn: int = Field(default=10, ge=4, le=100)
    filler_scope: Literal["both", "cn", "en"] = "both"


class GenerateBody(BaseModel):
    template: Literal["auto", "official", "quick_card", "behavior"] = "auto"
    scenario: Literal["general", "assessment", "shareholder", "supervision", "acceptance"] = "general"
    tier: Literal["normal", "advanced"] = "normal"
    model: str
    target: str
    allow_external: StrictBool = False
    strict_off_topic: StrictBool = False
    overrides: dict[str, Any] = Field(default_factory=dict)
    behavior: BehaviorOptions | None = None


class SaveDraftBody(BaseModel):
    base_revision: int = Field(ge=1)
    content: dict[str, Any] | None = None
    footer: dict[str, Any] | None = None
    reviewed: StrictBool | None = None


class DeriveBody(BaseModel):
    footer: dict[str, Any] | None = None


def _registries(app):
    if not hasattr(app.state, "minutes_v2_jobs"):
        app.state.minutes_v2_jobs = {}
    if not hasattr(app.state, "minutes_v2_tasks"):
        app.state.minutes_v2_tasks = {}
    if not hasattr(app.state, "minutes_v2_cancels"):
        app.state.minutes_v2_cancels = {}
    return app.state.minutes_v2_jobs, app.state.minutes_v2_tasks, app.state.minutes_v2_cancels


def _store(item: dict) -> dict:
    store = item.setdefault("minutes_v2", {"drafts": [], "active_id": None})
    store.setdefault("drafts", [])
    return store


def draft_quality(draft: dict) -> dict:
    if draft.get("template") == gmod.TEMPLATE_BEHAVIOR:
        return bmod.behavior_quality(bmod.behavior_markdown(draft, redact=True))
    return gmod.quality_report(draft["content"], draft.get("scenario", "general"), draft.get("footer"))


def serialize_draft(draft: dict, item: dict) -> dict:
    view = copy.deepcopy(draft)
    view["template_label"] = gmod.TEMPLATE_LABELS.get(draft.get("template"), draft.get("template"))
    view["scenario_label"] = gmod.SCENARIO_LABELS.get(draft.get("scenario", "general"), "通用会议")
    view["stale"] = draft.get("turns_hash") != gmod.turns_digest(item)
    view["quality"] = draft_quality(draft)
    return view


def _suggest_dimensions(stats: dict) -> list[str]:
    me = stats["session"]["me_metrics"] or {}
    scores = [
        ("发言比", abs(me.get("share_chars", 0.0) - 0.325)),
        ("打断", min(1.0, me.get("interrupt_given", 0) / 4.0)),
        ("冲突规避", min(1.0, me.get("hedge_per_1k", 0.0) / 8.0)),
        ("填充词", min(1.0, me.get("filler_per_1k", 0.0) / 10.0)),
        ("提问比", abs(0.275 - me.get("question_ratio", 0.0))),
        ("倾听信号", max(0.0, (3 - me.get("listen_turns", 0)) / 3.0)),
    ]
    chosen = [name for name, s in sorted(scores, key=lambda x: -x[1]) if s > 0.05][:3]
    return chosen or ["发言比", "倾听信号"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_draft_base(template: str, scenario: str, tier: str, model: str, turns_hash: str) -> dict:
    return {
        "id": uuid4().hex,
        "revision": 1,
        "template": template,
        "scenario": scenario if template != gmod.TEMPLATE_BEHAVIOR else "general",
        "tier": tier,
        "model": model,
        "generated": _utc_now(),
        "updated": _utc_now(),
        "turns_hash": turns_hash,
        "reviewed": False,
    }


def _is_fatal_job_error(exc: Exception) -> bool:
    return isinstance(exc, AppError) and exc.code in ("target_changed", "model_changed", "ai_not_configured", "external_consent_required", "budget_exceeded", "truncated")


def _compute_gov_sync(item: dict, body: GenerateBody, template: str, scenario: str, spec: dict, allow: bool, complete_factory, progress, cancel_event: threading.Event) -> dict:
    batch_chars = 6000 if body.tier == "normal" else 14000
    local_off = gmod.local_pre_offtopic_ids(item)
    groups = gmod.source_rows(item, batch_chars, exclude_ids=local_off)
    parts = len(groups)
    total_steps = parts + (1 if parts > 1 else 0)
    progress(1, total_steps, "抽取发言要点")

    part_cands = []
    offtopic_all: set[int] = set(local_off)
    rescued_total = 0
    models = set()
    rejected = 0
    skipped_batches: list[int] = []
    skipped_reasons: list[str] = []
    for i, group in enumerate(groups, 1):
        if cancel_event.is_set():
            raise MinutesV2Cancelled()
        progress(i, total_steps, "抽取发言要点")
        base_prompt = gmod.gov_prompt(scenario, i, parts)
        schema = gmod.SCHEMA_GOV
        valid_ids = {r["id"] for r in group}
        chosen_cand = None
        chosen_off: list[int] = []
        chosen_rescued = 0
        chosen_bad = 0
        fail_kind = "模型输出格式无效"
        for attempt in range(2):
            if cancel_event.is_set():
                raise MinutesV2Cancelled()
            if attempt == 0:
                prompt = base_prompt
            elif chosen_cand is not None:
                prompt = base_prompt + "\n上次你把本批几乎全部发言都标进 off_topic_ids 且正文为空。本次必须先完整提取正式议题、汇报内容、决议与待办，off_topic_ids 只列零散的试麦、调线、吃饭闲聊短句，且绝不能包含你已引用的 refs。"
            else:
                prompt = base_prompt + "\n上次输出过长或未完整闭合，本次务必精炼压缩（每个议题 content 不超过 100 字，仅保留核心要点），确保 JSON 完整。"
            try:
                response = complete_factory(prompt, {"turns": group}, schema, spec, allow, 6144)
                models.add(response.model)
                if response.finish_reason == "length":
                    fail_kind = "输出达到长度上限被截断"
                    raise ValueError("length")
                raw_off, res = gmod.filter_offtopic_ids(response.data.get("off_topic_ids"), item["turns"], valid_ids)
                cand, bad = gmod.validate_gov(response.data, valid_ids, exclude_ref_ids=local_off)
                cited = {r for k in ("topics", "resolutions", "todos") for it in cand[k] for r in (it.get("refs") or [])}
                # Turns that the model itself cited as evidence must never be excluded.
                off = [tid for tid in raw_off if tid not in cited]
                cand, bad2 = gmod.validate_gov(response.data, valid_ids, exclude_ref_ids=local_off | set(off))
                chosen_cand, chosen_off, chosen_rescued, chosen_bad = cand, off, res, bad + bad2
                has_body = bool(cand["topics"] or cand["resolutions"] or cand["todos"])
                remaining_turns = len(valid_ids - set(off))
                if not has_body and remaining_turns >= 2 and attempt == 0:
                    fail_kind = "模型误将本批正文全部判为无关"
                    continue  # retry once with stricter anti-shortcut instruction
                break
            except Exception as exc:
                if _is_fatal_job_error(exc) or isinstance(exc, MinutesV2Cancelled) or cancel_event.is_set():
                    raise
                chosen_cand = None
        if chosen_cand is None:
            skipped_batches.append(i)
            skipped_reasons.append(f"第{i}批{fail_kind}")
        elif not (chosen_cand["topics"] or chosen_cand["resolutions"] or chosen_cand["todos"]):
            skipped_batches.append(i)
            skipped_reasons.append(f"第{i}批模型未提取到正文（剔除 {len(chosen_off)} 段）")
        else:
            part_cands.append(chosen_cand)
            offtopic_all.update(chosen_off)
            rescued_total += chosen_rescued
            rejected += chosen_bad

    if not part_cands:
        raise AppError("minutes_v2_empty_batches", "各分段均未提取到有效纪要内容，未保存新稿，请重试或改用高级档", 502)

    merged = gmod.merge_candidates(part_cands)
    merge_fallback = False
    merge_note = ""
    if parts > 1:
        rule_merged = gmod.dedup_candidates_rule(merged)
        compact = gmod.compact_candidates_for_merge(rule_merged)
        compact_json = json.dumps(compact, ensure_ascii=False)
        if cancel_event.is_set():
            raise MinutesV2Cancelled()
        progress(total_steps, total_steps, "跨段合并议题与待办")
        # Only attempt LLM merge when compact candidate payload is small enough to
        # finish well inside a bounded 4096-token output budget at local 4B speed.
        if len(compact_json) <= 10000:
            candidate_ids = sorted({r for c in (compact["topics"], compact["resolutions"], compact["todos"]) for it in c for r in it.get("refs", [])})
            valid_ids = set(candidate_ids)
            try:
                response = complete_factory(
                    gmod.gov_prompt(scenario, parts, parts, merge=True),
                    {"candidates": compact},
                    gmod.SCHEMA_GOV,
                    spec,
                    allow,
                    4096,
                )
                models.add(response.model)
                cand_merge, bad = gmod.validate_gov(response.data, valid_ids, exclude_ref_ids=offtopic_all)
                if response.finish_reason == "length" or not cand_merge["topics"]:
                    raise ValueError("merge output incomplete or empty")
                rule_topics_n = len(rule_merged.get("topics") or [])
                if rule_topics_n >= 4 and len(cand_merge["topics"]) < max(2, round(rule_topics_n * 0.4)):
                    raise ValueError(f"merge over-collapsed topics: {len(cand_merge['topics'])}/{rule_topics_n}")
                merged = cand_merge
                rejected += bad
            except Exception as exc:
                if _is_fatal_job_error(exc) or isinstance(exc, MinutesV2Cancelled) or cancel_event.is_set():
                    raise
                merged = rule_merged
                merge_fallback = True
                merge_note = "跨段模型合并未完成或议题归并过度，已自动改用规则合并（各批候选议题完整保留）。"
        else:
            merged = rule_merged
            merge_fallback = True
            merge_note = "跨段候选规模较大，已直接采用规则合并去重（避免长 JSON 重写超时）。"

    if cancel_event.is_set():
        raise MinutesV2Cancelled()
    progress(total_steps, total_steps, "正在保存纪要")
    overrides = dict(body.overrides or {})
    content, footer = gmod.build_gov_content(merged, item, overrides)
    draft = _new_draft_base(template, scenario, body.tier, "、".join(sorted(models)) or spec["model"], gmod.turns_digest(item))
    notes = [n for n in (merge_note, ("部分批次未纳入合并：" + "；".join(skipped_reasons)) if skipped_reasons else "") if n]
    draft.update({
        "prompt_version": spec["prompt_version"],
        "content": content,
        "footer": footer,
        "off_topic_ids": sorted(offtopic_all),
        "provenance": {
            "method": "LLM抽取+规则校验",
            "rejected": rejected,
            "merge_fallback": merge_fallback,
            "skipped_batches": skipped_batches,
            "off_topic_rescued": rescued_total,
            "note": "；".join(notes),
        },
    })
    return draft


def _compute_behavior_sync(item: dict, body: GenerateBody, spec: dict, allow: bool, complete_factory, progress, cancel_event: threading.Event) -> dict:
    opts = body.behavior
    assert opts is not None
    speaker_numbers = sorted({int(t["speaker"]) for t in item.get("turns", [])})
    labels = bmod.normalize_labels(opts.speaker_labels, speaker_numbers)
    stats = bmod.compute_stats(item, opts.target_speaker, labels, opts.min_turn, opts.filler_scope)
    dims = [d for d in opts.dimensions if d in bmod.DIMENSIONS][:3] or _suggest_dimensions(stats)
    ev_rows, context_info = bmod.select_evidence_windows(item, opts.target_speaker, stats)
    if cancel_event.is_set():
        raise MinutesV2Cancelled()
    progress(1, 1, "统计发言并归纳行为证据")
    me = stats["session"]["me_metrics"] or {}
    metrics_brief = {
        "share_chars": me.get("share_chars"), "question_ratio": me.get("question_ratio"),
        "interrupt_given": me.get("interrupt_given"), "interrupt_received": me.get("interrupt_received"),
        "filler_per_1k": me.get("filler_per_1k"), "hedge_per_1k": me.get("hedge_per_1k"),
        "listen_turns": me.get("listen_turns"), "avg_turn_chars": me.get("avg_turn_chars"),
    }
    response = complete_factory(
        bmod.behavior_prompt(dims),
        {
            "dimensions": dims,
            "metrics_brief": metrics_brief,
            "blocks": context_info["blocks"],
            "turns": ev_rows,
        },
        bmod.SCHEMA_BEHAVIOR,
        spec,
        allow,
        6144,
    )
    validated = bmod.validate_behavior(response.data, item, opts.target_speaker, {r["id"] for r in ev_rows})
    report = bmod.build_behavior_report(item, stats, validated, {}, dims, context_info)
    draft = _new_draft_base(gmod.TEMPLATE_BEHAVIOR, "general", body.tier, response.model, gmod.turns_digest(item))
    draft.update({
        "prompt_version": spec["prompt_version"],
        "behavior": report,
        "stats": stats,
        "behavior_meta": {
            "target_speaker": opts.target_speaker,
            "speaker_labels": labels,
            "min_turn": opts.min_turn,
            "filler_scope": opts.filler_scope,
            "dimensions": dims,
        },
        "provenance": {"method": "本地确定性统计+LLM证据归纳", "rejected": 0, "note": "数值取自 stats.json，原话与时间戳由程序还原"},
    })
    return draft


@router.get("/{key}/minutes-v2")
def minutes_v2_status(request: Request, key: UUID):
    ctx = request.app.state.ctx
    root, item = recorded(request, key)
    jobs, _, _ = _registries(request.app)
    preset = gmod.preselect(item)
    names = {str(k): v for k, v in gmod.person_map(item).items()}
    speaker_options = [
        {"value": n, "label": names.get(str(n)) or ("说话人待确认" if n == 0 else f"说话人 {n}")}
        for n in sorted({int(t["speaker"]) for t in item.get("turns", [])})
    ]
    store = item.get("minutes_v2") or {}
    drafts = [serialize_draft(d, item) for d in reversed(store.get("drafts", []))]
    return {
        "tiers": summary_tiers.public_tiers(ctx),
        "templates": [{"key": k, "label": gmod.TEMPLATE_LABELS[k]} for k in gmod.TEMPLATES],
        "scenarios": [{"key": k, "label": gmod.SCENARIO_LABELS[k]} for k in gmod.SCENARIOS],
        "dimensions": list(bmod.DIMENSIONS),
        "preset": preset,
        "speaker_options": speaker_options,
        "drafts": drafts,
        "active_id": store.get("active_id") or (drafts[0]["id"] if drafts else None),
        "job": jobs.get((root, key.hex), {"state": "idle"}),
    }


@router.post("/{key}/minutes-v2/generate")
async def generate_minutes_v2(request: Request, key: UUID, body: GenerateBody):
    ctx = request.app.state.ctx
    service = request.app.state.meetings
    target_info = summary_tiers.public_target(ctx, body.tier)
    if body.model != target_info["model"] or body.target != target_info["target"]:
        raise AppError("model_changed", "AI 档位配置已变化，请刷新会议后再试", 409)
    spec = summary_tiers.resolve_tier(ctx, body.tier)
    spec["prompt_version"] = bmod.VERSION if body.template == gmod.TEMPLATE_BEHAVIOR else gmod.VERSION
    allow = target_info["external"] and body.allow_external

    jobs, tasks, cancels = _registries(request.app)
    async with service.lock:
        root, item = recorded(request, key)
        if not any(str(t.get("text") or "").strip() for t in item.get("turns", [])):
            raise AppError("no_turns", "暂无可分析的发言", 409)
        jkey = (root, key.hex)
        if jkey in tasks and not tasks[jkey].done():
            raise AppError("analysis_busy", "本场会议正在生成纪要，请稍候或先取消当前任务", 409)

        template = body.template if body.template != "auto" else gmod.preselect(item)["template"]
        if body.strict_off_topic:
            raise AppError("strict_filter_not_enabled", "严格过滤（方案 B 全量预分类）开关位置已预留、尚未开放，请使用默认方案 A 同步过滤", 422)
        spec["prompt_version"] = bmod.VERSION if template == gmod.TEMPLATE_BEHAVIOR else gmod.VERSION
        if template == gmod.TEMPLATE_BEHAVIOR:
            if body.behavior is None or not body.behavior.confirmed_mapping:
                raise AppError("mapping_unconfirmed", "请先确认说话人映射表再开始行为统计", 422)
            speaker_set = {int(t["speaker"]) for t in item["turns"]}
            if body.behavior.target_speaker not in speaker_set:
                raise AppError("invalid_speaker", "所选分析对象不在本场发言人中", 422)
        purpose = bmod.PURPOSE if template == gmod.TEMPLATE_BEHAVIOR else gmod.PURPOSE
        cancel_event = threading.Event()
        # Real local runs use the fixed-context bounded v2 provider; tests injecting
        # FakeProvider via ctx overrides keep their injected gateway.
        if body.tier == "normal" and getattr(ctx, "_ai_provider", None) is None and not getattr(ctx, "_ai_provider_overrides", None):
            local_provider = MinutesV2LocalProvider(
                base_url=spec["base_url"], model=spec["model"], num_ctx=16384, cancel_event=cancel_event,
            )
            gateway = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=local_provider)
        else:
            gateway = summary_tiers.make_gateway(ctx, spec)
        # Runs SSRF/config/consent checks synchronously before starting background work.
        await asyncio.to_thread(gateway.preflight, allow_external=allow, purpose=purpose)
        cancels[jkey] = cancel_event

        digest_before = gmod.turns_digest(item)
        parts = len(gmod.source_rows(item, 6000 if body.tier == "normal" else 14000, gmod.local_pre_offtopic_ids(item)))
        total = parts + (1 if (template != gmod.TEMPLATE_BEHAVIOR and parts > 1) else 0)
        stage = "统计发言并归纳行为证据" if template == gmod.TEMPLATE_BEHAVIOR else "抽取发言要点"
        state = {
            "state": "running", "part": 1, "total": max(1, total), "stage": stage,
            "started_at": time.time(), "template": template, "scenario": body.scenario,
        }
        jobs[jkey] = state

        def progress(part, total_steps, stage_label=""):
            state.update(part=part, total=total_steps)
            if stage_label:
                state["stage"] = stage_label

        def complete_factory(system, payload, schema, tier_spec, allow_external, max_tokens=6144):
            if ctx is not request.app.state.ctx or summary_tiers.public_target(ctx, body.tier) != target_info:
                raise AppError("target_changed", "运行环境或 AI 档位已变化，已停止生成", 409)
            if cancel_event.is_set():
                raise MinutesV2Cancelled()
            resp = gateway.complete_structured(LlmRequest(
                purpose=purpose,
                prompt_version=tier_spec["prompt_version"],
                system_prompt=system,
                user_payload=payload,
                response_schema=schema,
                max_tokens=max_tokens,
                timeout_s=300 if target_info["external"] else 300,
                allow_external=allow_external,
            ), max_attempts=1)
            return resp

        async def run():
            try:
                if template == gmod.TEMPLATE_BEHAVIOR:
                    draft = await asyncio.to_thread(
                        _compute_behavior_sync, item, body, spec, allow, complete_factory, progress, cancel_event
                    )
                else:
                    draft = await asyncio.to_thread(
                        _compute_gov_sync, item, body, template, body.scenario, spec, allow, complete_factory, progress, cancel_event
                    )
                if cancel_event.is_set():
                    raise MinutesV2Cancelled()
                async with service.lock:
                    current = load(root, key.hex)
                    if gmod.turns_digest(current) != digest_before:
                        raise AppError("changed", "发言或归属已改变，本次结果未保存，请重新生成", 409)
                    store = _store(current)
                    store["drafts"].append(draft)
                    store["drafts"] = store["drafts"][-MAX_DRAFTS:]
                    store["active_id"] = draft["id"]
                    save(root, current)
                jobs.pop(jkey, None)
            except MinutesV2Cancelled:
                jobs[jkey] = {"state": "idle", "notice": "已取消本次生成，已保存的历史稿不受影响。"}
            except AppError as exc:
                if cancel_event.is_set():
                    jobs[jkey] = {"state": "idle", "notice": "已取消本次生成，已保存的历史稿不受影响。"}
                else:
                    state.update(state="failed", error=exc.message)
            except Exception:
                if cancel_event.is_set():
                    jobs[jkey] = {"state": "idle", "notice": "已取消本次生成，已保存的历史稿不受影响。"}
                else:
                    state.update(state="failed", error="纪要生成失败，请检查模型服务与磁盘后重试")
            finally:
                cancels.pop(jkey, None)

        task = asyncio.create_task(run())
        tasks[jkey] = task
        task.add_done_callback(lambda _t: tasks.pop(jkey, None))
        return dict(state)


@router.post("/{key}/minutes-v2/cancel")
async def cancel_minutes_v2(request: Request, key: UUID):
    root, _ = recorded(request, key)
    jobs, tasks, cancels = _registries(request.app)
    jkey = (root, key.hex)
    task = tasks.get(jkey)
    ev = cancels.get(jkey)
    if task is not None and not task.done() and ev is not None:
        ev.set()
        if jkey in jobs:
            jobs[jkey]["stage"] = "正在取消当前模型调用…"
        return {"cancelling": True}
    return {"cancelling": False}


def _find_draft(store: dict, draft_id: str) -> dict:
    draft = next((d for d in store.get("drafts", []) if d.get("id") == draft_id), None)
    if draft is None:
        raise AppError("no_minutes_v2", "找不到这份纪要草稿", 404)
    return draft


@router.post("/{key}/minutes-v2/{draft_id}/save")
async def save_minutes_v2(request: Request, key: UUID, draft_id: str, body: SaveDraftBody):
    service = request.app.state.meetings
    async with service.lock:
        root, item = recorded(request, key)
        store = _store(item)
        draft = _find_draft(store, draft_id)
        if int(draft.get("revision", 1)) != int(body.base_revision):
            raise AppError("draft_conflict", "这份纪要已在其他位置修改，请刷新核对后再保存", 409)
        if draft.get("template") != gmod.TEMPLATE_BEHAVIOR and body.content is not None:
            draft["content"] = gmod.sanitize_user_content(body.content, len(item.get("turns", [])))
            if body.footer is not None:
                draft["footer"] = gmod.sanitize_footer(body.footer)
        if body.reviewed is not None:
            draft["reviewed"] = body.reviewed
        draft["revision"] = int(draft.get("revision", 1)) + 1
        draft["updated"] = _utc_now()
        save(root, item)
        return {"draft": serialize_draft(draft, item)}


@router.post("/{key}/minutes-v2/{draft_id}/derive")
async def derive_minutes_v2(request: Request, key: UUID, draft_id: str, body: DeriveBody):
    service = request.app.state.meetings
    async with service.lock:
        root, item = recorded(request, key)
        store = _store(item)
        source = _find_draft(store, draft_id)
        if source.get("template") != gmod.TEMPLATE_QUICK:
            raise AppError("invalid_derive", "仅速览卡可直接派生通用公文纪要", 422)
        footer = dict(source.get("footer") or {})
        if body.footer is not None:
            incoming = gmod.sanitize_footer(body.footer)
            for k, v in incoming.items():
                if v:
                    footer[k] = v
        draft = _new_draft_base(gmod.TEMPLATE_OFFICIAL, source.get("scenario", "general"), source.get("tier", "normal"), source.get("model", ""), source.get("turns_hash", gmod.turns_digest(item)))
        draft["prompt_version"] = source.get("prompt_version", gmod.VERSION)
        draft["off_topic_ids"] = list(source.get("off_topic_ids") or [])
        draft.update({
            "content": copy.deepcopy(source["content"]),
            "footer": gmod.sanitize_footer(footer),
            "derived_from": source["id"],
            "provenance": {"method": "速览卡派生（未调用模型）", "note": "内容逐字取自保存后的速览卡，未做二次改写", "source_generated": source.get("generated")},
        })
        store["drafts"].append(draft)
        store["drafts"] = store["drafts"][-MAX_DRAFTS:]
        store["active_id"] = draft["id"]
        save(root, item)
        return {"draft": serialize_draft(draft, item)}


def _file_response(payload: bytes | str, filename: str, media_type: str) -> Response:
    return Response(
        payload,
        media_type=media_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
    )


@router.get("/{key}/minutes-v2/{draft_id}/export/{fmt}")
def export_minutes_v2(request: Request, key: UUID, draft_id: str, fmt: str):
    _, item = recorded(request, key)
    draft = _find_draft(item.get("minutes_v2") or {}, draft_id)
    short = key.hex[:8]
    is_behavior = draft.get("template") == gmod.TEMPLATE_BEHAVIOR
    if fmt == "md":
        text = bmod.behavior_markdown(draft, redact=True) if is_behavior else gmod.draft_markdown(draft)
        suffix = "会议行为洞察报告-脱敏" if is_behavior else ("会议纪要速览卡" if draft.get("template") == gmod.TEMPLATE_QUICK else "会议纪要")
        return _file_response(text, f"{item['title'][:40]}-{suffix}-{short}.md", "text/markdown; charset=utf-8")
    if is_behavior:
        if fmt == "stats-json":
            return _file_response(bmod.redacted_stats_json(draft), f"stats-{short}.json", "application/json")
        if fmt == "mapping-json":
            _, inverse = bmod.redaction_plan(draft["behavior"])
            payload = {
                "说明": "代号到本场说话人标签的映射，请与报告分开存放，不随报告外发",
                "code_to_label": inverse,
                "金额与证件号口径": "金额按量级单向替换、证件与卡号单向遮蔽，原值不写入本映射表",
            }
            return _file_response(json.dumps(payload, ensure_ascii=False, indent=2), f"脱敏映射表-{short}.json", "application/json")
        if fmt == "html":
            return _file_response(bmod.behavior_html(draft, redact=True), f"会议行为洞察报告-脱敏-{short}.html", "text/html; charset=utf-8")
        raise AppError("invalid_format", "不支持的洞察报告导出格式", 404)
    if fmt == "docx":
        return _file_response(
            gmod.official_docx(draft),
            f"{item['title'][:40]}-会议纪要-{short}.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if fmt == "json":
        return _file_response(
            json.dumps(gmod.to_skill_card(draft["content"]), ensure_ascii=False, indent=2),
            f"纪要字段卡-{short}.json",
            "application/json",
        )
    if fmt == "todo-csv":
        return _file_response(gmod.todo_csv(draft), f"待办事项督办表-{short}.csv", "text/csv; charset=utf-8")
    raise AppError("invalid_format", "不支持的导出格式", 404)
