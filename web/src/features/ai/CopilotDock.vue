<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { ApiError } from '../../api/client';
import {
  copilotApply,
  copilotPlan,
  copilotUndo,
  freshWorkspaceRevision,
  getAiSettings,
  streamCopilotChat,
} from '../../api/ai';
import type { ActionPlan, AiSettings, CopilotApplyResponse } from '../../api/ai';
import { UiBadge, UiButton, UiEmptyState } from '../../components/ui';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { useSessionStore } from '../../stores/session';
import { endAiBusy, startAiBusy, withAiBusy } from '../../composables/aiBusyOverlay';
import { notifyRecordsChanged } from '../records/recordCache';
import { closeCopilot, copilotMinimized, copilotOpen, openCopilot } from './copilotBus';
import ActionPlanCard from './ActionPlanCard.vue';

interface ToolStep {
  tool: string;
  status: string;
  summary?: string;
  count?: number;
}

interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  tools: ToolStep[];
  refs: string[];
  streaming?: boolean;
}

const route = useRoute();
const router = useRouter();
const sessionStore = useSessionStore();
const sessionAiCapable = computed(() => Boolean(sessionStore.capabilities.ai ?? sessionStore.capabilities.ai_enabled));
const drawerStack = useDrawerStack();

const aiSettings = ref<AiSettings | null>(null);
const mode = ref<'ask' | 'plan'>('ask');
const input = ref('');
const allowExternal = ref(false);
const sending = ref(false);
const messages = ref<ChatMessage[]>([]);
const plan = ref<ActionPlan | null>(null);
const applying = ref(false);
const applyResult = ref<CopilotApplyResponse | null>(null);
const appliedAt = ref(0);
const undoing = ref(false);
const undoMessage = ref('');
const stateError = ref<{ code: string; message: string } | null>(null);
const windowWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440);
const nowTick = ref(Date.now());
const inputRef = ref<HTMLTextAreaElement | null>(null);
let abortController: AbortController | null = null;
let clockTimer: ReturnType<typeof setInterval> | null = null;

const undoAvailable = computed(() => Boolean(
  applyResult.value
  && applyResult.value.applied_count > 0
  && nowTick.value - appliedAt.value < 5 * 60 * 1000
  && undoing.value === false,
));

const estimatedTokens = computed(() => Math.ceil(input.value.trim().length / 1.5));

const drawerCount = computed(() => {
  const raw = route.query.rec;
  const text = Array.isArray(raw) ? raw.join(',') : String(raw ?? '');
  return text.split(',').map((s) => s.trim()).filter(Boolean).length;
});

const dockStyle = computed(() => {
  if (windowWidth.value < 1200 || drawerCount.value === 0) return {};
  const right = Math.min(drawerCount.value * 600, Math.max(0, windowWidth.value - 380));
  return { right: `${right}px` };
});

watch(
  () => route.query.copilot,
  (val) => {
    if (val === '1') openCopilot();
  },
  { immediate: true },
);

watch(copilotOpen, (open, prev) => {
  if (open && !prev) {
    void loadAiSettings();
    void router.replace({ query: { ...route.query, copilot: '1' } }).catch(() => undefined);
  } else if (!open && prev) {
    abortController?.abort();
    if (route.query.copilot !== undefined) {
      const next = { ...route.query };
      delete next.copilot;
      void router.replace({ query: next }).catch(() => undefined);
    }
  }
});

function onResize() {
  windowWidth.value = window.innerWidth;
}

async function loadAiSettings() {
  try {
    const res = await getAiSettings();
    aiSettings.value = res.data;
    if (!res.data.is_external) allowExternal.value = true;
  } catch {
    // keep default unknown badge
  }
}

function onExternalSettingsSaved() {
  void loadAiSettings();
}

onMounted(() => {
  window.addEventListener('resize', onResize);
  window.addEventListener('tm2:ai-settings-changed', onExternalSettingsSaved);
  clockTimer = setInterval(() => { nowTick.value = Date.now(); }, 10000);
  void loadAiSettings();
});

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize);
  window.removeEventListener('tm2:ai-settings-changed', onExternalSettingsSaved);
  if (clockTimer) clearInterval(clockTimer);
  abortController?.abort();
});

