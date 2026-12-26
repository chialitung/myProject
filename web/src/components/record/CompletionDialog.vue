<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue';
import type { ApiError } from '../../api/client';
import type { RecordDetail } from '../../api/types';
import { localToday } from '../../features/records/format';
import { useFieldAiReview } from '../../features/ai/useFieldAiReview';
import FieldAiReviewDialog from '../../features/ai/FieldAiReviewDialog.vue';
import V1MdField from '../../features/home-v1/V1MdField.vue';
import { useToast } from '../../composables/useToast';
import { KIND_LABELS } from '../../features/records/format';
import { UiButton, UiDialog, UiInput } from '../ui';

export interface CompletionItemLite {
  kind: string;
  id: number;
  title: string;
  detail?: string | null;
  desc?: string | null;
  description?: string | null;
  action?: string | null;
  due_date?: string | null;
  actual_date?: string | null;
  result?: string | null;
  done_date?: string | null;
  conclusion?: string | null;
  resolved_at?: string | null;
  note?: string | null;
}

const props = defineProps<{
  open: boolean;
  item: CompletionItemLite | null;
  onSubmit: (fields: Record<string, unknown>, acknowledgements: Array<{ type: string; id: number }>) => Promise<RecordDetail | void>;
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  completed: [item: RecordDetail | void];
}>();

const toast = useToast();
const actualDate = ref('');
const resultText = ref('');
const doneDate = ref('');
const conclusionText = ref('');
const riskStatus = ref<'' | 'resolved' | 'ignored'>('');
const resolvedDate = ref('');
const noteText = ref('');
const fieldErrors = reactive<Record<string, string>>({});
const phase = ref<'fields' | 'deps'>('fields');
const pendingDeps = ref<string[]>([]);
const submitting = ref(false);
const errorText = ref('');
let lastFields: Record<string, unknown> = {};

const dialogTitle = computed(() => {
  if (props.item?.kind === 'risk') return '完成风险';
  if (props.item?.kind === 'agenda') return '完成事项';
  return '完成工作项';
});

const { reviewOpen, reviewProps, openReview, applyReview, canRestore, restore, clearSnapshots } =
  useFieldAiReview((msg, isErr) => {
    if (isErr) toast.error(msg);
    else toast.success(msg);
  });

watch(
  () => [props.open, props.item] as const,
  ([open]) => {
    reviewOpen.value = false;
    if (!open) {
      clearSnapshots();
      return;
    }
    phase.value = 'fields';
    pendingDeps.value = [];
    errorText.value = '';
    lastFields = {};
    for (const key of Object.keys(fieldErrors)) delete fieldErrors[key];
    clearSnapshots();
    actualDate.value = props.item?.actual_date || localToday();
    resultText.value = props.item?.result || '';
    doneDate.value = props.item?.done_date || props.item?.due_date || localToday();
    conclusionText.value = props.item?.conclusion || '';
    riskStatus.value = '';
    resolvedDate.value = props.item?.resolved_at || localToday();
    noteText.value = props.item?.note || '';
  },
  { immediate: true },
);

watch([actualDate, resultText, doneDate, conclusionText, riskStatus, resolvedDate, noteText], () => {
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key];
});

function close() {
  if (submitting.value) return;
  reviewOpen.value = false;
  emit('update:open', false);
}

let lastAiTrigger: HTMLElement | null = null;

watch(reviewOpen, (open) => {
  if (open) {
    lastAiTrigger = (document.activeElement as HTMLElement | null) ?? null;
    return;
  }
  const target = lastAiTrigger;
  lastAiTrigger = null;
  void nextTick(() => {
    if (props.open && target && target.isConnected && !target.closest('[inert]')) target.focus();
  });
});

function onDialogOpenChange(value: boolean) {
  if (value) return;
  if (reviewOpen.value) {
    reviewOpen.value = false;
    return;
  }
  close();
}

function onInlineReviewOpenChange(value: boolean) {
  if (!value) reviewOpen.value = false;
}

function extractDeps(err: unknown): string[] {
  const e = err as ApiError;
  const d = (e?.details ?? {}) as Record<string, unknown>;
  const raw = d.pending ?? d.endpoints;
  if (Array.isArray(raw)) return raw.map(String);
  const conf = d.confirmations;
  if (Array.isArray(conf)) return conf.map((c) => String((c as { name?: string })?.name ?? c));
  return [];
}

