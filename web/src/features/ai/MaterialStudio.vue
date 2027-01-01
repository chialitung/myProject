<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import MaterialVirtualRows from './MaterialVirtualRows.vue';
import ConfirmAnalysis from './ConfirmAnalysis.vue';
import ImportHistory from './ImportHistory.vue';
import { jobLabel, materialReviewStoragePrefix, isProgressClue, draftDiffersFromCandidate } from './materialDecision';
import { ApiError, apiClient } from '../../api/client';
import {
  applyMaterial,
  cancelAiJob,
  createMaterialJob,
  freshWorkspaceRevision,
  getAiJob,
  previewMaterialReview,
  recordMaterialDecisions,
  resumeAiJob,
} from '../../api/ai';
import type {
  AiJobData,
  ReviewLayer,
  MaterialApplyResponse,
  MaterialCandidate,
  MaterialEvidence,
  MaterialRelation,
  MaterialReviewItem,
  MaterialReviewRelation,
} from '../../api/ai';
import { UiBadge, UiButton, UiDrawer, UiEmptyState, UiTag } from '../../components/ui';
import { endAiBusy, startAiBusy, updateAiBusy } from '../../composables/aiBusyOverlay';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useWorkspaceStore } from '../../stores/workspace';
import { notifyRecordsChanged } from '../records/recordCache';
import MaterialOriginal from './MaterialOriginal.vue';
import MaterialDecisionCard from './MaterialDecisionCard.vue';
import MaterialDecisionDrawer from './MaterialDecisionDrawer.vue';
import {
  acceptedIdsFromDecisions,
  filterReviewCandidates,
  groupReviewCandidatesByOperation,
  OPERATION_LABELS,
  operationGroupKey,
  reviewType,
  loadLastMaterialReview,
  loadMaterialReviewState,
  mergeApplyResponses,
  previewMapById,
  restoreMaterialDraft,
  restoreReviewDecisions,
  saveMaterialReviewPointer,
  saveMaterialReviewState,
  unappliedAcceptedIds,
  withBatchDecision,
} from './materialDecision';
import type { DecisionFilter, OperationGroupKey, ReviewDecision } from './materialDecision';
import {
  buildApplyReceiptRows,
  candidateEvidenceList,
  createMaterialDraft,
  DOCUMENT_TYPE_OPTIONS,
  isRelationResult,
  kindLabel,
  materialStageStats,
  materialTokenUsage,
  materialTriageView,
  mergeMaterialCandidates,
  overridesForDraft,
  parseRelationEndpoint,
  pruneRelationIndices,
  relationEvidenceDisplay,
  relationSelectable,
  relationTypeLabel,
  selectedRelationObjects,
} from './materialLogic';
import type { MaterialDraft, MergeConflictField } from './materialLogic';
import { reasonLabel } from './reasonLabels';

const props = defineProps<{
  openRecord?: (kind: string, id: number) => void;
}>();

const workspace = useWorkspaceStore();
const drawerStack = useDrawerStack();
const router = useRouter();

const text = ref('');
const reading = ref(false);
const filename = ref('');
const composing = ref(true);
const reviewTypes = ['全部', '工作', '风险', '汇报', '沟通', '决策', '需求', '进展'] as const;
const importKinds = ['requirement', 'task', 'risk', 'agenda'];
const draftKey = () => 'tm2.importText.' + materialReviewStoragePrefix();
function rememberInput() {
  if (!composing.value) return;
  try { sessionStorage.setItem(draftKey(), JSON.stringify({ text: text.value, filename: filename.value })); }
  catch (err) { reportSaveError(err); }
}
function restoreInput() {
  try {
    const input = JSON.parse(sessionStorage.getItem(draftKey()) || '{}');
    text.value = input.text || '';
    filename.value = input.filename || '';
    loadedFile = filename.value ? { name: filename.value, text: text.value } : undefined;
  } catch { text.value = ''; filename.value = ''; loadedFile = undefined; }
}
function newImport(reuse = false) {
  stopPolling();
  saveReviewNow();
  resetReviewState();
  job.value = null;
  jobId.value = '';
  composing.value = true;
  studioError.value = '';
  aiStateError.value = null;
  meetingNotice.value = '';
  if (reuse) rememberInput();
  if (!reuse) {
    restoreInput();
    documentType.value = '';
    selectedKinds.value = [...importKinds];
    doInferRisk.value = false;
  }
}
let loadedFile: { name: string; text: string } | undefined;
type MeetingDraft = { text: string; filename: string };
const incoming = ref<MeetingDraft>();
const meetingError = ref('');
const meetingNotice = ref('');
const importBlocked = computed(() => reading.value || !!incoming.value || !!meetingError.value);
function restoreFailedSource() {
  const source = text.value;
  const name = filename.value;
  newImport(false);
  if (text.value.trim() && text.value !== source) {
    incoming.value = {text:source, filename:name};
    return;
  }
  text.value = source;
  filename.value = name;
  loadedFile = name ? {name, text:source} : undefined;
  rememberInput();
}
function finishHandoff() {
  incoming.value = undefined;
  meetingError.value = '';
  const { meeting, ...query } = router.currentRoute.value.query;
  if (meeting !== undefined) void router.replace({ query });
}
function useMeeting(action: 'append' | 'replace' | 'keep') {
  const input = incoming.value;
  if (action !== 'keep' && input) {
    const append = action === 'append' && !!text.value.trim();
    text.value = append ? text.value + '\n\n' + input.text : input.text;
    filename.value = append ? '' : input.filename;
    loadedFile = filename.value ? {name:filename.value, text:input.text} : undefined;
    rememberInput();
    meetingNotice.value = append ? '已追加到原草稿。' : '已填入正文，可编辑后再确认分析。';
  }
  finishHandoff();
}
async function loadMeetingDraft() {
  const id = router.currentRoute.value.query.meeting;
  if (id === undefined) return;
  const scope = draftKey();
  reading.value = true;
  meetingError.value = '';
  try {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/i.test(id)) throw Error('会议编号无效');
    const { data } = await apiClient.get<MeetingDraft>('/meetings/' + id + '/material');
    if (stopped) return;
    if (draftKey() !== scope) throw Error('运行环境已变化，请重新打开会议');
    if (!data.text?.trim()) throw Error('会议转录为空');
    if (text.value.includes(data.text)) {
      meetingNotice.value = '草稿已包含这份会议转录，未重复追加。';
      finishHandoff();
    } else {
      incoming.value = data;
      if (!text.value.trim()) useMeeting('replace');
    }
  } catch (err) {
    meetingError.value = err instanceof Error ? err.message : '读取会议转录失败';
  } finally { reading.value = false; }
}
let reviewQueue = Promise.resolve();

// Order rapid decisions without making navigation or a committed write wait on telemetry.
function recordChoice(ids: string[], decision: ReviewDecision | 'merged', mergedInto?: string) {
  const job = jobId.value;
  if (!job || !ids.length) return;
  const candidates = new Map(allCandidates.value.map(c => [c.candidate_id, c]));
  const items = ids.map(candidate_id => {
    const candidate = candidates.get(candidate_id);
    const edited = candidate && draftDiffersFromCandidate(candidate, drafts.value[candidate_id]);
    return {
      candidate_id, decision, ...(mergedInto ? { merged_into: mergedInto } : {}),
      ...(edited ? { reviewed_fields: overridesFor(candidate) } : {}),
    };
  });
  reviewQueue = reviewQueue.then(async () => {
    const response = await recordMaterialDecisions(job, items);
    if (response?.data?.recorded === false) throw new Error();
  }).catch(() => {
    if (jobId.value === job) saveErrorMessage.value = '审阅记录未能留档，请检查本地存储和服务连接';
  });
}
const sourceOpen = ref(false);
const selectedKinds = ref<string[]>([...importKinds]);
const layered = computed(() => job.value?.result?.pipeline_version === 'layered');
const analysis = computed(() => job.value?.result?.analysis);
const factMap = computed(() => new Map(analysis.value?.facts.map(f => [f.id, f])));
const sections = computed(() => {
  const topics = analysis.value?.topics ?? [];
  const byHeading = new Map<string, typeof topics>();
  for (const topic of topics) {
    const heading = topic.heading || '材料要点';
    if (!byHeading.has(heading)) byHeading.set(heading, []);
    byHeading.get(heading)?.push(topic);
  }
  return Array.from(byHeading.entries(), ([heading, rows]) => ({ heading, rows }));
});
function topicLabel(state: string, ids: string[]) {
  if (state === 'possible_answer') return '可能已答复';
  if (state === 'conflict') return '存在分歧';
  if (state === 'withdrawn') return '已撤销';
  if (state === 'pending') return '未完成';
  const roles = ids.map(id => factMap.value.get(id)?.role);
  for (const [role, label] of Object.entries({
    correction: '变更', action: '下一步', requirement: '需求', risk: '风险', agenda: '待议',
    decision: '决定', proposal: '建议', progress: '进展',
  })) if (roles.includes(role)) return label;
  return '背景';
}
const analysisEvidence = ref<MaterialEvidence | null>(null);
const layer = ref<ReviewLayer>('primary');
const layers = [
  { id: 'primary', label: '主清单' }, { id: 'reference', label: '备查' }, { id: 'isolated', label: '隔离' },
] as const;
const documentType = ref('');
const doInferRisk = ref(false);
const bootstrapError = ref('');

const jobId = ref('');
const job = ref<AiJobData | null>(null);
const starting = ref(false);
const polling = ref(false);
const studioError = ref('');
const aiStateError = ref<{ code: string; message: string } | null>(null);
const extraBudget = ref('0.5');
const resuming = ref(false);

const activeTab = ref<DecisionFilter>('pending');
const kindFilter = ref<typeof reviewTypes[number]>('全部');
const operationFilter = ref<OperationGroupKey | ''>('');
const searchQuery = ref('');
const decisions = ref<Record<string, ReviewDecision>>({});
const acceptedPreviews = ref<Record<string, string>>({});
const checkedIds = ref<string[]>([]);
const appliedIds = ref<string[]>([]);
const selectedRelationIndices = ref<number[]>([]);
const drafts = ref<Record<string, MaterialDraft>>({});
const mergedAwayIds = ref<string[]>([]);
const mergedLabels = ref<Record<string, string>>({});
const mergedEvidences = ref<Record<string, MaterialEvidence[]>>({});
const mergeConflicts = ref<Record<string, MergeConflictField[]>>({});
const initializedJobId = ref('');
const applyResult = ref<MaterialApplyResponse | null>(null);
const applying = ref(false);

const previewById = ref<Record<string, MaterialReviewItem>>({});
const previewRelations = ref<MaterialReviewRelation[]>([]);
const previewLoading = ref(false);
const previewError = ref('');

const detailOpen = ref(false);
const detailCandidateId = ref('');

const saveStatus = ref<'idle' | 'saving' | 'saved' | 'error'>('idle');
const lastSavedAt = ref('');
const saveErrorMessage = ref('');
const lastReviewPointer = ref<{ jobId: string; updatedAt: string } | null>(null);
const dismissedResumeBar = ref(false);
const resumingLast = ref(false);

