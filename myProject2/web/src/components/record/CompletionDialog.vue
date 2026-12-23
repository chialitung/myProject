<script setup lang="ts">
import { ref, watch } from 'vue';
import type { ApiError } from '../../api/client';
import type { RecordDetail } from '../../api/types';
import { localToday } from '../../features/records/format';
import { UiButton, UiDialog, UiInput, UiTextarea } from '../ui';

export interface CompletionItemLite {
  kind: string;
  id: number;
  title: string;
  due_date?: string | null;
  actual_date?: string | null;
  result?: string | null;
  done_date?: string | null;
  conclusion?: string | null;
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

const actualDate = ref('');
const resultText = ref('');
const doneDate = ref('');
const conclusionText = ref('');
const phase = ref<'fields' | 'deps'>('fields');
const pendingDeps = ref<string[]>([]);
const submitting = ref(false);
const errorText = ref('');
let lastFields: Record<string, unknown> = {};

watch(
  () => props.open,
  (open) => {
    if (!open) return;
    phase.value = 'fields';
    pendingDeps.value = [];
    errorText.value = '';
    lastFields = {};
    actualDate.value = props.item?.actual_date || localToday();
    resultText.value = props.item?.result || '';
    doneDate.value = props.item?.done_date || props.item?.due_date || localToday();
    conclusionText.value = props.item?.conclusion || '';
  },
);

function close() {
  if (submitting.value) return;
  emit('update:open', false);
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

async function submit(acks: Array<{ type: string; id: number }> = []) {
  if (!props.item || submitting.value) return;
  errorText.value = '';
  if (!acks.length) {
    if (props.item.kind === 'task') {
      if (!actualDate.value.trim() || !resultText.value.trim()) {
        errorText.value = '完成时须填写完成日期和结果';
        return;
      }
      lastFields = { actual_date: actualDate.value, result: resultText.value };
    } else {
      if (!doneDate.value.trim() || !conclusionText.value.trim()) {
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
    :title="item?.kind === 'agenda' ? '完成事项' : '完成工作项'"
    width="440px"
    @update:open="(v) => !v && close()"
  >
    <div v-if="item" class="completion-body">
      <p class="completion-target">{{ item.title }}</p>
      <template v-if="phase === 'fields'">
        <template v-if="item.kind === 'task'">
          <UiInput v-model="actualDate" type="date" label="完成日期" data-testid="completion-actual-date" />
          <UiTextarea v-model="resultText" label="完成结果" :rows="3" data-testid="completion-result" />
        </template>
        <template v-else>
          <UiInput v-model="doneDate" type="date" label="完成日期" data-testid="completion-done-date" />
          <UiTextarea v-model="conclusionText" label="结论" :rows="3" data-testid="completion-conclusion" />
        </template>
      </template>
      <template v-else>
        <p class="dep-title">以下前置依赖未完成：</p>
        <ul class="dep-list" data-testid="unfinished-dep-list">
          <li v-for="dep in pendingDeps" :key="dep" class="tabular">{{ dep }}</li>
        </ul>
      </template>
      <p v-if="errorText" class="ui-field-error" role="alert">{{ errorText }}</p>
    </div>
    <template #footer>
      <UiButton variant="secondary" :disabled="submitting" @click="close">取消</UiButton>
      <UiButton v-if="phase === 'fields'" variant="primary" :loading="submitting" data-testid="completion-submit" @click="submit()">确认完成</UiButton>
      <UiButton v-else variant="primary" :loading="submitting" data-testid="completion-ack-deps" @click="submit([{ type: 'dependencies', id: item!.id }])">仍要完成</UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.completion-body { display: flex; flex-direction: column; gap: var(--space-4); }
.completion-target { margin: 0; font-weight: 600; color: var(--ink); }
.dep-title { margin: 0; color: var(--warn); font-size: var(--fs-sm); font-weight: 600; }
.dep-list { margin: 0; padding-left: var(--space-6); display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-sm); color: var(--text); }
</style>