function handleAiClick(field: string) {
  const configs: Record<string, { label: string; get: () => string; set: (v: string) => void }> = {
    result: { label: '完成结果', get: () => resultText.value, set: (v) => { resultText.value = v; } },
    note: { label: '解决说明 / 忽略原因', get: () => noteText.value, set: (v) => { noteText.value = v; } },
    conclusion: { label: '结论', get: () => conclusionText.value, set: (v) => { conclusionText.value = v; } },
  };
  const cfg = configs[field];
  if (!cfg || !props.item) return;
  lastAiTrigger = (document.activeElement as HTMLElement | null) ?? null;
  const text = cfg.get();
  if (!text.trim()) {
    fieldErrors[field] = `请先填写${cfg.label}`;
    toast.error(`请先填写${cfg.label}`);
    return;
  }
  const context = props.item.detail || props.item.desc || props.item.description
    ? {
        ...(props.item.detail ? { detail: props.item.detail } : {}),
        ...(props.item.desc || props.item.description ? { desc: (props.item.desc || props.item.description) as string } : {}),
        ...(props.item.action ? { action: props.item.action } : {}),
      }
    : undefined;
  openReview({
    key: field,
    kind: props.item.kind,
    field,
    label: cfg.label,
    text,
    context,
    get: cfg.get,
    set: cfg.set,
  });
}