const PREVIEW_REFRESH_DEBOUNCE_MS = 350;

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let saveTimer: ReturnType<typeof setTimeout> | null = null;
let previewSeq = 0;
let activeFullPreviewCount = 0;
let fullPreviewSeq = 0;
let hydrating = false;
let stopped = false;
const draftRevisions: Record<string, number> = {};
const lastAppliedPreviewSeq: Record<string, number> = {};
const singlePreviewTimers = new Map<string, ReturnType<typeof setTimeout>>();

const modules = computed(() => (workspace.modules.length ? workspace.modules : []));

const allCandidates = computed<MaterialCandidate[]>(() => {
  const j = job.value;
  if (!j) return [];
  const rejected = Array.isArray(j.result?.rejected_candidates) ? j.result.rejected_candidates : [];
  const map = new Map<string, MaterialCandidate>();
  for (const c of [...(j.candidates ?? []), ...rejected]) {
    if (c && c.candidate_id && !map.has(c.candidate_id)) map.set(c.candidate_id, c);
  }
  return Array.from(map.values()).filter((c) => !mergedAwayIds.value.includes(c.candidate_id));
});

function layerOf(c: MaterialCandidate): ReviewLayer {
  if (c.layer === 'isolated') return drafts.value[c.candidate_id]?.extra.corrected === true ? 'primary' : 'isolated';
  if (drafts.value[c.candidate_id]?.extra.promoted === true) return 'primary';
  if (previewById.value[c.candidate_id]?.match?.operation === 'duplicate') return 'reference';
  return c.layer ?? 'primary';
}
const layerCandidates = computed(() => allCandidates.value.filter(c => !layered.value || layerOf(c) === layer.value));
function switchLayer(id: ReviewLayer) {
  layer.value = id;
  checkedIds.value = [];
  clearReviewFilter();
}
function locateFact(id: string) {
  analysisEvidence.value = factMap.value.get(id)?.evidence ?? null;
  sourceOpen.value = true;
}
function readyToApply(id: string) {
  const item = previewById.value[id];
  return Boolean(item?.can_apply && (!layered.value || item.preview_token));
}
const groupCounts = computed(() => ({
  accepted: allCandidates.value.filter((c) => c.status === 'accepted').length,
  needs_review: allCandidates.value.filter((c) => c.status === 'needs_review').length,
  rejected: allCandidates.value.filter((c) => c.status === 'rejected').length,
}));

const acceptedIds = computed(() => acceptedIdsFromDecisions(decisions.value));
const selectedIds = computed(() => acceptedIds.value);
const pendingApplyIds = computed(() => unappliedAcceptedIds(decisions.value, appliedIds.value));

const operationCandidates = computed(() => layerCandidates.value.filter(c =>
  !operationFilter.value || operationGroupKey(c, previewById.value[c.candidate_id]) === operationFilter.value));
const typeCandidates = computed(() => operationCandidates.value.filter(c =>
  kindFilter.value === '全部' || reviewType(c, drafts.value[c.candidate_id]) === kindFilter.value));
const typeCounts = computed(() => {
  const counts: Record<string, number> = {};
  for (const c of operationCandidates.value) {
    if (activeTab.value !== 'all' && (decisions.value[c.candidate_id] ?? 'pending') !== activeTab.value) continue;
    const label = reviewType(c, drafts.value[c.candidate_id]);
    counts[label] = (counts[label] ?? 0) + 1;
    counts['全部'] = (counts['全部'] ?? 0) + 1;
  }
  return counts;
});

const decisionCounts = computed(() => {
  let pending = 0;
  let accepted = 0;
  let rejected = 0;
  for (const c of typeCandidates.value) {
    const d = decisions.value[c.candidate_id] ?? 'pending';
    if (d === 'accepted') accepted += 1;
    else if (d === 'rejected') rejected += 1;
    else pending += 1;
  }
  const visibleIds = new Set(typeCandidates.value.map((c) => c.candidate_id));
  return {
    pending,
    accepted,
    rejected,
    applied: appliedIds.value.filter((id) => visibleIds.has(id)).length,
  };
});

const activeJobStatus = computed(() => job.value?.status ?? '');
const isJobActive = computed(() => activeJobStatus.value === 'queued' || activeJobStatus.value === 'running' || activeJobStatus.value === 'pending');
const canPollStatus = computed(() => isJobActive.value);
let studioBusyToken: symbol | null = null;
function clearStudioBusy() {
  if (studioBusyToken !== null) {
    endAiBusy(studioBusyToken);
    studioBusyToken = null;
  }
}
watch([isJobActive, starting, () => job.value?.progress, () => job.value?.progress_message], ([active, submittingJob, progress, message]) => {
  if (!active) {
    clearStudioBusy();
    return;
  }
  const pct = progress != null ? `${Math.round(Number(progress) * 100)}%` : '';
  const detail = message ? [pct, message].filter(Boolean).join(' · ') : (pct || '正在提交整理任务');
  if (studioBusyToken === null) {
    studioBusyToken = startAiBusy({
      title: '正在提取项目材料',
      description: '模型正在分批识别任务、风险、决策与进展，完成后自动展示结果',
      detail,
    });
  } else {
    updateAiBusy(studioBusyToken, { detail });
  }
});

const sourceText = computed(() => job.value?.result?.text || text.value);


function evidencesForCandidate(cand: MaterialCandidate): MaterialEvidence[] {
  return mergedEvidences.value[cand.candidate_id] ?? candidateEvidenceList(cand);
}

const receiptRows = computed(() => (applyResult.value ? buildApplyReceiptRows(applyResult.value) : []));
const relationReceiptRows = computed(() => receiptRows.value.filter((r) => r.isRelation));
const relAppliedCount = computed(() => relationReceiptRows.value.filter((r) => r.status === 'applied').length);
const relFailedCount = computed(() => relationReceiptRows.value.filter((r) => r.status !== 'applied').length);
const failedResults = computed(() => (applyResult.value?.results ?? []).filter((r) => r.status !== 'applied'));
const hasFailedReceipt = computed(() => receiptRows.value.some((r) => r.status !== 'applied'));

const jobRelations = computed<MaterialRelation[]>(() => {
  const rels = job.value?.result?.relations;
  return Array.isArray(rels) ? rels : [];
});

type EnrichedRelation = MaterialReviewRelation;

const displayRelations = computed<EnrichedRelation[]>(() => jobRelations.value.map((rel, idx) => {
  const pr = previewRelations.value.find((p) => p.src === rel.src && p.dst === rel.dst && p.type === rel.type)
    ?? previewRelations.value[idx];
  return { ...rel, src_label: pr?.src_label, dst_label: pr?.dst_label, exists: pr?.exists };
}));

const effectiveSelectedRelationCount = computed(
  () => selectedRelationObjects(jobRelations.value, selectedRelationIndices.value, allCandidates.value, selectedIds.value).length,
);

const triageView = computed(() => materialTriageView(job.value));
const stageStats = computed(() => materialStageStats(job.value));
interface StageUse { purpose: string; status: string; calls: number; tokens: number; yuan: number; model: string }
const usageRows = computed(() => (job.value?.result?.stats?.usage as StageUse[] | undefined) ?? []);
function stageName(key: string) {
  const labels: Record<string, string> = {
    facts: '读取事实', gap: '补漏', outline: '全文议题', group: '归组与补字段', check: '复核', links: '关联建议', infer: '风险预判',
  };
  return (labels[key.split('_')[1]] ?? key) + (key.endsWith('_repair') ? '重试' : '');
}
const tokenUsage = computed(() => materialTokenUsage(job.value));
const showSkipSummary = computed(() => {
  const st = activeJobStatus.value;
  const finished = st === 'succeeded' || st === 'done';
  return Boolean(finished && triageView.value.hasTriage && !triageView.value.extractEnabled);
});

const visibleCandidates = computed(() => filterReviewCandidates({
  candidates: typeCandidates.value,
  decisions: decisions.value,
  decisionFilter: activeTab.value,
  query: searchQuery.value,
  drafts: drafts.value,
  previewMap: previewById.value,
}));

const virtualRows = computed(() => {
  const items = groupReviewCandidatesByOperation(visibleCandidates.value, previewById.value).flatMap(group => group.items);
  const rows = [];
  for (let i = 0; i < items.length; i += 2) {
    const pair = items.slice(i, i + 2);
    rows.push({ key: JSON.stringify(pair.map(c => c.candidate_id)), items: pair });
  }
  return rows;
});

const candidateScrollRef = ref<HTMLElement | null>(null);
const checkedSet = computed(() => new Set(checkedIds.value));
const appliedSet = computed(() => new Set(appliedIds.value));
const allVisibleChecked = computed(() => visibleCandidates.value.length > 0 && visibleCandidates.value.every((c) => checkedSet.value.has(c.candidate_id)));
const someVisibleChecked = computed(() => !allVisibleChecked.value && visibleCandidates.value.some((c) => checkedSet.value.has(c.candidate_id)));

const saveStatusText = computed(() => {
  if (saveStatus.value === 'saving') return '自动保存中…';
  if (saveStatus.value === 'error') return '自动保存失败';
  if (saveStatus.value === 'saved') return '已自动保存';
  return '本地自动保存';
});

const showResumeBar = computed(() => Boolean(
  lastReviewPointer.value
  && !dismissedResumeBar.value
  && lastReviewPointer.value.jobId !== jobId.value,
));

const resumeTimeText = computed(() => {
  const raw = lastReviewPointer.value?.updatedAt;
  if (!raw) return '';
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString();
});

const detailCandidate = computed(() => allCandidates.value.find((c) => c.candidate_id === detailCandidateId.value) ?? null);
const detailDraft = computed(() => (detailCandidate.value ? drafts.value[detailCandidate.value.candidate_id] ?? null : null));
const detailPreview = computed(() => (detailCandidate.value ? previewById.value[detailCandidate.value.candidate_id] ?? null : null));
const detailDecision = computed<ReviewDecision>(() => (detailCandidate.value ? decisions.value[detailCandidate.value.candidate_id] ?? 'pending' : 'pending'));
const detailEvidences = computed(() => (detailCandidate.value ? evidencesForCandidate(detailCandidate.value) : []));
const detailReasons = computed(() => (detailCandidate.value ? reasonText(detailCandidate.value) : []));
const detailClusterCount = computed(() => (detailCandidate.value ? clusterMembers(detailCandidate.value).length : 0));
const detailMergeConflicts = computed(() => (detailCandidate.value ? mergeConflicts.value[detailCandidate.value.candidate_id] ?? [] : []));

const requesterOptions = computed(() =>
  Array.from(new Set(workspace.stakeholders.filter((s) => s.enabled !== 0 && s.enabled !== false).map((s) => s.name).filter(Boolean))).sort(),
);

watch([activeTab, kindFilter, operationFilter, searchQuery], () => {
  if (candidateScrollRef.value) candidateScrollRef.value.scrollTop = 0;
});

watch(
  [decisions, drafts, checkedIds, selectedRelationIndices, mergedAwayIds, mergedLabels, mergedEvidences, mergeConflicts, appliedIds, applyResult],
  () => {
    if (hydrating || !jobId.value || initializedJobId.value !== jobId.value) return;
    saveStatus.value = 'saving';
    if (saveTimer) clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      saveTimer = null;
      saveReviewNow();
    }, 180);
  },
  { deep: true },
);

