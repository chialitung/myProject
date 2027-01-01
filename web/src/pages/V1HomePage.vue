<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { autoUpdate, offset, shift, size, useFloating } from '@floating-ui/vue';
import { useRoute, useRouter } from 'vue-router';
import { ApiError } from '../api/client';
import { useHomeBoardStore } from '../stores/homeBoard';
import { recordKey } from '../models/home/board';
import { useHomePaths } from '../features/home-v1/useHomePaths';
import { UiSkeleton } from '../components/ui';
import { useHomeBackground } from '../features/settings/homeBackground';
import V1Gantt from '../features/home-v1/V1Gantt.vue';
import DocManagementMenu from '../features/home/DocManagementMenu.vue';
import HomeFuzzySearchDialog from '../features/home/HomeFuzzySearchDialog.vue';
import V1RecordEditor from '../features/home-v1/V1RecordEditor.vue';
import V1RecordListView from '../features/home-v1/V1RecordListView.vue';
import V1StageEditor from '../features/home-v1/V1StageEditor.vue';
import type { HomeModule, HomeRisk, HomeStage, HomeTask } from '../models/home/types';


import {
  AGENDA_TYPE, RISK_STATUS, STAGE_MAP, STATUS_TEXT, TASK_TEXT, escapeHtml, fmtFull, mdBlock, mdText, riskTitle, stageName, taskAlertLabels, taskScheduleText,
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
  mode?: 'read' | 'edit';
  label: string;
  width: number;
}

const store = useHomeBoardStore();
const { homePathHtml, taskPath, riskPath } = useHomePaths(store);
const route = useRoute();
const router = useRouter();
const homeSearchOpen = ref(false);

function onHomeSearchSubmit(q: string) {
  const query = q.trim();
  if (!query) return;
  homeSearchOpen.value = false;
  void router.push({ path: '/library', query: { q: query } });
}

const { background, src: wallpaper } = useHomeBackground();
const mainRef = ref<HTMLElement | null>(null);
const wsRef = ref<HTMLElement | null>(null);
const metricDlgRef = ref<HTMLDialogElement | null>(null);
const choiceDlgRef = ref<HTMLDialogElement | null>(null);
const deleteDlgRef = ref<HTMLDialogElement | null>(null);
const leaveDlgRef = ref<HTMLDialogElement | null>(null);
const conflictDlgRef = ref<HTMLDialogElement | null>(null);
const moduleDlgRef = ref<HTMLDialogElement | null>(null);
const messagesTriggerRef = ref<HTMLElement | null>(null);
const messagesPopoverRef = ref<HTMLElement | null>(null);
const { floatingStyles: messagesFloatingStyles } = useFloating(messagesTriggerRef, messagesPopoverRef, {
  placement: 'bottom-end',
  strategy: 'fixed',
  middleware: [
    offset(8),
    size({
      padding: 12,
      apply({ availableHeight, elements }) {
        elements.floating.style.maxHeight = `${Math.min(window.innerHeight * 0.88, availableHeight)}px`;
      },
    }),
    shift({ padding: 12 }),
    {
      name: 'alignMessagesToGantt',
      fn({ x, y, rects }) {
        const gantt = document.querySelector<HTMLElement>('.gantt-wrap');
        if (!gantt) return { x, y };
        return { x: gantt.getBoundingClientRect().right - rects.floating.width, y };
      },
    },
  ],
  whileElementsMounted: autoUpdate,
});

const toastText = ref('');
const toastErr = ref(false);
const toastVisible = ref(false);
let toastTimer: ReturnType<typeof setTimeout> | null = null;

function toast(msg: string, isErr = false) {
  toastText.value = msg;
  toastErr.value = isErr;
  toastVisible.value = true;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = null;
  if (!isErr) toastTimer = setTimeout(() => { toastVisible.value = false; toastTimer = null; }, 2800);
}

function createActionMenu(onOpen: () => void, closeDelay = 0) {
  const open = ref(false);
  const pinned = ref(false);
  const groupRef = ref<HTMLElement | null>(null);
  let closeTimer: ReturnType<typeof setTimeout> | null = null;

  function cancelClose() {
    if (closeTimer) clearTimeout(closeTimer);
    closeTimer = null;
  }
  function close() {
    cancelClose();
    open.value = false;
    pinned.value = false;
  }
  function onMouseenter() {
    cancelClose();
    if (open.value) return;
    onOpen();
    open.value = true;
  }
  function onMouseleave() {
    if (pinned.value) return;
    cancelClose();
    if (!closeDelay) {
      open.value = false;
      return;
    }
    closeTimer = setTimeout(() => {
      closeTimer = null;
      if (!pinned.value) open.value = false;
    }, closeDelay);
  }
  function toggle() {
    cancelClose();
    if (pinned.value) {
      close();
    } else {
      if (!open.value) onOpen();
      open.value = true;
      pinned.value = true;
    }
  }
  function onFocusout(event: FocusEvent) {
    const next = event.relatedTarget as Node | null;
    if (next && groupRef.value?.contains(next)) return;
    close();
  }
  function onKeydown(event: KeyboardEvent) {
    if (event.key !== 'Escape' || !open.value) return;
    event.preventDefault();
    event.stopPropagation();
    close();
    groupRef.value?.querySelector<HTMLElement>('.action-toggle')?.focus();
  }

  onBeforeUnmount(cancelClose);

  return { open, groupRef, close, onMouseenter, onMouseleave, toggle, onFocusout, onKeydown };
}