async function submit(acks: Array<{ type: string; id: number }> = []) {
  if (!props.item || submitting.value) return;
  errorText.value = '';
  if (!acks.length) {
    if (props.item.kind === 'task') {
      if (!actualDate.value.trim() || !resultText.value.trim()) {
        if (!actualDate.value.trim()) fieldErrors.actualDate = '请填写完成日期';
        if (!resultText.value.trim()) fieldErrors.result = '请填写完成结果';
        errorText.value = '完成时须填写完成日期和结果';
        return;
      }
      lastFields = { actual_date: actualDate.value, result: resultText.value };
    } else if (props.item.kind === 'risk') {
      if (riskStatus.value !== 'resolved' && riskStatus.value !== 'ignored') {
        fieldErrors.riskStatus = '请选择已解决或已忽略';
        errorText.value = fieldErrors.riskStatus;
        return;
      }
      if (!resolvedDate.value.trim()) {
        fieldErrors.resolvedDate = '请填写日期';
        errorText.value = '请填写解决或判定日期';
        return;
      }
      lastFields = {
        status: riskStatus.value,
        resolved_at: resolvedDate.value,
        note: noteText.value,
      };
    } else {
      if (!doneDate.value.trim() || !conclusionText.value.trim()) {
        if (!doneDate.value.trim()) fieldErrors.doneDate = '请填写完成日期';
        if (!conclusionText.value.trim()) fieldErrors.conclusion = '请填写结论';
        errorText.value = '已完成事项须填写完成日期与结论';
        return;
      }
      lastFields = { done_date: doneDate.value, conclusion: conclusionText.value, status: 'done' };
    }
  }
  submitting.value = true;
  try {
    const saved = await props.onSubmit(lastFields, acks);
    emit('completed', saved);
    emit('update:open', false);
  } catch (err) {
    const apiErr = err as ApiError;
    if (apiErr?.status === 409 && apiErr.code === 'unfinished_dependencies') {
      pendingDeps.value = extractDeps(apiErr);
      phase.value = 'deps';
    } else {
      errorText.value = (err as Error)?.message || '保存失败';
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <UiDialog
    :open="open"
    :title="dialogTitle"
    size="lg"
    :close-on-overlay="!reviewOpen"
    @update:open="onDialogOpenChange"
  >
    <div v-if="item" v-show="!reviewOpen" class="completion-body" data-testid="completion-body" :data-kind="item.kind">
      <div class="completion-summary">
        <span class="completion-kind">{{ KIND_LABELS[item.kind] || item.kind }}</span>
        <p class="completion-target">{{ item.title }}</p>
      </div>
      <template v-if="phase === 'fields'">
        <template v-if="item.kind === 'task'">
          <UiInput v-model="actualDate" type="date" label="完成日期" :error="fieldErrors.actualDate" data-testid="completion-actual-date" />
          <V1MdField
            id="completion-result-input"
            v-model="resultText"
            label="完成结果"
            placeholder="完成了什么、产出在哪里"
            :rows="5"
            required
            ai="result"
            data-testid="completion-result"
            :error="fieldErrors.result"
            error-key="result"
            :can-restore="canRestore('result', resultText)"
            @ai-click="handleAiClick"
            @restore="restore('result')"
          />
        </template>
        <template v-else-if="item.kind === 'risk'">
          <div class="completion-mode-field" :class="{ 'has-error': fieldErrors.riskStatus }">
            <span class="completion-label">完成方式 <b>*</b></span>
            <div class="completion-mode-options" role="radiogroup" aria-label="完成方式" data-testid="completion-risk-mode">
              <button
                type="button"
                class="completion-mode-btn"
                :class="{ 'is-selected': riskStatus === 'resolved' }"
                role="radio"
                :aria-checked="riskStatus === 'resolved'"
                data-testid="completion-risk-resolved"
                @click="riskStatus = 'resolved'"
              >
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="M8 12.2l2.7 2.7 5.5-5.8" />
                </svg>
                <span>已解决</span>
              </button>
              <button
                type="button"
                class="completion-mode-btn"
                :class="{ 'is-selected': riskStatus === 'ignored' }"
                role="radio"
                :aria-checked="riskStatus === 'ignored'"
                data-testid="completion-risk-ignored"
                @click="riskStatus = 'ignored'"
              >
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="9" /><path d="M8.5 8.5l7 7M15.5 8.5l-7 7" />
                </svg>
                <span>已忽略</span>
              </button>
            </div>
          </div>
          <UiInput
            v-model="resolvedDate"
            type="date"
            :label="riskStatus === 'ignored' ? '判定日期' : '解决日期'"
            :error="fieldErrors.resolvedDate"
            data-testid="completion-resolved-date"
          />
          <V1MdField
            id="completion-note-input"
            v-model="noteText"
            label="解决说明 / 忽略原因"
            placeholder="记录处理结果或忽略原因"
            :rows="5"
            ai="note"
            data-testid="completion-note"
            :can-restore="canRestore('note', noteText)"
            @ai-click="handleAiClick"
            @restore="restore('note')"
          />
        </template>
        <template v-else>
          <UiInput v-model="doneDate" type="date" label="完成日期" :error="fieldErrors.doneDate" data-testid="completion-done-date" />
          <V1MdField
            id="completion-conclusion-input"
            v-model="conclusionText"
            label="结论"
            placeholder="明确了什么、谁来跟进"
            :rows="5"
            required
            ai="conclusion"
            data-testid="completion-conclusion"
            :error="fieldErrors.conclusion"
            error-key="conclusion"
            :can-restore="canRestore('conclusion', conclusionText)"
            @ai-click="handleAiClick"
            @restore="restore('conclusion')"
          />
        </template>
      </template>
      <template v-else>
        <p class="dep-title">以下前置依赖未完成：</p>
        <ul class="dep-list" data-testid="unfinished-dep-list">
          <li v-for="dep in pendingDeps" :key="dep" class="tabular">{{ dep }}</li>
        </ul>
      </template>
      <p v-if="errorText" class="ui-field-error completion-error" role="alert">{{ errorText }}</p>
    </div>
    <FieldAiReviewDialog
      v-if="reviewOpen"
      inline
      :open="reviewOpen"
      v-bind="reviewProps"
      @update:open="onInlineReviewOpenChange"
      @apply="applyReview"
    />
    <template v-if="!reviewOpen" #footer>
      <UiButton variant="secondary" :disabled="submitting" @click="close">取消</UiButton>
      <UiButton v-if="phase === 'fields'" variant="primary" :loading="submitting" data-testid="completion-submit" @click="submit()">确认完成</UiButton>
      <UiButton v-else variant="primary" :loading="submitting" data-testid="completion-ack-deps" @click="submit([{ type: 'dependencies', id: item!.id }])">仍要完成</UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.completion-body { display: flex; flex-direction: column; gap: var(--space-6); }
.completion-summary { display: flex; align-items: flex-start; gap: var(--space-4); padding: var(--space-5) var(--space-6); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.completion-kind { flex: none; padding: 2px var(--space-4); border-radius: var(--radius-pill); background: var(--accent-soft); color: var(--primary); font-size: var(--fs-xs); font-weight: 600; }
.completion-target { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); line-height: 1.5; overflow-wrap: anywhere; }
.completion-mode-field { display: flex; flex-direction: column; gap: var(--space-3); }
.completion-label { font-size: var(--fs-sm); font-weight: 500; color: var(--secondary); }
.completion-label b { color: var(--danger); }
.completion-mode-options { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-5); }
.completion-mode-btn { display: flex; align-items: center; justify-content: center; gap: var(--space-4); min-height: 52px; padding: var(--space-4) var(--space-6); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font: inherit; font-size: var(--fs-md); font-weight: 500; cursor: pointer; transition: background-color var(--motion-fast) var(--ease-standard), border-color var(--motion-fast) var(--ease-standard), color var(--motion-fast) var(--ease-standard); }
.completion-mode-btn:hover { border-color: var(--primary); background: var(--accent-soft); }
.completion-mode-btn.is-selected { border-color: var(--primary); background: var(--accent-soft); color: var(--primary); font-weight: 600; box-shadow: inset 0 0 0 1px var(--primary); }
.completion-mode-btn:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.completion-mode-field.has-error .completion-mode-options { border-radius: var(--radius-sm); outline: 1px solid var(--danger); outline-offset: 3px; }
.dep-title { margin: 0; color: var(--warn); font-size: var(--fs-sm); font-weight: 600; }
.dep-list { margin: 0; padding-left: var(--space-6); display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-sm); color: var(--text); }
.completion-error { margin: 0; }
@media (max-width: 767px) {
  .completion-mode-options { grid-template-columns: 1fr; }
  .completion-summary { flex-direction: column; gap: var(--space-3); }
}
</style>