function toggleKind(kind: string, checked: boolean) {
  if (checked) {
    if (!selectedKinds.value.includes(kind)) selectedKinds.value = [...selectedKinds.value, kind];
  } else {
    selectedKinds.value = selectedKinds.value.filter((k) => k !== kind);
  }
}

function stopPolling() {
  polling.value = false;
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function clearSinglePreviewTimers() {
  for (const timer of singlePreviewTimers.values()) clearTimeout(timer);
  singlePreviewTimers.clear();
}

function previewRelationKey(rel: MaterialReviewRelation): string {
  return `${rel.src ?? ''}|${rel.dst ?? ''}|${rel.type ?? ''}`;
}

function mergePreviewItems(items: MaterialReviewItem[], targetJobId: string, seq: number, startRevisions: Record<string, number>): number {
  if (stopped || jobId.value !== targetJobId) return 0;
  const next = { ...previewById.value };
  let applied = 0;
  for (const item of items ?? []) {
    const cid = item?.candidate_id;
    if (!cid) continue;
    const currentRev = draftRevisions[cid] ?? 0;
    if (currentRev !== (startRevisions[cid] ?? 0)) continue;
    if (seq < (lastAppliedPreviewSeq[cid] ?? 0)) continue;
    if (layered.value && decisions.value[cid] === 'accepted' && !appliedSet.value.has(cid)
        && (!item.preview_token || acceptedPreviews.value[cid] !== item.preview_token)) {
      setDecision(cid, 'pending');
      previewError.value = '上次确认的内容已变化，请重新核对后采纳。';
    }
    next[cid] = item;
    lastAppliedPreviewSeq[cid] = seq;
    applied += 1;
  }
  previewById.value = next;
  return applied;
}

function mergePreviewRelations(relations: MaterialReviewRelation[]) {
  if (!Array.isArray(relations) || !relations.length) return;
  const map = new Map<string, MaterialReviewRelation>();
  for (const rel of previewRelations.value) map.set(previewRelationKey(rel), rel);
  for (const rel of relations) if (rel) map.set(previewRelationKey(rel), rel);
  previewRelations.value = Array.from(map.values());
}

async function loadReviewPreview(targetJobId = jobId.value) {
  if (!targetJobId) return;
  const seq = ++previewSeq;
  const fullSeq = ++fullPreviewSeq;
  const startRevisions = { ...draftRevisions };
  activeFullPreviewCount += 1;
  previewLoading.value = true;
  previewError.value = '';
  try {
    const res = await previewMaterialReview({
      job_id: targetJobId,
      ...(layered.value || allCandidates.value.some(c => draftDiffersFromCandidate(c, drafts.value[c.candidate_id]))
        ? { selected: allCandidates.value.map(c => ({
        candidate_id: c.candidate_id, overrides: overridesFor(c),
      })) } : {}),
    });
    if (stopped || jobId.value !== targetJobId) return;
    const items = Array.isArray(res.data?.items) ? res.data.items : [];
    mergePreviewItems(items, targetJobId, seq, startRevisions);
    mergePreviewRelations(Array.isArray(res.data?.relations) ? res.data.relations : []);
  } catch (err) {
    if (!stopped && jobId.value === targetJobId && fullSeq === fullPreviewSeq) {
      previewError.value = err instanceof Error ? err.message : '加载审阅预览失败';
    }
  } finally {
    activeFullPreviewCount = Math.max(0, activeFullPreviewCount - 1);
    previewLoading.value = activeFullPreviewCount > 0;
  }
}

async function requestSinglePreview(cid: string) {
  const targetJobId = jobId.value;
  const cand = allCandidates.value.find((c) => c.candidate_id === cid);
  if (!targetJobId || !cand || stopped) return;
  const seq = ++previewSeq;
  const startRevisions = { ...draftRevisions };
  try {
    const res = await previewMaterialReview({
      job_id: targetJobId,
      selected: [{ candidate_id: cid, overrides: overridesFor(cand) }],
    });
    if (stopped || jobId.value !== targetJobId) return;
    const items = Array.isArray(res.data?.items) ? res.data.items : [];
    const applied = mergePreviewItems(items, targetJobId, seq, startRevisions);
    if (applied > 0) mergePreviewRelations(Array.isArray(res.data?.relations) ? res.data.relations : []);
  } catch {
    if (layered.value && jobId.value === targetJobId) {
      previewError.value = '预览未更新，请重新加载后再采纳。';
    }
  }
}

function scheduleSinglePreview(cid: string) {
  if (!jobId.value || stopped) return;
  const prevTimer = singlePreviewTimers.get(cid);
  if (prevTimer) clearTimeout(prevTimer);
  singlePreviewTimers.set(cid, setTimeout(() => {
    singlePreviewTimers.delete(cid);
    void requestSinglePreview(cid);
  }, PREVIEW_REFRESH_DEBOUNCE_MS));
}

function bumpDraftRevision(cid: string) {
  draftRevisions[cid] = (draftRevisions[cid] ?? 0) + 1;
}

function resetReviewState() {
  clearSinglePreviewTimers();
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
  for (const k of Object.keys(draftRevisions)) delete draftRevisions[k];
  for (const k of Object.keys(lastAppliedPreviewSeq)) delete lastAppliedPreviewSeq[k];
  decisions.value = {};
  acceptedPreviews.value = {};
  checkedIds.value = [];
  appliedIds.value = [];
  selectedRelationIndices.value = [];
  drafts.value = {};
  analysisEvidence.value = null;
  mergedAwayIds.value = [];
  mergedLabels.value = {};
  mergedEvidences.value = {};
  mergeConflicts.value = {};
  applyResult.value = null;
  previewById.value = {};
  previewRelations.value = [];
  previewError.value = '';
  sourceOpen.value = false;
  detailOpen.value = false;
  detailCandidateId.value = '';
  initializedJobId.value = '';
  saveStatus.value = 'idle';
  saveErrorMessage.value = '';
}

function initializeCandidates(j: AiJobData) {
  layer.value = 'primary';
  analysisEvidence.value = null;
  if (initializedJobId.value === j.job_id) return;
  hydrating = true;
  initializedJobId.value = j.job_id;
  const rejected = Array.isArray(j.result?.rejected_candidates) ? j.result.rejected_candidates : [];
  const rawAll: MaterialCandidate[] = [];
  const seen = new Set<string>();
  for (const c of [...(j.candidates ?? []), ...rejected]) {
    if (c?.candidate_id && !seen.has(c.candidate_id)) {
      seen.add(c.candidate_id);
      rawAll.push(c);
    }
  }
  const saved = loadMaterialReviewState(j.job_id);

  mergedAwayIds.value = (saved?.mergedAwayIds ?? []).filter((id) => rawAll.some((c) => c.candidate_id === id));
  const away = new Set(mergedAwayIds.value);
  const visibleRaw = rawAll.filter((c) => !away.has(c.candidate_id));

  const nextDrafts: Record<string, MaterialDraft> = {};
  for (const c of rawAll) {
    const prior = saved?.drafts?.[c.candidate_id];
    const draft = restoreMaterialDraft(c, prior);
    if (!prior && !c.layer && !c.change_type && c.kind !== 'requirement' && isProgressClue(c)) {
      draft.extra = {
        operation: 'update',
        progress_note: c.data?.progress_note ?? (c.evidence_quote || draft.description),
        progress_date: c.data?.progress_date ?? '',
      };
    }
    nextDrafts[c.candidate_id] = draft;
  }
  drafts.value = nextDrafts;
  decisions.value = restoreReviewDecisions(rawAll, saved?.decisions);
  acceptedPreviews.value = { ...saved?.acceptedPreviews };
  checkedIds.value = (saved?.checkedIds ?? []).filter((id) => visibleRaw.some((c) => c.candidate_id === id));
  appliedIds.value = [...new Set([...(saved?.appliedIds ?? []), ...(j.applied_ids ?? [])])].filter((id) => rawAll.some((c) => c.candidate_id === id));
  for (const id of appliedIds.value) {
    decisions.value[id] = saved?.decisions?.[id] === 'rejected' ? 'rejected' : 'accepted';
  }
  selectedRelationIndices.value = [...(saved?.selectedRelationIndices ?? [])];
  mergedLabels.value = { ...(saved?.mergedLabels ?? {}) };
  mergedEvidences.value = { ...(saved?.mergedEvidences ?? {}) };
  mergeConflicts.value = { ...(saved?.mergedConflicts ?? {}) };
  applyResult.value = saved?.applyResult ?? null;
  activeTab.value = 'pending';
  kindFilter.value = '全部';
  operationFilter.value = '';
  searchQuery.value = '';
  if (saved?.applyResult || saved?.decisions) {
    saveStatus.value = 'saved';
    lastSavedAt.value = saved.updatedAt;
  }
  void nextTick(() => {
    hydrating = false;
    if (jobId.value === j.job_id && !stopped) saveReviewNow();
  });
}

async function pollJob() {
  if (!jobId.value || stopped) return;
  polling.value = true;
  const requested = jobId.value;
  try {
    const res = await getAiJob(requested, layered.value);
    if (stopped || requested !== jobId.value) return;
    job.value = res.data;
    if (res.data.status === 'succeeded' || res.data.status === 'done') {
      initializeCandidates(res.data);
      stopPolling();
      void loadReviewPreview(res.data.job_id);
    } else if (!canPollStatus.value && res.data.status !== 'queued' && res.data.status !== 'running') {
      stopPolling();
    }
  } catch (err) {
    if (stopped || requested !== jobId.value) return;
    studioError.value = err instanceof Error ? err.message : '任务查询失败';
    stopPolling();
  }
  if (polling.value && !stopped) {
    pollTimer = setTimeout(() => { void pollJob(); }, 800);
  }
}

async function startJob(forceOverride?: boolean) {
  const content = text.value.trim();
  if (!content || starting.value || importBlocked.value) return;
  if (!selectedKinds.value.length) {
    studioError.value = '请至少选择一种候选类型';
    return;
  }
  studioError.value = '';
  aiStateError.value = null;
  starting.value = true;
  try {
    const res = await createMaterialJob({
      text: content,
      ...(loadedFile?.text === text.value ? { filename: loadedFile.name } : {}),
      kinds: selectedKinds.value.length < 4 ? [...selectedKinds.value] : null,
      allow_external: true,
      extraction_mode: 'balanced',
      document_type: documentType.value || null,
      force_extract: Boolean(forceOverride),
      do_infer_risk: doInferRisk.value,
    });
    if (saveTimer && jobId.value && initializedJobId.value === jobId.value) {
      clearTimeout(saveTimer);
      saveTimer = null;
      saveReviewNow();
    }
    stopPolling();
    resetReviewState();
    jobId.value = res.data.job_id;
    job.value = null;
    if (stopped) return;
    composing.value = false;
    try { sessionStorage.removeItem(draftKey()); } catch { /* optional tab storage */ }
    saveLastReviewPointerFor(jobId.value);
    void pollJob();
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 'ai_not_configured' || err.code === 'external_consent_required') {
        aiStateError.value = { code: err.code, message: err.message };
      } else {
        studioError.value = err.message;
      }
    } else {
      studioError.value = err instanceof Error ? err.message : '创建整理任务失败';
    }
  } finally {
    starting.value = false;
  }
}

