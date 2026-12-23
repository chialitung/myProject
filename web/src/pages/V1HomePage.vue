<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ApiError } from '../api/client';
import { useHomeBoardStore, recordKey, type KeyPeriod, type RiskPeriod } from '../stores/homeBoard';
import { useSessionStore } from '../stores/session';
import { openCopilot } from '../features/ai/copilotBus';
import V1Gantt from '../features/home-v1/V1Gantt.vue';
import V1RecordEditor from '../features/home-v1/V1RecordEditor.vue';
import V1RecordListView from '../features/home-v1/V1RecordListView.vue';
import V1StageEditor from '../features/home-v1/V1StageEditor.vue';
import type { HomeRisk, HomeStage, HomeTask } from '../features/home-v1/types';

const MaterialStudio = defineAsyncComponent(() => import('../features/ai/MaterialStudio.vue'));
import {
  AGENDA_TYPE, RISK_STATUS, STAGE_MAP, STATUS_TEXT, TASK_TEXT, addDays, escapeHtml, fmtFull, fmtMD, mdBlock, mdInline, mdText, riskTitle, stageName, taskAlertLabels, taskAlerts, taskScheduleText,
} from '../features/home-v1/v1Utils';
import {
  createModule, deleteModule, deleteRecord, deleteStage, reorderModules, updateModule,
} from '../features/home-v1/boardApi';

type RecordKind = 'task' | 'risk' | 'agenda';

interface EditorHandle {
  isDirty: () => boolean;
  save: () => Promise<boolean>;
}

interface StackEntry {
  uid: string;
  kind: 'record' | 'stage' | 'add-stage' | 'messages' | 'list';
  recordKind?: RecordKind;
  recordId?: number | null;
  listKind?: 'task' | 'risk' | 'agenda';
  stageId?: number;
  moduleId?: number;
  preset?: Record<string, unknown>;
  label: string;
  width: number;
}

const store = useHomeBoardStore();
const session = useSessionStore();
const route = useRoute();
const router = useRouter();

const mainRef = ref<HTMLElement | null>(null);
const wsRef = ref<HTMLElement | null>(null);
const insightsGroupRef = ref<HTMLElement | null>(null);
const metricDlgRef = ref<HTMLDialogElement | null>(null);
const aiMaterialDlgRef = ref<HTMLDialogElement | null>(null);
const aiMaterialOpen = ref(false);

function openAiMaterialModal() {
  insightsOpen.value = false;
  aiMaterialOpen.value = true;
  void nextTick(() => {
    const dlg = aiMaterialDlgRef.value;
    if (dlg && !dlg.open) dlg.showModal();
  });
}

function closeAiMaterialModal() {
  aiMaterialDlgRef.value?.close();
}

function onAiModalOpenRecord(kind: string, id: number) {
  closeAiMaterialModal();
  const k: RecordKind = kind === 'risk' || kind === 'agenda' ? kind : 'task';
  void store.load();
  openRecordDrawer(k, id);
}
const choiceDlgRef = ref<HTMLDialogElement | null>(null);
const deleteDlgRef = ref<HTMLDialogElement | null>(null);
const leaveDlgRef = ref<HTMLDialogElement | null>(null);
const conflictDlgRef = ref<HTMLDialogElement | null>(null);
const moduleDlgRef = ref<HTMLDialogElement | null>(null);
const messagesDlgRef = ref<HTMLDialogElement | null>(null);

const toastText = ref('');
const toastErr = ref(false);
const toastVisible = ref(false);
let toastTimer: ReturnType<typeof setTimeout> | null = null;

function toast(msg: string, isErr = false) {
  toastText.value = msg;
  toastErr.value = isErr;
  toastVisible.value = true;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastVisible.value = false; }, 2800);
}

const insightsOpen = ref(false);
const stack = ref<StackEntry[]>([]);
const isDrawerOpen = computed(() => stack.value.length > 0);
const topEntry = computed(() => stack.value[stack.value.length - 1]);
const currentWsWidth = computed(() => topEntry.value?.width || 560);
const editorRefs = new Map<string, EditorHandle>();

function bindEditorRef(uid: string, el: unknown) {
  if (el) editorRefs.set(uid, el as EditorHandle);
  else editorRefs.delete(uid);
}

