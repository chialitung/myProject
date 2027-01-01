<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ApiError } from '../../api/client';
import { aiPrecheck, getAiSettings } from '../../api/ai';
import type { AiSettings } from '../../api/ai';
import { precheckLocal } from '../../api/modules';
import type { PrecheckResult, RecordKind } from '../../api/types';
import { UiBadge, UiButton, UiDialog } from '../ui';
import { endAiBusy, startAiBusy } from '../../composables/aiBusyOverlay';

const props = defineProps<{
  kind: RecordKind;
  candidate: Record<string, unknown>;
  excludeId?: number | null;
}>();

const emit = defineEmits<{
  'open-ref': [ref: string];
  'update:result': [result: PrecheckResult | null];
  'apply-patch': [patch: Record<string, unknown>];
}>();

const result = ref<PrecheckResult | null>(null);
const loading = ref(false);
let timer: ReturnType<typeof setTimeout> | null = null;
let controller: AbortController | null = null;
let seq = 0;
let precheckBusyToken: symbol | null = null;

const FIELD_NAMES: Record<string, string> = {
  title: '标题', detail: '详情', status: '状态', owner: '负责人', module_id: '模块', stage_id: '阶段',
  plan_start: '计划开始', due_date: '截止日期', result: '结果', actual_date: '完成日期',
  desc: '风险描述', due: '风险日期', action: '应对措施', agenda_type: '事项类型', conclusion: '结论',
  done_date: '完成日期', note: '备注',
};

const FINDING_TYPE_LABELS: Record<string, string> = {
  duplicate: '疑似重复',
  conflict: '内容冲突',
  completeness: '完整性',
  polish: '措辞润色',
  schedule: '排期',
  dependency: '依赖关系',
  other: '其他',
};

const aiSettings = ref<AiSettings | null>(null);
const aiConfigured = computed(() => Boolean(aiSettings.value?.configured));
const aiLoading = ref(false);
const aiResult = ref<{ verdict: string; findings: Array<{ type: string; message: string; evidence_quote?: string | null; suggestion?: string | null; field_patch?: Record<string, unknown> | null; change_kind?: string | null }>; field_patch?: Record<string, unknown> | null } | null>(null);
const aiError = ref('');
const aiAppliedNotice = ref(false);
const consentOpen = ref(false);
const externalConfirmed = ref(false);
const patchChecks = ref<Record<string, boolean>>({});

const patchEntries = computed(() => {
  const out: Record<string, unknown> = {};
  const ai = aiResult.value;
  if (!ai) return out;
  for (const f of ai.findings ?? []) {
    if (f.field_patch && typeof f.field_patch === 'object') {
      for (const [k, v] of Object.entries(f.field_patch)) if (v !== undefined && v !== null) out[k] = v;
    }
  }
  if (ai.field_patch && typeof ai.field_patch === 'object') {
    for (const [k, v] of Object.entries(ai.field_patch)) if (v !== undefined && v !== null) out[k] = v;
  }
  return out;
});

const selectedPatchCount = computed(() => Object.entries(patchEntries.value).filter(([k]) => patchChecks.value[k] !== false).length);

function cleanCandidate(input: Record<string, unknown>): Record<string, unknown> {
  const keys = [
    'title', 'status', 'module_id', 'stage_id', 'owner', 'plan_start', 'due_date',
    'detail', 'actual_date', 'result', 'desc', 'due', 'action', 'task_id', 'note',
    'agenda_type', 'conclusion', 'done_date', 'completion_task_id', 'task_ids', 'risk_ids',
  ];
  const out: Record<string, unknown> = {};
  for (const k of keys) {
    if (k in input) out[k] = input[k] === '' && ['plan_start', 'due_date', 'actual_date', 'due', 'done_date', 'task_id', 'completion_task_id', 'module_id', 'stage_id'].includes(k) ? null : input[k];
  }
  out.need_info = input.need_info ? 1 : 0;
  if (props.kind === 'agenda') {
    out.task_ids = Array.isArray(input.task_ids) ? input.task_ids : [];
    out.risk_ids = Array.isArray(input.risk_ids) ? input.risk_ids : [];
  }
  return out;
}

async function runCheck() {
  const currentSeq = ++seq;
  controller?.abort();
  const c = new AbortController();
  controller = c;
  loading.value = true;
  try {
    const res = await precheckLocal(props.kind, cleanCandidate(props.candidate), props.excludeId ?? null, c.signal);
    if (currentSeq !== seq) return;
    result.value = res.data;
    emit('update:result', res.data);
  } catch (err) {
    if ((err as { name?: string })?.name === 'AbortError') return;
    if (currentSeq !== seq) return;
  } finally {
    if (currentSeq === seq) loading.value = false;
  }
}