async function resumeLastReview(id?: string) {
  const ptr = id ? { jobId: id } : lastReviewPointer.value;
  if (!ptr || resumingLast.value) return;
  resumingLast.value = true;
  studioError.value = '';
  stopPolling();
  try {
    const res = await getAiJob(ptr.jobId);
    if (stopped) return;
    resetReviewState();
    jobId.value = ptr.jobId;
    job.value = res.data;
    composing.value = false;
    text.value = res.data.result?.text || res.data.source_text || '';
    filename.value = '';
    loadedFile = undefined;
    saveLastReviewPointerFor(ptr.jobId);
    const finished = res.data.status === 'succeeded' || res.data.status === 'done';
    if (finished || (Array.isArray(res.data.candidates) && res.data.candidates.length > 0)) {
      initializeCandidates(res.data);
      void loadReviewPreview(res.data.job_id);
      if (!finished && isJobActive.value) void pollJob();
    } else if (isJobActive.value) {
      void pollJob();
    }
  } catch (err) {
    studioError.value = err instanceof Error ? `恢复上次审阅失败：${err.message}` : '恢复上次审阅失败';
  } finally {
    resumingLast.value = false;
  }
}

async function onCancelJob() {
  if (!jobId.value) return;
  try {
    const res = await cancelAiJob(jobId.value);
    job.value = res.data;
    stopPolling();
  } catch (err) {
    studioError.value = err instanceof Error ? err.message : '取消失败';
  }
}

async function onResumeJob() {
  if (!jobId.value || resuming.value) return;
  resuming.value = true;
  try {
    const cost = Number(extraBudget.value) || 0;
    const res = await resumeAiJob(jobId.value, { extra_budget_yuan: cost, extra_cost_yuan: cost });
    job.value = res.data;
    void pollJob();
  } catch (err) {
    studioError.value = err instanceof Error ? err.message : '恢复任务失败';
  } finally {
    resuming.value = false;
  }
}

async function onFileChange(ev: Event) {
  const inputEl = ev.target as HTMLInputElement;
  const file = inputEl.files?.[0];
  if (!file) return;
  inputEl.value = '';
  reading.value = true;
  studioError.value = '';
  try {
    const { readMaterialFile } = await import('./materialFile');
    const content = await readMaterialFile(file);
    if (stopped) return;
    text.value = content;
    meetingNotice.value = '';
    filename.value = file.name;
    loadedFile = { name: file.name, text: content };
    rememberInput();
  } catch (err) {
    studioError.value = err instanceof Error ? err.message : '本地文件读取失败';
  } finally { reading.value = false; }
}

function reportSaveError(err: unknown) {
  saveStatus.value = 'error';
  if (!saveErrorMessage.value) {
    saveErrorMessage.value = `本地自动保存失败，离开前请及时处理：${err instanceof Error ? err.message : '存储空间不足或不可用'}`;
  }
}

function saveLastReviewPointerFor(targetJobId: string) {
  try {
    const ptr = saveMaterialReviewPointer(targetJobId);
    lastReviewPointer.value = ptr;
  } catch (err) {
    reportSaveError(err);
  }
}

function saveReviewNow() {
  if (!jobId.value || initializedJobId.value !== jobId.value) return;
  const updatedAt = new Date().toISOString();
  try {
    saveMaterialReviewState({
      jobId: jobId.value,
      decisions: decisions.value,
      ...(layered.value ? { acceptedPreviews: acceptedPreviews.value } : {}),
      drafts: drafts.value,
      checkedIds: checkedIds.value,
      selectedRelationIndices: selectedRelationIndices.value,
      mergedAwayIds: mergedAwayIds.value,
      mergedLabels: mergedLabels.value,
      mergedEvidences: mergedEvidences.value,
      mergedConflicts: mergeConflicts.value,
      appliedIds: appliedIds.value,
      applyResult: applyResult.value,
      updatedAt,
    });
    saveStatus.value = 'saved';
    lastSavedAt.value = updatedAt;
    lastReviewPointer.value = { jobId: jobId.value, updatedAt };
  } catch (err) {
    reportSaveError(err);
  }
}

function isRelationSelectableForSelection(rel: MaterialRelation) {
  return relationSelectable(rel, allCandidates.value, selectedIds.value);
}

function pruneSelectedRelations() {
  selectedRelationIndices.value = pruneRelationIndices(
    jobRelations.value,
    selectedRelationIndices.value,
    allCandidates.value,
    selectedIds.value,
  );
}

function setDecision(cid: string, value: ReviewDecision) {
  if (appliedSet.value.has(cid)) {
    if (value === 'pending' || value === decisions.value[cid]) return;
    recordChoice([cid], value);
    decisions.value = { ...decisions.value, [cid]: value };
    pruneSelectedRelations();
    return;
  }
  if ((layered.value || drafts.value[cid]?.extra.progress_note != null) && value === 'accepted' && !readyToApply(cid)) {
    const c = allCandidates.value.find(item => item.candidate_id === cid);
    if (c) openDetail(c);
    return;
  }
  if (layered.value && value === 'accepted') acceptedPreviews.value[cid] = previewById.value[cid].preview_token!;
  else delete acceptedPreviews.value[cid];
  if (decisions.value[cid] !== value) recordChoice([cid], value);
  const next = { ...decisions.value, [cid]: value };
  decisions.value = next;
  pruneSelectedRelations();
}

function setBatchDecisions(cids: string[], value: ReviewDecision) {
  const ids = cids.filter((id) => {
    if (appliedSet.value.has(id)) return false;
    if (!layered.value) return value !== 'accepted' || drafts.value[id]?.extra.progress_note == null || readyToApply(id);
    const c = visibleCandidates.value.find(candidate => candidate.candidate_id === id);
    if (!c || layerOf(c) !== 'primary') return false;
    const p = previewById.value[id];
    return value !== 'accepted' || (c.layer === 'primary' && c.status === 'accepted'
      && c.origin !== 'inferred' && p?.operation === 'create' && !p.duplicates.length && readyToApply(id));
  });
  if (layered.value) {
    for (const id of ids) {
      if (value === 'accepted') acceptedPreviews.value[id] = previewById.value[id].preview_token!;
      else delete acceptedPreviews.value[id];
    }
  }
  recordChoice(ids.filter(id => decisions.value[id] !== value), value);
  decisions.value = withBatchDecision(decisions.value, ids, value);
  pruneSelectedRelations();
}

function toggleCheck(cid: string, checked: boolean) {
  if (checked) {
    if (!checkedIds.value.includes(cid)) checkedIds.value = [...checkedIds.value, cid];
  } else {
    checkedIds.value = checkedIds.value.filter((id) => id !== cid);
  }
}

function setBatchChecked(items: MaterialCandidate[], checked: boolean) {
  const next = new Set(checkedIds.value);
  for (const c of items) {
    if (checked) next.add(c.candidate_id);
    else next.delete(c.candidate_id);
  }
  checkedIds.value = Array.from(next);
}

function setBatchDecisionForChecked(value: ReviewDecision) {
  setBatchDecisions(checkedIds.value, value);
}

function clearReviewFilter() {
  activeTab.value = 'pending';
  kindFilter.value = '全部';
  operationFilter.value = '';
  searchQuery.value = '';
}

function isRelationSelected(idx: number): boolean {
  return selectedRelationIndices.value.includes(idx);
}

function isRelationDisabled(rel: MaterialRelation): boolean {
  return !isRelationSelectableForSelection(rel).selectable;
}

function relationDisabledReason(rel: MaterialRelation): string {
  const info = isRelationSelectableForSelection(rel);
  if (info.reason === '需先勾选两端候选') return '需先采纳关系两端的候选';
  return info.reason;
}

function toggleRelation(idx: number, checked: boolean) {
  const rel = jobRelations.value[idx];
  if (!rel) return;
  if (checked && isRelationDisabled(rel)) return;
  if (checked) {
    if (!selectedRelationIndices.value.includes(idx)) selectedRelationIndices.value = [...selectedRelationIndices.value, idx];
  } else {
    selectedRelationIndices.value = selectedRelationIndices.value.filter((i) => i !== idx);
  }
}

function relationEndpointText(ref: unknown, fallbackLabel?: string): string {
  return fallbackLabel || parseRelationEndpoint(ref, allCandidates.value).label;
}

function relationEvidenceView(rel: MaterialRelation) {
  return relationEvidenceDisplay(rel, allCandidates.value);
}

function updateDraft(cid: string, patch: Partial<MaterialDraft>) {
  const current = drafts.value[cid];
  if (!current || appliedSet.value.has(cid)) return;
  if (!layered.value && (patch.extra?.progress_note != null || current.extra.progress_note != null)) {
    delete previewById.value[cid];
    setDecision(cid, 'pending');
  }
  drafts.value = { ...drafts.value, [cid]: { ...current, ...patch, extra: { ...(current.extra ?? {}), ...(patch.extra ?? {}) } } };
  if (layered.value) {
    const previous = previewById.value[cid];
    if (previous) previewById.value[cid] = { ...previous, preview_token: undefined, can_apply: false };
    setDecision(cid, 'pending');
    if (patch.extra?.promoted !== undefined) switchLayer(patch.extra.promoted ? 'primary' : 'reference');
    if (patch.extra?.corrected !== undefined) switchLayer(patch.extra.corrected ? 'primary' : 'isolated');
  }
  bumpDraftRevision(cid);
  scheduleSinglePreview(cid);
}

function openDetail(cand: MaterialCandidate) {
  detailCandidateId.value = cand.candidate_id;
  detailOpen.value = true;
}

function reasonText(cand: MaterialCandidate): string[] {
  const reasons = Array.isArray(cand.reasons) ? cand.reasons : [];
  const byCode = new Map(reasons.map((r) => [r.code, r.message]));
  const codes = cand.reason_codes?.length ? cand.reason_codes : reasons.map((r) => r.code);
  return codes.map((code) => reasonLabel(code, byCode.get(code)));
}

function clusterMembers(cand: MaterialCandidate): MaterialCandidate[] {
  if (!cand.cluster_id) return [];
  return allCandidates.value.filter((c) => c.cluster_id === cand.cluster_id);
}

function setDraftConflictValue(d: MaterialDraft, field: string, value: string) {
  if (field === 'owner') d.owner = value;
  else if (field === 'due_date') d.due_date = value;
  else if (field === 'status') d.status = value;
  else if (field === 'requester') d.requester = value;
  else if (field === 'proposed_at') d.proposed_at = value;
  else if (field === 'review_date') d.review_date = value;
  else if (field === 'agenda_type') d.agenda_type = value;
  else if (field === 'target_requirement_id') d.target_requirement_id = value;
  else d.extra[field] = value;
}

