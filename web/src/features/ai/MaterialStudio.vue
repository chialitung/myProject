<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ApiError } from '../../api/client';
import {
  applyMaterial,
  cancelAiJob,
  createMaterialJob,
  freshWorkspaceRevision,
  getAiJob,
  getAiSettings,
  resumeAiJob,
} from '../../api/ai';
import type { AiJobData, AiSettings, MaterialApplyResponse, MaterialCandidate } from '../../api/ai';
import { UiBadge, UiButton, UiEmptyState, UiTag } from '../../components/ui';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useWorkspaceStore } from '../../stores/workspace';
import { notifyRecordsChanged } from '../records/recordCache';
import {
  buildHighlightSegments,
  candidateEvidenceList,
  candidateQuote,
  candidateTitle,
  mergeMaterialCandidates,
  resolveEvidenceRange,
} from './materialLogic';
import { reasonLabel } from './reasonLabels';

interface CandidateDraft {
  title: string;
  module_id: string;
  stage_id: string;
  extra: Record<string, unknown>;
}

const props = defineProps<{
  openRecord?: (kind: string, id: number) => void;
}>();

const workspace = useWorkspaceStore();
const drawerStack = useDrawerStack();

const text = ref('');
const viewMode = ref<'edit' | 'highlight'>('edit');
const moduleId = ref<string>('');
const selectedKinds = ref<string[]>(['task', 'risk', 'agenda']);
const allowExternal = ref(false);
const maxCostYuan = ref<string>('');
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

const activeTab = ref<'accepted' | 'needs_review' | 'rejected'>('accepted');
const selectedIds = ref<string[]>([]);
const drafts = ref<Record<string, CandidateDraft>>({});
const mergedAwayIds = ref<string[]>([]);
const mergedLabels = ref<Record<string, string>>({});
const activeCandidateId = ref('');
const activeEvidenceIdx = ref(0);
const applyResult = ref<MaterialApplyResponse | null>(null);
const applying = ref(false);
const highlightScrollTick = ref(0);

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let stopped = false;

const modules = computed(() => (workspace.modules.length ? workspace.modules : []));

const stagesForModule = computed(() => {
  const mid = Number(moduleId.value);
  if (!mid) return workspace.stages;
  const mod = modules.value.find((m) => Number(m.id) === mid);
  return mod?.stages ?? [];
});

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

const groupCounts = computed(() => ({
  accepted: allCandidates.value.filter((c) => c.status === 'accepted').length,
  needs_review: allCandidates.value.filter((c) => c.status === 'needs_review').length,
  rejected: allCandidates.value.filter((c) => c.status === 'rejected').length,
}));

const visibleCandidates = computed(() => allCandidates.value.filter((c) => c.status === activeTab.value));

const activeJobStatus = computed(() => job.value?.status ?? '');
const isJobActive = computed(() => activeJobStatus.value === 'queued' || activeJobStatus.value === 'running' || activeJobStatus.value === 'pending');
const canPollStatus = computed(() => isJobActive.value);

const sourceText = computed(() => job.value?.result?.text || text.value);

const activeCandidate = computed(() => allCandidates.value.find((c) => c.candidate_id === activeCandidateId.value) ?? null);

const highlightRanges = computed(() => {
  const cand = activeCandidate.value;
  if (!cand) return [];
  const evs = candidateEvidenceList(cand);
  return evs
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
  return { tokens, yuan: yuan.toFixed(4) };
});

const appliedCount = computed(() => applyResult.value?.applied_count ?? 0);
const failedResults = computed(() => applyResult.value?.results.filter((r) => r.status !== 'applied') ?? []);

watch(moduleId, () => {
  for (const c of allCandidates.value) {
    const d = drafts.value[c.candidate_id];
    if (!d) continue;
    if (d.stage_id) {
      const st = stagesForModule.value.find((s) => String(s.id) === d.stage_id);
      if (!st) d.stage_id = '';
    }
  }
});

