<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { listMaterials } from '../../api/library';
import {
  askQaStream,
  getQaIndexStatus,
  getQaScope,
  syncQaIndex,
  updateQaScope,
  type QaDonePayload,
  type QaEntityFlags,
  type QaEvolutionGroup,
  type QaEvolutionPayload,
  type QaIndexStatus,
  type QaScopeUpdate,
  type QaSourcesPayload,
  type QaSourceItem,
  type QaStreamEvent,
} from '../../api/qa';
import { UiBadge, UiButton, UiDialog, UiEmptyState, UiSelect, UiSwitch, UiTextarea, useToast, type SelectOption } from '../../components/ui';
import { endAiBusy, startAiBusy } from '../../composables/aiBusyOverlay';
import { useWorkspaceStore } from '../../stores/workspace';
import QaEvolutionTimeline from './QaEvolutionTimeline.vue';
import QaSourceCards from './QaSourceCards.vue';
import {
  QA_ENTITY_FLAG_OPTIONS,
  QA_INCLUDE_TYPES,
  conclusionBadge,
  findBasisSource,
  formatLatency,
  isOllamaModelReady,
  splitRefSegments,
  type QaEntityFlagKey,
} from './qaLogic';

const props = withDefaults(defineProps<{ initialQuestion?: string }>(), { initialQuestion: '' });
const emit = defineEmits<{ 'scope-changed': [] }>();

const toast = useToast();
const workspace = useWorkspaceStore();

const question = ref(props.initialQuestion);
const selectedTypes = ref<string[]>(QA_INCLUDE_TYPES.map((t) => t.value));
const moduleId = ref('');
const asking = ref(false);
let abortController: AbortController | null = null;

const sources = ref<QaSourceItem[]>([]);
const sourcesMeta = ref<{ mode_used: string; search_ms: number; degradation_reason: string | null } | null>(null);
const evolutionGroups = ref<QaEvolutionGroup[]>([]);
const done = ref<QaDonePayload | null>(null);
const errorMsg = ref('');

const indexStatus = ref<QaIndexStatus | null>(null);
const statusError = ref('');
const syncing = ref(false);
const syncMsg = ref('');
const syncError = ref('');
let statusTimer: ReturnType<typeof setInterval> | null = null;
let syncPollTimer: ReturnType<typeof setTimeout> | null = null;
let syncCancelled = false;

const scopeOpen = ref(false);
const scopeLoading = ref(false);
const scopeSaving = ref(false);
const scopeError = ref('');
const scopeFlags = reactive<QaEntityFlags>({
  task: true,
  risk: true,
  agenda: true,
  requirement: true,
  progress: true,
});
const scopePolicy = ref<'all' | 'final' | ''>('');
interface ScopeMaterialRow {
  id: number;
  title: string;
  enabled: boolean;
  initialEnabled: boolean;
}
const scopeMaterials = ref<ScopeMaterialRow[]>([]);

const exampleQuestions = [
  '各版本里书面确认规则是怎么变的？',
  '当前有哪些未关闭的风险？',
  '这个模块的进展最近有什么更新？',
];

