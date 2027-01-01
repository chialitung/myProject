<script setup lang="ts">
import UiTabTrack from '../components/ui/UiTabTrack.vue';
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { ApiError } from '../api/client';
import { freshWorkspaceRevision } from '../api/ai';
import { assignRequirements, deleteRequirement, fetchRequirements, saveRequirement } from '../api/requirements';
import type { RequirementItem, RequirementLink } from '../api/requirements';
import { fetchFutureModules } from '../api/futureModules';
import type { FutureModule } from '../api/futureModules';
import { useWorkspaceStore } from '../stores/workspace';
import { useHomeBoardStore } from '../stores/homeBoard';
import { UiButton, UiCloseButton, UiDialog, UiPageHeader, UiSyncStatus } from '../components/ui';
import ModuleSelect from '../components/requirements/ModuleSelect.vue';
import ReqTable from '../components/requirements/ReqTable.vue';
import V1MdField from '../features/home-v1/V1MdField.vue';
import { findFirstInvalidControl, getFocusableElements, revealAndFocusField } from '../components/record/formFocusUtils';
import FieldAiReviewDialog from '../features/ai/FieldAiReviewDialog.vue';
import MaterialSourcePanel from '../features/ai/MaterialSourcePanel.vue';
import { useFieldAiReview } from '../features/ai/useFieldAiReview';
import { mdBlock } from '../features/home-v1/v1Utils';
import {
  REQ_LINK_TYPE_LABELS,
  REQ_STATUS_LABELS,
  applyRequirementStatusChange,
  buildRequesterOptions,
  buildRequirementSavePayload,
  generateRequirementId,
  readLastCreatedModuleId,
  requirementFieldRules,
  resolveNewRequirementModuleId,
  writeLastCreatedModuleId,
  todayIso,
  validateRequirementForm,
} from '../features/requirements/requirementLogic';
import type { RequirementFormState } from '../features/requirements/requirementLogic';
import '../styles/v1/requirements.css';

const route = useRoute();
const workspace = useWorkspaceStore();
const homeBoard = useHomeBoardStore();

const items = ref<RequirementItem[]>([]);
const futureModules = ref<FutureModule[]>([]);
const allLinks = ref<RequirementLink[]>([]);
const linksDraft = ref<RequirementLink[]>([]);
const progress = ref<Array<{ id: string; date: string; body: string }>>([]);
const selectedId = ref('');
const isCreate = ref(false);
const drawerOpen = ref(false);
const drawerRef = ref<HTMLElement | null>(null);
const formElRef = ref<HTMLFormElement | null>(null);
const childFormRef = ref<HTMLElement | null>(null);
const dirtyConfirmOpen = ref(false);
const dirtySaving = ref(false);
const formBaseline = ref('');
const progressBaseline = ref('');
let drawerOpener: HTMLElement | null = null;
let savedBodyOverflow: string | null = null;
const sourceBlockOpen = ref(false);
const loading = ref(true);
const saving = ref(false);
const conflictReloading = ref(false);

const filterStatus = ref('');
const filterModule = ref('');
const filterPerson = ref('');
const filterVersion = ref('');
const sortOrder = ref('desc');
const grouped = ref(false);
const searchQuery = ref(typeof route.query.q === 'string' ? route.query.q : '');
const selectedIds = reactive(new Set<string>());
let userOpenedDrawer = false;

const form = reactive<RequirementFormState>({
  id: '', title: '', requester: '', proposed_at: todayIso(), description: '', status: 'review', version: '', reason: '', module_id: null,
});
const fieldErrors = reactive<Record<string, string>>({});
type ReqErrorSource = 'local' | 'server';
const fieldErrorSources: Record<string, ReqErrorSource> = {};
const fieldErrorSnapshots: Record<string, string> = {};
const bannerError = ref('');
const loadError = ref('');
const saveFailed = ref(false);
const syncState = ref<'idle' | 'busy' | 'success' | 'error'>('idle');
const syncMsg = ref('');
const lastWas412 = ref(false);
const noticeMsg = ref('');

interface PendingRequirement {
  form: RequirementFormState;
  spec: string;
}

const reqLinkSpec = ref('depends:0');
const reqPickerOpen = ref(false);
const reqLinkQuery = ref('');
const reqLinkModule = ref('');
const reqSelectedIds = ref<string[]>([]);
const pendingReqs = ref<PendingRequirement[]>([]);
const reqNewOpen = ref(false);
const childForm = reactive<RequirementFormState>({
  id: '', title: '', requester: '', proposed_at: todayIso(), description: '', status: 'review', version: '', reason: '', module_id: null,
});
const childLinkSpec = ref('depends:0');
const childDraftBaseline = ref('');
const childError = ref('');
const childFieldErrors = reactive<Record<string, string>>({});
const childFieldErrorSnapshots: Record<string, string> = {};
const deleteOpen = ref(false);
const deleting = ref(false);
const progressDate = ref(todayIso());
const progressBody = ref('');

const { reviewOpen, reviewProps, openReview, applyReview, canRestore, restore, clearSnapshots } =
  useFieldAiReview((msg, isErr) => {
    if (isErr) bannerError.value = msg;
    else {
      noticeMsg.value = msg;
      bannerError.value = '';
    }
  });

const modules = computed(() => workspace.modules);
const rules = computed(() => requirementFieldRules(form.status));
const statusTabs = [
  { key: '', label: '全部' },
  { key: 'review', label: '待评估' },
  { key: 'deferred', label: '暂缓' },
  { key: 'scheduled', label: '已进版' },
  { key: 'discarded', label: '已废弃' },
];

function statusLabel(s: string): string {
  return REQ_STATUS_LABELS[s] || s || '待评估';
}

const activeFutureModules = computed(() => futureModules.value.filter((m) => !m.deleted));

function moduleName(id?: number | null): string {
  if (!id) return '待归类';
  return modules.value.find((m) => Number(m.id) === Number(id))?.name
    || futureModules.value.find((m) => m.id === Number(id))?.name
    || `模块 ${id}`;
}

