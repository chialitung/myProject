"""One leased local inference worker per board process. Audio is scoped to the active DB."""
import asyncio
import io
import json
import os
import struct
import sys
import time
import uuid
import wave
from pathlib import Path

from app.errors import AppError
from app.modules.meetings.review import proposals
from app.platform.sandbox import RUNTIME_DIR, ensure_private

MODELS = RUNTIME_DIR / "models" / "meeting"


def append_audio(path: Path, offset: int, data: bytes):
    # Publish an independently playable WAV after every accepted chunk.
    with path.open('r+b' if path.exists() else 'w+b') as f:
        if not offset:
            ensure_private(path)
        if max(0, f.seek(0, 2) - 44) != offset * 2:
            raise AppError("audio_offset", "音频顺序不一致，请结束并检查录音", 409)
        header = io.BytesIO()
        with wave.open(header, 'wb') as wav:
            wav.setparams((1, 2, 16000, 0, 'NONE', ''))
        size = offset * 2 + len(data)
        raw = bytearray(header.getvalue())
        struct.pack_into('<I', raw, 4, 36 + size)
        struct.pack_into('<I', raw, 40, size)
        f.seek(44 + offset * 2)
        f.write(data)
        f.seek(0)
        f.write(raw)


def save(root, item):
    path = root / (item['id'] + '.json')
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(item, ensure_ascii=False), encoding='utf8')
    ensure_private(tmp)
    tmp.replace(path)