const moduleOptions = computed(() => (Array.isArray(workspace.modules) ? workspace.modules : []));
const moduleSelectOptions = computed<SelectOption[]>(() => [
  { value: '', label: '全部模块 / 当前资料范围' },
  ...moduleOptions.value.map((m) => ({ value: String(m.id), label: m.name })),
]);
const scopePolicyOptions: SelectOption[] = [
  { value: '', label: '保持各资料设置' },
  { value: 'all', label: '全部版本' },
  { value: 'final', label: '仅最终版' },
];
const basisSource = computed(() => (done.value?.current_basis_ref ? findBasisSource(sources.value, done.value.current_basis_ref) : undefined));
const conclusionTag = computed(() => conclusionBadge(done.value?.conclusion || ''));
const latencyText = computed(() => {
  if (!done.value) return '';
  return formatLatency({ ...done.value, search_ms: done.value.search_ms ?? sourcesMeta.value?.search_ms });
});
const vectorBadge = computed<{ label: string; variant: 'ok' | 'warn' | 'neutral' }>(() => {
  const s = indexStatus.value;
  if (!s) return { label: '', variant: 'neutral' };
  if (s.vector_state === 'ready') return { label: `向量模型：${s.vector_model || '就绪'}`, variant: 'ok' };
  if (!s.semantic_enabled) return { label: '向量模型：未启用', variant: 'neutral' };
  return { label: `向量模型：${s.vector_state || '未就绪'}`, variant: 'warn' };
});
const ollamaBadge = computed<{ label: string; variant: 'ok' | 'warn' | 'neutral' }>(() => {
  const s = indexStatus.value;
  if (!s) return { label: '', variant: 'neutral' };
  if (s.ollama_state === 'ready') {
    if (isOllamaModelReady(s.ollama_models, s.qa_model)) return { label: `Ollama · ${s.qa_model}`, variant: 'ok' };
    return { label: 'Ollama 在线 · 模型未就绪', variant: 'warn' };
  }
  if (s.ollama_state === 'unreachable') return { label: 'Ollama 未连接', variant: 'warn' };
  return { label: `Ollama：${s.ollama_state}`, variant: 'neutral' };
});

watch(() => props.initialQuestion, (value) => {
  if (value) question.value = value;
});

function toggleIncludeType(value: string) {
  const idx = selectedTypes.value.indexOf(value);
  if (idx >= 0) selectedTypes.value.splice(idx, 1);
  else selectedTypes.value.push(value);
}

async function refreshStatus() {
  try {
    const res = await getQaIndexStatus();
    indexStatus.value = res.data;
    statusError.value = '';
  } catch (err) {
    statusError.value = err instanceof Error ? err.message : '索引状态获取失败';
  }
}

async function pollSyncProgress(attempt = 0) {
  if (syncCancelled) return;
  try {
    const res = await getQaIndexStatus();
    indexStatus.value = res.data;
    if (res.data.pending_versions === 0) {
      syncing.value = false;
      syncMsg.value = '索引同步完成';
      syncError.value = '';
      return;
    }
    if (attempt >= 40) {
      syncing.value = false;
      syncMsg.value = `同步仍在进行（剩余 ${res.data.pending_versions} 个待向量化版本），可稍后查看状态`;
      return;
    }
    syncMsg.value = `索引同步中，待向量化版本 ${res.data.pending_versions} 个…`;
    syncPollTimer = setTimeout(() => void pollSyncProgress(attempt + 1), 1500);
  } catch (err) {
    syncing.value = false;
    syncError.value = err instanceof Error ? err.message : '同步状态查询失败';
  }
}

async function onSyncIndex() {
  if (syncing.value) return;
  syncing.value = true;
  syncMsg.value = '正在启动索引同步…';
  syncError.value = '';
  syncCancelled = false;
  try {
    await syncQaIndex({ full: false, wait: false });
    await pollSyncProgress(0);
  } catch (err) {
    syncing.value = false;
    syncError.value = err instanceof Error ? err.message : '索引同步启动失败';
    syncMsg.value = '';
  }
}

function handleStreamEvent(ev: QaStreamEvent) {
  if (ev.event === 'sources') {
    const payload = ev.data as QaSourcesPayload;
    sources.value = Array.isArray(payload?.items) ? payload.items : [];
    sourcesMeta.value = {
      mode_used: payload?.mode_used || '',
      search_ms: payload?.search_ms ?? 0,
      degradation_reason: payload?.degradation_reason ?? null,
    };
  } else if (ev.event === 'evolution') {
    const payload = ev.data as QaEvolutionPayload;
    evolutionGroups.value = Array.isArray(payload?.groups) ? payload.groups : [];
  } else if (ev.event === 'done') {
    done.value = ev.data as QaDonePayload;
  }
}