watch(highlightScrollTick, async () => {
  await nextTick();
  document.querySelector('.highlight-pane mark.evidence-mark-active')?.scrollIntoView({ block: 'center', behavior: 'auto' });
});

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

async function pollJob() {
  if (!jobId.value || stopped) return;
  polling.value = true;
  try {
    const res = await getAiJob(jobId.value);
    job.value = res.data;
    if (res.data.status === 'succeeded' || res.data.status === 'done') {
      initializeCandidates(res.data);
      stopPolling();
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

function initializeCandidates(j: AiJobData) {
  const rejected = Array.isArray(j.result?.rejected_candidates) ? j.result.rejected_candidates : [];
  const all = [...(j.candidates ?? []), ...rejected];
  const nextDrafts: Record<string, CandidateDraft> = {};
  for (const c of all) {
    nextDrafts[c.candidate_id] = drafts.value[c.candidate_id] ?? {
      title: candidateTitle(c),
      module_id: c.data?.module_id ? String(c.data.module_id) : '',
      stage_id: c.data?.stage_id ? String(c.data.stage_id) : '',
      extra: {},
    };
  }
  drafts.value = nextDrafts;
  selectedIds.value = all.filter((c) => c.status === 'accepted').map((c) => c.candidate_id);
  if (!all.some((c) => c.status === 'accepted' && activeTab.value === 'accepted')) {
    if (all.some((c) => c.status === 'needs_review')) activeTab.value = 'needs_review';
  }
  if (all.length) {
    activeCandidateId.value = all[0].candidate_id;
  }
}

async function startJob() {
  const content = text.value.trim();
  if (!content || starting.value) return;
  studioError.value = '';
  aiStateError.value = null;
  applyResult.value = null;
  mergedAwayIds.value = [];
  mergedLabels.value = {};
  drafts.value = {};
  selectedIds.value = [];
  if (aiSettings.value?.is_external && !allowExternal.value) {
    studioError.value = '未同意外发：外部模型不会收到材料，当前仅本地功能可用';
    return;
  }
  starting.value = true;
  try {
    const res = await createMaterialJob({
      text: content,
      module_id: moduleId.value ? Number(moduleId.value) : null,
      kinds: selectedKinds.value.length && selectedKinds.value.length < 3 ? selectedKinds.value : null,
      allow_external: allowExternal.value || Boolean(aiSettings.value && !aiSettings.value.is_external),
      ...(maxCostYuan.value ? { max_cost_yuan: Number(maxCostYuan.value) } : {}),
    });
    jobId.value = res.data.job_id;
    job.value = null;
    viewMode.value = 'edit';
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

function isSelected(cid: string) {
  return selectedIds.value.includes(cid);
}

function toggleSelect(cid: string, checked: boolean) {
  if (checked) {
    if (!selectedIds.value.includes(cid)) selectedIds.value = [...selectedIds.value, cid];
  } else {
    selectedIds.value = selectedIds.value.filter((id) => id !== cid);
  }
}

function updateDraft(cid: string, field: 'module_id' | 'stage_id', value: string) {
  const d = drafts.value[cid];
  if (!d) return;
  d[field] = value;
  if (field === 'module_id') d.stage_id = '';
}

function reasonText(cand: MaterialCandidate): string[] {
  const reasons = Array.isArray(cand.reasons) ? cand.reasons : [];
  const byCode = new Map(reasons.map((r) => [r.code, r.message]));
  const codes = cand.reason_codes?.length ? cand.reason_codes : reasons.map((r) => r.code);
  return codes.map((code) => reasonLabel(code, byCode.get(code)));
}

function locateEvidence(cand: MaterialCandidate, idx = 0) {
  activeCandidateId.value = cand.candidate_id;
  activeEvidenceIdx.value = idx;
  viewMode.value = 'highlight';
  highlightScrollTick.value += 1;
}

function onCardClick(cand: MaterialCandidate, ev: MouseEvent) {
  const target = ev.target as HTMLElement | null;
  if (target?.closest('input, select, button, label')) return;
  locateEvidence(cand, 0);
}

function clusterMembers(cand: MaterialCandidate): MaterialCandidate[] {
  if (!cand.cluster_id) return [];
  return allCandidates.value.filter((c) => c.cluster_id === cand.cluster_id);
}

function mergeCluster(cand: MaterialCandidate) {
  const members = clusterMembers(cand);
  if (members.length < 2) return;
  const primary = members.find((m) => m.status === 'accepted') ?? members[0];
  const ids = members.map((m) => m.candidate_id);
  const merged = mergeMaterialCandidates(members, primary.candidate_id, ids);
  const prevDraft = drafts.value[primary.candidate_id];
  drafts.value[primary.candidate_id] = {
    title: String(merged.overrides.title ?? prevDraft?.title ?? ''),
    module_id: prevDraft?.module_id ?? '',
    stage_id: prevDraft?.stage_id ?? '',
    extra: { ...(prevDraft?.extra ?? {}), ...merged.overrides },
  };
  mergedAwayIds.value = [...mergedAwayIds.value, ...merged.removedIds];
  mergedLabels.value[primary.candidate_id] = `已合并 ${members.length} 项相似候选`;
  selectedIds.value = Array.from(new Set([...selectedIds.value.filter((id) => !merged.removedIds.includes(id)), primary.candidate_id]));
}

function overridesFor(cand: MaterialCandidate): Record<string, unknown> {
  const d = drafts.value[cand.candidate_id];
  if (!d) return {};
  const out: Record<string, unknown> = { ...d.extra };
  if (d.title.trim() && d.title !== candidateTitle(cand)) out.title = d.title.trim();
  else if (out.title) out.title = d.title.trim();
  if (d.module_id) out.module_id = Number(d.module_id);
  if (d.stage_id) out.stage_id = Number(d.stage_id);
  return out;
}

async function onApply() {
  if (!jobId.value || applying.value || selectedIds.value.length === 0) return;
  applying.value = true;
  studioError.value = '';
  try {
    const selected = selectedIds.value
      .map((cid) => allCandidates.value.find((c) => c.candidate_id === cid))
      .filter((c): c is MaterialCandidate => Boolean(c))
      .map((cand) => ({ candidate_id: cand.candidate_id, overrides: overridesFor(cand) }));
    const rev = await freshWorkspaceRevision();
    const res = await applyMaterial({ job_id: jobId.value, selected, ...(moduleId.value ? { module_id: Number(moduleId.value) } : {}) }, rev);
    applyResult.value = res.data;
    notifyRecordsChanged({ workspaceRevision: res.revision ?? rev });
    if (res.data.applied_count > 0) {
      selectedIds.value = selectedIds.value.filter((cid) => !res.data.results.some((r) => r.candidate_id === cid && r.status === 'applied'));
    }
  } catch (err) {
    studioError.value = err instanceof Error ? err.message : '写入失败';
  } finally {
    applying.value = false;
  }
}

function openCreatedRecord(kind: string | undefined, id: number | undefined) {
  if (!kind || !id) return;
  if (props.openRecord) {
    props.openRecord(kind, id);
    return;
  }
  void drawerStack.push(`${kind}:${id}`);
}

onMounted(async () => {
  try {
    const res = await getAiSettings();
    aiSettings.value = res.data;
    allowExternal.value = !res.data.is_external;
  } catch (err) {
    aiSettingsError.value = err instanceof Error ? err.message : '';
  }
  if (!workspace.modules.length) {
    const { apiClient } = await import('../../api/client');
    const res = await apiClient.bootstrap();
    workspace.applyBootstrap(res.data, res.revision ?? undefined);
  }
});

onBeforeUnmount(() => {
  stopped = true;
  stopPolling();
});

defineExpose({ selectedIds, groupCounts });
</script>

<template>
  <div class="material-studio" data-testid="material-studio">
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
      <div class="toolbar-bottom">
        <label class="consent-label">
          <input v-model="allowExternal" type="checkbox" data-testid="material-consent" />
          <span>允许将输入材料发送至 DeepSeek 进行整理（会产生 token 费用）</span>
        </label>
        <div class="toolbar-run-group">
          <span class="cost-estimate tabular">约 {{ text.trim().length }} 字 · 预估 {{ costEstimate.tokens }} tokens · 约 ¥{{ costEstimate.yuan }}</span>
          <UiButton variant="primary" size="sm" :loading="starting" :disabled="!text.trim() || isJobActive" data-testid="material-start" @click="startJob">开始整理</UiButton>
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
          <UiBadge :variant="job.status === 'succeeded' ? 'ok' : job.status === 'failed' || job.status === 'cancelled' ? 'danger' : job.status === 'paused_budget' ? 'warn' : 'info'" data-testid="material-job-status">{{ job.status }}</UiBadge>
          <span class="job-step-text">{{ job.progress_message || job.status }}</span>
        </div>
        <div class="job-actions">
          <span class="usage-text tabular">tokens {{ job.usage.tokens }} · ¥{{ job.usage.cost_yuan }}</span>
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
    </section>

    <p v-if="studioError" class="studio-error-banner" role="alert" data-testid="material-error">{{ studioError }}</p>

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
        <div v-show="viewMode === 'highlight'" class="highlight-pane" data-testid="material-highlight-pane">
          <template v-for="seg in highlightSegments" :key="seg.key">
            <mark v-if="seg.active" class="evidence-mark evidence-mark-active" data-testid="evidence-mark">{{ seg.text }}</mark>
            <span v-else>{{ seg.text }}</span>
          </template>
        </div>
        <div v-if="activeCandidate && candidateEvidenceList(activeCandidate).length > 1" class="evidence-nav" aria-label="候选多处出处">
          <UiButton
            v-for="(ev, idx) in candidateEvidenceList(activeCandidate)"
            :key="`${activeCandidate.candidate_id}-ev-${idx}`"
            size="sm"
            variant="ghost"
            @click="locateEvidence(activeCandidate, idx)"
          >出处 {{ idx + 1 }}</UiButton>
        </div>
      </section>

      <section class="candidate-panel surface-card" aria-label="候选列表">
        <div class="panel-head candidate-head">
          <div class="cand-tabs" role="tablist" aria-label="候选分组">
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'accepted' }" :aria-selected="activeTab === 'accepted'" data-testid="tab-accepted" @click="activeTab = 'accepted'">建议采用 ({{ groupCounts.accepted }})</button>
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'needs_review' }" :aria-selected="activeTab === 'needs_review'" data-testid="tab-needs_review" @click="activeTab = 'needs_review'">待确认 ({{ groupCounts.needs_review }})</button>
            <button type="button" role="tab" class="cand-tab" :class="{ 'is-active': activeTab === 'rejected' }" :aria-selected="activeTab === 'rejected'" data-testid="tab-rejected" @click="activeTab = 'rejected'">已隔离 ({{ groupCounts.rejected }})</button>
          </div>
          <span class="selected-count tabular">已勾选 {{ selectedIds.length }}</span>
        </div>

        <div class="candidate-list">
          <UiEmptyState v-if="!visibleCandidates.length" :title="job ? '当前分组暂无候选' : '尚未生成候选'" compact>
            <template #actions>
              <UiButton v-if="job" size="sm" variant="secondary" @click="viewMode = 'edit'">返回编辑原文</UiButton>
            </template>
          </UiEmptyState>

          <article
            v-for="cand in visibleCandidates"
            :key="cand.candidate_id"
            class="candidate-card"
            :class="{ 'is-active': activeCandidateId === cand.candidate_id, 'is-accepted': cand.status === 'accepted' }"
            :data-cid="cand.candidate_id"
            :data-status="cand.status"
            @click="onCardClick(cand, $event)"
          >
            <div class="cand-top">
              <label class="cand-select" @click.stop>
                <input
                  type="checkbox"
                  class="cand-checkbox"
                  :checked="isSelected(cand.candidate_id)"
                  :aria-label="`选择候选 ${cand.title}`"
                  @change="toggleSelect(cand.candidate_id, ($event.target as HTMLInputElement).checked)"
                />
              </label>
              <UiBadge variant="info">{{ cand.kind === 'task' ? '任务' : cand.kind === 'risk' ? '风险' : cand.kind === 'agenda' ? '事项' : '待定' }}</UiBadge>
              <input v-model="drafts[cand.candidate_id].title" type="text" class="cand-title-input" aria-label="候选标题" />
              <span v-if="!isSelected(cand.candidate_id) && cand.status !== 'accepted'" class="unselected-tag">未勾选</span>
              <UiTag v-if="isSelected(cand.candidate_id) && cand.status !== 'accepted'" data-testid="overridden-tag">覆盖核对</UiTag>
            </div>

            <div class="cand-meta-row">
              <label class="mini-select-label">模块
                <select :value="drafts[cand.candidate_id].module_id" class="form-select mini-select" aria-label="候选模块" @change="updateDraft(cand.candidate_id, 'module_id', ($event.target as HTMLSelectElement).value)">
                  <option value="">默认</option>
                  <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
                </select>
              </label>
              <label class="mini-select-label">阶段
                <select :value="drafts[cand.candidate_id].stage_id" class="form-select mini-select" aria-label="候选阶段" @change="updateDraft(cand.candidate_id, 'stage_id', ($event.target as HTMLSelectElement).value)">
                  <option value="">默认</option>
                  <option v-for="s in stagesForModule" :key="s.id" :value="String(s.id)">{{ s.name }}</option>
                </select>
              </label>
            </div>

            <p class="cand-summary">{{ drafts[cand.candidate_id].extra.desc ?? drafts[cand.candidate_id].extra.detail ?? cand.data?.detail ?? cand.data?.desc ?? cand.evidence_quote }}</p>

            <ul v-if="reasonText(cand).length" class="reason-list" aria-label="原因码">
              <li v-for="(r, ri) in reasonText(cand)" :key="`${cand.candidate_id}-r-${ri}`" class="reason-item">{{ r }}</li>
            </ul>

            <div class="cand-foot">
              <span v-if="mergedLabels[cand.candidate_id]" class="merged-label">{{ mergedLabels[cand.candidate_id] }}</span>
              <UiTag v-else-if="cand.cluster_id && clusterMembers(cand).length > 1">{{ cand.cluster_name || '相似候选组' }} ({{ clusterMembers(cand).length }})</UiTag>
              <div class="cand-actions">
                <UiButton
                  v-if="cand.cluster_id && clusterMembers(cand).length > 1"
                  size="sm"
                  variant="secondary"
                  data-testid="merge-cluster"
                  @click.stop="mergeCluster(cand)"
                >合并相似项</UiButton>
                <UiButton size="sm" variant="ghost" data-testid="locate-evidence" @click.stop="locateEvidence(cand, 0)">定位原文</UiButton>
              </div>
            </div>
          </article>
        </div>
      </section>
    </div>

    <div class="studio-action-bar" data-testid="material-action-bar">
      <div class="apply-summary">
        <strong>已选 {{ selectedIds.length }} 项</strong>
        <span v-if="selectedIds.some((id) => (allCandidates.find((c) => c.candidate_id === id)?.status ?? 'accepted') !== 'accepted')" class="override-hint">含人工覆盖项</span>
      </div>
      <UiButton variant="primary" :disabled="selectedIds.length === 0 || isJobActive" :loading="applying" data-testid="material-apply" @click="onApply">
        采用所选写入 ({{ selectedIds.length }})
      </UiButton>
    </div>

    <section v-if="applyResult" class="apply-result-card surface-card" data-testid="material-apply-receipt" aria-live="polite">
      <h2 class="panel-heading">写入结果：成功 {{ appliedCount }} 条，失败 {{ failedResults.length }} 条</h2>
      <ul class="apply-results">
        <li v-for="r in applyResult.results" :key="r.candidate_id" class="apply-result-row" :data-status="r.status">
          <UiBadge :variant="r.status === 'applied' ? 'ok' : 'danger'">{{ r.status === 'applied' ? '成功' : '失败' }}</UiBadge>
          <span v-if="r.overridden_check" class="override-badge">已记录人工覆盖</span>
          <span v-if="r.status === 'applied'" class="result-ok-text">记录 #{{ r.id }}</span>
          <span v-else class="error-text">{{ r.error }}</span>
          <UiButton v-if="r.status === 'applied' && r.id" size="sm" variant="secondary" data-testid="material-view-record" :data-record-ref="`${r.kind}:${r.id}`" @click="openCreatedRecord(r.kind, r.id)">查看记录</UiButton>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.material-studio { display: flex; flex-direction: column; gap: var(--space-4); padding-bottom: 80px; }
.studio-toolbar { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.toolbar-grid { display: grid; grid-template-columns: minmax(180px, 1fr) auto 160px; gap: var(--space-4); align-items: end; }
.field-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.form-input, .form-select { height: 32px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); }
.form-input:focus-visible, .form-select:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.kind-field { border: 0; margin: 0; padding: 0; }
.field-caption { font-size: var(--fs-xs); color: var(--secondary); margin-bottom: var(--space-1); padding: 0; }
.kind-checks { display: flex; align-items: center; gap: var(--space-3); height: 32px; }
.check-inline { display: inline-flex; align-items: center; gap: var(--space-1); font-size: var(--fs-sm); color: var(--text); cursor: pointer; }
.toolbar-bottom { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.toolbar-run-group { display: inline-flex; align-items: center; gap: var(--space-3); }
.consent-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--text); cursor: pointer; }
.cost-estimate { font-size: var(--fs-xs); color: var(--secondary); }
.ai-gate-card { padding: var(--space-4); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.ai-gate-card p { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.gate-link { color: var(--primary); font-size: var(--fs-sm); font-weight: 600; }
.job-progress-card { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.job-progress-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.job-badges, .job-actions { display: flex; align-items: center; gap: var(--space-3); }
.job-step-text { font-size: var(--fs-sm); color: var(--ink); }
.usage-text { font-size: var(--fs-xs); color: var(--secondary); }
.progress-track { height: 6px; border-radius: 999px; background: var(--neutral-soft); overflow: hidden; }
.progress-fill { height: 100%; background: var(--primary); transition: width var(--motion-fast) var(--ease-standard); }
.resume-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); padding-top: var(--space-2); border-top: 1px solid var(--line); }
.budget-fact { font-size: var(--fs-xs); color: var(--warn); font-weight: 600; }
.resume-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); }
.resume-input { width: 100px; }
.studio-error-banner { margin: 0; padding: var(--space-3) var(--space-4); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.error-text { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.studio-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: var(--space-4); align-items: start; }
.source-panel, .candidate-panel { display: flex; flex-direction: column; min-width: 0; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.panel-heading { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.head-controls { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.view-toggle { display: inline-flex; border: 1px solid var(--line); border-radius: var(--radius-sm); overflow: hidden; }
.toggle-btn { height: 28px; padding: 0 var(--space-3); border: 0; background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.toggle-btn.is-active { background: var(--accent-soft); color: var(--primary); font-weight: 600; }
.file-btn { display: inline-flex; align-items: center; height: 28px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); font-size: var(--fs-xs); color: var(--secondary); cursor: pointer; background: var(--surface); }
.sr-only-file { position: absolute; width: 1px; height: 1px; opacity: 0; }
.source-textarea, .highlight-pane { margin: var(--space-4); width: calc(100% - 2 * var(--space-4)); min-height: 480px; box-sizing: border-box; padding: var(--space-4); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); line-height: 1.8; font-family: inherit; }
.highlight-pane { overflow-y: auto; max-height: 600px; white-space: pre-wrap; overflow-wrap: anywhere; margin-bottom: 0; }
.evidence-mark { background: #ffe28a; color: #2b2100; padding: 1px 0; border-radius: 2px; box-shadow: 0 0 0 2px #d99b00; }
.evidence-nav { display: flex; gap: var(--space-2); padding: 0 var(--space-4) var(--space-3); }
.candidate-head { gap: var(--space-2); }
.cand-tabs { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.cand-tab { padding: var(--space-1) var(--space-2); border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.cand-tab.is-active { background: var(--accent-soft); color: var(--primary); border-color: var(--line); font-weight: 600; }
.selected-count { font-size: var(--fs-xs); color: var(--secondary); }
.candidate-list { padding: var(--space-3); display: flex; flex-direction: column; gap: var(--space-3); max-height: 620px; overflow-y: auto; }
.candidate-card { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); cursor: pointer; display: flex; flex-direction: column; gap: var(--space-2); }
.candidate-card:hover { border-color: var(--line-strong); }
.candidate-card.is-active { border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary); }
.candidate-card.is-accepted { border-left: 3px solid var(--ok, var(--primary)); }
.cand-top { display: flex; align-items: center; gap: var(--space-2); }
.cand-select { display: inline-flex; align-items: center; cursor: pointer; }
.cand-title-input { flex: 1; min-width: 80px; height: 28px; padding: 0 var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-xs); background: var(--bg); color: var(--ink); font-size: var(--fs-sm); font-weight: 600; }
.cand-title-input:focus-visible { border-color: var(--primary); outline: 1px solid var(--primary); }
.unselected-tag { font-size: var(--fs-xs); color: var(--muted); white-space: nowrap; }
.cand-meta-row { display: flex; flex-wrap: wrap; gap: var(--space-3); }
.mini-select-label { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--secondary); }
.mini-select { height: 28px; font-size: var(--fs-xs); min-width: 110px; }
.cand-summary { margin: 0; font-size: var(--fs-xs); color: var(--text); line-height: 1.6; }
.reason-list { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: var(--space-2); }
.reason-item { font-size: var(--fs-xs); color: var(--warn); background: var(--warn-soft, var(--neutral-soft)); border-radius: var(--radius-xs); padding: 1px 6px; }
.cand-foot { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); flex-wrap: wrap; }
.merged-label { font-size: var(--fs-xs); color: var(--ok, var(--primary)); font-weight: 600; }
.cand-actions { display: flex; gap: var(--space-2); margin-left: auto; }
.studio-action-bar { position: sticky; bottom: 0; z-index: 20; display: flex; align-items: center; justify-content: space-between; padding: var(--space-3) var(--space-5); border: 1px solid var(--line-strong); border-radius: var(--radius-md); background: var(--glass-strong, var(--surface)); box-shadow: var(--shadow-pop); backdrop-filter: blur(10px); }
.apply-summary { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-sm); color: var(--ink); }
.override-hint { font-size: var(--fs-xs); color: var(--warn); }
.apply-result-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.apply-results { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.apply-result-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; font-size: var(--fs-sm); color: var(--text); }
.override-badge { font-size: var(--fs-xs); color: var(--warn); }
.result-ok-text { font-size: var(--fs-xs); color: var(--secondary); }
@media (max-width: 1100px) { .studio-split { grid-template-columns: 1fr; } .toolbar-grid { grid-template-columns: 1fr; } }
</style>