function makeUid() {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

let openerElement: HTMLElement | null = null;
let metricOrigin: number | null = null;

const names = computed(() => store.mentionNames);
const metricsBundle = computed(() => store.indexes.metricsBundle);
const kwRows = computed(() => store.indexes.taskBuckets[store.keyPeriod]);
const riskRows = computed(() => store.indexes.riskBuckets[store.riskPeriod]);
const agendaRows = computed(() => store.indexes.pendingAgendas);

const kwLimit = ref(12);
const riskLimit = ref(12);
const agendaLimit = ref(12);
watch(() => store.keyPeriod, () => { kwLimit.value = 12; });
watch(() => store.riskPeriod, () => { riskLimit.value = 12; });
watch(() => store.agendaByDue, () => { agendaLimit.value = 12; });

const kwShown = computed(() => kwRows.value.slice(0, kwLimit.value));
const riskShown = computed(() => riskRows.value.slice(0, riskLimit.value));
const agendaShown = computed(() => agendaRows.value.slice(0, agendaLimit.value));

const kwEmptyText = computed(() => ({
  all: '截至下周末没有待办工作项。', late: '没有逾期工作项。', week: '本周没有即将到期的工作项。', next: '下周没有到期的工作项。',
}[store.keyPeriod]));

const kwTitleTip = computed(() => `已逾期 / 本周 ${store.today} 至 ${store.indexes.sunday} / 下周 ${addDays(store.indexes.sunday, 1)} 至 ${store.indexes.until}`);

const messageCount = computed(() => store.indexes.alertItems.length);
const msgFilter = ref<'all' | 'late' | 'start' | 'pending'>('all');
const msgCounts = computed(() => {
  const items = store.indexes.alertItems;
  return {
    all: items.length,
    late: items.filter((x) => x.alerts.lateDays).length,
    start: items.filter((x) => x.alerts.shouldStart).length,
    pending: items.filter((x) => x.alerts.pending).length,
  };
});
const msgShown = computed(() => store.indexes.alertItems.filter((x) =>
  msgFilter.value === 'all' ||
  (msgFilter.value === 'late' && x.alerts.lateDays) ||
  (msgFilter.value === 'start' && x.alerts.shouldStart) ||
  (msgFilter.value === 'pending' && x.alerts.pending),
));

function taskFlags(task: HomeTask) {
  return taskScheduleText(task, store.today);
}
function taskAlertTags(task: HomeTask) {
  return taskAlertLabels(task, store.today);
}
function riskSummaryBody(r: HomeRisk) {
  const description = String(r.desc || '').trim();
  return {
    text: description,
    long: description.length > 48 || description.includes('\n'),
    inlineHtml: mdInline(description, names.value),
    blockHtml: mdBlock(description, names.value),
  };
}
function onRiskSummaryToggle(id: number, event: Event) {
  const open = (event.target as HTMLDetailsElement).open;
  if (open) store.openRiskDetails.add(id);
  else store.openRiskDetails.delete(id);
}
function onMiniRowClick(event: MouseEvent, kind: RecordKind, id: number) {
  const target = event.target as HTMLElement | null;
  if (target?.closest('summary, a, .more-menu, details .controls')) return;
  if (target?.closest('details[open]') && !target?.closest('.mini-title')) return;
  openRecordDrawer(kind, id);
}
function agendaMetaHtml(x: { id: number; moduleId?: number | null; stageId?: number | null; owner?: string }) {
  const peers = store.relatedCount(recordKey('agenda', x.id));
  const parts = [x.moduleId || x.stageId || x.owner ? store.homePathHtml(x) : '', peers ? '关联 ' + peers + ' 条记录' : ''].filter(Boolean);
  return parts.join(' · ');
}

function openRecordDrawer(kind: RecordKind, id: number | null, opts: { preset?: Record<string, unknown>; pushChild?: boolean } = {}) {
  if (opts.pushChild && stack.value.length) openerElement = (document.activeElement as HTMLElement | null) || openerElement;
  else if (!stack.value.length) openerElement = (document.activeElement as HTMLElement | null);
  const label = kind === 'task' ? '工作项' : kind === 'risk' ? '风险点' : '事项';
  const entry: StackEntry = {
    uid: makeUid(), kind: 'record', recordKind: kind, recordId: id ?? null,
    preset: opts.preset, label, width: 560,
  };
  stack.value = opts.pushChild && stack.value.length ? [...stack.value, entry] : [entry];
  if (id) {
    void router.replace({ query: { ...route.query, rec: recordKey(kind, id) } }).catch(() => undefined);
  }
}

function openStageDrawer(stageId: number, pushChild = false) {
  const st = store.indexes.stageById.get(stageId);
  if (!st) return;
  const entry: StackEntry = { uid: makeUid(), kind: 'stage', stageId, label: mdText(stageName(st)), width: 480 };
  stack.value = pushChild && stack.value.length ? [...stack.value, entry] : [entry];
}

function openAddStageDrawer(moduleId: number) {
  const entry: StackEntry = { uid: makeUid(), kind: 'add-stage', moduleId, label: '新增阶段', width: 480 };
  stack.value = [...stack.value, entry];
}

function openMessagesDrawer() {
  msgFilter.value = 'all';
  messagesDlgRef.value?.showModal();
}

function entryIsDirty(): boolean {
  const top = topEntry.value;
  if (!top) return false;
  return editorRefs.get(top.uid)?.isDirty() ?? false;
}

function entrySave(): Promise<boolean> {
  const top = topEntry.value;
  const h = top ? editorRefs.get(top.uid) : undefined;
  return h ? h.save() : Promise.resolve(false);
}

let leaveCallback: (() => void) | null = null;
let leaveCanSave = false;
const leaveTitle = ref('当前记录');
const leaveSummary = ref('本次未保存：字段修改');

function requestBack() {
  if (document.querySelector('dialog[open]')) return;
  const top = topEntry.value;
  if (!top) return;
  const dirty = entryIsDirty();
  if (!dirty) {
    if (stack.value.length > 1) stack.value = stack.value.slice(0, -1);
    else closeAllImmediate();
    return;
  }
  const isSwitch = false;
  leaveTitle.value = top.kind === 'record' ? top.label : (top.kind === 'stage' ? top.label : '新增阶段');
  leaveSummary.value = top.kind === 'record' ? '本次未保存：字段修改、进展填写中或关联修改' : '本次未保存：阶段状态或排期';
  leaveCanSave = true;
  leaveCallback = () => {
    if (stack.value.length > 1) stack.value = stack.value.slice(0, -1);
    else closeAllImmediate();
  };
  void isSwitch;
  leaveDlgRef.value?.showModal();
}

function closeAllImmediate() {
  stack.value = [];
  editorRefs.clear();
  if (route.query.rec !== undefined) {
    const next = { ...route.query };
    delete next.rec;
    void router.replace({ query: next }).catch(() => undefined);
  }
  const back = metricOrigin;
  metricOrigin = null;
  if (back !== null) {
    void nextTick(() => openMetric(back));
  }
}

function onLeaveDiscard() {
  leaveDlgRef.value?.close();
  leaveCallback?.();
  leaveCallback = null;
}

async function onLeaveSave() {
  const ok = await entrySave();
  if (ok) {
    leaveDlgRef.value?.close();
    leaveCallback?.();
    leaveCallback = null;
  }
}

watch(isDrawerOpen, (open) => {
  if (mainRef.value) mainRef.value.inert = open;
  if (typeof document !== 'undefined') document.body.style.overflow = open ? 'hidden' : '';
  if (!open && openerElement?.isConnected) {
    openerElement.focus({ preventScroll: true });
    openerElement = null;
  }
});

function onRecordSaved(payload: { kind: RecordKind; id: number; isNew: boolean }) {
  if (payload.isNew && topEntry.value) {
    const top = topEntry.value;
    const replaced: StackEntry = { ...top, recordKind: payload.kind, recordId: payload.id, preset: undefined, uid: makeUid() };
    stack.value = [...stack.value.slice(0, -1), replaced];
    void router.replace({ query: { ...route.query, rec: recordKey(payload.kind, payload.id) } }).catch(() => undefined);
  }
}

function onStageSaved(_stageId?: number) {
  if (topEntry.value?.kind === 'add-stage') closeAllImmediate();
}

function onEditorOpenRecord(kind: RecordKind, id: number, preset?: Record<string, unknown>) {
  if (id) openRecordDrawer(kind, id, { pushChild: true });
  else openRecordDrawer(kind, null, { preset, pushChild: true });
}

// Metric details dialog
const metricIndex = ref(0);
const metricShown = ref(24);
const metricItem = computed(() => metricsBundle.value.metrics[metricIndex.value]);
const metricViewRows = computed(() => {
  const item = metricItem.value;
  const isStage = item.tone !== 'risk';
  const list = item.rows.slice();
  if (item.tone === 'danger' || item.tone === 'warn') {
    list.sort((a, b) => {
      const sa = a as HomeStage, sb = b as HomeStage;
      return (sa.planEnd || '').localeCompare(sb.planEnd || '') || sa.id - sb.id;
    });
  }
  return list.map((raw) => {
    if (isStage) {
      const s = raw as HomeStage;
      const path = mdText(store.indexes.moduleById.get(s.moduleId)?.name);
      const overdue = s.status !== 'done' && (s.planEnd || '') < store.today;
      return {
        id: s.id, row: s,
        name: mdText(stageName(s)),
        tagClass: `tag stage ${s.status === 'done' ? 'done' : overdue ? 'overdue' : s.status}`,
        tagText: overdue ? '已逾期' : (STATUS_TEXT[s.status] || s.status),
        meta: [path, s.owner || '', overdue ? (STATUS_TEXT[s.status] || s.status) : '', s.planEnd || ''].filter(Boolean).join(' · '),
      };
    }
    const r = raw as HomeRisk;
    return {
      id: r.id, row: r,
      name: riskTitle(r),
      tagClass: 'tag risk',
      tagText: '风险',
      meta: [store.riskPath(r), r.owner || '', RISK_STATUS[r.status] || r.status, r.due || ''].filter(Boolean).join(' · '),
    };
  });
});
const metricShownRows = computed(() => metricViewRows.value.slice(0, metricShown.value));

function openMetric(index: number) {
  metricIndex.value = index;
  metricShown.value = 24;
  metricDlgRef.value?.showModal();
}

function onMetricRowClick(m: { id: number; row: HomeStage | HomeRisk }) {
  if (metricItem.value.tone === 'risk') {
    metricDlgRef.value?.close();
    metricOrigin = metricIndex.value;
    openRecordDrawer('risk', m.id);
  } else {
    metricDlgRef.value?.close();
    metricOrigin = metricIndex.value;
    openStageDrawer(m.id);
  }
}

function onListArrowKeys(event: KeyboardEvent) {
  if (event.isComposing || !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const box = (event.currentTarget as HTMLElement).querySelector('#metric-list, #stage-choice-list') as HTMLElement || (event.currentTarget as HTMLElement);
  const items = Array.from(box.querySelectorAll<HTMLButtonElement>('button')).filter((b) => b.id !== 'metric-more');
  const i = items.indexOf(event.target as HTMLButtonElement);
  if (!items.length) return;
  const step = event.key === 'ArrowDown' ? i + 1 : (i <= 0 ? items.length : i) - 1;
  items[(step + items.length) % items.length]?.focus();
}

// Stage choice dialog
const choiceStages = ref<HomeStage[]>([]);
const choiceCurrentId = ref(0);
const choiceNote = ref('');
const choiceDlg = ref<HTMLDialogElement | null>(null);

function openStageChoice(stages: HomeStage[], currentId: number) {
  choiceStages.value = stages;
  choiceCurrentId.value = currentId;
  const cur = stages.find((s) => s.id === currentId);
  const mName = cur ? store.indexes.moduleById.get(cur.moduleId)?.name || '' : '';
  choiceNote.value = `${mdText(mName)} · 此处有 ${stages.length} 个重叠阶段`;
  choiceDlgRef.value?.showModal();
  void nextTick(() => {
    (choiceDlgRef.value?.querySelector(`[data-stage-choice="${currentId}"]`) as HTMLElement | null)?.focus();
  });
}

function choiceMeta(s: HomeStage) {
  return [s.planStart + ' → ' + s.planEnd, `${(Math.round((Date.parse(s.planEnd || '') - Date.parse(s.planStart || '')) / 86400000) + 1)} 天`, STATUS_TEXT[s.status], s.isEstimated ? '推算排期' : ''].filter(Boolean).join(' · ');
}

// Delete confirmation dialog
interface DeleteTarget {
  kind: 'record' | 'stage' | 'module';
  recKind?: RecordKind;
  id: number;
  title: string;
  name: string;
  nameRequired: boolean;
}
const deleteTarget = ref<DeleteTarget | null>(null);
const deleteNameInput = ref('');
const deleteBusy = ref(false);
const deleteConfirmEnabled = computed(() => {
  const t = deleteTarget.value;
  if (!t || deleteBusy.value) return false;
  return t.nameRequired ? deleteNameInput.value.trim() === t.name : true;
});

function promptDeleteRecord(kind: RecordKind, id: number, title: string) {
  deleteTarget.value = { kind: 'record', recKind: kind, id, title, name: title, nameRequired: false };
  deleteNameInput.value = '';
  deleteDlgRef.value?.showModal();
}

function promptDeleteStage(stage: HomeStage) {
  const name = stageName(stage);
  deleteTarget.value = { kind: 'stage', id: stage.id, title: name, name: name || String(stage.id), nameRequired: true };
  deleteNameInput.value = '';
  deleteDlgRef.value?.showModal();
}

function promptDeleteModule(id: number, name: string) {
  deleteTarget.value = { kind: 'module', id, title: name, name, nameRequired: true };
  deleteNameInput.value = '';
  deleteDlgRef.value?.showModal();
}

async function confirmDelete() {
  const t = deleteTarget.value;
  if (!t || !deleteConfirmEnabled.value) return;
  deleteBusy.value = true;
  try {
    if (t.kind === 'record' && t.recKind) {
      await deleteRecord(t.recKind, t.id, store.revision);
      closeAllImmediate();
    } else if (t.kind === 'stage') {
      await deleteStage(t.id, t.name, store.revision);
      stack.value = stack.value.filter((e) => !(e.kind === 'stage' && e.stageId === t.id));
    } else {
      await deleteModule(t.id, t.name, store.revision);
    }
    await store.load();
    deleteDlgRef.value?.close();
    toast('已删除「' + t.title + '」');
  } catch (err) {
    toast((err as Error)?.message || '删除失败', true);
  } finally {
    deleteBusy.value = false;
  }
}

// Leave & conflict dialogs
let conflictHandlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> } | null = null;
const conflictBusy = ref(false);
function onNeedConflict(handlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> }) {
  conflictHandlers = handlers;
  conflictDlgRef.value?.showModal();
}
async function onConflictKeepMine() {
  if (!conflictHandlers || conflictBusy.value) return;
  conflictBusy.value = true;
  try {
    const ok = await conflictHandlers.reloadMine();
    if (ok) conflictDlgRef.value?.close();
  } finally {
    conflictBusy.value = false;
  }
}
async function onConflictTakeLatest() {
  if (!conflictHandlers || conflictBusy.value) return;
  conflictBusy.value = true;
  try {
    await conflictHandlers.latestMine();
    conflictDlgRef.value?.close();
  } finally {
    conflictBusy.value = false;
  }
}

