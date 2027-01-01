<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, reactive, ref, useId, watch } from 'vue';
import type { ApiError } from '../../api/client';
import { createUuid } from '../../api/client';
import {
  createRecord,
  fetchRecordDetail,
  fetchRecords,
  getWorkspaceRevision,
  trackWorkspaceRevision,
  updateRecord,
} from '../../api/modules';
import type { ProgressEntry, RecordDetail, RecordKind, RecordSummary } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { AGENDA_TYPE_LABELS, localToday, STATUS_LABELS, statusesForKind } from './format';
import { cacheRecordDetail, notifyRecordsChanged } from './recordCache';
import { useDraftStore } from '../../stores/draft';
import { useWorkspaceStore } from '../../stores/workspace';
import { UiButton, UiDialog, UiInput, UiSwitch, UiTag } from '../../components/ui';
import ConflictDialog from '../../components/record/ConflictDialog.vue';
import PrecheckPanel from '../../components/record/PrecheckPanel.vue';
import { findFirstInvalidControl, revealAndFocusField } from '../../components/record/formFocusUtils';

const RichTextEditor = defineAsyncComponent(() => import('../../components/record/RichTextEditor.vue'));

const props = defineProps<{
  item?: RecordDetail | null;
  createKind?: RecordKind;
  initialValues?: Record<string, unknown>;
  baseWorkspaceRevision?: number;
  stackedUnder?: boolean;
  externalFooter?: boolean;
}>();

const emit = defineEmits<{
  saved: [item: RecordDetail, revision: number];
  created: [item: RecordDetail];
  cancel: [];
  'open-ref': [ref: string];
  'dirty-change': [dirty: boolean];
}>();

const toast = useToast();
const draftStore = useDraftStore();
const workspace = useWorkspaceStore();
const formUid = useId();
const formRootRef = ref<HTMLFormElement | null>(null);

const isCreate = computed(() => Boolean(props.createKind));
const kind = computed<RecordKind>(() => props.createKind ?? props.item?.kind ?? 'task');
const recordId = computed(() => props.item?.id ?? 0);
const draftKey = computed(() => `${kind.value}:${isCreate.value ? `new-${kind.value}` : recordId.value}`);

const baseRevision = ref<number>(props.baseWorkspaceRevision ?? getWorkspaceRevision());
const latestServerWsRev = ref<number>(0);
const latestServerItem = ref<RecordDetail | null>(null);
const conflictOpen = ref(false);
const conflictFields = ref<string[]>([]);

const FIELD_LABELS: Record<string, string> = {
  title: '标题', status: '状态', owner: '负责人', module_id: '模块', stage_id: '阶段',
  plan_start: '计划开始', due_date: '截止日期', detail: '详情', result: '结果',
  actual_date: '完成日期', need_info: '信息待补', desc: '风险描述', due: '风险日期',
  action: '应对措施', task_id: '归属工作项', note: '备注', agenda_type: '事项类型',
  conclusion: '结论', done_date: '完成日期', completion_task_id: '补录工作项',
  task_ids: '关联工作项', risk_ids: '关联风险',
};

const editableFields = computed<string[]>(() => {
  if (kind.value === 'task') {
    return ['title', 'module_id', 'stage_id', 'status', 'owner', 'plan_start', 'due_date', 'detail', 'actual_date', 'result', 'need_info'];
  }
  if (kind.value === 'risk') {
    return ['title', 'desc', 'status', 'owner', 'due', 'module_id', 'stage_id', 'task_id', 'action'];
  }
  return ['agenda_type', 'title', 'detail', 'owner', 'due_date', 'status', 'done_date', 'conclusion', 'task_ids', 'risk_ids', 'completion_task_id', 'module_id', 'stage_id'];
});

function normalizeValue(field: string, value: unknown): unknown {
  if (field === 'need_info') return value ? 1 : 0;
  if (['module_id', 'stage_id', 'task_id', 'completion_task_id'].includes(field)) {
    if (value === '' || value === null || value === undefined) return null;
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n : null;
  }
  if (field === 'task_ids' || field === 'risk_ids') {
    const arr = Array.isArray(value) ? value.map(Number).filter((n) => Number.isFinite(n)) : [];
    return Array.from(new Set(arr)).sort((a, b) => a - b);
  }
  return value === undefined || value === null ? '' : value;
}

function fieldEqual(field: string, a: unknown, b: unknown): boolean {
  return JSON.stringify(normalizeValue(field, a)) === JSON.stringify(normalizeValue(field, b));
}

function buildValuesFromSource(source: Record<string, unknown>): Record<string, unknown> {
  const defaults: Record<string, unknown> = {
    title: '',
    status: kind.value === 'task' ? 'todo' : 'open',
    owner: '',
    module_id: source.module_id ?? null,
    stage_id: source.stage_id ?? null,
    plan_start: '',
    due_date: '',
    need_info: false,
  };
  if (kind.value === 'task') Object.assign(defaults, { detail: '', actual_date: '', result: '' });
  if (kind.value === 'risk') Object.assign(defaults, { desc: '', due: '', action: '', task_id: null });
  if (kind.value === 'agenda') {
    Object.assign(defaults, {
      agenda_type: 'report', detail: '', done_date: '', conclusion: '',
      task_ids: [], risk_ids: [], completion_task_id: null,
    });
  }
  const out: Record<string, unknown> = { ...defaults };
  for (const f of editableFields.value) {
    if (source[f] !== undefined) {
      out[f] = f === 'need_info' ? Boolean(source[f]) : f === 'task_ids' || f === 'risk_ids'
        ? (Array.isArray(source[f]) ? [...(source[f] as number[])] : [])
        : source[f] ?? (f.endsWith('_id') ? null : '');
    } else if (source[f] === undefined && isCreate.value && f === 'need_info') {
      out[f] = false;
    }
  }
  return out;
}

const values = reactive<Record<string, any>>(buildValuesFromSource(props.item ? (props.item as Record<string, unknown>) : (props.initialValues ?? {})));
const baseValues = reactive<Record<string, unknown>>({ ...values });
const pendingProgress = ref<Array<{ id: string; date: string; body: string }>>([]);
const currentProgress = ref<ProgressEntry[]>(Array.isArray(props.item?.progress) ? [...props.item!.progress!] : []);

const fieldErrors = reactive<Record<string, string>>({});
function fieldErrorId(field: string): string {
  return `rf-${formUid}-${field}-error`;
}
function fieldControlId(field: string): string {
  return `rf-${formUid}-${field}`;
}
function fieldAriaInvalid(field: string): 'true' | undefined {
  return fieldErrors[field] ? 'true' : undefined;
}
function fieldDescribedBy(field: string): string | undefined {
  return fieldErrors[field] ? fieldErrorId(field) : undefined;
}
const errorBanner = ref('');
const saveState = ref<'idle' | 'saving' | 'saved' | 'error'>('idle');
const serverSaveFailed = ref(false);
const saving = computed(() => saveState.value === 'saving');
const saveNotice = ref('');
const isDirty = ref(false);
const restoredDraft = ref(false);
const pendingAcks = ref<Array<{ type: string; id: number }>>([]);
const depPending = ref<string[]>([]);
const progressDate = ref(localToday());
const progressBody = ref('');

