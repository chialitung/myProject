<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { onBeforeRouteLeave } from 'vue-router';
import { UiButton, UiInput, UiPageHeader, UiSelect, UiTextarea } from '../components/ui';
import { base, Capture, clock, connection, type Meeting, type Person, type Mark, type RecordInfo, type Span, type Turn } from '../features/meetings/recorder';

import MeetingInsights from '../features/meetings/MeetingInsights.vue';
import SpeakerDetails from '../features/meetings/SpeakerDetails.vue';

const request = connection();
const status = ref<'loading'|'ready'|'failed'>('loading');
const mode = ref<'idle'|'preparing'|'test'|'recording'|'stopping'>('idle');
const busy = computed(() => mode.value !== 'idle');
const recording = computed(() => mode.value === 'recording');
const error = ref('');
const modelError = ref('');
const title = ref('');
const device = ref('');
const devices = ref<{value:string; label:string}[]>([]);
const volume = ref(0);
const silent = ref(0);
const history = ref<RecordInfo[]>([]);
const meeting = ref<Meeting>();
const partial = ref<Turn>();
const editor = ref<Mark>();
const correcting = ref<Turn>();
const editingPerson = ref(0);
const identities = computed(() => {
  const ids = new Set((meeting.value?.turns || []).map(t => t.speaker).filter(Boolean));
  for (const key of Object.keys(meeting.value?.people || {})) ids.add(Number(key));
  return [...ids].sort((a,b) => a-b);
});
function label(id: number) {
  const person = meeting.value?.people?.[id];
  return id ? (person?.name ? person.name + '（说话人 ' + id + '）' : '说话人 ' + id) : '说话人待确认';
}
const speakers = computed(() => {
  const last = identities.value.at(-1) || 0;
  return [{value:0,label:'待确认'}, ...identities.value.map(value => ({value,label:label(value)})),
    {value:last+1,label:'新增说话人 '+(last+1)}];
});
function savedPerson(person: Person) {
  if (meeting.value) {
    meeting.value.people = {...meeting.value.people, [editingPerson.value]:person};
    editingPerson.value = 0;
  }
}
type Suggestion = { start:number; speaker:number|null };
type Progress = {progress:number; changes:Suggestion[]|null};
const review = ref<Progress>();
const selected = ref<number[]>([]);
const suggested = computed(() => review.value?.changes?.filter(c => c.speaker !== null).map(c => c.start) ?? []);
const onlyReview = ref(false);
const changes = computed(() => new Map(review.value?.changes?.map(c => [c.start,c.speaker])));
const visibleTurns = computed(() => onlyReview.value ? meeting.value?.turns.filter(t => changes.value.has(t.start)) : meeting.value?.turns);
let reviewUrl = '';
let pollTimer = 0;
function clearReview() {
  clearTimeout(pollTimer);
  review.value = undefined;
  onlyReview.value = false;
  reviewUrl = '';
  selected.value = [];
}
function cancelReview() {
  if (reviewUrl) void request(reviewUrl+'/cancel', {}, true).catch(() => {});
  clearReview();
}
async function poll(url: string) {
  try {
    const result = await request<Progress>(url+'/poll', {});
    if (reviewUrl !== url) return;
    review.value = result;
    if (result.changes === null) pollTimer = window.setTimeout(() => void poll(url), 1100);
    else if (result.changes.length) {
      onlyReview.value = true;
      if (transcript.value) transcript.value.scrollTop = 0;
    }
  } catch (e) {
    if (reviewUrl === url) { error.value = message(e); cancelReview(); }
  }
}
async function analyze() {
  if (!meeting.value || saving.value) return;
  saving.value = true;
  correcting.value = undefined;
  error.value = '';
  const path = '/'+meeting.value.id+'/review';
  try {
    const job = await request<{id:string}>(path, {});
    reviewUrl = path+'/'+job.id;
    review.value = {progress:0,changes:null};
    void poll(reviewUrl);
  } catch (e) { error.value = message(e); }
  finally { saving.value = false; }
}
async function applyReview() {
  saving.value = true;
  try {
    const updated = await request<Meeting>(reviewUrl+'/apply', {starts:selected.value});
    meeting.value = updated;
    clearReview();
  } catch (e) { error.value = message(e); }
  finally { saving.value = false; }
}
async function assign(turn: Turn, speaker: number) {
  if (!meeting.value || saving.value) return;
  saving.value = true;
  error.value = '';
  try {
    const saved = await request<Turn>('/' + meeting.value.id + '/speaker', {start: turn.start, speaker});
    Object.assign(turn, saved);
    if (review.value) cancelReview();
    correcting.value = undefined;
  } catch (e) { error.value = message(e); }
  finally { saving.value = false; }
}
const saving = ref(false);
const transcript = ref<HTMLElement>();
const player = ref<HTMLAudioElement>();
const playUntil = ref(0);
const playPosition = ref(0);
const historyOptions = computed(() => history.value.map(m => ({
  value: m.id, label: new Date(m.created).toLocaleString('zh-CN') + ' · ' + m.title,
})));
let capture: Capture | undefined;
let timer = 0;
let disposed = false;
let generation = 0;
let closing = Promise.resolve();
const canRecover = computed(() => {
  const item = meeting.value;
  return item && !item.finished && !busy.value && (item.recognized ?? item.turns.at(-1)?.end ?? 0) < item.length;
});
const recoveryNotice = ref('');
async function recover() {
  const item = meeting.value;
  if (!item || saving.value) return;
  saving.value = true;
  error.value = '';
  try {
    const restored = await request<Meeting>('/' + item.id + '/recover', {});
    if (disposed || item.id !== meeting.value?.id) return;
    meeting.value = restored;
    recoveryNotice.value = restored.turns.length > item.turns.length
      ? '已补转已保存的尾段，请核对新增发言的说话人。' : '尾段处理完成，未识别到更多发言。';
  } catch (e) { await lost(e); }
  finally { saving.value = false; }
}
let queue = Promise.resolve();
let pending = 0;
let failed = false;