// All-list workspace view (全部 buttons)
function openListDialog(kind: 'task' | 'risk' | 'agenda') {
  if (stack.value.length && entryIsDirty()) {
    toast('请先保存或放弃当前未保存的修改再打开列表', true);
    return;
  }
  openerElement = (document.activeElement as HTMLElement | null) || openerElement;
  const label = kind === 'task' ? '全部工作项' : kind === 'risk' ? '全部风险' : '全部事项';
  stack.value = [{
    uid: makeUid(), kind: 'list', listKind: kind, label, width: 520,
  }];
  if (route.query.rec !== undefined) {
    const next = { ...route.query };
    delete next.rec;
    void router.replace({ query: next }).catch(() => undefined);
  }
}

// Module manager dialog
const newModuleName = ref('');
const moduleBusy = ref(false);
const moduleErr = ref('');
const moduleRenameDrafts = reactiveModuleDrafts();

function reactiveModuleDrafts() {
  return ref<Record<number, string>>({});
}
const activeModulesList = computed(() => store.indexes.modulesWithStages.filter((m) => !m.archived));
const archivedModulesList = computed(() => store.indexes.modulesWithStages.filter((m) => m.archived));

function openModuleManager() {
  moduleErr.value = '';
  moduleRenameDrafts.value = {};
  moduleDlgRef.value?.showModal();
}