let savedTimer: ReturnType<typeof setTimeout> | null = null;

function recomputeDirty() {
  const dirty = editableFields.value.some((f) => !fieldEqual(f, values[f], baseValues[f])) || pendingProgress.value.length > 0;
  isDirty.value = dirty;
  emit('dirty-change', dirty);
  syncDraftToStore(dirty);
}

function syncDraftToStore(dirty: boolean) {
  const idPart = isCreate.value ? `new-${kind.value}` : recordId.value;
  if (!dirty) {
    if (!isCreate.value || draftStore.getDraft(kind.value, idPart)) draftStore.clearDraft(kind.value, idPart);
    return;
  }
  const entry = draftStore.openDraft(kind.value, idPart, { ...baseValues });
  const dirtyList = editableFields.value.filter((f) => !fieldEqual(f, values[f], baseValues[f]));
  entry.baseValues = { ...baseValues };
  entry.values = { ...values };
  entry.dirtyFields = dirtyList;
  entry.baseRevision = baseRevision.value;
  (entry as unknown as { pendingProgress?: unknown[] }).pendingProgress = pendingProgress.value;
  (draftStore as unknown as { saveDraft: (k: string) => unknown }).saveDraft(entry.draftKey);
}

type FieldErrorSource = 'local' | 'server' | 'precheck';
const fieldErrorSources: Record<string, FieldErrorSource> = {};
const fieldErrorSnapshots: Record<string, string> = {};

function normalizeErrorField(field: string): string {
  if (kind.value === 'risk' && field === 'due_date') return 'due';
  if (field === 'progress') return 'progress_body';
  return field;
}

function snapshotErrorField(field: string): string {
  if (field === 'progress_date') return JSON.stringify(progressDate.value);
  if (field === 'progress_body') return JSON.stringify(progressBody.value);
  return JSON.stringify(values[field] ?? null);
}

function setFieldError(field: string, message: string, source: FieldErrorSource): void {
  const key = normalizeErrorField(field);
  fieldErrors[key] = message;
  fieldErrorSources[key] = source;
  fieldErrorSnapshots[key] = snapshotErrorField(key);
}

function clearFieldError(field: string): void {
  delete fieldErrors[field];
  delete fieldErrorSources[field];
  delete fieldErrorSnapshots[field];
}

function clearAllFieldErrors(): void {
  for (const k of Object.keys(fieldErrors)) delete fieldErrors[k];
  for (const k of Object.keys(fieldErrorSources)) delete fieldErrorSources[k];
  for (const k of Object.keys(fieldErrorSnapshots)) delete fieldErrorSnapshots[k];
}

function clearEditedFieldErrors(): void {
  for (const key of Object.keys(fieldErrors)) {
    if (snapshotErrorField(key) !== fieldErrorSnapshots[key]) clearFieldError(key);
  }
}

watch(
  values,
  () => {
    recomputeDirty();
    clearEditedFieldErrors();
  },
  { deep: true },
);
watch([progressDate, progressBody], clearEditedFieldErrors);

watch(
  () => [values.owner, values.due_date],
  ([owner, due]) => {
    if (values.need_info && String(owner ?? '').trim() && String(due ?? '').trim()) values.need_info = false;
  },
);

watch(
  () => values.module_id,
  (mid, prev) => {
    if (mid === prev || prev === undefined) return;
    const mod = workspace.modules.find((m) => Number(m.id) === Number(mid));
    if (values.stage_id && !(mod?.stages ?? []).some((s) => Number(s.id) === Number(values.stage_id))) {
      values.stage_id = null;
    }
  },
);

const stageOptions = computed(() => {
  const mod = workspace.modules.find((m) => Number(m.id) === Number(values.module_id));
  return mod?.stages ?? [];
});

const moduleOptions = computed(() => workspace.modules.filter((m) => !m.archived));

// Risk task options & agenda relation options
const riskTaskOptions = ref<RecordSummary[]>([]);
const agendaTaskOptions = ref<RecordSummary[]>([]);
const agendaRiskOptions = ref<RecordSummary[]>([]);
const completionTaskOptions = ref<RecordSummary[]>([]);

async function loadRiskTasks() {
  if (kind.value !== 'risk') return;
  try {
    const params: Record<string, string | number> = { kind: 'task', limit: 100 };
    if (values.stage_id) params.stage_id = Number(values.stage_id);
    else if (values.module_id) params.module_id = Number(values.module_id);
    const res = await fetchRecords(params);
    let list = res.data.items;
    if (values.task_id && !list.some((t) => t.id === Number(values.task_id))) {
      list = [...list, { id: Number(values.task_id), kind: 'task', title: `工作项 #${values.task_id}`, status: 'todo', revision: 1 }];
    }
    riskTaskOptions.value = list;
  } catch {
    // keep previous options
  }
}

async function loadAgendaOptions() {
  if (kind.value !== 'agenda') return;
  const base: Record<string, string | number> = { limit: 200 };
  if (values.module_id) base.module_id = Number(values.module_id);
  try {
    const [tRes, rRes, dRes] = await Promise.all([
      fetchRecords({ ...base, kind: 'task' }),
      fetchRecords({ ...base, kind: 'risk' }),
      fetchRecords({ ...base, kind: 'task', status: 'done' }),
    ]);
    agendaTaskOptions.value = tRes.data.items;
    agendaRiskOptions.value = rRes.data.items;
    const strict = dRes.data.items.filter((t) => t.owner && t.result && t.actual_date && t.actual_date === t.due_date);
    completionTaskOptions.value = strict.length ? strict : dRes.data.items;
  } catch {
    // ignore transient load errors
  }
}

let optionTimer: ReturnType<typeof setTimeout> | null = null;
watch(
  () => [values.module_id, values.stage_id, values.task_id],
  () => {
    if (optionTimer) clearTimeout(optionTimer);
    optionTimer = setTimeout(() => {
      void loadRiskTasks();
      void loadAgendaOptions();
    }, 120);
  },
);

