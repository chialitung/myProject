<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue';
import { createUuid } from '../../api/client';
import { freshWorkspaceRevision } from '../../api/ai';
import { fetchRecordDetail, trackWorkspaceRevision, updateRecord as patchRecord } from '../../api/modules';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { recordKey } from '../../models/home/board';
import type { HomeRisk, HomeTask, RelationEdge } from '../../models/home/types';
import V1MdField from './V1MdField.vue';
import { findFirstInvalidControl, revealAndFocusField } from '../../components/record/formFocusUtils';
import FieldAiReviewDialog from '../ai/FieldAiReviewDialog.vue';
import MaterialSourcePanel from '../ai/MaterialSourcePanel.vue';
import { useFieldAiReview } from '../ai/useFieldAiReview';
import { groupFilteredPickerCandidates, type PickerCandidate, type PickerKind } from './relationPicker';
import {
  AGENDA_STATUS, AGENDA_TYPE, RISK_STATUS, TASK_TEXT, fmtFull, mdBlock, mdText, riskTitle, stageName, taskAlertLabels, taskScheduleText,
} from './v1Utils';
import {
  commitRelationBatch, createRecord, extractFieldErrors, updateRecord,
} from './boardApi';

type RecordKind = 'task' | 'risk' | 'agenda';

interface EditorForm {
  moduleId: number | null;
  stageId: number | null;
  taskId: number | null;
  title: string;
  status: string;
  owner: string;
  detail: string;
  planStart: string;
  dueDate: string;
  actualDate: string;
  result: string;
  needInfo: number;
  desc: string;
  action: string;
  due: string;
  note: string;
  resolvedAt: string;
  type: string;
  doneDate: string;
  conclusion: string;
  taskIds: number[];
  riskIds: number[];
}

const props = withDefaults(defineProps<{
  kind: RecordKind;
  recordId?: number | null;
  preset?: Record<string, unknown>;
  active?: boolean;
  externalChrome?: boolean;
  initialMode?: 'read' | 'edit';
}>(), {
  recordId: null,
  preset: () => ({}),
  active: true,
  externalChrome: false,
  initialMode: undefined,
});

const emit = defineEmits<{
  'request-close': [];
  saved: [payload: { kind: RecordKind; id: number; isNew: boolean }];
  'open-record': [kind: RecordKind, id: number, preset?: Record<string, unknown>];
  'delete-record': [kind: RecordKind, id: number, title: string];
  toast: [msg: string, isErr?: boolean];
  'need-conflict': [handlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> }];
}>();

const store = useHomeBoardStore();
const editorUid = Math.random().toString(36).slice(2, 8);
const fid = (name: string) => (props.active ? name : `ed-${editorUid}-${name}`);
const dtid = (name: string) => (props.active ? name : undefined);
const id = props.recordId || null;
const sourceBlockOpen = ref(false);
const task = props.kind === 'task';
const risk = props.kind === 'risk';
const agenda = props.kind === 'agenda';
const label = task ? '工作项' : risk ? '风险项' : '事项';
const prefix = task ? 'tk' : risk ? 'rk' : 'ag';

const record = computed(() => {
  if (!id) return undefined;
  return task ? store.indexes.taskById.get(id) : risk ? store.indexes.riskById.get(id) : store.indexes.agendaById.get(id);
});

const preset = props.preset || {};
function numOrNull(v: unknown): number | null {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
}
const presetStageId = numOrNull(preset.stageId) || numOrNull(record.value?.stageId);
const presetStage = presetStageId ? store.indexes.stageById.get(presetStageId) : undefined;

const form = reactive<EditorForm>({
  moduleId: presetStage?.moduleId || numOrNull(preset.moduleId) || numOrNull(record.value?.moduleId),
  stageId: presetStageId || null,
  taskId: numOrNull(preset.taskId) || numOrNull((record.value as HomeRisk | undefined)?.taskId),
  title: String(record.value?.title ?? preset.title ?? ''),
  status: String(record.value?.status ?? preset.status ?? (task ? 'todo' : 'open')),
  owner: String(record.value?.owner ?? preset.owner ?? ''),
  detail: String((record.value && (task || agenda) ? (record.value as { detail?: string }).detail : '') || preset.detail || ''),
  planStart: String(task ? (record.value as HomeTask | undefined)?.planStart || '' : preset.planStart || ''),
  dueDate: String(task || agenda ? (record.value as HomeTask | undefined)?.dueDate || '' : ''),
  actualDate: String(task ? (record.value as HomeTask | undefined)?.actualDate || '' : ''),
  result: String(task ? (record.value as HomeTask | undefined)?.result || '' : ''),
  needInfo: Number((record.value as HomeTask | undefined)?.needInfo || 0),
  desc: String(risk ? (record.value as HomeRisk | undefined)?.desc || preset.desc || '' : ''),
  action: String(risk ? (record.value as HomeRisk | undefined)?.action || '' : ''),
  due: String(risk ? (record.value as HomeRisk | undefined)?.due || '' : ''),
  note: String(risk ? (record.value as HomeRisk | undefined)?.note || '' : ''),
  resolvedAt: String(risk ? (record.value as HomeRisk | undefined)?.resolvedAt || '' : ''),
  type: String(agenda ? (record.value as { type?: string } | undefined)?.type || preset.type || 'report' : 'report'),
  doneDate: String(agenda ? (record.value as { doneDate?: string } | undefined)?.doneDate || '' : ''),
  conclusion: String(agenda ? (record.value as { conclusion?: string } | undefined)?.conclusion || '' : ''),
  taskIds: [...((agenda ? (record.value as { taskIds?: number[] } | undefined)?.taskIds : undefined) || [])],
  riskIds: [...((agenda ? (record.value as { riskIds?: number[] } | undefined)?.riskIds : undefined) || [])],
});
if (agenda && !form.moduleId && form.stageId) {
  form.moduleId = store.indexes.stageById.get(form.stageId)?.moduleId || null;
}

function snapshotForm() {
  return {
    moduleId: form.moduleId || null, stageId: form.stageId || null, taskId: form.taskId || null,
    title: form.title, status: form.status, owner: form.owner, detail: form.detail,
    planStart: form.planStart || null, dueDate: form.dueDate || null, actualDate: form.actualDate || null,
    result: form.result, desc: form.desc, action: form.action, due: form.due || null, note: form.note,
    type: form.type, doneDate: form.doneDate || null, conclusion: form.conclusion,
  };
}

const baselineRef = ref(JSON.stringify(snapshotForm()));
const fieldErrors = reactive<Record<string, string>>({});
const bannerError = ref('');
const saving = ref(false);
const rootRef = ref<HTMLElement | null>(null);

const serverProgress = ref<Array<{ id?: number | string; date: string; body: string }>>(
  record.value ? (((record.value as HomeTask).progress || []).map((p) => ({ id: p.id, date: p.date || p.entry_date || '', body: p.body }))) : [],
);
const pendingProgress = ref<Array<{ tmp: number; date: string; body: string }>>([]);
let tmpSeq = 0;
const progressOpen = ref(false);
const progressDate = ref(store.today);
const progressBody = ref('');
const startNow = ref(false);

const { reviewOpen, reviewProps, openReview, applyReview, canRestore, restore, clearSnapshots } =
  useFieldAiReview((msg, isErr) => emit('toast', msg, isErr));

function nonBlankFields(source: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(source)) {
    if (v && v.trim()) out[k] = v;
  }
  return out;
}

function handleAiClick(f: string) {
  const progressText = [...serverProgress.value, ...pendingProgress.value].map((p) => p.body).join('\n');
  const configs: Record<string, { label: string; text: string; get: () => string; set: (v: string) => void; context?: Record<string, string> }> = {
    title: {
      label: label + '标题',
      text: form.title,
      get: () => form.title,
      set: (v) => { form.title = v; },
      context: nonBlankFields(task
        ? { detail: form.detail, progress: progressText, result: form.result }
        : risk
          ? { desc: form.desc, action: form.action, note: form.note }
          : { detail: form.detail, conclusion: form.conclusion }),
    },
    detail: { label: task ? '工作项描述' : '事项描述', text: form.detail, get: () => form.detail, set: (v) => { form.detail = v; } },
    result: { label: '完成结果', text: form.result, get: () => form.result, set: (v) => { form.result = v; } },
    desc: { label: '风险描述', text: form.desc, get: () => form.desc, set: (v) => { form.desc = v; } },
    action: { label: '避险举措', text: form.action, get: () => form.action, set: (v) => { form.action = v; } },
    note: { label: '解决说明 / 忽略原因', text: form.note, get: () => form.note, set: (v) => { form.note = v; } },
    conclusion: { label: '处理结论', text: form.conclusion, get: () => form.conclusion, set: (v) => { form.conclusion = v; } },
    progress: { label: '进展内容', text: progressBody.value, get: () => progressBody.value, set: (v) => { progressBody.value = v; } },
  };
  const cfg = configs[f];
  if (!cfg) return;
  const ctx = cfg.context || {};
  if (f !== 'title' && !cfg.text.trim()) {
    emit('toast', '请先填写' + cfg.label, true);
    return;
  }
  if (f === 'title' && !cfg.text.trim() && !Object.keys(ctx).length) {
    emit('toast', '请先填写标题、描述或相关内容', true);
    return;
  }
  openReview({
    key: f,
    kind: props.kind,
    field: f,
    label: cfg.label,
    text: cfg.text,
    context: Object.keys(ctx).length ? ctx : undefined,
    get: cfg.get,
    set: cfg.set,
  });
}

const dirty = computed(() =>
  JSON.stringify(snapshotForm()) !== baselineRef.value ||
  pendingProgress.value.length > 0 ||
  (progressOpen.value && progressBody.value.trim().length > 0) ||
  stagedLinks.value.length > 0 ||
  removedEdges.value.length > 0,
);

const dirtyText = computed(() => (dirty.value ? '未保存 · 字段修改' : ''));
const isEditing = ref(props.initialMode ? props.initialMode === 'edit' : (!id || props.externalChrome));
const editBtnRef = ref<HTMLButtonElement | null>(null);

const moduleText = computed(() => (form.moduleId ? store.indexes.moduleById.get(form.moduleId)?.name || '' : ''));
const stageText = computed(() => {
  const s = form.stageId ? store.indexes.stageById.get(form.stageId) : undefined;
  return s ? mdText(s.name || s.stageKey) : '';
});
const statusText = computed(() => (task
  ? TASK_TEXT[form.status] || form.status
  : risk ? RISK_STATUS[form.status] || form.status : AGENDA_STATUS[form.status] || form.status));
const agendaTypeText = computed(() => AGENDA_TYPE[form.type] || form.type);
const ownerTaskTitleText = computed(() => (form.taskId ? store.indexes.taskById.get(form.taskId)?.title || '' : ''));

function editControlSelector(target?: string): string {
  if (!target || target === 'title') return `#${CSS.escape(fid(prefix + '-title'))}`;
  const idMap: Record<string, string> = {
    module: fid(prefix + '-module'),
    stage: fid(prefix + '-stage'),
    owner: fid(prefix + '-owner'),
    due: fid(prefix + '-due'),
    detail: fid(prefix + '-detail'),
    desc: fid('rk-desc'),
    action: fid('rk-action'),
    note: fid('rk-note'),
    result: fid('tk-result'),
    conclusion: fid('ag-conclusion'),
    'plan-start': fid('tk-plan-start'),
    actual: fid('tk-actual'),
    'done-date': fid('ag-date'),
    resolved: fid('rk-resolved'),
    task: fid('rk-task'),
  };
  if (target === 'status') return `.seg[data-seg="${prefix}-status"] .seg-btn.on`;
  if (target === 'type') return '.seg[data-seg="ag-type"] .seg-btn.on';
  const targetId = idMap[target];
  return targetId ? `#${CSS.escape(targetId)}` : `#${CSS.escape(fid(prefix + '-title'))}`;
}

