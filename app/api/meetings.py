"""Local meetings, stored outside SQLite in per-environment recording directories."""
import asyncio
import re
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictBool

from app.errors import AppError
from app.modules.ai.config import public_ai_config
from app.modules.ai.gateway import AiGateway, LlmRequest, get_ai_gateway
from app.modules.ai.providers import QWEN_4B, OpenAICompatibleLocalProvider
from app.modules.meetings import enhancement, insights, service as meeting_service, strain as meeting_strain, summary_tiers
from app.modules.meetings.review import speaker_ids
from app.modules.meetings.service import load, save
from app.modules.meetings.transcript import markdown, material_text
from app.modules.workspace.queries import list_stakeholders
from app.platform.config import paths_for_db
from app.platform.db import engine
from app.platform.sandbox import ensure_writable

router = APIRouter(prefix="/api/v2/meetings")
Owner = Annotated[UUID, Header(alias="X-Meeting-Session")]


def folder(request):
    db = request.app.state.ctx.db_path
    root = paths_for_db(db).root
    return ensure_writable(root / "meetings" / db.name, root)


class NewMeeting(BaseModel):
    title: str = Field(max_length=120)


class Annotation(BaseModel):
    id: UUID | None = None
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    comment: str = Field(max_length=2000, default='')


@router.post("/session/{action}")
async def session(request: Request, owner: Owner, action: Literal["open", "close", "ping"]):
    service = request.app.state.meetings
    async with service.lock:
        if action == "open":
            await service.open(folder(request), owner)
        elif action == "close":
            if service.owner == owner:
                await service.close()
        else:
            service.check(folder(request), owner)
    return {"ok": True}


@router.post("/start")
async def start(request: Request, owner: Owner, body: NewMeeting):
    service = request.app.state.meetings
    async with service.lock:
        service.check(folder(request), owner)
        return await service.start(body.title)


class ImportAudio(NewMeeting):
    created: int | None = Field(default=None, strict=True, ge=0, le=253402271999000)
    samples: int = Field(strict=True, gt=0, le=16000 * 3600 * 4)


@router.post("/import")
async def import_audio(request: Request, owner: Owner, body: ImportAudio):
    service = request.app.state.meetings
    async with service.lock:
        service.check(folder(request), owner)
        return dict(id=service.begin_upload(body.title, body.samples, body.created))


@router.post("/{key}/upload")
async def upload_audio(request: Request, owner: Owner, key: UUID, offset: int):
    data = await request.body()
    service = request.app.state.meetings
    async with service.lock:
        service.check(folder(request), owner)
        return dict(offset=service.upload_chunk(key.hex, offset, data))


@router.post("/{key}/transcribe")
async def transcribe_audio(request: Request, owner: Owner, key: UUID, offset: int | None = None):
    service = request.app.state.meetings
    async with service.lock:
        root = folder(request)
        service.check(root, owner)
        if offset is None:
            item = load(root, key.hex)
            if service.insight_status.get((root, key.hex), {}).get('state') == 'running':
                raise AppError('busy', '请先等待本场会议分析结束', 409)
            await service.begin_transcription(item)
            return dict(offset=service.import_offset)
        return await service.transcribe_chunk(key.hex, offset)


@router.post("/{key}/audio")
async def push(request: Request, owner: Owner, key: UUID, offset: int, finish: bool = False):
    data = await request.body()
    if len(data) > 32000 or len(data) % 2 or finish != (len(data) == 0):
        raise AppError("invalid_pcm", "需要 16 kHz 单声道 PCM，每次最多 1 秒")
    service = request.app.state.meetings
    async with service.lock:
        service.check(folder(request), owner)
        return await service.feed(key.hex, offset, data)


def pending_tail(item):
    end = max(item['recognized'], max((t['end'] for t in item['turns']), default=0))
    return not item['finished'] and item['audio_state'] == 'available' and end < item['length']