function initDraftRestore() {
  const idPart = isCreate.value ? `new-${kind.value}` : recordId.value;
  const stored = draftStore.getDraft(kind.value, idPart);
  if (!stored || (!stored.dirtyFields.length && !(stored as unknown as { pendingProgress?: unknown[] }).pendingProgress?.length)) return;
  for (const f of stored.dirtyFields) {
    if (f in values) values[f] = stored.values[f];
  }
  const pp = (stored as unknown as { pendingProgress?: Array<{ id: string; date: string; body: string }> }).pendingProgress;
  if (Array.isArray(pp)) pendingProgress.value = pp;
  if (stored.baseRevision) baseRevision.value = stored.baseRevision;
  restoredDraft.value = true;
  recomputeDirty();
}

function discardDraft() {
  draftStore.clearDraft(kind.value, isCreate.value ? `new-${kind.value}` : recordId.value);
  const fresh = buildValuesFromSource(props.item ? (props.item as Record<string, unknown>) : (props.initialValues ?? {}));
  for (const k of Object.keys(fresh)) values[k] = fresh[k];
  for (const k of Object.keys(baseValues)) delete baseValues[k];
  Object.assign(baseValues, values);
  pendingProgress.value = [];
  editingProgressId.value = null;
  clearEditProgressErrors();
  restoredDraft.value = false;
  clearAllFieldErrors();
  errorBanner.value = '';
  recomputeDirty();
}

function setBaseFromCurrent(item: RecordDetail) {
  const snapshot = buildValuesFromSource(item as Record<string, unknown>);
  for (const k of Object.keys(values)) {
    if (k in snapshot) values[k] = snapshot[k];
  }
  for (const k of Object.keys(baseValues)) delete baseValues[k];
  Object.assign(baseValues, buildValuesFromSource(item as Record<string, unknown>));
  currentProgress.value = Array.isArray(item.progress) ? item.progress : [];
  pendingProgress.value = [];
  recomputeDirty();
}

const candidateForPrecheck = computed(() => ({
  ...(props.item ? (props.item as Record<string, unknown>) : {}),
  ...values,
}));

const precheckRef = ref<InstanceType<typeof PrecheckPanel> | null>(null);

function addProgress(): boolean {
  clearFieldError('progress_date');
  clearFieldError('progress_body');
  const body = progressBody.value.trim();
  if (!progressDate.value) setFieldError('progress_date', '进展日期不能为空', 'local');
  if (!body) setFieldError('progress_body', '进展内容不能为空', 'local');
  if (!progressDate.value || !body) {
    void focusFirstInvalid();
    return false;
  }
  pendingProgress.value = [
    ...pendingProgress.value,
    { id: `p-${createUuid().replace(/-/g, '').slice(0, 12)}`, date: progressDate.value, body },
  ];
  progressBody.value = '';
  recomputeDirty();
  return true;
}

function removePendingProgress(id: string) {
  pendingProgress.value = pendingProgress.value.filter((p) => p.id !== id);
  recomputeDirty();
}

const progressCardSaving = ref(false);
const editingProgressId = ref<string | null>(null);
const editProgressDate = ref('');
const editProgressBody = ref('');
const progressCardError = ref('');
const editProgressDateError = ref('');
const editProgressBodyError = ref('');
let editDateErrorSnapshot: string | null = null;
let editBodyErrorSnapshot: string | null = null;

function clearEditProgressErrors() {
  editProgressDateError.value = '';
  editProgressBodyError.value = '';
  progressCardError.value = '';
  editDateErrorSnapshot = null;
  editBodyErrorSnapshot = null;
}

watch(editProgressDate, () => {
  if (editProgressDateError.value && JSON.stringify(editProgressDate.value) !== editDateErrorSnapshot) {
    editProgressDateError.value = '';
    editDateErrorSnapshot = null;
  }
});
watch(editProgressBody, () => {
  if (editProgressBodyError.value && JSON.stringify(editProgressBody.value) !== editBodyErrorSnapshot) {
    editProgressBodyError.value = '';
    editBodyErrorSnapshot = null;
  }
});
const progressDeleteOpen = ref(false);
const progressDeleteTargetId = ref('');
const progressDeleteError = ref('');

function startEditProgress(entry: ProgressEntry) {
  if (progressCardSaving.value) return;
  editingProgressId.value = String(entry.id);
  editProgressDate.value = entry.date || entry.entry_date || '';
  editProgressBody.value = entry.body;
  clearEditProgressErrors();
}

function cancelEditProgress() {
  editingProgressId.value = null;
  clearEditProgressErrors();
}

async function patchProgress(
  changes: Record<string, unknown>,
  progressUpdate?: Array<Record<string, unknown>>,
): Promise<string> {
  if (progressCardSaving.value) return '进展正在保存，请稍候';
  progressCardSaving.value = true;
  try {
    const res = await updateRecord(kind.value, recordId.value, changes, {
      progress_update: progressUpdate,
      ifMatch: baseRevision.value || getWorkspaceRevision(),
    });
    const wsRev = res.revision ?? getWorkspaceRevision();
    baseRevision.value = wsRev;
    trackWorkspaceRevision(wsRev);
    currentProgress.value = Array.isArray(res.data.item.progress) ? [...res.data.item.progress] : [];
    cacheRecordDetail(res.data.item, wsRev);
    notifyRecordsChanged({ upserts: [res.data.item], workspaceRevision: wsRev, source: 'progress-card' });
    return '';
  } catch (err) {
    const apiErr = err as ApiError;
    if (apiErr?.status === 412 || apiErr?.code === 'revision_conflict') {
      try {
        const fresh = await fetchRecordDetail(kind.value, recordId.value, true);
        baseRevision.value = fresh.workspaceRevision;
        currentProgress.value = Array.isArray(fresh.item.progress) ? [...fresh.item.progress] : [];
        trackWorkspaceRevision(fresh.workspaceRevision);
        return '进展已被更新，已刷新列表，请重新操作';
      } catch {
        return '数据版本冲突，请重试';
      }
    }
    return apiErr?.message || '进展保存失败，请重试';
  } finally {
    progressCardSaving.value = false;
  }
}

async function focusEditProgressFirstInvalid() {
  await nextTick();
  const card = formRootRef.value?.querySelector<HTMLElement>('.progress-item.is-editing') ?? null;
  const target = card?.querySelector<HTMLElement>('[aria-invalid="true"]') ?? null;
  revealAndFocusField(target, formRootRef.value);
}

async function confirmEditProgress(): Promise<boolean> {
  const eid = editingProgressId.value;
  if (!eid || progressCardSaving.value) return !eid;
  clearEditProgressErrors();
  const body = editProgressBody.value.trim();
  const date = editProgressDate.value;
  if (!date) {
    editProgressDateError.value = '进展日期不能为空';
    editDateErrorSnapshot = JSON.stringify(editProgressDate.value);
  }
  if (!body) {
    editProgressBodyError.value = '进展内容不能为空';
    editBodyErrorSnapshot = JSON.stringify(editProgressBody.value);
  }
  if (!body || !date) {
    await focusEditProgressFirstInvalid();
    return false;
  }
  const err = await patchProgress({}, [{ id: eid, date, body }]);
  if (err) {
    progressCardError.value = err;
    return false;
  }
  clearEditProgressErrors();
  editingProgressId.value = null;
  return true;
}