function message(e: unknown) {
  if (e instanceof DOMException) {
    if (e.name === 'NotAllowedError') return '麦克风访问被拒绝，请在浏览器的站点权限中允许使用麦克风。';
    if (['NotFoundError','OverconstrainedError','NotReadableError'].includes(e.name)) return '麦克风不可用，请检查连接或重新选择设备。';
  }
  return e instanceof Error ? e.message : '操作失败，请重试';
}
async function listInputs() {
  const all = await navigator.mediaDevices?.enumerateDevices();
  devices.value = (all || []).filter(d => d.kind === 'audioinput' && d.deviceId && d.deviceId !== 'default')
    .map((d, i) => ({value: d.deviceId, label: d.label || '麦克风 ' + (i + 1)}));
}
async function refresh() {
  try { history.value = await request<RecordInfo[]>(''); }
  catch (e) { error.value = message(e); }
}
async function open() {
  status.value = 'loading';
  const retry = failed;
  const lease = ++generation;
  failed = false;
  modelError.value = '';
  try {
    await closing;
    if (disposed) return;
    if (retry) await request('/session/close', {});
    await request('/session/open', {});
    if (!disposed && lease !== generation) return;
    if (disposed) { release(); return; }
    status.value = 'ready';
    if (retry) {
      void refresh();
      if (meeting.value && !meeting.value.finished && !editor.value && !editingPerson.value) void view(meeting.value.id, false);
    }
    timer = window.setInterval(async () => {
      try { await request('/session/ping', {}); }
      catch (e) { if (lease === generation) await lost(e); }
    }, 20000);
  } catch (e) {
    status.value = 'failed';
    modelError.value = message(e);
  }
}
function release() {
  generation++;
  clearReview();
  clearInterval(timer);
  capture?.close();
  player.value?.pause();
  closing = request<void>('/session/close', {}, true).catch(() => {});
}
async function lost(e: unknown) {
  if (disposed || (failed && status.value === 'failed')) return;
  const interrupted = recording.value || mode.value === 'stopping';
  failed = true;
  release();
  status.value = 'failed';
  modelError.value = message(e);
  mode.value = 'idle';
  partial.value = undefined;
  const id = meeting.value?.id;
  await refresh();
  if (id && interrupted) await view(id, false);
}
function meter(data: Int16Array) {
  const peak = data.reduce((max, n) => Math.max(max, Math.abs(n)), 0);
  volume.value = Math.round(100 * Math.sqrt(peak / 32768));
  silent.value = peak < 32 ? silent.value + data.length : 0;
}
async function send(item: Meeting, data?: Int16Array) {
  if (failed || disposed) return;
  const turn = await request<Turn>('/' + item.id + '/audio?offset=' + item.length + (data ? '' : '&finish=true'),
    data ? data.buffer : new ArrayBuffer(0));
  const box = transcript.value;
  const follow = !box || box.scrollHeight - box.scrollTop - box.clientHeight < 100;
  item.length = turn.end;
  partial.value = turn.final ? undefined : turn;
  if (turn.final && turn.text) item.turns.push(turn);
  if (box && follow) await nextTick(() => { box.scrollTop = box.scrollHeight; });
}
async function begin(test: boolean) {
  if (busy.value) return;
  const attempt = generation;
  let requested = false;
  error.value = '';
  silent.value = volume.value = 0;
  mode.value = 'preparing';
  player.value?.pause();
  try {
    if (!navigator.mediaDevices?.getUserMedia) throw Error('请使用本机地址或 HTTPS 打开页面并授权麦克风。');
    const source = capture = new Capture();
    await source.prepare(device.value, () => {
      error.value = '麦克风已断开，录制已停止。';
      void stop();
    });
    await listInputs();
    if (disposed || attempt !== generation) { source.close(); return; }
    if (test) {
      mode.value = 'test';
      source.listen(meter);
      return;
    }
    requested = true;
    meeting.value = await request<Meeting>('/start', {title: title.value});
    if (disposed || attempt !== generation) { release(); return; }
    const item = meeting.value;
    const lease = generation;
    mode.value = 'recording';
    failed = false;
    queue = Promise.resolve();
    source.listen(data => {
      meter(data);
      if (pending > 60) { void lost(Error('处理积压，录制已中断，请检查已保存录音。')); return; }
      pending++;
      queue = queue.then(() => lease === generation ? send(item, data) : undefined).catch(lost).finally(() => { pending--; });
    });
  } catch (e) {
    if (requested) { await lost(e); return; }
    capture?.close();
    mode.value = 'idle';
    error.value = message(e);
  }
}
async function stop() {
  if (mode.value === 'test') { capture?.close(); mode.value = 'idle'; return; }
  if (!recording.value || !meeting.value) return;
  mode.value = 'stopping';
  const item = meeting.value;
  try {
    await capture?.flush();
    await queue;
    if (failed) return;
    await send(item);
    item.finished = true;
    await refresh();
    mode.value = 'idle';
  } catch (e) { await lost(e); }
}
function discard() {
  return !saving.value && (!selected.value.length || window.confirm('放弃尚未采纳的归属建议？'))
    && (!editingPerson.value || window.confirm('放弃未保存的说话人资料？'))
    && (!editor.value || window.confirm('放弃尚未保存的标记和评论？'));
}
async function view(id: string, reset = true) {
  if (reset && (saving.value || !discard())) return;
  try {
    const data = id ? await request<Meeting>('/' + id) : undefined;
    player.value?.pause();
    correcting.value = undefined;
    cancelReview();
    editingPerson.value = 0;
    meeting.value = data;
    recoveryNotice.value = '';
    if (reset) { editor.value = undefined; error.value = ''; }
    title.value = '';
    playPosition.value = playUntil.value = 0;
  } catch (e) { error.value = message(e); }
}
function mark(span?: Span, old?: Mark) {
  const item = meeting.value;
  if (!item || editingPerson.value || saving.value || (editor.value && !window.confirm('放弃未保存的标记和评论？'))) return;
  const end = span?.end || item.length;
  const start = span?.start ?? Math.max(0, end - 160000);
  editor.value = old ? {...old} : {start, end, comment: ''};
  void nextTick(() => document.querySelector<HTMLTextAreaElement>('.mark-form textarea')?.focus());
}
async function saveMark() {
  if (!meeting.value || !editor.value) return;
  saving.value = true;
  error.value = '';
  try {
    meeting.value.marks = await request<Mark[]>('/' + meeting.value.id + '/marks', editor.value);
    editor.value = undefined;
  } catch (e) { error.value = message(e); }
  finally { saving.value = false; }
}
function who(m: Mark) {
  const people = meeting.value?.turns.filter(t => t.end > m.start && t.start < m.end)
    .map(t => label(t.speaker));
  return [...new Set(people)].join('、') || '待确认';
}
async function replay(span: Span) {
  const audio = player.value;
  if (!audio) return;
  playUntil.value = span.end;
  audio.currentTime = span.start / 16000;
  try { await audio.play(); } catch { error.value = '录音暂时无法播放，请重新打开这场会议。'; }
}
function position() {
  const audio = player.value;
  if (!audio) return;
  playPosition.value = Math.round(audio.currentTime * 16000);
  if (playUntil.value && playPosition.value >= playUntil.value) {
    audio.pause();
    playUntil.value = 0;
  }
}
function unload(e: BeforeUnloadEvent) {
  if (recording.value || selected.value.length || editingPerson.value || editor.value || mode.value === 'stopping') { e.preventDefault(); e.returnValue = true; }
}
function hide() { if (!disposed) { disposed = true; release(); } }
function restore(e: PageTransitionEvent) { if (e.persisted) location.reload(); }
onBeforeRouteLeave(async () => {
  if (!discard() || mode.value === 'preparing' || mode.value === 'stopping') return false;
  if (recording.value) {
    if (!window.confirm('结束录制并保存已收到的音频后离开？')) return false;
    await stop();
    if (failed) return false;
  }
});
onMounted(() => {
  void open();
  void refresh();
  void listInputs().catch(() => {});
  navigator.mediaDevices?.addEventListener('devicechange', listInputs);
  window.addEventListener('beforeunload', unload);
  window.addEventListener('pagehide', hide);
  window.addEventListener('pageshow', restore);
});
onBeforeUnmount(() => {
  hide();
  navigator.mediaDevices?.removeEventListener('devicechange', listInputs);
  window.removeEventListener('beforeunload', unload);
  window.removeEventListener('pagehide', hide);
  window.removeEventListener('pageshow', restore);
});
</script>