def describe(service, root, item):
    current = service.current
    active = bool(service.root == root and current and current['id'] == item['id'])
    analysis = service.insight_status.get((root, item['id']), {}).get('state')
    return dict(source=item.get('source', 'live'), time_is_import=item.get('time_is_import', False),
                active=active, pending=not active and pending_tail(item),
                analysis=analysis or ('done' if item.get('insights') else 'idle'),
                recognized=item['recognized'], has_turns=bool(item['turns']))


@router.get("")
def history(request: Request):
    root = folder(request)
    service = request.app.state.meetings
    items = []
    for path in root.glob("*.json"):
        try:
            item = load(root, path.stem)
        except AppError as exc:
            if exc.code == 'missing_meeting':
                continue  # Another window removed this record during directory enumeration.
            raise
        flags = describe(service, root, item)
        if item['length'] or item.get('audio_removed') or item['turns'] or flags['active'] or item['finished']:
            row = {k: item[k] for k in ('id', 'title', 'created', 'length', 'finished', 'audio_state')}
            items.append(dict(row, **flags))
    return sorted(items, key=lambda row: -row['created'])


@router.get("/{key}")
async def detail(request: Request, key: UUID):
    root = folder(request)
    item = load(root, key.hex)
    return dict(item, **describe(request.app.state.meetings, root, item))


@router.get("/{key}/audio")
def audio(request: Request, key: UUID, download: bool = False, enhanced: bool = False):
    root, item = recorded(request, key)
    path = root / (key.hex + ('.clean.wav' if enhanced else '.wav'))
    if item['audio_state'] != 'available' or not path.is_file():
        raise AppError("no_audio", "暂无录音", 404)
    title = re.sub(r'[^\w .-]', '_', item['title'])[:48]
    if enhanced:
        title += "-降噪"
    return FileResponse(path, media_type="audio/wav",
                        filename=f"{title}-{key.hex[:8]}.wav" if download else None, headers={
        "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
    })


def local_cleanup(ctx, payload, schema):
    provider = OpenAICompatibleLocalProvider(base_url='http://127.0.0.1:11434/v1', model=QWEN_4B,
                                             use_response_format=True, temperature=0, num_ctx=8192)
    provider.native_json_schema = True
    gateway = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)
    result = gateway.complete_structured(LlmRequest(
        purpose='meeting_cleanup', prompt_version='meeting-fillers.4',
        system_prompt=enhancement.PROMPT, user_payload=payload, response_schema=schema,
        max_tokens=1024, timeout_s=180, allow_external=False), max_attempts=1)
    return result.data


def enhancement_status(service, root, item):
    key = item['id']
    return dict(**service.enhancements.get((root, key), {'state': 'idle'}),
                audio=item['audio_state'] == 'available' and (root / (key + '.clean.wav')).is_file(),
                edits=item.get('clean_text'))


@router.get("/{key}/enhancement")
async def enhancement_state(request: Request, key: UUID):
    root, item = recorded(request, key)
    return enhancement_status(request.app.state.meetings, root, item)