function mergeCluster(cand: MaterialCandidate) {
  const members = clusterMembers(cand);
  if (members.length < 2) return;
  const primary = members.find((m) => m.status === 'accepted' && acceptedIds.value.includes(m.candidate_id))
    ?? members.find((m) => m.status === 'accepted')
    ?? members[0];
  const ids = members.map((m) => m.candidate_id);
  const merged = mergeMaterialCandidates(members, primary.candidate_id, ids);
  const prevDraft = drafts.value[primary.candidate_id] ?? createMaterialDraft(primary);
  const nextDraft: MaterialDraft = {
    ...prevDraft,
    extra: { ...prevDraft.extra },
    title: String(merged.overrides.title ?? prevDraft.title),
    description: String(merged.overrides.statement ?? merged.overrides.detail ?? merged.overrides.desc ?? prevDraft.description),
  };
  if (Array.isArray(merged.overrides.acceptance_criteria)) {
    nextDraft.acceptance_criteria = merged.overrides.acceptance_criteria.map((v) => String(v)).join('\n');
  }
  for (const conflict of merged.conflicts) setDraftConflictValue(nextDraft, conflict.field, '');
  drafts.value = { ...drafts.value, [primary.candidate_id]: nextDraft };
  mergedEvidences.value = { ...mergedEvidences.value, [primary.candidate_id]: merged.evidences };
  const nextConflicts = { ...mergeConflicts.value };
  if (merged.conflicts.length) nextConflicts[primary.candidate_id] = merged.conflicts;
  else delete nextConflicts[primary.candidate_id];
  for (const rid of merged.removedIds) delete nextConflicts[rid];
  mergeConflicts.value = nextConflicts;
  for (const m of members) bumpDraftRevision(m.candidate_id);
  for (const rid of merged.removedIds) {
    const timer = singlePreviewTimers.get(rid);
    if (timer) {
      clearTimeout(timer);
      singlePreviewTimers.delete(rid);
    }
  }
  mergedAwayIds.value = [...mergedAwayIds.value, ...merged.removedIds.filter((id) => !mergedAwayIds.value.includes(id))];
  mergedLabels.value = { ...mergedLabels.value, [primary.candidate_id]: `已合并 ${members.length} 项 · ${merged.evidences.length} 处证据` };
  checkedIds.value = checkedIds.value.filter((id) => !merged.removedIds.includes(id));
  const nextDecisions = { ...decisions.value };
  for (const rid of merged.removedIds) delete nextDecisions[rid];
  recordChoice(merged.removedIds, 'merged', primary.candidate_id);
  decisions.value = nextDecisions;
  pruneSelectedRelations();
  detailCandidateId.value = primary.candidate_id;
  scheduleSinglePreview(primary.candidate_id);
}

function onMergeConflictPick(cand: MaterialCandidate, field: string, value: string) {
  if (!value) return;
  const d = drafts.value[cand.candidate_id];
  if (!d) return;
  const nextDraft: MaterialDraft = { ...d, extra: { ...d.extra } };
  setDraftConflictValue(nextDraft, field, value);
  drafts.value = { ...drafts.value, [cand.candidate_id]: nextDraft };
  const rest = (mergeConflicts.value[cand.candidate_id] ?? []).filter((c) => c.field !== field);
  const next = { ...mergeConflicts.value };
  if (rest.length) next[cand.candidate_id] = rest;
  else delete next[cand.candidate_id];
  mergeConflicts.value = next;
  bumpDraftRevision(cand.candidate_id);
  scheduleSinglePreview(cand.candidate_id);
}

function overridesFor(cand: MaterialCandidate): Record<string, unknown> {
  const d = drafts.value[cand.candidate_id] ?? createMaterialDraft(cand);
  const next = overridesForDraft(cand, d);
  if (!layered.value && !cand.change_type) return next;
  if (cand.layer === 'isolated' && d.extra.corrected) return next;
  const base = overridesForDraft(cand, createMaterialDraft(cand));
  const changes: Record<string, unknown> = {};
  for (const key of new Set([...Object.keys(next), ...Object.keys(base)])) {
    if (JSON.stringify(next[key]) !== JSON.stringify(base[key])) changes[key] = next[key] ?? null;
  }
  return changes;
}

async function onApply() {
  if (!jobId.value || applying.value || pendingApplyIds.value.length === 0) return;
  applying.value = true;
  studioError.value = '';
  try {
    const targetIds = pendingApplyIds.value;
    if (targetIds.some(id => drafts.value[id]?.extra.progress_note != null && !readyToApply(id))) {
      throw new Error('请先核对追加进展的目标和正文');
    }
    if (layered.value && !targetIds.every(id => readyToApply(id) && acceptedPreviews.value[id] === previewById.value[id]?.preview_token)) {
      await loadReviewPreview();
      throw new Error('已刷新预览，请核对变更后再次提交');
    }
    const selected = targetIds
      .map((cid) => allCandidates.value.find((c) => c.candidate_id === cid))
      .filter((c): c is MaterialCandidate => Boolean(c))
      .map((cand) => ({ candidate_id: cand.candidate_id, overrides: overridesFor(cand),
        ...(mergedLabels.value[cand.candidate_id] ? { review_merged: true } : {}),
        ...(layered.value ? { preview_token: acceptedPreviews.value[cand.candidate_id] } : {}) }));
    const relations = selectedRelationObjects(
      jobRelations.value, selectedRelationIndices.value, allCandidates.value, selectedIds.value,
    );
    const rev = await freshWorkspaceRevision();
    if (layered.value && selected.some(item => item.preview_token !== acceptedPreviews.value[item.candidate_id])) {
      throw new Error('提交前内容已变更，请重新预览');
    }
    const res = await applyMaterial(
      { job_id: jobId.value, selected, relations },
      rev,
    );
    applyResult.value = mergeApplyResponses(applyResult.value, res.data);
    notifyRecordsChanged({ workspaceRevision: res.revision ?? rev });
    const newlyApplied = (res.data.results ?? [])
      .filter((r) => r.status === 'applied' && r.candidate_id && !isRelationResult(r))
      .map((r) => String(r.candidate_id));
    appliedIds.value = Array.from(new Set([...appliedIds.value, ...newlyApplied]));
    const relResults = Array.isArray(res.data.relation_results) ? res.data.relation_results : (res.data.relations ?? []);
    const appliedRelKeys = new Set(
      relResults
        .filter((r) => r.status === 'applied')
        .map((r) => `${r.submitted_src ?? r.src ?? ''}|${r.submitted_dst ?? r.dst ?? ''}|${r.type ?? ''}`),
    );
    const remainingRelIdx = selectedRelationIndices.value.filter((idx) => {
      const rel = jobRelations.value[idx];
      return Boolean(rel) && !appliedRelKeys.has(`${rel.src ?? ''}|${rel.dst ?? ''}|${rel.type ?? ''}`);
    });
    selectedRelationIndices.value = pruneRelationIndices(
      jobRelations.value, remainingRelIdx, allCandidates.value, selectedIds.value,
    );
    saveReviewNow();
  } catch (err) {
    if (layered.value) {
      for (const cid of pendingApplyIds.value) setDecision(cid, 'pending');
      await loadReviewPreview();
    }
    studioError.value = err instanceof Error ? `${err.message}（草稿已保留，可重试）` : '写入失败，草稿已保留，可重试';
  } finally {
    applying.value = false;
  }
}

function openCreatedRecord(kind: string | undefined, id: number | undefined) {
  if (!kind || id === undefined) return;
  if (props.openRecord) {
    props.openRecord(kind, id);
    return;
  }
  void drawerStack.push(`${kind}:${id}`);
}

function openRequirementRecord(id: string) {
  void router?.push({ path: '/requirements', query: { req_id: id } });
}


function onDetailConflictPick(field: string, value: string) {
  if (detailCandidate.value) onMergeConflictPick(detailCandidate.value, field, value);
}

onMounted(async () => {
  restoreInput();
  void loadMeetingDraft();
  lastReviewPointer.value = loadLastMaterialReview();
  window.addEventListener('pagehide', saveReviewNow);
  if (!workspace.modules.length) {
    try {
      const res = await apiClient.bootstrap();
      workspace.applyBootstrap(res.data, res.revision ?? undefined);
    } catch (err) {
      if (!bootstrapError.value) bootstrapError.value = err instanceof Error ? err.message : '';
    }
  }
});

onBeforeUnmount(() => {
  stopped = true;
  clearStudioBusy();
  stopPolling();
  clearSinglePreviewTimers();
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
  window.removeEventListener('pagehide', saveReviewNow);
  saveReviewNow();
});

function openOriginal() {
  analysisEvidence.value = null;
  sourceOpen.value = true;
}

defineExpose({
  newImport,
  composing,
  busy: computed(() => applying.value || starting.value || resumingLast.value),
  canViewSource: computed(() => !composing.value && Boolean(sourceText.value && job.value)),
  openOriginal,
  selectedIds,
  acceptedIds,
  appliedIds,
  decisions,
  groupCounts,
  decisionCounts,
  drafts,
  overridesFor,
  initializeCandidates,
  loadReviewPreview,
});
</script>