const {
  open: messagesOpen, groupRef: messagesGroupRef, close: closeMessages,
  onMouseenter: onMessagesEnter, onMouseleave: onMessagesLeave,
  toggle: toggleMessages, onFocusout: onMessagesFocusout, onKeydown: onMessagesKeydown,
} = createActionMenu(() => {
  msgFilter.value = 'all';
}, 200);

function dismissMessages() {
  closeMessages();
  messagesTriggerRef.value?.focus({ preventScroll: true });
}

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
const corePart = computed(() => store.partitions.core);
const coreInitialLoading = computed(() => !corePart.value.loaded && !corePart.value.error);
const coreNoDataError = computed(() => Boolean(corePart.value.error) && !corePart.value.loaded);
const coreAuthStatus = computed(() => (corePart.value.status === 401 || corePart.value.status === 403 ? corePart.value.status : null));
const metricUnavailable = computed(() => coreInitialLoading.value || coreNoDataError.value);
const loginHref = computed(() => `/?reauth=1&next=${encodeURIComponent(route.fullPath || '/')}`);
const kwRows = computed(() => store.indexes.workTasks);
const riskRows = computed(() => store.indexes.openRisks);
const agendaRows = computed(() => store.indexes.pendingAgendas);

const kwLimit = ref(12);
const riskLimit = ref(12);
const agendaLimit = ref(12);

const kwShown = computed(() => kwRows.value.slice(0, kwLimit.value));
const riskShown = computed(() => riskRows.value.slice(0, riskLimit.value));
const agendaShown = computed(() => agendaRows.value.slice(0, agendaLimit.value));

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
function riskDescriptionHtml(r: HomeRisk) {
  const description = String(r.desc || '').trim();
  return description ? mdBlock(description, names.value) : '';
}
function overdueLabel(due?: string | null): string {
  if (!due || due >= store.today) return '';
  const days = Math.round((Date.parse(store.today) - Date.parse(due)) / 86400000);
  return days > 0 ? `已逾期 ${days} 天` : '已逾期';
}
function onMiniRowClick(event: MouseEvent, kind: RecordKind, id: number) {
  const target = event.target as HTMLElement | null;
  if (target?.closest('a, .more-menu')) return;
  openRecordDrawer(kind, id);
}
function agendaMetaHtml(x: { id: number; moduleId?: number | null; stageId?: number | null; owner?: string }) {
  const peers = store.relatedCount(recordKey('agenda', x.id));
  const parts = [x.moduleId || x.stageId || x.owner ? homePathHtml(x) : '', peers ? '关联 ' + peers + ' 条记录' : ''].filter(Boolean);
  return parts.join(' · ');
}