function openDeleteProgress(entry: ProgressEntry) {
  if (progressCardSaving.value) return;
  progressDeleteTargetId.value = String(entry.id);
  progressDeleteError.value = '';
  progressDeleteOpen.value = true;
}

async function confirmDeleteProgress() {
  const targetId = progressDeleteTargetId.value;
  if (!targetId || progressCardSaving.value) return;
  const kept = currentProgress.value
    .filter((p) => String(p.id) !== targetId)
    .map((p) => ({ id: String(p.id), date: p.date || p.entry_date || '', body: p.body }));
  progressDeleteError.value = '';
  const err = await patchProgress({ progress: kept });
  if (err) {
    progressDeleteError.value = err;
    return;
  }
  if (editingProgressId.value === targetId) cancelEditProgress();
  progressDeleteOpen.value = false;
  progressDeleteTargetId.value = '';
}

function buildChangesFromDirty(): Record<string, unknown> {
  const changes: Record<string, unknown> = {};
  for (const f of editableFields.value) {
    if (!fieldEqual(f, values[f], baseValues[f])) {
      changes[f] = normalizeValue(f, values[f]);
    }
  }
  if (kind.value === 'risk' && 'due' in changes) changes.due_date = changes.due;
  return changes;
}

function applyAiPrecheckPatch(patch: Record<string, unknown>) {
  for (const [key, val] of Object.entries(patch)) {
    if (editableFields.value.includes(key)) {
      values[key] = normalizeValue(key, val);
    } else if (key === 'due_date' && kind.value === 'risk') {
      values.due = val;
    }
  }
}

function buildCreatePayload(): Record<string, unknown> {
  const data: Record<string, unknown> = {};
  for (const f of editableFields.value) {
    const v = normalizeValue(f, values[f]);
    if (v === '' || v === null || v === undefined) {
      if (['title', 'detail', 'owner', 'due_date', 'result', 'conclusion', 'desc'].includes(f)) data[f] = v;
      continue;
    }
    data[f] = v;
  }
  if (kind.value === 'risk' && data.due) data.due_date = data.due;
  return data;
}

function applyServerFieldErrors(err: ApiError) {
  clearAllFieldErrors();
  const details = (err.details ?? {}) as Record<string, unknown>;
  const fields = Array.isArray(details.fields) ? details.fields as Array<{ field?: string; message?: string }> : [];
  const parts: string[] = [];
  for (const f of fields) {
    if (!f.field) continue;
    const key = normalizeErrorField(f.field);
    if (fieldErrors[key]) continue;
    setFieldError(key, f.message || err.message, 'server');
    parts.push(f.message || err.message);
  }
  errorBanner.value = parts.length ? Array.from(new Set(parts)).join('；') : (err.message || '保存失败');
  serverSaveFailed.value = true;
  saveState.value = 'error';
}

function validateLocally(): boolean {
  clearAllFieldErrors();
  errorBanner.value = '';
  serverSaveFailed.value = false;
  if (!String(values.title ?? '').trim()) setFieldError('title', kind.value === 'risk' ? '请填写风险标题' : '请填写标题', 'local');
  if (kind.value === 'task') {
    if (!values.stage_id) setFieldError('stage_id', '请选择所属阶段', 'local');
    if (!String(values.detail ?? '').trim() && (isCreate.value || String(baseValues.detail ?? '').trim())) {
      setFieldError('detail', '请填写详情', 'local');
    }
    if (values.plan_start && values.due_date && values.plan_start > values.due_date) {
      setFieldError('plan_start', '计划开始日期不能晚于截止日期', 'local');
    }
    const needCompletion = values.status === 'done' && (baseValues.status !== 'done' || values.actual_date !== baseValues.actual_date || values.result !== baseValues.result);
    if (needCompletion && (!String(values.actual_date ?? '').trim() || !String(values.result ?? '').trim())) {
      setFieldError('actual_date', '完成时须填写完成日期和结果', 'local');
      if (!String(values.result ?? '').trim()) setFieldError('result', '完成时须填写完成结果', 'local');
    }
  }
  if (kind.value === 'risk' && !String(values.desc ?? '').trim()) {
    setFieldError('desc', '请填写风险描述', 'local');
  }
  if (Object.keys(fieldErrors).length) {
    errorBanner.value = Array.from(new Set(Object.values(fieldErrors))).join('；');
    saveState.value = 'error';
    return false;
  }
  const preResult = precheckRef.value?.result;
  if (preResult && !isCreate.value) {
    const dirtySet = new Set(editableFields.value.filter((f) => !fieldEqual(f, values[f], baseValues[f])));
    const blockers = preResult.issues.filter((i) => i.severity === 'error' && (i.field === 'title' || dirtySet.has(i.field)));
    if (blockers.length) {
      for (const b of blockers) if (!fieldErrors[b.field]) setFieldError(b.field, b.message, 'precheck');
      errorBanner.value = blockers.map((b) => b.message).join('；');
      saveState.value = 'error';
      return false;
    }
  }
  return true;
}

async function focusFirstInvalid() {
  await nextTick();
  const target = findFirstInvalidControl(formRootRef.value)
    ?? formRootRef.value?.querySelector<HTMLElement>('[data-testid="form-error-banner"]')
    ?? null;
  revealAndFocusField(target, formRootRef.value);
}

async function handleSave(): Promise<boolean> {
  if (saving.value || progressCardSaving.value) return false;
  await nextTick();
  if (!validateLocally()) {
    await focusFirstInvalid();
    return false;
  }

  if (progressBody.value.trim() && !progressDate.value) {
    setFieldError('progress_date', '进展日期不能为空', 'local');
    errorBanner.value = '进展日期不能为空';
    saveState.value = 'error';
    await nextTick();
    revealAndFocusField(formRootRef.value?.querySelector<HTMLElement>('[data-testid="progress-date"]') ?? null, formRootRef.value);
    return false;
  }
  if (editingProgressId.value) {
    const ok = await confirmEditProgress();
    if (!ok) {
      await focusEditProgressFirstInvalid();
      return false;
    }
  }
  if (progressBody.value.trim() && !addProgress()) return false;

  saveState.value = 'saving';
  serverSaveFailed.value = false;
  errorBanner.value = '';
  try {
    if (isCreate.value) {
      const payload = buildCreatePayload();
      if (pendingProgress.value.length) payload.progress = [...pendingProgress.value];
      const res = await createRecord(kind.value, payload);
      cacheRecordDetail(res.data, res.revision ?? getWorkspaceRevision());
      notifyRecordsChanged({ upserts: [res.data], workspaceRevision: res.revision ?? undefined, source: 'form-create' });
      draftStore.clearDraft(kind.value, `new-${kind.value}`);
      saveState.value = 'saved';
      emit('created', res.data);
      return true;
    }

    const changes = buildChangesFromDirty();
    if (!Object.keys(changes).length && !pendingProgress.value.length) {
      saveState.value = 'idle';
      saveNotice.value = '未做修改';
      return true;
    }
    const extras = {
      progress_add: pendingProgress.value.length ? pendingProgress.value : undefined,
      acknowledgements: pendingAcks.value.length ? pendingAcks.value : undefined,
      ifMatch: baseRevision.value || getWorkspaceRevision(),
    };
    const res = await updateRecord(kind.value, recordId.value, changes, extras);
    finishSaveSuccess(res.data.item, res.revision ?? getWorkspaceRevision());
    return true;
  } catch (err) {
    handleSaveError(err);
    if (Object.keys(fieldErrors).length) await focusFirstInvalid();
    return false;
  }
}

