<script setup lang="ts">
import { computed, reactive, ref } from 'vue';
import { apiClient, createUuid } from '../../api/client';
import { useHomeBoardStore, recordKey, type RelationEdge } from '../../stores/homeBoard';
import type { HomeRisk, HomeTask } from './types';
import V1MdField from './V1MdField.vue';
import { groupFilteredPickerCandidates, type PickerCandidate, type PickerKind } from './relationPicker';
import {
  AGENDA_STATUS, AGENDA_TYPE, RISK_STATUS, TASK_TEXT, fmtFull, mdBlock, mdText, riskTitle, stageName, taskAlertLabels, taskScheduleText,
} from './v1Utils';
import {
  createRecord, createRelation, deleteRelation, extractFieldErrors, updateRecord,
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
}>(), {
  recordId: null,
  preset: () => ({}),
  active: true,
});

const emit = defineEmits<{
  'request-close': [];
  saved: [payload: { kind: RecordKind; id: number; isNew: boolean }];
  'open-record': [kind: RecordKind, id: number, preset?: Record<string, unknown>];
  'delete-record': [kind: RecordKind, id: number, title: string];
  toast: [msg: string, isErr?: boolean];
  'need-conflict': [handlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> }];
  'ai-field': [field: string];
  'open-graph': [];
}>();

const store = useHomeBoardStore();
const editorUid = Math.random().toString(36).slice(2, 8);
const fid = (name: string) => (props.active ? name : `ed-${editorUid}-${name}`);
const dtid = (name: string) => (props.active ? name : undefined);
const id = props.recordId || null;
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
  task && record.value ? ((record.value as HomeTask).progress || []).map((p) => ({ id: p.id, date: p.date || p.entry_date || '', body: p.body })) : [],
);
const pendingProgress = ref<Array<{ tmp: number; date: string; body: string }>>([]);
let tmpSeq = 0;
const progressOpen = ref(false);
const progressDate = ref(store.today);
const progressBody = ref('');
const startNow = ref(false);

const dirty = computed(() =>
  JSON.stringify(snapshotForm()) !== baselineRef.value ||
  pendingProgress.value.length > 0 ||
  (progressOpen.value && progressBody.value.trim().length > 0),
);

const showFooter = computed(() => !id || dirty.value || saving.value);
const dirtyText = computed(() => (dirty.value ? '未保存 · 字段修改' : ''));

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
  if (risk && v !== 'open' && !form.resolvedAt) form.resolvedAt = store.today;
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

function focusFirstError() {
  setTimeout(() => {
    const el = rootRef.value?.querySelector('[aria-invalid="true"]') as HTMLElement | null;
    el?.focus({ preventScroll: true });
    el?.scrollIntoView({ block: 'nearest' });
  }, 0);
}

const totalProgress = computed(() => serverProgress.value.length + pendingProgress.value.length);