async function onModuleOp(fn: () => Promise<unknown>, okMsg?: string) {
  if (moduleBusy.value) return false;
  moduleBusy.value = true;
  try {
    await fn();
    await store.load();
    if (okMsg) toast(okMsg);
    return true;
  } catch (err) {
    toast((err as Error)?.message || '模块操作失败', true);
    return false;
  } finally {
    moduleBusy.value = false;
  }
}

async function addModule() {
  const name = newModuleName.value.trim();
  if (!name) { moduleErr.value = '请填写模块名称'; return; }
  moduleErr.value = '';
  const ok = await onModuleOp(() => createModule(name), '已新增模块');
  if (ok) newModuleName.value = '';
}

async function renameModule(m: { id: number; name: string }) {
  const draft = (moduleRenameDrafts.value[m.id] ?? '').trim();
  if (!draft || draft === m.name) { toast('请输入新的模块名称', true); return; }
  await onModuleOp(() => updateModule(m.id, { name: draft }, store.revision), '已重命名模块');
  moduleRenameDrafts.value[m.id] = '';
}

async function toggleArchiveModule(m: { id: number; archived?: boolean | number }) {
  await onModuleOp(() => updateModule(m.id, { archived: !m.archived }, store.revision), m.archived ? '模块已重新激活' : '模块已归档');
}

async function moveModuleOrder(index: number, step: number) {
  const list = [...activeModulesList.value];
  const j = index + step;
  if (j < 0 || j >= list.length) return;
  const swapped = list.slice();
  const [item] = swapped.splice(index, 1);
  swapped.splice(j, 0, item);
  const allIds = store.indexes.modulesWithStages.map((m) => m.id);
  const activeIds = new Set(list.map((m) => m.id));
  let cursor = 0;
  const ids = allIds.map((id) => (activeIds.has(id) ? swapped[cursor++].id : id));
  await onModuleOp(() => reorderModules(ids, store.revision), '已调整模块顺序');
}

// Global events and deep link
function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.isComposing || (event as KeyboardEvent & { keyCode?: number }).keyCode === 229) return;
  if (document.querySelector('dialog[open]')) return;
  const palette = document.querySelector('[data-testid="command-palette"]');
  if (palette && (palette as HTMLElement).offsetParent !== null) return;
  if (stack.value.length) {
    event.preventDefault();
    requestBack();
  }
}

function onTm2Save() {
  if (!stack.value.length || document.querySelector('dialog[open]')) return;
  void entrySave();
}

function onDocClick(event: MouseEvent) {
  const target = event.target as Node | null;
  if (insightsOpen.value && insightsGroupRef.value && target && !insightsGroupRef.value.contains(target)) {
    insightsOpen.value = false;
  }
}

function applyRouteRec() {
  const raw = route.query.rec;
  const str = Array.isArray(raw) ? String(raw[0] || '') : String(raw || '');
  const parts = str.split(',').map((s) => s.trim()).filter(Boolean);
  const target = parts[parts.length - 1];
  if (!target) return;
  const [k, idStr] = target.split(':');
  const id = Number(idStr);
  if (!['task', 'risk', 'agenda'].includes(k) || !(id > 0)) return;
  const top = topEntry.value;
  if (top && top.kind === 'record' && top.recordKind === k && top.recordId === id) return;
  openRecordDrawer(k as RecordKind, id);
}

watch(() => route.query.rec, (val, old) => {
  if (val !== old) applyRouteRec();
});

watch(() => session.theme, (theme) => {
  if (theme === 'jade-dark' || theme === 'cranberry-dark') {
    session.setTheme(theme === 'jade-dark' ? 'jade' : 'cranberry');
  }
}, { immediate: true });

onMounted(async () => {
  document.body.classList.add('v1-home-body');
  const wanted = session.theme === 'cranberry' ? 'cranberry' : 'jade';
  if (document.documentElement.dataset.theme !== wanted) session.setTheme(wanted);
  window.addEventListener('keydown', onKeydown);
  window.addEventListener('tm2:save', onTm2Save);
  document.addEventListener('click', onDocClick);
  store.startRealtime();
  await store.load();
  if (route.query.rec) applyRouteRec();
});

onBeforeUnmount(() => {
  document.body.classList.remove('v1-home-body');
  if (mainRef.value) mainRef.value.inert = false;
  document.body.style.overflow = '';
  window.removeEventListener('keydown', onKeydown);
  window.removeEventListener('tm2:save', onTm2Save);
  document.removeEventListener('click', onDocClick);
  if (toastTimer) clearTimeout(toastTimer);
  store.stopRealtime();
});

void escapeHtml;
void (null as unknown as ApiError);
void mdText;
</script>