const personOptions = computed(() =>
  [...new Set(items.value.map((it) => (it.requester || '').trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN')),
);
const requesterOptions = computed(() => buildRequesterOptions(workspace.stakeholders, personOptions.value));
const versionOptions = computed(() =>
  [...new Set(items.value.map((it) => (it.version || '').trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'zh-CN')),
);

const baseFiltered = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  return items.value.filter((it) => {
    if (filterModule.value && String(it.module_id ?? 'unassigned') !== String(filterModule.value)) return false;
    if (filterPerson.value && it.requester !== filterPerson.value) return false;
    if (filterVersion.value && (it.version || '') !== filterVersion.value) return false;
    if (q && !`${it.title} ${it.id} ${it.requester} ${it.description || ''}`.toLowerCase().includes(q)) return false;
    return true;
  });
});

const filteredItems = computed(() =>
  filterStatus.value ? baseFiltered.value.filter((it) => it.status === filterStatus.value) : baseFiltered.value,
);

const sortedItems = computed(() => {
  const rows = [...filteredItems.value];
  if (sortOrder.value === 'title') return rows.sort((a, b) => a.title.localeCompare(b.title, 'zh-CN'));
  const dir = sortOrder.value === 'asc' ? 1 : -1;
  return rows.sort((a, b) => (a.proposed_at || '').localeCompare(b.proposed_at || '') * dir);
});

const groupedRows = computed(() => {
  const map = new Map<number, RequirementItem[]>();
  for (const it of sortedItems.value) {
    const mid = Number(it.module_id) || 0;
    const list = map.get(mid) || [];
    list.push(it);
    map.set(mid, list);
  }
  return [...map.entries()].map(([mid, list]) => ({ moduleId: mid, name: moduleName(mid), items: list }));
});

const emptyText = computed(() => {
  return items.value.length ? '没有匹配的需求，请调整筛选条件。' : '暂无需求，点击「新增需求」记录第一条需求。';
});

const syncText = computed(() => {
  if (loading.value || saving.value) return saving.value ? '保存中…' : '正在加载…';
  return syncState.value === 'idle' ? '' : syncMsg.value;
});
const syncStatusKind = computed<'busy' | 'success' | 'error' | undefined>(() => {
  if (loading.value || saving.value) return 'busy';
  return syncState.value === 'idle' ? undefined : syncState.value;
});

function onSyncRetry() {
  if (saving.value || loading.value || conflictReloading.value) return;
  if (lastWas412.value) {
    void onReloadAfterConflict();
    return;
  }
  if (drawerOpen.value && saveFailed.value) void onSave();
  else void loadAll();
}

const visibleLinks = computed(() => linksDraft.value.filter((l) => l.from === form.id || l.to === form.id));

const LINK_REVERSE_LABELS: Record<string, string> = {
  contains: '隶属于',
  depends: '被依赖',
  evolves: '后续演进',
  replaces: '被取代',
  duplicate: '有重复提报',
};

const linkSpecOptions = Object.keys(REQ_LINK_TYPE_LABELS).flatMap((type) => [
  { value: `${type}:0`, label: REQ_LINK_TYPE_LABELS[type] },
  { value: `${type}:1`, label: LINK_REVERSE_LABELS[type] || REQ_LINK_TYPE_LABELS[type] },
]);

const reqPickerItems = computed(() => {
  const q = reqLinkQuery.value.trim().toLowerCase();
  return items.value.filter((it) => {
    if (it.id === form.id) return false;
    if (reqLinkModule.value && String(it.module_id) !== String(reqLinkModule.value)) return false;
    if (q && !`${it.title} ${it.description || ''}`.toLowerCase().includes(q)) return false;
    return true;
  });
});

const assignmentModule = ref('');
const pendingAssignment = computed(() => filteredItems.value
  .filter(it => it.module_id == null && selectedIds.has(it.id)).map(it => it.id));

async function assignSelected() {
  const ids = pendingAssignment.value;
  if (!ids.length || !assignmentModule.value || saving.value) return;
  saving.value = true;
  loadError.value = '';
  try {
    await assignRequirements(ids, Number(assignmentModule.value), await freshWorkspaceRevision());
    ids.forEach(id => selectedIds.delete(id));
    assignmentModule.value = '';
    await loadAll();
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '归类失败，请刷新后重试';
  } finally {
    saving.value = false;
  }
}

const allSelected = computed(() => filteredItems.value.length > 0 && filteredItems.value.every((it) => selectedIds.has(it.id)));
const someSelected = computed(() => !allSelected.value && filteredItems.value.some((it) => selectedIds.has(it.id)));

function statusCount(key: string): number {
  return key ? baseFiltered.value.filter((it) => it.status === key).length : baseFiltered.value.length;
}

function clearErrors() {
  for (const k of Object.keys(fieldErrors)) delete fieldErrors[k];
  for (const k of Object.keys(fieldErrorSources)) delete fieldErrorSources[k];
  for (const k of Object.keys(fieldErrorSnapshots)) delete fieldErrorSnapshots[k];
  bannerError.value = '';
  saveFailed.value = false;
  lastWas412.value = false;
}

function setReqFieldError(key: string, msg: string, source: ReqErrorSource) {
  if (!(key in form)) return;
  fieldErrors[key] = msg;
  fieldErrorSources[key] = source;
  fieldErrorSnapshots[key] = JSON.stringify(form[key as keyof RequirementFormState] ?? null);
}

function clearEditedReqFieldErrors() {
  for (const key of Object.keys(fieldErrors)) {
    if (!(key in form)) continue;
    if (JSON.stringify(form[key as keyof RequirementFormState] ?? null) !== fieldErrorSnapshots[key]) {
      delete fieldErrors[key];
      delete fieldErrorSources[key];
      delete fieldErrorSnapshots[key];
    }
  }
}

function formSnapshot(): string {
  return JSON.stringify({
    title: form.title, requester: form.requester, proposed_at: form.proposed_at,
    description: form.description, status: form.status, version: form.version,
    reason: form.reason, module_id: form.module_id ?? null,
  });
}

function childDraftSnapshot(): string {
  return JSON.stringify({
    title: childForm.title, requester: childForm.requester, proposed_at: childForm.proposed_at,
    description: childForm.description, status: childForm.status, module_id: childForm.module_id ?? null,
    linkSpec: childLinkSpec.value,
  });
}

const childFormDirty = computed(() => reqNewOpen.value && childDraftSnapshot() !== childDraftBaseline.value);

const drawerDirty = computed(() =>
  childFormDirty.value ||
  formSnapshot() !== formBaseline.value ||
  JSON.stringify(progress.value.map((p) => ({ id: p.id, date: p.date, body: p.body }))) !== progressBaseline.value ||
  linksDirty.value ||
  pendingReqs.value.length > 0 ||
  Boolean(progressBody.value.trim()),
);

function syncModuleSelectA11y() {
  const pairs: Array<[string, string | undefined, string]> = [
    ['req-module-select', fieldErrors.module_id, 'req-module-error'],
    ['req-new-link-module-select', childFieldErrors.module_id, 'req-new-link-module-error'],
  ];
  for (const [id, err, errId] of pairs) {
    const btn = document.getElementById(id);
    if (!btn) continue;
    if (err) {
      btn.setAttribute('aria-invalid', 'true');
      btn.setAttribute('aria-describedby', errId);
    } else {
      btn.removeAttribute('aria-invalid');
      btn.removeAttribute('aria-describedby');
    }
  }
}

watch(
  () => [fieldErrors.module_id, childFieldErrors.module_id, drawerOpen.value, reqNewOpen.value] as const,
  () => { void nextTick(syncModuleSelectA11y); },
  { immediate: true },
);

watch(
  () => ({ ...form }),
  () => clearEditedReqFieldErrors(),
);

watch(
  () => ({ ...childForm }),
  (snapshot) => {
    for (const key of Object.keys(childFieldErrors)) {
      if (JSON.stringify((snapshot as Record<string, unknown>)[key] ?? null) !== childFieldErrorSnapshots[key]) {
        delete childFieldErrors[key];
        delete childFieldErrorSnapshots[key];
      }
    }
    childError.value = Object.values(childFieldErrors).filter(Boolean).join('；');
  },
);

function assignFormFromItem(it: RequirementItem) {
  form.id = it.id;
  form.title = it.title;
  form.requester = it.requester;
  form.proposed_at = (it.proposed_at || '').slice(0, 10);
  form.description = it.description;
  form.status = it.status;
  form.version = it.version || '';
  form.reason = it.reason || '';
  form.module_id = it.module_id;
  progress.value = Array.isArray(it.progress) ? it.progress.map((p) => ({ ...p })) : [];
  editingProgressId.value = null;
  progressEditError.value = '';
  linksDraft.value = allLinks.value.map((l) => ({ ...l }));
  resetLinkDraftState();
  formBaseline.value = formSnapshot();
  progressBaseline.value = JSON.stringify(progress.value.map((p) => ({ id: p.id, date: p.date, body: p.body })));
}

const linksBaseline = ref<RequirementLink[]>([]);
const linksDirty = ref(false);

function resetLinkDraftState() {
  clearSnapshots();
  linksBaseline.value = linksDraft.value.map((l) => ({ ...l }));
  linksDirty.value = false;
  pendingReqs.value = [];
  reqPickerOpen.value = false;
  reqSelectedIds.value = [];
  reqNewOpen.value = false;
  reqLinkQuery.value = '';
  reqLinkModule.value = '';
  reqLinkSpec.value = 'depends:0';
  progressBody.value = '';
  progressDate.value = todayIso();
}

function selectRequirement(it: RequirementItem) {
  clearErrors();
  noticeMsg.value = '';
  selectedId.value = it.id;
  isCreate.value = false;
  sourceBlockOpen.value = false;
  assignFormFromItem(it);
  drawerOpen.value = true;
}

function startCreate() {
  clearErrors();
  noticeMsg.value = '';
  sourceBlockOpen.value = false;
  isCreate.value = true;
  selectedId.value = '';
  Object.assign(form, {
    id: generateRequirementId(),
    title: '',
    requester: '',
    proposed_at: todayIso(),
    description: '',
    status: 'review',
    version: '',
    reason: '',
    module_id: resolveNewRequirementModuleId(readLastCreatedModuleId(), modules.value, futureModules.value),
  });
  progress.value = [];
  linksDraft.value = allLinks.value.map((l) => ({ ...l }));
  resetLinkDraftState();
  formBaseline.value = formSnapshot();
  progressBaseline.value = JSON.stringify(progress.value.map((p) => ({ id: p.id, date: p.date, body: p.body })));
}

function rememberDrawerOpener() {
  const active = document.activeElement as HTMLElement | null;
  if (active && active !== document.body) drawerOpener = active;
}

function startCreateAndOpen() {
  userOpenedDrawer = true;
  rememberDrawerOpener();
  startCreate();
  drawerOpen.value = true;
}

function onRowOpen(it: RequirementItem) {
  userOpenedDrawer = true;
  rememberDrawerOpener();
  selectRequirement(it);
}

function performCloseDrawer() {
  drawerOpen.value = false;
  reqPickerOpen.value = false;
  reqNewOpen.value = false;
  dirtyConfirmOpen.value = false;
  clearErrors();
  const back = drawerOpener;
  drawerOpener = null;
  void nextTick(() => {
    const target = back && back.isConnected && !back.closest('[inert]')
      ? back
      : document.querySelector<HTMLElement>('[data-testid="req-new-btn"]');
    target?.focus({ preventScroll: true });
  });
}

function closeDrawer() {
  if (!drawerOpen.value || saving.value) return;
  if (drawerDirty.value) {
    dirtyConfirmOpen.value = true;
    return;
  }
  performCloseDrawer();
}

function onDirtyDiscard() {
  dirtyConfirmOpen.value = false;
  performCloseDrawer();
}

async function onDirtySave() {
  if (dirtySaving.value || reqNewOpen.value) return;
  dirtySaving.value = true;
  try {
    await onSave();
  } finally {
    dirtySaving.value = false;
    dirtyConfirmOpen.value = false;
  }
}

function onEsc() {
  if (dirtyConfirmOpen.value) {
    dirtyConfirmOpen.value = false;
    return;
  }
  if (reqNewOpen.value) {
    if (childFormDirty.value) closeDrawer();
    else closeNewLinkInline(true);
    return;
  }
  if (deleteOpen.value) {
    deleteOpen.value = false;
    return;
  }
  if (progressDeleteOpen.value) {
    progressDeleteOpen.value = false;
    return;
  }
  if (reviewOpen.value) {
    reviewOpen.value = false;
    return;
  }
  if (reqPickerOpen.value) {
    reqPickerOpen.value = false;
    return;
  }
  if (drawerOpen.value) closeDrawer();
}

function onStatusChange(next: string) {
  const updated = applyRequirementStatusChange({ ...form }, next);
  form.status = updated.status;
  form.version = updated.version;
  form.reason = updated.reason;
  delete fieldErrors.version;
  delete fieldErrors.reason;
}

function toggleSelect(id: string) {
  if (selectedIds.has(id)) selectedIds.delete(id);
  else selectedIds.add(id);
}

function toggleSelectAll() {
  if (allSelected.value) filteredItems.value.forEach((it) => selectedIds.delete(it.id));
  else filteredItems.value.forEach((it) => selectedIds.add(it.id));
}

function groupAllSelected(rows: RequirementItem[]): boolean {
  return rows.length > 0 && rows.every((it) => selectedIds.has(it.id));
}

function toggleGroup(rows: RequirementItem[]) {
  if (groupAllSelected(rows)) rows.forEach((it) => selectedIds.delete(it.id));
  else rows.forEach((it) => selectedIds.add(it.id));
}

function resetFilters() {
  searchQuery.value = '';
  filterModule.value = '';
  filterPerson.value = '';
  filterVersion.value = '';
  filterStatus.value = '';
  sortOrder.value = 'desc';
  grouped.value = false;
}

function csvCell(v: unknown): string {
  const s = String(v ?? '');
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function downloadSelected() {
  const rows = sortedItems.value.filter((it) => selectedIds.has(it.id));
  if (!rows.length) return;
  const header = ['需求标题', '所属模块', '状态', '目标版本', '提出人', '提出日期', '需求描述'];
  const lines = rows.map((it) => [
    it.title, moduleName(it.module_id), statusLabel(it.status), it.version || '', it.requester, (it.proposed_at || '').slice(0, 10), it.description || '',
  ].map(csvCell).join(','));
  const blob = new Blob(['﻿' + [header.join(','), ...lines].join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `需求管理-${todayIso()}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function linkLabel(edge: RequirementLink): string {
  const outgoing = edge.from === form.id;
  if (outgoing) return REQ_LINK_TYPE_LABELS[edge.type] || edge.type;
  return LINK_REVERSE_LABELS[edge.type] || (REQ_LINK_TYPE_LABELS[edge.type] || edge.type);
}

function linkPeerId(edge: RequirementLink): string {
  return edge.from === form.id ? edge.to : edge.from;
}

function linkPeerTitle(edge: RequirementLink): string {
  const peerId = linkPeerId(edge);
  const found = items.value.find((it) => it.id === peerId);
  if (found) return found.title;
  const pending = pendingReqs.value.find((p) => p.form.id === peerId);
  return pending ? pending.form.title : peerId;
}

function isPendingPeer(edge: RequirementLink): boolean {
  const peerId = linkPeerId(edge);
  return pendingReqs.value.some((p) => p.form.id === peerId);
}

function edgeFromSpec(spec: string, peerId: string): RequirementLink {
  const [type, dir] = spec.split(':');
  return dir === '1'
    ? { from: peerId, to: form.id, type }
    : { from: form.id, to: peerId, type };
}

function hasLinkEdge(edge: RequirementLink): boolean {
  return linksDraft.value.some((l) => l.from === edge.from && l.to === edge.to && l.type === edge.type);
}

function isLinkPickedLinked(id: string): boolean {
  return hasLinkEdge(edgeFromSpec(reqLinkSpec.value, id));
}

function toggleReqPicker() {
  reqPickerOpen.value = !reqPickerOpen.value;
}

function applyPickedLinks() {
  const next = linksDraft.value.map((l) => ({ ...l }));
  for (const id of reqSelectedIds.value) {
    const edge = edgeFromSpec(reqLinkSpec.value, id);
    if (edge.from !== edge.to && !next.some((l) => l.from === edge.from && l.to === edge.to && l.type === edge.type)) {
      next.push(edge);
    }
  }
  linksDraft.value = next;
  linksDirty.value = true;
  reqSelectedIds.value = [];
  reqPickerOpen.value = false;
}

function restoreChildTriggerFocus() {
  void nextTick(() => {
    drawerRef.value?.querySelector<HTMLElement>('[data-testid="req-link-new-open"]')?.focus({ preventScroll: true });
  });
}

function closeNewLinkInline(restoreFocus = true) {
  reqNewOpen.value = false;
  childDraftBaseline.value = '';
  for (const k of Object.keys(childFieldErrors)) delete childFieldErrors[k];
  for (const k of Object.keys(childFieldErrorSnapshots)) delete childFieldErrorSnapshots[k];
  childError.value = '';
  if (restoreFocus) restoreChildTriggerFocus();
}

function cancelNewLink() {
  closeNewLinkInline(true);
}

function openNewLinkDialog() {
  const modRaw = reqLinkModule.value || form.module_id || modules.value[0]?.id || null;
  for (const k of Object.keys(childFieldErrors)) delete childFieldErrors[k];
  for (const k of Object.keys(childFieldErrorSnapshots)) delete childFieldErrorSnapshots[k];
  Object.assign(childForm, {
    id: generateRequirementId(),
    title: reqLinkQuery.value.trim(),
    requester: form.requester,
    proposed_at: todayIso(),
    description: '',
    status: 'review',
    version: '',
    reason: '',
    module_id: modRaw != null ? Number(modRaw) : null,
  });
  childLinkSpec.value = reqLinkSpec.value;
  childError.value = '';
  childDraftBaseline.value = childDraftSnapshot();
  reqNewOpen.value = true;
  void nextTick(() => {
    document.getElementById('req-new-link-title-input')?.focus({ preventScroll: true });
    syncModuleSelectA11y();
  });
}

async function focusFirstChildError() {
  await nextTick();
  revealAndFocusField(findFirstInvalidControl(childFormRef.value), childFormRef.value);
  syncModuleSelectA11y();
}

async function confirmNewLink() {
  const errors = validateRequirementForm(childForm);
  for (const k of Object.keys(childFieldErrors)) delete childFieldErrors[k];
  for (const k of Object.keys(childFieldErrorSnapshots)) delete childFieldErrorSnapshots[k];
  for (const [k, msg] of Object.entries(errors)) {
    childFieldErrors[k] = msg;
    childFieldErrorSnapshots[k] = JSON.stringify((childForm as unknown as Record<string, unknown>)[k] ?? null);
  }
  syncModuleSelectA11y();
  if (Object.keys(errors).length) {
    childError.value = Object.values(errors).join('；');
    await focusFirstChildError();
    return;
  }
  const snapshot: PendingRequirement = { form: { ...childForm }, spec: childLinkSpec.value };
  pendingReqs.value = [...pendingReqs.value, snapshot];
  const edge = edgeFromSpec(childLinkSpec.value, snapshot.form.id);
  if (!hasLinkEdge(edge)) linksDraft.value = [...linksDraft.value, edge];
  linksDirty.value = true;
  reqNewOpen.value = false;
  reqSelectedIds.value = [];
  restoreChildTriggerFocus();
}

function addProgressLocal() {
  const body = progressBody.value.trim();
  if (!body || !progressDate.value) return;
  const id = `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  progress.value = [...progress.value, { id, date: progressDate.value, body }];
  progressBody.value = '';
}

const progressSaving = ref(false);
const editingProgressId = ref<string | null>(null);
const editProgressDate = ref('');
const editProgressBody = ref('');
const progressEditError = ref('');
const progressDeleteOpen = ref(false);
const progressDeleteTargetId = ref('');
const progressDeleteError = ref('');

const savedProgressIds = computed(() => {
  const cur = items.value.find((it) => it.id === selectedId.value);
  return new Set((cur?.progress ?? []).map((p) => p.id));
});

function startEditProgress(p: { id: string; date: string; body: string }) {
  if (progressSaving.value) return;
  editingProgressId.value = p.id;
  editProgressDate.value = p.date;
  editProgressBody.value = p.body;
  progressEditError.value = '';
}

function cancelEditProgress() {
  editingProgressId.value = null;
  progressEditError.value = '';
}

async function persistProgress(nextList: Array<{ id: string; date: string; body: string }>): Promise<string> {
  progressSaving.value = true;
  try {
    const currentRev = await freshWorkspaceRevision();
    const pool = await fetchRequirements();
    const res = await saveRequirement(
      { id: form.id, progress: nextList },
      pool.data.links ?? allLinks.value,
      false,
      currentRev,
    );
    progress.value = (res.data.item.progress ?? []).map((p) => ({ ...p }));
    upsertItem(res.data.item);
    return '';
  } catch (err) {
    return err instanceof Error ? err.message : '进展保存失败，请重试';
  } finally {
    progressSaving.value = false;
  }
}

async function confirmEditProgress() {
  const id = editingProgressId.value;
  if (!id || progressSaving.value) return;
  const body = editProgressBody.value.trim();
  const date = editProgressDate.value;
  if (!body || !date) {
    progressEditError.value = !body ? '进展内容不能为空' : '请填写进展日期';
    return;
  }
  progressEditError.value = '';
  const next = progress.value.map((p) => (p.id === id ? { ...p, date, body } : p));
  if (isCreate.value || !savedProgressIds.value.has(id)) {
    progress.value = next;
    editingProgressId.value = null;
    return;
  }
  const errMsg = await persistProgress(next);
  if (errMsg) progressEditError.value = errMsg;
  else editingProgressId.value = null;
}

function openDeleteProgress(id: string) {
  if (id === 'initial' || progressSaving.value) return;
  progressDeleteTargetId.value = id;
  progressDeleteError.value = '';
  progressDeleteOpen.value = true;
}

async function confirmDeleteProgress() {
  if (progressSaving.value) return;
  const id = progressDeleteTargetId.value;
  if (!id || id === 'initial') return;
  const next = progress.value.filter((p) => p.id !== id);
  if (isCreate.value || !savedProgressIds.value.has(id)) {
    progress.value = next;
    progressDeleteOpen.value = false;
    return;
  }
  const errMsg = await persistProgress(next);
  if (errMsg) {
    progressDeleteError.value = errMsg;
  } else {
    if (editingProgressId.value === id) cancelEditProgress();
    progressDeleteOpen.value = false;
    progressDeleteTargetId.value = '';
  }
}

function openReqAi(which: 'title' | 'description' | 'progress') {
  const labelMap = { title: '需求标题', description: '最新需求描述', progress: '新增进展内容' };
  const label = labelMap[which];
  const textMap = {
    title: form.title,
    description: form.description,
    progress: progressBody.value,
  };
  const text = textMap[which];
  const rawContext = which === 'title'
    ? { description: form.description, progress: progress.value.map((p) => p.body).join('\n') }
    : {};
  const context: Record<string, string> = {};
  for (const [k, v] of Object.entries(rawContext)) {
    if (v && v.trim()) context[k] = v;
  }
  if (which !== 'title' && !text.trim()) {
    bannerError.value = '请先填写' + label;
    return;
  }
  if (which === 'title' && !text.trim() && Object.keys(context).length === 0) {
    bannerError.value = '请先填写需求描述或相关进展';
    return;
  }
  bannerError.value = '';
  const getSet = which === 'title'
    ? { get: () => form.title, set: (v: string) => { form.title = v; } }
    : which === 'description'
      ? { get: () => form.description, set: (v: string) => { form.description = v; } }
      : { get: () => progressBody.value, set: (v: string) => { progressBody.value = v; } };
  openReview({
    key: which,
    kind: 'requirement',
    field: which,
    label,
    text,
    context: Object.keys(context).length ? context : undefined,
    get: getSet.get,
    set: getSet.set,
  });
}

async function loadAll() {
  loading.value = true;
  loadError.value = '';
  syncState.value = 'busy';
  syncMsg.value = '正在加载…';
  try {
    const res = await fetchRequirements();
    items.value = res.data.items ?? [];
    allLinks.value = res.data.links ?? [];
    if (!linksDirty.value) {
      linksDraft.value = allLinks.value.map((l) => ({ ...l }));
      linksBaseline.value = linksDraft.value.map((l) => ({ ...l }));
    }
    if (userOpenedDrawer) return;
    const qItem = typeof route.query.item === 'string' ? route.query.item : '';
    const qReq = typeof route.query.req_id === 'string' ? route.query.req_id : '';
    const targetId = qItem || qReq;
    const target = targetId ? items.value.find((it) => String(it.id) === targetId) : undefined;
    if (target) {
      selectRequirement(target);
    } else {
      drawerOpen.value = false;
      if (items.value[0]) {
        selectedId.value = items.value[0].id;
        isCreate.value = false;
        assignFormFromItem(items.value[0]);
      } else {
        startCreate();
        drawerOpen.value = false;
      }
    }
  } catch (err) {
    const msg = err instanceof Error && err.message ? err.message : '需求加载失败';
    loadError.value = msg;
    bannerError.value = msg;
    syncState.value = 'error';
    syncMsg.value = '加载失败：' + msg;
  } finally {
    loading.value = false;
    if (!loadError.value && syncState.value === 'busy') {
      syncState.value = 'idle';
      syncMsg.value = '';
    }
  }
}

async function loadFutureModules() {
  try {
    const res = await fetchFutureModules();
    futureModules.value = res.data.items ?? [];
  } catch (err) {
    console.warn('未来模块加载失败', err);
  }
}

function removeLink(edge: RequirementLink) {
  const peerId = linkPeerId(edge);
  linksDraft.value = linksDraft.value.filter((l) => !(l.from === edge.from && l.to === edge.to && l.type === edge.type));
  linksDirty.value = true;
  if (pendingReqs.value.some((p) => p.form.id === peerId)) {
    pendingReqs.value = pendingReqs.value.filter((p) => p.form.id !== peerId);
    linksDraft.value = linksDraft.value.filter((l) => l.from !== peerId && l.to !== peerId);
  }
}

function upsertItem(item: RequirementItem) {
  items.value = items.value.some((it) => it.id === item.id)
    ? items.value.map((it) => (it.id === item.id ? item : it))
    : [...items.value, item];
}

async function onSave() {
  if (saving.value || lastWas412.value || conflictReloading.value) return;
  const wasCreate = isCreate.value;
  clearErrors();
  noticeMsg.value = '';
  const localErrors = validateRequirementForm(form);
  if (Object.keys(localErrors).length) {
    for (const [k, msg] of Object.entries(localErrors)) setReqFieldError(k, msg, 'local');
    bannerError.value = Object.values(localErrors).join('；');
    void nextTick(syncModuleSelectA11y);
    await nextTick();
    revealAndFocusField(findFirstInvalidControl(formElRef.value), drawerRef.value);
    return;
  }
  if (progressBody.value.trim() && !progressDate.value) {
    bannerError.value = '请填写进展日期';
    return;
  }
  addProgressLocal();
  if (editingProgressId.value) {
    const editBody = editProgressBody.value.trim();
    if (!editBody || !editProgressDate.value) {
      bannerError.value = '编辑进展时，日期和内容不能为空';
      return;
    }
    progress.value = progress.value.map((p) => (p.id === editingProgressId.value ? { ...p, date: editProgressDate.value, body: editBody } : p));
    editingProgressId.value = null;
  }
  saving.value = true;
  syncState.value = 'busy';
  syncMsg.value = '保存中…';
  try {
    let currentRev = await freshWorkspaceRevision();
    const linkKeyOf = (l: RequirementLink) => `${l.from}\n${l.to}\n${l.type}`;
    const baseKeys = new Set(linksBaseline.value.map(linkKeyOf));
    const draftKeys = new Set(linksDraft.value.map(linkKeyOf));
    const removedLinkKeys = new Set(
      linksBaseline.value.filter((l) => !draftKeys.has(linkKeyOf(l))).map(linkKeyOf),
    );
    const addedLinks = linksDraft.value.filter((l) => !baseKeys.has(linkKeyOf(l)));
    let workingLinks: RequirementLink[] = (await fetchRequirements()).data.links ?? [];
    const createdChildIds = new Set<string>();
    for (const child of [...pendingReqs.value]) {
      const childRes = await saveRequirement(
        buildRequirementSavePayload(child.form),
        workingLinks.map((l) => ({ ...l })),
        true,
        currentRev,
      );
      currentRev = childRes.revision ?? (await freshWorkspaceRevision());
      createdChildIds.add(child.form.id);
      workingLinks = childRes.data.links ?? workingLinks;
      allLinks.value = workingLinks;
      upsertItem(childRes.data.item);
      pendingReqs.value = pendingReqs.value.filter((p) => p.form.id !== child.form.id);
    }
    const validIds = new Set(items.value.map((it) => it.id));
    validIds.add(form.id);
    for (const id of createdChildIds) validIds.add(id);
    const seen = new Set<string>();
    const finalLinks: RequirementLink[] = [];
    const mergedLinks = [...workingLinks.filter((l) => !removedLinkKeys.has(linkKeyOf(l))), ...addedLinks];
    for (const l of mergedLinks) {
      const key = `${l.from} ${l.to} ${l.type}`;
      if (seen.has(key) || l.from === l.to || !validIds.has(l.from) || !validIds.has(l.to)) continue;
      seen.add(key);
      finalLinks.push({ from: l.from, to: l.to, type: l.type });
    }
    let res: Awaited<ReturnType<typeof saveRequirement>>;
    if (isCreate.value) {
      const staged = progress.value.map((p) => ({ ...p }));
      const firstRes = await saveRequirement(buildRequirementSavePayload(form), finalLinks, true, currentRev);
      res = firstRes;
      if (staged.length) {
        const fullProgress = [...(firstRes.data.item.progress ?? []), ...staged];
        const rev2 = firstRes.revision ?? (await freshWorkspaceRevision());
        res = await saveRequirement(
          buildRequirementSavePayload(form, fullProgress),
          firstRes.data.links ?? finalLinks,
          false,
          rev2,
        );
      }
    } else {
      res = await saveRequirement(buildRequirementSavePayload(form, progress.value), finalLinks, false, currentRev);
    }
    upsertItem(res.data.item);
    allLinks.value = res.data.links ?? finalLinks;
    selectedId.value = res.data.item.id;
    isCreate.value = false;
    assignFormFromItem(res.data.item);
    if (wasCreate) {
      writeLastCreatedModuleId(Number(res.data.item.module_id));
    }
    syncState.value = 'success';
    syncMsg.value = '已保存';
    performCloseDrawer();
  } catch (err) {
    if (err instanceof ApiError) {
      bannerError.value = err.message;
      if (err.status === 412) lastWas412.value = true;
      const details = (err.details ?? {}) as { fields?: Array<{ field?: string; message?: string }> };
      for (const f of details.fields ?? []) {
        if (f.field && f.field in form) setReqFieldError(f.field, f.message || err.message, 'server');
      }
    }
    if (Object.keys(fieldErrors).length) {
      void nextTick(syncModuleSelectA11y);
      await nextTick();
      revealAndFocusField(findFirstInvalidControl(formElRef.value), drawerRef.value);
    } else {
      bannerError.value = err instanceof Error ? err.message : '保存失败';
    }
    noticeMsg.value = '';
    syncState.value = 'error';
    if (lastWas412.value) {
      saveFailed.value = false;
      if (!bannerError.value.includes('冲突')) bannerError.value = '保存冲突：' + bannerError.value;
      syncMsg.value = bannerError.value;
    } else {
      if (!bannerError.value.includes('失败')) bannerError.value = '保存失败：' + bannerError.value;
      saveFailed.value = true;
      syncMsg.value = bannerError.value.startsWith('保存失败') ? bannerError.value : '保存失败：' + bannerError.value;
    }
  } finally {
    saving.value = false;
  }
}

async function onReloadAfterConflict() {
  if (conflictReloading.value) return;
  conflictReloading.value = true;
  saveFailed.value = false;
  const prevId = form.id;
  try {
    await loadAll();
    if (!loadError.value) {
      lastWas412.value = false;
      const found = items.value.find((it) => it.id === prevId);
      if (found) selectRequirement(found);
      bannerError.value = '';
    }
  } finally {
    conflictReloading.value = false;
  }
}

async function onConfirmDelete() {
  if (deleting.value || !selectedId.value) return;
  deleting.value = true;
  try {
    const rev = await freshWorkspaceRevision();
    await deleteRequirement(selectedId.value, rev);
    deleteOpen.value = false;
    items.value = items.value.filter((it) => it.id !== selectedId.value);
    allLinks.value = allLinks.value.filter((l) => l.from !== selectedId.value && l.to !== selectedId.value);
    selectedIds.delete(selectedId.value);
    performCloseDrawer();
  } catch (err) {
    bannerError.value = err instanceof Error ? err.message : '删除失败';
    deleteOpen.value = false;
  } finally {
    deleting.value = false;
  }
}

onMounted(async () => {
  document.title = '需求管理 · 项目进展看板';
  window.addEventListener('keydown', onKeydownWindow);
  void homeBoard.load().catch(() => {});
  if (!workspace.modules.length) {
    const { apiClient } = await import('../api/client');
    const res = await apiClient.bootstrap();
    workspace.applyBootstrap(res.data, res.revision ?? undefined);
  }
  await Promise.all([loadAll(), loadFutureModules()]);
  if (drawerOpen.value && isCreate.value && !form.module_id && modules.value.length) {
    form.module_id = Number(modules.value[0].id);
    formBaseline.value = formSnapshot();
  }
});

function onKeydownWindow(e: KeyboardEvent) {
  if (e.key === 'Escape' && !e.isComposing) {
    if (document.querySelector('dialog[open]')) return;
    if (!drawerOpen.value && !dirtyConfirmOpen.value && !reqNewOpen.value && !deleteOpen.value && !progressDeleteOpen.value) return;
    onEsc();
    e.preventDefault();
    return;
  }
  if (e.key !== 'Tab' || e.defaultPrevented || !drawerOpen.value || dirtyConfirmOpen.value) return;
  if (document.querySelector('dialog[open]') || document.querySelector('.ui-overlay')) return;
  const focusables = getFocusableElements(drawerRef.value);
  if (!focusables.length) {
    e.preventDefault();
    drawerRef.value?.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement as HTMLElement | null;
  if (e.shiftKey && (active === first || !drawerRef.value?.contains(active))) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && (active === last || !drawerRef.value?.contains(active))) {
    e.preventDefault();
    first.focus();
  }
}

watch(drawerOpen, (open) => {
  if (open) {
    if (savedBodyOverflow === null) {
      savedBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    void nextTick(() => {
      document.getElementById('title')?.focus({ preventScroll: true });
    });
  } else if (savedBodyOverflow !== null) {
    document.body.style.overflow = savedBodyOverflow;
    savedBodyOverflow = null;
  }
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydownWindow);
  if (savedBodyOverflow !== null) {
    document.body.style.overflow = savedBodyOverflow;
    savedBodyOverflow = null;
  }
});
</script>

<template>
  <div class="req-v1-page" data-view="requirements">
    <header class="ui-page-header-shell req-header-shell" :inert="drawerOpen || undefined">
      <UiPageHeader title="需求管理" main-class="heading">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M7 3.5h7l4 4v13H7z" /><path d="M14 3.5v4h4" /><path d="M10 12h5M10 15.5h5" /></svg>
          </span>
        </template>
      </UiPageHeader>
    </header>
    <main :inert="drawerOpen || undefined">
      <UiSyncStatus id="sync" :text="syncText" :status="syncStatusKind" :busy="loading || saving" @retry="onSyncRetry" />
      <section class="panel">
        <div class="req-tabs-bar ui-tab-bar">
          <nav aria-label="按状态筛选" id="tabs">
            <UiTabTrack>
              <button
                v-for="t in statusTabs"
                :key="t.key"
                type="button"
                :data-tab="t.key"
                :aria-pressed="filterStatus === t.key"
                @click="filterStatus = t.key"
              >
                <svg class="req-tab-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path v-if="!t.key" d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z" />
                  <path v-else-if="t.key === 'review'" d="M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6" />
                  <path v-else-if="t.key === 'deferred'" d="M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM10 9v6m4-6v6" />
                  <path v-else-if="t.key === 'scheduled'" d="M4 5h16v16H4zM8 3v4m8-4v4M4 10h16M9 15l2 2 4-4" />
                  <path v-else d="M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM6 6l12 12" />
                </svg>
                {{ t.label }}<span>{{ statusCount(t.key) }}</span>
              </button>
            </UiTabTrack>
          </nav>
          <div class="req-header-actions">
            <button class="btn primary" id="add" type="button" data-testid="req-new-btn" @click="startCreateAndOpen">＋ 新增需求</button>
          </div>
        </div>
        <div class="filters" id="filters">
          <input id="search" v-model="searchQuery" type="search" placeholder="搜索需求标题或描述" aria-label="搜索需求" data-testid="req-search">
          <select id="module" v-model="filterModule" aria-label="筛选模块" data-testid="req-filter-module">
            <option value="">全部模块</option>
            <option value="unassigned">待归类</option>
            <optgroup label="正式模块">
              <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </optgroup>
            <optgroup label="未来模块">
              <option v-for="m in activeFutureModules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </optgroup>
          </select>
          <select v-model="filterPerson" aria-label="筛选提出人">
            <option value="">全部提出人</option>
            <option v-for="p in personOptions" :key="p" :value="p">{{ p }}</option>
          </select>
          <select v-model="filterVersion" aria-label="筛选目标版本">
            <option value="">全部版本</option>
            <option v-for="v in versionOptions" :key="v" :value="v">{{ v }}</option>
          </select>
          <select v-model="filterStatus" aria-label="筛选状态" data-testid="req-filter-status">
            <option value="">全部状态</option>
            <option value="review">待评估</option>
            <option value="deferred">暂缓</option>
            <option value="scheduled">已进版</option>
            <option value="discarded">已废弃</option>
          </select>
          <select id="order" v-model="sortOrder" aria-label="排序">
            <option value="desc">提出日期 ↓</option>
            <option value="asc">提出日期 ↑</option>
            <option value="title">标题排序</option>
          </select>
          <button class="btn" id="group" type="button" :aria-pressed="grouped" @click="grouped = !grouped">按模块分组</button>
          <button class="link" id="reset" type="button" @click="resetFilters">重置</button>
        </div>
        <div class="selection">
          <label>
            <input type="checkbox" :checked="allSelected" :indeterminate="someSelected" :disabled="!filteredItems.length" aria-label="全选当前结果" @change="toggleSelectAll">
            全选当前结果
          </label>
          <span id="selectedCount" role="status">已选 {{ selectedIds.size }} 条</span>
          <template v-if="pendingAssignment.length">
            <select v-model="assignmentModule" aria-label="待归类需求的目标模块" style="width:auto;max-width:100%">
              <option value="">选择模块</option>
              <option v-for="m in [...modules, ...activeFutureModules].filter(m => !('archived' in m && m.archived))" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </select>
            <button class="btn" type="button" :disabled="!assignmentModule || saving || loading" @click="assignSelected">归类 {{ pendingAssignment.length }} 条</button>
          </template>
          <button class="btn" id="download" type="button" :disabled="!selectedIds.size" @click="downloadSelected">下载 Excel</button>
        </div>
        <div id="downloadError" class="error" role="alert"></div>
        <div v-if="loadError" class="error req-load-error" role="alert" data-testid="req-load-error">
          <span>{{ loadError }}</span>
          <button type="button" class="btn" data-testid="req-load-retry" @click="loadAll">重试</button>
        </div>
        <div id="results" :aria-busy="loading ? 'true' : undefined">
          <div v-if="loading" class="empty">正在加载…</div>
          <div v-else-if="!sortedItems.length" class="empty">{{ emptyText }}</div>
          <template v-else-if="grouped">
            <template v-for="g in groupedRows" :key="g.moduleId">
              <h3 class="group">
                <label>
                  <input type="checkbox" :checked="groupAllSelected(g.items)" :aria-label="'全选模块 ' + g.name" @change="toggleGroup(g.items)">
                  {{ g.name }} · {{ g.items.length }}
                </label>
              </h3>
              <ReqTable :rows="g.items" :selected-ids="selectedIds" :module-name="moduleName" :status-label="statusLabel" @open="onRowOpen" @toggle="toggleSelect" />
            </template>
          </template>
          <ReqTable v-else :rows="sortedItems" :selected-ids="selectedIds" :module-name="moduleName" :status-label="statusLabel" @open="onRowOpen" @toggle="toggleSelect" />
        </div>
      </section>
    </main>

    <div v-if="drawerOpen" class="req-drawer-backdrop" aria-hidden="true" @click="closeDrawer" />
    <Transition name="drawer-panel">
      <div v-if="drawerOpen" id="drawer" ref="drawerRef" class="req-v1-drawer ui-drawer-panel ui-drawer-panel--lg" role="dialog" aria-modal="true" aria-labelledby="dt" data-testid="req-drawer" tabindex="-1">
        <header class="ui-drawer-header req-drawer-header">
          <UiCloseButton label="关闭详情" data-testid="req-drawer-close" class="req-drawer-close-btn" @click="closeDrawer" />
          <h2 id="dt" class="ui-drawer-title">{{ isCreate ? '新增需求' : (form.title || '需求详情') }}</h2>
        </header>
        <form id="edit" ref="formElRef" novalidate class="req-edit-form" :aria-busy="saving ? 'true' : undefined" @submit.prevent="onSave">
        <div class="scroll ui-drawer-body">
          <p v-if="noticeMsg" class="req-notice" role="status" data-testid="req-saved-notice">{{ noticeMsg }}</p>
          <div class="md-field req-title-field">
            <div class="md-field-head">
              <label for="title">需求标题<b class="req">*</b></label>
              <span class="md-field-ai">
                <button type="button" class="ai-wand" data-ai-tip="AI优化与审查" data-ai-field="title" data-ai-label="需求标题" :aria-label="'AI优化与审查需求标题，发送至 DeepSeek，按量计费'" @click="openReqAi('title')"></button>
                <button v-if="canRestore('title', form.title)" type="button" class="ai-restore-btn" data-ai-restore="title" title="恢复原文：需求标题" aria-label="恢复原文：需求标题" @click="restore('title')">↶</button>
              </span>
            </div>
            <input id="title" v-model="form.title" placeholder="输入功能名称" required data-testid="req-title" :aria-invalid="fieldErrors.title ? 'true' : undefined" :aria-describedby="fieldErrors.title ? 'req-title-error' : undefined">
            <p v-if="fieldErrors.title" id="req-title-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.title }}</p>
          </div>
          <div class="pair">
            <div class="req-module-field">
              <label for="req-module-select">所属模块</label>
              <ModuleSelect
                id="req-module-select"
                v-model="form.module_id"
                :formal-modules="modules"
                :future-modules="futureModules"
                :model-label="form.module_id != null ? moduleName(form.module_id) : ''"
                :testid="'req-module'"
                @changed="loadFutureModules"
              />
              <p v-if="fieldErrors.module_id" id="req-module-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.module_id }}</p>
            </div>
            <label>需求状态
              <select :value="form.status" data-testid="req-status" @change="onStatusChange(($event.target as HTMLSelectElement).value)">
                <option value="review">待评估</option>
                <option value="deferred">暂缓</option>
                <option value="scheduled">已进版</option>
                <option value="discarded">已废弃</option>
              </select>
            </label>
            <div class="req-field-block">
              <label for="req-requester-select">提出人</label>
              <select id="req-requester-select" v-model="form.requester" data-testid="req-requester" :aria-invalid="fieldErrors.requester ? 'true' : undefined" :aria-describedby="fieldErrors.requester ? 'req-requester-error' : undefined">
                <option value="">待补充</option>
                <option v-for="p in requesterOptions" :key="p" :value="p">{{ p }}</option>
              </select>
              <p v-if="fieldErrors.requester" id="req-requester-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.requester }}</p>
            </div>
            <div class="req-field-block">
              <label for="req-proposed-at-input">提出日期</label>
              <input id="req-proposed-at-input" type="date" v-model="form.proposed_at" data-testid="req-proposed-at" :aria-invalid="fieldErrors.proposed_at ? 'true' : undefined" :aria-describedby="fieldErrors.proposed_at ? 'req-proposed-at-error' : undefined">
              <p v-if="fieldErrors.proposed_at" id="req-proposed-at-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.proposed_at }}</p>
            </div>
          </div>
          <div v-if="rules.showVersion" class="req-field-block">
            <label for="req-version-input">目标版本</label>
            <input id="req-version-input" v-model="form.version" placeholder="版本号或名称" data-testid="req-version" :aria-invalid="fieldErrors.version ? 'true' : undefined" :aria-describedby="fieldErrors.version ? 'req-version-error' : undefined">
            <p v-if="fieldErrors.version" id="req-version-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.version }}</p>
          </div>
          <div v-if="rules.showReason" class="req-field-block">
            <label for="req-reason-input">废弃原因</label>
            <textarea id="req-reason-input" v-model="form.reason" rows="2" data-testid="req-reason" :aria-invalid="fieldErrors.reason ? 'true' : undefined" :aria-describedby="fieldErrors.reason ? 'req-reason-error' : undefined"></textarea>
            <p v-if="fieldErrors.reason" id="req-reason-error" class="ui-field-error req-field-error" role="alert">{{ fieldErrors.reason }}</p>
          </div>

          <V1MdField
            id="req-description"
            label="最新需求描述"
            v-model="form.description"
            :rows="5"
            placeholder="记录使用场景、功能和业务规则"
            required
            ai="description"
            :can-restore="canRestore('description', form.description)"
            :error="fieldErrors.description || ''"
            error-key="description"
            data-testid="req-description-field"
            @ai-click="openReqAi('description')"
            @restore="restore('description')"
          />

          <section id="history">
            <div class="section"><h3>需求进展</h3><span id="range">{{ progress.length }} 条</span></div>
            <div id="entries">
              <article v-for="p in progress" :key="p.id" class="progress-entry-card" :data-progress-id="p.id">
                <div class="row req-progress-card-head">
                  <div class="req-progress-meta">
                    <strong>{{ p.date }}</strong>
                    <span v-if="isCreate || !savedProgressIds.has(p.id)" class="req-pending-tag">待保存</span>
                  </div>
                  <div v-if="editingProgressId !== p.id" class="req-progress-actions">
                    <button type="button" class="req-progress-icon-btn" aria-label="编辑进展" title="编辑进展" data-testid="req-progress-edit" :disabled="progressSaving" @click="startEditProgress(p)">
                      <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
                    </button>
                    <button v-if="p.id !== 'initial'" type="button" class="req-progress-icon-btn req-progress-delete-btn" aria-label="删除进展" title="删除进展" data-testid="req-progress-delete" :disabled="progressSaving" @click="openDeleteProgress(p.id)">
                      <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
                    </button>
                  </div>
                </div>
                <template v-if="editingProgressId === p.id">
                  <input v-model="editProgressDate" type="date" aria-label="进展日期" class="req-progress-date req-progress-edit-date">
                  <V1MdField :id="`req-progress-edit-body-${p.id}`" label="进展内容" v-model="editProgressBody" :rows="3" placeholder="记录最新进展、反馈或决定" />
                  <div v-if="progressEditError" class="req-progress-error" role="alert" data-testid="req-progress-edit-error">{{ progressEditError }}</div>
                  <div class="req-progress-edit-actions">
                    <button type="button" class="btn primary" data-testid="req-progress-edit-save" :disabled="progressSaving || !editProgressBody.trim() || !editProgressDate" @click="confirmEditProgress">{{ progressSaving ? '保存中…' : '保存进展' }}</button>
                    <button type="button" class="btn" data-testid="req-progress-edit-cancel" :disabled="progressSaving" @click="cancelEditProgress">取消</button>
                  </div>
                </template>
                <div v-else class="md-content" v-html="mdBlock(p.body, homeBoard.mentionNames)"></div>
              </article>
            </div>
            <div class="req-progress-add-box">
              <input v-model="progressDate" type="date" aria-label="进展日期" class="req-progress-date">
              <V1MdField id="req-progress-body" label="新增进展内容" v-model="progressBody" :rows="3" placeholder="记录最新进展、反馈或决定" ai="progress" :can-restore="canRestore('progress', progressBody)" @ai-click="openReqAi('progress')" @restore="restore('progress')" />
              <div>
                <button type="button" class="btn" data-testid="req-progress-add" :disabled="!progressBody.trim()" @click="addProgressLocal">＋ 新增进展</button>
              </div>
            </div>
          </section>

          <div class="section"><h3>关联需求</h3></div>
          <div id="links">
            <div v-for="(edge, idx) in visibleLinks" :key="edge.from + edge.to + edge.type + idx" class="row req-link-row" data-testid="req-link-row">
              <span class="link-desc">
                <span>{{ linkLabel(edge) }} · {{ linkPeerTitle(edge) }}</span>
                <span v-if="isPendingPeer(edge)" class="req-pending-tag" data-testid="req-pending-badge">待新建</span>
              </span>
              <button type="button" class="link req-remove-link" aria-label="移除关联" @click="removeLink(edge)">移除</button>
            </div>
          </div>
          <div class="req-link-actions">
            <button type="button" class="btn" data-testid="req-link-open" :aria-expanded="reqPickerOpen" @click="toggleReqPicker">＋ 关联需求</button>
            <button type="button" class="btn" data-testid="req-link-new-open" @click="openNewLinkDialog">＋ 新建需求并关联</button>
          </div>
          <div v-if="reqPickerOpen" class="req-link-picker" data-testid="req-link-picker">
            <select v-model="reqLinkSpec" aria-label="关系类型与方向" data-testid="req-link-spec">
              <option v-for="opt in linkSpecOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
            </select>
            <div class="req-link-picker-filters">
              <input v-model="reqLinkQuery" type="search" placeholder="搜索已有需求的标题或描述" aria-label="搜索关联需求" data-testid="req-link-search">
              <select v-model="reqLinkModule" aria-label="关联模块筛选" data-testid="req-link-module">
                <option value="">全部模块</option>
                <optgroup label="正式模块">
                  <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
                </optgroup>
                <optgroup label="未来模块">
                  <option v-for="m in activeFutureModules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
                </optgroup>
              </select>
            </div>
            <div class="req-link-check-list">
              <label v-for="it in reqPickerItems" :key="it.id" class="req-link-check-row">
                <input type="checkbox" v-model="reqSelectedIds" :value="it.id" :data-pk-req="it.id" :disabled="isLinkPickedLinked(it.id)">
                <span class="req-pick-title">{{ it.title }}</span>
                <span class="req-pick-meta">{{ moduleName(it.module_id) }} · {{ statusLabel(it.status) }}</span>
                <span v-if="isLinkPickedLinked(it.id)" class="req-linked-tag">已关联</span>
              </label>
            </div>
            <div class="req-link-picker-foot">
              <span>已选 {{ reqSelectedIds.length }} 条</span>
              <button type="button" class="btn primary" data-testid="req-link-apply" :disabled="!reqSelectedIds.length" @click="applyPickedLinks">确认关联</button>
            </div>
          </div>
          <section v-if="reqNewOpen" ref="childFormRef" class="req-link-child-dialog req-link-child-inline" role="region" aria-labelledby="req-link-child-inline-title" data-testid="req-link-new-inline">
            <div class="req-child-inline-head">
              <h3 id="req-link-child-inline-title">新建需求并关联</h3>
              <UiCloseButton label="取消新建关联" data-testid="req-link-new-cancel-x" @click="cancelNewLink" />
            </div>
            <div class="req-field-block">
              <label for="req-new-link-title-input">需求标题</label>
              <input id="req-new-link-title-input" v-model="childForm.title" placeholder="输入功能名称" data-testid="req-new-link-title" :aria-invalid="childFieldErrors.title ? 'true' : undefined" :aria-describedby="childFieldErrors.title ? 'req-new-link-title-error' : undefined">
              <p v-if="childFieldErrors.title" id="req-new-link-title-error" class="ui-field-error req-field-error" role="alert">{{ childFieldErrors.title }}</p>
            </div>
            <div class="req-child-pair">
              <div class="req-module-field">
                <label for="req-new-link-module-select">所属模块</label>
                <ModuleSelect
                  id="req-new-link-module-select"
                  v-model="childForm.module_id"
                  :formal-modules="modules"
                  :future-modules="futureModules"
                  :model-label="childForm.module_id != null ? moduleName(childForm.module_id) : ''"
                  :testid="'req-new-link-module'"
                  @changed="loadFutureModules"
                />
                <p v-if="childFieldErrors.module_id" id="req-new-link-module-error" class="ui-field-error req-field-error" role="alert">{{ childFieldErrors.module_id }}</p>
              </div>
              <div class="req-field-block">
                <label for="req-new-link-requester-input">提出人</label>
                <input id="req-new-link-requester-input" v-model="childForm.requester" placeholder="姓名" data-testid="req-new-link-requester" :aria-invalid="childFieldErrors.requester ? 'true' : undefined" :aria-describedby="childFieldErrors.requester ? 'req-new-link-requester-error' : undefined">
                <p v-if="childFieldErrors.requester" id="req-new-link-requester-error" class="ui-field-error req-field-error" role="alert">{{ childFieldErrors.requester }}</p>
              </div>
              <div class="req-field-block">
                <label for="req-new-link-date-input">提出日期</label>
                <input id="req-new-link-date-input" type="date" v-model="childForm.proposed_at" data-testid="req-new-link-date" :aria-invalid="childFieldErrors.proposed_at ? 'true' : undefined" :aria-describedby="childFieldErrors.proposed_at ? 'req-new-link-date-error' : undefined">
                <p v-if="childFieldErrors.proposed_at" id="req-new-link-date-error" class="ui-field-error req-field-error" role="alert">{{ childFieldErrors.proposed_at }}</p>
              </div>
              <label>关系
                <select v-model="childLinkSpec" aria-label="子需求关系类型与方向" data-testid="req-new-link-spec">
                  <option v-for="opt in linkSpecOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                </select>
              </label>
            </div>
            <V1MdField id="req-link-child-desc" label="需求描述" v-model="childForm.description" :rows="3" required :error="childFieldErrors.description || ''" error-key="description" />
            <div v-if="childError" class="req-link-child-error" role="alert" data-testid="req-link-new-error">{{ childError }}</div>
            <div class="req-child-inline-actions">
              <UiButton size="sm" variant="secondary" data-testid="req-link-new-cancel" @click="cancelNewLink">取消</UiButton>
              <UiButton size="sm" variant="primary" data-testid="req-link-new-confirm" @click="confirmNewLink">确认并关联</UiButton>
            </div>
          </section>
          <details
            v-if="!isCreate && form.id"
            :key="`req-source-${form.id}`"
            class="req-source-details"
            data-testid="req-source-details"
            @toggle="sourceBlockOpen = ($event.target as HTMLDetailsElement).open"
          >
            <summary>材料来源</summary>
            <MaterialSourcePanel v-if="sourceBlockOpen" target-kind="requirement" :target-id="form.id" />
          </details>
        </div>
        <div v-if="bannerError" id="editError" class="error" data-testid="req-error" role="alert">
          {{ bannerError }}
          <button v-if="lastWas412" type="button" class="link" data-testid="req-reload-btn" @click="onReloadAfterConflict">刷新重载</button>
          <button v-if="saveFailed && !lastWas412" type="button" class="link req-retry-btn" data-testid="req-retry-btn" :disabled="saving" @click="onSave">重试</button>
        </div>
        <footer class="ui-drawer-footer req-drawer-footer">
          <button v-if="!isCreate && selectedId" type="button" class="btn req-delete-btn ui-footer-start" data-testid="req-delete-btn" @click="deleteOpen = true">删除</button>
          <button type="button" class="btn" @click="closeDrawer">取消</button>
          <button class="btn primary" type="submit" id="save" data-testid="req-save-btn" :disabled="saving || lastWas412 || conflictReloading">{{ saving ? '保存中…' : '保存需求' }}</button>
        </footer>
        </form>
      </div>
    </Transition>

    <UiDialog v-model:open="progressDeleteOpen" title="删除进展" variant="alert">
      <p class="env-confirm-text">确认删除这条进展？删除后不可直接恢复。</p>
      <p v-if="progressDeleteError" class="req-progress-error" role="alert" data-testid="req-progress-delete-error">{{ progressDeleteError }}</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="progressSaving" @click="progressDeleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="progressSaving" data-testid="req-progress-delete-confirm" @click="confirmDeleteProgress">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="deleteOpen" title="删除需求" variant="alert">
      <p class="env-confirm-text">确认删除需求「{{ form.title }}」？删除后不可直接恢复。</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" @click="onConfirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="dirtyConfirmOpen" title="保存对当前需求的修改？" variant="alert">
      <p v-if="reqNewOpen">内联子需求有尚未确认的修改。请继续编辑完成确认，或明确放弃并关闭整个需求抽屉。</p>
      <p v-else>当前需求有未保存的修改。你可以继续编辑、放弃修改，或保存后关闭。</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" data-dirty-action="stay" data-testid="req-dirty-stay" :disabled="dirtySaving" @click="dirtyConfirmOpen = false">继续编辑</UiButton>
        <UiButton size="sm" variant="secondary" data-dirty-action="discard" data-testid="req-dirty-discard" :disabled="dirtySaving" @click="onDirtyDiscard">放弃修改</UiButton>
        <UiButton v-if="!reqNewOpen" size="sm" variant="primary" data-dirty-action="save" data-testid="req-dirty-save" :loading="dirtySaving" :disabled="dirtySaving" @click="onDirtySave">{{ dirtySaving ? '保存中…' : '保存并关闭' }}</UiButton>
      </template>
    </UiDialog>
    <FieldAiReviewDialog v-model:open="reviewOpen" v-bind="reviewProps" @apply="applyReview" />
  </div>
</template>

<style>
.req-v1-page .req-drawer-backdrop {
  position: fixed; inset: 0; z-index: 1190;
  background: var(--overlay-backdrop, var(--theme-backdrop, rgba(15, 23, 42, 0.28)));
}
.req-v1-page .req-field-block { display: flex; flex-direction: column; min-width: 0; }
.req-v1-page .req-field-block > label { font-weight: 550; }
.req-v1-page .req-field-error { margin: 5px 0 0; }
.req-v1-page .req-v1-drawer {
  position: fixed; top: 0; right: 0; bottom: 0; z-index: 1200; display: flex; flex-direction: column; margin: 0;
}
.req-v1-page .req-v1-drawer form { flex: 1; min-height: 0; }
.req-v1-page .req-header-actions .btn { display: inline-flex; align-items: center; text-decoration: none; white-space: nowrap; }
.req-v1-page .req-saved-notice {
  margin: 10px 0 4px; padding: 7px 10px; border-radius: 6px;
  background: var(--ok-soft); color: var(--ok); font-size: 13px;
}
.req-v1-page .progress-entry-card .md-content { margin: 6px 0 0; color: var(--text); font-size: 13px; }
.req-v1-page .req-progress-card-head { justify-content: space-between; flex-wrap: nowrap; }
.req-v1-page .req-progress-meta { display: flex; align-items: center; gap: 8px; min-width: 0; }
.req-v1-page .req-progress-meta .req-pending-tag { margin-left: 0; }
.req-v1-page .req-progress-actions { display: inline-flex; align-items: center; gap: 4px; margin-left: auto; flex: none; }
.req-v1-page .row .req-progress-icon-btn {
  display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px;
  padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--muted);
  cursor: pointer; text-decoration: none; font-weight: 400;
}
.req-v1-page .row .req-progress-icon-btn:hover { color: var(--primary); text-decoration: none; }
.req-v1-page .row .req-progress-icon-btn.req-progress-delete-btn:hover { color: var(--danger); text-decoration: none; }
.req-v1-page .row .req-progress-icon-btn:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.req-v1-page .row .req-progress-icon-btn:disabled { opacity: 0.5; cursor: default; }
.req-v1-page .req-progress-edit-date { width: 160px; margin-top: 4px; }
.req-v1-page .req-progress-edit-actions { display: flex; gap: 8px; margin-top: 10px; }
.req-v1-page .req-progress-error { margin: 6px 0 0; color: var(--danger); font-size: 13px; }
.req-v1-page .progress-entry-card .md-content p { color: var(--text); font-size: 13px; }
.req-v1-page .req-progress-add-box { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; padding: 12px; border: 1px dashed var(--line); border-radius: 10px; }
.req-v1-page .req-progress-add-box label { margin-top: 0; }
.req-v1-page .req-progress-add-box .req-progress-date { width: 160px; }
.req-v1-page .req-link-actions { display: flex; align-items: center; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
.req-v1-page .req-link-picker { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; padding: 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--card); }
.req-v1-page .req-link-picker-filters { display: flex; gap: 8px; align-items: center; }
.req-v1-page .req-link-picker-filters input { flex: 1; min-width: 0; }
.req-v1-page .req-link-picker-filters select { width: 150px; flex: none; }
.req-v1-page .req-link-check-list { max-height: 220px; overflow-y: auto; display: flex; flex-direction: column; }
.req-v1-page .req-link-check-row { display: flex; align-items: center; gap: 8px; margin: 0; padding: 6px 4px; font-weight: 400; cursor: pointer; }
.req-v1-page .req-link-check-row input[type="checkbox"] { width: 16px; height: 16px; flex: none; margin: 0; padding: 0; accent-color: var(--primary); }
.req-v1-page .req-pick-title { font-weight: 550; color: var(--text); overflow-wrap: anywhere; }
.req-v1-page .req-pick-meta { margin-left: auto; color: var(--muted); font-size: 12px; white-space: nowrap; }
.req-v1-page .req-link-picker-foot { display: flex; align-items: center; justify-content: space-between; color: var(--muted); font-size: 13px; }
.req-v1-page .req-pending-tag, .req-v1-page .req-linked-tag { display: inline-block; margin-left: 8px; padding: 1px 8px; border-radius: 10px; font-size: 12px; background: var(--warn-soft); color: var(--warn); }
.req-v1-page .req-linked-tag { background: var(--ok-soft); color: var(--ok); }
.req-link-child-dialog { display: flex; flex-direction: column; gap: 12px; }
.req-v1-page .req-link-child-inline {
  margin-top: 10px; padding: 14px; border: 1px solid var(--line-strong);
  border-radius: var(--radius-card, 10px); background: var(--surface);
}
.req-child-inline-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.req-child-inline-head h3 { margin: 0; font-size: 15px; font-weight: 600; color: var(--ink); }
.req-child-inline-actions { display: flex; justify-content: flex-end; gap: 8px; }
.req-v1-page .req-link-child-inline .req-field-block > input {
  display: block; width: 100%; margin-top: 5px; padding: 8px 10px;
  border: 1px solid var(--line-strong); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--text); font: inherit;
}
.req-link-child-dialog label { display: block; margin: 0; font-size: 13px; font-weight: 550; color: var(--theme-body-text); }
.req-link-child-dialog label input, .req-link-child-dialog label select {
  display: block; width: 100%; margin-top: 5px; padding: 8px 10px;
  border: 1px solid var(--theme-control); border-radius: var(--radius-sm);
  background: var(--theme-paper); color: var(--theme-body-text); font: inherit;
}
.req-link-child-dialog .req-child-pair { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.req-v1-page .pair > .req-module-field { margin-top: 14px; min-width: 0; }
.req-v1-page .req-module-field { min-width: 0; }
.req-v1-page .req-module-field > label { display: block; margin: 0; font-weight: 550; }
.req-v1-page .req-module-field .module-select-trigger { margin-top: 5px; }
.req-link-child-error { color: #ae3332; font-size: 13px; }
.req-v1-page .link-desc { flex: 1; min-width: 0; overflow-wrap: anywhere; color: var(--text); font-size: 13px; }
.req-v1-page .req-remove-link { flex: none; }
.req-v1-page .req-delete-btn { margin-right: auto; color: var(--danger); }
.req-v1-page #editError .link { margin-left: 8px; }
.req-v1-page .req-title-field { margin-top: 14px; }
.req-v1-page .req-title-field .md-field-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.req-v1-page .req-title-field .md-field-head label { margin: 0; font-weight: 550; }
.req-v1-page .req-title-field .md-field-ai { display: inline-flex; align-items: center; gap: 4px; }
.req-v1-page .req-title-field input {
  display: block; width: 100%; min-width: 0; margin-top: 5px;
  border: 1px solid var(--theme-control); background: var(--card); padding: 8px 10px;
  border-radius: var(--radius-sm); font: inherit; font-weight: 400; line-height: 1.5; color: var(--text); box-sizing: border-box;
}
.req-v1-page .req-source-details { margin: 12px 0; }
.req-v1-page .req-source-details summary { font-weight: 600; cursor: pointer; padding: 4px 0; }
.req-v1-page .req-source-details summary:focus-visible { outline: 2px solid var(--focus-ring, var(--primary)); outline-offset: 2px; border-radius: var(--radius-sm); }
.req-v1-page .req-title-field button.ai-restore-btn {
  min-width: 28px; height: 28px; padding: 0; border: 1px solid var(--line); border-radius: 6px;
  background: transparent; color: var(--primary); cursor: pointer; font-size: 15px; line-height: 1;
}
</style>