let focusToken = 0;

function focusNow(el: HTMLElement, root: HTMLElement) {
  const det = el.closest('details');
  if (det && !det.open) det.open = true;
  revealAndFocusField(el, root);
}

async function enterEdit(target?: string) {
  const token = ++focusToken;
  if (!isEditing.value) isEditing.value = true;
  await nextTick();
  const deadline = Date.now() + 2000;
  const poll = () => {
    if (token !== focusToken || !isEditing.value) return;
    const root = rootRef.value;
    if (!root) return;
    const el = root.querySelector<HTMLElement>(editControlSelector(target));
    if (el) {
      focusNow(el, root);
      return;
    }
    if (Date.now() >= deadline) {
      const fallback = root.querySelector<HTMLElement>(`#${CSS.escape(fid(prefix + '-title'))}`);
      if (fallback) focusNow(fallback, root);
      return;
    }
    setTimeout(poll, 25);
  };
  poll();
}

function onReadFieldClick(target: string, event: MouseEvent) {
  const el = event.target as HTMLElement | null;
  if (el?.closest('a, button')) return;
  void enterEdit(target);
}

function cancelEdit() {
  if (!isEditing.value) return;
  focusToken += 1;
  resetFormFromRecord();
  progressOpen.value = false;
  progressBody.value = '';
  bannerError.value = '';
  isEditing.value = false;
  void nextTick(() => editBtnRef.value?.focus({ preventScroll: true }));
}

function toggleProgressForm() {
  if (!isEditing.value) isEditing.value = true;
  progressOpen.value = !progressOpen.value;
}

function toggleRelPickerWithEdit() {
  if (!isEditing.value) isEditing.value = true;
  toggleRelPicker();
}

const moduleOptions = computed(() => store.indexes.modulesWithStages.filter((m) => !m.archived || m.id === form.moduleId));
const stageOptions = computed(() => {
  const mid = form.moduleId;
  return mid ? (store.indexes.stagesByModule.get(mid) || []) : [];
});
const requiredStage = computed(() => task && (!id || Boolean((record.value as HomeTask | undefined)?.stageId) || Boolean(form.moduleId)));
const requiredTaskInfo = computed(() => task && !Boolean(form.needInfo || (record.value as HomeTask | undefined)?.sourceProgress || preset.quickCreate));
const titleText = computed(() => {
  const t = risk ? riskTitle({ title: form.title, desc: form.desc } as HomeRisk) : (form.title || '').trim();
  return t || '新' + label;
});

const formTaskLike = computed<HomeTask>(() => ({
  id: id || 0, title: form.title, status: form.status, owner: form.owner,
  planStart: form.planStart || null, dueDate: form.dueDate || null, actualDate: form.actualDate || null,
  result: form.result, detail: form.detail, needInfo: form.needInfo,
}));
const alertLabels = computed(() => task ? taskAlertLabels(formTaskLike.value, store.today) : []);
const scheduleText = computed(() => task ? taskScheduleText(formTaskLike.value, store.today) : '');

const moduleSel = computed({
  get: () => (form.moduleId == null ? '' : String(form.moduleId)),
  set: (v: string) => { form.moduleId = v ? Number(v) : null; },
});
const stageSel = computed({
  get: () => (form.stageId == null ? '' : String(form.stageId)),
  set: (v: string) => {
    form.stageId = v ? Number(v) : null;
    if (risk && form.taskId) {
      const t = store.indexes.taskById.get(form.taskId);
      if (t && t.stageId !== form.stageId) form.taskId = null;
    }
  },
});
const taskSel = computed({
  get: () => (form.taskId == null ? '' : String(form.taskId)),
  set: (v: string) => {
    form.taskId = v ? Number(v) : null;
    if (form.taskId) {
      const t = store.indexes.taskById.get(form.taskId);
      if (t) { form.stageId = t.stageId ?? form.stageId; form.moduleId = t.moduleId ?? form.moduleId; }
    }
  },
});

const allTasksForSelect = computed(() =>
  [...(store.board?.tasks || [])]
    .filter((t) => store.indexes.visibleOnHome(t) || t.id === form.taskId)
    .sort((a, b) => String(a.title).localeCompare(String(b.title))),
);

function onModuleChange() {
  if (!form.moduleId) { form.stageId = null; return; }
  const stages = store.indexes.stagesByModule.get(form.moduleId) || [];
  if (form.stageId && !stages.some((s) => s.id === form.stageId)) form.stageId = null;
}

function setStatus(v: string) {
  form.status = v;
  if (task && v === 'done' && !form.actualDate) form.actualDate = store.today;
  if (risk && v !== 'open' && v !== 'doing' && !form.resolvedAt) form.resolvedAt = store.today;
}

function err(key: string) {
  return fieldErrors[key] || '';
}

function inspectFields(): Array<[string, string]> {
  const out: Array<[string, string]> = [];
  const f = form;
  const v = record.value;
  if (!f.title.trim()) out.push(['title', '请填写' + label + '标题']);
  if (task) {
    if ((!id || (v as HomeTask | undefined)?.stageId || f.moduleId) && !store.indexes.stageById.get(Number(f.stageId))) {
      out.push([f.moduleId ? 'stage' : 'module', '请选择工作项所属模块和阶段']);
    }
    if (!f.detail.trim() && (!id || (v as HomeTask | undefined)?.detail)) out.push(['detail', '请填写工作项描述']);
    if (requiredTaskInfo.value && !f.dueDate) out.push(['due', '请填写计划完成日期']);
    if (requiredTaskInfo.value && !f.owner.trim()) out.push(['owner', '请填写经办 / 联系人']);
    if (f.planStart && f.dueDate && f.planStart > f.dueDate) out.push(['plan-start', '计划开始日期不能晚于计划完成日期']);
    if (f.status === 'done') {
      if (!f.actualDate) out.push(['actual', '请填写实际完成日期']);
      if (!f.result.trim()) out.push(['result', '请填写完成结果']);
    }
  } else if (risk) {
    if (!f.desc.trim()) out.push(['desc', '请填写风险描述']);
  } else if (agenda) {
    if (f.status === 'done') {
      if (!f.doneDate) out.push(['date', '请填写完成日期']);
      if (!f.conclusion.trim()) out.push(['conclusion', '请填写处理结论']);
    }
  }
  return out;
}

async function focusFirstError() {
  await nextTick();
  revealAndFocusField(findFirstInvalidControl(rootRef.value), rootRef.value);
}

type V1ErrorSource = 'local' | 'server';
const fieldErrorSources: Record<string, V1ErrorSource> = {};
const fieldErrorSnapshots: Record<string, string> = {};

function readErrorFieldValue(key: string): unknown {
  switch (key) {
    case 'module': return form.moduleId;
    case 'stage': return form.stageId;
    case 'plan-start': return form.planStart;
    case 'due': return [form.due, form.dueDate];
    case 'actual': return form.actualDate;
    case 'date': return form.doneDate;
    case 'task': return form.taskId;
    case 'type': return form.type;
    case 'progress-date': return progressDate.value;
    case 'progress-body': return progressBody.value;
    default: return (form as unknown as Record<string, unknown>)[key];
  }
}

function setFieldError(key: string, msg: string, source: V1ErrorSource): void {
  fieldErrors[key] = msg;
  fieldErrorSources[key] = source;
  fieldErrorSnapshots[key] = JSON.stringify(readErrorFieldValue(key) ?? null);
}

function clearFieldError(key: string): void {
  delete fieldErrors[key];
  delete fieldErrorSources[key];
  delete fieldErrorSnapshots[key];
}

function clearAllFieldErrors(): void {
  for (const key of Object.keys(fieldErrors)) clearFieldError(key);
}

watch(
  () => [snapshotForm(), progressDate.value, progressBody.value],
  () => {
    for (const key of Object.keys(fieldErrors)) {
      if (JSON.stringify(readErrorFieldValue(key) ?? null) !== fieldErrorSnapshots[key]) clearFieldError(key);
    }
  },
);

const totalProgress = computed(() => serverProgress.value.length + pendingProgress.value.length);

function stageProgressNow(keepOpen = false) {
  clearFieldError('progress-date');
  clearFieldError('progress-body');
  if (!progressDate.value) {
    progressOpen.value = true;
    setFieldError('progress-date', '请选择进展日期', 'local');
    emit('toast', '请选择进展日期', true);
    void focusFirstError();
    return false;
  }
  if (!progressBody.value.trim()) {
    progressOpen.value = true;
    setFieldError('progress-body', '请填写进展内容', 'local');
    emit('toast', '请填写进展内容', true);
    void focusFirstError();
    return false;
  }
  pendingProgress.value.push({ tmp: ++tmpSeq, date: progressDate.value, body: progressBody.value.trim() });
  if (startNow.value && form.status === 'todo') form.status = 'doing';
  progressBody.value = '';
  progressDate.value = store.today;
  progressOpen.value = keepOpen;
  return true;
}

async function refreshProgress() {
  if (!id) return;
  try {
    const res = await fetchRecordDetail(props.kind, id, true);
    serverProgress.value = (res.item.progress || []).map((p) => ({ id: String(p.id), date: p.date || p.entry_date || '', body: p.body }));
  } catch {
    // store task progress still refreshed via home-board
  }
}

onMounted(() => {
  void refreshProgress();
});

const progressCardSaving = ref(false);
const editingProgressId = ref<string | null>(null);
const editProgressDate = ref('');
const editProgressBody = ref('');
const progressCardError = ref('');
const progressDelDlgRef = ref<HTMLDialogElement | null>(null);
const progressDeleteTargetId = ref<string | null>(null);
const progressDeleteError = ref('');

function startEditProgress(p: { id?: number | string; date: string; body: string }) {
  if (progressCardSaving.value || p.id == null) return;
  editingProgressId.value = String(p.id);
  editProgressDate.value = p.date;
  editProgressBody.value = p.body;
  progressCardError.value = '';
}

function cancelEditProgress() {
  editingProgressId.value = null;
  progressCardError.value = '';
}

async function patchServerProgress(
  changes: Record<string, unknown>,
  progressUpdate?: Array<Record<string, unknown>>,
): Promise<string> {
  if (!id || progressCardSaving.value) return '进展正在保存，请稍候';
  progressCardSaving.value = true;
  try {
    const rev = await freshWorkspaceRevision();
    const res = await patchRecord(props.kind, id, changes, { progress_update: progressUpdate, ifMatch: rev });
    serverProgress.value = (res.data.item.progress || []).map((p) => ({ id: String(p.id), date: p.date || p.entry_date || '', body: p.body }));
    const wsRev = res.revision ?? rev;
    store.revision = Math.max(store.revision, wsRev);
    trackWorkspaceRevision(wsRev);
    return '';
  } catch (err) {
    const e = err as { status?: number; message?: string };
    if (e?.status === 412) {
      await refreshProgress();
      return '进展已被更新，已刷新列表，请重新操作';
    }
    return e?.message || '进展保存失败，请重试';
  } finally {
    progressCardSaving.value = false;
  }
}

