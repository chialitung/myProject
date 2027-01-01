<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter, RouterView } from 'vue-router';
import { UiBadge, UiButton, UiDrawer, UiTag, UiTabs, UiInput, UiPageHeader, UiSelect, UiTextarea, UiTooltip } from '../components/ui';
import { base, Capture, clock, connection, MeetingRequestError, type Meeting, type Person, type Mark, type RecordInfo, type Span, type Turn } from '../features/meetings/recorder';

import { enhancementSummary, useEnhancement } from '../features/meetings/enhancement';
import { importStorageKey, percent, useAudioImport } from '../features/meetings/audioImport';
import MeetingActionIcon from '../features/meetings/MeetingActionIcon.vue';
import VirtualTranscript from '../features/meetings/VirtualTranscript.vue';
import MeetingHistory from '../features/meetings/MeetingHistory.vue';
import MeetingPlayer from '../features/meetings/MeetingPlayer.vue';
import MeetingManage from '../features/meetings/MeetingManage.vue';
import MeetingMinutesV2 from '../features/meetings/MeetingMinutesV2.vue';
import SpeakerDetails from '../features/meetings/SpeakerDetails.vue';

const request = connection();
const audioImport = reactive(useAudioImport(request));
const fileInput = ref<HTMLInputElement>();
const useFile = ref(false);
const importing = computed(() => mode.value==='importing');
const checkingImport = ref(false);
const unverified = ref('');
const retryReason = ref('');
const importStage = computed(() => {
  if (checkingImport.value) return '正在核对保存结果…';
  if (audioImport.paused) return audioImport.phase==='transcribe' || finalUpload.value || meeting.value ? '正在保存转写进度…' : '正在取消导入…';
  return {
    decode:'正在读取录音…', model:'正在加载本地模型…', upload:'正在保存音频…', transcribe:'正在转写录音…',
  }[audioImport.phase];
});
const finalUpload = computed(() => audioImport.phase==='upload' && !!audioImport.key);
const transcribing = computed(() => audioImport.phase==='transcribe');
const progressSamples = computed(() => transcribing.value ? audioImport.confirmed : audioImport.offset);
const importPercent = computed(() => percent(progressSamples.value, audioImport.total));