@router.post("/{key}/enhancement/{kind}")
async def enhance_meeting(request: Request, key: UUID, kind: Literal['audio', 'text']):
    service = request.app.state.meetings
    ctx = request.app.state.ctx
    async with service.lock:
        root, item = recorded(request, key)
        if not item['finished']:
            raise AppError('unfinished', '请先完成录制或导入转写', 409)
        if service.enhancement_task and not service.enhancement_task.done():
            raise AppError('busy', '已有会后处理任务，请等待完成后再试', 409)
        if kind == 'audio' and item['audio_state'] != 'available':
            raise AppError('no_audio', '暂无可降噪的录音', 409)
        if kind == 'text' and not item['turns']:
            raise AppError('no_turns', '暂无可处理的发言', 409)
        state = dict(state='running', kind=kind, progress=0)
        service.enhancements[root, key.hex] = state

        async def run():
            try:
                if kind == 'audio':
                    await enhancement.denoise(meeting_service.MODELS, root / (key.hex + '.wav'),
                                              root / (key.hex + '.clean.wav'), item['length'], state)
                else:
                    edits = {}
                    batches = list(enhancement.batches(item['turns']))
                    for i, (rows, context) in enumerate(batches):
                        if request.app.state.ctx is not ctx:
                            raise AppError('environment_changed', '环境已切换，已停止高级转写', 409)
                        edits.update(await asyncio.to_thread(
                            enhancement.clean_batch, rows, context,
                            lambda payload, schema: local_cleanup(ctx, payload, schema)))
                        state['progress'] = min(99, (i+1)*100//len(batches))
                    async with service.lock:
                        current = load(root, key.hex)
                        if request.app.state.ctx is not ctx or current['turns'] != item['turns']:
                            raise AppError('changed', '环境或发言已变化，请重新打开会议后重试', 409)
                        current['clean_text'] = edits
                        save(root, current)
                service.enhancements.pop((root, key.hex), None)
            except Exception as exc:
                message = ('降噪失败，请检查本机 GTCRN 模型和磁盘空间后重试' if kind == 'audio'
                           else '高级转写失败，请检查本机 Ollama、qwen3.5:4b 和 AI 设置后重试')
                if isinstance(exc, AppError) and exc.code in ('invalid_cleanup', 'changed', 'environment_changed', 'ai_not_configured'):
                    message = exc.message
                state.update(state='failed', error=message)

        service.enhancement_task = asyncio.create_task(run())
        return enhancement_status(service, root, item)


class Metadata(NewMeeting):
    note: str = Field(max_length=4000)
    revision: int = Field(ge=0)


@router.post("/{key}/metadata")
async def edit_metadata(request: Request, key: UUID, body: Metadata):
    async with request.app.state.meetings.lock:
        root, item = recorded(request, key)
        if not body.title.strip():
            raise AppError('invalid_title', '请输入会议名称')
        if body.revision != item.get('revision', 0):
            raise AppError('stale_edit', '会议资料已更新，请重新打开后编辑', 409)
        item.update(title=body.title.strip(), note=body.note.strip(), revision=body.revision + 1)
        save(root, item)
        return item


class Removal(BaseModel):
    scope: Literal['audio', 'meeting']
    discard_tail: StrictBool = False
    revision: int = Field(ge=0)


@router.post("/{key}/remove")
async def remove(request: Request, key: UUID, body: Removal):
    service = request.app.state.meetings
    if service.recovering == (folder(request), key.hex):
        raise AppError('busy', '正在补转，请稍后再删除', 409)
    async with service.lock:
        root, item = recorded(request, key)
        flags = describe(service, root, item)
        if service.enhancements.get((root, key.hex), {}).get('state') == 'running':
            raise AppError('busy', '请等待会后处理完成再删除', 409)
        if (service.root == root and service.review and service.review['key'] == key.hex
                or flags['analysis'] == 'running'):
            raise AppError('busy', '请先结束复核或等待分析完成', 409)
        if body.revision != item.get('revision', 0):
            raise AppError('stale_edit', '会议资料已更新，请重新打开后确认', 409)
        if flags['pending'] and not body.discard_tail:
            raise AppError('pending_audio', '还有未转写的录音，请先补转或确认放弃补转', 409)
        wav = root / (key.hex + '.wav')
        try:
            if item['audio_state'] == 'available':
                # Persist the duration before unlinking. A surviving WAV still takes precedence on retry.
                item.update(audio_removed=True, audio_state='removed')
                save(root, item)
            (root / (key.hex + '.clean.wav')).unlink(missing_ok=True)
            (root / (key.hex + '.clean.partial')).unlink(missing_ok=True)
            service.enhancements.pop((root, key.hex), None)
            wav.unlink(missing_ok=True)
            if body.scope == 'meeting':
                (root / (key.hex + '.json')).unlink()
                service.insight_status.pop((root, key.hex), None)
        except OSError as exc:
            raise AppError('remove_failed', '删除未完成，请检查文件权限并刷新后重试', 500) from exc
        return {'ok': True}


@router.post("/{key}/marks")
async def annotate(request: Request, key: UUID, body: Annotation):
    service = request.app.state.meetings
    async with service.lock:
        root = folder(request)
        active = service.current if root == service.root else None
        if active and active['id'] == key.hex and active.get('source') == 'import':
            raise AppError('busy', '请先暂停转写再添加标记', 409)
        item = active if active and active['id'] == key.hex else load(root, key.hex)
        if not body.start < body.end <= item['length']:
            raise AppError("invalid_interval", "标记区间超出已保存录音")
        marks = list(item['marks'])
        mark = dict(id=(body.id or uuid4()).hex, start=body.start, end=body.end, comment=body.comment)
        if body.id:
            index = next((i for i, m in enumerate(marks) if m['id'] == body.id.hex), None)
            if index is None:
                raise AppError("missing_mark", "找不到标记", 404)
            marks[index] = mark
        else:
            marks.append(mark)
        marks.sort(key=lambda m: m['start'])
        save(root, dict(item, marks=marks))
        item['marks'] = marks
        return marks


class Correction(BaseModel):
    start: int = Field(ge=0)
    speaker: int = Field(ge=0)


@router.post("/{key}/speaker")
async def correct_speaker(request: Request, key: UUID, body: Correction):
    service = request.app.state.meetings
    async with service.lock:
        root = folder(request)
        if service.root == root and service.current and service.current['id'] == key.hex:
            raise AppError("meeting_in_progress", "请先结束这场录制", 409)
        item = load(root, key.hex)
        turns = item['turns']
        turn = next((t for t in turns if t['start'] == body.start), None)
        if turn is None or body.speaker > 1 + max(speaker_ids(item), default=0):
            raise AppError("invalid_speaker", "请检查发言与说话人编号")
        if turn['speaker'] != body.speaker:
            item.pop('insights', None)
        turn.update(speaker=body.speaker, manual=True)
        save(root, item)
        return turn


def recorded(request, key):
    service = request.app.state.meetings
    root = folder(request)
    if service.root == root and service.current and service.current['id'] == key.hex:
        raise AppError("meeting_in_progress", "请先结束录制", 409)
    return root, load(root, key.hex)


class Person(BaseModel):
    name: str = Field(default='', max_length=100)
    org: str = Field(default='', max_length=160)
    role: str = Field(default='', max_length=120)
    note: str = Field(default='', max_length=1000)
    stakeholder_id: int | None = Field(default=None, gt=0)


@router.post("/{key}/people/{number}")
async def person(request: Request, key: UUID, number: int, body: Person):
    service = request.app.state.meetings
    async with service.lock:
        root, item = recorded(request, key)
        if number not in speaker_ids(item):
            raise AppError('invalid_speaker', '请先选择本场的说话人')
        profile = {k: v.strip() if isinstance(v, str) else v for k,v in body.model_dump().items()}
        if body.stakeholder_id:
            with engine.connection(request.app.state.ctx.db_path, readonly=True) as conn:
                linked = next((s for s in list_stakeholders(conn) if s['id'] == body.stakeholder_id), None)
            if not linked:
                raise AppError('missing_stakeholder', '干系人已不存在，请重新选择')
            profile['stakeholder_name'] = linked['name']
            profile['name'] = profile['name'] or linked['name']
            profile['role'] = profile['role'] or linked['role']
        item.setdefault('people', {})[str(number)] = profile
        save(root, item)
        return profile


@router.post("/{key}/review")
async def review(request: Request, owner: Owner, key: UUID):
    service = request.app.state.meetings
    async with service.lock:
        root, item = recorded(request, key)
        service.check(root, owner)
        if item['audio_state'] != 'available':
            raise AppError('no_audio', '没有可复核的录音', 409)
        return dict(id=service.start_review(item))


class Selection(BaseModel):
    starts: list[int] = Field(default_factory=list)


@router.post("/{key}/review/{job_id}/{action}")
async def review_action(request: Request, owner: Owner, key: UUID, job_id: UUID,
                        action: Literal['poll', 'apply', 'cancel'], body: Selection):
    service = request.app.state.meetings
    async with service.lock:
        root = folder(request)
        service.check(root, owner)
        job = service.review
        if not job or job['id'] != job_id.hex or job['key'] != key.hex:
            raise AppError('review_expired', '复核已失效，请重新运行', 409)
        if action == 'cancel':
            await service.cancel_review()
            return {}
        if job.get('error'):
            raise AppError('analysis_failed', job['error'], 503)
        if action == 'poll':
            return dict(progress=job['progress'], changes=job['changes'])
        root, item = recorded(request, key)
        if [(t['speaker'], t.get('manual')) for t in item['turns']] != job['original']:
            raise AppError('review_conflict', '发言归属已变化，请重新复核', 409)
        allowed = {c['start']:c['speaker'] for c in job['changes'] or [] if c['speaker']}
        chosen = set(body.starts)
        if not chosen or not chosen.issubset(allowed):
            raise AppError('invalid_selection', '只能采纳已生成的说话人建议')
        for t in item['turns']:
            if t['start'] in chosen:
                t.update(speaker=allowed[t['start']], manual=True)
        item.pop('insights', None)
        save(root, item)
        await service.cancel_review()
        return item


@router.get("/{key}/transcript")
def transcript(request: Request, key: UUID, enhanced: bool = False):
    _, item = recorded(request, key)
    title = re.sub(r'[^\w .-]', '_', item['title'])[:48]
    if enhanced:
        if 'clean_text' not in item:
            raise AppError('no_cleanup', '请先完成高级转写', 409)
        turns = []
        for turn in item['turns']:
            text = item['clean_text'].get(str(turn['start']), turn['text'])
            if text != '':
                turns.append(dict(turn, text=text))
        item = dict(item, turns=turns)
        title += '-高级转写'
    filename = quote(f"{title}-会议转录-{key.hex[:8]}.md")
    return Response(markdown(item), media_type="text/markdown", headers={
        'Cache-Control': 'no-store',
        'Content-Disposition': f"attachment; filename*=UTF-8''{filename}",
    })


class AnalysisRequest(BaseModel):
    allow_external: StrictBool = False
    model: str
    target: str
    tier: str | None = None


def analysis_target(ctx):
    config = public_ai_config(ctx.db_path)
    url = urlsplit(config['base_url'])
    return dict(model=config['model'], target=url.hostname or '', external=get_ai_gateway(ctx).external_target())


@router.get("/{key}/analysis")
async def analysis_status(request: Request, key: UUID):
    ctx = request.app.state.ctx
    root, item = recorded(request, key)
    service = request.app.state.meetings
    result = item.get('insights')
    return dict(**analysis_target(ctx),
                tiers=summary_tiers.public_tiers(ctx),
                **service.insight_status.get((root, key.hex), {'state': 'idle'}),
                result=result,
                strain=meeting_strain.compute_strain(result, insights.source(item)))


@router.post("/{key}/analysis")
async def generate_analysis(request: Request, key: UUID, body: AnalysisRequest):
    ctx = request.app.state.ctx
    service = request.app.state.meetings
    explicit_tier = body.tier is not None
    if explicit_tier:
        # Explicit tier choice: normal uses local Qwen 4B; advanced uses DeepSeek
        # V4.1 Flash with its dedicated prompt and light post-processing.
        spec = summary_tiers.resolve_tier(ctx, body.tier)
        target = summary_tiers.public_target(ctx, body.tier)
        gateway = summary_tiers.make_gateway(ctx, spec)
        run_tier = spec["tier"]
        purpose = spec["purpose"]
        prompt_version = spec["prompt_version"]
        current_target = lambda: summary_tiers.public_target(ctx, run_tier)
    else:
        # Legacy callers without a tier keep the global AI config target.
        gateway = get_ai_gateway(ctx)
        config = public_ai_config(ctx.db_path)
        if config['provider'] == 'local' and config['model'] == QWEN_4B:
            # Limit structured decoding to this meeting request; keep shared gateway settings intact.
            provider = OpenAICompatibleLocalProvider(base_url=config['base_url'], model=QWEN_4B,
                                                     use_response_format=True, temperature=0)
            provider.native_json_schema = True
            gateway = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)
        target = analysis_target(ctx)
        run_tier = 'normal'
        purpose = 'meeting_insights'
        prompt_version = insights.VERSION
        current_target = lambda: analysis_target(ctx)
    if body.model != target['model'] or body.target != target['target']:
        raise AppError('model_changed', 'AI 配置已变化，请重新打开会议并确认服务', 409)
    allow = target['external'] and body.allow_external
    async with service.lock:
        root, item = recorded(request, key)
        rows = insights.source(item)
        if not rows:
            raise AppError('no_turns', '暂无可分析的发言')
        if service.insight_task and not service.insight_task.done():
            raise AppError('analysis_busy', '已有会议正在分析，请稍后重试', 409)
        await asyncio.to_thread(gateway.preflight, allow_external=allow, purpose=purpose)
        multi_pass = bool(getattr(getattr(gateway, '_provider', None), 'multipass_capable', False))
        batch_chars = 6000 if multi_pass else 2100
        planned_requests = list(insights.plan(rows, tier=run_tier, batch_chars=batch_chars))
        # Personal self-review round was removed in meeting-15; the only extra step in
        # normal multi-pass is the optional single-context cross-batch minute review.
        minute_part_count = sum(1 for _, kinds, _ in planned_requests if kinds == insights.MINUTES)
        extra_steps = 1 if (multi_pass and run_tier == 'normal' and minute_part_count > 1) else 0
        state = dict(state='running', part=1, total=len(planned_requests) + extra_steps)
        service.insight_status[root, key.hex] = state

        def progress(part, total):
            state.update(part=part, total=total)

        def complete(system, payload, schema):
            if ctx is not request.app.state.ctx or current_target() != target:
                raise AppError('target_changed', '运行环境或 AI 配置已变化，已停止分析', 409)
            return gateway.complete_structured(LlmRequest(
                purpose=purpose, prompt_version=prompt_version,
                system_prompt=system, user_payload=payload, response_schema=schema,
                max_tokens=32768 if multi_pass else 4096,
                timeout_s=600 if multi_pass else 240,
                allow_external=allow))

        async def run():
            try:
                result = await asyncio.to_thread(
                    insights.analyze, rows, complete, progress, tier=run_tier, multi_pass=multi_pass
                )
                async with service.lock:
                    current = load(root, key.hex)
                    if insights.source(current) != rows:
                        raise AppError('changed', '发言或归属已改变，请重新分析', 409)
                    current['insights'] = result
                    save(root, current)
                    service.insight_status.pop((root, key.hex), None)
            except AppError as exc:
                state.update(state='failed', error=exc.message)
            except Exception:
                state.update(state='failed', error='分析或保存失败，请检查模型和磁盘后重试')

        service.insight_task = asyncio.create_task(run())
        return dict(state)