async function finishSaveSuccess(item: RecordDetail, wsRev: number) {
  baseRevision.value = wsRev;
  trackWorkspaceRevision(wsRev);
  cacheRecordDetail(item, wsRev);
  notifyRecordsChanged({ upserts: [item], workspaceRevision: wsRev, source: 'form-save' });
  setBaseFromCurrent(item);
  pendingAcks.value = [];
  depPending.value = [];
  clearAllFieldErrors();
  errorBanner.value = '';
  saveState.value = 'saved';
  serverSaveFailed.value = false;
  saveNotice.value = '已保存';
  if (savedTimer) clearTimeout(savedTimer);
  savedTimer = setTimeout(() => {
    if (saveState.value === 'saved') saveState.value = 'idle';
  }, 1800);
  emit('saved', item, wsRev);
}

function handleSaveError(err: unknown) {
  const apiErr = err as ApiError;
  if (apiErr?.status === 412 || apiErr?.code === 'revision_conflict') {
    void openConflict();
    return;
  }
  if (apiErr?.status === 409 && apiErr.code === 'unfinished_dependencies') {
    const d = (apiErr.details ?? {}) as Record<string, unknown>;
    const raw = d.pending ?? d.endpoints ?? [];
    depPending.value = Array.isArray(raw) ? raw.map(String) : [];
    errorBanner.value = apiErr.message || '仍有未完成依赖';
    saveState.value = 'error';
    return;
  }
  applyServerFieldErrors(apiErr ?? { message: '保存失败' } as ApiError);
}

async function openConflict() {
  try {
    const fresh = await fetchRecordDetail(kind.value, recordId.value, true);
    latestServerItem.value = fresh.item;
    latestServerWsRev.value = fresh.workspaceRevision;
    trackWorkspaceRevision(fresh.workspaceRevision);
    const fields = editableFields.value.filter((f) => !fieldEqual(f, values[f], baseValues[f]));
    conflictFields.value = fields.length ? fields : ['title'];
    conflictOpen.value = true;
    saveState.value = 'idle';
  } catch (err) {
    errorBanner.value = (err as Error)?.message || '拉取最新版本失败';
  }
}

async function onConflictMerge(choices: Record<string, 'mine' | 'server'>) {
  const server = latestServerItem.value;
  if (!server) return;
  for (const f of conflictFields.value) {
    if (choices[f] === 'server') {
      values[f] = server[f] ?? null;
    }
  }
  for (const f of editableFields.value) {
    if (!conflictFields.value.includes(f) && !fieldEqual(f, values[f], server[f])) {
      values[f] = server[f] ?? null;
    }
  }
  baseRevision.value = latestServerWsRev.value || getWorkspaceRevision();
  conflictOpen.value = false;
  await handleSave();
}

function confirmDepsAndSave() {
  pendingAcks.value = [{ type: 'dependencies', id: recordId.value }];
  void handleSave();
}

function onCancelClick() {
  if (isCreate.value) {
    emit('cancel');
    return;
  }
  emit('cancel');
}

function onTm2Save() {
  if (props.stackedUnder) return;
  if (document.querySelector('.ui-overlay [role="dialog"]')) return;
  void handleSave();
}

onMounted(() => {
  initDraftRestore();
  void loadRiskTasks();
  void loadAgendaOptions();
  window.addEventListener('tm2:save', onTm2Save);
});

onBeforeUnmount(() => {
  window.removeEventListener('tm2:save', onTm2Save);
  if (savedTimer) clearTimeout(savedTimer);
  if (optionTimer) clearTimeout(optionTimer);
});

defineExpose({
  save: handleSave,
  isDirty,
  discardDraft,
  focusFirstInvalid,
  isSaving: () => saving.value,
  getFeedback: () => ({ state: saveState.value, notice: saveNotice.value, dirty: isDirty.value }),
});
</script>