<template>
  <div class="meetings">
    <header class="ui-page-header-shell">
      <UiPageHeader title="会议记录">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6"/></svg>
          </span>
        </template>
        <template #context>
          <span role="status" :aria-busy="status==='loading'" class="model">{{ status==='loading' ? '正在加载本地模型…' : status==='ready' ? '本地模型已就绪' : '模型未连接' }}</span>
        </template>
      </UiPageHeader>
    </header>
    <main>
      <div v-if="modelError" class="notice row" role="alert">{{ modelError }}<UiButton size="sm" @click="open">重新加载</UiButton></div>
      <div v-if="error" class="notice" role="alert">{{ error }}</div>
      <section class="panel controls" aria-label="录制控制">
        <div class="row">
          <h2 v-if="meeting">{{ meeting.title }}</h2>
          <UiInput v-else v-model="title" label="会议名称" placeholder="未命名会议" class="grow" :disabled="busy" />
          <UiSelect v-if="history.length && !busy" class="history" label="历史录音" :model-value="meeting?.id" :options="historyOptions" placeholder="选择会议" @update:model-value="view(String($event))" />
          <UiButton v-if="meeting && !busy" variant="secondary" @click="view('')">新建会议</UiButton>
        </div>
        <template v-if="!meeting || busy">
          <div class="row">
            <UiSelect v-model="device" label="麦克风" class="grow" :disabled="busy" :options="[{value:'',label:'系统默认麦克风'}, ...devices]" />
            <UiButton v-if="!busy" variant="secondary" @click="begin(true)">测试麦克风</UiButton>
            <template v-if="mode==='test' || recording">
              <meter min="0" max="100" :value="volume" aria-label="麦克风电平" />
              <span v-if="silent>=48000" role="status">未收到声音，请检查麦克风</span>
            </template>
            <strong v-if="recording && meeting" class="elapsed">● 录制中 {{ clock(meeting.length) }}</strong>
            <UiButton v-if="!busy" :disabled="status!=='ready'" @click="begin(false)">开始录制</UiButton>
            <UiButton v-else-if="mode==='test' || recording" variant="danger" @click="stop">{{ recording ? '结束录制' : '结束测试' }}</UiButton>
            <UiButton v-else loading>{{ mode==='stopping' ? '正在保存' : '正在连接麦克风' }}</UiButton>
          </div>
          <small v-if="!busy">录制前请征得参会人同意。音频、转写和评论保存在看板所在电脑，仅采集当前浏览器的麦克风。</small>
          <small v-else-if="mode==='test'">试音仅显示电平，不保存声音。结束测试后可选择已授权的设备。</small>
        </template>
        <template v-else>
          <small>{{ new Date(meeting.created).toLocaleString('zh-CN') }} · {{ clock(meeting.length) }} · {{ meeting.finished ? '录制已结束' : '录制中断，已保留收到的音频' }}</small>
          <div v-if="canRecover" class="row">
            <small>录音尾段尚未转写。可补转已保存的声音，原有发言和标记会保留。</small>
            <UiButton size="sm" :loading="saving" :disabled="status!=='ready' || !!review || !!editor || !!editingPerson" @click="recover">补转中断尾段</UiButton>
          </div>
          <small v-if="recoveryNotice" role="status">{{ recoveryNotice }}</small>
          <audio v-if="meeting.length" :key="meeting.id" ref="player" controls preload="metadata" :src="base+'/'+meeting.id+'/audio'" aria-label="会议录音" @timeupdate="position" @pause="playUntil=0" />
        </template>
      </section>
      <section v-if="meeting && !busy" class="panel controls" aria-label="会后整理">
        <div class="row">
          <h2>说话人资料</h2>
          <UiButton v-if="!review && meeting.turns.length" variant="secondary" :disabled="saving || !!editingPerson || !!editor || status!=='ready'" @click="analyze">会后复核说话人</UiButton>
          <RouterLink v-if="meeting.turns.length && !editor && !editingPerson && !saving && !review && !correcting"
            class="ui-btn ui-btn--primary" data-testid="meeting-import"
            :to="{path:'/ai/material',query:{meeting:meeting.id}}">导入项目资料</RouterLink>
          <a v-if="!editor && !editingPerson && !saving && !selected.length" class="ui-btn ui-btn--secondary" download :href="base+'/'+meeting.id+'/transcript'">导出转录稿（Markdown）</a>
          <small v-else>{{ selected.length ? '采纳或取消所选建议后可导出' : '保存或取消编辑后可导出' }}</small>
        </div>
        <small v-if="meeting.turns.length">导入项目资料时仅带入会议标题、时间、说话人和原话，不含标记、评论及 AI 分析。</small>
        <div v-if="identities.length" class="row">
          <UiButton v-for="id in identities" :title="'编辑'+label(id)+'的资料'" :key="id" variant="secondary" :disabled="saving || !!editingPerson || !!editor" @click="editingPerson=id">
            {{ label(id) }}{{ meeting.people?.[id]?.role ? ' · '+meeting.people[id].role : '' }}{{ meeting.people?.[id]?.stakeholder_id ? ' · 已关联' : '' }}
          </UiButton>
        </div>
        <small v-else>有发言后，可通过「更正说话人」为待确认的发言新增编号。</small>
        <SpeakerDetails v-if="editingPerson" :id="meeting.id" :number="editingPerson" :person="meeting.people?.[editingPerson]"
          @saved="savedPerson" @cancel="editingPerson=0" @saving="saving=$event" />
        <div v-if="review" class="row review">
          <template v-if="!review.changes">
            <span role="status" aria-busy="true">正在本机复核录音… {{ review.progress }}%</span>
          </template>
          <template v-else-if="review.changes.length">
            <span role="status">{{ suggested.length }} 条归属建议 · {{ review.changes.length - suggested.length }} 段需回听</span>
            <label><input v-model="onlyReview" type="checkbox" /> 只看需复核的发言</label>
            <UiButton v-if="suggested.length" variant="secondary" :disabled="saving" @click="selected=selected.length===suggested.length ? [] : [...suggested]">{{ selected.length===suggested.length ? '取消全选' : '全选建议' }}</UiButton>
            <UiButton v-if="suggested.length" :disabled="!selected.length || saving || !!editor || !!editingPerson" @click="applyReview">采纳所选归属（{{ selected.length }}）</UiButton>
          </template>
          <span v-else role="status">复核完成，没有需要调整的发言。</span>
          <UiButton variant="ghost" :disabled="saving" @click="cancelReview">{{ review.changes ? '关闭复核' : '取消复核' }}</UiButton>
        </div>
      </section>
      <MeetingInsights v-if="meeting && !busy && meeting.turns.length" :key="meeting.id" :meeting="meeting" :label="label"
        :locked="saving || !!editingPerson || !!editor || !!review || !!correcting" @replay="replay" />
      <div class="columns">
        <section class="panel">
          <div class="row"><h2>{{ busy || !meeting ? '实时转录' : '发言记录' }}</h2><small>模型初步分人，结束后可更正</small></div>
          <div ref="transcript" class="scroll">
            <p v-if="!meeting?.turns.length && !partial?.text" class="empty">{{ !meeting ? '开始录制后，发言会按时间显示在这里。' : busy ? '等待语音输入…' : '未识别到发言' }}</p>
            <article v-for="t in visibleTurns" :key="t.start" :class="{active: !busy && playPosition>=t.start && playPosition<t.end && playPosition>0}">
              <div class="row">
                <UiSelect v-if="correcting===t" class="identity" label="更正说话人" :options="speakers" :model-value="t.speaker" :disabled="saving" @update:model-value="assign(t, Number($event))" />
                <strong v-else>{{ label(t.speaker) }}</strong>
                <small class="grow">{{ clock(t.start) }}{{ t.manual ? ' · 已确认' : '' }}</small>
                <UiButton v-if="!busy" variant="ghost" size="sm" :disabled="saving || !!editingPerson || review?.changes===null || !!selected.length" @click="correcting=correcting===t ? undefined : t">{{ correcting===t ? '取消' : '更正说话人' }}</UiButton>
                <UiButton v-if="!busy" variant="ghost" size="sm" @click="replay(t)">回听</UiButton>
                <UiButton variant="secondary" size="sm" :disabled="!!editingPerson" @click="mark(t)">标记发言</UiButton>
              </div>
              <p>{{ t.text }}</p>
              <template v-if="changes.has(t.start)">
                <label v-if="changes.get(t.start)" class="suggestion"><input v-model="selected" :value="t.start" type="checkbox" :disabled="saving" /> 建议改为 {{ label(changes.get(t.start)!) }}</label>
                <small v-else>语音重叠或证据不足，请回听后手动更正。</small>
              </template>
            </article>
            <article v-if="partial?.text"><small>{{ clock(partial.start) }} · 转写中</small><p>{{ partial.text }}</p></article>
          </div>
        </section>
        <section class="panel">
          <div class="row"><h2>标记与评论 · {{ meeting?.marks.length || 0 }}</h2>
            <UiButton v-if="recording" size="sm" :disabled="!meeting?.length" @click="mark()">标记最近 10 秒</UiButton>
          </div>
          <div class="scroll">
            <form v-if="editor" class="mark-form" @submit.prevent="saveMark">
              <strong>{{ who(editor) }}</strong>
              <small>{{ clock(editor.start) }} – {{ clock(editor.end) }}</small>
              <UiTextarea v-model="editor.comment" label="评论（可选）" :disabled="saving" :error="editor.comment.length>2000 ? '评论最多 2000 字' : false" />
              <div class="row">
                <UiButton type="submit" :loading="saving" :disabled="editor.comment.length>2000">保存标记</UiButton>
                <UiButton variant="ghost" :disabled="saving" @click="editor=undefined">取消</UiButton>
              </div>
            </form>
            <p v-if="!editor && !meeting?.marks.length" class="empty">标记一段发言，结束后可从这里回听。</p>
            <article v-for="m in meeting?.marks" :key="m.id">
              <strong>{{ who(m) }}</strong>
              <p>{{ clock(m.start) }} – {{ clock(m.end) }}</p>
              <p v-if="m.comment">{{ m.comment }}</p>
              <div class="row">
                <UiButton v-if="!busy" size="sm" variant="secondary" @click="replay(m)">回听标记</UiButton>
                <UiButton size="sm" variant="ghost" :disabled="!!editingPerson" @click="mark(m,m)">编辑评论</UiButton>
              </div>
            </article>
          </div>
        </section>
      </div>
    </main>
  </div>