function handleAiError(err: unknown) {
  if (err instanceof ApiError) {
    stateError.value = { code: err.code, message: err.message };
    return true;
  }
  if (err && typeof err === 'object' && 'code' in err) {
    const code = String((err as { code?: string }).code);
    if (code === 'ai_not_configured' || code === 'external_consent_required') {
      stateError.value = { code, message: err instanceof Error ? err.message : '需要配置或外发授权' };
      return true;
    }
  }
  return false;
}

function goAiSettings() {
  closeCopilot();
  void router.push({ path: '/settings', query: { tab: 'ai' } });
}

function toRefMarkdown(text: string): string {
  return String(text || '').replace(/\[ref:([^\]\s]+)\]/g, (_m, ref: string) => {
    return `[${ref}](#ref-${encodeURIComponent(ref)})`;
  });
}

function openRecordRef(ref: string) {
  if (/^(task|risk|agenda):\d+$/.test(ref)) {
    void drawerStack.push(ref);
  } else if (ref.startsWith('requirement:')) {
    void router.push({ path: '/requirements', query: { q: ref.slice('requirement:'.length) } });
  }
}

function onMarkdownClick(ev: MouseEvent) {
  const target = ev.target as HTMLElement | null;
  const anchor = target?.closest('a');
  if (!anchor) return;
  const href = anchor.getAttribute('href') || '';
  if (href.startsWith('#ref-')) {
    ev.preventDefault();
    openRecordRef(decodeURIComponent(href.slice(5)));
  }
}

async function send() {
  const text = input.value.trim();
  if (!text || sending.value) return;
  stateError.value = null;
  if (mode.value === 'plan') {
    await runPlan(text);
    return;
  }
  input.value = '';
  messages.value.push({ id: `u-${Date.now()}`, role: 'user', text, tools: [], refs: [] });
  const assistant = reactive<ChatMessage>({ id: `a-${Date.now()}`, role: 'assistant', text: '', tools: [], refs: [], streaming: true });
  messages.value.push(assistant);
  sending.value = true;
  abortController = new AbortController();
  const history = messages.value
    .slice(0, -2)
    .slice(-6)
    .map((m) => ({ role: m.role, content: m.text }));
  const chatBusyToken = startAiBusy({
    title: 'AI 助手正在思考与检索',
    description: '模型正在检索相关资料并组织回答，首段内容返回后即可查看',
  });
  try {
    await streamCopilotChat(
      { message: text, history, allow_external: allowExternal.value },
      (ev) => {
        if (ev.event === 'delta') {
          assistant.text += String(ev.data.text ?? '');
          if (assistant.text.trim()) endAiBusy(chatBusyToken);
        } else if (ev.event === 'tool') {
          assistant.tools.push({
            tool: String(ev.data.tool ?? ''),
            status: String(ev.data.status ?? 'done'),
            summary: ev.data.summary ? String(ev.data.summary) : undefined,
            count: typeof ev.data.count === 'number' ? ev.data.count : undefined,
          });
        } else if (ev.event === 'refs') {
          assistant.refs = Array.isArray(ev.data.refs) ? (ev.data.refs as string[]).filter((r) => typeof r === 'string') : [];
        } else if (ev.event === 'done') {
          endAiBusy(chatBusyToken);
          if (ev.data.ok === false) {
            const code = String(ev.data.error ?? 'ai_error');
            stateError.value = { code, message: String(ev.data.message ?? 'AI 问答失败') };
          } else if (typeof ev.data.text === 'string' && ev.data.text) {
            assistant.text = ev.data.text;
          }
        } else if (ev.event === 'error') {
          stateError.value = { code: String(ev.data.code ?? 'ai_error'), message: String(ev.data.message ?? 'AI 调用失败') };
        }
      },
      abortController.signal,
    );
  } catch (err) {
    if ((err as { name?: string })?.name !== 'AbortError') {
      if (!handleAiError(err)) stateError.value = { code: 'request_failed', message: err instanceof Error ? err.message : '请求失败' };
    }
  } finally {
    endAiBusy(chatBusyToken);
    assistant.streaming = false;
    sending.value = false;
  }
}