<template>
  <main ref="mainRef" class="v1-main" :class="{ 'no-data': false }">
    <header class="page-meta">
      <section class="stats" id="stats" aria-label="项目概览">
        <button
          v-for="(m, i) in metricsBundle.metrics"
          :key="m.label"
          type="button"
          :class="'stat ' + m.tone"
          aria-haspopup="dialog"
          :data-metric="i"
          :title="'查看' + m.label"
          @click="openMetric(i)"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="m.icon" /></svg>
          <span class="k">{{ m.label }}</span>
          <span class="v"><template v-if="i === 0"><template v-if="metricsBundle.planned.length">{{ metricsBundle.percent }}<small>%</small></template><template v-else>—</template></template><template v-else>{{ m.rows.length }}<small v-if="i === 1 && metricsBundle.planned.length">/ {{ metricsBundle.planned.length }}</small></template></span>
          <span v-if="i === 0" class="stat-bar"><i :style="{ width: metricsBundle.percent + '%' }"></i></span>
        </button>
      </section>
      <div class="board-tools">
        <div class="board-state">
          <time id="project-date" :datetime="store.today">{{ store.today }}</time>
          <span id="sync-status" role="status" aria-live="polite" :data-state="store.syncDotState">{{ store.syncLabel }}</span>
        </div>
        <nav class="board-actions" aria-label="项目工具">
          <button id="board-messages" class="action-toggle action-direct" type="button" aria-haspopup="dialog" :title="'角标按工作项去重，不含风险或已发送邮件'" :aria-label="`工作项提醒，${messageCount} 项`" @click="openMessagesDrawer">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 10a7 7 0 1 1 14 0v4l2 3H3l2-3zM10 20a3 3 0 0 0 4 0" /></svg>
            工作项提醒<b id="board-message-count">{{ messageCount || '' }}</b>
          </button>
          <RouterLink class="action-toggle action-direct" id="requirements-link" to="/requirements">
            <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="3" width="16" height="18" rx="3" /><path d="M8 8h8M8 12h8M8 16h5" /></svg>
            需求池
          </RouterLink>
          <div class="action-group" ref="insightsGroupRef">
            <button id="menu-insights" class="action-toggle" type="button" :aria-expanded="insightsOpen" aria-controls="insights-panel" @click="insightsOpen = !insightsOpen">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 3v17h17M9 15v-5m5 5V5m5 10V8" /></svg>
              项目分析
            </button>
            <div id="insights-panel" class="action-panel" role="group" aria-labelledby="menu-insights" :hidden="!insightsOpen">
              <button id="ai-material" type="button" @click="openAiMaterialModal">AI资料录入</button>
              <button id="project-relations" type="button" @click="insightsOpen = false; router.push('/graph')">全部关系</button>
              <a href="/reports" target="_blank" rel="noopener" id="report-center" title="在新标签页打开周报中心">周报中心 <span aria-hidden="true">↗</span></a>
              <button id="copilot-open" type="button" @click="insightsOpen = false; openCopilot()">AI 助手</button>
              <button id="table-view-link" type="button" @click="insightsOpen = false; router.push('/table')">表格视图</button>
            </div>
          </div>
          <RouterLink id="settings-link" class="action-toggle action-direct" to="/settings">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /><circle cx="8" cy="6" r="2" /><circle cx="15" cy="12" r="2" /><circle cx="10" cy="18" r="2" /></svg>
            配置
          </RouterLink>
        </nav>
      </div>
    </header>

    <V1Gantt
      @open-stage="openStageDrawer($event)"
      @add-stage="openAddStageDrawer"
      @delete-stage="promptDeleteStage"
      @manage-modules="openModuleManager"
      @choose-stages="openStageChoice"
    />

    <div class="below-grid">
      <section class="card" aria-labelledby="kw-title">
        <div class="panel-head">
          <div class="panel-head-top">
            <h2 id="kw-title">下周关键工作</h2><span class="panel-note muted" id="kw-note">截至 {{ fmtMD(store.indexes.until) }}</span>
            <span class="head-actions">
              <button type="button" class="btn tiny" id="kw-all" aria-label="全部工作项" @click="openListDialog('task')">全部</button>
              <button type="button" class="btn tiny primary" id="kw-add" title="新增工作项" aria-label="新增工作项" @click="openRecordDrawer('task', null)">＋</button>
            </span>
          </div>
          <div class="panel-head-filter">
            <div id="kw-period" role="group" aria-label="按工作项截止时间筛选" :title="kwTitleTip">
              <button v-for="(labelText, p) in { all: '合计', late: '逾期', week: '本周', next: '下周' }" :key="p" type="button" :data-period="p" :aria-pressed="store.keyPeriod === p" @click="store.keyPeriod = p as KeyPeriod">{{ labelText }} <b>{{ store.indexes.taskBuckets[p as KeyPeriod].length }}</b></button>
            </div>
          </div>
        </div>
        <div id="keywork-list" class="panel-list">
          <div
            v-for="x in kwShown"
            :key="x.id"
            class="mini-row"
            :data-task="x.id"
            title="点击编辑这条工作项"
            @click="onMiniRowClick($event, 'task', x.id)"
          >
            <span class="tag task mini-tag" :class="x.status">{{ TASK_TEXT[x.status] || '待开始' }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('task', x.id)">{{ x.title }}</button>
              <div class="mini-meta" v-html="store.homePathHtml(x)"></div>
              <div v-if="taskFlags(x) || taskAlertTags(x).length" class="mini-flags">
                <span v-if="taskFlags(x)" class="task-plan">{{ taskFlags(x) }}</span>
                <span v-for="t in taskAlertTags(x)" :key="t" class="task-alert" :class="{ pending: t === '待补信息' }">{{ t }}</span>
              </div>
            </div>
            <span class="mini-date" :class="taskAlerts(x, store.today).lateDays ? 'late' : 'plain'">{{ x.dueDate ? fmtFull(x.dueDate) : '未定' }}</span>
          </div>
          <div v-if="!kwRows.length" class="empty-mini">
            <span>{{ kwEmptyText }}</span><button type="button" class="btn tiny" data-empty-add="task" @click="openRecordDrawer('task', null)">＋ 新增工作项</button>
          </div>
          <button v-if="kwShown.length < kwRows.length" type="button" class="btn tiny show-more" @click="kwLimit += 12">继续查看（余 {{ kwRows.length - kwShown.length }} 项）</button>
        </div>
      </section>

      <section class="card" aria-labelledby="risk-title">
        <div class="panel-head">
          <div class="panel-head-top">
            <h2 id="risk-title">风险</h2>
            <span class="head-actions">
              <button type="button" class="btn tiny" id="risk-all" aria-label="全部风险" @click="openListDialog('risk')">全部</button>
              <button type="button" class="btn tiny primary" id="risk-add" title="新增风险点" aria-label="新增风险点" @click="openRecordDrawer('risk', null)">＋</button>
            </span>
          </div>
          <div class="panel-head-filter">
            <div id="risk-period" role="group" aria-label="按风险到期时间筛选">
              <button v-for="(labelText, p) in { all: '全部', late: '逾期', soon: '7 天内' }" :key="p" type="button" :data-risk-period="p" :aria-pressed="store.riskPeriod === p" @click="store.riskPeriod = p as RiskPeriod">{{ labelText }} <b>{{ store.indexes.riskBuckets[p as RiskPeriod].length }}</b></button>
            </div>
          </div>
        </div>
        <div id="risk-list" class="panel-list">
          <div
            v-for="r in riskShown"
            :key="r.id"
            class="mini-row"
            :data-risk="r.id"
            title="点击编辑这个风险点"
            @click="onMiniRowClick($event, 'risk', r.id)"
          >
            <span class="pill st-open mini-tag">{{ RISK_STATUS.open }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('risk', r.id)">{{ riskTitle(r) }}</button>
              <template v-if="riskSummaryBody(r).text">
                <details v-if="riskSummaryBody(r).long" class="risk-summary mini-meta" :open="store.openRiskDetails.has(r.id)" @toggle="onRiskSummaryToggle(r.id, $event)">
                  <summary>
                    <span class="excerpt" v-html="riskSummaryBody(r).inlineHtml"></span><span class="expand">展开</span><span class="collapse">收起描述</span>
                  </summary>
                  <div class="mini-meta risk-description md-content" v-html="riskSummaryBody(r).blockHtml"></div>
                </details>
                <div v-else class="mini-meta risk-description md-content" v-html="riskSummaryBody(r).blockHtml"></div>
              </template>
              <div class="mini-meta" v-html="store.homePathHtml(r)"></div>
            </div>
            <span class="mini-date" :class="r.due && r.due < store.today ? 'late' : 'plain'">{{ r.due ? fmtFull(r.due) : '未定' }}<small v-if="r.due && r.due < store.today">已逾期</small></span>
          </div>
          <div v-if="!riskRows.length" class="empty-mini">
            <span>{{ store.riskPeriod === 'all' ? '没有待解决的风险点。' : '当前筛选下没有风险点。' }}</span><button type="button" class="btn tiny" data-empty-add="risk" @click="openRecordDrawer('risk', null)">＋ 新增风险点</button>
          </div>
          <button v-if="riskShown.length < riskRows.length" type="button" class="btn tiny show-more" @click="riskLimit += 12">继续查看（余 {{ riskRows.length - riskShown.length }} 项）</button>
        </div>
      </section>

      <section class="card" aria-labelledby="agenda-title">
        <div class="panel-head">
          <div class="panel-head-top">
            <h2 id="agenda-title">汇报 / 沟通 / 决策</h2>
            <span class="head-actions">
              <button type="button" class="btn tiny" id="agenda-all" aria-label="全部事项" @click="openListDialog('agenda')">全部</button>
              <button type="button" class="btn tiny primary" id="agenda-add" title="新增事项" aria-label="新增事项" @click="openRecordDrawer('agenda', null)">＋</button>
            </span>
          </div>
          <div class="panel-head-filter">
            <div class="agenda-sort">
              <button id="agenda-priority" class="btn tiny" type="button" :aria-pressed="store.agendaByDue" aria-controls="agenda-list" @click="store.agendaByDue = !store.agendaByDue">到期优先</button>
            </div>
            <span class="panel-count muted" id="agenda-count">{{ agendaRows.length }} 项待处理</span>
          </div>
        </div>
        <div id="agenda-list" class="panel-list">
          <div
            v-for="x in agendaShown"
            :key="x.id"
            class="mini-row compact"
            :data-agenda="x.id"
            title="点击编辑这条事项"
            @click="onMiniRowClick($event, 'agenda', x.id)"
          >
            <span class="tag mini-tag" :class="x.type">{{ AGENDA_TYPE[x.type] || '事项' }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('agenda', x.id)">{{ x.title }}</button>
              <div v-if="agendaMetaHtml(x)" class="mini-meta" v-html="agendaMetaHtml(x)"></div>
            </div>
            <span class="mini-date" :class="x.dueDate && x.dueDate < store.today ? 'late' : 'plain'">{{ x.dueDate ? fmtFull(x.dueDate) : '未定' }}<small v-if="x.dueDate && x.dueDate < store.today">已逾期</small></span>
          </div>
          <div v-if="!agendaRows.length" class="empty-mini">
            <span>没有待处理的事项。</span><button type="button" class="btn tiny" data-empty-add="agenda" @click="openRecordDrawer('agenda', null)">＋ 新增事项</button>
          </div>
          <button v-if="agendaShown.length < agendaRows.length" type="button" class="btn tiny show-more" @click="agendaLimit += 12">继续查看（余 {{ agendaRows.length - agendaShown.length }} 项）</button>
        </div>
      </section>
    </div>
  </main>

  <Teleport to="body">
    <div class="drawer-mask" id="drawer-mask" :class="{ show: isDrawerOpen }"></div>
    <div
      id="workspace"
      ref="wsRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="ws-title"
      :hidden="!isDrawerOpen"
      :class="{ open: isDrawerOpen }"
      :style="{ '--ws-w': currentWsWidth + 'px' }"
      data-testid="v1-workspace"
    >
      <div class="ws-panel" :style="{ '--ws-w': currentWsWidth + 'px' }">
        <div id="ws-source" aria-label="来源列表"></div>
        <div id="ws-current">
          <div v-for="(entry, idx) in stack" v-show="idx === stack.length - 1" :key="entry.uid" class="ws-page" :class="{ 'is-child': idx > 0 }">
            <div v-if="idx > 0" class="ws-nav-bar">
              <button type="button" data-ws-back :aria-label="'返回' + (stack[idx - 1]?.label || '上一页')" @click="requestBack">← 返回{{ stack[idx - 1]?.label || '' }}</button>
            </div>
            <V1RecordListView
              v-if="entry.kind === 'list'"
              :kind="entry.listKind || 'task'"
              :active="idx === stack.length - 1"
              @open-record="(k, id) => openRecordDrawer(k, id, { pushChild: true })"
              @add-record="(k, preset) => openRecordDrawer(k, null, { preset, pushChild: true })"
              @request-close="requestBack"
            />
            <V1RecordEditor
              v-else-if="entry.kind === 'record'"
              :ref="(el) => bindEditorRef(entry.uid, el)"
              :kind="entry.recordKind || 'task'"
              :record-id="entry.recordId || null"
              :preset="entry.preset || {}"
              :active="idx === stack.length - 1"
              @request-close="requestBack"
              @saved="onRecordSaved"
              @open-record="onEditorOpenRecord"
              @delete-record="promptDeleteRecord"
              @toast="toast"
              @need-conflict="onNeedConflict"
              @open-graph="router.push('/graph')"
            />
            <V1StageEditor
              v-else-if="entry.kind === 'stage' || entry.kind === 'add-stage'"
              :ref="(el) => bindEditorRef(entry.uid, el)"
              :mode="entry.kind"
              :stage-id="entry.stageId || null"
              :module-id="entry.moduleId || null"
              :active="idx === stack.length - 1"
              @request-close="requestBack"
              @saved="onStageSaved"
              @toast="toast"
              @open-task="(tid) => openRecordDrawer('task', tid, { pushChild: true })"
              @new-task="(sid) => openRecordDrawer('task', null, { preset: { stageId: sid }, pushChild: true })"
              @need-conflict="onNeedConflict"
            />
          </div>
        </div>
      </div>
    </div>

    <div class="toast" id="toast" :class="{ show: toastVisible, err: toastErr }" role="status" aria-live="polite">{{ toastText }}</div>

    <dialog ref="aiMaterialDlgRef" class="board-dialog ai-material-dialog" aria-label="AI资料录入" data-testid="ai-material-dialog" @close="aiMaterialOpen = false">
      <header class="dr-head">
        <h2>AI资料录入</h2>
        <button type="button" class="dr-x" aria-label="关闭" data-testid="ai-material-dialog-close" @click="closeAiMaterialModal">×</button>
      </header>
      <div class="ai-dlg-body">
        <MaterialStudio v-if="aiMaterialOpen" :open-record="onAiModalOpenRecord" />
      </div>
    </dialog>

    <dialog ref="metricDlgRef" class="board-dialog" id="metric-details" aria-labelledby="metric-title" @keydown="onListArrowKeys" @cancel="metricOrigin = null">
      <header class="dr-head"><h2 id="metric-title">{{ metricItem.label }}</h2><button type="button" class="dr-x" aria-label="关闭" @click="metricOrigin = null; metricDlgRef?.close()">×</button></header>
      <p class="small muted" id="metric-count" role="status">{{ metricViewRows.length ? `共 ${metricViewRows.length} 条` : '暂无记录' }}</p>
      <div id="metric-list">
        <button v-for="m in metricShownRows" :key="m.id" type="button" class="metric-row" :data-hit-id="m.id" @click="onMetricRowClick(m)">
          <span :class="m.tagClass">{{ m.tagText }}</span>
          <span class="pk-main"><span class="pk-t">{{ m.name }}</span><span class="pk-m">{{ m.meta }}</span></span>
        </button>
        <button v-if="metricShownRows.length < metricViewRows.length" type="button" class="btn" id="metric-more" @click="metricShown += 24">加载更多</button>
      </div>
    </dialog>

    <dialog ref="choiceDlgRef" class="board-dialog" id="stage-choice" aria-labelledby="stage-choice-title" @keydown="onListArrowKeys">
      <header class="dr-head"><h2 id="stage-choice-title">选择阶段</h2><button type="button" class="dr-x" aria-label="关闭" @click="choiceDlgRef?.close()">×</button></header>
      <p class="small muted" id="stage-choice-note">{{ choiceNote }}</p>
      <div id="stage-choice-list">
        <button v-for="s in choiceStages" :key="s.id" type="button" class="metric-row" :data-stage-choice="s.id" @click="choiceDlgRef?.close(); openStageDrawer(s.id)">
          <span class="tag stage">{{ STAGE_MAP[s.stageKey]?.abbr || '阶段' }}</span>
          <span class="pk-main"><span class="pk-t">{{ mdText(stageName(s)) }}</span><span class="pk-m">{{ choiceMeta(s) }}</span></span>
        </button>
      </div>
    </dialog>

    <dialog ref="deleteDlgRef" class="board-dialog" id="delete-dialog" aria-labelledby="delete-dialog-title" data-testid="v1-delete-dialog" @cancel.prevent="deleteDlgRef?.close()">
      <template v-if="deleteTarget">
        <h2 id="delete-dialog-title">删除{{ deleteTarget.kind === 'module' ? '模块' : deleteTarget.kind === 'stage' ? '阶段' : (deleteTarget.recKind === 'task' ? '工作项' : deleteTarget.recKind === 'risk' ? '风险项' : '事项') }}</h2>
        <div class="delete-impacts" role="region" tabindex="0" aria-label="删除对象及影响">
          <p class="delete-target" id="delete-target">{{ deleteTarget.title }}</p>
          <p class="small muted">删除后无法撤销。请核对后确认。</p>
          <label v-if="deleteTarget.nameRequired" class="field" style="margin-top:12px">
            <span>请输入上方完整名称以确认删除</span>
            <input type="text" data-delete-name-input v-model="deleteNameInput" autocomplete="off" aria-describedby="delete-target" />
          </label>
        </div>
        <div class="controls delete-actions">
          <button type="button" class="btn" data-delete-cancel @click="deleteDlgRef?.close()">取消</button>
          <button type="button" class="btn danger" data-delete-confirm data-testid="v1-delete-confirm" :disabled="!deleteConfirmEnabled" @click="confirmDelete">确认删除</button>
        </div>
      </template>
    </dialog>

    <dialog ref="leaveDlgRef" class="board-dialog" id="leave-dialog" aria-labelledby="leave-dialog-title" @cancel.prevent="leaveDlgRef?.close()">
      <h2 id="leave-dialog-title">保存对『{{ leaveTitle }}』的修改？</h2>
      <p class="leave-summary">{{ leaveSummary }}</p>
      <div class="leave-actions">
        <button type="button" class="btn ghost" data-leave-stay @click="leaveDlgRef?.close()">继续编辑</button>
        <button type="button" class="btn" data-leave-discard data-testid="leave-discard" @click="onLeaveDiscard">放弃修改</button>
        <button v-if="leaveCanSave" type="button" class="btn primary" data-leave-save @click="onLeaveSave">保存并关闭</button>
      </div>
    </dialog>

    <dialog ref="conflictDlgRef" class="board-dialog" id="v1-conflict-dialog" aria-labelledby="v1-conflict-title" data-testid="conflict-dialog" @cancel.prevent="conflictDlgRef?.close()">
      <header class="dr-head"><h2 id="v1-conflict-title">数据已被他人修改</h2><button type="button" class="dr-x" aria-label="关闭" @click="conflictDlgRef?.close()">×</button></header>
      <p class="leave-summary">当前记录在工作区已有更新，为避免覆盖他人修改，请选择处理方式。你的未保存内容仍保留在当前表单中。</p>
      <div class="leave-actions">
        <button type="button" class="btn ghost" @click="conflictDlgRef?.close()">继续编辑</button>
        <button type="button" class="btn" data-testid="conflict-take-latest" :disabled="conflictBusy" @click="onConflictTakeLatest">放弃修改并查看最新</button>
        <button type="button" class="btn primary" data-testid="conflict-keep-mine" :disabled="conflictBusy" @click="onConflictKeepMine">{{ conflictBusy ? '正在处理…' : '保留我的修改重新加载最新版本后重试' }}</button>
      </div>
    </dialog>

    <dialog ref="messagesDlgRef" class="board-dialog" id="messages-dialog" style="width:min(720px,calc(100% - 24px))" aria-labelledby="messages-dialog-title">
      <header class="dr-head"><h2 id="messages-dialog-title">工作项提醒 · {{ msgCounts.all }} 项</h2><button type="button" class="dr-x" aria-label="关闭" @click="messagesDlgRef?.close()">×</button></header>
      <div class="seg" role="group" aria-label="消息筛选" style="margin:10px 0 12px">
        <button v-for="item in [['all','全部'],['late','已逾期'],['start','应开工'],['pending','待补信息']]" :key="item[0]" type="button" class="seg-btn" :class="{ on: msgFilter === item[0] }" :aria-pressed="msgFilter === item[0]" @click="msgFilter = item[0] as typeof msgFilter">{{ item[1] }} {{ msgCounts[item[0] as keyof typeof msgCounts] }}</button>
      </div>
      <div style="max-height:60dvh;overflow:auto" data-msg-list>
        <button v-for="{ task, alerts } in msgShown" :key="task.id" type="button" class="board-message-row" :data-message-task="task.id" @click="messagesDlgRef?.close(); openRecordDrawer('task', task.id)">
          <span class="msg-title">{{ task.title }}</span>
          <span class="task-alerts">
            <span v-for="r in taskAlertTags(task)" :key="r" class="task-alert" :class="{ pending: r === '待补信息' }">{{ r }}</span>
          </span>
          <small class="small muted">{{ [alerts.shouldStart ? '计划开始 ' + fmtFull(task.planStart) : '', store.taskPath(task), task.owner || ''].filter(Boolean).join(' · ') }}</small>
        </button>
        <p v-if="!msgShown.length" class="empty-mini">当前筛选下没有提醒。</p>
      </div>
    </dialog>

    <dialog ref="moduleDlgRef" class="board-dialog" id="module-manager-dialog" style="width:min(680px,calc(100% - 24px))" aria-labelledby="module-manager-title" data-testid="module-manager-dialog">
      <header class="dr-head"><h2 id="module-manager-title">管理模块</h2><button type="button" class="dr-x" aria-label="关闭" @click="moduleDlgRef?.close()">×</button></header>
      <div class="dr-sect" style="border-top:0;padding-top:0">
        <form id="module-add-form" class="module-add-row" novalidate @submit.prevent="addModule">
          <label class="field" style="flex:1;margin-bottom:0"><span>新模块名称</span>
            <input type="text" id="module-name" v-model="newModuleName" placeholder="输入模块名称" aria-required="true" />
          </label>
          <button type="submit" class="btn primary" style="margin-top:20px" :disabled="moduleBusy">添加</button>
        </form>
        <div v-if="moduleErr" class="field-err" role="alert">{{ moduleErr }}</div>
      </div>
      <div class="dr-sect">
        <div class="tl-head"><span>甘特图模块</span></div>
        <div v-for="(m, index) in activeModulesList" :key="m.id" class="fl-item" :data-module-row="m.id" style="flex-wrap:wrap">
          <input type="text" :value="moduleRenameDrafts[m.id] ?? ''" :placeholder="m.name" :aria-label="'重命名 ' + m.name" style="flex:1;min-width:140px" @input="moduleRenameDrafts[m.id] = ($event.target as HTMLInputElement).value" />
          <span class="mini-note">{{ m.stages.length ? `${m.completedCount}/${m.stages.length} 已完成` : '暂无阶段' }}</span>
          <button type="button" class="btn tiny" :disabled="moduleBusy" :aria-label="'保存名称 ' + m.name" @click="renameModule(m)">重命名</button>
          <button type="button" class="btn tiny" :disabled="index === 0 || moduleBusy" @click="moveModuleOrder(index, -1)">上移</button>
          <button type="button" class="btn tiny" :disabled="index === activeModulesList.length - 1 || moduleBusy" @click="moveModuleOrder(index, 1)">下移</button>
          <button type="button" class="btn tiny" :disabled="moduleBusy" @click="toggleArchiveModule(m)">归档</button>
          <button type="button" class="btn tiny danger" :disabled="moduleBusy" :aria-label="'删除模块 ' + m.name" @click="moduleDlgRef?.close(); promptDeleteModule(m.id, m.name)">删除</button>
        </div>
      </div>
      <div v-if="archivedModulesList.length" class="dr-sect">
        <div class="tl-head"><span>已归档（{{ archivedModulesList.length }}）</span></div>
        <div v-for="m in archivedModulesList" :key="m.id" class="fl-item" :data-module-row="m.id">
          <span class="mini-title">{{ m.name }}</span>
          <span class="mini-note">{{ m.stages.length }} 个阶段</span>
          <button type="button" class="btn tiny" :disabled="moduleBusy" @click="toggleArchiveModule(m)">重新激活</button>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.v1-main :deep(.stat .v small) { letter-spacing: 0; }
.board-dialog.ai-material-dialog {
  width: min(1180px, calc(100vw - 32px)); max-width: none; height: 92dvh; max-height: 94dvh; padding: 0;
}
.board-dialog.ai-material-dialog[open] { display: flex; flex-direction: column; }
.ai-dlg-body { flex: 1; min-height: 0; overflow: auto; padding: 14px 18px; }
.ai-dlg-body :deep(.material-studio) { padding-bottom: 12px; }
.ai-dlg-body :deep(.source-textarea), .ai-dlg-body :deep(.highlight-pane) { min-height: 320px; }
</style>