async function submitQuestion() {
  const q = question.value.trim();
  if (!q) return;
  abortController?.abort();
  const ac = new AbortController();
  abortController = ac;
  asking.value = true;
  errorMsg.value = '';
  sources.value = [];
  sourcesMeta.value = null;
  evolutionGroups.value = [];
  done.value = null;

  const context = moduleId.value ? { module_id: Number(moduleId.value) } : undefined;
  const qaBusyToken = startAiBusy({
    title: 'AI 正在检索并生成规则问答',
    description: '模型正在分析资料依据并生成结论，完成后自动展示回答',
  });
  try {
    await askQaStream(
      {
        question: q,
        context,
        include_types: selectedTypes.value.length ? [...selectedTypes.value] : undefined,
      },
      (ev) => {
        handleStreamEvent(ev);
        if (ev.event === 'done') endAiBusy(qaBusyToken);
      },
      ac.signal,
    );
  } catch (err) {
    if (ac.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) {
      if (abortController === ac) errorMsg.value = '本次提问已停止';
    } else {
      errorMsg.value = err instanceof Error ? err.message : '提问失败，请稍后重试';
    }
  } finally {
    endAiBusy(qaBusyToken);
    if (abortController === ac) {
      asking.value = false;
      abortController = null;
    }
  }
}

function stopQuestion() {
  abortController?.abort();
  asking.value = false;
}

function onFormSubmit() {
  if (asking.value) stopQuestion();
  else void submitQuestion();
}

function onQuestionKeydown(event: KeyboardEvent) {
  if ((event.target as HTMLElement | null)?.tagName !== 'TEXTAREA') return;
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    if (!asking.value) void submitQuestion();
  }
}

function pickExample(q: string) {
  question.value = q;
}

async function openScopeDialog() {
  scopeOpen.value = true;
  scopeLoading.value = true;
  scopeError.value = '';
  try {
    const [scopeRes, libRes] = await Promise.all([getQaScope(), listMaterials({ limit: 500 })]);
    Object.assign(scopeFlags, scopeRes.data.entity_flags);
    const enabledSet = new Set(scopeRes.data.enabled_materials.map((m) => m.material_id));
    scopeMaterials.value = (libRes.data.items ?? []).map((m) => ({
      id: m.id,
      title: m.title,
      enabled: enabledSet.has(m.id),
      initialEnabled: enabledSet.has(m.id),
    }));
  } catch (err) {
    scopeError.value = err instanceof Error ? err.message : '问答范围加载失败';
  } finally {
    scopeLoading.value = false;
  }
}

async function saveScope() {
  if (scopeSaving.value) return;
  scopeSaving.value = true;
  scopeError.value = '';
  try {
    const flags: Partial<QaEntityFlags> = {};
    for (const opt of QA_ENTITY_FLAG_OPTIONS) {
      flags[opt.value as QaEntityFlagKey] = scopeFlags[opt.value as QaEntityFlagKey];
    }
    const body: QaScopeUpdate = { entity_flags: flags };
    if (scopePolicy.value) body.version_policy = scopePolicy.value;
    await updateQaScope(body);

    const changed = scopeMaterials.value.filter((m) => m.enabled !== m.initialEnabled);
    await Promise.all(changed.map((m) => updateQaScope({ material_ids: [m.id], material_enabled: m.enabled })));
    for (const m of scopeMaterials.value) m.initialEnabled = m.enabled;

    scopeOpen.value = false;
    toast.success('问答范围已保存');
    emit('scope-changed');
  } catch (err) {
    scopeError.value = err instanceof Error ? err.message : '问答范围保存失败';
  } finally {
    scopeSaving.value = false;
  }
}

onMounted(() => {
  void refreshStatus();
  statusTimer = setInterval(() => {
    if (!syncing.value) void refreshStatus();
  }, 15000);
});

onBeforeUnmount(() => {
  if (statusTimer) clearInterval(statusTimer);
  if (syncPollTimer) clearTimeout(syncPollTimer);
  syncCancelled = true;
  abortController?.abort();
});
</script>