async function runPlan(instruction: string) {
  sending.value = true;
  plan.value = null;
  applyResult.value = null;
  appliedAt.value = 0;
  undoMessage.value = '';
  try {
    const res = await withAiBusy(
      { title: 'AI 正在生成操作计划', description: '模型正在拆解指令并生成待确认的修改建议，确认后才会写入数据' },
      () => copilotPlan({ instruction, allow_external: allowExternal.value }),
    );
    plan.value = res.data;
  } catch (err) {
    if (!handleAiError(err)) stateError.value = { code: 'plan_failed', message: err instanceof Error ? err.message : '生成修改建议失败' };
  } finally {
    sending.value = false;
  }
}

async function onApplyPlan(selectedIds: string[], overrides: Record<string, Record<string, unknown>>) {
  if (!plan.value || applying.value) return;
  applying.value = true;
  undoMessage.value = '';
  try {
    const rev = await freshWorkspaceRevision();
    const res = await copilotApply({ plan_id: plan.value.plan_id, selected_item_ids: selectedIds, overrides }, rev);
    applyResult.value = res.data;
    appliedAt.value = Date.now();
    nowTick.value = Date.now();
    notifyRecordsChanged({ workspaceRevision: res.revision ?? rev });
  } catch (err) {
    if (!handleAiError(err)) undoMessage.value = err instanceof Error ? err.message : '应用失败';
  } finally {
    applying.value = false;
  }
}

async function onUndo() {
  if (!applyResult.value || undoing.value) return;
  undoing.value = true;
  try {
    const res = await copilotUndo({ apply_batch_id: applyResult.value.apply_batch_id });
    undoMessage.value = `已撤销 ${res.data.undone_count} 项修改`;
    appliedAt.value = 0;
    notifyRecordsChanged({ workspaceRevision: res.revision ?? undefined });
  } catch (err) {
    undoMessage.value = err instanceof Error ? err.message : '撤销失败';
  } finally {
    undoing.value = false;
  }
}
</script>