async function runAiPrecheck(allowExternal: boolean) {
  aiLoading.value = true;
  aiError.value = '';
  aiAppliedNotice.value = false;
  try {
    precheckBusyToken = startAiBusy({ title: '正在进行 AI 智能预检', description: '模型正在核对内容冲突、重复风险与字段完整性，请稍候' });
    const res = await aiPrecheck({
      kind: props.kind,
      candidate: cleanCandidate(props.candidate),
      use_ai: true,
      allow_external: allowExternal,
      exclude_id: props.excludeId ?? null,
    });
    aiResult.value = res.data.ai;
    const checks: Record<string, boolean> = {};
    for (const k of Object.keys(patchEntries.value)) checks[k] = true;
    patchChecks.value = checks;
  } catch (err) {
    aiResult.value = null;
    aiError.value = err instanceof ApiError ? err.message : 'AI 深度核对失败';
  } finally {
    if (precheckBusyToken !== null) {
      endAiBusy(precheckBusyToken);
      precheckBusyToken = null;
    }
    aiLoading.value = false;
  }
}

function onAiDeepClick() {
  if (!aiConfigured.value || aiLoading.value) return;
  if (aiSettings.value?.is_external) {
    externalConfirmed.value = false;
    consentOpen.value = true;
    return;
  }
  void runAiPrecheck(true);
}

function applySelectedPatch() {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(patchEntries.value)) {
    if (patchChecks.value[k] !== false) out[k] = v;
  }
  if (Object.keys(out).length) {
    emit('apply-patch', out);
    aiAppliedNotice.value = true;
  }
}

onMounted(async () => {
  try {
    const res = await getAiSettings();
    aiSettings.value = res.data;
  } catch {
    aiSettings.value = null;
  }
});

watch(
  () => [props.kind, props.candidate],
  () => {
    if (timer !== null) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = null;
      void runCheck();
    }, 250);
  },
  { deep: true, immediate: true },
);

onBeforeUnmount(() => {
  if (timer !== null) clearTimeout(timer);
  controller?.abort();
  if (precheckBusyToken !== null) { endAiBusy(precheckBusyToken); precheckBusyToken = null; }
});

const errorIssues = () => result.value?.issues.filter((i) => i.severity === 'error') ?? [];
const warningIssues = () => result.value?.issues.filter((i) => i.severity === 'warning') ?? [];

defineExpose({ result, loading });
</script>

<template>
  <section class="precheck-panel" data-testid="precheck-panel" aria-label="本地预检">
    <div v-if="loading && !result" class="precheck-status">核对中…</div>
    <div v-if="errorIssues().length" class="precheck-errors" data-testid="precheck-errors">
      <p v-for="(issue, idx) in errorIssues()" :key="`e-${idx}`" class="precheck-error-line" :data-field="issue.field" role="alert">
        {{ issue.message }}
      </p>
    </div>
    <div v-if="warningIssues().length" class="precheck-warnings" data-testid="precheck-warnings">
      <p v-for="(issue, idx) in warningIssues()" :key="`w-${idx}`" class="precheck-warn-line" :data-field="issue.field">
        {{ issue.message }}
      </p>
    </div>
    <div v-if="result?.duplicates?.length" class="precheck-dups" data-testid="precheck-duplicates">
      <div
        v-for="dup in result.duplicates"
        :key="`${dup.kind}-${dup.id}`"
        class="precheck-dup-card surface-card"
        role="button"
        tabindex="0"
        :data-dup-id="`${dup.kind}:${dup.id}`"
        @click="emit('open-ref', `${dup.kind}:${dup.id}`)"
        @keydown.enter="emit('open-ref', `${dup.kind}:${dup.id}`)"
      >
        <div class="dup-head">
          <span class="dup-title">{{ dup.title }}</span>
          <span class="dup-score tabular">{{ Math.round((dup.score ?? 0) * 100) }}%</span>
        </div>
        <div class="dup-reason">{{ dup.reason }}</div>
      </div>
    </div>

    <div class="ai-deep-section" data-testid="ai-deep-section">
      <div class="ai-deep-trigger-row">
        <UiButton
          size="sm"
          variant="secondary"
          :loading="aiLoading"
          :disabled="!aiConfigured"
          data-testid="ai-deep-btn"
          @click="onAiDeepClick"
        >AI 深度核对</UiButton>
        <UiBadge v-if="!aiConfigured" variant="neutral" title="请先在配置中心 AI 标签页配置模型与密钥">模型未配置</UiBadge>
      </div>
      <p v-if="aiError" class="ai-deep-error" role="alert" data-testid="ai-deep-error">{{ aiError }}</p>
      <div v-if="aiResult" class="ai-findings" data-testid="ai-deep-findings">
        <div v-for="(f, idx) in aiResult.findings" :key="`af-${idx}`" class="ai-finding-card" :data-change-kind="f.change_kind || ''">
          <div class="ai-finding-head">
            <UiBadge :variant="f.change_kind === 'polish_only' ? 'info' : 'warn'">{{ FINDING_TYPE_LABELS[f.type] ?? f.type }}</UiBadge>
            <span class="finding-kind-tag">{{ f.change_kind === 'polish_only' ? '纯润色' : '业务变更' }}</span>
          </div>
          <p class="ai-finding-msg">{{ f.message }}</p>
          <blockquote v-if="f.evidence_quote" class="ai-finding-quote">{{ f.evidence_quote }}</blockquote>
          <p v-if="f.suggestion" class="ai-finding-suggestion">建议：{{ f.suggestion }}</p>
        </div>
        <p v-if="!aiResult.findings.length" class="ai-no-findings">未发现语义风险</p>
        <div v-if="Object.keys(patchEntries).length" class="ai-patch-list">
          <label v-for="(val, field) in patchEntries" :key="field" class="ai-patch-row">
            <input v-model="patchChecks[field]" type="checkbox" :data-field="field" />
            <span class="patch-field">{{ FIELD_NAMES[field] ?? field }}</span>
            <span class="patch-value">{{ String(val) }}</span>
          </label>
          <div class="ai-patch-actions">
            <UiButton size="sm" variant="primary" :disabled="selectedPatchCount === 0" data-testid="ai-apply-patch-btn" @click="applySelectedPatch">应用到表单</UiButton>
            <span v-if="aiAppliedNotice" class="ai-applied-ok" aria-live="polite">已应用到选中字段</span>
          </div>
        </div>
      </div>
    </div>

    <UiDialog v-model:open="consentOpen" title="确认外部模型核对" variant="alert">
      <p class="consent-fact">将向外部模型发送当前候选字段与本地召回的相似记录摘要，可能产生 token 费用。</p>
      <label class="consent-check-label">
        <input v-model="externalConfirmed" type="checkbox" data-testid="ai-precheck-consent-check" />
        <span>允许本次发送至外部模型</span>
      </label>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="consentOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :disabled="!externalConfirmed" data-testid="ai-precheck-confirm-btn" @click="consentOpen = false; void runAiPrecheck(externalConfirmed)">确认并核对</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.precheck-panel { display: flex; flex-direction: column; gap: var(--space-3); }