async function confirmEditProgress(): Promise<boolean> {
  const eid = editingProgressId.value;
  if (!eid || progressCardSaving.value) return !eid;
  const body = editProgressBody.value.trim();
  const date = editProgressDate.value;
  if (!body || !date) {
    progressCardError.value = !body ? '进展内容不能为空' : '请选择进展日期';
    return false;
  }
  progressCardError.value = '';
  const err = await patchServerProgress({}, [{ id: eid, date, body }]);
  if (err) {
    progressCardError.value = err;
    return false;
  }
  editingProgressId.value = null;
  return true;
}

function openDeleteProgress(p: { id?: number | string }) {
  if (p.id == null || progressCardSaving.value) return;
  progressDeleteTargetId.value = String(p.id);
  progressDeleteError.value = '';
  progressDelDlgRef.value?.showModal();
}

async function confirmDeleteProgress() {
  const targetId = progressDeleteTargetId.value;
  if (!targetId || progressCardSaving.value) return;
  const kept = serverProgress.value
    .filter((p) => String(p.id) !== targetId)
    .map((p) => ({ id: String(p.id), date: p.date, body: p.body }));
  progressDeleteError.value = '';
  const err = await patchServerProgress({ progress: kept });
  if (err) {
    progressDeleteError.value = err;
    return;
  }
  if (editingProgressId.value === targetId) cancelEditProgress();
  progressDelDlgRef.value?.close();
  progressDeleteTargetId.value = null;
}

function buildChanges(): Record<string, unknown> {
  const st = form.stageId ? store.indexes.stageById.get(Number(form.stageId)) : undefined;
  const mid = st ? st.moduleId : (form.moduleId ? Number(form.moduleId) : null);
  const sid = form.stageId ? Number(form.stageId) : null;
  if (task) {
    const later = Boolean(form.needInfo || (record.value as HomeTask | undefined)?.sourceProgress || preset.quickCreate);
    const changes: Record<string, unknown> = {
      title: form.title.trim(), status: form.status, owner: form.owner.trim(), detail: form.detail, result: form.result,
      module_id: mid, stage_id: sid,
      plan_start: form.planStart || null, due_date: form.dueDate || null,
      actual_date: form.status === 'done' ? (form.actualDate || store.today) : null,
      need_info: later && (!form.dueDate || !form.owner.trim()) ? 1 : 0,
    };
    if (!id) {
      const siblings = sid ? (store.indexes.tasksByStage.get(sid) || []) : [];
      changes.order_no = siblings.reduce((mx, t) => Math.max(mx, Number(t.orderNo) || 0), -1) + 1;
      if (preset.sourceProgress) changes.source_progress = preset.sourceProgress;
      else if (preset.source_progress) changes.source_progress = preset.source_progress;
    }
    return changes;
  }
  if (risk) {
    return {
      title: form.title.trim(), status: form.status, owner: form.owner.trim(),
      desc: form.desc, action: form.action, note: form.note,
      module_id: mid, stage_id: sid,
      due: form.due || null, due_date: form.due || null,
      resolved_at: form.status === 'open' || form.status === 'doing' ? null : (form.resolvedAt || store.today),
      task_id: form.taskId || null,
    };
  }
  return {
    title: form.title.trim(), status: form.status, owner: form.owner.trim(), type: form.type,
    module_id: mid, stage_id: sid, detail: form.detail, due_date: form.dueDate || null,
    done_date: form.status === 'done' ? (form.doneDate || store.today) : null,
    conclusion: form.status === 'done' ? form.conclusion : '',
    completion_task_pending: form.status === 'done' && !record.value?.status ? 1 : 0,
    task_ids: [...form.taskIds], risk_ids: [...form.riskIds],
  };
}

const depDlgRef = ref<HTMLDialogElement | null>(null);
const depLabels = ref<string[]>([]);
let depRetry: (() => Promise<boolean>) | null = null;

function openDepConfirm(labels: string[], retry: () => Promise<boolean>) {
  depLabels.value = labels.length ? labels : ['存在未完成的前置依赖'];
  depRetry = retry;
  depDlgRef.value?.showModal();
}

let createdRecordId = 0;

async function doSave(acks?: Array<{ type: string; id: number }>): Promise<boolean> {
  const progressAdd = pendingProgress.value.map((p) => ({ id: createUuid(), date: p.date, body: p.body }));
  if (progressBody.value.trim()) {
    progressAdd.push({ id: createUuid(), date: progressDate.value, body: progressBody.value.trim() });
  }
  const changes = buildChanges();
  let targetId = id || createdRecordId;
  if (!id && !createdRecordId) {
    const res = await createRecord(props.kind, changes, progressAdd);
    targetId = Number(res.data.id);
    createdRecordId = targetId;
  } else {
    await updateRecord(props.kind, targetId, changes, progressAdd, store.revision, acks);
  }
  pendingProgress.value = [];
  progressBody.value = '';
  progressOpen.value = false;
  await store.load();
  await refreshProgress();

  const unlinkOps: Array<Record<string, unknown>> = [];
  const seenUnlink = new Set<string>();
  for (const e of removedEdges.value) {
    if (e.origin === 'legacy') continue;
    const key = edgeId(e);
    if (seenUnlink.has(key) || !relRows.value.some((cur) => edgeId(cur) === key)) continue;
    seenUnlink.add(key);
    const op: Record<string, unknown> = { op: 'unlink', type: e.type, from: e.from, to: e.to };
    if (e.progressId != null) op.progress_id = e.progressId;
    unlinkOps.push(op);
  }
  const usedTempIds = new Set(stagedLinks.value.map((s) => s.pendingTempId).filter(Boolean));
  const createOps = pendingNew.value
    .filter((p) => usedTempIds.has(p.tempId))
    .map((p) => ({ op: 'create', type: p.kind, data: p.data, temp_id: p.tempId }));
  const fromKey = recordKey(props.kind, targetId);
  const linkOps = stagedLinks.value.map((s) => ({
    op: 'link',
    type: s.type,
    from: fromKey,
    to: s.pendingTempId && s.pendingKind ? `${s.pendingKind}:${s.pendingTempId}` : s.targetKey,
  }));
  const ops = [...unlinkOps, ...createOps, ...linkOps];
  if (ops.length) {
    try {
      const rev = await freshWorkspaceRevision();
      await commitRelationBatch(ops, rev);
    } catch (err) {
      const msg = (err as Error)?.message || '关联提交失败';
      throw new Error(!id ? `记录已保存，关联保存失败，请再次点击保存重试：${msg}` : `关联保存失败：${msg}`);
    }
    stagedLinks.value = [];
    removedEdges.value = [];
    pendingNew.value = [];
    await store.load();
  }

  baselineRef.value = JSON.stringify(snapshotForm());
  emit('saved', { kind: props.kind, id: targetId, isNew: !id });
  emit('toast', (id ? '已保存' : '已创建') + label);
  return true;
}

async function save(): Promise<boolean> {
  if (saving.value) return false;
  clearAllFieldErrors();
  bannerError.value = '';
  const errs = inspectFields();
  for (const [k, msg] of errs) setFieldError(k, msg, 'local');
  if (errs.length) {
    focusFirstError();
    return false;
  }
  if (progressBody.value.trim() && !progressDate.value) {
    progressOpen.value = true;
    setFieldError('progress-date', '请选择进展日期', 'local');
    emit('toast', '请选择进展日期', true);
    void focusFirstError();
    return false;
  }
  if (editingProgressId.value) {
    const ok = await confirmEditProgress();
    if (!ok) return false;
  }
  saving.value = true;
  try {
    return await doSave();
  } catch (err) {
    const e = err as { status?: number; code?: string; details?: Record<string, unknown>; message?: string };
    if (e?.status === 412 || e?.code === 'revision_conflict') {
      emit('need-conflict', {
        reloadMine: async () => {
          await store.load();
          return save();
        },
        latestMine: async () => {
          await store.load();
          resetFormFromRecord();
        },
      });
    } else if (e?.status === 409 && e?.code === 'unfinished_dependencies') {
      const d = e.details || {};
      const raw = Array.isArray(d.pending) ? d.pending : (Array.isArray(d.endpoints) ? d.endpoints : []);
      const labels = raw.map((item) => typeof item === 'string' ? item : (String((item as { label?: string })?.label || `${(item as { kind?: string })?.kind || 'task'}:${(item as { id?: number })?.id || ''}`)));
      openDepConfirm(labels, () => saveWithDepAck());
    } else {
      const serverErrs = extractFieldErrors(err, props.kind);
      if (serverErrs.due_date) {
        serverErrs.due = serverErrs.due_date;
        delete serverErrs.due_date;
      }
      if (serverErrs.progress_date) {
        serverErrs['progress-date'] = serverErrs.progress_date;
        delete serverErrs.progress_date;
      }
      if (serverErrs.progress_body) {
        serverErrs['progress-body'] = serverErrs.progress_body;
        delete serverErrs.progress_body;
      }
      for (const [k, msg] of Object.entries(serverErrs)) setFieldError(k, msg, 'server');
      if (fieldErrors['progress-body'] || fieldErrors['progress-date']) progressOpen.value = true;
      bannerError.value = e?.message || '保存失败';
      void focusFirstError();
    }
    return false;
  } finally {
    saving.value = false;
  }
}

async function saveWithDepAck(): Promise<boolean> {
  if (saving.value) return false;
  saving.value = true;
  try {
    const acks = id ? [{ type: 'dependencies', id }] : [];
    return await doSave(acks);
  } catch (err) {
    bannerError.value = (err as Error)?.message || '保存失败';
    return false;
  } finally {
    saving.value = false;
  }
}

function resetFormFromRecord() {
  clearSnapshots();
  stagedLinks.value = [];
  removedEdges.value = [];
  pendingNew.value = [];
  selectedPk.value = [];
  relOpen.value = false;
  const r = record.value;
  if (!r) return;
  form.title = String(r.title || '');
  form.status = String(r.status || form.status);
  form.owner = String(r.owner || '');
  form.moduleId = (r.moduleId ?? null) as number | null;
  form.stageId = (r.stageId ?? null) as number | null;
  if (task) {
    const t = r as HomeTask;
    form.detail = t.detail || ''; form.planStart = t.planStart || ''; form.dueDate = t.dueDate || '';
    form.actualDate = t.actualDate || ''; form.result = t.result || '';
  } else if (risk) {
    const rk = r as HomeRisk;
    form.desc = rk.desc || ''; form.action = rk.action || ''; form.due = rk.due || '';
    form.note = rk.note || ''; form.resolvedAt = rk.resolvedAt || ''; form.taskId = rk.taskId || null;
  } else {
    const a = r as unknown as Record<string, unknown>;
    form.type = String(a.type || 'report'); form.detail = String(a.detail || ''); form.dueDate = String(a.dueDate || '');
    form.doneDate = String(a.doneDate || ''); form.conclusion = String(a.conclusion || '');
    form.taskIds = [...((a.taskIds as number[]) || [])]; form.riskIds = [...((a.riskIds as number[]) || [])];
  }
  pendingProgress.value = [];
  editingProgressId.value = null;
  progressCardError.value = '';
  baselineRef.value = JSON.stringify(snapshotForm());
  clearAllFieldErrors();
}

