<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import type { ComponentPublicInstance } from 'vue';
import { useRouter } from 'vue-router';
import { useVirtualizer } from '@tanstack/vue-virtual';
import { ApiError } from '../../api/client';
import {
  applyMaterial,
  cancelAiJob,
  createMaterialJob,
  freshWorkspaceRevision,
  getAiJob,
  getAiSettings,
  previewMaterialReview,
  resumeAiJob,
} from '../../api/ai';
import type {
  AiJobData,
  ReviewLayer,
  AiSettings,
  MaterialApplyResponse,
  MaterialCandidate,
  MaterialEvidence,
  MaterialRelation,
  MaterialReviewItem,
  MaterialReviewRelation,
} from '../../api/ai';
import { UiBadge, UiButton, UiEmptyState, UiTag } from '../../components/ui';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useEnvironment } from '../../composables/useEnvironment';
import { useWorkspaceStore } from '../../stores/workspace';
import { notifyRecordsChanged } from '../records/recordCache';
import MaterialDecisionCard from './MaterialDecisionCard.vue';
import MaterialDecisionDrawer from './MaterialDecisionDrawer.vue';
import { REVIEW_KIND_OPTIONS } from './materialDecision';
import {
  acceptedIdsFromDecisions,
  filterReviewCandidates,
  groupReviewCandidatesByOperation,
  highTrustReviewCandidates,
  loadLastMaterialReview,
  loadMaterialReviewState,
  mergeApplyResponses,
  previewMapById,
  relationsForCandidate,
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
  buildHighlightSegments,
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
  resolveEvidenceRange,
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
const viewMode = ref<'edit' | 'highlight'>('edit');
const moduleId = ref<string>('');
const selectedKinds = ref<string[]>(['requirement', 'task', 'risk', 'agenda']);
const allowExternal = ref(false);
const maxCostYuan = ref<string>('');
const { isTest } = useEnvironment();
const pipelineVersion = ref<'v11' | 'layered'>('v11');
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
const extractionMode = ref<'balanced' | 'high_recall'>('balanced');
const documentType = ref('');
const doInferRisk = ref(false);
const aiSettings = ref<AiSettings | null>(null);
const aiSettingsError = ref('');

const jobId = ref('');
const job = ref<AiJobData | null>(null);
const starting = ref(false);
const polling = ref(false);
const studioError = ref('');
const aiStateError = ref<{ code: string; message: string } | null>(null);
const extraBudget = ref('0.5');
const resuming = ref(false);

const activeTab = ref<DecisionFilter>('pending');
const kindFilter = ref('');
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
const activeCandidateId = ref('');
const activeEvidenceIdx = ref(0);
const applyResult = ref<MaterialApplyResponse | null>(null);
const applying = ref(false);
const highlightScrollTick = ref(0);
const highlightPaneRef = ref<HTMLElement | null>(null);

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
  activeEvidenceIdx.value = 0;
  viewMode.value = 'highlight';
  highlightScrollTick.value += 1;
}
function readyToApply(id: string) {
  const item = previewById.value[id];
  return Boolean(item?.can_apply && item.preview_token);
}
const groupCounts = computed(() => ({
  accepted: allCandidates.value.filter((c) => c.status === 'accepted').length,
  needs_review: allCandidates.value.filter((c) => c.status === 'needs_review').length,
  rejected: allCandidates.value.filter((c) => c.status === 'rejected').length,
}));

const acceptedIds = computed(() => acceptedIdsFromDecisions(decisions.value));
const selectedIds = computed(() => acceptedIds.value);
const pendingApplyIds = computed(() => unappliedAcceptedIds(decisions.value, appliedIds.value));

const decisionCounts = computed(() => {
  let pending = 0;
  let accepted = 0;
  let rejected = 0;
  for (const c of layerCandidates.value) {
    const d = decisions.value[c.candidate_id] ?? 'pending';
    if (d === 'accepted') accepted += 1;
    else if (d === 'rejected') rejected += 1;
    else pending += 1;
  }
  const visibleIds = new Set(layerCandidates.value.map((c) => c.candidate_id));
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

const sourceText = computed(() => job.value?.result?.text || text.value);

const activeCandidate = computed(() => allCandidates.value.find((c) => c.candidate_id === activeCandidateId.value) ?? null);

function evidencesForCandidate(cand: MaterialCandidate): MaterialEvidence[] {
  return mergedEvidences.value[cand.candidate_id] ?? candidateEvidenceList(cand);
}

const activeEvidences = computed(() => analysisEvidence.value ? [analysisEvidence.value] : (activeCandidate.value ? evidencesForCandidate(activeCandidate.value) : []));

const highlightRanges = computed(() => {
  if (!activeEvidences.value.length) return [];
  return activeEvidences.value
    .map((ev, idx) => {
      const r = resolveEvidenceRange(sourceText.value, ev.quote, ev.start, ev.end);
      return r ? { ...r, active: idx === activeEvidenceIdx.value } : null;
    })
    .filter((r): r is NonNullable<typeof r> => Boolean(r));
});

const highlightSegments = computed(() => buildHighlightSegments(
  sourceText.value,
  highlightRanges.value.map((r) => ({ start: r.start, end: r.end, active: r.active })),
));

const costEstimate = computed(() => {
  const tokens = Math.ceil(text.value.trim().length / 1.5);
  const price = Number(aiSettings.value?.input_price_yuan_per_million ?? 2);
  const yuan = (tokens * price) / 1_000_000;
  const output = Number(aiSettings.value?.output_price_yuan_per_million ?? 8);
  const chunks = Math.ceil(text.value.trim().length / 1200);
  const estimate = (calls: number, generated: number) =>
    (chunks * calls * (1800 * price + generated * output) / 1_000_000).toFixed(2);
  return { tokens, yuan: yuan.toFixed(4), low: estimate(1, 500), high: estimate(4, 1800) };
});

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
  candidates: layerCandidates.value,
  decisions: decisions.value,
  decisionFilter: activeTab.value,
  kindFilter: kindFilter.value,
  query: searchQuery.value,
  drafts: drafts.value,
  previewMap: previewById.value,
}));