.precheck-status { font-size: var(--fs-xs); color: var(--muted); }
.precheck-errors, .precheck-warnings { display: flex; flex-direction: column; gap: var(--space-1); }
.precheck-error-line, .precheck-warn-line { margin: 0; font-size: var(--fs-sm); line-height: 1.45; }
.precheck-error-line { color: var(--danger); }
.precheck-warn-line { color: var(--warn); }
.precheck-dups { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: var(--space-3); }
.precheck-dup-card { padding: var(--space-3) var(--space-4); cursor: pointer; text-align: left; transition: background-color var(--motion-fast) var(--ease-standard); }
.precheck-dup-card:hover, .precheck-dup-card:focus-visible { background-color: var(--accent-soft); }
.dup-head { display: flex; justify-content: space-between; align-items: center; gap: var(--space-3); }
.dup-title { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dup-score { font-size: var(--fs-xs); color: var(--primary); flex-shrink: 0; }
.dup-reason { margin-top: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.ai-deep-section { display: flex; flex-direction: column; gap: var(--space-2); }
.ai-deep-trigger-row { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.ai-deep-error { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.ai-findings { display: flex; flex-direction: column; gap: var(--space-2); }
.ai-finding-card { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-1); }
.ai-finding-head { display: flex; align-items: center; gap: var(--space-2); }
.finding-kind-tag { font-size: var(--fs-xs); color: var(--secondary); }
.ai-finding-msg { margin: 0; font-size: var(--fs-sm); color: var(--ink); }
.ai-finding-quote { margin: 0; padding-left: var(--space-3); border-left: 2px solid var(--line-strong); font-size: var(--fs-xs); color: var(--secondary); }
.ai-finding-suggestion { margin: 0; font-size: var(--fs-xs); color: var(--primary); }
.ai-no-findings { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.ai-patch-list { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--neutral-soft); }
.ai-patch-row { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); cursor: pointer; }
.patch-field { color: var(--ink); font-weight: 600; min-width: 60px; }
.patch-value { overflow-wrap: anywhere; }
.ai-patch-actions { display: flex; align-items: center; gap: var(--space-3); margin-top: var(--space-1); }
.ai-applied-ok { font-size: var(--fs-xs); color: var(--ok); }
.consent-fact { margin: 0 0 var(--space-3); font-size: var(--fs-sm); color: var(--text); }
.consent-check-label { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--ink); cursor: pointer; }
</style>