const selfKey = id ? recordKey(props.kind, id) : '';
const relOpen = ref(false);
const relQuery = ref('');
const selectedPk = ref<string[]>([]);
const removedEdges = ref<RelationEdge[]>([]);
const stagedLinks = ref<Array<{ localId: string; targetKey: string; title: string; type: string; pendingTempId?: string; pendingKind?: RecordKind }>>([]);
const pendingNew = ref<Array<{ tempId: string; kind: RecordKind; data: Record<string, unknown>; title: string }>>([]);

const relRows = computed(() => selfKey ? store.edgesFor(selfKey).filter((e) => e.type !== 'progress') : []);
function edgeId(e: RelationEdge): string {
  return `${e.from}|${e.to}|${e.type}|${e.progressId ?? ''}`;
}
const visibleServerRelRows = computed(() => relRows.value.filter((e) => !removedEdges.value.some((r) => edgeId(r) === edgeId(e))));
const relCount = computed(() => new Set([
  ...visibleServerRelRows.value.map((e) => peerKeyOf(e)),
  ...stagedLinks.value.map((s) => s.pendingTempId ? `temp:${s.pendingTempId}` : s.targetKey),
]).size);

function peerKeyOf(e: RelationEdge): string {
  return e.from === selfKey ? e.to : e.from;
}
function peerTitleOf(e: RelationEdge): string {
  const pk = peerKeyOf(e);
  const item = store.indexes.recordByKey(pk) as { title?: string; desc?: string } | null;
  if (!item) return pk;
  return pk.startsWith('risk:') ? riskTitle(item as HomeRisk) : String(item.title || pk);
}
function relTypeLabel(type: string): string {
  return type === 'depends' ? '依赖' : type === 'next' ? '下一步' : '相关';
}
function relTagClass(type: string): string {
  return type === 'depends' ? 'rel-tag rel-tag-depends' : type === 'next' ? 'rel-tag rel-tag-next' : 'rel-tag rel-tag-related';
}

const relModuleId = ref('');
const relStageId = ref('');
const relShowMore = reactive<Record<PickerKind, boolean>>({ task: false, risk: false, agenda: false });
const PK_GROUP_PAGE = 30;

function resetRelShowMore() {
  relShowMore.task = false;
  relShowMore.risk = false;
  relShowMore.agenda = false;
}

function onRelModuleChange() {
  relStageId.value = '';
  resetRelShowMore();
}

const relSectionRef = ref<HTMLElement | null>(null);

function scrollRelSectionIntoView() {
  void nextTick(() => relSectionRef.value?.scrollIntoView({ block: 'start', behavior: 'auto' }));
}

function toggleRelPicker() {
  if (relOpen.value) {
    relOpen.value = false;
    return;
  }
  relModuleId.value = form.moduleId != null ? String(form.moduleId) : '';
  relStageId.value = '';
  relQuery.value = '';
  resetRelShowMore();
  relOpen.value = true;
  scrollRelSectionIntoView();
}

const relStageOptions = computed(() => {
  if (relModuleId.value) {
    return (store.indexes.stagesByModule.get(Number(relModuleId.value)) || []).map((s) => ({ id: s.id, label: stageName(s) }));
  }
  return (store.board?.stages || []).filter((s) => !s.archived).map((s) => ({
    id: s.id,
    label: `${store.indexes.moduleById.get(s.moduleId)?.name || '未归类'} · ${stageName(s)}`,
  }));
});

function candidateMeta(moduleId?: number | null, stageId?: number | null): string {
  const modName = moduleId != null ? store.indexes.moduleById.get(moduleId)?.name : '';
  const stg = stageId != null ? store.indexes.stageById.get(stageId) : undefined;
  return [modName, stg ? stageName(stg) : ''].filter(Boolean).join(' · ') || '未归类';
}

const excludedPickerKeys = computed(() => {
  const set = new Set<string>();
  if (selfKey) set.add(selfKey);
  return set;
});

const visiblePickerGroups = computed(() => {
  if (!relOpen.value) return [];
  const groups = groupFilteredPickerCandidates({
    task: (store.board?.tasks || []).map((t) => ({ key: recordKey('task', t.id), title: String(t.title || ''), meta: candidateMeta(t.moduleId, t.stageId), moduleId: t.moduleId ?? null, stageId: t.stageId ?? null })),
    risk: (store.board?.risks || []).map((r) => ({ key: recordKey('risk', r.id), title: riskTitle(r), meta: candidateMeta(r.moduleId, r.stageId), moduleId: r.moduleId ?? null, stageId: r.stageId ?? null })),
    agenda: (store.board?.agenda || []).map((a) => ({ key: recordKey('agenda', a.id), title: String(a.title || ''), meta: candidateMeta(a.moduleId, a.stageId), moduleId: a.moduleId ?? null, stageId: a.stageId ?? null })),
  }, {
    moduleId: relModuleId.value,
    stageId: relStageId.value,
    query: relQuery.value,
    excludedKeys: excludedPickerKeys.value,
  });
  return groups.map((g) => ({
    ...g,
    shown: (relShowMore[g.kind] ? g.items : g.items.slice(0, PK_GROUP_PAGE)) as PickerCandidate[],
  }));
});

function stageSelectedLinks(ltype: string) {
  const titleByKey = new Map<string, string>();
  for (const g of visiblePickerGroups.value) {
    for (const c of g.items) titleByKey.set(c.key, c.title);
  }
  for (const targetKey of selectedPk.value) {
    if (!targetKey || (selfKey && targetKey === selfKey)) continue;
    const dupServer = visibleServerRelRows.value.some((e) => e.from === selfKey && e.to === targetKey && e.type === ltype);
    const dupStaged = stagedLinks.value.some((s) => s.targetKey === targetKey && s.type === ltype);
    if (dupServer || dupStaged) continue;
    const fallback = store.indexes.recordByKey(targetKey) as { title?: string; desc?: string } | null;
    const title = titleByKey.get(targetKey)
      || (fallback ? (targetKey.startsWith('risk:') ? riskTitle(fallback as HomeRisk) : String(fallback.title || '')) : '')
      || targetKey;
    stagedLinks.value.push({ localId: createUuid(), targetKey, title, type: ltype });
  }
  selectedPk.value = [];
  relOpen.value = false;
  scrollRelSectionIntoView();
}

function stageRemoveLink(e: RelationEdge) {
  if (!removedEdges.value.some((r) => edgeId(r) === edgeId(e))) removedEdges.value.push(e);
}

function removeStagedLink(localId: string) {
  const item = stagedLinks.value.find((s) => s.localId === localId);
  stagedLinks.value = stagedLinks.value.filter((s) => s.localId !== localId);
  if (item?.pendingTempId && !stagedLinks.value.some((s) => s.pendingTempId === item.pendingTempId)) {
    pendingNew.value = pendingNew.value.filter((p) => p.tempId !== item.pendingTempId);
  }
}

const relNewDlg = ref<HTMLDialogElement | null>(null);
const newRec = reactive({
  kind: 'task' as RecordKind,
  title: '',
  moduleId: '',
  stageId: '',
  body: '',
  dueDate: '',
  owner: '',
});
const relNewError = ref('');
let newTempSeq = 0;

const newRecKindLabel = computed(() => newRec.kind === 'task' ? '工作项' : newRec.kind === 'risk' ? '风险项' : '事项');
const newRecBodyLabel = computed(() => newRec.kind === 'task' ? '工作项描述' : newRec.kind === 'risk' ? '风险描述' : '事项描述');
const newRecStages = computed(() => {
  const mid = Number(newRec.moduleId);
  return mid ? (store.indexes.stagesByModule.get(mid) || []) : [];
});

function onRelNewModuleChange() {
  const stages = newRecStages.value;
  if (!stages.some((s) => String(s.id) === newRec.stageId)) {
    newRec.stageId = stages.length ? String(stages[0].id) : '';
  }
}

function openRelNewDialog(kind: RecordKind) {
  const mid = relModuleId.value
    || (form.moduleId != null ? String(form.moduleId) : '')
    || (moduleOptions.value.length ? String(moduleOptions.value[0].id) : '');
  const stages = mid ? (store.indexes.stagesByModule.get(Number(mid)) || []) : [];
  const sid = relStageId.value && stages.some((s) => String(s.id) === relStageId.value)
    ? relStageId.value
    : (stages.length ? String(stages[0].id) : '');
  newRec.kind = kind;
  newRec.title = relQuery.value.trim();
  newRec.moduleId = mid;
  newRec.stageId = sid;
  newRec.body = '';
  newRec.dueDate = '';
  newRec.owner = '';
  relNewError.value = '';
  relNewDlg.value?.showModal();
}

function closeRelNewDialog() {
  relNewDlg.value?.close();
}

function onRelNewCancel() {
  relNewError.value = '';
}

function confirmRelNew(ltype: string) {
  const title = newRec.title.trim();
  const body = newRec.body.trim();
  if (!title) { relNewError.value = '请填写标题'; return; }
  const sid = newRec.stageId ? Number(newRec.stageId) : null;
  const st = sid ? store.indexes.stageById.get(sid) : undefined;
  const mid = st ? st.moduleId : (newRec.moduleId ? Number(newRec.moduleId) : null);
  if (newRec.kind === 'task') {
    if (!sid) { relNewError.value = '请选择工作项所属阶段'; return; }
    if (!body) { relNewError.value = '请填写工作项描述'; return; }
  } else if (newRec.kind === 'risk' && !body) {
    relNewError.value = '请填写风险描述';
    return;
  }
  const owner = newRec.owner.trim();
  let data: Record<string, unknown>;
  if (newRec.kind === 'task') {
    const siblings = sid ? (store.indexes.tasksByStage.get(sid) || []) : [];
    data = {
      title, status: 'todo', detail: body, owner,
      module_id: mid, stage_id: sid,
      plan_start: null, due_date: newRec.dueDate || null,
      need_info: (!newRec.dueDate || !owner) ? 1 : 0,
      order_no: siblings.reduce((mx, t) => Math.max(mx, Number(t.orderNo) || 0), -1) + 1,
    };
  } else if (newRec.kind === 'risk') {
    data = {
      title, status: 'open', desc: body, owner,
      module_id: mid, stage_id: sid,
      due: newRec.dueDate || null, due_date: newRec.dueDate || null,
    };
  } else {
    data = {
      title, status: 'open', type: 'report', detail: body, owner,
      module_id: mid, stage_id: sid, due_date: newRec.dueDate || null,
      task_ids: [], risk_ids: [],
    };
  }
  const tempId = `$rel${++newTempSeq}`;
  pendingNew.value.push({ tempId, kind: newRec.kind, data, title });
  stagedLinks.value.push({
    localId: createUuid(),
    targetKey: `pending:${tempId}`,
    title,
    type: ltype,
    pendingTempId: tempId,
    pendingKind: newRec.kind,
  });
  relNewError.value = '';
  relNewDlg.value?.close();
}

const ownerRisks = computed(() => (task && id ? (store.indexes.risksByTask.get(id) || []) : []));
const ownerOpen = ref(Boolean(ownerRisks.value.length));

const createdText = computed(() => {
  const c = record.value?.createdAt;
  return c ? fmtFull(c) : '';
});

function openPeerKey(pk: string) {
  const [k, idStr] = pk.split(':');
  if (k === 'task' || k === 'risk' || k === 'agenda') emit('open-record', k, Number(idStr));
}
function jumpToPeer(e: RelationEdge) {
  openPeerKey(peerKeyOf(e));
}