<template>
  <form ref="formRootRef" class="record-form" data-testid="record-form" novalidate @submit.prevent="handleSave()">
    <div v-if="restoredDraft" class="draft-banner" data-testid="draft-restored-banner">
      <span class="tabular">已恢复本地草稿（基于 rev {{ baseRevision }}）</span>
      <UiButton size="sm" variant="ghost" @click="discardDraft">放弃草稿</UiButton>
    </div>

    <div v-if="errorBanner" class="form-error-banner" role="alert" tabindex="-1" data-testid="form-error-banner">
      <span>{{ errorBanner }}</span>
      <button v-if="serverSaveFailed" type="button" class="form-retry-link" data-testid="form-retry-btn" :disabled="saving" @click="handleSave()">重试</button>
    </div>

    <div v-if="depPending.length" class="dep-confirm-bar" data-testid="form-dep-confirm">
      <div class="dep-confirm-list">未完成前置依赖：<span v-for="d in depPending" :key="d" class="tabular dep-chip">{{ d }}</span></div>
      <UiButton size="sm" variant="primary" data-testid="form-ack-deps" @click="confirmDepsAndSave">仍要完成</UiButton>
    </div>

    <div class="form-grid">
      <UiInput
        v-model="values.title"
        label="标题"
        :error="fieldErrors.title"
        data-testid="form-title"
        class="span-2"
        placeholder="输入标题"
      />

      <template v-if="kind === 'task' || kind === 'agenda'">
        <div v-if="kind === 'agenda'" class="field-block">
          <label class="field-label" for="agenda-type-select">事项类型</label>
          <select id="agenda-type-select" v-model="values.agenda_type" class="form-select" :class="{ 'has-error': fieldErrors.agenda_type }" :aria-invalid="fieldAriaInvalid('agenda_type')" :aria-describedby="fieldDescribedBy('agenda_type')" data-testid="form-agenda-type">
            <option v-for="(label, key) in AGENDA_TYPE_LABELS" :key="key" :value="key">{{ label }}</option>
          </select>
          <p v-if="fieldErrors.agenda_type" :id="fieldErrorId('agenda_type')" class="ui-field-error" role="alert">{{ fieldErrors.agenda_type }}</p>
        </div>
      </template>

      <div class="field-block">
        <label class="field-label" for="record-status-select">状态</label>
        <select id="record-status-select" v-model="values.status" class="form-select" :class="{ 'has-error': fieldErrors.status }" :aria-invalid="fieldAriaInvalid('status')" :aria-describedby="fieldDescribedBy('status')" data-testid="form-status">
          <option v-for="s in statusesForKind(kind)" :key="s" :value="s">{{ STATUS_LABELS[s] }}</option>
        </select>
        <p v-if="fieldErrors.status" :id="fieldErrorId('status')" class="ui-field-error" role="alert">{{ fieldErrors.status }}</p>
      </div>

      <UiInput v-model="values.owner" label="负责人" :error="fieldErrors.owner" data-testid="form-owner" placeholder="姓名" />

      <template v-if="kind === 'task' || kind === 'risk' || kind === 'agenda'">
        <div class="field-block">
          <label class="field-label" for="record-module-select">模块</label>
          <select id="record-module-select" v-model="values.module_id" class="form-select" :class="{ 'has-error': fieldErrors.module_id }" :aria-invalid="fieldAriaInvalid('module_id')" :aria-describedby="fieldDescribedBy('module_id')" data-testid="form-module">
            <option :value="null">未指定</option>
            <option v-for="m in moduleOptions" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
          <p v-if="fieldErrors.module_id" :id="fieldErrorId('module_id')" class="ui-field-error" role="alert">{{ fieldErrors.module_id }}</p>
        </div>
        <div class="field-block">
          <label class="field-label" for="record-stage-select">阶段</label>
          <select id="record-stage-select" v-model="values.stage_id" class="form-select" :class="{ 'has-error': fieldErrors.stage_id }" :aria-invalid="fieldAriaInvalid('stage_id')" :aria-describedby="fieldDescribedBy('stage_id')" data-testid="form-stage">
            <option :value="null">请选择</option>
            <option v-for="s in stageOptions" :key="s.id" :value="s.id">{{ s.name }}</option>
          </select>
          <p v-if="fieldErrors.stage_id" :id="fieldErrorId('stage_id')" class="ui-field-error" role="alert">{{ fieldErrors.stage_id }}</p>
        </div>
      </template>

      <template v-if="kind === 'task'">
        <UiInput v-model="values.plan_start" type="date" label="计划开始" :error="fieldErrors.plan_start" data-testid="form-plan-start" />
        <UiInput v-model="values.due_date" type="date" label="截止日期" :error="fieldErrors.due_date" data-testid="form-due-date" />
        <UiInput v-model="values.actual_date" type="date" label="完成日期" :error="fieldErrors.actual_date" data-testid="form-actual-date" />
        <div class="field-block span-2 rte-field" data-testid="form-result">
          <span class="field-label">结果</span>
          <RichTextEditor v-model="values.result" format="markdown" label="结果" :id="fieldControlId('result')" :error="fieldErrors.result || ''" :error-id="fieldErrorId('result')" />
          <p v-if="fieldErrors.result" :id="fieldErrorId('result')" class="ui-field-error" role="alert">{{ fieldErrors.result }}</p>
        </div>
        <div class="switch-row span-2">
          <UiSwitch v-model="values.need_info" label="信息待补" data-testid="form-need-info" />
        </div>
        <div class="span-2 rte-field field-block" data-testid="form-detail">
          <span class="field-label">详情</span>
          <RichTextEditor v-model="values.detail" format="markdown" label="详情" :id="fieldControlId('detail')" :error="fieldErrors.detail || ''" :error-id="fieldErrorId('detail')" />
          <p v-if="fieldErrors.detail" :id="fieldErrorId('detail')" class="ui-field-error" role="alert">{{ fieldErrors.detail }}</p>
        </div>
      </template>

      <template v-else-if="kind === 'risk'">
        <UiInput v-model="values.due" type="date" label="风险日期" :error="fieldErrors.due" data-testid="form-risk-due" />
        <div class="field-block">
          <label class="field-label" for="risk-task-select">归属工作项</label>
          <select id="risk-task-select" v-model="values.task_id" class="form-select" :class="{ 'has-error': fieldErrors.task_id }" :aria-invalid="fieldAriaInvalid('task_id')" :aria-describedby="fieldDescribedBy('task_id')" data-testid="form-risk-task">
            <option :value="null">无</option>
            <option v-for="t in riskTaskOptions" :key="t.id" :value="t.id">#{{ t.id }} {{ t.title }}</option>
          </select>
          <p v-if="fieldErrors.task_id" :id="fieldErrorId('task_id')" class="ui-field-error" role="alert">{{ fieldErrors.task_id }}</p>
        </div>
        <div class="field-block span-2" data-testid="form-risk-desc">
          <span class="field-label">风险描述</span>
          <RichTextEditor v-model="values.desc" format="markdown" label="风险描述" :id="fieldControlId('desc')" :error="fieldErrors.desc || ''" :error-id="fieldErrorId('desc')" />
          <p v-if="fieldErrors.desc" :id="fieldErrorId('desc')" class="ui-field-error" role="alert">{{ fieldErrors.desc }}</p>
        </div>
        <div class="field-block span-2" data-testid="form-risk-action">
          <span class="field-label">应对措施</span>
          <RichTextEditor v-model="values.action" format="markdown" label="应对措施" :id="fieldControlId('action')" :error="fieldErrors.action || ''" :error-id="fieldErrorId('action')" />
          <p v-if="fieldErrors.action" :id="fieldErrorId('action')" class="ui-field-error" role="alert">{{ fieldErrors.action }}</p>
        </div>
      </template>

      <template v-else>
        <UiInput v-model="values.due_date" type="date" label="截止日期" :error="fieldErrors.due_date" data-testid="form-agenda-due" />
        <div class="field-block span-2" data-testid="form-agenda-detail">
          <span class="field-label">详情</span>
          <RichTextEditor v-model="values.detail" format="markdown" label="事项详情" :id="fieldControlId('detail')" :error="fieldErrors.detail || ''" :error-id="fieldErrorId('detail')" />
          <p v-if="fieldErrors.detail" :id="fieldErrorId('detail')" class="ui-field-error" role="alert">{{ fieldErrors.detail }}</p>
        </div>
        <UiInput v-model="values.done_date" type="date" label="完成日期" :error="fieldErrors.done_date" data-testid="form-agenda-done-date" />
        <div class="field-block span-2" data-testid="form-agenda-conclusion">
          <span class="field-label">结论</span>
          <RichTextEditor v-model="values.conclusion" format="markdown" label="结论" :id="fieldControlId('conclusion')" :error="fieldErrors.conclusion || ''" :error-id="fieldErrorId('conclusion')" />
          <p v-if="fieldErrors.conclusion" :id="fieldErrorId('conclusion')" class="ui-field-error" role="alert">{{ fieldErrors.conclusion }}</p>
        </div>

        <div class="field-block span-2">
          <span class="field-label">关联工作项</span>
          <div class="multi-check-list" data-testid="form-task-ids">
            <label v-for="t in agendaTaskOptions" :key="t.id" class="check-item">
              <input v-model="values.task_ids" type="checkbox" :value="t.id" :aria-invalid="fieldAriaInvalid('task_ids')" :aria-describedby="fieldDescribedBy('task_ids')" />
              <span>{{ t.title }}</span>
            </label>
          </div>
          <p v-if="fieldErrors.task_ids" :id="fieldErrorId('task_ids')" class="ui-field-error" role="alert">{{ fieldErrors.task_ids }}</p>
        </div>

        <div class="field-block span-2">
          <span class="field-label">关联风险</span>
          <div class="multi-check-list" data-testid="form-risk-ids">
            <label v-for="r in agendaRiskOptions" :key="r.id" class="check-item">
              <input v-model="values.risk_ids" type="checkbox" :value="r.id" :aria-invalid="fieldAriaInvalid('risk_ids')" :aria-describedby="fieldDescribedBy('risk_ids')" />
              <span>{{ r.title }}</span>
            </label>
          </div>
          <p v-if="fieldErrors.risk_ids" :id="fieldErrorId('risk_ids')" class="ui-field-error" role="alert">{{ fieldErrors.risk_ids }}</p>
        </div>

        <div class="field-block span-2">
          <label class="field-label" for="agenda-completion-task">补录工作项</label>
          <select id="agenda-completion-task" v-model="values.completion_task_id" class="form-select" :class="{ 'has-error': fieldErrors.completion_task_id }" :aria-invalid="fieldAriaInvalid('completion_task_id')" :aria-describedby="fieldDescribedBy('completion_task_id')" data-testid="form-completion-task">
            <option :value="null">无</option>
            <option v-for="t in completionTaskOptions" :key="t.id" :value="t.id">#{{ t.id }} {{ t.title }}</option>
          </select>
          <p v-if="fieldErrors.completion_task_id" :id="fieldErrorId('completion_task_id')" class="ui-field-error" role="alert">{{ fieldErrors.completion_task_id }}</p>
        </div>
      </template>
    </div>

    <section class="progress-edit-section">
      <h3 class="section-heading">进展</h3>
      <ul class="progress-list">
        <li v-for="entry in currentProgress" :key="String(entry.id)" class="progress-item" :class="{ 'is-editing': editingProgressId === String(entry.id) }" :data-progress-id="entry.id">
          <template v-if="editingProgressId === String(entry.id)">
            <div class="progress-edit-head">
              <input v-model="editProgressDate" type="date" class="date-input tabular progress-edit-date" aria-label="进展日期" :aria-invalid="editProgressDateError ? 'true' : undefined" :aria-describedby="editProgressDateError ? fieldErrorId('progress_edit_date') : undefined" />
              <div class="progress-actions">
                <button type="button" class="progress-icon-btn" aria-label="取消编辑" data-testid="progress-edit-cancel" :disabled="progressCardSaving" @click="cancelEditProgress">取消</button>
              </div>
            </div>
            <p v-if="editProgressDateError" :id="fieldErrorId('progress_edit_date')" class="ui-field-error" role="alert" data-testid="progress-edit-date-error">{{ editProgressDateError }}</p>
            <RichTextEditor v-model="editProgressBody" format="markdown" label="进展内容" :id="fieldControlId('progress_edit')" :error="editProgressBodyError" :error-id="fieldErrorId('progress_edit_body')" />
            <p v-if="editProgressBodyError" :id="fieldErrorId('progress_edit_body')" class="ui-field-error" role="alert" data-testid="progress-edit-body-error">{{ editProgressBodyError }}</p>
            <p v-if="progressCardError" :id="fieldErrorId('progress_card')" class="ui-field-error" role="alert" data-testid="progress-edit-error">{{ progressCardError }}</p>
            <div class="progress-edit-foot">
              <UiButton size="sm" variant="primary" data-testid="progress-edit-save" :loading="progressCardSaving" :disabled="progressCardSaving" @click="confirmEditProgress">保存进展</UiButton>
            </div>
          </template>
          <template v-else>
            <span class="tabular progress-date">{{ entry.date || entry.entry_date }}</span>
            <div class="progress-body md-content" v-safe-html="entry.body"></div>
            <div class="progress-actions">
              <button type="button" class="progress-icon-btn" aria-label="编辑进展" title="编辑进展" data-testid="progress-edit" :disabled="progressCardSaving" @click="startEditProgress(entry)">
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
              </button>
              <button type="button" class="progress-icon-btn progress-delete-btn" aria-label="删除进展" title="删除进展" data-testid="progress-delete" :disabled="progressCardSaving" @click="openDeleteProgress(entry)">
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
              </button>
            </div>
          </template>
        </li>
        <li v-for="p in pendingProgress" :key="p.id" class="progress-item is-pending" :data-pending-progress="p.id">
          <span class="tabular progress-date">{{ p.date }}</span>
          <div class="progress-body md-content" v-safe-html="p.body"></div>
          <UiTag>待提交</UiTag>
          <button type="button" class="link-btn" @click="removePendingProgress(p.id)">移除</button>
        </li>
      </ul>
      <div class="progress-add-row">
        <input v-model="progressDate" type="date" class="date-input tabular" aria-label="进展日期" :aria-invalid="fieldAriaInvalid('progress_date')" :aria-describedby="fieldDescribedBy('progress_date')" data-testid="progress-date" />
        <input v-model="progressBody" type="text" class="text-input" placeholder="新增进展内容" aria-label="新增进展内容" :aria-invalid="fieldAriaInvalid('progress_body')" :aria-describedby="fieldDescribedBy('progress_body')" data-testid="progress-body" @keyup.enter.prevent="addProgress" />
        <UiButton size="sm" variant="secondary" data-testid="progress-add" @click="addProgress">添加进展</UiButton>
      </div>
      <p v-if="fieldErrors.progress_date" :id="fieldErrorId('progress_date')" class="ui-field-error" role="alert" data-testid="progress-date-error">{{ fieldErrors.progress_date }}</p>
      <p v-if="fieldErrors.progress_body" :id="fieldErrorId('progress_body')" class="ui-field-error" role="alert" data-testid="progress-body-error">{{ fieldErrors.progress_body }}</p>
    </section>

    <PrecheckPanel
      ref="precheckRef"
      :kind="kind"
      :candidate="candidateForPrecheck"
      :exclude-id="isCreate ? null : recordId"
      @open-ref="(refValue) => emit('open-ref', refValue)"
      @apply-patch="applyAiPrecheckPatch"
    />

    <div v-if="!externalFooter" class="form-footer-bar" data-testid="form-footer-bar">
      <div class="save-feedback" aria-live="polite">
        <span v-if="saveState === 'saved'" class="save-ok" data-testid="form-saved-flag">✓ {{ saveNotice }}</span>
        <span v-else-if="isDirty" class="save-dirty">未保存</span>
        <span v-else-if="saveNotice" class="save-muted">{{ saveNotice }}</span>
      </div>
      <UiButton variant="secondary" :disabled="saving" @click="onCancelClick">取消</UiButton>
      <UiButton variant="primary" type="submit" :loading="saving" data-testid="form-save-btn">保存</UiButton>
    </div>

    <UiDialog v-model:open="progressDeleteOpen" title="删除进展" variant="alert">
      <p>确认删除这条进展？删除后不可直接恢复。</p>
      <p v-if="progressDeleteError" class="ui-field-error" role="alert" data-testid="progress-delete-error">{{ progressDeleteError }}</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="progressCardSaving" @click="progressDeleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="progressCardSaving" data-testid="progress-delete-confirm" @click="confirmDeleteProgress">确认删除</UiButton>
      </template>
    </UiDialog>

    <ConflictDialog
      :open="conflictOpen"
      :fields="conflictFields"
      :my-values="values"
      :server-item="latestServerItem ?? {}"
      :labels="FIELD_LABELS"
      @update:open="(v) => { conflictOpen = v; }"
      @merge="onConflictMerge"
    />
  </form>
