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
from app.modules.meetings.review import proposals, speaker_ids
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
    try:
        item = json.loads(path.read_text(encoding='utf8'))
    except FileNotFoundError as exc:
        raise AppError("missing_meeting", "找不到会议记录", 404) from exc
    audio = path.with_suffix('.wav')
    try:
        samples = max(0, (audio.stat().st_size - 44) // 2)
    except FileNotFoundError:
        samples = 0
    if samples:
        item['length'] = samples
    else:
        item.setdefault('length', max((row['end'] for row in item['turns'] + item['marks']), default=0))
    item['audio_state'] = 'available' if samples else ('removed' if item.get('audio_removed') else 'missing')
    item.setdefault('recognized', max((t['end'] for t in item['turns']), default=0))
    return item


class MeetingService:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.review = self.analysis = None
        self.deadline = 0.0
        self.enhancement_task = None
        self.enhancements = {}
        self.insight_task = None
        self.insight_status = {}
        self.recovering = None
        self.upload = None
        self.import_base = self.import_offset = self.speaker_base = 0
        self.worker = self.owner = self.root = self.current = self.timer = None

    async def cancel_review(self):
        task, self.analysis = self.analysis, None
        self.review = None
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def start_review(self, item):
        if self.current or self.upload or (self.analysis and not self.analysis.done()):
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
        if self.upload:
            (self.root / (self.upload['id'] + '.upload')).unlink(missing_ok=True)
            self.upload = None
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
        if self.current or self.upload:
            raise AppError("already_recording", "已有录制中的会议", 409)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        ensure_private(self.root, is_dir=True)
        item = dict(id=uuid.uuid4().hex, title=title.strip() or '未命名会议',
                    created=int(time.time()*1000), length=0, recognized=0, turns=[], marks=[], finished=False)
        await self.exchange('reset')
        save(self.root, item)
        self.current = item
        return item

    async def feed(self, key, offset, data):
        item = self.current
        if item and item.get('source') == 'import':
            raise AppError('import_active', '导入的音频不能追加录音', 409)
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
        if turn['final'] or not data:
            item['recognized'] = turn['end']
            save(self.root, item)
        if not data:
            self.current = None
        return turn

    def check_import_idle(self):
        if self.current or self.upload or self.review:
            raise AppError('busy', '请先结束当前录制、导入或复核', 409)

    def begin_upload(self, title, length, created):
        self.check_import_idle()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        ensure_private(self.root, is_dir=True)
        self.upload = dict(id=uuid.uuid4().hex, title=title.strip() or '未命名会议',
                           length=length, offset=0, created=created)
        return self.upload['id']

    def upload_chunk(self, key, offset, data):
        job = self.upload
        if not job or job['id'] != key or job['offset'] != offset:
            raise AppError('audio_offset', '上传位置不一致，请重新选择录音', 409)
        end = offset + len(data) // 2
        if not data or len(data) % 2 or len(data) > 4 * 1024**2 or end > job['length']:
            raise AppError('invalid_pcm', '音频分块无效或超过声明时长')
        partial = self.root / (key + '.upload')
        append_audio(partial, offset, data)
        job['offset'] = end
        if end == job['length']:
            # Publish only complete audio. Transcription may subsequently be paused.
            wav = partial.with_suffix('.wav')
            partial.replace(wav)
            try:
                save(self.root, dict(id=key, title=job['title'],
                                     created=job['created'] if job['created'] is not None else int(time.time()*1000),
                                     time_is_import=job['created'] is None,
                                     source='import', length=end, recognized=0, turns=[], marks=[], finished=False))
            except OSError:
                wav.unlink(missing_ok=True)
                raise
            self.upload = None
        return end

    async def begin_transcription(self, item):
        self.check_import_idle()
        if item.get('source') != 'import' or item['finished'] or item['audio_state'] != 'available':
            raise AppError('invalid_import', '该会议没有可继续转写的导入音频', 409)
        await self.exchange('reset')
        self.import_base = self.import_offset = item['recognized']
        # A new recognizer cannot link its voice embeddings to a previous session.
        self.speaker_base = max(speaker_ids(item), default=0)
        self.current = item

    async def transcribe_chunk(self, key, offset):
        item = self.current
        if (not item or item['id'] != key or item.get('source') != 'import'
                or offset != self.import_offset):
            raise AppError('import_offset', '转写位置已变化，请重新打开会议继续', 409)
        before = len(item['turns'])
        confirmed = item['recognized']
        with (self.root / (key + '.wav')).open('rb') as f:
            f.seek(44 + offset * 2)
            # Bound each request so progress, cancellation and heartbeats remain responsive.
            for _ in range(20):
                remaining = item['length'] - self.import_offset
                size = min(12800, remaining * 2)
                data = f.read(size)
                if len(data) != size:
                    raise AppError('audio_changed', '音频长度已变化，请检查录音', 409)
                turn = await self.exchange(data)
                self.import_offset += size // 2
                if turn['final']:
                    item['recognized'] = self.import_base + turn['end']
                    if turn['text']:
                        speaker = turn['speaker']
                        item['turns'].append(dict(turn, start=self.import_base + turn['start'],
                                                  end=item['recognized'],
                                                  speaker=self.speaker_base + speaker if speaker else 0))
                        item.pop('insights', None)
                if not data or item['recognized'] == item['length']:
                    item['finished'] = True
                    break
        if item['finished'] or item['recognized'] != confirmed:
            save(self.root, item)
        if item['finished']:
            await self.exchange('reset')
            self.current = None
        return dict(offset=self.import_offset, recognized=item['recognized'],
                    finished=item['finished'], turns=item['turns'][before:])

    async def recover(self, item):
        # A WAV block can reach disk before the worker acknowledges an endpoint.
        if self.current or self.upload or (self.analysis and not self.analysis.done()):
            raise AppError('busy', '请先结束当前录制或复核', 409)
        if item.get('audio_state') != 'available':
            raise AppError('no_audio', '没有可补转的录音', 409)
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