const groupedVisibleCandidates = computed(() => groupReviewCandidatesByOperation(visibleCandidates.value, previewById.value));

type VirtualRow =
  | { key: string; type: 'group'; groupKey: OperationGroupKey; label: string; count: number; items: MaterialCandidate[] }
  | { key: string; type: 'item'; candidate: MaterialCandidate };

const virtualRows = computed<VirtualRow[]>(() => {
  const rows: VirtualRow[] = [];
  for (const grp of groupedVisibleCandidates.value) {
    rows.push({
      key: `group-${grp.key}`,
      type: 'group',
      groupKey: grp.key,
      label: grp.label,
      count: grp.items.length,
      items: grp.items,
    });
    for (const c of grp.items) rows.push({ key: c.candidate_id, type: 'item', candidate: c });
  }
  return rows;
});

const candidateScrollRef = ref<HTMLElement | null>(null);
const rowVirtualizer = useVirtualizer(computed(() => ({
  count: virtualRows.value.length,
  getScrollElement: () => candidateScrollRef.value,
  estimateSize: (index: number) => (virtualRows.value[index]?.type === 'group' ? 44 : 196),
  getItemKey: (index: number) => virtualRows.value[index]?.key ?? index,
  overscan: 8,
  initialRect: { width: 720, height: 680 },
})));
const virtualItems = computed(() => rowVirtualizer.value.getVirtualItems());
const virtualTotalSize = computed(() => rowVirtualizer.value.getTotalSize());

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

function stagesForDraft(d: MaterialDraft) {
  const mid = Number(d.module_id || moduleId.value);
  if (!mid) return workspace.stages;
  return modules.value.find((m) => Number(m.id) === mid)?.stages ?? [];
}

const detailStages = computed(() => (detailDraft.value ? stagesForDraft(detailDraft.value) : []));

const requesterOptions = computed(() =>
  Array.from(new Set(workspace.stakeholders.filter((s) => s.enabled !== 0 && s.enabled !== false).map((s) => s.name).filter(Boolean))).sort(),
);

watch(highlightScrollTick, async () => {
  await nextTick();
  const el = highlightPaneRef.value?.querySelector('mark.evidence-mark-active');
  el?.scrollIntoView?.({ block: 'center', behavior: 'auto' });
});