<template>
  <button
    v-if="copilotOpen && copilotMinimized"
    type="button"
    class="copilot-minibar glass-surface"
    data-testid="copilot-minibar"
    aria-label="展开 AI 助手"
    @click="copilotMinimized = false"
  >
    <UiBadge :variant="aiSettings?.configured || sessionAiCapable ? 'ok' : 'neutral'">AI</UiBadge>
    <span>AI 助手</span>
  </button>

  <aside
    v-else-if="copilotOpen"
    class="copilot-dock glass-surface"
    :class="{ 'is-overlay': windowWidth < 1200 }"
    :style="dockStyle"
    data-testid="copilot-dock"
    aria-label="AI 助手面板"
  >
    <header class="dock-header">
      <div class="dock-title-row">
        <h2 class="dock-title">AI 助手</h2>
        <UiBadge :variant="aiSettings?.configured || aiSettings?.is_local ? 'ok' : 'neutral'">
          {{ aiSettings?.configured || aiSettings?.is_local ? '模型已配置' : '模型未配置' }}
        </UiBadge>
      </div>
      <div class="dock-header-actions">
        <button type="button" class="dock-icon-btn" aria-label="最小化 AI 助手" title="最小化" @click="copilotMinimized = true">—</button>
        <button type="button" class="dock-icon-btn" aria-label="关闭 AI 助手" title="关闭" @click="closeCopilot">×</button>
      </div>
    </header>

    <div class="dock-mode-bar">
      <div class="mode-segments" role="group" aria-label="助手模式">
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': mode === 'ask' }"
          :aria-pressed="mode === 'ask'"
          data-testid="copilot-mode-ask"
          @click="mode = 'ask'"
        >只问数据</button>
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': mode === 'plan' }"
          :aria-pressed="mode === 'plan'"
          data-testid="copilot-mode-plan"
          @click="mode = 'plan'"
        >生成修改建议</button>
      </div>
      <label v-if="aiSettings?.is_external" class="consent-check">
        <input v-model="allowExternal" type="checkbox" data-testid="copilot-consent" />
        <span>允许发送至外部模型（会产生 token 费用）</span>
      </label>
      <p v-else-if="estimatedTokens > 0 && input.trim()" class="cost-fact tabular">本次输入约 {{ input.trim().length }} 字 · 预估 {{ estimatedTokens }} tokens</p>
    </div>

    <div class="dock-body">
      <div v-if="stateError" class="ai-state-card" :class="{ 'is-consent': stateError.code === 'external_consent_required' }" data-testid="copilot-state-card" role="alert">
        <strong class="state-card-title">
          {{ stateError.code === 'external_consent_required' ? '需要同意外发授权' : stateError.code === 'ai_not_configured' ? '模型未配置或不可用' : 'AI 请求未完成' }}
        </strong>
        <p class="state-card-msg">{{ stateError.message }}</p>
        <div class="state-card-actions">
          <UiButton v-if="stateError.code === 'ai_not_configured' || stateError.code === 'external_consent_required'" size="sm" variant="secondary" @click="goAiSettings">前往 AI 设置</UiButton>
          <button type="button" class="link-btn" aria-label="关闭状态卡" @click="stateError = null">关闭</button>
        </div>
      </div>

      <template v-if="mode === 'ask'">
        <UiEmptyState v-if="!messages.length" title="暂无对话" compact>
          <template #actions>
            <UiButton size="sm" variant="secondary" @click="inputRef?.focus()">输入问题</UiButton>
          </template>
        </UiEmptyState>
        <ol v-else class="message-list" aria-label="对话消息列表">
          <li v-for="m in messages" :key="m.id" class="message-item" :class="`is-${m.role}`" :data-role="m.role">
            <div v-if="m.role === 'user'" class="bubble user-bubble">{{ m.text }}</div>
            <div v-else class="bubble assistant-bubble">
              <div v-if="m.tools.length" class="tool-steps">
                <div v-for="(t, ti) in m.tools" :key="`${m.id}-tool-${ti}`" class="tool-step" :data-status="t.status">
                  <UiBadge :variant="t.status === 'done' ? 'ok' : 'info'">{{ t.status === 'done' ? '已完成' : '执行中' }}</UiBadge>
                  <span class="tool-name">{{ t.tool }}</span>
                  <span v-if="t.summary" class="tool-summary">{{ t.summary }}</span>
                </div>
              </div>
              <div class="md-body" v-safe-html="toRefMarkdown(m.text)" @click="onMarkdownClick" />
              <p v-if="m.streaming && !m.text" class="streaming-hint">正在检索与生成…</p>
              <div v-if="m.refs.length" class="ref-chips" aria-label="引用来源">
                <button
                  v-for="r in m.refs"
                  :key="`${m.id}-${r}`"
                  type="button"
                  class="ref-chip"
                  data-testid="copilot-ref-chip"
                  :data-ref="r"
                  @click="openRecordRef(r)"
                >{{ r }}</button>
              </div>
            </div>
          </li>
        </ol>
      </template>

      <template v-else>
        <UiEmptyState v-if="!plan && !sending" title="暂无修改计划" compact>
          <template #actions>
            <UiButton size="sm" variant="secondary" @click="inputRef?.focus()">输入指令</UiButton>
          </template>
        </UiEmptyState>
        <div v-if="sending && mode === 'plan'" class="plan-loading" aria-busy="true">正在生成并试执行核对…</div>
        <ActionPlanCard
          v-if="plan"
          :plan="plan"
          :applying="applying"
          :apply-result="applyResult"
          :undo-available="undoAvailable"
          :undoing="undoing"
          :undo-message="undoMessage"
          @apply="onApplyPlan"
          @undo="onUndo"
        />
      </template>
    </div>

    <form class="dock-composer" @submit.prevent="send">
      <label for="copilot-input" class="sr-only">{{ mode === 'ask' ? '输入问题' : '输入修改指令' }}</label>
      <textarea
        id="copilot-input"
        ref="inputRef"
        v-model="input"
        class="composer-input"
        rows="3"
        :placeholder="mode === 'ask' ? '输入问题' : '输入修改指令'"
        data-testid="copilot-input"
        @keydown.enter.exact.prevent="send"
      />
      <div class="composer-foot">
        <span class="composer-token tabular">约 {{ estimatedTokens }} tokens</span>
        <UiButton type="submit" size="sm" variant="primary" :loading="sending" :disabled="!input.trim()" data-testid="copilot-send">
          {{ mode === 'ask' ? '发送' : '生成计划' }}
        </UiButton>
      </div>
    </form>
  </aside>
</template>