<template>
  <div class="material-studio" data-testid="material-studio">
    <datalist id="material-requester-options">
      <option v-for="name in requesterOptions" :key="name" :value="name" />
    </datalist>

    <div v-if="composing" class="import-grid">
      <div class="compose">
        <div v-if="showResumeBar && lastReviewPointer" class="resume-review-bar surface-card" data-testid="resume-review-bar" role="region" aria-label="继续上次审阅">
          <span class="resume-review-text">
            上次审阅<span v-if="resumeTimeText"> · {{ resumeTimeText }}</span>
          </span>
          <div class="resume-review-actions">
            <UiButton size="sm" variant="secondary" :loading="resumingLast" data-testid="resume-last-review" @click="resumeLastReview()" :disabled="importBlocked || starting || resumingLast">继续上次审阅</UiButton>
            <UiButton size="sm" variant="ghost" data-testid="dismiss-resume-review" aria-label="关闭上次审阅提示" @click="dismissedResumeBar = true">关闭</UiButton>
          </div>
        </div>

        <section class="studio-toolbar surface-card" aria-label="导入资料">
          <div v-if="incoming" class="resume-review-bar" role="region" aria-label="处理已有草稿">
            <span>已有未提交的正文。如何导入「{{ incoming.filename || '上次任务原文' }}」？</span>
            <div class="resume-review-actions">
              <UiButton size="sm" variant="secondary" @click="useMeeting('keep')">保留原草稿</UiButton>
              <UiButton size="sm" @click="useMeeting('append')">追加到正文</UiButton>
              <UiButton size="sm" variant="danger" @click="useMeeting('replace')">替换原草稿</UiButton>
            </div>
          </div>
          <div v-else-if="meetingError" class="resume-review-bar" role="alert">
            <span>会议转录未导入。{{ meetingError }}</span>
            <UiButton size="sm" @click="loadMeetingDraft">重试导入</UiButton>
            <UiButton size="sm" variant="secondary" @click="finishHandoff">取消导入</UiButton>
          </div>
          <span v-else-if="reading || meetingNotice" role="status">{{ reading ? '正在读取正文…' : meetingNotice }}</span>
          <div class="input-title">
            <h2 class="panel-heading">资料正文</h2>
            <span>{{ filename || 'TXT · Word · Markdown' }}</span>
            <label class="file-btn">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 6V4h7l2 3h9v13H3ZM3 10h18"/></svg>
              {{ reading ? '读取中…' : '选择文件' }}
              <input type="file" accept=".txt,.md,.doc,.docx" :disabled="importBlocked || starting || resumingLast" class="sr-only-file" data-testid="material-file-input" @change="onFileChange" />
            </label>
          </div>
          <textarea v-model="text" class="source-textarea" rows="12" :disabled="importBlocked || starting || resumingLast"
            @input="filename = ''; meetingNotice = ''; nextTick(rememberInput)" aria-label="材料原文输入"
            placeholder="粘贴会议纪要、聊天记录或工作简报…" data-testid="material-text" />
          <details class="advanced"><summary>更多选项</summary>
          <div class="toolbar-grid">
            <fieldset class="kind-field">
              <legend class="field-caption">类型偏好</legend>
              <div class="kind-checks">
                <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('requirement')" data-testid="kind-requirement" @change="toggleKind('requirement', ($event.target as HTMLInputElement).checked)" />需求</label>
                <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('task')" @change="toggleKind('task', ($event.target as HTMLInputElement).checked)" />任务</label>
                <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('risk')" @change="toggleKind('risk', ($event.target as HTMLInputElement).checked)" />风险</label>
                <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('agenda')" @change="toggleKind('agenda', ($event.target as HTMLInputElement).checked)" />事项</label>
              </div>
            </fieldset>
          </div>
          <div class="toolbar-v5-row">
            <label class="field-label">文档类型
              <select v-model="documentType" class="form-select v5-select" data-testid="material-document-type">
                <option v-for="opt in DOCUMENT_TYPE_OPTIONS" :key="opt.value || 'auto'" :value="opt.value">{{ opt.label }}</option>
              </select>
            </label>
            <label class="check-inline v5-check"><input v-model="doInferRisk" type="checkbox" data-testid="material-do-infer-risk" />风险预判</label>
          </div>
          </details>
          <div class="toolbar-bottom">
            <span class="input-count tabular">{{ text.trim().length }} 字</span>
            <ConfirmAnalysis :loading="starting" :disabled="!text.trim() || importBlocked || resumingLast || isJobActive" @confirm="startJob()" />
          </div>
          <p v-if="bootstrapError" class="error-text" role="alert">{{ bootstrapError }}</p>
        </section>

      </div>
      <ImportHistory :disabled="importBlocked || starting || resumingLast" @select="resumeLastReview" />
    </div>
    <div v-else-if="(!job && !studioError) || (studioError && !polling && !initializedJobId)" class="result-tools">
      <UiButton v-if="studioError && !polling && !initializedJobId" @click="resumeLastReview(jobId)">重新查询</UiButton>
      <span v-if="!job && !studioError" role="status">正在查询任务…</span>
    </div>
    <div v-if="aiStateError" class="ai-gate-card" data-testid="material-ai-gate" role="alert">
      <strong>{{ aiStateError.code === 'ai_not_configured' ? '模型未配置，AI 功能不可用；本地预检仍可用' : '需要外发授权才能调用外部模型' }}</strong>
      <p>{{ aiStateError.message }}</p>
      <RouterLink to="/settings?tab=ai" class="gate-link">前往 AI 设置</RouterLink>
    </div>

    <section v-if="job && (!['succeeded', 'done'].includes(job.status) || job.error)" class="job-notice" aria-label="任务进度">
      <div class="job-notice-head">
        <div class="job-badges">
          <UiBadge :variant="job.status === 'failed' || job.status === 'cancelled' ? 'danger' : job.status === 'paused_budget' ? 'warn' : 'info'" data-testid="material-job-status">{{ jobLabel(job.status) }}</UiBadge>
          <span v-if="isJobActive || !['succeeded', 'done'].includes(job.status)" class="job-step-text">{{ isJobActive ? Math.round((job.progress || 0) * 100) + '%' : '' }} {{ job.progress_message }}</span>
        </div>
        <div class="job-actions">
          <UiButton v-if="['failed','cancelled','canceled'].includes(job.status) && text.trim()" size="sm" variant="secondary" @click="restoreFailedSource">恢复正文</UiButton>
          <UiButton v-if="isJobActive" size="sm" variant="secondary" data-testid="material-cancel" @click="onCancelJob">取消任务</UiButton>
        </div>
      </div>
      <div v-if="isJobActive || job.status === 'paused_budget'" class="progress-track" role="progressbar" aria-label="材料整理进度" :aria-valuenow="Math.round((job.progress || 0) * 100)" aria-valuemin="0" aria-valuemax="100">
        <div class="progress-fill" :style="{ width: `${Math.min(100, Math.max(0, (job.progress || 0) * 100))}%` }" />
      </div>
      <p v-if="job.error" class="error-text" role="alert">{{ job.error.message || job.error.code || '任务失败' }}</p>
      <div v-if="job.status === 'paused_budget'" class="resume-bar" data-testid="material-budget-paused">
        <span class="budget-fact">当前 AI 预算已用尽，任务暂停且不会继续调用模型。</span>
        <label class="resume-label">追加预算（元）<input v-model="extraBudget" type="number" min="0.01" step="0.1" class="form-input resume-input" data-testid="resume-budget-input" /></label>
        <UiButton size="sm" variant="primary" :loading="resuming" data-testid="resume-budget-btn" @click="onResumeJob">追加预算继续</UiButton>
      </div>
    </section>

    <section v-if="showSkipSummary" class="skip-summary-card surface-card" data-testid="material-skip-summary" aria-label="文档摘要与强制提取">
      <div class="skip-summary-head">
        <UiBadge variant="warn">已跳过条目抽取</UiBadge>
        <UiTag v-if="triageView.documentTypeLabel">{{ triageView.documentTypeLabel }}</UiTag>
        <ConfirmAnalysis force :loading="starting" :disabled="isJobActive" @confirm="startJob(true)" />
      </div>
      <p v-if="triageView.summary" class="doc-summary" data-testid="document-summary">{{ triageView.summary }}</p>
    </section>

    <p v-if="studioError" class="studio-error-banner" role="alert" data-testid="material-error">{{ studioError }}</p>
    <div v-if="saveErrorMessage" class="save-error-banner" role="alert" data-testid="review-save-error">
      <span>{{ saveErrorMessage }}</span>
      <UiButton size="sm" variant="secondary" data-testid="dismiss-save-error" @click="saveErrorMessage = ''">知道了</UiButton>
    </div>

    <p v-if="analysis?.incomplete && !showSkipSummary" class="error-text" role="alert">
        部分内容未核实，{{ job?.result?.failed_chunks?.length ?? 0 }} 处处理异常，{{ analysis.quarantine.length }} 条引文待核对。请对照原文。
    </p>
    <details v-if="analysis && !showSkipSummary" class="surface-card analysis-block" data-testid="material-analysis">
      <summary>全文分析 · {{ sections.length }} 个议题 · {{ analysis.facts.length }} 条事实</summary>
      <div class="analysis-topics">
        <section v-for="section in sections" :key="section.heading" class="analysis-section">
          <h3>{{ section.heading }}</h3>
          <details v-for="(topic, i) in section.rows" :key="i">
            <summary>
              <UiBadge :variant="topic.state === 'current' ? 'neutral' : 'warn'">{{ topicLabel(topic.state, topic.fact_ids) }}</UiBadge>
              {{ topic.title }}
            </summary>
            <p v-if="topic.reason">{{ topic.reason }}</p>
            <p v-if="topic.state !== 'current'">{{ topic.conclusion }}</p>
            <button v-for="id in topic.fact_ids" :key="id" type="button" class="fact-jump" @click="locateFact(id)">
              <span>{{ factMap.get(id)?.state === 'superseded' ? '原说法' : '查看原文' }}</span>
              {{ factMap.get(id)?.evidence.quote }}
            </button>
          </details>
        </section>
      </div>
      <details v-if="analysis.quarantine.length"><summary>无法定位的引文</summary>
        <p v-for="(entry,i) in analysis.quarantine" :key="i">{{ entry.chunk < 0 ? '补漏' : '第 ' + (entry.chunk + 1) + ' 段' }} · {{ entry.reason }}</p>
      </details>
    </details>
    <UiDrawer v-model:open="sourceOpen" title="原文材料" size="lg">
      <details v-if="job && (stageStats.length || tokenUsage || usageRows.length || triageView.hasTriage)" class="source-stats">
        <summary>分析详情</summary>
        <div class="job-badges">
          <UiTag v-if="triageView.hasTriage || triageView.mode !== 'balanced'" data-testid="material-mode-tag">{{ triageView.mode === 'high_recall' ? '高召回' : '均衡' }}</UiTag>
          <UiTag v-if="triageView.documentTypeLabel" data-testid="material-doctype-tag">{{ triageView.documentTypeLabel }}</UiTag>
          <span v-if="tokenUsage" class="usage-text tabular" data-testid="material-token-usage">本次 tokens {{ tokenUsage.tokens }} · {{ layered ? '按费率估算 ' : '' }}¥{{ tokenUsage.costYuan }}</span>
        </div>
        <details v-if="layered && usageRows.length" class="usage-details">
          <summary>分阶段用量 · 缓存复用 {{ job.result?.stats?.cache_hits ?? 0 }} 次</summary>
          <div v-for="row in usageRows" :key="row.purpose + row.status + row.model" class="usage-line">
            <span>{{ stageName(row.purpose) }} · {{ row.model }} · {{ row.calls }} 次调用</span>
            <span>{{ row.tokens }} tokens · {{ row.status === 'settled' ? '估算' : '待结算' }} ¥{{ row.yuan.toFixed(4) }}</span>
          </div>
        </details>
        <details v-if="stageStats.length"><summary>阶段统计</summary><div class="stage-stats-bar" data-testid="material-stage-stats" aria-label="整理阶段统计">
          <div v-for="st in stageStats" :key="st.key" class="stage-stat" :data-stat="st.key" data-testid="stage-stat-item">
            <span class="stage-stat-label">{{ st.label }}</span>
            <strong class="stage-stat-value tabular">{{ st.value }}</strong>
          </div>
        </div></details>
      </details>
      <MaterialOriginal v-if="sourceOpen" :source-text="sourceText" :active-evidences="analysisEvidence ? [analysisEvidence] : []" :index="0" />
    </UiDrawer>

    <section v-if="initializedJobId && !showSkipSummary" class="candidate-panel surface-card review-controls" aria-label="候选审阅列表">
        <div v-if="layered" class="layer-tabs" role="group" aria-label="线索分层">
          <UiButton v-for="tab in layers" :key="tab.id" size="sm" :variant="layer === tab.id ? 'primary' : 'ghost'"
            :aria-pressed="layer === tab.id" :data-testid="'layer-' + tab.id" @click="switchLayer(tab.id)">
            {{ tab.label }} ({{ allCandidates.filter(c => layerOf(c) === tab.id).length }})
          </UiButton>
        </div>
        <div class="categories" role="group" aria-label="按类型筛选" data-testid="review-progress">
          <button v-for="label in reviewTypes" :key="label" type="button" :aria-pressed="kindFilter === label"
            :data-review-type="label" @click="kindFilter = label">
            {{ label }} <strong>{{ typeCounts[label] ?? 0 }}</strong>
          </button>
        </div>
        <div class="candidate-head review-filter-head">
          <div class="cand-tabs" role="group" aria-label="按人工决定筛选">
            <button type="button" class="cand-tab" :class="{ 'is-active': activeTab === 'pending' }" :aria-pressed="activeTab === 'pending'" data-testid="tab-pending" @click="activeTab = 'pending'">待处理 <strong data-testid="count-pending">{{ decisionCounts.pending }}</strong></button>
            <button type="button" class="cand-tab" :class="{ 'is-active': activeTab === 'accepted' }" :aria-pressed="activeTab === 'accepted'" data-testid="tab-accepted" @click="activeTab = 'accepted'">已采纳 <strong data-testid="count-accepted">{{ decisionCounts.accepted }}</strong></button>
            <button type="button" class="cand-tab" :class="{ 'is-active': activeTab === 'rejected' }" :aria-pressed="activeTab === 'rejected'" data-testid="tab-rejected" @click="activeTab = 'rejected'">不采纳 <strong data-testid="count-rejected">{{ decisionCounts.rejected }}</strong></button>
            <button type="button" class="cand-tab" :class="{ 'is-active': activeTab === 'all' }" :aria-pressed="activeTab === 'all'" data-testid="tab-all" @click="activeTab = 'all'">全部 ({{ typeCandidates.length }})</button>
          </div>
          <div class="review-secondary-filters">
            <select v-model="operationFilter" class="form-select operation-filter" aria-label="按写入操作筛选" data-testid="operation-filter">
              <option value="">全部操作</option>
              <option v-for="(label, key) in OPERATION_LABELS" :key="key" :value="key">{{ label }}</option>
            </select>
            <input v-model="searchQuery" type="search" class="form-input review-search" placeholder="搜索标题、内容或编号" aria-label="搜索候选" data-testid="review-search" />
          </div>
        </div>

        <div v-if="!layered || layer === 'primary'" class="batch-select-bar">
          <label class="check-inline batch-check-label">
            <input
              type="checkbox"
              :checked="allVisibleChecked"
              :indeterminate.prop="someVisibleChecked"
              data-testid="select-all-visible"
              @change="setBatchChecked(visibleCandidates, ($event.target as HTMLInputElement).checked)"
            />勾选当前列表
          </label>
          <span v-if="checkedIds.length" class="selected-count tabular" data-testid="batch-checked-count">已勾选 {{ checkedIds.length }}</span>
          <div class="batch-actions">
            <UiButton size="sm" variant="secondary" :disabled="!checkedIds.length" data-testid="batch-accept" @click="setBatchDecisionForChecked('accepted')">批量采纳</UiButton>
            <UiButton size="sm" variant="secondary" :disabled="!checkedIds.length" data-testid="batch-reject" @click="setBatchDecisionForChecked('rejected')">批量不采纳</UiButton>
          </div>
        </div>

        <div v-if="previewError" class="preview-warning" role="status" data-testid="review-preview-error">
          <span>字段级预览加载失败，已使用本地候选摘要；不影响人工审阅。</span>
          <UiButton size="sm" variant="secondary" :loading="previewLoading" data-testid="review-preview-retry" @click="loadReviewPreview()">重试预览</UiButton>
        </div>
        <div v-else-if="previewLoading && !Object.keys(previewById).length" class="preview-loading-text" data-testid="review-preview-loading">正在生成字段级预览…</div>

        <div ref="candidateScrollRef" class="candidate-list candidate-virtual-scroll" data-testid="candidate-list" aria-label="审阅候选卡片">
          <UiEmptyState v-if="!allCandidates.length" :title="job ? '当前暂无候选' : '尚未生成候选'" compact>
            <template #actions>
              <UiButton v-if="job" size="sm" variant="secondary" @click="newImport(true)">返回编辑原文</UiButton>
            </template>
          </UiEmptyState>
          <UiEmptyState v-else-if="!virtualRows.length" title="当前筛选暂无候选" compact>
            <template #actions>
              <UiButton size="sm" variant="secondary" data-testid="clear-review-filter" @click="clearReviewFilter">清除筛选</UiButton>
            </template>
          </UiEmptyState>
          <MaterialVirtualRows v-else :rows="virtualRows" :container="candidateScrollRef" v-slot="{ items }">
            <MaterialDecisionCard
              v-for="item in items"
              :key="item.candidate_id"
              :candidate="item"
              :show-type="kindFilter === '全部'"
              :draft="drafts[item.candidate_id]"
              :preview="previewById[item.candidate_id] ?? null"
              :decision="decisions[item.candidate_id] ?? 'pending'"
              :checked="checkedSet.has(item.candidate_id)"
              :applied="appliedSet.has(item.candidate_id)"
              @check="toggleCheck(item.candidate_id, $event)"
              @decision="setDecision(item.candidate_id, $event)"
              @detail="openDetail(item)"
            />
          </MaterialVirtualRows>
        </div>
    </section>

    <section v-if="jobRelations.length" class="relation-confirm-card surface-card review-controls" data-testid="relation-confirm" aria-label="关系确认">
      <div class="panel-head">
        <h2 class="panel-heading">关系确认</h2>
        <span class="selected-count tabular" data-testid="relation-selected-count">已勾选 {{ effectiveSelectedRelationCount }} / {{ jobRelations.length }}</span>
      </div>
      <ul class="relation-list">
        <li
          v-for="(rel, idx) in displayRelations"
          :key="`${rel.src}-${rel.dst}-${rel.type}-${idx}`"
          class="rel-row"
          :class="{ 'is-disabled': isRelationDisabled(rel) }"
          data-testid="relation-row"
          :data-rel-idx="idx"
          :data-rel-type="rel.type || ''"
          :data-disabled="isRelationDisabled(rel) ? 'true' : 'false'"
        >
          <label class="rel-row-main">
            <input
              type="checkbox"
              class="rel-checkbox"
              :checked="isRelationSelected(idx)"
              :disabled="isRelationDisabled(rel)"
              :aria-label="`选择关系 ${rel.src} ${rel.type} ${rel.dst}`"
              data-testid="relation-checkbox"
              @change="toggleRelation(idx, ($event.target as HTMLInputElement).checked)"
            />
            <UiBadge variant="info" class="rel-type-badge">{{ relationTypeLabel(rel.type) }}</UiBadge>
            <span class="rel-endpoints" :title="`${rel.src ?? ''} → ${rel.dst ?? ''}`">{{ relationEndpointText(rel.src, rel.src_label) }} → {{ relationEndpointText(rel.dst, rel.dst_label) }}</span>
            <UiTag v-if="rel.exists !== undefined" :data-exists="rel.exists ? 'true' : 'false'" data-testid="relation-exists-tag">{{ rel.exists ? '已存在' : '本次新增' }}</UiTag>
          </label>
          <div class="rel-meta">
            <span v-if="relationEvidenceView(rel).quote || relationEvidenceView(rel).technical" class="rel-evidence" data-testid="relation-evidence" :title="relationEvidenceView(rel).technical">{{ relationEvidenceView(rel).label }}{{ relationEvidenceView(rel).quote ? ` · ${relationEvidenceView(rel).quote}` : '' }}</span>
            <span v-if="isRelationDisabled(rel)" class="rel-disabled-hint" data-testid="relation-disabled-hint">{{ relationDisabledReason(rel) }}</span>
          </div>
        </li>
      </ul>
    </section>

    <div v-if="allCandidates.length" class="studio-action-bar" data-testid="material-action-bar">
      <div class="apply-summary">
        <span class="autosave-status" :data-state="saveStatus" data-testid="autosave-status">{{ saveStatusText }}</span>
        <span class="override-hint">已写入 <strong data-testid="count-applied">{{ appliedIds.length }}</strong> 项</span>
        <span v-if="hasFailedReceipt" class="override-hint">失败项保持已采纳可重试</span>
      </div>
      <UiButton variant="primary" :disabled="pendingApplyIds.length === 0 || isJobActive" :loading="applying" data-testid="material-apply" @click="onApply">
        写入已采纳 ({{ pendingApplyIds.length }})
      </UiButton>
    </div>

    <section v-if="applyResult" class="apply-result-card surface-card" data-testid="material-apply-receipt" aria-live="polite">
      <h2 class="panel-heading">写入结果：成功 {{ applyResult.applied_count }} 条，失败 {{ applyResult.failed_count }} 条</h2>
      <p v-if="relationReceiptRows.length" class="rel-receipt-summary" data-testid="relation-receipt-summary">关系：成功 {{ relAppliedCount }} 条，失败 {{ relFailedCount }} 条</p>
      <ul class="apply-results">
        <li v-for="row in receiptRows" :key="row.key" class="apply-result-row" :class="{ 'is-relation': row.isRelation }" :data-status="row.status" :data-result-kind="row.isRelation ? 'relation' : 'entity'" :data-testid="row.isRelation ? 'relation-result-row' : undefined">
          <UiBadge :variant="row.status === 'applied' ? 'ok' : 'danger'">{{ row.status === 'applied' ? '成功' : '失败' }}</UiBadge>
          <span v-if="row.overridden_check" class="override-badge">已记录人工覆盖</span>
          <span v-if="row.status === 'applied'" class="result-ok-text">{{ row.label }}</span>
          <span v-else class="error-text">{{ row.error || '未写入' }}</span>
          <UiButton
            v-if="row.status === 'applied' && row.reqId"
            size="sm"
            variant="secondary"
            data-testid="material-view-requirement"
            :data-req-id="row.reqId"
            @click="openRequirementRecord(row.reqId)"
          >查看需求</UiButton>
          <UiButton
            v-else-if="row.status === 'applied' && row.numericId !== undefined"
            size="sm"
            variant="secondary"
            data-testid="material-view-record"
            :data-record-ref="`${row.kind}:${row.numericId}`"
            @click="openCreatedRecord(row.kind, row.numericId)"
          >查看记录</UiButton>
        </li>
      </ul>
      <div v-if="failedResults.length && pendingApplyIds.length" class="cand-actions">
        <UiButton size="sm" variant="secondary" :loading="applying" data-testid="material-retry-failed" @click="onApply">重试未写入项 ({{ pendingApplyIds.length }})</UiButton>
      </div>
    </section>

    <MaterialDecisionDrawer
      :open="detailOpen"
      :candidate="detailCandidate"
      :draft="detailDraft"
      :preview="detailPreview"
      :decision="detailDecision"
      :applied="detailCandidate ? appliedSet.has(detailCandidate.candidate_id) : false"
      :relations="displayRelations"
      :evidences="detailEvidences"
      :reasons="detailReasons"
      :modules="modules"
      :cluster-count="detailClusterCount"
      :merged-label="detailCandidate ? mergedLabels[detailCandidate.candidate_id] : ''"
      :merge-conflicts="detailMergeConflicts"
      @update:open="detailOpen = $event"
      @patch-draft="detailCandidate && updateDraft(detailCandidate.candidate_id, $event)"
      @decision="detailCandidate && setDecision(detailCandidate.candidate_id, $event)"
      :source-text="sourceText"
      @merge="detailCandidate && mergeCluster(detailCandidate)"
      @conflict-pick="onDetailConflictPick"
    />
  </div>