<template>
  <section class="qa-panel lib-select-scope" data-testid="qa-panel" aria-label="智能问答">
    <form class="qa-ask-card surface-card" data-testid="qa-ask-form" @submit.prevent="onFormSubmit">
      <UiTextarea
        v-model="question"
        id="qa-question-input"
        label="问题"
        :rows="3"
        placeholder="输入问题，Ctrl+Enter 提交"
        data-testid="qa-question-input"
        @keydown="onQuestionKeydown"
      />

      <div class="qa-ask-controls">
        <div class="qa-chip-group" role="group" aria-label="检索类型范围">
          <button
            v-for="type in QA_INCLUDE_TYPES"
            :key="type.value"
            type="button"
            class="qa-type-chip"
            :class="{ 'is-selected': selectedTypes.includes(type.value) }"
            :aria-pressed="selectedTypes.includes(type.value)"
            :data-type="type.value"
            :data-testid="'qa-type-' + type.value"
            @click="toggleIncludeType(type.value)"
          >{{ type.label }}</button>
        </div>

        <UiSelect v-model="moduleId" :options="moduleSelectOptions" label="模块范围" id="qa-module-select" data-testid="qa-module-select" class="qa-module-field" />

        <UiButton
          type="submit"
          size="md"
          :variant="asking ? 'danger' : 'primary'"
          :disabled="!asking && !question.trim()"
          data-testid="qa-submit-btn"
        >{{ asking ? '停止' : '提问' }}</UiButton>
      </div>
    </form>

    <div class="qa-status-bar surface-card" data-testid="qa-status-bar">
      <div class="qa-status-info">
        <template v-if="indexStatus">
          <UiBadge variant="info">{{ indexStatus.mode === 'hybrid' ? '混合检索' : '关键词检索' }}</UiBadge>
          <UiBadge v-if="vectorBadge.label" :variant="vectorBadge.variant" data-testid="qa-vector-state">{{ vectorBadge.label }}</UiBadge>
          <UiBadge v-if="ollamaBadge.label" :variant="ollamaBadge.variant" data-testid="qa-ollama-state">{{ ollamaBadge.label }}</UiBadge>
          <span class="qa-status-nums tabular">文件 {{ indexStatus.file_docs }} · 文本块 {{ indexStatus.chunk_count }} · 待向量化 {{ indexStatus.pending_versions }}</span>
          <UiBadge v-if="indexStatus.index_errors > 0" variant="warn">索引异常 {{ indexStatus.index_errors }}</UiBadge>
        </template>
        <span v-else class="qa-muted">{{ statusError || '正在读取索引状态…' }}</span>
      </div>

      <div class="qa-status-actions">
        <UiButton size="sm" variant="secondary" :loading="syncing" data-testid="qa-sync-btn" @click="onSyncIndex">{{ syncing ? '同步中…' : '立即同步索引' }}</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="qa-scope-btn" @click="openScopeDialog">问答范围</UiButton>
      </div>
      <p v-if="syncMsg || syncError" class="qa-sync-msg" :class="{ 'is-error': syncError }" :role="syncError ? 'alert' : 'status'" data-testid="qa-sync-msg">
        {{ syncError || syncMsg }}
      </p>
    </div>

    <div v-if="done && done.ok" class="qa-conclusion surface-card" data-testid="qa-conclusion">
      <div class="qa-conclusion-head">
        <UiBadge :variant="conclusionTag.variant" data-testid="qa-conclusion-badge">{{ conclusionTag.label }}</UiBadge>
        <UiBadge v-if="basisSource" variant="info" data-testid="qa-basis-badge">依据版本：{{ basisSource.version_label || basisSource.title }}</UiBadge>
        <UiBadge v-else-if="done.current_basis_ref" variant="neutral">{{ done.current_basis_ref }}</UiBadge>
      </div>
      <p class="qa-conclusion-text" data-testid="qa-conclusion-text"><template v-for="(seg, idx) in splitRefSegments(done.text)" :key="idx"><code v-if="seg.type === 'ref'" class="ref-chip ref-highlight">{{ seg.text }}</code><span v-else>{{ seg.text }}</span></template></p>
      <div class="qa-conclusion-foot">
        <span class="qa-muted tabular" data-testid="qa-latency">{{ latencyText }}</span>
        <code v-for="r in done.refs || []" :key="r" class="ref-chip">{{ r }}</code>
      </div>
    </div>

    <div v-else-if="done && !done.ok" class="qa-failure surface-card" role="alert" data-testid="qa-failure">
      <div class="qa-failure-title-row">
        <UiBadge variant="warn">生成失败</UiBadge>
        <strong>{{ done.message || '本地 AI 生成失败' }}</strong>
      </div>
      <p class="qa-failure-note">原文依据与变化过程仍可在下方直接查看。</p>
    </div>

    <div v-else-if="asking" class="qa-generating surface-card" role="status" data-testid="qa-generating">
      {{ sources.length ? 'AI 正在依据这些材料生成答案…' : '正在检索相关资料…' }}
    </div>

    <div v-if="errorMsg" class="qa-error-bar surface-card" role="alert" data-testid="qa-error">
      <span>{{ errorMsg }}</span>
      <UiButton size="sm" variant="secondary" :disabled="!question.trim()" @click="submitQuestion">重试提问</UiButton>
    </div>

    <UiEmptyState v-if="!done && !sources.length && !evolutionGroups.length && !asking && !errorMsg" class="surface-card" title="输入问题，核对原文依据与版本变化">
      <template #actions>
        <div class="qa-example-row">
          <button
            v-for="ex in exampleQuestions"
            :key="ex"
            type="button"
            class="qa-example-chip"
            data-testid="qa-example-chip"
            @click="pickExample(ex)"
          >{{ ex }}</button>
        </div>
      </template>
    </UiEmptyState>

    <QaEvolutionTimeline
      v-if="evolutionGroups.length"
      :groups="evolutionGroups"
      :evolution-summary="done?.evolution_summary || ''"
      :done-received="Boolean(done)"
    />

    <QaSourceCards
      v-if="sources.length"
      :items="sources"
      :mode-used="sourcesMeta?.mode_used"
      :search-ms="sourcesMeta?.search_ms"
      :degradation-reason="sourcesMeta?.degradation_reason"
      :generating="asking && !done"
    />

    <UiDialog v-model:open="scopeOpen" title="问答范围" size="lg">
      <div class="qa-scope-body lib-select-scope">
        <p v-if="scopeLoading" class="qa-muted" role="status">正在加载问答范围…</p>
        <template v-else>
          <div class="qa-scope-section">
            <h3 class="qa-scope-h3">系统数据范围</h3>
            <div class="qa-scope-flags">
              <UiSwitch
                v-for="opt in QA_ENTITY_FLAG_OPTIONS"
                :key="opt.value"
                v-model="scopeFlags[opt.value as QaEntityFlagKey]"
                :label="opt.label"
                :data-testid="'qa-scope-flag-' + opt.value"
              />
            </div>
          </div>

          <div class="qa-scope-section">
            <div class="qa-scope-list-head">
              <h3 class="qa-scope-h3">资料范围（{{ scopeMaterials.length }}）</h3>
              <UiSelect :model-value="scopePolicy" :options="scopePolicyOptions" label="统一调整版本策略" id="qa-scope-policy" class="qa-scope-policy-field" data-testid="qa-scope-policy" @update:model-value="scopePolicy = String($event) as 'all' | 'final' | ''" />
            </div>
            <ul class="qa-scope-materials" data-testid="qa-scope-materials">
              <li v-for="m in scopeMaterials" :key="m.id" class="qa-scope-material-item">
                <UiSwitch v-model="m.enabled" :label="m.title" :data-testid="'qa-scope-material-' + m.id" class="qa-scope-material-switch" />
              </li>
            </ul>
          </div>
        </template>
        <p v-if="scopeError" class="qa-card-error" role="alert">{{ scopeError }}</p>
      </div>
      <template #footer>
        <UiButton size="sm" variant="ghost" @click="scopeOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="scopeSaving" data-testid="qa-scope-save" @click="saveScope">保存范围</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.qa-panel { display: flex; flex-direction: column; gap: var(--space-3); color: var(--text); }