</template>

<style scoped>
.record-form { display: flex; flex-direction: column; gap: var(--space-5); padding-bottom: var(--space-4); }
.draft-banner {
  display: flex; align-items: center; justify-content: space-between; gap: var(--space-3);
  padding: var(--space-2) var(--space-4); border-left: 3px solid var(--warn);
  background-color: var(--warn-soft, #FDF3E3); color: var(--ink); font-size: var(--fs-sm);
  border-radius: var(--radius-sm);
}
.form-error-banner {
  padding: var(--space-3) var(--space-4); border-left: 3px solid var(--danger);
  background-color: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm);
  border-radius: var(--radius-sm); transition: background-color var(--motion-fast) var(--ease-standard);
}
.dep-confirm-bar {
  display: flex; align-items: center; justify-content: space-between; gap: var(--space-4);
  padding: var(--space-3) var(--space-4); background-color: var(--warn-soft, #FDF3E3);
  border: 1px solid var(--warn); border-radius: var(--radius-sm);
}
.dep-confirm-list { font-size: var(--fs-sm); color: var(--ink); }
.dep-chip { display: inline-block; margin-left: var(--space-2); font-weight: 600; color: var(--danger); }
.form-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4) var(--space-4); }
.span-2 { grid-column: span 2; }
.field-block { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.field-label { font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); }
.form-select, .date-input, .text-input {
  height: 34px; padding: 0 var(--space-3); border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text);
  font-size: var(--fs-md); width: 100%;
}
.form-error-banner { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.form-retry-link { border: 0; background: none; color: var(--primary); font: inherit; font-weight: 600; cursor: pointer; padding: 2px 6px; border-radius: var(--radius-sm); }
.form-retry-link:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.form-select.has-error { border-color: var(--danger); }
.record-form [aria-invalid="true"] { scroll-margin-top: 76px; scroll-margin-bottom: 96px; }
.switch-row { display: flex; align-items: center; padding-top: var(--space-1); }
.progress-edit-section { display: flex; flex-direction: column; gap: var(--space-3); }
.section-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); font-weight: 600; }
.progress-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.progress-item {
  display: flex; align-items: center; gap: var(--space-3); padding: var(--space-2) var(--space-3);
  background-color: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); font-size: var(--fs-sm);
}
.progress-item.is-pending { border-color: var(--primary); background-color: var(--accent-soft); }
.progress-item.is-editing { flex-direction: column; align-items: stretch; }
.progress-edit-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.progress-edit-date { width: 160px; }
.progress-edit-foot { display: flex; justify-content: flex-end; margin-top: var(--space-2); }
.progress-actions { display: inline-flex; align-items: center; gap: var(--space-1); flex-shrink: 0; margin-left: auto; }
.progress-icon-btn {
  display: inline-flex; align-items: center; justify-content: center; min-width: 28px; height: 28px;
  padding: 0 var(--space-1); border: 0; border-radius: var(--radius-sm); background: transparent;
  color: var(--muted); cursor: pointer; font-size: var(--fs-xs);
}
.progress-icon-btn:hover { color: var(--primary); }
.progress-icon-btn.progress-delete-btn:hover { color: var(--danger); }
.progress-icon-btn:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.progress-icon-btn:disabled { opacity: 0.5; cursor: default; }
.progress-date { color: var(--muted); font-size: var(--fs-xs); flex-shrink: 0; }
.progress-body { flex: 1; overflow-wrap: anywhere; }
.link-btn { background: none; border: 0; color: var(--primary); font-size: var(--fs-xs); }
.progress-add-row { display: flex; align-items: center; gap: var(--space-2); }
.progress-add-row .date-input { width: 142px; flex-shrink: 0; }
.progress-add-row .text-input { flex: 1; }
.multi-check-list {
  max-height: 132px; overflow-y: auto; display: flex; flex-direction: column; gap: var(--space-1);
  padding: var(--space-2) var(--space-3); background-color: var(--surface); border: 1px solid var(--line-strong); border-radius: var(--radius-sm);
}
.check-item { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--text); cursor: pointer; padding: var(--space-1) 0; }
.form-footer-bar {
  position: sticky; bottom: calc(-1 * var(--space-5)); z-index: 5;
  display: flex; align-items: center; justify-content: flex-end; gap: var(--space-3);
  margin: 0 calc(-1 * var(--space-6)) calc(-1 * var(--space-5));
  padding: var(--space-3) var(--space-6);
  background-color: var(--surface); border-top: 1px solid var(--line);
}
.save-feedback { margin-right: auto; font-size: var(--fs-xs); }
.save-ok { color: var(--ok); font-weight: 600; font-size: var(--fs-sm); }
.save-dirty { color: var(--warn); }
.save-muted { color: var(--muted); }
@media (max-width: 640px) {
  .form-grid { grid-template-columns: 1fr; }
  .span-2 { grid-column: span 1; }
}
</style>
