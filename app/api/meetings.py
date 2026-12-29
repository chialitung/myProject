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
from app.modules.meetings import insights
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


@router.post("/{key}/audio")
async def push(request: Request, owner: Owner, key: UUID, offset: int, finish: bool = False):
    data = await request.body()
    if len(data) > 32000 or len(data) % 2 or finish != (len(data) == 0):
        raise AppError("invalid_pcm", "需要 16 kHz 单声道 PCM，每次最多 1 秒")
    service = request.app.state.meetings
    async with service.lock:
        service.check(folder(request), owner)
        return await service.feed(key.hex, offset, data)


@router.get("")
def history(request: Request):
    root = folder(request)
    items = []
    for path in root.glob("*.json"):
        item = load(root, path.stem)
        if item['length']:
            items.append({k: item[k] for k in ('id', 'title', 'created', 'length', 'finished')})
    return sorted(items, key=lambda row: -row['created'])


@router.get("/{key}")
def detail(request: Request, key: UUID):
    return load(folder(request), key.hex)


@router.get("/{key}/audio")
def audio(request: Request, key: UUID):
    path = folder(request) / (key.hex + '.wav')
    if not path.is_file():
        raise AppError("no_audio", "暂无录音", 404)
    return FileResponse(path, media_type="audio/wav", headers={
        "Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin",
    })


@router.post("/{key}/marks")
async def annotate(request: Request, key: UUID, body: Annotation):
    service = request.app.state.meetings
    async with service.lock:
        root = folder(request)
        active = service.current if root == service.root else None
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
def transcript(request: Request, key: UUID):
    _, item = recorded(request, key)
    title = re.sub(r'[^\w .-]', '_', item['title'])[:48]
    filename = quote(f"{title}-会议转录-{key.hex[:8]}.md")
    return Response(markdown(item), media_type="text/markdown", headers={
        'Cache-Control': 'no-store',
        'Content-Disposition': f"attachment; filename*=UTF-8''{filename}",
    })


class AnalysisRequest(BaseModel):
    allow_external: StrictBool = False
    model: str
    target: str


def analysis_target(ctx):
    config = public_ai_config(ctx.db_path)
    url = urlsplit(config['base_url'])
    return dict(model=config['model'], target=url.hostname or '', external=get_ai_gateway(ctx).external_target())


@router.get("/{key}/analysis")
async def analysis_status(request: Request, key: UUID):
    root, item = recorded(request, key)
    service = request.app.state.meetings
    return dict(**analysis_target(request.app.state.ctx),
                **service.insight_status.get((root, key.hex), {'state': 'idle'}),
                result=item.get('insights'))


@router.post("/{key}/analysis")
async def generate_analysis(request: Request, key: UUID, body: AnalysisRequest):
    ctx = request.app.state.ctx
    service = request.app.state.meetings
    gateway = get_ai_gateway(ctx)
    config = public_ai_config(ctx.db_path)
    if config['provider'] == 'local' and config['model'] == QWEN_4B:
        # Limit structured decoding to this meeting request; keep shared gateway settings intact.
        provider = OpenAICompatibleLocalProvider(base_url=config['base_url'], model=QWEN_4B,
                                                 use_response_format=True, temperature=0)
        provider.native_json_schema = True
        gateway = AiGateway(ctx.db_path, paths_for_db(ctx.db_path).config_dir, provider=provider)
    target = analysis_target(ctx)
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
        await asyncio.to_thread(gateway.preflight, allow_external=allow, purpose='meeting_insights')
        state = dict(state='running', part=1, total=len(list(insights.plan(rows))))
        service.insight_status[root, key.hex] = state

        def progress(part, total):
            state.update(part=part, total=total)

        def complete(system, payload, schema):
            if ctx is not request.app.state.ctx or analysis_target(ctx) != target:
                raise AppError('target_changed', '运行环境或 AI 配置已变化，已停止分析', 409)
            return gateway.complete_structured(LlmRequest(
                purpose='meeting_insights', prompt_version=insights.VERSION,
                system_prompt=system, user_payload=payload, response_schema=schema,
                max_tokens=4096, timeout_s=240, allow_external=allow))

        async def run():
            try:
                result = await asyncio.to_thread(insights.analyze, rows, complete, progress)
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
        return await service.recover(item)
