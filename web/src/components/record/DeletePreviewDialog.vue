<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { ApiError } from '../../api/client';
import { runCommands } from '../../api/modules';
import { UiButton, UiDialog, UiInput } from '../ui';

export interface DeleteTarget {
  kind: string;
  id: number;
  name: string;
  confirmations?: Array<{ type: string; id: number; name: string }>;
}

const props = defineProps<{
  open: boolean;
  target: DeleteTarget | null;
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  deleted: [ids: number[]];
}>();

const confirmations = ref<Array<{ type: string; id: number; name: string }>>([]);
const inputs = ref<Record<string, string>>({});
const summary = ref<Record<string, number> | null>(null);
const loadingPreflight = ref(false);
const deleting = ref(false);
const errorText = ref('');

function applyConfirmations(list: Array<{ type: string; id: number; name: string }>) {
  confirmations.value = list;
  const next: Record<string, string> = {};
  for (const c of list) {
    const key = `${c.type}:${c.id}`;
    next[key] = inputs.value[key] ?? '';
  }
  inputs.value = next;
}

watch(
  () => [props.open, props.target] as const,
  async ([open, target]) => {
    if (!open || !target) return;
    inputs.value = {};
    errorText.value = '';
    summary.value = null;
    applyConfirmations(target.confirmations?.length ? target.confirmations : [{ type: target.kind, id: target.id, name: target.name }]);
    if (target.kind === 'module' || target.kind === 'stage') {
      loadingPreflight.value = true;
      try {
        await runCommands([{ op: 'delete', type: target.kind, id: target.id }]);
      } catch (err) {
        const apiErr = err as ApiError;
        const details = (apiErr?.details ?? {}) as Record<string, unknown>;
        if (Array.isArray(details.confirmations)) applyConfirmations(details.confirmations as Array<{ type: string; id: number; name: string }>);
        if (details.summary && typeof details.summary === 'object') summary.value = details.summary as Record<string, number>;
      } finally {
        loadingPreflight.value = false;
      }
    }
  },
);

const canConfirm = computed(() =>
  confirmations.value.length > 0 &&
  confirmations.value.every((c) => inputs.value[`${c.type}:${c.id}`] === c.name) &&
  !deleting.value,
);

function close() {
  if (deleting.value) return;
  emit('update:open', false);
}

async function confirmDelete() {
  if (!props.target || !canConfirm.value) return;
  deleting.value = true;
  errorText.value = '';
  try {
    const acks = confirmations.value.map((c) => ({ type: c.type, id: c.id, name: c.name }));
    const ops = confirmations.value.map((c) => ({ op: 'delete' as const, type: c.type, id: c.id }));
    await runCommands(ops, { acknowledgements: acks });
    emit('deleted', confirmations.value.map((c) => c.id));
    emit('update:open', false);
  } catch (err) {
    const apiErr = err as ApiError;
    const details = (apiErr?.details ?? {}) as Record<string, unknown>;
    if (apiErr?.code === 'confirm_deletion' && Array.isArray(details.confirmations)) {
      applyConfirmations(details.confirmations as Array<{ type: string; id: number; name: string }>);
    }
    if (details.summary && typeof details.summary === 'object') summary.value = details.summary as Record<string, number>;
    errorText.value = apiErr?.message || '删除失败';
  } finally {
    deleting.value = false;
  }
}
</script>

<template>
  <UiDialog :open="open" title="确认删除" size="sm" :close-on-overlay="false" confirm-capability="delete-confirm" @update:open="(v) => !v && close()">
    <div v-if="target" class="del-body" data-testid="delete-preview-dialog">
      <p class="del-target">{{ target.name }}</p>
      <p v-if="summary && (summary.records || summary.stages)" class="del-impact tabular" data-testid="delete-impact">
        将同时删除 {{ summary.stages ?? 0 }} 个阶段、{{ summary.records ?? 0 }} 条关联记录。
      </p>
      <div v-if="!canConfirm" class="del-hint">
        <span v-for="c in confirmations" :key="`${c.type}:${c.id}`" class="del-expected">请输入完整名称：{{ c.name }}</span>
      </div>
      <UiInput
        v-for="c in confirmations"
        :key="`${c.type}:${c.id}`"
        :model-value="inputs[`${c.type}:${c.id}`] || ''"
        :label="confirmations.length > 1 ? `输入名称（${c.id}）` : '确认名称'"
        :data-testid="`delete-name-input-${c.id}`"
        placeholder="输入完整名称"
        @update:model-value="(v) => { inputs[`${c.type}:${c.id}`] = v; }"
      />
      <p v-if="errorText" class="ui-field-error" role="alert">{{ errorText }}</p>
    </div>
    <template #footer>
      <UiButton variant="secondary" :disabled="deleting" @click="close">取消</UiButton>
      <UiButton variant="danger" :disabled="!canConfirm" :loading="deleting" data-testid="delete-confirm-btn" @click="confirmDelete">删除</UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.del-body { display: flex; flex-direction: column; gap: var(--space-4); }
.del-target { margin: 0; font-weight: 600; color: var(--ink); font-size: var(--fs-lg); overflow-wrap: anywhere; }
.del-impact { margin: 0; color: var(--danger); font-size: var(--fs-sm); font-weight: 600; }
.del-hint { display: flex; flex-direction: column; gap: var(--space-1); }
.del-expected { font-size: var(--fs-xs); color: var(--secondary); overflow-wrap: anywhere; user-select: all; }
</style>