function stageProgressNow(keepOpen = false) {
  if (!progressDate.value) {
    emit('toast', '请选择进展日期', true);
    return false;
  }
  if (!progressBody.value.trim()) {
    emit('toast', '请填写进展内容', true);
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
    const res = await apiClient.get<{ progress?: Array<{ id: number | string; date?: string; entry_date?: string; body: string }> }>(`/records/${props.kind}/${id}`);
    serverProgress.value = (res.data.progress || []).map((p) => ({ id: p.id, date: p.date || p.entry_date || '', body: p.body }));
  } catch {
    // store task progress still refreshed via home-board
  }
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
      resolved_at: form.status === 'open' ? null : (form.resolvedAt || store.today),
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

async function doSave(acks?: Array<{ type: string; id: number }>): Promise<boolean> {
  const progressAdd = pendingProgress.value.map((p) => ({ id: createUuid(), date: p.date, body: p.body }));
  if (progressOpen.value && progressBody.value.trim()) {
    progressAdd.push({ id: createUuid(), date: progressDate.value || store.today, body: progressBody.value.trim() });
  }
  const changes = buildChanges();
  let targetId = id || 0;
  if (!id) {
    const res = await createRecord(props.kind, changes, progressAdd);
    targetId = Number(res.data.id);
  } else {
    await updateRecord(props.kind, id, changes, progressAdd, store.revision, acks);
  }
  pendingProgress.value = [];
  progressBody.value = '';
  progressOpen.value = false;
  await store.load();
  await refreshProgress();
  baselineRef.value = JSON.stringify(snapshotForm());
  emit('saved', { kind: props.kind, id: targetId, isNew: !id });
  emit('toast', (id ? '已保存' : '已创建') + label);
  return true;
}

async function save(): Promise<boolean> {
  if (saving.value) return false;
  for (const k of Object.keys(fieldErrors)) delete fieldErrors[k];
  bannerError.value = '';
  const errs = inspectFields();
  for (const [k, msg] of errs) fieldErrors[k] = msg;
  if (errs.length) {
    focusFirstError();
    return false;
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
      Object.assign(fieldErrors, extractFieldErrors(err, props.kind));
      bannerError.value = e?.message || '保存失败';
      focusFirstError();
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
  baselineRef.value = JSON.stringify(snapshotForm());
  for (const k of Object.keys(fieldErrors)) delete fieldErrors[k];
}

const selfKey = id ? recordKey(props.kind, id) : '';
const relOpen = ref(false);
const relQuery = ref('');
const relType = ref('related');
const relBusy = ref(false);

const relRows = computed(() => selfKey ? store.edgesFor(selfKey).filter((e) => e.type !== 'progress') : []);
const relCount = computed(() => new Set(relRows.value.map((e) => (e.from === selfKey ? e.to : e.from))).size);

function peerKeyOf(e: RelationEdge): string {
  return e.from === selfKey ? e.to : e.from;
}
function peerKindOf(e: RelationEdge): string {
  return peerKeyOf(e).split(':')[0];
}
function peerTitleOf(e: RelationEdge): string {
  const pk = peerKeyOf(e);
  const item = store.indexes.recordByKey(pk) as { title?: string; desc?: string } | null;
  if (!item) return pk;
  return pk.startsWith('risk:') ? riskTitle(item as HomeRisk) : mdText(item.title || pk);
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
  const set = new Set<string>(relRows.value.filter((e) => e.type === relType.value).map(peerKeyOf));
  if (selfKey) set.add(selfKey);
  return set;
});

const visiblePickerGroups = computed(() => {
  if (!relOpen.value) return [];
  const groups = groupFilteredPickerCandidates({
    task: (store.board?.tasks || []).map((t) => ({ key: recordKey('task', t.id), title: mdText(t.title), meta: candidateMeta(t.moduleId, t.stageId), moduleId: t.moduleId ?? null, stageId: t.stageId ?? null })),
    risk: (store.board?.risks || []).map((r) => ({ key: recordKey('risk', r.id), title: mdText(riskTitle(r)), meta: candidateMeta(r.moduleId, r.stageId), moduleId: r.moduleId ?? null, stageId: r.stageId ?? null })),
    agenda: (store.board?.agenda || []).map((a) => ({ key: recordKey('agenda', a.id), title: mdText(a.title), meta: candidateMeta(a.moduleId, a.stageId), moduleId: a.moduleId ?? null, stageId: a.stageId ?? null })),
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

async function addLinkTo(targetKey: string) {
  if (relBusy.value || !selfKey) return;
  relBusy.value = true;
  try {
    await createRelation(selfKey, targetKey, relType.value, store.revision);
    await store.load();
    emit('toast', '已添加关联');
  } catch (err) {
    emit('toast', (err as Error)?.message || '添加关联失败', true);
  } finally {
    relBusy.value = false;
  }
}

async function removeLink(e: RelationEdge) {
  if (relBusy.value) return;
  relBusy.value = true;
  try {
    await deleteRelation(e, store.revision);
    await store.load();
    emit('toast', '已解除关联');
  } catch (err) {
    emit('toast', (err as Error)?.message || '解除关联失败', true);
  } finally {
    relBusy.value = false;
  }
}

const ownerRisks = computed(() => (task && id ? (store.indexes.risksByTask.get(id) || []) : []));
const ownerOpen = ref(Boolean(ownerRisks.value.length));

const createdText = computed(() => {
  const c = record.value?.createdAt;
  return c ? fmtFull(c) : '';
});

function jumpToPeer(e: RelationEdge) {
  const pk = peerKeyOf(e);
  const [k, idStr] = pk.split(':');
  if (k === 'task' || k === 'risk' || k === 'agenda') emit('open-record', k, Number(idStr));
}

const sourceProgressText = computed(() => {
  const sp = (record.value as HomeTask | undefined)?.sourceProgress;
  if (!sp) return '';
  if (typeof sp === 'string') return sp;
  try { return JSON.stringify(sp); } catch { return ''; }
});

defineExpose({ isDirty: () => dirty.value, save, discard: resetFormFromRecord, summary: () => '字段修改' });
</script>

<template>
  <div class="drawer-inner">
    <div ref="rootRef" class="dr-scroll record-editor" :data-new-title="!id ? '新' + label : undefined">
      <div class="dr-head">
        <div class="record-identity">
          <h3>{{ id ? '' : '新增' }}{{ label }}</h3>
          <h2 :id="active ? 'ws-title' : undefined" :title="titleText">{{ titleText }}</h2>
          <div v-if="task" class="task-alerts" data-task-alerts>
            <span v-for="labelText in alertLabels" :key="labelText" class="task-alert" :class="{ pending: labelText === '待补信息' }">{{ labelText }}</span>
          </div>
        </div>
        <div class="head-actions">
          <details v-if="id" class="more-menu">
            <summary class="btn tiny ghost">更多</summary>
            <div class="more-pop">
              <button type="button" class="btn tiny danger" :id="fid(prefix + '-del')" :data-delete-record="kind + ':' + id" @click="emit('delete-record', kind, id, titleText)">删除{{ label }}</button>
            </div>
          </details>
          <button type="button" class="dr-x" aria-label="关闭" @click="emit('request-close')">×</button>
        </div>
      </div>
      <div class="ai-live" data-ai-live role="status" aria-live="polite"></div>
      <div v-if="sourceProgressText" class="record-note">来源进展：{{ sourceProgressText }}</div>

      <section class="record-base">
        <small class="ai-disclosure">点击 AI 会发送本字段至 DeepSeek，按量计费。空标题使用{{ task ? '描述和进展' : risk ? '风险描述和避险举措' : '事项描述' }}。</small>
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
          @ai-click="(f) => $emit('ai-field', f)"
        />

        <div class="row2 record-category">
          <label class="field">
            <span>模块<template v-if="requiredStage"> <b class="req">*</b></template></span>
            <select :id="fid(prefix + '-module')" v-model="moduleSel" :aria-invalid="err('module') ? 'true' : undefined" @change="onModuleChange">
              <option value="">{{ requiredStage ? '请选择模块' : '待归类' }}</option>
              <option v-for="m in moduleOptions" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </select>
            <div v-if="err('module')" class="field-err" role="alert" data-record-error="module">{{ err('module') }}</div>
          </label>
          <label class="field">
            <span>阶段<template v-if="requiredStage"> <b class="req">*</b></template></span>
            <select :id="fid(prefix + '-stage')" v-model="stageSel" :disabled="!form.moduleId" :aria-invalid="err('stage') ? 'true' : undefined">
              <option value="">{{ !form.moduleId ? '请先选择模块' : !stageOptions.length ? '该模块尚无阶段' : requiredStage ? '请选择阶段' : '待归类' }}</option>
              <option v-for="s in stageOptions" :key="s.id" :value="String(s.id)">{{ mdText(s.name || s.stageKey) }}</option>
            </select>
            <div v-if="err('stage')" class="field-err" role="alert" data-record-error="stage">{{ err('stage') }}</div>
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
            <label class="field"><span>计划开始日期</span><input :id="fid('tk-plan-start')" type="date" v-model="form.planStart" :aria-invalid="err('plan-start') ? 'true' : undefined" /><div v-if="err('plan-start')" class="field-err" role="alert" data-record-error="plan-start">{{ err('plan-start') }}</div></label>
            <label class="field"><span>计划完成日期<template v-if="requiredTaskInfo"> <b class="req">*</b></template></span><input :id="fid('tk-due')" type="date" v-model="form.dueDate" :aria-required="requiredTaskInfo ? 'true' : undefined" :aria-invalid="err('due') ? 'true' : undefined" /><div v-if="err('due')" class="field-err" role="alert" data-record-error="due">{{ err('due') }}</div></label>
          </div>
          <div class="small muted" data-task-schedule>{{ scheduleText }}</div>
          <V1MdField :id="fid('tk-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" :required="requiredTaskInfo" :error="err('owner')" error-key="owner" />
          <V1MdField :id="fid('tk-detail')" label="工作项描述" v-model="form.detail" required placeholder="说明具体工作、交付物和验收要求" ai="detail" :error="err('detail')" error-key="detail" @ai-click="(f) => $emit('ai-field', f)" />
          <div :id="fid('tk-done-wrap')" class="record-outcome" v-show="form.status === 'done'">
            <label class="field"><span>实际完成日期 <b class="req">*</b></span><input :id="fid('tk-actual')" type="date" v-model="form.actualDate" aria-required="true" :aria-invalid="err('actual') ? 'true' : undefined" /><div v-if="err('actual')" class="field-err" role="alert" data-record-error="actual">{{ err('actual') }}</div></label>
            <V1MdField :id="fid('tk-result')" label="完成结果" v-model="form.result" placeholder="完成了什么、产出在哪里" required ai="result" :error="err('result')" error-key="result" @ai-click="(f) => $emit('ai-field', f)" />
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
            <label class="field"><span>计划完成日期</span><input :id="fid('rk-due')" type="date" v-model="form.due" /></label>
            <V1MdField :id="fid('rk-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" />
          </div>
          <V1MdField :id="fid('rk-desc')" label="风险描述" v-model="form.desc" required placeholder="可能影响什么，影响有多大" ai="desc" :error="err('desc')" error-key="desc" @ai-click="(f) => $emit('ai-field', f)" />
          <V1MdField :id="fid('rk-action')" label="避险举措" v-model="form.action" placeholder="如何规避或应对这个风险" ai="action" @ai-click="(f) => $emit('ai-field', f)" />
          <div :id="fid('rk-resolved-wrap')" class="record-outcome" v-show="form.status !== 'open'">
            <label class="field"><span>{{ form.status === 'ignored' ? '判定日期' : '解决日期' }}</span><input :id="fid('rk-resolved')" type="date" v-model="form.resolvedAt" /></label>
            <V1MdField :id="fid('rk-note')" label="解决说明 / 忽略原因" v-model="form.note" placeholder="记录处理结果或忽略原因" ai="note" @ai-click="(f) => $emit('ai-field', f)" />
          </div>
          <details class="record-owner" :open="Boolean(form.taskId)">
            <summary>归属工作项（选填）</summary>
            <label class="field"><span>归属随工作项移动；普通关联请使用下方「关联记录」。</span>
              <select :id="fid('rk-task')" v-model="taskSel" aria-label="归属工作项">
                <option value="">不归属工作项</option>
                <option v-for="t in allTasksForSelect" :key="t.id" :value="String(t.id)">{{ mdText(t.title) }}</option>
              </select>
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
            <label class="field"><span>计划完成日期</span><input :id="fid('ag-due')" type="date" v-model="form.dueDate" /></label>
            <V1MdField :id="fid('ag-owner')" label="经办 / 联系人" v-model="form.owner" kind="contact" />
          </div>
          <V1MdField :id="fid('ag-detail')" label="事项描述" v-model="form.detail" placeholder="背景、诉求、需要谁参与" ai="detail" @ai-click="(f) => $emit('ai-field', f)" />
          <div :id="fid('ag-reopen-note')" class="record-note" v-show="form.status !== 'done' && record?.status === 'done'">改回待处理将清空完成日期和处理结论，已补录的工作项会保留。</div>
          <div :id="fid('ag-done-wrap')" class="record-outcome" v-show="form.status === 'done'">
            <label class="field"><span>完成日期 <b class="req">*</b></span><input :id="fid('ag-date')" type="date" v-model="form.doneDate" aria-required="true" :aria-invalid="err('date') ? 'true' : undefined" /><div v-if="err('date')" class="field-err" role="alert" data-record-error="date">{{ err('date') }}</div></label>
            <V1MdField :id="fid('ag-conclusion')" label="处理结论" v-model="form.conclusion" placeholder="明确了什么、谁来跟进" required ai="conclusion" :error="err('conclusion')" error-key="conclusion" @ai-click="(f) => $emit('ai-field', f)" />
          </div>
        </template>
      </section>

      <section class="dr-sect" data-task-rel>
        <div class="tl-head">
          <h3>进展 <b data-progress-count>{{ totalProgress }}</b></h3>
          <button type="button" class="btn tiny" data-rel-add="progress" :aria-expanded="progressOpen" @click="progressOpen = !progressOpen">＋ 记进展</button>
        </div>
        <form class="progress-form" data-rel-form v-show="progressOpen" @submit.prevent="stageProgressNow(false)">
          <p class="small muted">保存{{ label }}时会一并保存进展，无需先暂存。</p>
          <label class="field"><span>进展日期 <b class="req">*</b></span><input type="date" name="date" v-model="progressDate" required /></label>
          <V1MdField :id="fid(prefix + '-progress-body')" label="进展内容" v-model="progressBody" :rows="3" placeholder="记录最新进展、反馈或决定" required />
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
            <time>{{ fmtFull(p.date) }}</time>
            <div class="md-content" v-html="mdBlock(p.body, store.mentionNames)"></div>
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

      <section class="dr-sect" data-record-extras>
        <div class="tl-head">
          <h3>关联记录 <b data-rel-count>{{ relCount }}</b></h3>
          <button class="btn tiny" type="button" data-add-related :id="fid('ag-link-task')" :disabled="!id" :title="!id ? '请先保存记录后再添加关联' : ''" :aria-expanded="relOpen" @click="toggleRelPicker">＋ 关联记录</button>
        </div>
        <div data-record-relations>
          <div v-if="relOpen && id" class="rel-draft link-picker" style="margin-top:8px" data-rel-picker>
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
              <select v-model="relType" style="width:auto" aria-label="关联类型">
                <option value="related">其他相关</option>
                <option value="next">下一步</option>
                <option value="depends">前置依赖</option>
              </select>
            </div>
            <div v-for="g in visiblePickerGroups" :key="g.kind" class="pk-group" :data-pk-group="g.kind">
              <div class="pk-group-head"><span>{{ g.label }}</span><span>{{ g.items.length }}</span></div>
              <div
                v-for="c in g.shown"
                :key="c.key"
                class="pk-item"
                role="button"
                tabindex="0"
                :data-pk-key="c.key"
                @click="addLinkTo(c.key)"
                @keydown.enter.prevent="addLinkTo(c.key)"
                @keydown.space.prevent="addLinkTo(c.key)"
              >
                <span class="pk-main"><span class="pk-t">{{ c.title }}</span><span class="pk-m">{{ c.meta }}</span></span>
              </div>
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
          <div v-for="e in relRows" :key="e.from + e.to + e.type" class="rel-row" data-rel-row>
            <button type="button" class="record-jump" @click="jumpToPeer(e)">{{ peerTitleOf(e) }}</button>
            <span class="rel-tags">
              <span :class="relTagClass(e.type)">{{ relTypeLabel(e.type) }}</span>
              <button v-if="e.origin !== 'legacy'" type="button" class="rel-chip-x" aria-label="解除关联" :disabled="relBusy" @click="removeLink(e)">×</button>
            </span>
          </div>
        </div>
        <button v-if="task && id" type="button" :id="fid('tk-flow')" class="btn tiny ghost" @click="$emit('open-graph')">查看工作顺序</button>
      </section>

      <details v-if="task && id" class="record-owner" data-owner-block :open="ownerOpen" @toggle="ownerOpen = ($event.target as HTMLDetailsElement).open">
        <summary>归属风险项 · <b :id="fid('tk-risk-n')">{{ ownerRisks.length }}</b></summary>
        <div :id="fid('tk-risk-list')">
          <div v-for="r in ownerRisks" :key="r.id" class="fl-item" :data-risk="r.id" @click="emit('open-record', 'risk', r.id)">
            <span class="pill" :class="'st-' + r.status">{{ RISK_STATUS[r.status] || '待解决' }}</span>
            <span class="mini-title">{{ mdText(r.title || r.desc) }}</span>
            <span class="mini-note" :style="{ color: r.due && r.due < store.today && r.status === 'open' ? 'var(--danger)' : '' }">{{ r.due ? fmtFull(r.due) : '无限期' }}</span>
          </div>
        </div>
        <button class="btn tiny" type="button" :id="fid('tk-risk-add')" data-add-owner-risk @click="emit('open-record', 'risk', 0, { taskId: id, stageId: form.stageId, moduleId: form.moduleId })">新增归属风险项</button>
      </details>

      <div v-if="id" class="small muted" data-record-created>{{ createdText ? `创建于 ${createdText}` : '创建日期未知' }}</div>
    </div>

    <footer v-show="showFooter" class="dr-footer controls">
      <span class="small muted" data-ws-dirty-text style="margin-right:auto">{{ dirtyText }}</span>
      <button class="btn ghost" type="button" data-form-back @click="emit('request-close')">关闭</button>
      <button type="button" class="btn primary" :id="fid(prefix + '-save')" data-ws-save :data-testid="dtid('form-save-btn')" :disabled="saving" @click="save">{{ saving ? '保存中…' : (id ? '保存' : '创建') + label }}</button>
    </footer>

    <dialog ref="depDlgRef" class="board-dialog" :id="active ? 'dep-dialog' : undefined" :aria-labelledby="active ? 'dep-dialog-title' : undefined">
      <h2 :id="active ? 'dep-dialog-title' : undefined">以下前置依赖尚未完成</h2>
      <ul><li v-for="(l, i) in depLabels" :key="i">{{ l }}</li></ul>
      <div class="controls">
        <button type="button" class="btn" @click="depDlgRef?.close()">返回编辑</button>
        <button type="button" class="btn primary" @click="depDlgRef?.close(); depRetry?.()">仍然完成</button>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.rel-filter-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-bottom: 8px; }
.rel-filter-grid :deep(.field) { min-width: 0; }
.pk-group-head {
  display: flex; align-items: center; justify-content: space-between;
  margin: 10px 0 2px; font-size: 13px; font-weight: 600; color: var(--text-2, var(--muted));
}
.pk-more-btn { width: 100%; margin: 4px 0 8px; }
.pk-item { cursor: pointer; }
</style>