function openRecordDrawer(kind: RecordKind, id: number | null, opts: { preset?: Record<string, unknown>; pushChild?: boolean; mode?: 'read' | 'edit' } = {}) {
  if (opts.pushChild && stack.value.length) openerElement = (document.activeElement as HTMLElement | null) || openerElement;
  else if (!stack.value.length) openerElement = (document.activeElement as HTMLElement | null);
  const label = kind === 'task' ? '工作项' : kind === 'risk' ? '风险点' : '事项';
  const entry: StackEntry = {
    uid: makeUid(), kind: 'record', recordKind: kind, recordId: id ?? null,
    preset: opts.preset, mode: opts.mode, label, width: 560,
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
  const savingUid = topEntry.value?.uid;
  const ok = await entrySave();
  if (ok) {
    leaveDlgRef.value?.close();
    if (stack.value.some((entry) => entry.uid === savingUid)) leaveCallback?.();
    leaveCallback = null;
  }
}

let lastInputWasPointer = false;
let quietFocusEl: HTMLElement | null = null;

function clearQuietFocus() {
  if (!quietFocusEl) return;
  quietFocusEl.classList.remove('pointer-focus-return');
  quietFocusEl.removeEventListener('blur', clearQuietFocus);
  quietFocusEl = null;
}

function onGlobalPointerDown() {
  lastInputWasPointer = true;
  clearQuietFocus();
}

function onGlobalKeyDownModality() {
  lastInputWasPointer = false;
  clearQuietFocus();
}

watch(isDrawerOpen, (open) => {
  if (mainRef.value) mainRef.value.inert = open;
  if (typeof document !== 'undefined') document.body.style.overflow = open ? 'hidden' : '';
  if (open) {
    void nextTick(() => {
      if (!isDrawerOpen.value || !wsRef.value) return;
      const pages = wsRef.value.querySelectorAll<HTMLElement>('.ws-page:not([style*="display: none"])');
      const topPage = pages[pages.length - 1] || wsRef.value;
      const target = topPage.querySelector<HTMLElement>('[data-ws-edit]')
        ?? topPage.querySelector<HTMLElement>('input:not([type="hidden"]), textarea, select, button, a[href]');
      target?.focus({ preventScroll: true });
    });
  } else {
    const returnTo = openerElement;
    openerElement = null;
    if (returnTo?.isConnected) {
      returnTo.focus({ preventScroll: true });
      if (lastInputWasPointer) {
        clearQuietFocus();
        quietFocusEl = returnTo;
        returnTo.classList.add('pointer-focus-return');
        returnTo.addEventListener('blur', clearQuietFocus, { once: true });
      }
    }
  }
});

function onRecordSaved() {
  const top = topEntry.value;
  if (!top || top.kind !== 'record') return;
  if (stack.value.length > 1) {
    const nextStack = stack.value.slice(0, -1);
    stack.value = nextStack;
    const parentTop = nextStack[nextStack.length - 1];
    const nextQuery = { ...route.query };
    if (parentTop?.kind === 'record' && parentTop.recordKind && parentTop.recordId) {
      nextQuery.rec = recordKey(parentTop.recordKind, parentTop.recordId);
    } else {
      delete nextQuery.rec;
    }
    void router.replace({ query: nextQuery }).catch(() => undefined);
  } else {
    closeAllImmediate();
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
      meta: [riskPath(r), r.owner || '', RISK_STATUS[r.status] || r.status, r.due || ''].filter(Boolean).join(' · '),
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
    const msg = (err as Error)?.message || '模块操作失败';
    if (moduleDlgRef.value?.open) moduleErr.value = msg;
    toast(msg, true);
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

function canRenameModule(m: { id: number; name: string }) {
  const draft = (moduleRenameDrafts.value[m.id] ?? '').trim();
  return Boolean(draft) && draft !== m.name;
}

function clearModuleRename(id: number) {
  moduleRenameDrafts.value[id] = '';
}

async function toggleArchiveModule(m: { id: number; archived?: boolean | number }) {
  await onModuleOp(() => updateModule(m.id, { archived: !m.archived }, store.revision), m.archived ? '模块已重新激活' : '模块已归档');
}

const dragIndex = ref(-1);
const dropIndex = ref(-1);

function resetDrag() {
  dragIndex.value = dropIndex.value = -1;
}

function startDrag(event: DragEvent, index: number) {
  if (!event.dataTransfer || moduleBusy.value) return;
  event.dataTransfer.effectAllowed = 'move';
  event.dataTransfer.setData('text/plain', activeModulesList.value[index].name);
  dragIndex.value = index;
}

function dropModule(index: number) {
  const from = dragIndex.value;
  resetDrag();
  void moveModuleOrder(from, index);
}

const featureDialog = ref<HTMLDialogElement | null>(null);
const featureModule = ref<HomeModule | null>(null);
const featureText = ref('');
const featureScroll = ref(0);
const featureError = ref('');

async function editFeatures(m: HomeModule) {
  featureModule.value = m;
  featureText.value = (m.keyFeatures || []).join('\n');
  featureError.value = '';
  featureScroll.value = 0;
  await nextTick();
  featureDialog.value?.showModal();
}

function closeFeatures() {
  if (moduleBusy.value) return;
  if (featureText.value !== (featureModule.value?.keyFeatures || []).join('\n')
      && !window.confirm('放弃未保存的关键功能？')) return;
  featureDialog.value?.close();
}

async function saveFeatures() {
  const m = featureModule.value;
  if (!m || moduleBusy.value) return;
  const keyFeatures = featureText.value.split('\n').map(line => line.trim()).filter(Boolean);
  featureError.value = '';
  if (await onModuleOp(() => updateModule(m.id, { keyFeatures }, store.revision), '已保存关键功能')) {
    featureDialog.value?.close();
  } else {
    featureError.value = '保存失败，输入已保留。请检查连接和数据版本后重试。';
  }
}

async function moveModuleOrder(index: number, j: number) {
  const list = [...activeModulesList.value];
  if (!list[index] || !list[j] || j === index) return;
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
  if (homeSearchOpen.value) return;
  if (messagesOpen.value) {
    event.preventDefault();
    dismissMessages();
    return;
  }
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

function onReconnectRefresh() {
  void store.load();
}

function onDocClick(event: MouseEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (messagesGroupRef.value && !messagesGroupRef.value.contains(target)) closeMessages();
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

onMounted(async () => {
  document.body.classList.add('v1-home-body');
  window.addEventListener('keydown', onKeydown);
  window.addEventListener('tm2:save', onTm2Save);
  window.addEventListener('tm2:reconnect', onReconnectRefresh);
  document.addEventListener('click', onDocClick);
  window.addEventListener('pointerdown', onGlobalPointerDown, true);
  window.addEventListener('keydown', onGlobalKeyDownModality, true);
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
  window.removeEventListener('tm2:reconnect', onReconnectRefresh);
  document.removeEventListener('click', onDocClick);
  window.removeEventListener('pointerdown', onGlobalPointerDown, true);
  window.removeEventListener('keydown', onGlobalKeyDownModality, true);
  clearQuietFocus();
  if (toastTimer) clearTimeout(toastTimer);
  store.stopRealtime();
});

void escapeHtml;
void (null as unknown as ApiError);
void mdText;
</script>

<template>
  <img v-if="wallpaper" :src="wallpaper" class="home-wallpaper" :class="{ horizon: background.mode === 'earth' }" alt="" :style="{ filter: 'blur(' + background.blur + 'px) saturate(.72)' }" />
  <main ref="mainRef" class="v1-main" :class="{ 'with-wallpaper': wallpaper }">
    <h1 class="sr-only">项目进展总览</h1>
    <div v-if="coreAuthStatus" class="home-state-banner home-auth-banner" role="alert" data-testid="home-auth-error" :data-status="coreAuthStatus">
      <div class="home-state-text" v-if="coreAuthStatus === 401">
        <strong>登录状态已失效（401），请重新认证后查看项目数据。</strong>
        <span>当前数据不可用，指标不以 0 冒充；页面不会自动反复重试。重新认证将携带当前路径回跳。</span>
        <span class="home-state-links">
          <a :href="loginHref" class="home-state-link" data-testid="home-reauth-link">重新登录 / 重新认证</a>
          <a href="/" class="home-state-link" data-testid="home-safe-link">返回首页</a>
        </span>
      </div>
      <div class="home-state-text" v-else>
        <strong>当前账号没有查看项目数据的权限（403），请联系管理员开通权限。</strong>
        <span>指标与列表已暂停展示，不以 0 冒充正常值。您可以返回安全页面。</span>
        <span class="home-state-links">
          <a href="/" class="home-state-link" data-testid="home-safe-link">返回首页</a>
          <a href="/board" class="home-state-link">前往工作看板</a>
        </span>
      </div>
    </div>
    <div v-else-if="corePart.error" class="home-state-banner" role="alert" data-testid="core-error-banner">
      <div class="home-state-text">
        <strong>首页指标与列表加载失败：{{ corePart.error }}</strong>
        <span v-if="corePart.loaded">下方显示上次更新数据，指标数值未清零。</span>
        <span v-else>失败指标显示为「—」，列表不以空数据冒充。</span>
      </div>
      <button type="button" class="btn tiny" data-testid="core-retry" :disabled="corePart.loading" @click="store.loadCore">重试</button>
    </div>
    <header class="page-meta">
      <section class="stats" id="stats" aria-label="项目概览" :aria-busy="corePart.loading || coreInitialLoading" :data-state="metricUnavailable ? (coreNoDataError ? 'error' : 'loading') : 'ready'">
        <button
          v-for="(m, i) in metricsBundle.metrics"
          :key="m.label"
          type="button"
          :class="'stat ' + m.tone"
          aria-haspopup="dialog"
          :data-metric="i"
          :disabled="metricUnavailable"
          :title="'查看' + m.label"
          @click="openMetric(i)"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="m.icon" /></svg>
          <span class="k">{{ m.label }}</span>
          <span class="v" :data-unavailable="metricUnavailable ? 'true' : undefined"><template v-if="metricUnavailable">—</template><template v-else-if="i === 0"><template v-if="metricsBundle.planned.length">{{ metricsBundle.percent }}<small>%</small></template><template v-else>—</template></template><template v-else>{{ m.rows.length }}<small v-if="i === 1 && metricsBundle.planned.length">/ {{ metricsBundle.planned.length }}</small></template></span>
          <span v-if="i === 0 && !metricUnavailable" class="stat-bar"><i :style="{ width: metricsBundle.percent + '%' }"></i></span>
        </button>
      </section>
      <div class="board-tools">
        <nav class="board-actions" aria-label="项目工具">
          <div
            class="action-group"
            ref="messagesGroupRef"
            @mouseenter="onMessagesEnter"
            @mouseleave="onMessagesLeave"
            @focusout="onMessagesFocusout"
            @keydown="onMessagesKeydown"
          >
            <button id="board-messages" ref="messagesTriggerRef" class="action-toggle action-direct" type="button" aria-haspopup="dialog" aria-controls="messages-dialog" :aria-expanded="messagesOpen" :title="'角标按工作项去重，不含风险或已发送邮件'" :aria-label="`工作项提醒，${messageCount} 项`" @click="toggleMessages">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 10a7 7 0 1 1 14 0v4l2 3H3l2-3zM10 20a3 3 0 0 0 4 0" /></svg>
              工作项提醒<b id="board-message-count">{{ messageCount || '' }}</b>
            </button>
            <div v-if="messagesOpen" ref="messagesPopoverRef" class="board-dialog messages-popover" id="messages-dialog" role="dialog" aria-labelledby="messages-dialog-title" :style="messagesFloatingStyles">
              <header class="dr-head"><h2 id="messages-dialog-title">工作项提醒 · {{ msgCounts.all }} 项</h2><button type="button" class="dr-x" aria-label="关闭" @click="dismissMessages">×</button></header>
              <div class="seg" role="group" aria-label="消息筛选" style="margin:10px 0 12px">
                <button v-for="item in [['all','全部'],['late','已逾期'],['start','应开工'],['pending','待补信息']]" :key="item[0]" type="button" class="seg-btn" :class="{ on: msgFilter === item[0] }" :aria-pressed="msgFilter === item[0]" @click="msgFilter = item[0] as typeof msgFilter">{{ item[1] }} {{ msgCounts[item[0] as keyof typeof msgCounts] }}</button>
              </div>
              <div class="messages-popover-list" data-msg-list>
                <button v-for="{ task, alerts } in msgShown" :key="task.id" type="button" class="board-message-row" :data-message-task="task.id" @click="dismissMessages(); openRecordDrawer('task', task.id)">
                  <span class="msg-title">{{ task.title }}</span>
                  <span class="task-alerts">
                    <span v-for="r in taskAlertTags(task)" :key="r" class="task-alert" :class="{ pending: r === '待补信息' }">{{ r }}</span>
                  </span>
                  <small class="small muted">{{ [alerts.shouldStart ? '计划开始 ' + fmtFull(task.planStart) : '', taskPath(task), task.owner || ''].filter(Boolean).join(' · ') }}</small>
                </button>
                <p v-if="!msgShown.length" class="empty-mini">当前筛选下没有提醒。</p>
              </div>
            </div>
          </div>
          <RouterLink id="board-page-link" class="action-toggle action-direct" to="/board">
            <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2" /><path d="M4 9h16M9 9v11" /></svg>
            工作看板
          </RouterLink>
          <RouterLink id="requirements-link" class="action-toggle action-direct" to="/requirements">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6h11M9 12h11M9 18h11" /><path d="M4 6h.01M4 12h.01M4 18h.01" /></svg>
            需求管理
          </RouterLink>
          <DocManagementMenu />
          <a href="/reports" target="_blank" rel="noopener" id="report-center" class="action-toggle action-direct" title="在新标签页打开周报中心">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-8 8" /><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>
            周报中心
          </a>
          <RouterLink id="settings-link" class="action-toggle action-direct" to="/settings">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /><circle cx="8" cy="6" r="2" /><circle cx="15" cy="12" r="2" /><circle cx="10" cy="18" r="2" /></svg>
            配置
          </RouterLink>
          <div class="home-search-zone" data-testid="home-search-zone">
          <button
            id="home-search-trigger"
            type="button"
            class="action-toggle action-direct home-search-trigger"
            aria-haspopup="dialog"
            :aria-expanded="homeSearchOpen ? 'true' : 'false'"
            data-testid="home-search-trigger"
            @click="homeSearchOpen = true"
          >
            <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m16.5 16.5 4 4" /></svg>
            搜索
          </button>
          </div>
        </nav>
      </div>
    </header>

    <HomeFuzzySearchDialog v-model:open="homeSearchOpen" @search="onHomeSearchSubmit" />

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
            <h2 id="kw-title">工作</h2>
            <span class="head-actions">
              <button type="button" class="btn tiny" id="kw-all" aria-label="全部工作项" @click="openListDialog('task')">全部</button>
              <button type="button" class="btn tiny primary" id="kw-add" title="新增工作项" aria-label="新增工作项" @click="openRecordDrawer('task', null)">＋</button>
            </span>
          </div>
        </div>
        <div id="keywork-list" class="panel-list" :aria-busy="corePart.loading || coreInitialLoading">
          <UiSkeleton v-if="coreInitialLoading" :lines="3" class="panel-skeleton" />
          <div v-if="corePart.error" class="panel-state-note" :data-testid="'kw-state-note'">
            <span>{{ corePart.status === 401 ? '登录状态失效' : corePart.status === 403 ? '无权限查看工作数据' : '工作数据加载失败' }}<template v-if="kwRows.length">（当前为上次更新数据）</template></span>
            <button type="button" class="btn tiny" data-testid="kw-retry" :disabled="corePart.loading" @click="store.loadCore">重试</button>
          </div>
          <div
            v-for="x in coreInitialLoading ? [] : kwShown"
            :key="x.id"
            class="mini-row"
            :data-task="x.id"
            title="点击查看这条工作项"
            @click="onMiniRowClick($event, 'task', x.id)"
          >
            <span class="tag task mini-tag" :class="x.status">{{ TASK_TEXT[x.status] || '待开始' }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('task', x.id)">{{ x.title }}</button>
              <div class="mini-meta" v-html="homePathHtml(x)"></div>
              <div v-if="taskFlags(x) || taskAlertTags(x).length" class="mini-flags">
                <span v-if="taskFlags(x)" class="task-plan">{{ taskFlags(x) }}</span>
                <span v-for="t in taskAlertTags(x)" :key="t" class="task-alert" :class="{ pending: t === '待补信息' }">{{ t }}</span>
              </div>
            </div>
            <span class="mini-date plain">{{ x.dueDate ? fmtFull(x.dueDate) : '未定' }}</span>
          </div>
          <div v-if="!kwRows.length && !coreInitialLoading && !corePart.error" class="empty-mini" data-testid="kw-empty">
            <span>尚无未完成的工作项。</span><button type="button" class="btn tiny" data-empty-add="task" @click="openRecordDrawer('task', null)">＋ 新增工作项</button>
          </div>
          <button v-if="!coreInitialLoading && !corePart.error && kwShown.length < kwRows.length" type="button" class="btn tiny show-more" @click="kwLimit += 12">继续查看（余 {{ kwRows.length - kwShown.length }} 项）</button>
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
        </div>
        <div id="risk-list" class="panel-list" :aria-busy="corePart.loading || coreInitialLoading">
          <UiSkeleton v-if="coreInitialLoading" :lines="3" class="panel-skeleton" />
          <div v-if="corePart.error" class="panel-state-note" :data-testid="'risk-state-note'">
            <span>{{ corePart.status === 401 ? '登录状态失效' : corePart.status === 403 ? '无权限查看风险数据' : '风险数据加载失败' }}<template v-if="riskRows.length">（当前为上次更新数据）</template></span>
            <button type="button" class="btn tiny" data-testid="risk-retry" :disabled="corePart.loading" @click="store.loadCore">重试</button>
          </div>
          <div
            v-for="r in coreInitialLoading ? [] : riskShown"
            :key="r.id"
            class="mini-row"
            :data-risk="r.id"
            title="点击查看这个风险点"
            @click="onMiniRowClick($event, 'risk', r.id)"
          >
            <span class="tag risk mini-tag" :class="r.status">{{ RISK_STATUS[r.status] || '待解决' }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('risk', r.id)">{{ riskTitle(r) }}</button>
              <div v-if="riskDescriptionHtml(r)" class="mini-meta risk-description md-content" v-html="riskDescriptionHtml(r)"></div>
              <div class="mini-meta" v-html="homePathHtml(r)"></div>
              <div v-if="overdueLabel(r.due)" class="mini-flags">
                <span class="task-alert">{{ overdueLabel(r.due) }}</span>
              </div>
            </div>
            <span class="mini-date plain">{{ r.due ? fmtFull(r.due) : '未定' }}</span>
          </div>
          <div v-if="!riskRows.length && !coreInitialLoading && !corePart.error" class="empty-mini" data-testid="risk-empty">
            <span>没有待解决的风险点。</span><button type="button" class="btn tiny" data-empty-add="risk" @click="openRecordDrawer('risk', null)">＋ 新增风险点</button>
          </div>
          <button v-if="!coreInitialLoading && !corePart.error && riskShown.length < riskRows.length" type="button" class="btn tiny show-more" @click="riskLimit += 12">继续查看（余 {{ riskRows.length - riskShown.length }} 项）</button>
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
        </div>
        <div id="agenda-list" class="panel-list" :aria-busy="corePart.loading || coreInitialLoading">
          <UiSkeleton v-if="coreInitialLoading" :lines="3" class="panel-skeleton" />
          <div v-if="corePart.error" class="panel-state-note" :data-testid="'agenda-state-note'">
            <span>{{ corePart.status === 401 ? '登录状态失效' : corePart.status === 403 ? '无权限查看事项数据' : '事项数据加载失败' }}<template v-if="agendaRows.length">（当前为上次更新数据）</template></span>
            <button type="button" class="btn tiny" data-testid="agenda-retry" :disabled="corePart.loading" @click="store.loadCore">重试</button>
          </div>
          <div
            v-for="x in coreInitialLoading ? [] : agendaShown"
            :key="x.id"
            class="mini-row"
            :data-agenda="x.id"
            title="点击查看这条事项"
            @click="onMiniRowClick($event, 'agenda', x.id)"
          >
            <span class="tag mini-tag" :class="x.type">{{ AGENDA_TYPE[x.type] || '事项' }}</span>
            <div class="mini-main">
              <button type="button" class="mini-title entry-heading" @click.stop="openRecordDrawer('agenda', x.id)">{{ x.title }}</button>
              <div v-if="agendaMetaHtml(x)" class="mini-meta" v-html="agendaMetaHtml(x)"></div>
              <div v-if="overdueLabel(x.dueDate)" class="mini-flags">
                <span class="task-alert">{{ overdueLabel(x.dueDate) }}</span>
              </div>
            </div>
            <span class="mini-date plain">{{ x.dueDate ? fmtFull(x.dueDate) : '未定' }}</span>
          </div>
          <div v-if="!agendaRows.length && !coreInitialLoading && !corePart.error" class="empty-mini" data-testid="agenda-empty">
            <span>没有待处理的事项。</span><button type="button" class="btn tiny" data-empty-add="agenda" @click="openRecordDrawer('agenda', null)">＋ 新增事项</button>
          </div>
          <button v-if="!coreInitialLoading && !corePart.error && agendaShown.length < agendaRows.length" type="button" class="btn tiny show-more" @click="agendaLimit += 12">继续查看（余 {{ agendaRows.length - agendaShown.length }} 项）</button>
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
              :initial-mode="entry.mode"
              :active="idx === stack.length - 1"
              @request-close="requestBack"
              @saved="onRecordSaved"
              @open-record="onEditorOpenRecord"
              @delete-record="promptDeleteRecord"
              @toast="toast"
              @need-conflict="onNeedConflict"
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

    <div class="toast" id="toast" :class="{ show: toastVisible, err: toastErr }" :role="toastErr ? 'alert' : 'status'" :aria-live="toastErr ? 'assertive' : 'polite'">{{ toastText }}</div>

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

    <dialog ref="moduleDlgRef" class="board-dialog module-drawer" id="module-manager-dialog" aria-labelledby="module-manager-title" data-testid="module-manager-dialog">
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
        <div v-for="(m, index) in activeModulesList" :key="m.id" class="fl-item" :data-module-row="m.id" style="flex-wrap:wrap"
          :draggable="!moduleBusy" :class="{ dragging: dragIndex === index, before: dropIndex === index && dragIndex > index, after: dropIndex === index && dragIndex >= 0 && dragIndex < index }"
          @dragstart="startDrag($event, index)" @dragover.prevent="dropIndex = index" @dragend="resetDrag" @drop.prevent="dropModule(index)">
          <button type="button" class="grip" :aria-label="'拖动排序 ' + m.name" title="拖动排序，或按上下方向键" :disabled="moduleBusy"
            @keydown.up.prevent="moveModuleOrder(index, index - 1)" @keydown.down.prevent="moveModuleOrder(index, index + 1)">⠿</button>
          <div class="module-rename-field">
            <input type="text" class="module-rename-input" :class="{ 'has-rename-actions': canRenameModule(m) }" @dragstart.stop.prevent :value="moduleRenameDrafts[m.id] ?? ''" :placeholder="m.name" :aria-label="'重命名 ' + m.name" @input="moduleRenameDrafts[m.id] = ($event.target as HTMLInputElement).value" />
            <div v-if="canRenameModule(m)" class="module-rename-actions">
              <button type="button" class="module-rename-btn save" :disabled="moduleBusy" :aria-label="'保存名称 ' + m.name" title="保存名称" @click="renameModule(m)">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5" /></svg>
              </button>
              <button type="button" class="module-rename-btn clear" :disabled="moduleBusy" :aria-label="'清除重命名 ' + m.name" title="清除" @click="clearModuleRename(m.id)">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
              </button>
            </div>
          </div>
          <span class="mini-note">{{ m.stages.length ? `${m.completedCount}/${m.stages.length} 已完成` : '暂无阶段' }}</span>
          <button type="button" class="btn tiny" :disabled="moduleBusy" :aria-label="'关键功能 ' + m.name" @click="editFeatures(m)">功能</button>
          <button type="button" class="btn tiny" :disabled="moduleBusy" @click="toggleArchiveModule(m)">归档</button>
          <button type="button" class="btn tiny danger" :disabled="moduleBusy" :aria-label="'删除模块 ' + m.name" @click="moduleDlgRef?.close(); promptDeleteModule(m.id, m.name)">删除</button>
        </div>
      </div>
      <div v-if="archivedModulesList.length" class="dr-sect">
        <div class="tl-head"><span>已归档（{{ archivedModulesList.length }}）</span></div>
        <div v-for="m in archivedModulesList" :key="m.id" class="fl-item" :data-module-row="m.id">
          <span class="mini-title">{{ m.name }}</span>
          <span class="mini-note">{{ m.stages.length }} 个阶段</span>
          <button type="button" class="btn tiny" :disabled="moduleBusy" @click="toggleArchiveModule(m)">激活</button>
        </div>
      </div>
    </dialog>
    <dialog ref="featureDialog" class="board-dialog module-drawer feature-drawer" aria-labelledby="features-title"
      @cancel.prevent="closeFeatures" @close="featureModule = null">
      <header class="dr-head"><h2 id="features-title">关键功能</h2>
        <button type="button" class="dr-x" aria-label="关闭关键功能" @click="closeFeatures">×</button>
      </header>
      <p class="feature-name">{{ featureModule?.name }}</p>
      <div class="feature-input">
        <div aria-hidden="true" class="markers" :style="{ transform: 'translateY(-' + featureScroll + 'px)' }">
          <div v-for="(_, i) in featureText.split('\n')" :key="i">•</div>
        </div>
        <textarea v-if="featureModule" v-model="featureText" autofocus aria-label="关键功能" wrap="off" placeholder="一行一条，回车换行"
          :disabled="moduleBusy" @scroll="featureScroll = ($event.target as HTMLTextAreaElement).scrollTop"></textarea>
      </div>
      <p v-if="featureError" class="field-err" role="alert">{{ featureError }}</p>
      <div class="feature-actions">
        <button type="button" class="btn" :disabled="moduleBusy" @click="closeFeatures">取消</button>
        <button type="button" class="btn primary" :disabled="moduleBusy" @click="saveFeatures">保存</button>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.home-state-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 10px 14px;
  border: 1px solid var(--danger);
  border-radius: var(--radius-sm, 8px);
  background: var(--surface);
  color: var(--text);
  font-size: 13px;
  line-height: 1.55;
}
.home-auth-banner { border-color: var(--warn, var(--danger)); }
.home-state-text { display: flex; flex-direction: column; gap: 4px; }
.home-state-links { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 4px; }
.home-state-link { color: var(--primary); font-weight: 600; text-decoration: underline; }
.home-state-link:focus-visible,
.home-state-banner button:focus-visible,
.panel-state-note button:focus-visible,
.stat:focus-visible {
  outline: 2px solid var(--focus-ring, var(--primary));
  outline-offset: 2px;
}
.panel-state-note {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-bottom: 8px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm, 6px);
  background: var(--surface);
  color: var(--text);
  font-size: 12px;
}
.panel-skeleton { padding: 8px 4px; }
.stat:disabled { cursor: default; opacity: 1; }
.messages-popover.board-dialog {
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  width: min(720px, calc(100vw - 24px));
  max-width: none;
  height: 88dvh;
  margin: 0;
  overflow: hidden;
  background:
    linear-gradient(color-mix(in srgb, var(--surface) 86%, transparent), color-mix(in srgb, var(--surface) 86%, transparent)),
    var(--theme-glass-strong);
  -webkit-backdrop-filter: blur(var(--theme-blur-sm)) saturate(1.2);
  backdrop-filter: blur(var(--theme-blur-sm)) saturate(1.2);
}
.messages-popover::before {
  content: "";
  position: absolute;
  top: -10px;
  right: 0;
  left: 0;
  height: 10px;
}
.messages-popover:not([hidden]) { animation: messages-popover-in .18s ease-out; }
.messages-popover .dr-head, .messages-popover .seg { flex-shrink: 0; }
.messages-popover-list { flex: 1; min-height: 0; overflow: auto; }
@keyframes messages-popover-in {
  from { opacity: 0; translate: 0 -4px; }
  to { opacity: 1; translate: 0 0; }
}
.module-drawer.board-dialog {
  width: min(680px, calc(100% - 24px)); height: 100dvh; max-height: none; max-width: none;
  inset: 0 0 0 auto; margin: 0; border-radius: 0; box-sizing: border-box;
}
.module-drawer[open] { animation: drawer-in .18s ease-out; }
@keyframes drawer-in { from { transform: translateX(100%); } }
@media (prefers-reduced-motion: reduce) { .module-drawer[open] { animation: none; } }
.module-drawer .grip { color: var(--text-3); background: transparent; border: none; font-size: 21px; padding: 2px; }
.module-drawer .grip, .module-drawer [draggable=true] { cursor: grab; }
.dragging { opacity: .45; }
.before { box-shadow: inset 0 2px var(--primary); }
.after { box-shadow: inset 0 -2px var(--primary); }
.module-drawer.feature-drawer { right: 680px; width: min(440px, calc(100% - 680px)); }
.feature-drawer::backdrop { background: transparent; backdrop-filter: none; }
@media (max-width: 999px) {
  .module-drawer.feature-drawer { right: 0; width: min(440px, 100%); }
  .feature-drawer::backdrop { background: #0003; }
}
.feature-name { overflow-wrap: anywhere; font-weight: 600; margin: 16px 0 10px; }
.feature-input { position: relative; overflow: hidden; border: 1px solid var(--line); border-radius: 8px; }
.feature-input:focus-within { border-color: var(--primary); }
.feature-input textarea {
  display: block; width: 100%; height: 50dvh; padding: 10px 10px 10px 30px; border: 0;
  box-sizing: border-box; line-height: 28px; resize: vertical; white-space: pre;
}
.markers { position: absolute; top: 10px; left: 12px; line-height: 28px; pointer-events: none; }
.feature-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
.v1-main :deep(.stat .v small) { letter-spacing: 0; }
.board-actions { justify-content: flex-start; }
.home-search-zone {
  position: relative;
  margin-left: auto;
  flex: none;
  width: calc(108px + 1cm);
  align-self: stretch;
  display: flex;
  align-items: center;
  justify-content: center;
}
.home-search-zone::before {
  content: "";
  position: absolute;
  left: 0;
  top: 50%;
  transform: translateY(-50%);
  width: 1px;
  height: 20px;
  background: var(--line, var(--text-3, currentColor));
  opacity: 0.65;
  pointer-events: none;
}
@media (min-width: 1000px) {
  .board-actions > :first-child { margin-left: auto; }
}
@media (min-width: 1080px) {
  .page-meta { grid-template-columns: minmax(0, 40%) minmax(0, 1fr); }
  .board-actions :deep(.action-toggle) { padding-inline: 7px; }
}
@media (min-width: 921px) and (max-width: 1079px) {
  .page-meta { grid-template-columns: minmax(0, 40%) minmax(0, 1fr); }
  .board-actions :deep(.action-toggle) { padding-inline: 5px; gap: 4px; font-size: 13px; }
  .home-search-zone { width: calc(84px + 1cm); }
}
@media (max-width: 760px) {
  .board-actions { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .board-actions .action-toggle { padding-inline: 2px; gap: 3px; font-size: 12px; }
  .board-actions :deep(.doc-mgmt-trigger) { padding-inline: 2px; font-size: 12px; }
  .home-search-zone { grid-row: 2; grid-column: 4; margin-left: 0; width: 100%; }
  .home-search-zone::before { height: 18px; left: -4px; }
}
</style>