watch([activeTab, kindFilter, searchQuery], () => {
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
      previewError.value = '上次确认的内容已变化，请重新核对后接受。';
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
      ...(layered.value ? { selected: allCandidates.value.map(c => ({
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
      previewError.value = '预览未更新，请重新加载后再接受。';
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
  detailOpen.value = false;
  detailCandidateId.value = '';
  initializedJobId.value = '';
  saveStatus.value = 'idle';
  saveErrorMessage.value = '';
}

function initializeCandidates(j: AiJobData) {
  layer.value = 'primary';
  analysisEvidence.value = null;
  if (j.result?.pipeline_version === 'layered') {
    pipelineVersion.value = 'layered';
    viewMode.value = 'highlight';
  }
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
  for (const c of rawAll) nextDrafts[c.candidate_id] = restoreMaterialDraft(c, saved?.drafts?.[c.candidate_id]);
  drafts.value = nextDrafts;
  decisions.value = restoreReviewDecisions(rawAll, saved?.decisions);
  acceptedPreviews.value = { ...saved?.acceptedPreviews };
  checkedIds.value = (saved?.checkedIds ?? []).filter((id) => visibleRaw.some((c) => c.candidate_id === id));
  appliedIds.value = (saved?.appliedIds ?? []).filter((id) => rawAll.some((c) => c.candidate_id === id));
  selectedRelationIndices.value = [...(saved?.selectedRelationIndices ?? [])];
  mergedLabels.value = { ...(saved?.mergedLabels ?? {}) };
  mergedEvidences.value = { ...(saved?.mergedEvidences ?? {}) };
  mergeConflicts.value = { ...(saved?.mergedConflicts ?? {}) };
  applyResult.value = saved?.applyResult ?? null;
  activeTab.value = 'pending';
  kindFilter.value = '';
  searchQuery.value = '';
  activeCandidateId.value = visibleRaw[0]?.candidate_id ?? '';
  activeEvidenceIdx.value = 0;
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
  try {
    const res = await getAiJob(jobId.value, pipelineVersion.value === 'layered');
    if (stopped) return;
    job.value = res.data;
    if (res.data.status === 'succeeded' || res.data.status === 'done') {
      initializeCandidates(res.data);
      stopPolling();
      void loadReviewPreview(res.data.job_id);
    } else if (!canPollStatus.value && res.data.status !== 'queued' && res.data.status !== 'running') {
      stopPolling();
    }
  } catch (err) {
    studioError.value = err instanceof Error ? err.message : '任务查询失败';
    stopPolling();
  }
  if (polling.value && !stopped) {
    pollTimer = setTimeout(() => { void pollJob(); }, 800);
  }
}

async function startJob(forceOverride?: boolean) {
  const content = text.value.trim();
  if (!content || starting.value) return;
  if (!selectedKinds.value.length) {
    studioError.value = '请至少选择一种候选类型';
    return;
  }
  if (aiSettings.value?.is_external && !allowExternal.value) {
    studioError.value = '未同意外发：外部模型不会收到材料，当前仅本地功能可用';
    return;
  }
  studioError.value = '';
  aiStateError.value = null;
  starting.value = true;
  try {
    const res = await createMaterialJob({
      text: content,
      module_id: moduleId.value ? Number(moduleId.value) : null,
      kinds: selectedKinds.value.length < 4 ? [...selectedKinds.value] : null,
      allow_external: allowExternal.value || Boolean(aiSettings.value && !aiSettings.value.is_external),
      ...(pipelineVersion.value === 'layered' ? { pipeline_version: 'layered' as const } : {}),
      extraction_mode: pipelineVersion.value === 'layered' ? 'balanced' : extractionMode.value,
      document_type: documentType.value || null,
      force_extract: Boolean(forceOverride),
      do_infer_risk: doInferRisk.value,
      ...(maxCostYuan.value ? { max_cost_yuan: Number(maxCostYuan.value) } : {}),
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
    viewMode.value = 'edit';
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

async function resumeLastReview() {
  const ptr = lastReviewPointer.value;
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
    if (res.data.result?.text) text.value = res.data.result.text;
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

function onFileChange(ev: Event) {
  const inputEl = ev.target as HTMLInputElement;
  const file = inputEl.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    text.value = String(reader.result ?? '');
  };
  reader.onerror = () => {
    studioError.value = '本地文件读取失败';
  };
  reader.readAsText(file, 'utf-8');
  inputEl.value = '';
}

function reportSaveError(err: unknown) {
  saveStatus.value = 'error';
  if (!saveErrorMessage.value) {
    saveErrorMessage.value = `本地自动保存失败，关闭弹窗前请及时处理：${err instanceof Error ? err.message : '存储空间不足或不可用'}`;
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
  if (layered.value && value === 'accepted' && !readyToApply(cid)) {
    const c = allCandidates.value.find(item => item.candidate_id === cid);
    if (c) openDetail(c);
    return;
  }
  if (layered.value && value === 'accepted') acceptedPreviews.value[cid] = previewById.value[cid].preview_token!;
  else delete acceptedPreviews.value[cid];
  const next = { ...decisions.value, [cid]: value };
  decisions.value = next;
  pruneSelectedRelations();
}

function setBatchDecisions(cids: string[], value: ReviewDecision) {
  const ids = cids.filter((id) => {
    if (appliedSet.value.has(id)) return false;
    if (!layered.value) return true;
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

function acceptHighTrust() {
  const ids = highTrustReviewCandidates(allCandidates.value, previewById.value).map((c) => c.candidate_id);
  setBatchDecisions(ids, 'accepted');
}

function clearReviewFilter() {
  activeTab.value = 'pending';
  kindFilter.value = '';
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
  if (info.reason === '需先勾选两端候选') return '需先接受关系两端的候选';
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

function relationCountFor(cid: string): number {
  const preview = previewById.value[cid];
  if (preview && previewRelations.value.length) {
    return relationsForCandidate(cid, previewRelations.value).length + preview.existing_relations.length;
  }
  return relationsForCandidate(cid, jobRelations.value).length + (preview?.existing_relations.length ?? 0);
}

function existingRelationCountFor(cid: string): number {
  return previewById.value[cid]?.existing_relations.length ?? 0;
}

function updateDraft(cid: string, patch: Partial<MaterialDraft>) {
  const current = drafts.value[cid];
  if (!current) return;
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

function locateEvidence(cand: MaterialCandidate, idx = 0) {
  analysisEvidence.value = null;
  activeCandidateId.value = cand.candidate_id;
  const total = evidencesForCandidate(cand).length;
  activeEvidenceIdx.value = total ? Math.min(Math.max(idx, 0), total - 1) : 0;
  viewMode.value = 'highlight';
  highlightScrollTick.value += 1;
}

function locateEvidenceFromDrawer(idx: number) {
  if (!detailCandidate.value) return;
  locateEvidence(detailCandidate.value, idx);
  detailOpen.value = false;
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
  decisions.value = nextDecisions;
  pruneSelectedRelations();
  activeCandidateId.value = primary.candidate_id;
  activeEvidenceIdx.value = 0;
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
  if (!layered.value) return next;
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
    if (layered.value && !targetIds.every(id => readyToApply(id) && acceptedPreviews.value[id] === previewById.value[id]?.preview_token)) {
      await loadReviewPreview();
      throw new Error('已刷新预览，请核对变更后再次提交');
    }
    const selected = targetIds
      .map((cid) => allCandidates.value.find((c) => c.candidate_id === cid))
      .filter((c): c is MaterialCandidate => Boolean(c))
      .map((cand) => ({ candidate_id: cand.candidate_id, overrides: overridesFor(cand),
        ...(layered.value ? { preview_token: acceptedPreviews.value[cand.candidate_id] } : {}) }));
    const relations = selectedRelationObjects(
      jobRelations.value, selectedRelationIndices.value, allCandidates.value, selectedIds.value,
    );
    const rev = await freshWorkspaceRevision();
    if (layered.value && selected.some(item => item.preview_token !== acceptedPreviews.value[item.candidate_id])) {
      throw new Error('提交前内容已变更，请重新预览');
    }
    const res = await applyMaterial(
      { job_id: jobId.value, selected, relations, ...(moduleId.value ? { module_id: Number(moduleId.value) } : {}) },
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

function setVirtualRowRef(el: Element | ComponentPublicInstance | null) {
  if (el instanceof HTMLElement) rowVirtualizer.value.measureElement(el);
}

function onDetailConflictPick(field: string, value: string) {
  if (detailCandidate.value) onMergeConflictPick(detailCandidate.value, field, value);
}

function itemCandidate(row: VirtualRow): MaterialCandidate {
  return row.type === 'item' ? row.candidate : row.items[0];
}

function groupRow(row: VirtualRow): Extract<VirtualRow, { type: 'group' }> {
  return row as Extract<VirtualRow, { type: 'group' }>;
}

onMounted(async () => {
  lastReviewPointer.value = loadLastMaterialReview();
  window.addEventListener('pagehide', saveReviewNow);
  try {
    const res = await getAiSettings();
    aiSettings.value = res.data;
    allowExternal.value = !res.data.is_external;
  } catch (err) {
    aiSettingsError.value = err instanceof Error ? err.message : '';
  }
  if (!workspace.modules.length) {
    try {
      const { apiClient } = await import('../../api/client');
      const res = await apiClient.bootstrap();
      workspace.applyBootstrap(res.data, res.revision ?? undefined);
    } catch (err) {
      if (!aiSettingsError.value) aiSettingsError.value = err instanceof Error ? err.message : '';
    }
  }
});

onBeforeUnmount(() => {
  stopped = true;
  stopPolling();
  clearSinglePreviewTimers();
  if (saveTimer) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
  window.removeEventListener('pagehide', saveReviewNow);
  saveReviewNow();
});

defineExpose({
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

    <div v-if="showResumeBar && lastReviewPointer" class="resume-review-bar surface-card" data-testid="resume-review-bar" role="region" aria-label="继续上次审阅">
      <span class="resume-review-text">
        上次审阅<span v-if="resumeTimeText"> · {{ resumeTimeText }}</span>
      </span>
      <div class="resume-review-actions">
        <UiButton size="sm" variant="secondary" :loading="resumingLast" data-testid="resume-last-review" @click="resumeLastReview">继续上次审阅</UiButton>
        <UiButton size="sm" variant="ghost" data-testid="dismiss-resume-review" aria-label="关闭上次审阅提示" @click="dismissedResumeBar = true">关闭</UiButton>
      </div>
    </div>

    <section class="studio-toolbar surface-card" aria-label="整理参数">
      <div class="toolbar-grid">
        <label class="field-label">
          <span>模块范围</span>
          <select v-model="moduleId" class="form-select" data-testid="material-module">
            <option value="">全部模块</option>
            <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
          </select>
        </label>
        <fieldset class="kind-field">
          <legend class="field-caption">类型偏好</legend>
          <div class="kind-checks">
            <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('requirement')" data-testid="kind-requirement" @change="toggleKind('requirement', ($event.target as HTMLInputElement).checked)" />需求</label>
            <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('task')" @change="toggleKind('task', ($event.target as HTMLInputElement).checked)" />任务</label>
            <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('risk')" @change="toggleKind('risk', ($event.target as HTMLInputElement).checked)" />风险</label>
            <label class="check-inline"><input type="checkbox" :checked="selectedKinds.includes('agenda')" @change="toggleKind('agenda', ($event.target as HTMLInputElement).checked)" />事项</label>
          </div>
        </fieldset>
        <label class="field-label budget-field">
          <span>预算上限（元）</span>
          <input v-model="maxCostYuan" type="number" min="0" step="0.01" class="form-input" placeholder="不限" data-testid="material-max-cost" />
        </label>
      </div>
      <div class="toolbar-v5-row">
        <label v-if="isTest" class="field-label">分析方式
          <select v-model="pipelineVersion" class="form-select v5-select" data-testid="pipeline-version" :disabled="isJobActive">
            <option value="v11">经典分析</option>
            <option value="layered">分层分析（试用）</option>
          </select>
        </label>
        <label v-if="pipelineVersion === 'v11'" class="field-label">抽取模式
          <select v-model="extractionMode" class="form-select v5-select" data-testid="material-extraction-mode">
            <option value="balanced">均衡模式</option>
            <option value="high_recall">高召回</option>
          </select>
        </label>
        <label class="field-label">文档类型
          <select v-model="documentType" class="form-select v5-select" data-testid="material-document-type">
            <option v-for="opt in DOCUMENT_TYPE_OPTIONS" :key="opt.value || 'auto'" :value="opt.value">{{ opt.label }}</option>
          </select>
        </label>
        <label class="check-inline v5-check"><input v-model="doInferRisk" type="checkbox" data-testid="material-do-infer-risk" />风险预判</label>
      </div>
      <div class="toolbar-bottom">
        <label class="consent-label">
          <input v-model="allowExternal" type="checkbox" data-testid="material-consent" />
          <span>允许将输入材料发送至 DeepSeek 进行整理（会产生 token 费用）</span>
        </label>
        <div class="toolbar-run-group">
          <span v-if="pipelineVersion === 'layered'" class="cost-estimate tabular">
            V4.1 Flash · 全流程暂估 ¥{{ costEstimate.low }}–{{ costEstimate.high }} · 样本不足，按配置费率测算
          </span>
          <span v-else class="cost-estimate tabular">约 {{ text.trim().length }} 字 · 预估 {{ costEstimate.tokens }} tokens · 约 ¥{{ costEstimate.yuan }}</span>
          <UiButton variant="primary" size="sm" :loading="starting" :disabled="!text.trim() || isJobActive" data-testid="material-start" @click="startJob()">开始整理</UiButton>
        </div>
      </div>
      <p v-if="aiSettingsError" class="error-text" role="alert">{{ aiSettingsError }}</p>
    </section>

    <div v-if="aiStateError" class="ai-gate-card" data-testid="material-ai-gate" role="alert">
      <strong>{{ aiStateError.code === 'ai_not_configured' ? '模型未配置，AI 功能不可用；本地预检仍可用' : '需要外发授权才能调用外部模型' }}</strong>
      <p>{{ aiStateError.message }}</p>
      <RouterLink to="/settings?tab=ai" class="gate-link">前往 AI 设置</RouterLink>
    </div>

    <section v-if="job" class="job-progress-card surface-card" data-testid="material-job-progress" aria-label="任务进度">
      <div class="job-progress-head">
        <div class="job-badges">
          <UiBadge :variant="job.status === 'succeeded' || job.status === 'done' ? 'ok' : job.status === 'failed' || job.status === 'cancelled' ? 'danger' : job.status === 'paused_budget' ? 'warn' : 'info'" data-testid="material-job-status">{{ job.status }}</UiBadge>
          <span class="job-step-text">{{ job.progress_message || job.status }}</span>
        </div>
        <div class="job-actions">
          <UiTag v-if="triageView.hasTriage || triageView.mode !== 'balanced'" data-testid="material-mode-tag">{{ triageView.mode === 'high_recall' ? '高召回' : '均衡' }}</UiTag>
          <UiTag v-if="triageView.documentTypeLabel" data-testid="material-doctype-tag">{{ triageView.documentTypeLabel }}</UiTag>
          <span v-if="tokenUsage" class="usage-text tabular" data-testid="material-token-usage">本次 tokens {{ tokenUsage.tokens }} · {{ layered ? '按费率估算 ' : '' }}¥{{ tokenUsage.costYuan }}</span>
          <UiButton v-if="isJobActive" size="sm" variant="secondary" data-testid="material-cancel" @click="onCancelJob">取消任务</UiButton>
        </div>
      </div>
      <div class="progress-track" role="progressbar" aria-label="材料整理进度" :aria-valuenow="Math.round((job.progress || 0) * 100)" aria-valuemin="0" aria-valuemax="100">
        <div class="progress-fill" :style="{ width: `${Math.min(100, Math.max(0, (job.progress || 0) * 100))}%` }" />
      </div>
      <p v-if="job.error" class="error-text" role="alert">{{ job.error.message || job.error.code || '任务失败' }}</p>
      <div v-if="job.status === 'paused_budget'" class="resume-bar" data-testid="material-budget-paused">
        <span class="budget-fact">当前 AI 预算已用尽，任务暂停且不会继续调用模型。</span>
        <label class="resume-label">追加预算（元）<input v-model="extraBudget" type="number" min="0.01" step="0.1" class="form-input resume-input" data-testid="resume-budget-input" /></label>
        <UiButton size="sm" variant="primary" :loading="resuming" data-testid="resume-budget-btn" @click="onResumeJob">追加预算继续</UiButton>
      </div>
      <details v-if="layered && usageRows.length" class="usage-details">
        <summary>分阶段用量 · 缓存复用 {{ job.result?.stats?.cache_hits ?? 0 }} 次</summary>
        <div v-for="row in usageRows" :key="row.purpose + row.status + row.model" class="usage-line">
          <span>{{ stageName(row.purpose) }} · {{ row.model }} · {{ row.calls }} 次调用</span>
          <span>{{ row.tokens }} tokens · {{ row.status === 'settled' ? '估算' : '待结算' }} ¥{{ row.yuan.toFixed(4) }}</span>
        </div>
      </details>
      <div v-if="stageStats.length" class="stage-stats-bar" data-testid="material-stage-stats" aria-label="整理阶段统计">
        <div v-for="st in stageStats" :key="st.key" class="stage-stat" :data-stat="st.key" data-testid="stage-stat-item">
          <span class="stage-stat-label">{{ st.label }}</span>
          <strong class="stage-stat-value tabular">{{ st.value }}</strong>
        </div>
      </div>
    </section>

    <section v-if="showSkipSummary" class="skip-summary-card surface-card" data-testid="material-skip-summary" aria-label="文档摘要与强制提取">
      <div class="skip-summary-head">
        <UiBadge variant="warn">已跳过条目抽取</UiBadge>
        <UiTag v-if="triageView.documentTypeLabel">{{ triageView.documentTypeLabel }}</UiTag>
        <UiButton variant="primary" size="sm" :loading="starting" :disabled="isJobActive" data-testid="material-force-extract" @click="startJob(true)">强制提取</UiButton>
      </div>
      <p v-if="triageView.summary" class="doc-summary" data-testid="document-summary">{{ triageView.summary }}</p>
    </section>

    <p v-if="studioError" class="studio-error-banner" role="alert" data-testid="material-error">{{ studioError }}</p>
    <div v-if="saveErrorMessage" class="save-error-banner" role="alert" data-testid="review-save-error">
      <span>{{ saveErrorMessage }}</span>
      <UiButton size="sm" variant="secondary" data-testid="dismiss-save-error" @click="saveErrorMessage = ''">知道了</UiButton>
    </div>

    <details v-if="analysis && !showSkipSummary" class="surface-card analysis-block" open data-testid="material-analysis">
      <summary>全文分析 · {{ sections.length }} 个议题 · {{ analysis.facts.length }} 条事实</summary>
      <p v-if="analysis.incomplete" class="error-text" role="alert">
        部分内容未核实，{{ job?.result?.failed_chunks?.length ?? 0 }} 处处理异常，{{ analysis.quarantine.length }} 条引文待核对。请对照原文。
      </p>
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
    <div class="studio-split">
      <section class="source-panel surface-card" aria-label="原文材料">
        <div class="panel-head">
          <h2 class="panel-heading">原文材料</h2>
          <div class="head-controls">
            <div class="view-toggle" role="group" aria-label="原文视图切换">
              <button type="button" class="toggle-btn" :class="{ 'is-active': viewMode === 'edit' }" data-testid="view-edit-btn" @click="viewMode = 'edit'">编辑原文</button>
              <button type="button" class="toggle-btn" :class="{ 'is-active': viewMode === 'highlight' }" data-testid="view-highlight-btn" @click="viewMode = 'highlight'">查看高亮</button>
            </div>
            <label class="file-btn">
              读取本地 txt/md
              <input type="file" accept=".txt,.md,text/plain,text/markdown" class="sr-only-file" data-testid="material-file-input" @change="onFileChange" />
            </label>
          </div>
        </div>
        <textarea
          v-show="viewMode === 'edit'"
          v-model="text"
          class="source-textarea"
          rows="22"
          aria-label="材料原文输入"
          placeholder="粘贴会议记录、聊天记录或工作简报"
          data-testid="material-text"
        />
        <div v-show="viewMode === 'highlight'" ref="highlightPaneRef" class="highlight-pane" data-testid="material-highlight-pane">
          <template v-for="seg in highlightSegments" :key="seg.key">
            <mark v-if="seg.active" class="evidence-mark evidence-mark-active" data-testid="evidence-mark">{{ seg.text }}</mark>
            <mark v-else-if="seg.highlighted" class="evidence-mark evidence-mark-secondary" data-testid="evidence-mark-secondary">{{ seg.text }}</mark>
            <span v-else>{{ seg.text }}</span>
          </template>
        </div>
        <div v-if="activeCandidate && activeEvidences.length" class="evidence-nav" aria-label="候选出处逐条跳转">
          <UiButton
            v-for="(ev, idx) in activeEvidences"
            :key="`${activeCandidate.candidate_id}-ev-${ev.evidence_id ?? idx}`"
            size="sm"
            :variant="idx === activeEvidenceIdx && viewMode === 'highlight' ? 'primary' : 'ghost'"
            :data-ev-idx="idx"
            :aria-label="`出处 ${idx + 1}，跳转到对应原文${ev.status ? `（${ev.status}）` : ''}`"
            data-testid="evidence-jump-btn"
            @click="locateEvidence(activeCandidate, idx)"
          >出处 {{ idx + 1 }}</UiButton>
        </div>
      </section>

      <section class="candidate-panel surface-card review-controls" aria-label="候选审阅列表">
        <div v-if="layered" class="layer-tabs" role="group" aria-label="线索分层">
          <UiButton v-for="tab in layers" :key="tab.id" size="sm" :variant="layer === tab.id ? 'primary' : 'ghost'"
            :aria-pressed="layer === tab.id" :data-testid="'layer-' + tab.id" @click="switchLayer(tab.id)">
            {{ tab.label }} ({{ allCandidates.filter(c => layerOf(c) === tab.id).length }})
          </UiButton>
        </div>
        <div class="review-progress-wrap" data-testid="review-progress">
          <div class="review-progress-stats">
            <div class="review-stat" data-stat="pending"><span>待处理</span><strong class="tabular" data-testid="count-pending">{{ decisionCounts.pending }}</strong></div>
            <div class="review-stat" data-stat="accepted"><span>已接受</span><strong class="tabular" data-testid="count-accepted">{{ decisionCounts.accepted }}</strong></div>
            <div class="review-stat" data-stat="rejected"><span>已拒绝</span><strong class="tabular" data-testid="count-rejected">{{ decisionCounts.rejected }}</strong></div>
            <div class="review-stat" data-stat="applied"><span>已写入</span><strong class="tabular" data-testid="count-applied">{{ decisionCounts.applied }}</strong></div>
          </div>
          <span class="autosave-status" :data-state="saveStatus" data-testid="autosave-status">{{ saveStatusText }}</span>
        </div>

        <div class="candidate-head review-filter-head">
          <div class="cand-tabs" role="tablist" aria-label="按人工决定筛选">
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'pending' }" :aria-selected="activeTab === 'pending'" data-testid="tab-pending" @click="activeTab = 'pending'">待处理 ({{ decisionCounts.pending }})</button>
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'accepted' }" :aria-selected="activeTab === 'accepted'" data-testid="tab-accepted" @click="activeTab = 'accepted'">已接受 ({{ decisionCounts.accepted }})</button>
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'rejected' }" :aria-selected="activeTab === 'rejected'" data-testid="tab-rejected" @click="activeTab = 'rejected'">已拒绝 ({{ decisionCounts.rejected }})</button>
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'all' }" :aria-selected="activeTab === 'all'" data-testid="tab-all" @click="activeTab = 'all'">全部 ({{ layerCandidates.length }})</button>
          </div>
          <div class="review-secondary-filters">
            <select v-model="kindFilter" class="form-select review-kind-select" aria-label="类型筛选" data-testid="review-kind-filter">
              <option v-for="opt in REVIEW_KIND_OPTIONS" :key="opt.value || 'all'" :value="opt.value">{{ opt.label }}</option>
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
          <span class="selected-count tabular" data-testid="batch-checked-count">已勾选 {{ checkedIds.length }}</span>
          <div class="batch-actions">
            <UiButton size="sm" variant="secondary" :disabled="!checkedIds.length" data-testid="batch-accept" @click="setBatchDecisionForChecked('accepted')">批量接受</UiButton>
            <UiButton size="sm" variant="secondary" :disabled="!checkedIds.length" data-testid="batch-reject" @click="setBatchDecisionForChecked('rejected')">批量拒绝</UiButton>
            <UiButton size="sm" variant="ghost" :disabled="!checkedIds.length" data-testid="batch-pending" @click="setBatchDecisionForChecked('pending')">标为待处理</UiButton>
            <UiButton
              size="sm"
              variant="secondary"
              :disabled="!allCandidates.length || (previewLoading && !Object.keys(previewById).length)"
              :loading="previewLoading && !Object.keys(previewById).length"
              data-testid="select-high-trust"
              @click="acceptHighTrust"
            >接受高可信</UiButton>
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
              <UiButton v-if="job" size="sm" variant="secondary" @click="viewMode = 'edit'">返回编辑原文</UiButton>
            </template>
          </UiEmptyState>
          <UiEmptyState v-else-if="!virtualRows.length" title="当前筛选暂无候选" compact>
            <template #actions>
              <UiButton size="sm" variant="secondary" data-testid="clear-review-filter" @click="clearReviewFilter">清除筛选</UiButton>
            </template>
          </UiEmptyState>
          <div v-else class="virtual-canvas" :style="{ height: `${virtualTotalSize}px` }">
            <div
              v-for="vRow in virtualItems"
              :key="String(vRow.key)"
              :ref="setVirtualRowRef"
              class="virtual-row"
              :data-index="vRow.index"
              :style="{ transform: `translateY(${vRow.start}px)` }"
            >
              <template v-if="virtualRows[vRow.index]">
                <div
                  v-if="virtualRows[vRow.index].type === 'group'"
                  class="cand-group-head"
                  :data-group="groupRow(virtualRows[vRow.index]).groupKey"
                  data-testid="candidate-group"
                >
                  <strong class="cand-group-title">{{ groupRow(virtualRows[vRow.index]).label }}</strong>
                  <span class="cand-group-count tabular">{{ groupRow(virtualRows[vRow.index]).count }}</span>
                  <UiButton
                    size="sm"
                    variant="ghost"
                    :data-group-select="groupRow(virtualRows[vRow.index]).groupKey"
                    @click="setBatchChecked(groupRow(virtualRows[vRow.index]).items, true)"
                  >勾选本组</UiButton>
                </div>
                <MaterialDecisionCard
                  v-else
                  :candidate="itemCandidate(virtualRows[vRow.index])"
                  :draft="drafts[itemCandidate(virtualRows[vRow.index]).candidate_id]"
                  :preview="previewById[itemCandidate(virtualRows[vRow.index]).candidate_id] ?? null"
                  :decision="decisions[itemCandidate(virtualRows[vRow.index]).candidate_id] ?? 'pending'"
                  :checked="checkedSet.has(itemCandidate(virtualRows[vRow.index]).candidate_id)"
                  :applied="appliedSet.has(itemCandidate(virtualRows[vRow.index]).candidate_id)"
                  :active="viewMode === 'highlight' && activeCandidateId === itemCandidate(virtualRows[vRow.index]).candidate_id"
                  :relation-count="relationCountFor(itemCandidate(virtualRows[vRow.index]).candidate_id)"
                  :existing-relation-count="existingRelationCountFor(itemCandidate(virtualRows[vRow.index]).candidate_id)"
                  :evidence-quote="evidencesForCandidate(itemCandidate(virtualRows[vRow.index]))[0]?.quote ?? ''"
                  :merged-label="mergedLabels[itemCandidate(virtualRows[vRow.index]).candidate_id]"
                  @check="toggleCheck(itemCandidate(virtualRows[vRow.index]).candidate_id, $event)"
                  @decision="setDecision(itemCandidate(virtualRows[vRow.index]).candidate_id, $event)"
                  @detail="openDetail(itemCandidate(virtualRows[vRow.index]))"
                  @locate="locateEvidence(itemCandidate(virtualRows[vRow.index]), 0)"
                />
              </template>
            </div>
          </div>
        </div>
      </section>
    </div>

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
        <strong>待写入已接受 {{ pendingApplyIds.length }} 项</strong>
        <span class="override-hint">已写入 {{ appliedIds.length }} 项</span>
        <span v-if="hasFailedReceipt" class="override-hint">失败项保持已接受可重试</span>
      </div>
      <UiButton variant="primary" :disabled="pendingApplyIds.length === 0 || isJobActive" :loading="applying" data-testid="material-apply" @click="onApply">
        写入已接受 ({{ pendingApplyIds.length }})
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
      :stages="detailStages"
      :cluster-count="detailClusterCount"
      :merged-label="detailCandidate ? mergedLabels[detailCandidate.candidate_id] : ''"
      :merge-conflicts="detailMergeConflicts"
      @update:open="detailOpen = $event"
      @patch-draft="detailCandidate && updateDraft(detailCandidate.candidate_id, $event)"
      @decision="detailCandidate && setDecision(detailCandidate.candidate_id, $event)"
      @locate="locateEvidenceFromDrawer"
      @merge="detailCandidate && mergeCluster(detailCandidate)"
      @conflict-pick="onDetailConflictPick"
    />
  </div>
</template>

<style scoped>
.material-studio { display: flex; flex-direction: column; gap: var(--space-4); padding-bottom: 80px; font-size: var(--fs-md); }
.studio-toolbar { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.toolbar-grid { display: grid; grid-template-columns: minmax(180px, 1fr) auto 160px; gap: var(--space-4); align-items: end; }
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
.toolbar-run-group { display: inline-flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.consent-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--text); cursor: pointer; }
.cost-estimate { font-size: var(--fs-xs); color: var(--secondary); }
.resume-review-bar { padding: var(--space-2) var(--space-4); display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); border-left: 3px solid var(--primary); }
.resume-review-text { font-size: var(--fs-xs); color: var(--text); }
.resume-review-actions { display: flex; align-items: center; gap: var(--space-2); }
.ai-gate-card { padding: var(--space-4); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.ai-gate-card p { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.gate-link { color: var(--primary); font-size: var(--fs-sm); font-weight: 600; }
.job-progress-card { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.job-progress-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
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
.studio-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--space-4); align-items: start; }
.source-panel, .candidate-panel { display: flex; flex-direction: column; min-width: 0; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.panel-heading { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.head-controls { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.view-toggle { display: inline-flex; border: 1px solid var(--line); border-radius: var(--radius-sm); overflow: hidden; }
.toggle-btn { min-height: 32px; padding: 0 var(--space-3); border: 0; background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.toggle-btn.is-active { background: var(--accent-soft); color: var(--primary); font-weight: 600; }
.toggle-btn:focus-visible, .cand-tab:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
.file-btn { display: inline-flex; align-items: center; min-height: 32px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); font-size: var(--fs-xs); color: var(--secondary); cursor: pointer; background: var(--surface); }
.sr-only-file { position: absolute; width: 1px; height: 1px; opacity: 0; }
.source-textarea, .highlight-pane { margin: var(--space-4); width: calc(100% - 2 * var(--space-4)); min-height: 480px; box-sizing: border-box; padding: var(--space-4); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-md); line-height: 1.8; font-family: inherit; }
.source-textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.highlight-pane { overflow-y: auto; max-height: 600px; white-space: pre-wrap; overflow-wrap: anywhere; margin-bottom: 0; }
.evidence-mark { padding: 1px 0; border-radius: 2px; }
.evidence-mark-active { background: var(--warn-soft); color: var(--text); box-shadow: inset 0 -2px 0 var(--warn); outline: 1px solid var(--warn); }
.evidence-mark-secondary { background: var(--warn-soft); color: var(--text); text-decoration: underline; text-decoration-color: var(--warn); text-decoration-thickness: 2px; text-underline-offset: 3px; }
.evidence-nav { display: flex; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-3) var(--space-4); }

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
.review-progress-wrap { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); }
.review-progress-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); overflow: hidden; }
.review-stat { display: flex; align-items: center; justify-content: space-between; gap: var(--space-1); padding: var(--space-2) var(--space-3); font-size: var(--fs-xs); color: var(--secondary); border-right: 1px solid var(--line); }
.review-stat:last-child { border-right: 0; }
.review-stat strong { color: var(--ink); font-size: var(--fs-md); font-weight: 600; }
.autosave-status { font-size: var(--fs-xs); color: var(--secondary); }
.autosave-status[data-state="saved"] { color: var(--ok); }
.autosave-status[data-state="error"] { color: var(--danger); }
.candidate-head { display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); }
.cand-tabs { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.cand-tab { min-height: 32px; padding: var(--space-1) var(--space-3); border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.cand-tab.is-active { background: var(--accent-soft); color: var(--primary); border-color: var(--line); font-weight: 600; }
.review-secondary-filters { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.review-kind-select { width: 128px; }
.review-search { flex: 1 1 160px; }
.batch-select-bar { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-3); padding: var(--space-2) var(--space-4); border-bottom: 1px solid var(--line); }
.batch-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1); margin-left: auto; }
.batch-check-label { min-height: 32px; }
.selected-count { font-size: var(--fs-xs); color: var(--secondary); }
.cand-group-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-1) var(--space-1) var(--space-2); box-sizing: border-box; background: var(--surface); }
.cand-group-title { font-size: var(--fs-sm); color: var(--text); font-weight: 600; }
.cand-group-count { font-size: var(--fs-xs); color: var(--secondary); }
.preview-warning { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); margin: var(--space-2) var(--space-3) 0; padding: var(--space-2) var(--space-3); border: 1px solid var(--warn); border-radius: var(--radius-sm); color: var(--text); font-size: var(--fs-xs); background: var(--warn-soft); }
.preview-loading-text { padding: var(--space-2) var(--space-4) 0; font-size: var(--fs-xs); color: var(--secondary); }
.candidate-virtual-scroll { position: relative; height: 680px; overflow-y: auto; overflow-x: hidden; padding: var(--space-3); box-sizing: border-box; }
.virtual-canvas { position: relative; width: 100%; min-width: 0; }
.virtual-row { position: absolute; top: 0; left: 0; width: 100%; box-sizing: border-box; padding-bottom: var(--space-2); }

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
  .studio-split { grid-template-columns: minmax(0, 1fr); }
  .toolbar-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 640px) {
  .studio-toolbar, .apply-result-card { padding: var(--space-3); }
  .kind-checks { gap: var(--space-2) var(--space-3); }
  .toolbar-run-group { width: 100%; justify-content: space-between; }
  .panel-head { padding: var(--space-3); }
  .source-textarea, .highlight-pane { margin: var(--space-3); width: calc(100% - 2 * var(--space-3)); min-height: 320px; padding: var(--space-3); }
  .review-progress-wrap, .candidate-head, .batch-select-bar { padding: var(--space-3); }
  .review-progress-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .review-stat:nth-child(2) { border-right: 0; }
  .review-stat:nth-child(1), .review-stat:nth-child(2) { border-bottom: 1px solid var(--line); }
  .review-kind-select { flex: 1 1 110px; width: auto; }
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
</style>