<style scoped>
.copilot-dock {
  position: fixed;
  top: 48px;
  right: 0;
  bottom: 0;
  width: 380px;
  max-width: 100vw;
  z-index: 1050;
  display: flex;
  flex-direction: column;
  background-color: var(--surface);
  border-left: 1px solid var(--line-strong);
  box-shadow: var(--shadow-pop);
  transition: right var(--motion-base) var(--ease-standard);
}
.copilot-dock.is-overlay { z-index: 1200; }
.copilot-minibar {
  position: fixed;
  right: 24px;
  bottom: 24px;
  z-index: 1050;
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-4);
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  color: var(--ink);
  font-size: var(--fs-sm);
  cursor: pointer;
  box-shadow: var(--shadow-pop);
}
.dock-header { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); }
.dock-title-row { display: flex; align-items: center; gap: var(--space-2); min-width: 0; }
.dock-title { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.dock-header-actions { display: flex; align-items: center; gap: var(--space-1); }
.dock-icon-btn { width: 28px; height: 28px; border: 1px solid transparent; border-radius: var(--radius-xs); background: transparent; color: var(--secondary); font-size: 16px; cursor: pointer; }
.dock-icon-btn:hover, .dock-icon-btn:focus-visible { border-color: var(--line-strong); color: var(--ink); }
.dock-mode-bar { padding: var(--space-3) var(--space-4); border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: var(--space-2); }
.mode-segments { display: flex; padding: 2px; border-radius: var(--radius-sm); background: var(--neutral-soft); border: 1px solid var(--line); }
.mode-btn { flex: 1; height: 28px; border: 0; border-radius: var(--radius-xs); background: transparent; color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.mode-btn.is-active { background: var(--surface); color: var(--primary); font-weight: 600; box-shadow: var(--shadow-card); }
.consent-check { display: flex; align-items: flex-start; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); }
.cost-fact { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.dock-body { flex: 1; min-height: 0; overflow-y: auto; padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.message-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.message-item { display: flex; }
.message-item.is-user { justify-content: flex-end; }
.bubble { max-width: 100%; padding: var(--space-2) var(--space-3); border-radius: var(--radius-md); font-size: var(--fs-sm); line-height: 1.55; }
.user-bubble { background: var(--accent-soft); color: var(--ink); border: 1px solid var(--line); }
.assistant-bubble { width: 100%; background: var(--surface); border: 1px solid var(--line); color: var(--text); }
.md-body { overflow-wrap: anywhere; }
.md-body :deep(p) { margin: 0 0 var(--space-2); }
.md-body :deep(a[href^="#ref-"]) { display: inline-block; padding: 0 6px; margin: 0 2px; border-radius: 999px; background: var(--accent-soft); color: var(--primary); font-size: var(--fs-xs); text-decoration: none; font-weight: 600; }
.tool-steps { display: flex; flex-direction: column; gap: var(--space-1); margin-bottom: var(--space-2); }
.tool-step { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); padding: var(--space-1) var(--space-2); background: var(--neutral-soft); border-radius: var(--radius-xs); font-size: var(--fs-xs); }
.tool-name { font-family: var(--font-mono, monospace); color: var(--ink); }
.tool-summary { color: var(--secondary); }
.ref-chips { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-top: var(--space-2); padding-top: var(--space-2); border-top: 1px solid var(--line); }
.ref-chip { padding: 2px 8px; border: 1px solid var(--line-strong); border-radius: 999px; background: var(--accent-soft); color: var(--primary); font-size: var(--fs-xs); cursor: pointer; }
.ref-chip:hover, .ref-chip:focus-visible { border-color: var(--primary); }
.streaming-hint { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.ai-state-card { padding: var(--space-3); border: 1px solid var(--warn); background: var(--warn-soft, var(--neutral-soft)); border-radius: var(--radius-sm); display: flex; flex-direction: column; gap: var(--space-2); }
.state-card-title { font-size: var(--fs-sm); color: var(--ink); }
.state-card-msg { margin: 0; font-size: var(--fs-xs); color: var(--text); }
.state-card-actions { display: flex; align-items: center; gap: var(--space-3); }
.link-btn { border: 0; background: transparent; color: var(--primary); font-size: var(--fs-xs); cursor: pointer; text-decoration: underline; }
.plan-loading { font-size: var(--fs-xs); color: var(--secondary); padding: var(--space-3); }
.dock-composer { padding: var(--space-3) var(--space-4); border-top: 1px solid var(--line); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.composer-input { width: 100%; resize: vertical; padding: var(--space-2) var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); font-family: inherit; }
.composer-input:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.composer-foot { display: flex; align-items: center; justify-content: space-between; }
.composer-token { font-size: var(--fs-xs); color: var(--muted); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