@router.get("/{key}/minutes")
def download_minutes(request: Request, key: UUID):
    _, item = recorded(request, key)
    if not item.get('insights'):
        raise AppError('no_minutes', '请先根据当前发言生成会议分析', 409)
    title = re.sub(r'[^\w .-]', '_', item['title'])[:48]
    filename = quote(f"{title}-会议纪要与发言分析-{key.hex[:8]}.md")
    return Response(insights.report(item), media_type='text/markdown', headers={
        'Cache-Control': 'no-store', 'Content-Disposition': f"attachment; filename*=UTF-8''{filename}",
    })


@router.get("/{key}/material")
async def meeting_material(request: Request, key: UUID):
    service = request.app.state.meetings
    async with service.lock:
        _, item = recorded(request, key)
        if not any(t['text'].strip() for t in item['turns']):
            raise AppError("no_turns", "没有可导入的发言，请先检查录音或补转尾段")
        title = re.sub(r'[^\w .-]', '_', item['title'])[:48]
        return JSONResponse({"text": material_text(item), "filename": f"{title}-会议转录-{key.hex[:8]}.txt"},
                            headers={"Cache-Control": "no-store"})


@router.post("/{key}/recover")
async def recover_tail(request: Request, key: UUID, owner: Owner):
    service = request.app.state.meetings
    async with service.lock:
        root, item = recorded(request, key)
        service.check(root, owner)
        if item.get('source') == 'import':
            raise AppError('invalid_import', '导入的录音请使用继续转写', 409)
        service.recovering = (root, key.hex)
        try:
            return await service.recover(item)
        finally:
            service.recovering = None