</template>

<style scoped>
.material-studio { display: flex; flex-direction: column; gap: var(--space-4); padding-bottom: 80px; font-size: var(--fs-md); }
.studio-toolbar { padding: var(--space-7); display: flex; flex-direction: column; gap: var(--space-5); }
.toolbar-grid { display: grid; grid-template-columns: minmax(180px, 1fr) auto; gap: var(--space-4); align-items: end; }
.field-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.form-input, .form-select, .form-textarea { padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-md); font-family: inherit; min-width: 0; }
.form-input, .form-select { height: 34px; }
.form-textarea { padding: var(--space-2) var(--space-3); line-height: 1.5; resize: vertical; }
.form-input:focus-visible, .form-select:focus-visible, .form-textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; border-color: var(--primary); }
.toolbar-v5-row { display: flex; flex-wrap: wrap; align-items: end; gap: var(--space-3) var(--space-4); }
.v5-select { min-width: 128px; }
.v5-check { min-height: 34px; }
.stage-stats-bar { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--space-2); margin-top: var(--space-1); }
.stage-stat { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: var(--space-2); padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); }
.stage-stat-label { font-size: var(--fs-xs); color: var(--secondary); }
.stage-stat-value { font-size: var(--fs-sm); color: var(--text); font-weight: 600; }
.skip-summary-card { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.skip-summary-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); }
.skip-summary-head :last-child { margin-left: auto; }
.doc-summary { margin: 0; padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-sm); line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.kind-field { border: 0; margin: 0; padding: 0; min-width: 0; }
.field-caption { font-size: var(--fs-xs); color: var(--secondary); margin-bottom: var(--space-1); padding: 0; }
.kind-checks { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); min-height: 34px; }
.check-inline { display: inline-flex; align-items: center; gap: var(--space-1); font-size: var(--fs-sm); color: var(--text); cursor: pointer; }
.check-inline input { accent-color: var(--primary); }
.check-inline input:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.toolbar-bottom { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.input-count { font-size: var(--fs-xs); color: var(--secondary); }
.resume-review-bar { padding: var(--space-2) var(--space-4); display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); border-left: 3px solid var(--primary); }
.resume-review-text { font-size: var(--fs-xs); color: var(--text); }
.resume-review-actions { display: flex; align-items: center; gap: var(--space-2); }
.ai-gate-card { padding: var(--space-4); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.ai-gate-card p { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.gate-link { color: var(--primary); font-size: var(--fs-sm); font-weight: 600; }
.job-notice { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.job-notice-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.job-badges, .job-actions { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.job-step-text { font-size: var(--fs-sm); color: var(--ink); }
.usage-text { font-size: var(--fs-xs); color: var(--secondary); }
.progress-track { height: 6px; border-radius: 999px; background: var(--neutral-soft); overflow: hidden; }
.progress-fill { height: 100%; background: var(--primary); transition: width var(--motion-fast) var(--ease-standard); }
.resume-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); padding-top: var(--space-2); border-top: 1px solid var(--line); }
.budget-fact { font-size: var(--fs-xs); color: var(--warn); font-weight: 600; }
.resume-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); }
.resume-input { width: 100px; }
.studio-error-banner { margin: 0; padding: var(--space-3) var(--space-4); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.save-error-banner { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); padding: var(--space-3) var(--space-4); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--text); font-size: var(--fs-xs); }
.error-text { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.candidate-panel { display: flex; flex-direction: column; min-width: 0; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.panel-heading { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.cand-tab:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
.file-btn { display: inline-flex; align-items: center; min-height: 32px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); font-size: var(--fs-xs); color: var(--secondary); cursor: pointer; background: var(--surface); }
.sr-only-file { position: absolute; width: 1px; height: 1px; opacity: 0; }
.source-textarea { margin: var(--space-4); width: calc(100% - 2 * var(--space-4)); min-height: 480px; box-sizing: border-box; padding: var(--space-4); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-md); line-height: 1.8; font-family: inherit; }
.source-textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.usage-details { font-size: var(--fs-sm); color: var(--secondary); }
.usage-details summary { cursor: pointer; }
.usage-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: var(--space-2); margin-top: var(--space-2); }
.analysis-block { padding: var(--space-4); overflow-wrap: anywhere; }
.analysis-block summary { font-weight: 600; cursor: pointer; padding-block: var(--space-2); }
.analysis-section h3 { font-size: var(--fs-md); color: var(--text); margin: var(--space-3) 0 var(--space-2); }
.analysis-section summary { font-weight: 500; }
.analysis-topics { max-height: 300px; overflow-y: auto; }
.analysis-topics details { border-top: 1px solid var(--line); }
.analysis-topics p { white-space: pre-line; }
.fact-jump span { color: var(--secondary); margin-right: var(--space-2); }
.fact-jump { display: block; width: 100%; text-align: left; color: var(--text); background: transparent; border: 0; cursor: pointer; padding: var(--space-2); }
.layer-tabs { display: flex; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-3); }
.autosave-status { font-size: var(--fs-xs); color: var(--secondary); }
.autosave-status[data-state="saved"] { color: var(--ok); }
.autosave-status[data-state="error"] { color: var(--danger); }
.candidate-head { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); }
.cand-tabs { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.cand-tab { min-height: 32px; padding: var(--space-1) var(--space-3); border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.cand-tab.is-active { background: var(--accent-soft); color: var(--primary); border-color: var(--line); font-weight: 600; }
.review-secondary-filters { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.review-search { flex: 1 1 160px; }
.batch-select-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); padding: var(--space-2) var(--space-4); border-bottom: 1px solid var(--line); }
.batch-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1); margin-left: auto; }
.batch-check-label { min-height: 32px; }
.selected-count { font-size: var(--fs-xs); color: var(--secondary); }
.preview-warning { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); margin: var(--space-2) var(--space-3) 0; padding: var(--space-2) var(--space-3); border: 1px solid var(--warn); border-radius: var(--radius-sm); color: var(--text); font-size: var(--fs-xs); background: var(--warn-soft); }
.preview-loading-text { padding: var(--space-2) var(--space-4) 0; font-size: var(--fs-xs); color: var(--secondary); }
.candidate-virtual-scroll { contain: layout paint; overflow-anchor: none; position: relative; height: 680px; overflow-y: auto; overflow-x: hidden; padding: var(--space-3); box-sizing: border-box; }
.studio-action-bar { position: sticky; bottom: 0; z-index: 20; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-3) var(--space-5); border: 1px solid var(--line-strong); border-radius: var(--radius-card); background: var(--surface); box-shadow: var(--shadow-pop); }
.apply-summary { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); font-size: var(--fs-sm); color: var(--ink); }
.override-hint { font-size: var(--fs-xs); color: var(--secondary); }
.cand-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-left: auto; }
.relation-confirm-card { display: flex; flex-direction: column; }
.relation-list { list-style: none; margin: 0; padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); max-height: 320px; overflow-y: auto; }
.rel-row { padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: 4px; }
.rel-row.is-disabled { border-style: dashed; background: var(--bg); }
.rel-row-main { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); cursor: pointer; min-width: 0; min-height: 28px; }
.rel-checkbox { width: 16px; height: 16px; accent-color: var(--primary); flex: none; }
.rel-checkbox:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.rel-endpoints { font-size: var(--fs-sm); color: var(--text); overflow-wrap: anywhere; }
.rel-meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); padding-left: 24px; font-size: var(--fs-xs); }
.rel-evidence { color: var(--secondary); overflow-wrap: anywhere; }
.rel-disabled-hint { color: var(--warn); font-weight: 600; }
.rel-receipt-summary { margin: 0; font-size: var(--fs-sm); color: var(--text); font-weight: 600; }
.apply-result-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.apply-results { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.apply-result-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; font-size: var(--fs-sm); color: var(--text); }
.override-badge { font-size: var(--fs-xs); color: var(--warn); }
.result-ok-text { font-size: var(--fs-xs); color: var(--secondary); }