const sourceProgressText = computed(() => {
  const sp = (record.value as HomeTask | undefined)?.sourceProgress;
  if (!sp) return '';
  if (typeof sp === 'string') return sp;
  try { return JSON.stringify(sp); } catch { return ''; }
});

defineExpose({ isDirty: () => dirty.value, isEditing: () => isEditing.value, startEdit: enterEdit, save, discard: resetFormFromRecord, summary: () => '字段修改' });
</script>

<template>
  <div class="drawer-inner">
    <div ref="rootRef" class="dr-scroll record-editor" :data-new-title="!id ? '新' + label : undefined">
      <div v-if="!externalChrome" class="dr-head">
        <div class="record-identity">
          <p class="record-kind-label">{{ id ? '' : '新增' }}{{ label }}</p>
          <h2 :id="active ? 'ws-title' : undefined" :title="titleText">{{ titleText }}</h2>
        </div>
        <div v-if="task && alertLabels.length" class="task-alerts head-alerts" data-task-alerts>
          <span v-for="labelText in alertLabels" :key="labelText" class="task-alert" :class="{ pending: labelText === '待补信息' }">{{ labelText }}</span>
        </div>
      </div>
      <div class="ai-live" data-ai-live role="status" aria-live="polite"></div>
      <div v-if="sourceProgressText" class="record-note">来源进展：{{ sourceProgressText }}</div>

      <section class="record-base" :data-mode="isEditing ? 'edit' : 'read'">
        <small class="ai-disclosure" :class="{ 'ai-disclosure-reserved': !isEditing }" :aria-hidden="!isEditing ? 'true' : undefined">点击 AI 会发送本字段至 DeepSeek，按量计费。空标题使用{{ task ? '描述和进展' : risk ? '风险描述和避险举措' : '事项描述' }}。</small>
        <template v-if="!isEditing">
          <div class="field read-field read-title-field" data-read-field="title" tabindex="0" role="group" :aria-label="label + '标题，按 Enter 编辑'" @click="onReadFieldClick('title', $event)" @keydown.enter.prevent="enterEdit('title')" @keydown.space.prevent="enterEdit('title')">
            <div class="md-field-head read-md-head"><span>{{ label }}标题</span></div>
            <div class="read-value read-title-value" :class="{ 'is-empty': !form.title.trim() }">{{ form.title || '—' }}</div>
          </div>
          <div class="row2 record-category">
            <div class="field read-field" data-read-field="module" tabindex="0" role="group" aria-label="模块，按 Enter 编辑" @click="onReadFieldClick('module', $event)" @keydown.enter.prevent="enterEdit('module')" @keydown.space.prevent="enterEdit('module')">
              <span>模块</span>
              <div class="read-value" :class="{ 'is-empty': !moduleText }">{{ moduleText || '待归类' }}</div>
            </div>
            <div class="field read-field" data-read-field="stage" tabindex="0" role="group" aria-label="阶段，按 Enter 编辑" @click="onReadFieldClick('stage', $event)" @keydown.enter.prevent="enterEdit('stage')" @keydown.space.prevent="enterEdit('stage')">
              <span>阶段</span>
              <div class="read-value" :class="{ 'is-empty': !stageText }">{{ stageText || '待归类' }}</div>
            </div>
          </div>
          <template v-if="task">
            <div class="field record-status read-field" data-read-field="status" tabindex="0" role="group" aria-label="状态，按 Enter 编辑" @click="onReadFieldClick('status', $event)" @keydown.enter.prevent="enterEdit('status')" @keydown.space.prevent="enterEdit('status')">
              <span>状态</span>
              <span class="pill read-pill" :class="'st-' + form.status">{{ statusText }}</span>
            </div>
            <div class="row2">
              <div class="field read-field" data-read-field="plan-start" tabindex="0" role="group" aria-label="计划开始日期，按 Enter 编辑" @click="onReadFieldClick('plan-start', $event)" @keydown.enter.prevent="enterEdit('plan-start')" @keydown.space.prevent="enterEdit('plan-start')">
                <span>计划开始日期</span><div class="read-value" :class="{ 'is-empty': !form.planStart }">{{ fmtFull(form.planStart) }}</div>
              </div>
              <div class="field read-field" data-read-field="due" tabindex="0" role="group" aria-label="计划完成日期，按 Enter 编辑" @click="onReadFieldClick('due', $event)" @keydown.enter.prevent="enterEdit('due')" @keydown.space.prevent="enterEdit('due')">
                <span>计划完成日期</span><div class="read-value" :class="{ 'is-empty': !form.dueDate }">{{ fmtFull(form.dueDate) }}</div>
              </div>
            </div>
            <div class="small muted" data-task-schedule>{{ scheduleText }}</div>
            <div class="field read-field" data-read-field="owner" tabindex="0" role="group" aria-label="经办 / 联系人，按 Enter 编辑" @click="onReadFieldClick('owner', $event)" @keydown.enter.prevent="enterEdit('owner')" @keydown.space.prevent="enterEdit('owner')">
              <span>经办 / 联系人</span><div class="read-value" :class="{ 'is-empty': !form.owner }">{{ form.owner || '—' }}</div>
            </div>
            <div class="field read-field" data-read-field="detail" tabindex="0" role="group" aria-label="工作项描述，按 Enter 编辑" @click="onReadFieldClick('detail', $event)" @keydown.enter.prevent="enterEdit('detail')" @keydown.space.prevent="enterEdit('detail')">
              <span>工作项描述</span>
              <div v-if="form.detail.trim()" class="md-content read-md" v-html="mdBlock(form.detail, store.mentionNames)"></div>
              <div v-else class="read-value is-empty">—</div>
            </div>
            <div v-if="form.status === 'done'" class="record-outcome">
              <div class="field read-field" data-read-field="actual" tabindex="0" role="group" aria-label="实际完成日期，按 Enter 编辑" @click="onReadFieldClick('actual', $event)" @keydown.enter.prevent="enterEdit('actual')" @keydown.space.prevent="enterEdit('actual')">
                <span>实际完成日期</span><div class="read-value" :class="{ 'is-empty': !form.actualDate }">{{ fmtFull(form.actualDate) }}</div>
              </div>
              <div class="field read-field" data-read-field="result" tabindex="0" role="group" aria-label="完成结果，按 Enter 编辑" @click="onReadFieldClick('result', $event)" @keydown.enter.prevent="enterEdit('result')" @keydown.space.prevent="enterEdit('result')">
                <span>完成结果</span>
                <div v-if="form.result.trim()" class="md-content read-md" v-html="mdBlock(form.result, store.mentionNames)"></div>
                <div v-else class="read-value is-empty">—</div>
              </div>
            </div>
          </template>
          <template v-else-if="risk">
            <div class="field record-status read-field" data-read-field="status" tabindex="0" role="group" aria-label="状态，按 Enter 编辑" @click="onReadFieldClick('status', $event)" @keydown.enter.prevent="enterEdit('status')" @keydown.space.prevent="enterEdit('status')">
              <span>状态</span>
              <span class="pill read-pill" :class="'st-' + form.status">{{ statusText }}</span>
            </div>
            <div class="row2">
              <div class="field read-field" data-read-field="due" tabindex="0" role="group" aria-label="计划完成日期，按 Enter 编辑" @click="onReadFieldClick('due', $event)" @keydown.enter.prevent="enterEdit('due')" @keydown.space.prevent="enterEdit('due')">
                <span>计划完成日期</span><div class="read-value" :class="{ 'is-empty': !form.due }">{{ fmtFull(form.due) }}</div>
              </div>
              <div class="field read-field" data-read-field="owner" tabindex="0" role="group" aria-label="经办 / 联系人，按 Enter 编辑" @click="onReadFieldClick('owner', $event)" @keydown.enter.prevent="enterEdit('owner')" @keydown.space.prevent="enterEdit('owner')">
                <span>经办 / 联系人</span><div class="read-value" :class="{ 'is-empty': !form.owner }">{{ form.owner || '—' }}</div>
              </div>
            </div>
            <div class="field read-field" data-read-field="desc" tabindex="0" role="group" aria-label="风险描述，按 Enter 编辑" @click="onReadFieldClick('desc', $event)" @keydown.enter.prevent="enterEdit('desc')" @keydown.space.prevent="enterEdit('desc')">
              <span>风险描述</span>
              <div v-if="form.desc.trim()" class="md-content read-md" v-html="mdBlock(form.desc, store.mentionNames)"></div>
              <div v-else class="read-value is-empty">—</div>
            </div>
            <div class="field read-field" data-read-field="action" tabindex="0" role="group" aria-label="避险举措，按 Enter 编辑" @click="onReadFieldClick('action', $event)" @keydown.enter.prevent="enterEdit('action')" @keydown.space.prevent="enterEdit('action')">
              <span>避险举措</span>
              <div v-if="form.action.trim()" class="md-content read-md" v-html="mdBlock(form.action, store.mentionNames)"></div>
              <div v-else class="read-value is-empty">—</div>
            </div>
            <div v-if="form.status === 'resolved' || form.status === 'ignored'" class="record-outcome">
              <div class="field read-field" data-read-field="resolved" tabindex="0" role="group" :aria-label="(form.status === 'ignored' ? '判定日期' : '解决日期') + '，按 Enter 编辑'" @click="onReadFieldClick('resolved', $event)" @keydown.enter.prevent="enterEdit('resolved')" @keydown.space.prevent="enterEdit('resolved')">
                <span>{{ form.status === 'ignored' ? '判定日期' : '解决日期' }}</span><div class="read-value" :class="{ 'is-empty': !form.resolvedAt }">{{ fmtFull(form.resolvedAt) }}</div>
              </div>
              <div class="field read-field" data-read-field="note" tabindex="0" role="group" aria-label="解决说明 / 忽略原因，按 Enter 编辑" @click="onReadFieldClick('note', $event)" @keydown.enter.prevent="enterEdit('note')" @keydown.space.prevent="enterEdit('note')">
                <span>解决说明 / 忽略原因</span>
                <div v-if="form.note.trim()" class="md-content read-md" v-html="mdBlock(form.note, store.mentionNames)"></div>
                <div v-else class="read-value is-empty">—</div>
              </div>
            </div>
            <details class="record-owner" :open="Boolean(form.taskId)">
              <summary>归属工作项（选填）</summary>
              <div class="field read-field" data-read-field="task" tabindex="0" role="group" aria-label="归属工作项，按 Enter 编辑" @click="onReadFieldClick('task', $event)" @keydown.enter.prevent="enterEdit('task')" @keydown.space.prevent="enterEdit('task')">
                <span>归属工作项</span><div class="read-value" :class="{ 'is-empty': !ownerTaskTitleText }">{{ ownerTaskTitleText || '不归属工作项' }}</div>
              </div>
            </details>
          </template>
          <template v-else-if="agenda">
            <div class="row2 agenda-status-row">
              <div class="field record-status read-field" data-read-field="type" tabindex="0" role="group" aria-label="事项类型，按 Enter 编辑" @click="onReadFieldClick('type', $event)" @keydown.enter.prevent="enterEdit('type')" @keydown.space.prevent="enterEdit('type')">
                <span>事项类型</span>
                <span class="pill read-pill">{{ agendaTypeText }}</span>
              </div>
              <div class="field record-status read-field" data-read-field="status" tabindex="0" role="group" aria-label="状态，按 Enter 编辑" @click="onReadFieldClick('status', $event)" @keydown.enter.prevent="enterEdit('status')" @keydown.space.prevent="enterEdit('status')">
                <span>状态</span>
                <span class="pill read-pill" :class="'st-' + form.status">{{ statusText }}</span>
              </div>
            </div>
            <div class="row2">
              <div class="field read-field" data-read-field="due" tabindex="0" role="group" aria-label="计划完成日期，按 Enter 编辑" @click="onReadFieldClick('due', $event)" @keydown.enter.prevent="enterEdit('due')" @keydown.space.prevent="enterEdit('due')">
                <span>计划完成日期</span><div class="read-value" :class="{ 'is-empty': !form.dueDate }">{{ fmtFull(form.dueDate) }}</div>
              </div>
              <div class="field read-field" data-read-field="owner" tabindex="0" role="group" aria-label="经办 / 联系人，按 Enter 编辑" @click="onReadFieldClick('owner', $event)" @keydown.enter.prevent="enterEdit('owner')" @keydown.space.prevent="enterEdit('owner')">
                <span>经办 / 联系人</span><div class="read-value" :class="{ 'is-empty': !form.owner }">{{ form.owner || '—' }}</div>
              </div>
            </div>
            <div class="field read-field" data-read-field="detail" tabindex="0" role="group" aria-label="事项描述，按 Enter 编辑" @click="onReadFieldClick('detail', $event)" @keydown.enter.prevent="enterEdit('detail')" @keydown.space.prevent="enterEdit('detail')">
              <span>事项描述</span>
              <div v-if="form.detail.trim()" class="md-content read-md" v-html="mdBlock(form.detail, store.mentionNames)"></div>
              <div v-else class="read-value is-empty">—</div>
            </div>
            <div v-if="form.status === 'done'" class="record-outcome">
              <div class="field read-field" data-read-field="done-date" tabindex="0" role="group" aria-label="完成日期，按 Enter 编辑" @click="onReadFieldClick('done-date', $event)" @keydown.enter.prevent="enterEdit('done-date')" @keydown.space.prevent="enterEdit('done-date')">
                <span>完成日期</span><div class="read-value" :class="{ 'is-empty': !form.doneDate }">{{ fmtFull(form.doneDate) }}</div>
              </div>
              <div class="field read-field" data-read-field="conclusion" tabindex="0" role="group" aria-label="处理结论，按 Enter 编辑" @click="onReadFieldClick('conclusion', $event)" @keydown.enter.prevent="enterEdit('conclusion')" @keydown.space.prevent="enterEdit('conclusion')">
                <span>处理结论</span>
                <div v-if="form.conclusion.trim()" class="md-content read-md" v-html="mdBlock(form.conclusion, store.mentionNames)"></div>
                <div v-else class="read-value is-empty">—</div>
              </div>
            </div>
          </template>
        </template>
        <template v-else>
        <div v-if="bannerError" class="error-summary" role="alert">{{ bannerError }}</div>
        <V1MdField
          :id="fid(prefix + '-title')"
          :label="label + '标题'"
          v-model="form.title"
          kind="title"
          :placeholder="task ? '要做什么？' : risk ? '一句话说明风险' : '要汇报、沟通或决策什么？'"
          required
          ai="title"
          :error="err('title')"
          error-key="title"
          @ai-click="handleAiClick"
          :can-restore="canRestore('title', form.title)"
          @restore="restore('title')"
        />

        <div class="row2 record-category">
          <label class="field">
            <span>模块<template v-if="requiredStage"> <b class="req">*</b></template></span>
            <select :id="fid(prefix + '-module')" v-model="moduleSel" :aria-invalid="err('module') ? 'true' : undefined" :aria-describedby="err('module') ? `${fid(prefix + '-module')}-err` : undefined" @change="onModuleChange">
              <option value="">{{ requiredStage ? '请选择模块' : '待归类' }}</option>
              <option v-for="m in moduleOptions" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </select>
            <div v-if="err('module')" :id="`${fid(prefix + '-module')}-err`" class="field-err" role="alert" data-record-error="module">{{ err('module') }}</div>
          </label>
          <label class="field">
            <span>阶段<template v-if="requiredStage"> <b class="req">*</b></template></span>
            <select :id="fid(prefix + '-stage')" v-model="stageSel" :disabled="!form.moduleId" :aria-invalid="err('stage') ? 'true' : undefined" :aria-describedby="err('stage') ? `${fid(prefix + '-stage')}-err` : undefined">
              <option value="">{{ !form.moduleId ? '请先选择模块' : !stageOptions.length ? '该模块尚无阶段' : requiredStage ? '请选择阶段' : '待归类' }}</option>
              <option v-for="s in stageOptions" :key="s.id" :value="String(s.id)">{{ mdText(s.name || s.stageKey) }}</option>
            </select>
            <div v-if="err('stage')" :id="`${fid(prefix + '-stage')}-err`" class="field-err" role="alert" data-record-error="stage">{{ err('stage') }}</div>
          </label>
        </div>

        <template v-if="task">
          <div class="field record-status">
            <span>状态</span>
            <div class="seg" data-seg="tk-status" role="radiogroup">
              <input type="hidden" :id="fid('tk-status')" :value="form.status" />
              <button v-for="(txt, val) in TASK_TEXT" :key="val" type="button" class="seg-btn" :class="{ on: form.status === val }" :data-val="val" role="radio" :aria-checked="form.status === val" :tabindex="form.status === val ? 0 : -1" @click="setStatus(val)">{{ txt }}</button>
            </div>
          </div>
          <div class="row2">
            <label class="field"><span>计划开始日期</span><input :id="fid('tk-plan-start')" type="date" v-model="form.planStart" :aria-invalid="err('plan-start') ? 'true' : undefined" :aria-describedby="err('plan-start') ? `${fid('tk-plan-start')}-err` : undefined" /><div v-if="err('plan-start')" :id="`${fid('tk-plan-start')}-err`" class="field-err" role="alert" data-record-error="plan-start">{{ err('plan-start') }}</div></label>
            <label class="field"><span>计划完成日期<template v-if="requiredTaskInfo"> <b class="req">*</b></template></span><input :id="fid('tk-due')" type="date" v-model="form.dueDate" :aria-required="requiredTaskInfo ? 'true' : undefined" :aria-invalid="err('due') ? 'true' : undefined" :aria-describedby="err('due') ? `${fid('tk-due')}-err` : undefined" /><div v-if="err('due')" :id="`${fid('tk-due')}-err`" class="field-err" role="alert" data-record-error="due">{{ err('due') }}</div></label>
          </div>
          <div class="small muted" data-task-schedule>{{ scheduleText }}</div>
          <V1MdField :id="fid('tk-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" :required="requiredTaskInfo" :error="err('owner')" error-key="owner" />
          <V1MdField :id="fid('tk-detail')" label="工作项描述" v-model="form.detail" required placeholder="说明具体工作、交付物和验收要求" ai="detail" :can-restore="canRestore('detail', form.detail)" :error="err('detail')" error-key="detail" @ai-click="handleAiClick" @restore="restore('detail')" />
          <div :id="fid('tk-done-wrap')" class="record-outcome" v-show="form.status === 'done'">
            <label class="field"><span>实际完成日期 <b class="req">*</b></span><input :id="fid('tk-actual')" type="date" v-model="form.actualDate" aria-required="true" :aria-invalid="err('actual') ? 'true' : undefined" :aria-describedby="err('actual') ? `${fid('tk-actual')}-err` : undefined" /><div v-if="err('actual')" :id="`${fid('tk-actual')}-err`" class="field-err" role="alert" data-record-error="actual">{{ err('actual') }}</div></label>
            <V1MdField :id="fid('tk-result')" label="完成结果" v-model="form.result" placeholder="完成了什么、产出在哪里" required ai="result" :can-restore="canRestore('result', form.result)" :error="err('result')" error-key="result" @ai-click="handleAiClick" @restore="restore('result')" />
          </div>
        </template>

        <template v-else-if="risk">
          <div class="field record-status">
            <span>状态</span>
            <div class="seg" data-seg="rk-status" role="radiogroup">
              <input type="hidden" :id="fid('rk-status')" :value="form.status" />
              <button v-for="(txt, val) in RISK_STATUS" :key="val" type="button" class="seg-btn" :class="{ on: form.status === val }" :data-val="val" role="radio" :aria-checked="form.status === val" :tabindex="form.status === val ? 0 : -1" @click="setStatus(val)">{{ txt }}</button>
            </div>
          </div>
          <div class="row2">
            <label class="field"><span>计划完成日期</span><input :id="fid('rk-due')" type="date" v-model="form.due" :aria-invalid="err('due') ? 'true' : undefined" :aria-describedby="err('due') ? `${fid('rk-due')}-err` : undefined" /><div v-if="err('due')" :id="`${fid('rk-due')}-err`" class="field-err" role="alert" data-record-error="due">{{ err('due') }}</div></label>
            <V1MdField :id="fid('rk-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" />
          </div>
          <V1MdField :id="fid('rk-desc')" label="风险描述" v-model="form.desc" required placeholder="可能影响什么，影响有多大" ai="desc" :can-restore="canRestore('desc', form.desc)" :error="err('desc')" error-key="desc" @ai-click="handleAiClick" @restore="restore('desc')" />
          <V1MdField :id="fid('rk-action')" label="避险举措" v-model="form.action" :error="err('action')" error-key="action" placeholder="如何规避或应对这个风险" ai="action" :can-restore="canRestore('action', form.action)" @ai-click="handleAiClick" @restore="restore('action')" />
          <div :id="fid('rk-resolved-wrap')" class="record-outcome" v-show="form.status === 'resolved' || form.status === 'ignored'">
            <label class="field"><span>{{ form.status === 'ignored' ? '判定日期' : '解决日期' }}</span><input :id="fid('rk-resolved')" type="date" v-model="form.resolvedAt" /></label>
            <V1MdField :id="fid('rk-note')" label="解决说明 / 忽略原因" v-model="form.note" :error="err('note')" error-key="note" placeholder="记录处理结果或忽略原因" ai="note" :can-restore="canRestore('note', form.note)" @ai-click="handleAiClick" @restore="restore('note')" />
          </div>
          <details class="record-owner" :open="Boolean(form.taskId)">
            <summary>归属工作项（选填）</summary>
            <label class="field"><span>归属随工作项移动；普通关联请使用下方「关联记录」。</span>
              <select :id="fid('rk-task')" v-model="taskSel" aria-label="归属工作项" :aria-invalid="err('task') ? 'true' : undefined" :aria-describedby="err('task') ? `${fid('rk-task')}-err` : undefined">
                <option value="">不归属工作项</option>
                <option v-for="t in allTasksForSelect" :key="t.id" :value="String(t.id)">{{ t.title }}</option>
              </select>
              <div v-if="err('task')" :id="`${fid('rk-task')}-err`" class="field-err" role="alert" data-record-error="task">{{ err('task') }}</div>
            </label>
          </details>
        </template>

        <template v-else-if="agenda">
          <div class="row2 agenda-status-row">
            <div class="field record-status">
              <span>事项类型</span>
              <div class="seg" data-seg="ag-type" role="radiogroup">
                <input type="hidden" :id="fid('ag-type')" :value="form.type" />
                <button v-for="(txt, val) in AGENDA_TYPE" :key="val" type="button" class="seg-btn" :class="{ on: form.type === val }" :data-val="val" role="radio" :aria-checked="form.type === val" :tabindex="form.type === val ? 0 : -1" @click="form.type = val">{{ txt }}</button>
              </div>
            </div>
            <div class="field record-status">
              <span>状态</span>
              <div class="seg" data-seg="ag-status" role="radiogroup">
                <input type="hidden" :id="fid('ag-status')" :value="form.status" />
                <button v-for="(txt, val) in AGENDA_STATUS" :key="val" type="button" class="seg-btn" :class="{ on: form.status === val }" :data-val="val" role="radio" :aria-checked="form.status === val" :tabindex="form.status === val ? 0 : -1" @click="setStatus(val)">{{ txt }}</button>
              </div>
            </div>
          </div>
          <div class="row2">
            <label class="field"><span>计划完成日期</span><input :id="fid('ag-due')" type="date" v-model="form.dueDate" :aria-invalid="err('due') ? 'true' : undefined" :aria-describedby="err('due') ? `${fid('ag-due')}-err` : undefined" /><div v-if="err('due')" :id="`${fid('ag-due')}-err`" class="field-err" role="alert" data-record-error="due">{{ err('due') }}</div></label>
            <V1MdField :id="fid('ag-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" />
          </div>
          <V1MdField :id="fid('ag-detail')" label="事项描述" v-model="form.detail" placeholder="背景、诉求、需要谁参与" ai="detail" :can-restore="canRestore('detail', form.detail)" @ai-click="handleAiClick" @restore="restore('detail')" />
          <div :id="fid('ag-reopen-note')" class="record-note" v-show="form.status !== 'done' && record?.status === 'done'">改回待处理将清空完成日期和处理结论，已补录的工作项会保留。</div>
          <div :id="fid('ag-done-wrap')" class="record-outcome" v-show="form.status === 'done'">
            <label class="field"><span>完成日期 <b class="req">*</b></span><input :id="fid('ag-date')" type="date" v-model="form.doneDate" aria-required="true" :aria-invalid="err('date') ? 'true' : undefined" :aria-describedby="err('date') ? `${fid('ag-date')}-err` : undefined" /><div v-if="err('date')" :id="`${fid('ag-date')}-err`" class="field-err" role="alert" data-record-error="date">{{ err('date') }}</div></label>
            <V1MdField :id="fid('ag-conclusion')" label="处理结论" v-model="form.conclusion" placeholder="明确了什么、谁来跟进" required ai="conclusion" :can-restore="canRestore('conclusion', form.conclusion)" :error="err('conclusion')" error-key="conclusion" @ai-click="handleAiClick" @restore="restore('conclusion')" />
          </div>
        </template>
        </template>
      </section>

      <section class="dr-sect" data-task-rel>
        <div class="tl-head">
          <h3>进展 <b data-progress-count>{{ totalProgress }}</b></h3>
          <button type="button" class="btn tiny" data-rel-add="progress" :aria-expanded="progressOpen" @click="toggleProgressForm">＋ 记进展</button>
        </div>
        <form class="progress-form" data-rel-form v-show="progressOpen" @submit.prevent="stageProgressNow(false)">
          <p class="small muted">保存{{ label }}时会一并保存进展，无需先暂存。</p>
          <label class="field"><span>进展日期 <b class="req">*</b></span><input :id="fid(prefix + '-progress-date')" type="date" name="date" v-model="progressDate" required :aria-invalid="err('progress-date') ? 'true' : undefined" :aria-describedby="err('progress-date') ? `${fid(prefix + '-progress-date')}-err` : undefined" /><div v-if="err('progress-date')" :id="`${fid(prefix + '-progress-date')}-err`" class="field-err" role="alert" data-record-error="progress-date">{{ err('progress-date') }}</div></label>
          <V1MdField :id="fid(prefix + '-progress-body')" label="进展内容" v-model="progressBody" :rows="3" placeholder="记录最新进展、反馈或决定" ai="progress" required :error="err('progress-body')" error-key="progress-body" :can-restore="canRestore('progress', progressBody)" @ai-click="handleAiClick" @restore="restore('progress')" />
          <label v-if="task" class="progress-start"><input type="checkbox" name="startNow" v-model="startNow" /> 同时开始工作</label>
          <div class="controls">
            <button type="submit" class="btn tiny primary" :data-testid="dtid('progress-add')">暂存本条</button>
            <button type="button" class="btn tiny" @click="stageProgressNow(true)">再记一条</button>
            <button type="button" class="btn tiny ghost" @click="progressOpen = false; progressBody = ''">放弃本条</button>
          </div>
        </form>
        <div data-rel-progress>
          <p v-if="!totalProgress" class="empty-mini">还没有进展。</p>
          <article v-for="(p, i) in serverProgress" :key="'srv-' + (p.id ?? i)" class="progress-entry" :data-progress-id="p.id" data-rel-entry>
            <div class="pe-head">
              <time>{{ fmtFull(p.date) }}</time>
              <div v-if="editingProgressId !== String(p.id)" class="pe-actions">
                <button type="button" class="pe-icon-btn" aria-label="编辑进展" title="编辑进展" data-testid="progress-edit" @click="startEditProgress(p)">
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
                </button>
                <button type="button" class="pe-icon-btn pe-del-btn" aria-label="删除进展" title="删除进展" data-testid="progress-delete" @click="openDeleteProgress(p)">
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>
                </button>
              </div>
            </div>
            <template v-if="editingProgressId === String(p.id)">
              <label class="field"><span>进展日期</span><input type="date" v-model="editProgressDate" aria-label="编辑进展日期"></label>
              <V1MdField :id="fid(prefix + '-progress-edit-' + p.id)" label="进展内容" v-model="editProgressBody" :rows="3" placeholder="记录最新进展、反馈或决定" />
              <div v-if="progressCardError" class="field-err" role="alert" data-testid="progress-edit-error">{{ progressCardError }}</div>
              <div class="controls pe-edit-actions">
                <button type="button" class="btn tiny primary" data-testid="progress-edit-save" :disabled="progressCardSaving || !editProgressBody.trim() || !editProgressDate" @click="confirmEditProgress">{{ progressCardSaving ? '保存中…' : '保存进展' }}</button>
                <button type="button" class="btn tiny" data-testid="progress-edit-cancel" :disabled="progressCardSaving" @click="cancelEditProgress">取消</button>
              </div>
            </template>
            <div v-else class="md-content" v-html="mdBlock(p.body, store.mentionNames)"></div>
          </article>
          <article v-for="p in pendingProgress" :key="'pend-' + p.tmp" class="progress-entry rel-draft" :data-rel-draft="p.tmp">
            <time>{{ fmtFull(p.date) }} · 待保存</time>
            <div class="md-content" v-html="mdBlock(p.body, store.mentionNames)"></div>
            <div class="progress-generate controls">
              <button type="button" class="btn tiny ghost" @click="pendingProgress = pendingProgress.filter(x => x.tmp !== p.tmp)">移除本条</button>
            </div>
          </article>
        </div>
      </section>

      <section ref="relSectionRef" class="dr-sect" data-record-extras>
        <div class="tl-head">
          <h3>关联记录 <b data-rel-count>{{ relCount }}</b></h3>
          <button class="btn tiny" type="button" data-add-related :id="fid('ag-link-task')" :aria-expanded="relOpen" @click="toggleRelPickerWithEdit">＋ 关联记录</button>
        </div>
        <div data-record-relations>
          <div v-if="relOpen" class="rel-draft link-picker" style="margin-top:8px" data-rel-picker>
            <div class="rel-filter-grid">
              <label class="field">
                <span>模块</span>
                <select v-model="relModuleId" data-pk-module aria-label="关联记录模块筛选" @change="onRelModuleChange">
                  <option value="">全部模块</option>
                  <option v-for="m in moduleOptions" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
                </select>
              </label>
              <label class="field">
                <span>阶段</span>
                <select v-model="relStageId" data-pk-stage aria-label="关联记录阶段筛选" @change="resetRelShowMore">
                  <option value="">全部阶段</option>
                  <option v-for="s in relStageOptions" :key="s.id" :value="String(s.id)">{{ s.label }}</option>
                </select>
              </label>
            </div>
            <div class="controls" style="margin-bottom:6px">
              <input type="text" v-model="relQuery" placeholder="搜索要关联的记录标题" aria-label="搜索关联记录标题" style="flex:1" />
            </div>
            <div class="controls" style="margin-bottom:6px;flex-wrap:wrap">
              <button type="button" class="btn tiny" data-pk-new="task" @click="openRelNewDialog('task')">＋ 新建工作项</button>
              <button type="button" class="btn tiny" data-pk-new="risk" @click="openRelNewDialog('risk')">＋ 新建风险项</button>
              <button type="button" class="btn tiny" data-pk-new="agenda" @click="openRelNewDialog('agenda')">＋ 新建事项</button>
            </div>
            <div class="pk-list-scroll">
              <div v-for="g in visiblePickerGroups" :key="g.kind" class="pk-group" :data-pk-group="g.kind">
                <div class="pk-group-head"><span>{{ g.label }}</span><span>{{ g.items.length }}</span></div>
                <label v-for="c in g.shown" :key="c.key" class="pk-item" :data-pk-key="c.key">
                  <input type="checkbox" v-model="selectedPk" :value="c.key" :data-pk-check="c.key" />
                  <span class="pk-main"><span class="pk-t">{{ c.title }}</span><span class="pk-m">{{ c.meta }}</span></span>
                </label>
                <button
                  v-if="g.items.length > g.shown.length"
                  type="button"
                  class="btn tiny ghost pk-more-btn"
                  :data-pk-more="g.kind"
                  @click="relShowMore[g.kind] = true"
                >显示更多（还有 {{ g.items.length - g.shown.length }} 条）</button>
              </div>
              <p v-if="!visiblePickerGroups.length" class="empty-mini link-empty">没有可关联的记录</p>
            </div>
            <div class="controls link-confirm" style="margin-top:10px;flex-wrap:wrap;justify-content:flex-end">
              <span class="small muted" data-rel-hint style="margin-right:auto">已选 {{ selectedPk.length }} 条 · 前置依赖：所选先做；下一步：当前先做；其他：不分先后。随主记录保存。</span>
              <div class="link-actions" style="display:flex;gap:6px">
                <button type="button" class="btn tiny primary" data-rel-kind="depends" :disabled="!selectedPk.length" @click="stageSelectedLinks('depends')">前置依赖</button>
                <button type="button" class="btn tiny" data-rel-kind="next" :disabled="!selectedPk.length" @click="stageSelectedLinks('next')">下一步</button>
                <button type="button" class="btn tiny" data-rel-kind="related" :disabled="!selectedPk.length" @click="stageSelectedLinks('related')">其他</button>
              </div>
            </div>
          </div>
          <div v-for="e in visibleServerRelRows" :key="edgeId(e)" class="rel-row" data-rel-row>
            <button type="button" class="record-jump" @click="jumpToPeer(e)">{{ peerTitleOf(e) }}</button>
            <span class="rel-tags">
              <span :class="relTagClass(e.type)">{{ relTypeLabel(e.type) }}</span>
              <button v-if="isEditing && e.origin !== 'legacy'" type="button" class="rel-chip-x" aria-label="解除关联" data-rel-remove @click="stageRemoveLink(e)">×</button>
            </span>
          </div>
          <div v-for="s in stagedLinks" :key="s.localId" class="rel-row rel-draft" data-rel-draft>
            <button type="button" class="record-jump" :disabled="Boolean(s.pendingTempId)" @click="openPeerKey(s.targetKey)">{{ s.title }}</button>
            <span class="rel-tags">
              <span :class="relTagClass(s.type)">{{ relTypeLabel(s.type) }}</span>
              <span class="small muted">{{ s.pendingTempId ? '待新建' : '待保存' }}</span>
              <button type="button" class="rel-chip-x" aria-label="移除暂存关联" data-rel-draft-remove @click="removeStagedLink(s.localId)">×</button>
            </span>
          </div>
        </div>
      </section>

      <details v-if="task && id" class="record-owner" data-owner-block :open="ownerOpen" @toggle="ownerOpen = ($event.target as HTMLDetailsElement).open">
        <summary>归属风险项 · <b :id="fid('tk-risk-n')">{{ ownerRisks.length }}</b></summary>
        <div :id="fid('tk-risk-list')">
          <div v-for="r in ownerRisks" :key="r.id" class="fl-item" :data-risk="r.id" @click="emit('open-record', 'risk', r.id)">
            <span class="pill" :class="'st-' + r.status">{{ RISK_STATUS[r.status] || '待解决' }}</span>
            <span class="mini-title">{{ riskTitle(r) }}</span>
            <span class="mini-note" :style="{ color: r.due && r.due < store.today && r.status === 'open' ? 'var(--danger)' : '' }">{{ r.due ? fmtFull(r.due) : '无限期' }}</span>
          </div>
        </div>
        <button class="btn tiny" type="button" :id="fid('tk-risk-add')" data-add-owner-risk @click="emit('open-record', 'risk', 0, { taskId: id, stageId: form.stageId, moduleId: form.moduleId })">新增归属风险项</button>
      </details>

      <details
        v-if="id"
        :key="`${kind}-${id}`"
        class="record-owner material-source-details"
        data-testid="v1-record-source-details"
        @toggle="sourceBlockOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>材料来源</summary>
        <MaterialSourcePanel v-if="sourceBlockOpen" :target-kind="kind" :target-id="id" />
      </details>

      <div v-if="id" class="small muted" data-record-created>{{ createdText ? `创建于 ${createdText}` : '创建日期未知' }}</div>
    </div>

    <footer v-if="!externalChrome" class="dr-footer controls">
      <button v-if="id" type="button" class="btn danger" :id="fid(prefix + '-del')" :data-delete-record="kind + ':' + id" data-ws-delete data-testid="drawer-delete-btn" :disabled="saving" @click="emit('delete-record', kind, id, titleText)">删除</button>
      <span class="small muted" data-ws-dirty-text>{{ dirtyText }}</span>
      <div class="dr-footer-actions">
        <template v-if="!isEditing">
          <button class="btn ghost" type="button" data-form-back @click="emit('request-close')">关闭</button>
          <button ref="editBtnRef" type="button" class="btn primary" :id="fid(prefix + '-edit')" data-ws-edit data-testid="drawer-edit-btn" @click="enterEdit()">编辑</button>
        </template>
        <template v-else>
          <button v-if="id" type="button" class="btn" data-form-cancel data-testid="form-cancel-btn" :disabled="saving" @click="cancelEdit">取消</button>
          <button v-else class="btn ghost" type="button" data-form-back :disabled="saving" @click="emit('request-close')">关闭</button>
          <button type="button" class="btn primary" :id="fid(prefix + '-save')" data-ws-save :data-testid="dtid('form-save-btn')" :disabled="saving" @click="save">{{ saving ? '保存中…' : (id ? '保存' : '创建') + label }}</button>
        </template>
      </div>
    </footer>

    <dialog ref="depDlgRef" class="board-dialog" :id="active ? 'dep-dialog' : undefined" :aria-labelledby="active ? 'dep-dialog-title' : undefined">
      <h2 :id="active ? 'dep-dialog-title' : undefined">以下前置依赖尚未完成</h2>
      <ul><li v-for="(l, i) in depLabels" :key="i">{{ l }}</li></ul>
      <div class="controls">
        <button type="button" class="btn" @click="depDlgRef?.close()">返回编辑</button>
        <button type="button" class="btn primary" @click="depDlgRef?.close(); depRetry?.()">仍然完成</button>
      </div>
    </dialog>

    <FieldAiReviewDialog v-model:open="reviewOpen" v-bind="reviewProps" @apply="applyReview" />

    <dialog ref="progressDelDlgRef" class="board-dialog" aria-label="删除进展">
      <h2>删除进展</h2>
      <p>确认删除这条进展？删除后不可直接恢复。</p>
      <div v-if="progressDeleteError" class="field-err" role="alert" data-testid="progress-delete-error">{{ progressDeleteError }}</div>
      <div class="controls" style="justify-content:flex-end">
        <button type="button" class="btn" data-testid="progress-delete-cancel" :disabled="progressCardSaving" @click="progressDelDlgRef?.close()">取消</button>
        <button type="button" class="btn danger" data-testid="progress-delete-confirm" :disabled="progressCardSaving" @click="confirmDeleteProgress">{{ progressCardSaving ? '删除中…' : '确认删除' }}</button>
      </div>
    </dialog>

    <dialog ref="relNewDlg" class="board-dialog" data-rel-new-dialog :aria-label="'新建' + newRecKindLabel" @cancel="onRelNewCancel">
      <h2>新建{{ newRecKindLabel }}</h2>
      <label class="field">
        <span>标题 <b class="req">*</b></span>
        <input type="text" v-model="newRec.title" data-rel-new-title placeholder="输入标题" />
      </label>
      <div class="row2">
        <label class="field">
          <span>模块</span>
          <select v-model="newRec.moduleId" data-rel-new-module @change="onRelNewModuleChange">
            <option value="">请选择模块</option>
            <option v-for="m in moduleOptions" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>阶段<template v-if="newRec.kind === 'task'"> <b class="req">*</b></template></span>
          <select v-model="newRec.stageId" data-rel-new-stage :disabled="!newRec.moduleId">
            <option value="">{{ newRec.kind === 'task' ? '请选择阶段' : '无阶段' }}</option>
            <option v-for="s in newRecStages" :key="s.id" :value="String(s.id)">{{ stageName(s) }}</option>
          </select>
        </label>
      </div>
      <V1MdField :id="fid('rel-new-body')" :label="newRecBodyLabel" v-model="newRec.body" :rows="3" :required="true" />
      <div class="row2">
        <label class="field"><span>计划完成日期</span><input type="date" v-model="newRec.dueDate" data-rel-new-due /></label>
        <label class="field"><span>经办 / 联系人</span><input type="text" v-model="newRec.owner" data-rel-new-owner placeholder="选填" /></label>
      </div>
      <div v-if="relNewError" class="field-err" data-rel-new-error role="alert">{{ relNewError }}</div>
      <div class="controls" style="margin-top:12px;flex-wrap:wrap;justify-content:flex-end">
        <span class="small muted" style="margin-right:auto">确认关联方式（随主记录保存）</span>
        <button type="button" class="btn primary" data-rel-save="depends" @click="confirmRelNew('depends')">前置依赖</button>
        <button type="button" class="btn" data-rel-save="next" @click="confirmRelNew('next')">下一步</button>
        <button type="button" class="btn" data-rel-save="related" @click="confirmRelNew('related')">其他</button>
        <button type="button" class="btn ghost" data-rel-new-cancel @click="closeRelNewDialog">取消</button>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