.qa-ask-card { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.qa-ask-card :deep(.ui-field) { gap: 4px; }
.qa-ask-controls { display: flex; align-items: flex-end; flex-wrap: wrap; gap: var(--space-3); }
.qa-chip-group { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; flex: 1; min-width: 200px; min-height: 34px; }
.qa-type-chip { min-height: 28px; padding: 2px 10px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.qa-type-chip.is-selected { background: var(--accent-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.qa-module-field { width: 240px; max-width: 100%; }
.qa-status-bar { padding: var(--space-2) var(--space-3); display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2) var(--space-3); }
.qa-status-info { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); flex: 1; min-width: 200px; }
.qa-panel :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.qa-panel :deep(.ui-badge > span) { white-space: nowrap; }
.qa-panel :deep(.ui-btn) { white-space: nowrap; }
.qa-panel :deep(.ui-switch) { min-height: 28px; min-width: 28px; }
.qa-status-nums { font-size: var(--fs-xs); color: var(--secondary); }
.qa-status-actions { margin-left: auto; display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); flex-wrap: wrap; flex-shrink: 0; }
.qa-sync-msg { flex-basis: 100%; margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.qa-sync-msg.is-error { color: var(--danger); }
.qa-muted { font-size: var(--fs-xs); color: var(--muted); }
.qa-conclusion { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.qa-conclusion-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.qa-conclusion-text { margin: 0; font-size: var(--fs-sm); color: var(--text); line-height: 1.65; white-space: pre-wrap; word-break: break-word; }
.qa-conclusion-foot { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.ref-chip { font-family: var(--font-mono, ui-monospace, monospace); font-size: var(--fs-xs); color: var(--secondary); background: var(--neutral-soft); padding: 1px 5px; border-radius: var(--radius-xs); overflow-wrap: anywhere; }
.ref-highlight { color: var(--primary); background: var(--accent-soft); }
.qa-failure { padding: var(--space-3) var(--space-4); border-color: var(--warn); background: var(--warn-soft); display: flex; flex-direction: column; gap: 4px; }
.qa-failure-title-row { display: flex; align-items: center; gap: var(--space-2); color: var(--ink); font-size: var(--fs-sm); }
.qa-failure-note { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.qa-generating { padding: var(--space-3) var(--space-4); font-size: var(--fs-sm); color: var(--primary); }
.qa-error-bar { padding: var(--space-2) var(--space-3); border-color: var(--danger); display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); color: var(--danger); font-size: var(--fs-xs); }
.qa-example-row { display: flex; flex-wrap: wrap; justify-content: center; gap: var(--space-2); }
.qa-example-chip { min-height: 28px; padding: 3px 12px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--primary); font-size: var(--fs-xs); cursor: pointer; }
.qa-example-chip:hover { background: var(--accent-soft); }
.qa-scope-body { display: flex; flex-direction: column; gap: var(--space-4); }
.qa-scope-section { display: flex; flex-direction: column; gap: var(--space-2); }
.qa-scope-h3 { margin: 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.qa-scope-flags { display: flex; flex-wrap: wrap; gap: var(--space-3); }
.qa-scope-list-head { display: flex; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); }
.qa-scope-policy-field { width: 200px; max-width: 100%; }
.qa-scope-materials { list-style: none; margin: 0; padding: 0; max-height: 280px; overflow-y: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); }
.qa-scope-material-item { padding: 4px var(--space-3); min-width: 0; font-size: var(--fs-sm); }
.qa-card-error { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
</style>