def load(root, key):
    path = root / (key + '.json')
    if not path.is_file():
        raise AppError("missing_meeting", "找不到会议记录", 404)
    item = json.loads(path.read_text(encoding='utf8'))
    audio = path.with_suffix('.wav')
    item['length'] = max(0, (audio.stat().st_size - 44) // 2) if audio.exists() else 0
    item.setdefault('recognized', max((t['end'] for t in item['turns']), default=0))
    return item


class MeetingService:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.review = self.analysis = None
        self.deadline = 0.0
        self.insight_task = None
        self.insight_status = {}
        self.worker = self.owner = self.root = self.current = self.timer = None

    async def cancel_review(self):
        task, self.analysis = self.analysis, None
        self.review = None
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def start_review(self, item):
        if self.current or (self.analysis and not self.analysis.done()):
            raise AppError("busy", "请先结束当前录制或复核", 409)
        if not item['length'] or not item['turns']:
            raise AppError("empty", "没有可复核的发言")
        job = dict(id=uuid.uuid4().hex, key=item['id'], progress=0, changes=None,
                   original=[(t['speaker'], t.get('manual')) for t in item['turns']])
        self.review = job
        self.analysis = asyncio.create_task(self.analyze(item, job, self.root))
        return job['id']

    async def analyze(self, item, job, root):
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-B', str(Path(__file__).with_name('diarize.py')),
                str(root / (item['id'] + '.wav')), cwd=MODELS,
                env={**os.environ, 'PYTHONPATH': str(MODELS / 'lib'), 'OPENBLAS_NUM_THREADS': '1'},
                stdout=asyncio.subprocess.PIPE)
            segments = []
            async with asyncio.timeout(3600):
                async for line in proc.stdout:
                    offset, rows = json.loads(line)
                    segments.extend(rows)
                    job['progress'] = min(99, round(100*offset/item['length']))
                if await proc.wait():
                    raise ValueError('diarization failed')
            job.update(progress=100, changes=proposals(item, segments))
        except (OSError, TimeoutError, ValueError):
            job['error'] = '复核失败，请检查录音和本机分段模型后重试'
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()

    async def close(self):
        await self.cancel_review()
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.owner = self.current = self.root = None
        proc, self.worker = self.worker, None
        if proc:
            if proc.stdin:
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=0.5)
            except TimeoutError:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()

    async def expire(self):
        async with self.lock:
            remaining = self.deadline - time.monotonic()
            if self.worker is None:
                return
            if remaining <= 0:
                await self.close()
            else:
                # A timer can fire early, or a newer heartbeat may have won the lock.
                self.schedule_expiry(remaining)

    def touch(self):
        self.deadline = time.monotonic() + 90
        self.schedule_expiry(90)

    def schedule_expiry(self, seconds):
        if self.timer:
            self.timer.cancel()
        loop = asyncio.get_running_loop()
        self.timer = loop.call_later(seconds, lambda: loop.create_task(self.expire()))

    def check(self, root, owner):
        if self.root != root or self.owner != owner or not self.worker or self.worker.returncode is not None:
            raise AppError("meeting_expired", "录制页连接已断开，请重新加载模型", 409)
        self.touch()

    async def exchange(self, data=None):
        try:
            async with asyncio.timeout(20):
                if data is not None:
                    size = -1 if data == 'reset' else len(data)
                    self.worker.stdin.write(struct.pack('<i', size) + (data if size >= 0 else b''))
                    await self.worker.stdin.drain()
                return json.loads(await self.worker.stdout.readline())
        except (ValueError, OSError, TimeoutError, asyncio.CancelledError) as exc:
            await self.close()
            raise AppError("meeting_worker", "语音模型不可用，请检查本机模型文件并重试", 503) from exc

    async def open(self, root, owner):
        if self.worker and self.worker.returncode is None and time.monotonic() < self.deadline:
            if self.owner != owner or self.root != root:
                raise AppError("meeting_busy", "另一页面正在使用语音模型，请先关闭该页面", 409)
            self.touch()
            return
        await self.close()
        if not (MODELS / "speaker.onnx").is_file():
            raise AppError("missing_models", "未安装本机会议模型，请先运行 scripts/prepare_meeting.sh", 503)
        self.worker = await asyncio.create_subprocess_exec(
            sys.executable, '-B', str(Path(__file__).with_name('worker.py')),
            cwd=MODELS, env={**os.environ, 'PYTHONPATH': str(MODELS / 'lib'), 'OPENBLAS_NUM_THREADS': '1'},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        self.root, self.owner = root, owner
        self.touch()
        await self.exchange()

    async def start(self, title):
        await self.cancel_review()
        if self.current:
            raise AppError("already_recording", "已有录制中的会议", 409)
        await self.exchange('reset')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        ensure_private(self.root, is_dir=True)
        item = dict(id=uuid.uuid4().hex, title=title.strip() or '未命名会议',
                    created=int(time.time()*1000), length=0, recognized=0, turns=[], marks=[], finished=False)
        save(self.root, item)
        self.current = item
        return item

    async def feed(self, key, offset, data):
        item = self.current
        if not item or item['id'] != key or offset != item['length']:
            raise AppError("audio_offset", "录音位置不一致，请检查已保存的音频", 409)
        if data:
            append_audio(self.root / (key + '.wav'), offset, data)
            item['length'] += len(data) // 2
        turn = await self.exchange(data)
        if turn['final'] and turn['text']:
            item['turns'].append(turn)
        if not data:
            item['finished'] = True
            await self.exchange('reset')
        if turn['final']:
            item['recognized'] = turn['end']
            save(self.root, item)
        if not data:
            self.current = None
        return turn

    async def recover(self, item):
        # A WAV block can reach disk before the worker acknowledges an endpoint.
        if self.current or (self.analysis and not self.analysis.done()):
            raise AppError('busy', '请先结束当前录制或复核', 409)
        offset = max(item['recognized'], max((t['end'] for t in item['turns']), default=0))
        if item['finished'] or offset >= item['length']:
            return item
        path = self.root / (item['id'] + '.wav')
        await self.exchange('reset')
        with path.open('rb') as audio:
            audio.seek(44 + offset * 2)
            while True:
                data = audio.read(12800)
                turn = await self.exchange(data)
                if turn['final'] and turn['text']:
                    # A fresh recognizer cannot reuse speaker identities from the old process.
                    item['turns'].append(dict(turn, speaker=0, start=offset+turn['start'], end=offset+turn['end']))
                    item.pop('insights', None)
                if not data:
                    break
        await self.exchange('reset')
        item['recognized'] = item['length']
        save(self.root, item)
        return item