const status = ref<'idle'|'loading'|'ready'|'failed'>('idle');
const mode = ref<'idle'|'preparing'|'test'|'recording'|'stopping'|'importing'>('idle');
const busy = computed(() => mode.value !== 'idle');
const recording = computed(() => mode.value === 'recording');
const error = ref('');
const modelError = ref('');
const title = ref('');
const device = ref('');
const devices = ref<{value:string; label:string}[]>([]);
const volume = ref(0);
const silent = ref(0);
const heard = ref(false);
const testResult = ref('');
const startingTest = ref(false);
const history = ref<RecordInfo[]>([]);
const meeting = ref<Meeting>();
const enhanced = useEnhancement(meeting, request);
const expandedDrops = ref<Set<number>>(new Set());
function isDropped(start: number) {
  return enhanced.text && enhanced.status?.edits?.[start] === '';
}
function toggleDrop(start: number) {
  const next = new Set(expandedDrops.value);
  if (next.has(start)) next.delete(start); else next.add(start);
  expandedDrops.value = next;
}
watch(() => [enhanced.text, meeting.value?.id], () => { expandedDrops.value = new Set(); });
const audioQuery = computed(() => enhanced.audio ? '?enhanced=true' : '');
const textQuery = computed(() => enhanced.text ? '?enhanced=true' : '');
const partial = ref<Turn>();
const editor = ref<Mark>();
const correcting = ref<Turn>();
const editingPerson = ref(0);
const identities = computed(() => {
  const ids = new Set((meeting.value?.turns || []).map(t => t.speaker).filter(Boolean));
  for (const key of Object.keys(meeting.value?.people || {})) ids.add(Number(key));
  return [...ids].sort((a,b) => a-b);
});
function label(id: number, source = meeting.value) {
  const person = source?.people?.[id];
  if (id && person?.stakeholder_id) {
    const name = person.stakeholder_name?.trim() || person.name;
    return name ? `说话人 ${id} · ${name}` : `说话人 ${id}`;
  }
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
  if (!busy.value) freeModel();
}
async function poll(url: string) {
  try {
    const result = await request<Progress>(url+'/poll', {});
    if (reviewUrl !== url) return;
    review.value = result;
    if (result.changes === null) pollTimer = window.setTimeout(() => void poll(url), 1100);
    else if (result.changes.length) {
      onlyReview.value = true;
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
    await ensureModel();
    const job = await request<{id:string}>(path, {});
    reviewUrl = path+'/'+job.id;
    review.value = {progress:0,changes:null};
    void poll(reviewUrl);
  } catch (e) { if (!modelError.value) error.value = message(e); freeModel(); }
  finally { saving.value = false; }
}
async function applyReview() {
  saving.value = true;
  try {
    const updated = await request<Meeting>(reviewUrl+'/apply', {starts:selected.value});
    meeting.value = updated;
    clearReview();
    freeModel();
    void refresh();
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
    void refresh();
    if (review.value) cancelReview();
    correcting.value = undefined;
  } catch (e) { error.value = message(e); }
  finally { saving.value = false; }
}
const saving = ref(false);
const transcript = ref<InstanceType<typeof VirtualTranscript>>();
watch(onlyReview, () => transcript.value?.reset(), { flush:'post' });
const playback = ref<InstanceType<typeof MeetingPlayer>>();
const player = computed(() => playback.value?.audio);
const playUntil = ref(0);
const playPosition = ref(0);
// Browsing never replaces the recording target. Keep live editor state mounted.
const peek = ref<Meeting>();
const showHistory = ref(false);
const postId = ref('');
const historyError = ref('');
const loadingHistory = ref(false);
const loadingDetail = ref(false);
let resumeAt = 0;
function changeRecording(value: boolean) {
  resumeAt = player.value?.currentTime ?? 0;
  player.value?.pause();
  enhanced.audio = value;
}
function restorePlayback() {
  if (!player.value) return;
  if (resumeAt) player.value.currentTime = resumeAt;
  resumeAt = 0;
}
const canExport = computed(() => !editor.value && !editingPerson.value && !saving.value && !selected.value.length);
const enhancing = computed(() => enhanced.pending || enhanced.running);
const playable = computed(() => !!meeting.value?.length && (!meeting.value.audio_state || meeting.value.audio_state==='available'));
const locked = computed(() => saving.value || !!editor.value || !!editingPerson.value || !!review.value || !!correcting.value);
const peekClaims = computed(() => peek.value?.insights?.items.filter(row=>!row.speaker) || []);
const prior = ref('');
const section = ref('transcript');
const live = computed(() => recording.value || mode.value === 'stopping');
const route = useRoute();
const router = useRouter();
const pageTitle = computed(() => live.value ? '会中记录' : meeting.value && !importing.value ? '会后处理' : '会议准备');
const pagePath = computed(() => !meeting.value ? '/meetings'
  : '/meetings/' + (live.value ? 'live/' : 'review/') + meeting.value.id);
// Only change the child view. The parent owns the microphone and the in-flight PCM queue.
let leaving = false;
let routing = false;
function syncPage() {
  if (routing || leaving || disposed || route.path === pagePath.value) return;
  void router.replace(pagePath.value);
}
watch(pagePath, syncPage);
onBeforeRouteUpdate(async to => {
  if (to.path === pagePath.value) return;
  if (busy.value || !discard()) return false;
  const key = String(to.params.id || '');
  if (to.name === 'meeting-live') return '/meetings/review/' + key;
  routing = true;
  try { await view(key, false); }
  finally { routing = false; }
  if (meeting.value?.id !== (key || undefined)) return false;
  editor.value = undefined;
});
// v1 analysis tabs ("参会人分析", v1 五栏纪要) are hidden, code & APIs retained for rollback.
const tabs = computed(() => [
  { key:'transcript', label:'转录文字' },
  { key:'minutes', label:'会议纪要', disabled:locked.value || !meeting.value?.turns.length },
]);
watch(section, value => {
  if (value === 'people') section.value = 'transcript';
});
const toolsOpen = ref(false);
const toolsRequired = computed(() => !!editor.value || !!editingPerson.value || canRecover.value);
watch(() => meeting.value?.id, () => { toolsOpen.value = false; });
watch(editor, value => {
  if (value) void nextTick(() => document.querySelector('.mark-form')?.scrollIntoView({block:'nearest'}));
});
const meetingDate = new Intl.DateTimeFormat('zh-CN', {
  year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23',
});
const stage = computed(() => {
  if (importing.value) return importStage.value;
  if (unverified.value) return '导入结果待核对';
  if (meeting.value?.source==='import' && canRecover.value) return retryReason.value ? '转写中断' : '转写已暂停';
  if (mode.value==='stopping') return '正在保存本场录音…';
  if (mode.value==='test') return '正在试音 · 不保存声音';
  if (mode.value==='preparing') return startingTest.value ? '正在连接测试麦克风…'
    : status.value==='loading' ? '正在加载本地模型…' : '正在连接麦克风…';
  if (!meeting.value) return useFile.value ? '导入录音' : '会议准备';
  if (meeting.value.id!==postId.value) return '历史会议';
  if (meeting.value.source==='import') return meeting.value.audio_state==='removed' ? '转写已保存 · 录音已删除' : '录音已导入 · 转写完成';
  return meeting.value.audio_state==='removed' ? '会议已结束 · 录音已删除' : '会议已结束 · 录音已保存';
});
const testFeedback = computed(() => silent.value>=48000 ? '未收到声音，请检查麦克风'
  : heard.value ? '已检测到声音' : '请说话，观察麦克风电平');
function markTime(start:number,end:number){
  const stamp = (n:number) => clock(n) + (end-start<16000 ? '.'+String(Math.floor(n%16000/16)).padStart(3,'0') : '');
  return stamp(start)+' – '+stamp(end);
}
function returnToStart(){
  void nextTick(()=>window.scrollTo({top:0,behavior:'instant'}));
}
let viewVersion = 0;
let listVersion = 0;
function closeHistory() {
  viewVersion++;
  loadingDetail.value = false;
  peek.value = undefined;
  showHistory.value = false;
}
function toggleHistory() {
  showHistory.value = true;
  void refresh();
}
function updated(item:Meeting){
  meeting.value=item;
  void refresh();
}
function removed(whole:boolean){
  player.value?.pause();
  if (meeting.value?.id===sessionStorage.getItem(importStorageKey)) sessionStorage.removeItem(importStorageKey);
  retryReason.value='';
  if (whole) {
    section.value='transcript';
    prior.value='';
    postId.value='';
    meeting.value=undefined;
    recoveryNotice.value='';
  } else if (meeting.value) {
    meeting.value.audio_state='removed';
    enhanced.audio=false;
    meeting.value.pending=false;
    recoveryNotice.value='已保留文字资料。';
  }
  void refresh();
}
function rememberMeeting(){
  if (meeting.value) sessionStorage.setItem('meeting-return',meeting.value.id);
}
let capture: Capture | undefined;
let timer = 0;
let disposed = false;
let generation = 0;
let closing = Promise.resolve();
let closePending = false;
async function closeSession() {
  try {
    await request('/session/close',{},true);
    closePending=false;
  } catch {
    // A disconnected upload may still own the lease. Release it before retrying.
    closePending=true;
  }
}
const canRecover = computed(() => {
  const item = meeting.value;
  return !!item && playable.value && !item.finished && !busy.value && Math.max(item.recognized ?? 0, item.turns.at(-1)?.end ?? 0) < item.length;
});
const recoveryNotice = ref('');
// A lost response is not evidence of a failed upload. Resolve the original ID
// before enabling another submission, including after a same-tab reload.
async function checkImport(key:string, failure='') {
  if (checkingImport.value || disposed) return;
  checkingImport.value=true;
  mode.value='importing';
  error.value=modelError.value='';
  if (status.value==='failed') status.value='idle';
  try {
    if (unverified.value || closePending) await closeSession();
    const result=await request<Meeting>('/'+key);
    if (disposed) return;
    if (result.active) {
      unverified.value='上次转写仍占用模型。请等待当前片段保存，稍后重新核对。';
      return;
    }
    unverified.value='';
    audioImport.reset();
    useFile.value=false;
    section.value='transcript';
    postId.value=result.finished ? key : '';
    prior.value='';
    retryReason.value=result.finished ? '' : failure;
    recoveryNotice.value='';
    updated(result);
    if (result.finished || !result.pending) sessionStorage.removeItem(importStorageKey);
    returnToStart();
  } catch (e) {
    if (disposed) return;
    if (!closePending && e instanceof MeetingRequestError && e.code==='missing_meeting') {
      sessionStorage.removeItem(importStorageKey);
      unverified.value='';
      useFile.value=true;
      meeting.value=undefined;
      error.value=audioImport.file ? '尚未保存完整音频，可使用已选文件重新导入。' : '未找到这场会议，请检查历史记录或重新选择文件。';
    } else {
      unverified.value='暂时无法确认录音是否已保存。请检查连接后重新核对，无需重新上传。';
    }
  } finally {
    checkingImport.value=false;
    mode.value='idle';
  }
}
function dismissImport() {
  sessionStorage.removeItem(importStorageKey);
  audioImport.reset();
  unverified.value=retryReason.value='';
  useFile.value=false;
  meeting.value=undefined;
  postId.value=prior.value='';
  void refresh();
}
async function importRecording(existing?: Meeting) {
  if (busy.value || loadingDetail.value || saving.value || disposed || unverified.value) return;
  mode.value='importing';
  player.value?.pause();
  error.value=recoveryNotice.value=retryReason.value='';
  let failure='';
  try {
    await audioImport.run(ensureModel, existing);
  } catch (e) {
    failure=message(e);
  } finally {
    freeModel();
    await closing;
  }
  if (disposed) return;
  if (audioImport.key) {
    await checkImport(audioImport.key, failure || modelError.value);
    return;
  }
  mode.value='idle';
  if (modelError.value) {
    error.value=modelError.value+'。请排除问题后再次点击「导入并转写」。';
    modelError.value='';
    status.value='idle';
  } else if (failure) {
    error.value=audioImport.phase==='upload' ? '音频未保存完整，请检查连接后重新导入。' : failure;
  } else if (audioImport.paused) {
    recoveryNotice.value='已取消导入，未创建会议。';
  }
}
async function recover() {
  const item = meeting.value;
  if (!item || saving.value) return;
  if (item.source==='import') { await importRecording(item); return; }
  saving.value = true;
  error.value = '';
  try {
    await ensureModel();
    const restored = await request<Meeting>('/' + item.id + '/recover', {});
    if (disposed || item.id !== meeting.value?.id) return;
    updated(restored);
    recoveryNotice.value = restored.turns.length > item.turns.length
      ? '已补转已保存的尾段，请核对新增发言的说话人。' : '尾段处理完成，未识别到更多发言。';
  } catch (e) { if (!modelError.value) error.value = message(e); }
  finally { freeModel(); saving.value = false; }
}
let queue = Promise.resolve();
let pending = 0;
let failed = false;

function message(e: unknown) {
  if (e instanceof TypeError || (e instanceof DOMException && e.name==='TimeoutError')) {
    return '连接中断或请求超时，请检查网络和本机服务。';
  }
  if (e instanceof DOMException) {
    if (e.name === 'NotAllowedError') return '麦克风访问被拒绝，请在浏览器的站点权限中允许使用麦克风。';
    if (['NotFoundError','OverconstrainedError','NotReadableError'].includes(e.name)) return '麦克风不可用，请检查连接或重新选择设备。';
  }
  return e instanceof Error ? e.message : '操作失败，请重试';
}
const micPrompt = '麦克风尚未授权。展开麦克风列表，或点击「测试麦克风」并允许访问。';
const micUnavailable = '请使用本机地址或 HTTPS 打开页面并授权麦克风。';
const micHint = ref('');
const requestingMic = ref(false);
let inputVersion = 0;

async function listInputs() {
  const version = ++inputVersion;
  if (!navigator.mediaDevices?.getUserMedia) {
    micHint.value = micUnavailable;
    return;
  }
  try {
    const all = await navigator.mediaDevices.enumerateDevices();
    if (disposed || version !== inputVersion) return;
    const inputs = all.filter(d => d.kind === 'audioinput');
    devices.value = inputs.filter(d => d.deviceId && d.deviceId !== 'default')
      .map((d, i) => ({value: d.deviceId, label: d.label || '麦克风 ' + (i + 1)}));
    if (device.value && !devices.value.some(d => d.value === device.value)) { device.value = ''; testResult.value=''; }
    micHint.value = inputs.some(d => d.label) ? '' : inputs.length ? micPrompt
      : '未检测到麦克风。请检查连接和站点权限，再展开列表重试。';
  } catch {
    if (version === inputVersion) micHint.value = '无法读取麦克风列表，请重新展开列表重试。';
  }
}

async function openMicList() {
  if (busy.value || requestingMic.value || !navigator.mediaDevices?.getUserMedia) return;
  if (!micHint.value && devices.value.length) return;
  requestingMic.value = true;
  ++inputVersion;
  let stream: MediaStream | undefined;
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio: true});
    if (!disposed) await listInputs();
  } catch (e) {
    ++inputVersion;
    micHint.value = message(e);
  } finally {
    stream?.getTracks().forEach(track => track.stop());
    requestingMic.value = false;
  }
}
async function refresh() {
  const version = ++listVersion;
  loadingHistory.value=true;
  historyError.value='';
  try {
    const rows = await request<RecordInfo[]>('');
    if(version===listVersion) history.value = rows;
  } catch(e) { if(version===listVersion) historyError.value=message(e); }
  finally { if(version===listVersion) loadingHistory.value=false; }
}
async function ensureModel() {
  if (status.value==='ready') return;
  await open();
  if (disposed || modelError.value) throw Error(modelError.value || '模型连接已取消');
}
async function open() {
  status.value = 'loading';
  const lease = ++generation;
  failed = false;
  modelError.value = '';
  try {
    await closing;
    if (disposed) return;
    if (closePending) {
      await closeSession();
      if (closePending) throw Error('连接尚未恢复，请稍后重试。');
    }
    await request('/session/open', {});
    if (disposed) { release(); return; }
    if (lease !== generation) return;
    status.value = 'ready';
    timer = window.setInterval(async () => {
      try { await request('/session/ping', {}); }
      catch (e) { if (lease === generation) await lost(e); }
    }, 20000);
  } catch (e) {
    status.value = 'failed';
    modelError.value = message(e);
  }
}
function freeModel(){
  if(status.value!=='ready') return;
  generation++;
  clearInterval(timer);
  status.value='idle';
  closing=closeSession();
}
function release() {
  generation++;
  clearReview();
  clearInterval(timer);
  capture?.close();
  player.value?.pause();
  closing=closeSession();
}
async function lost(e: unknown) {
  if (disposed || (failed && status.value === 'failed')) return;
  if (importing.value) {
    audioImport.paused=true;
    release();
    status.value='failed';
    modelError.value=message(e);
    return;
  }
  const interrupted = recording.value || mode.value === 'stopping';
  failed = true;
  release();
  status.value = 'failed';
  modelError.value = message(e);
  mode.value = 'idle';
  partial.value = undefined;
  closeHistory();
  const id = meeting.value?.id;
  if (id && interrupted) {
    const version=viewVersion;
    await closing;
    if (version!==viewVersion || disposed || meeting.value?.id!==id) return;
    await view(id, false);
    if (meeting.value?.id!==id || disposed) return;
    if (meeting.value.finished) { postId.value=id; modelError.value=''; status.value='idle'; }
    else modelError.value='录制中断，请核对已保存的音频。'+message(e);
  }
  void refresh();
}
function meter(data: Int16Array) {
  const peak = data.reduce((max, n) => Math.max(max, Math.abs(n)), 0);
  volume.value = Math.round(100 * Math.sqrt(peak / 32768));
  if (peak>=32) heard.value=true;
  silent.value = peak < 32 ? silent.value + data.length : 0;
}
async function send(item: Meeting, data?: Int16Array) {
  if (failed || disposed) return;
  const turn = await request<Turn>('/' + item.id + '/audio?offset=' + item.length + (data ? '' : '&finish=true'),
    data ? data.buffer : new ArrayBuffer(0));
  const box = transcript.value?.viewport;
  const follow = !box || box.scrollHeight - box.scrollTop - box.clientHeight < 100;
  item.length = turn.end;
  partial.value = turn.final ? undefined : turn;
  if (turn.final && turn.text) item.turns.push(turn);
  if (box && follow) await nextTick(() => { box.scrollTop = box.scrollHeight; });
}
function startRecording() {
  if (mode.value==='test') endTest();
  void begin(false);
}
async function begin(test: boolean) {
  if (busy.value || loadingDetail.value || status.value==='loading') return;
  section.value='transcript';
  let attempt = generation;
  let requested = false;
  error.value = '';
  startingTest.value=test;
  heard.value=false;
  testResult.value='';
  silent.value = volume.value = 0;
  mode.value = 'preparing';
  player.value?.pause();
  try {
    if (!navigator.mediaDevices?.getUserMedia) throw Error(micUnavailable);
    if (!test) {
      await ensureModel();
      attempt = generation;
    }
    const source = capture = new Capture();
    await source.prepare(device.value, () => {
      error.value = test ? '麦克风已断开，试音已停止。' : '麦克风已断开，录制已停止。';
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
    postId.value = '';
    title.value = '';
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
    freeModel();
    mode.value = 'idle';
    if (modelError.value) return;
    if (e instanceof DOMException && e.name === 'NotAllowedError') micHint.value = message(e);
    else error.value = message(e);
  }
}
function endTest() {
  capture?.close();
  testResult.value=error.value ? '' : heard.value ? '试音结束 · 已检测到声音' : '试音未检测到声音，请检查麦克风后重试。';
  mode.value = 'idle';
}
async function stop() {
  if (mode.value === 'test') return endTest();
  if (!recording.value || !meeting.value) return;
  closeHistory();
  mode.value = 'stopping';
  const item = meeting.value;
  try {
    await capture?.flush();
    await queue;
    if (failed) return;
    try { await send(item); }
    catch (e) {
      // An acknowledgement can be lost after the server committed the final chunk.
      const saved = await request<Meeting>('/'+item.id);
      if (saved.finished) meeting.value=saved;
      else if (saved.active && saved.length===item.length) await send(item);
      else throw e;
    }
    item.finished = true;
    postId.value = item.id;
    if (!dirtyMark.value) editor.value=undefined;
    mode.value = 'idle';
    freeModel();
    void refresh();
  } catch (e) { await lost(e); }
}
const dirtyMark = computed(() => {
  const draft=editor.value;
  return draft && (!draft.id || meeting.value?.marks.find(row=>row.id===draft.id)?.comment!==draft.comment);
});
function discard() {
  return !saving.value && (!selected.value.length || window.confirm('放弃尚未采纳的归属建议？'))
    && (!editingPerson.value || window.confirm('放弃未保存的说话人资料？'))
    && (!dirtyMark.value || window.confirm('放弃尚未保存的标记和评论？'));
}
async function view(id: string, reset = true) {
  const live = recording.value;
  if (reset && (saving.value || (busy.value && !live) || (!live && !discard()))) return;
  const version=++viewVersion;
  loadingDetail.value=true;
  if (reset) { error.value=''; if(status.value==='failed'){status.value='idle';modelError.value='';} }
  try {
    const data = id ? await request<Meeting>('/' + id) : undefined;
    if (version!==viewVersion || disposed) return;
    if (data?.active) throw Error(data.source==='import' ? '录音正在转写，请稍后刷新。' : '这场会议仍在录制，请稍后刷新。');
    if (live) {
      peek.value=data;
      return;
    }
    section.value='transcript';
    player.value?.pause();
    correcting.value = undefined;
    cancelReview();
    editingPerson.value = 0;
    if (id && meeting.value?.id===postId.value && id!==postId.value) prior.value=postId.value;
    if (!id || id===postId.value) prior.value='';
    if (!id) postId.value='';
    retryReason.value='';
    if (data?.source==='import' && data.pending) sessionStorage.setItem(importStorageKey,id);
    else sessionStorage.removeItem(importStorageKey);
    returnToStart();
    resumeAt = 0;
    meeting.value = data;
    showHistory.value=false;
    recoveryNotice.value = '';
    if (reset) editor.value = undefined;
    playPosition.value = playUntil.value = 0;
  } catch (e) { if(version===viewVersion) error.value = message(e); }
  finally { if(version===viewVersion) loadingDetail.value=false; }
}
async function quickMark(){
  const item=meeting.value;
  if (!item?.length || saving.value || !recording.value) return;
  saving.value=true;
  const span={start:Math.max(0,item.length-160000),end:item.length,comment:''};
  try {
    const marks=await request<Mark[]>('/'+item.id+'/marks',span);
    const added=marks.find(m=>!item.marks.some(old=>old.id===m.id));
    item.marks=marks;
    if(added && !editor.value && !peek.value && meeting.value?.id===item.id) editor.value={...added};
  } catch(e) {
    error.value=message(e);
    if(!editor.value) editor.value=span;
  } finally {saving.value=false;}
}
function mark(span?: Span, old?: Mark) {
  const item = meeting.value;
  if (!item || editingPerson.value || saving.value || (dirtyMark.value && !window.confirm('放弃未保存的标记和评论？'))) return;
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
  return [...new Set(people)].join('、') || '时间标记';
}
async function replay(span: Span) {
  const audio = player.value;
  if (!audio || busy.value || !playable.value) return;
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
  if (importing.value || recording.value || selected.value.length || editingPerson.value || dirtyMark.value || mode.value === 'stopping') { e.preventDefault(); e.returnValue = true; }
}
function hide() { if (!disposed) { disposed = true; audioImport.paused=true; release(); } }
function restore(e: PageTransitionEvent) { if (e.persisted) location.reload(); }
onBeforeRouteLeave(async to => {
  if (importing.value) {
    if (checkingImport.value) return true;
    const prompt = transcribing.value || meeting.value
      ? '暂停转写并离开？已保存的音频可稍后继续转写。'
      : finalUpload.value ? '正在保存音频。离开后请回到会议记录核对结果。' : '取消本次操作并离开？未上传完成的音频不会保存。';
    if (!window.confirm(prompt)) return false;
    audioImport.paused=true;
    return true;
  }
  if (!discard() || mode.value === 'preparing' || mode.value === 'stopping') return false;
  if (recording.value) {
    if (!window.confirm('结束录制并保存已收到的音频后离开？')) return false;
    leaving = true;
    await stop();
    if (failed) { leaving = false; syncPage(); return false; }
  }
  if (to.path==='/ai/material' && to.query.meeting===meeting.value?.id) rememberMeeting();
});
onMounted(() => {
  const returning=sessionStorage.getItem('meeting-return');
  sessionStorage.removeItem('meeting-return');
  const unfinished=sessionStorage.getItem(importStorageKey);
  if (route.params.id) {
    const id = String(route.params.id);
    if (id === unfinished) void checkImport(id).then(syncPage);
    else void view(id).then(syncPage);
  } else if (returning && /^[a-f0-9]{32}$/.test(returning)) void view(returning);
  else if (unfinished && /^[a-f0-9]{32}$/.test(unfinished)) {
    audioImport.key=unfinished;
    void checkImport(unfinished);
  }
  void listInputs();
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
    <header class="ui-page-header-shell" :class="{nonsticky:recording}">
      <UiPageHeader :title="pageTitle" back-label="首页">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6"/></svg>
          </span>
        </template>
        <template v-if="status==='loading' && mode!=='preparing' && !importing" #context>
          <span role="status" aria-busy="true" class="model">正在加载本地模型…</span>
        </template>
        <template #actions>
          <div class="row navigation">
            <UiButton v-if="!unverified && (recording || !busy)" variant="ghost" :disabled="requestingMic || saving"
              aria-haspopup="dialog" :aria-expanded="showHistory" @click="toggleHistory">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2"/></svg>
              {{ recording ? '查阅历史' : '历史会议' }}
            </UiButton>
            <UiButton v-if="!busy && meeting && prior" variant="ghost" @click="view(prior)">返回本场会议</UiButton>
            <UiButton v-if="!busy && meeting" variant="secondary" :disabled="saving" @click="view('')">{{meeting.id===postId || prior ? '准备下一场会议' : '返回会议准备'}}</UiButton>
          </div>
        </template>
      </UiPageHeader>
    </header>
    <main :aria-busy="loadingDetail">
      <div v-if="modelError" class="notice row" role="alert">{{ modelError }}<UiButton size="sm" @click="open">重新加载</UiButton></div>
      <div v-if="error && !showHistory" class="notice" role="alert">{{ error }}</div>
      <UiDrawer :open="showHistory" title="历史会议" size="sm" @cancel="closeHistory">
        <div v-if="recording" class="drawer-live">
          <span class="elapsed">录制中 {{ meeting ? clock(meeting.length) : '' }}</span>
          <UiButton size="sm" variant="secondary" :disabled="!meeting?.length || saving" @click="quickMark">标记最近 10 秒</UiButton>
          <UiButton size="sm" variant="danger" @click="stop">结束录制</UiButton>
        </div>
        <small v-if="loadingDetail" role="status">正在读取会议…</small>
        <p v-if="error" role="alert" class="notice">{{ error }}</p>
        <MeetingHistory v-show="!peek" :items="history.filter(row=>!recording || row.id!==meeting?.id)"
          :selected="meeting?.id" :loading="loadingHistory" :error="historyError" :locked="saving || loadingDetail"
          @choose="view" @refresh="refresh"/>
        <template v-if="peek">
          <UiButton variant="ghost" @click="peek=undefined">返回历史列表</UiButton>
          <section class="meeting-peek">
            <small>历史会议 · 录制期间仅可查阅文字</small>
            <h2>{{peek.title}}</h2>
            <small>{{new Date(peek.created).toLocaleString('zh-CN')}} · {{clock(peek.length)}}</small>
            <p v-if="peek.note">{{peek.note}}</p>
            <h3>标记与评论</h3>
            <p v-if="!peek.marks.length">暂无标记</p>
            <p v-for="m in peek.marks" :key="m.id">{{markTime(m.start,m.end)}}　{{m.comment}}</p>
            <h3>转写记录</h3>
            <p v-if="!peek.turns.length">未识别到发言</p>
            <VirtualTranscript v-if="peek.turns.length" :key="peek.id" :turns="peek.turns" compact v-slot="{turn:t}">
              <article>
                <small>{{clock(t.start)}} · {{peek.people?.[t.speaker]?.stakeholder_id ? label(t.speaker, peek) : peek.people?.[t.speaker]?.name || (t.speaker ? '说话人 '+t.speaker : '待确认')}}</small><p>{{t.text}}</p>
              </article>
            </VirtualTranscript>
          </section>
        </template>
      </UiDrawer>
      <small v-if="loadingDetail && !showHistory" role="status">正在读取会议…</small>
      <section v-if="importing" class="panel controls import-panel" aria-label="录音导入进度">
        <h2 v-if="meeting || audioImport.name">{{meeting?.title || audioImport.name}}</h2>
        <template v-if="!checkingImport">
          <div class="row steps" aria-label="导入步骤">
            <span :class="{currentStep:audioImport.phase==='decode' || audioImport.phase==='model'}">1　准备</span>
            <span :class="{currentStep:audioImport.phase==='upload'}">2　保存音频</span>
            <span :class="{currentStep:transcribing}">3　转写</span>
          </div>
          <template v-if="audioImport.phase==='upload' || transcribing">
            <div class="row progress-row">
              <strong>{{transcribing ? '已保存转写进度' : '已上传'}} {{importPercent}}%</strong>
              <small>{{clock(progressSamples)}} / {{clock(audioImport.total)}}</small>
            </div>
            <progress :aria-label="transcribing ? '已保存转写进度' : '上传进度'" :value="progressSamples" :max="audioImport.total"></progress>
            <small v-if="transcribing">{{audioImport.paused ? '当前片段处理后暂停，已保存的发言不会丢失。' : '完整音频已保存。按片段更新进度，暂停后可从历史会议继续。'}}</small>
            <small v-else-if="finalUpload">正在保存最后一段音频。保存后可以暂停，无需重新上传。</small>
            <small v-else>保存完成后自动转写。取消将放弃未上传完的音频。</small>
            <div v-if="transcribing && audioImport.lastText"><small>最近转写</small><p class="note">{{audioImport.lastText}}</p></div>
          </template>
          <progress v-else :aria-label="importStage"></progress>
          <UiButton class="pause-import" variant="secondary" :disabled="audioImport.paused" @click="audioImport.paused=true">
            {{audioImport.paused ? '正在停止…' : transcribing || meeting ? '暂停转写' : finalUpload ? '保存后暂停' : '取消导入'}}
          </UiButton>
        </template>
        <progress v-else aria-label="核对保存结果"></progress>
      </section>
      <section v-else-if="unverified" class="panel controls import-panel">
        <div role="alert">{{unverified}}</div>
        <div class="row">
          <UiButton @click="checkImport(audioImport.key)">重新核对</UiButton>
          <UiButton variant="secondary" @click="dismissImport">返回会议准备</UiButton>
        </div>
      </section>
      <RouterView v-else v-slot="{ Component }">
        <component :is="Component" :key="route.path" :inert="loadingDetail && !recording">
          <template #prepare>
            <div class="controls">
              <div class="row prepare-heading">
                <h2>{{ useFile ? '导入已有录音' : '开始一场会议' }}</h2>
                <span class="stage" :class="{sr:mode==='idle'}" role="status">{{ stage }}</span>
              </div>
              <div class="row switcher" role="group" aria-label="会议来源">
                <UiButton variant="ghost" :aria-pressed="!useFile" :disabled="busy" @click="useFile=false;error=''">现场录制</UiButton>
                <UiButton variant="ghost" :aria-pressed="useFile" :disabled="busy || requestingMic" @click="useFile=true;error=''">导入录音</UiButton>
              </div>
              <template v-if="useFile">
                <input ref="fileInput" hidden type="file" accept="audio/*,.m4a,.wav,.mp3,.flac,.ogg,.webm,.aac" aria-label="录音文件" @change="audioImport.select($event);error=recoveryNotice=''"/>
                <div class="row file-row">
                  <UiButton variant="secondary" @click="fileInput?.click()">{{audioImport.file ? '重新选择' : '选择音频文件'}}</UiButton>
                  <span v-if="audioImport.file">{{audioImport.file.name}} · {{(audioImport.file.size/1048576).toFixed(2)}} MiB</span>
                  <small>支持浏览器可解码的 WAV、MP3、M4A 等，单个文件不超过 256 MiB、4 小时。</small>
                </div>
                <small v-if="recoveryNotice" role="status">{{recoveryNotice}}</small>
                <p v-if="audioImport.fileError" class="notice" role="alert">{{audioImport.fileError}}</p>
                <template v-if="audioImport.file">
                  <UiInput v-model="audioImport.name" label="会议名称" :error="audioImport.name.length>120 ? '会议名称最多 120 字' : false"/>
                  <UiInput v-model="audioImport.date" type="datetime-local" label="会议时间（选填，留空按导入时间排序）"/>
                </template>
                <div class="row">
                  <small class="grow">请确认有权处理此录音。音频转为 WAV 保存在本机，自动转写，不自动发送给外部模型。</small>
                  <UiButton :disabled="!audioImport.file || audioImport.name.length>120 || status==='loading'" @click="importRecording()">导入并转写</UiButton>
                </div>
              </template>
              <template v-else>
                <UiInput v-model="title" label="会议名称（选填）" placeholder="未命名会议" :disabled="busy && mode!=='test'" :error="title.length>120 ? '会议名称最多 120 字' : false" />

                <small v-if="!busy && testResult" role="status">{{testResult}}</small>
                <small v-if="!busy && (requestingMic || micHint)" role="status">
                  {{ requestingMic ? '正在请求麦克风权限，请在浏览器中允许访问…' : micHint }}
                </small>
                <div class="row">
                  <UiSelect v-model="device" @update:model-value="testResult=''" @open="openMicList" label="麦克风" class="grow" :disabled="busy" :options="[{value:'',label:'系统默认麦克风'}, ...devices]" />
                  <UiButton v-if="!busy" variant="secondary" :disabled="requestingMic || loadingDetail" @click="begin(true)">测试麦克风</UiButton>
                  <template v-if="mode==='test'">
                    <meter min="0" max="100" :value="volume" aria-label="麦克风电平" />
                    <span role="status">{{testFeedback}}</span>
                  </template>
                  <UiButton v-if="mode==='test'" variant="secondary" @click="stop">结束测试</UiButton>
                </div>
                <div class="row start-row">
                  <small class="grow">请先取得参会人同意。录音和转写保存在看板主机。</small>
                  <UiButton :disabled="mode==='preparing' || loadingDetail || status==='loading' || requestingMic || title.length>120 || status==='failed'"
                    @click="startRecording">开始录制</UiButton>
                </div>
              </template>
            </div>
          </template>
          <template #live>
            <div v-if="meeting" class="controls live-controls">
              <h2>{{ meeting.title }}</h2>
              <div class="row"><span class="recording-dot"></span><span role="status">{{ recording ? '录制中' : stage }}</span></div>
              <strong class="elapsed">{{ clock(meeting.length) }}</strong>
              <meter min="0" max="100" :value="volume" aria-label="麦克风电平"/>
              <span v-if="silent>=48000" role="status">未收到声音，请检查麦克风</span>
              <div class="row live-buttons">
                <UiButton variant="secondary" :disabled="!recording || !meeting.length || saving" @click="quickMark">标记最近 10 秒</UiButton>
                <UiButton variant="danger" :disabled="!recording" @click="stop">结束录制</UiButton>
              </div>
            </div>
          </template>
          <template #tools>
            <div v-if="meeting" class="controls tools">
              <div class="row">
                <div class="meeting-name">
                  <h2>{{ meeting.title }}</h2>
                  <MeetingManage :key="meeting.id" :item="meeting" :locked="locked" :pending="canRecover" :playable="playable"
                    @busy="saving=$event" @updated="updated" @removed="removed" @recover="recover"/>
                </div>
                <UiButton class="mobile-tools" size="sm" variant="secondary" :aria-expanded="toolsOpen || toolsRequired"
                  :disabled="toolsRequired" @click="toolsOpen=!toolsOpen">{{toolsOpen || toolsRequired ? '收起操作' : '会议操作'}}</UiButton>
              </div>
              <span v-if="stage!=='历史会议'" class="stage sr" role="status">{{ stage }}</span>
              <div class="meeting-meta">
                <small>{{ meeting.time_is_import ? '导入时间' : '会议时间' }}
                  <time :datetime="new Date(meeting.created).toISOString()" :title="new Date(meeting.created).toLocaleString('zh-CN')">{{ meetingDate.format(meeting.created) }}</time>
                </small>
                <div class="row meeting-tags">
                  <UiTag>{{ meeting.source==='import' ? '导入录音' : '现场录制' }}</UiTag>
                  <UiBadge v-if="meeting.finished" variant="ok">已转写</UiBadge>
                  <UiBadge v-else variant="warn">{{ meeting.source==='import' ? (canRecover ? stage : '转写未完成') : '录制中断' }}</UiBadge>
                  <small class="duration">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
                      <circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>
                    </svg>
                    <span class="sr">时长</span>{{ meeting.length < 3600*16000 ? clock(meeting.length).slice(3) : clock(meeting.length) }}
                  </small>
                  <UiBadge v-if="meeting.audio_state==='removed'" variant="warn">录音已删除</UiBadge>
                  <UiBadge v-else-if="meeting.audio_state==='missing'" variant="danger">录音文件缺失</UiBadge>
                </div>
              </div>
              <p v-if="meeting.note" class="note preview">{{meeting.note}}</p>
              <div class="controls tool-body" :class="{expanded:toolsOpen || toolsRequired}">
                <div v-if="canRecover" class="row resume">
                  <div v-if="meeting.source==='import'" class="grow">
                    <div v-if="retryReason" class="notice" role="alert">{{retryReason}}</div>
                    <strong>已保存 {{percent(meeting.recognized || 0,meeting.length)}}% · {{clock(meeting.recognized || 0)}} / {{clock(meeting.length)}}</strong>
                    <progress aria-label="已保存转写进度" :value="meeting.recognized || 0" :max="meeting.length"></progress>
                    <small>完整音频已保存。继续后保留已有发言和标记，新增说话人编号请在完成后复核。</small>
                  </div>
                  <small v-else>尾段未转写。补转会保留原有发言和标记。</small>
                  <UiButton size="sm" :loading="saving" :disabled="status==='loading' || !!review || !!editor || !!editingPerson" @click="recover">{{meeting.source==='import' ? '继续转写' : '补转中断尾段'}}</UiButton>
                </div>
                <small v-if="recoveryNotice" role="status">{{ recoveryNotice }}</small>
                <MeetingPlayer v-if="playable" class="rail-player" ref="playback" :key="meeting.id" :length="meeting.length"
                  :src="base+'/'+meeting.id+'/audio'+audioQuery" :position="playPosition"
                  @loaded="restorePlayback" @position="position" @seeked="transcript?.seek($event)"
                  @pause="playUntil=0" @seek="playUntil=0"/>
                <div class="row handoff" role="group" aria-label="会后操作">
                  <UiButton v-if="playable && enhanced.status?.audio" variant="secondary" role="switch"
                    :aria-checked="enhanced.audio" aria-label="使用降噪录音" :title="enhanced.audio ? '切换到原始录音' : '切换到降噪录音'"
                    @click="changeRecording(!enhanced.audio)"><MeetingActionIcon name="denoise"/>智能降噪</UiButton>
                  <UiButton v-else variant="secondary" :disabled="!meeting.finished || !playable || locked || enhancing"
                    @click="enhanced.update('audio')"><MeetingActionIcon name="denoise"/>智能降噪</UiButton>
                  <UiButton v-if="enhanced.status?.edits && enhanced.count" variant="secondary" role="switch"
                    :aria-checked="enhanced.text" aria-label="使用高级转写稿" :title="enhanced.text ? '切换到原始转写稿' : '切换到高级转写稿'"
                    @click="enhanced.text=!enhanced.text"><MeetingActionIcon name="transcribe"/>高级转写</UiButton>
                  <UiButton v-else variant="secondary" :disabled="!meeting.finished || !meeting.turns.length || locked || enhancing"
                    @click="enhanced.update('text')"><MeetingActionIcon name="transcribe"/>高级转写</UiButton>
                  <RouterLink v-if="meeting.turns.length && !locked" class="ui-btn ui-btn--secondary" data-testid="meeting-import"
                    :to="{path:'/ai/material',query:{meeting:meeting.id}}"><MeetingActionIcon name="project"/>导入项目资料</RouterLink>
                  <UiButton v-else variant="secondary" disabled><MeetingActionIcon name="project"/>导入项目资料</UiButton>
                  <a v-if="canExport" class="ui-btn ui-btn--secondary" download title="Markdown"
                    :href="base+'/'+meeting.id+'/transcript'+textQuery"><MeetingActionIcon name="export"/>{{ enhanced.text && enhanced.count ? '导出高级转写稿' : '导出转录稿' }}</a>
                  <UiButton v-else variant="secondary" disabled><MeetingActionIcon name="export"/>导出转录稿</UiButton>
                  <a v-if="playable" class="ui-btn ui-btn--secondary" download
                    :href="base+'/'+meeting.id+'/audio?download=true'+(enhanced.audio ? '&enhanced=true' : '')"><MeetingActionIcon name="download"/>{{ enhanced.audio ? '下载降噪录音' : '下载录音' }}</a>
                  <UiButton v-else variant="secondary" disabled><MeetingActionIcon name="download"/>下载录音</UiButton>
                  <div id="meeting-analysis-tools">
                    <UiButton v-if="!meeting.turns.length" variant="secondary" disabled><MeetingActionIcon name="analysis"/>会议纪要</UiButton>
                  </div>
                </div>
                <small v-if="!canExport">{{ selected.length ? '采纳或取消所选建议后可导出' : '保存或取消编辑后可导出' }}</small>
                <div v-if="!meeting.turns.length || enhanced.running || enhanced.error || enhanced.status?.edits || canRecover" class="row feedback">
                  <small v-if="!meeting.turns.length && !canRecover">未识别到发言，无法生成纪要或导入项目。{{playable ? '可回听录音核对。' : ''}}</small>
                  <template v-if="meeting.finished">
                    <small v-if="enhanced.running" role="status" aria-busy="true">{{ enhanced.status?.kind==='audio' ? '正在生成降噪录音' : '本机 Ollama 正在清理口头语和无意义短句' }} · {{ enhanced.status?.progress }}%</small>
                    <template v-else-if="enhanced.error">
                      <small role="alert" class="notice">{{ enhanced.error }}</small>
                      <UiButton v-if="!enhanced.status" variant="ghost" @click="enhanced.update()">刷新状态</UiButton>
                    </template>
                    <small v-else-if="enhanced.status?.edits" role="status">{{ enhancementSummary(enhanced.count, enhanced.droppedCount) }}</small>

                  </template>
                  <small v-if="canRecover && meeting.source==='import'">转写未完成，导出、分析和导入项目仅使用已保存的内容。</small>
                  <small v-else-if="enhanced.text && enhanced.count">纪要分析和资料导入仍使用原稿；导出高级转写稿不含已折叠短句。</small>
                </div>
                <section v-if="identities.length" class="rail-block controls" aria-label="会后整理">
                  <h2>说话人资料</h2>
                  <small v-if="correcting || selected.length || canRecover">更正说话人或补转新增发言后，原分析可能失效。</small>
                  <div v-if="identities.length" class="row people">
                    <UiButton v-for="id in identities" :title="'编辑'+label(id)+'的资料'" :key="id" variant="ghost" :disabled="saving || !!editingPerson || !!editor" @click="editingPerson=id">
                      {{ label(id) }}{{ !meeting.people?.[id]?.stakeholder_id && meeting.people?.[id]?.role ? ' · '+meeting.people[id].role : '' }}
                    </UiButton>
                  </div>
                  <SpeakerDetails v-if="editingPerson" :id="meeting.id" :number="editingPerson" :person="meeting.people?.[editingPerson]"
                    @saved="savedPerson" @cancel="editingPerson=0" @saving="saving=$event" />
                </section>
              </div>
            </div>
          </template>
          <template #reading>
            <template v-if="meeting">
              <UiTabs v-model="section" :tabs="tabs" aria-label="会后工作区" />
              <MeetingMinutesV2 v-if="meeting.turns.length" :key="meeting.id"
                :section="section" :meeting="meeting" :label="label" :locked="locked"
                @replay="replay" @show="section='minutes'"/>
            </template>
          </template>
          <template #transcript>
            <section v-if="meeting" v-show="section==='transcript'" class="transcript" role="tabpanel" aria-label="转录文字">
              <div class="row transcript-heading">
                <h2 class="grow">{{ live ? '实时转录' : '发言记录' }}</h2>
                <UiTooltip v-if="visibleTurns?.length || transcript?.searching" :content="transcript?.searching ? '关闭查找' : '查找'">
                  <UiButton variant="ghost" size="sm" class="find-turn"
                    :aria-label="transcript?.searching ? '关闭查找' : '查找'" :aria-expanded="!!transcript?.searching"
                    @click="transcript?.toggleSearch()">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                      stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
                      <circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6"/>
                    </svg>
                  </UiButton>
                </UiTooltip>
                <UiButton v-if="!busy && playable && !review && meeting.turns.length" variant="ghost" size="sm" :disabled="saving || !!editingPerson || !!editor || status==='loading'" @click="analyze">复合说话人</UiButton>
              </div>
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
              <VirtualTranscript ref="transcript" :turns="visibleTurns || []" :live="live" :active="section==='transcript'"
                :edits="enhanced.text ? enhanced.status?.edits : null">
                <template #default="{turn:t}">
                  <article :class="{active: !busy && playPosition>=t.start && playPosition<t.end && playPosition>0, dropped: isDropped(t.start)}">
                    <div class="row byline">
                      <UiSelect v-if="correcting===t" class="identity" label="更正说话人" :options="speakers" :model-value="t.speaker" :disabled="saving" @update:model-value="assign(t, Number($event))" />
                      <strong v-else>{{ label(t.speaker) }}</strong>
                      <small class="grow">{{ clock(t.start) }}{{ t.manual ? ' · 已确认' : '' }}</small>
                      <div class="row turn-actions">
                        <UiButton v-if="!busy" variant="ghost" size="sm" :disabled="saving || !!editingPerson || review?.changes===null || !!selected.length"
                          :aria-label="correcting===t ? '取消' : '更正说话人'" :title="correcting===t ? '取消' : '更正说话人'"
                          @click="correcting=correcting===t ? undefined : t">
                          <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path v-if="correcting===t" d="M6 6l12 12M18 6 6 18"/>
                            <g v-else><circle cx="9" cy="7" r="3.5"/><path d="M2 20v-2a6 6 0 0 1 9-5.2M13 20l.5-3 6.5-6.5 2.5 2.5-6.5 6.5Z"/></g>
                          </svg>
                        </UiButton>
                        <UiButton v-if="!busy && playable" variant="ghost" size="sm" aria-label="回听" title="回听" @click="replay(t)">
                          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.8a1 1 0 0 1 1.5-.9l12 7.2a1 1 0 0 1 0 1.8l-12 7.2A1 1 0 0 1 7 19.2Z"/></svg>
                        </UiButton>
                        <UiButton variant="ghost" size="sm" aria-label="标记发言" title="标记发言" :disabled="!!editingPerson" @click="mark(t)">
                          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4.5L5 21V4a1 1 0 0 1 1-1Z"/></svg>
                        </UiButton>
                      </div>
                    </div>
                    <div v-if="isDropped(t.start)" class="dropped-turn">
                      <button type="button" class="dropped-toggle" :aria-expanded="expandedDrops.has(t.start)"
                        :aria-controls="'drop-text-'+t.start"
                        title="仅高级转写稿折叠，录音和原稿未改动" @click="toggleDrop(t.start)">
                        <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" :class="{open: expandedDrops.has(t.start)}"><path d="M9 6l6 6-6 6"/></svg>
                        <span>{{ expandedDrops.has(t.start) ? '收起无意义发言' : '已折叠无意义发言：'+t.text }}</span>
                      </button>
                      <p v-if="expandedDrops.has(t.start)" :id="'drop-text-'+t.start" class="dropped-text">{{ t.text }}</p>
                    </div>
                    <p v-else>{{ enhanced.text ? (enhanced.status?.edits?.[t.start] ?? t.text) : t.text }}</p>
                    <template v-if="changes.has(t.start)">
                      <label v-if="changes.get(t.start)" class="suggestion"><input v-model="selected" :value="t.start" type="checkbox" :disabled="saving" /> 建议改为 {{ label(changes.get(t.start)!) }}</label>
                      <small v-else>语音重叠或证据不足，请回听后手动更正。</small>
                    </template>
                  </article>
                </template>
                <template #tail>
                  <p v-if="!meeting.turns.length && !partial?.text" class="empty">{{ !live ? '未识别到发言' : mode==='stopping' ? '正在整理最后一段发言…' : heard ? '已收到声音，等待转写…' : '等待语音输入…' }}</p>
                  <article v-if="partial?.text">
                    <div class="row byline"><small>{{ clock(partial.start) }}</small><strong>转写中</strong></div>
                    <p>{{ partial.text }}</p>
                  </article>
                </template>
              </VirtualTranscript>
            </section>
          </template>
          <template #marks>
            <section v-if="meeting" class="rail-block marks" :class="{expanded:live || toolsOpen || toolsRequired}">
              <div class="row"><h2>标记与评论 · {{ meeting?.marks.length || 0 }}</h2>
                <small v-if="editor?.id" role="status">{{dirtyMark ? '评论尚未保存' : '时间标记已保存'}}</small>
              </div>
              <div class="mark-list">
                <small v-if="!editor && !meeting.marks.length">暂无标记</small>
                <form v-if="editor" class="mark-form" @submit.prevent="saveMark">
                  <strong>{{ who(editor) }}</strong>
                  <small>{{markTime(editor.start,editor.end)}}</small>
                  <UiTextarea v-model="editor.comment" label="评论（可选）" :disabled="saving" :error="editor.comment.length>2000 ? '评论最多 2000 字' : false" />
                  <div class="row">
                    <UiButton type="submit" :loading="saving" :disabled="editor.comment.length>2000">{{editor.id ? '保存评论' : '保存标记'}}</UiButton>
                    <UiButton variant="ghost" :disabled="saving" @click="editor=undefined">{{editor.id && !dirtyMark ? '完成' : '取消'}}</UiButton>
                  </div>
                </form>
                <div class="annotation" v-for="m in meeting.marks.filter(mark=>!editor?.id || mark.id!==editor.id)" :key="m.id">
                  <strong>{{ who(m) }}</strong>
                  <p>{{markTime(m.start,m.end)}}</p>
                  <p v-if="m.comment">{{ m.comment }}</p>
                  <div class="row">
                    <UiButton v-if="!busy && playable" size="sm" variant="secondary" @click="replay(m)">回听标记</UiButton>
                    <UiButton size="sm" variant="ghost" :disabled="!!editingPerson" @click="mark(m,m)">编辑评论</UiButton>
                  </div>
                </div>
              </div>
            </section>
          </template>
        </component>
      </RouterView>
    </main>
  </div>
</template>
<style src="../features/meetings/meeting.css"></style>