</template>

<style scoped>
.meetings { min-height:100dvh; background:var(--bg); color:var(--text); }
main { max-width:1360px; margin:auto; padding:var(--space-4) clamp(12px,3vw,48px); }
.model, small, .empty { color:var(--secondary); font-size:var(--fs-sm); }
.panel { background:var(--surface); border:1px solid var(--line); border-radius:var(--radius-md); padding:var(--space-4); min-width:0; }
.controls,.mark-form,main { display:grid; gap:var(--space-4); grid-template-columns:minmax(0,1fr); }
.row { display:flex; flex-wrap:wrap; align-items:center; gap:var(--space-3); }
.controls .row { align-items:end; }
.grow,h2 { flex:1 1 auto; min-width:0; }
.review { background:var(--bg); padding:var(--space-3); }
.suggestion { color:var(--primary); cursor:pointer; }
.row strong, .controls :deep(.ui-btn) { overflow-wrap:anywhere; white-space:normal; max-width:100%; height:auto; min-height:30px; }
.identity { width:160px; }
.controls .grow,.history { flex:1 1 260px; min-width:0; max-width:100%; }
.history { max-width:min(100%,440px); }
h2 { margin:0; font-size:var(--fs-lg); overflow-wrap:anywhere; }
.columns { display:grid; grid-template-columns:minmax(0,2fr) minmax(300px,1fr); gap:var(--space-4); }
.scroll { margin-top:var(--space-3); overflow:auto; max-height:58dvh; }
article,.mark-form { border-top:1px solid var(--line); padding:var(--space-3) var(--space-2); }
article p { margin:var(--space-2) 0; line-height:1.75; white-space:pre-wrap; overflow-wrap:anywhere; }
article strong,.model { color:var(--primary); }
.active,.mark-form { background:var(--bg); }
.empty { padding:var(--space-5) 0; text-align:center; }
audio { width:100%; height:42px; }
.notice,.elapsed { color:var(--danger); }
.elapsed,small { font-variant-numeric:tabular-nums; }
.notice { overflow-wrap:anywhere; }
@media (max-width:800px) {
  .columns { grid-template-columns:minmax(0,1fr); }
  .scroll { max-height:44dvh; }
  .panel { padding:var(--space-3); }
}
</style>