@media (max-width: 1100px) {
  .toolbar-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  .studio-toolbar, .apply-result-card { padding: var(--space-3); }
  .kind-checks { gap: var(--space-2) var(--space-3); }
  .panel-head { padding: var(--space-3); }
  .source-textarea { margin: var(--space-3); width: calc(100% - 2 * var(--space-3)); min-height: 320px; padding: var(--space-3); }
  .candidate-head, .batch-select-bar { padding: var(--space-3); }
  .review-search { flex-basis: 100%; }
  .batch-actions { margin-left: 0; width: 100%; }
  .candidate-virtual-scroll { height: 560px; padding: var(--space-2); }
  .relation-list { padding: var(--space-3); }
  .rel-meta { padding-left: 0; }
  .studio-action-bar { padding: var(--space-3); }
  .studio-action-bar :deep(.ui-btn), .apply-result-card :deep(.ui-btn) { min-height: 44px; }
  .review-controls :deep(.ui-btn), .review-controls .cand-tab, .review-controls .form-select, .review-controls .form-input, .review-controls .toggle-btn { min-height: 44px; height: auto; }
  .review-controls .batch-check-label, .review-controls .rel-row-main { min-height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .progress-fill, .studio-action-bar { transition: none; }
}
.import-grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(300px, 1fr); gap: var(--space-7); align-items: start; max-width: 1200px; margin: auto; width: 100%; }
.compose { display: grid; gap: var(--space-3); min-width: 0; grid-template-columns: minmax(0,1fr); }
.surface-card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-card); }
.input-title, .result-tools, .categories button { display: flex; gap: var(--space-2); align-items: center; flex-wrap: wrap; }
.input-title span { margin-left: auto; color: var(--secondary); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.file-btn { gap: var(--space-2); color: var(--primary); }
.file-btn:focus-within, .categories button:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.studio-toolbar .source-textarea { padding: var(--space-6); width: 100%; margin: 0; min-height: 38dvh; resize: vertical; }
summary { cursor: pointer; color: var(--secondary); font-size: var(--fs-sm); padding-block: var(--space-2); }
.advanced[open] { display: grid; gap: var(--space-3); }
.review-filter-head { flex-direction: row; flex-wrap: wrap; justify-content: space-between; align-items: center; padding: var(--space-4) var(--space-5); }
.review-secondary-filters { flex: 1 1 320px; max-width: min(100%, 490px); }
.operation-filter { width: auto; max-width: 100%; }
.source-stats { margin-bottom: var(--space-5); }
.categories {
  display: flex;
  gap: var(--space-2);
  padding: var(--space-4) var(--space-5) 0;
  background: var(--bg);
  border-radius: var(--radius-card) var(--radius-card) 0 0;
  box-shadow: inset 0 -1px var(--line);
}
.categories button {
  justify-content: center;
  padding: var(--space-3) var(--space-5);
  min-height: 38px;
  font: inherit;
  color: var(--secondary);
  background: color-mix(in srgb, var(--surface) 55%, var(--bg));
  border: 1px solid var(--line);
  border-radius: var(--radius-sm) var(--radius-sm) 0 0;
  cursor: pointer;
}
.categories strong { font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }
.categories button:hover, .file-btn:hover { background: var(--accent-soft); color: var(--primary); }
.categories button[aria-pressed=true] {
  color: var(--primary);
  font-weight: 600;
  background: var(--surface);
  border-bottom-color: var(--surface);
  box-shadow: inset 0 2px var(--primary);
}
.categories button:active, .file-btn:active { border-color: var(--primary); }
@media(max-width: 960px) {
  .categories { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding-inline: var(--space-3); }
  .categories button { padding-inline: var(--space-1); }
  .categories button:nth-child(-n+4) { border-radius: var(--radius-sm); }
}
@media(max-width: 1050px) {
  .import-grid, .toolbar-grid { grid-template-columns: minmax(0,1fr); }
}
@media(max-width: 650px) {
  .studio-toolbar { padding: var(--space-5); }
  .categories button { gap: var(--space-1); font-size: var(--fs-sm); }
}
</style>