[data-rel-picker] { display: flex; flex-direction: column; max-height: min(64vh, 560px); overflow: hidden; }
.pk-list-scroll { flex: 1; min-height: 96px; overflow-y: auto; }
.link-confirm { flex: none; padding-top: 8px; border-top: 1px solid var(--line, #d8dee4); }
.pk-item { display: flex; align-items: center; gap: 8px; }
.pk-item input[type="checkbox"] { flex: none; }
.rel-filter-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-bottom: 8px; }
.rel-filter-grid :deep(.field) { min-width: 0; }
.pk-group-head {
  display: flex; align-items: center; justify-content: space-between;
  margin: 10px 0 2px; font-size: 13px; font-weight: 600; color: var(--text-2, var(--muted));
}
.pk-more-btn { width: 100%; margin: 4px 0 8px; }
.pk-item { cursor: pointer; }
[data-rel-new-dialog] .field { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
.pe-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.pe-actions { display: inline-flex; align-items: center; gap: 4px; margin-left: auto; flex: none; }
.progress-entry button.pe-icon-btn {
  display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px;
  padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--text-2, var(--muted));
  cursor: pointer; font-weight: 400; text-decoration: none;
}
.progress-entry button.pe-icon-btn:hover { color: var(--primary); background: transparent; text-decoration: none; }
.progress-entry button.pe-icon-btn.pe-del-btn:hover { color: var(--danger); background: transparent; }
.progress-entry button.pe-icon-btn:focus-visible { outline: 2px solid var(--primary); outline-offset: 1px; }
.pe-edit-actions { margin-top: 8px; }
.dr-footer-actions { display: flex; align-items: center; gap: 8px; margin-left: auto; flex-wrap: wrap; }
@media (max-width: 560px) {
  .dr-footer-actions { width: 100%; }
}
.task-alerts.head-alerts {
  margin-top: 0;
  margin-left: auto;
  align-self: center;
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}
.task-alerts.head-alerts .task-alert { margin-inline-end: 0; white-space: nowrap; }

.read-field {
  border-radius: var(--radius-sm, 8px);
  cursor: text;
}
.read-field:focus {
  outline: 2px solid var(--primary);
  outline-offset: 4px;
}
.read-field:focus:not(:focus-visible) { outline: none; }
.read-field:focus-visible {
  outline: 2px solid var(--primary);
  outline-offset: 4px;
}
.ai-disclosure-reserved { visibility: hidden; user-select: none; }
.read-md-head { min-height: 32px; display: flex; align-items: center; }
.read-md-head > span { font-size: 13px; color: var(--text-2); font-weight: 500; }
.record-status.read-field { min-height: 35px; }
.record-status.read-field > span:first-child { flex: none; }
.read-value {
  box-sizing: border-box;
  min-height: 44px;
  display: flex;
  align-items: center;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  color: var(--text);
  font-size: 16px;
  line-height: 24px;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.read-title-value { min-height: 43px; font-weight: 600; }
.read-value.is-empty { color: var(--text-3, var(--secondary)); }
.read-md {
  box-sizing: border-box;
  padding: 0.5rem 0.625rem;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  color: var(--text);
  font-size: 0.95rem;
  line-height: 1.6;
  overflow-wrap: anywhere;
  cursor: text;
}
.read-md :deep(p) { margin: .45em 0; }
.read-md :deep(> :first-child) { margin-top: 0; }
.read-md :deep(> :last-child) { margin-bottom: 0; }
.read-md :deep(ul), .read-md :deep(ol) { margin: .35em 0; padding-left: 1.4em; }
.read-md :deep(a) { color: var(--primary); text-decoration: underline; cursor: pointer; }
.read-pill { font-size: 12px; padding: 2px 10px; }
.read-pill.st-todo, .read-pill.st-ignored { background: var(--surface-subtle); color: var(--text); }
.read-pill.st-doing { background: var(--tint); color: var(--primary); }
.read-pill.st-done, .read-pill.st-resolved { background: var(--ok-soft); color: var(--ok); }
</style>
