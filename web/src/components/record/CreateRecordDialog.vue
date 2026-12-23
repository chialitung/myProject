<script setup lang="ts">
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { KIND_LABELS } from '../../features/records/format';
import { createDialogState } from '../../features/records/createBus';
import { useWorkspaceStore } from '../../stores/workspace';
import { useToast } from '../../composables/useToast';
import { UiDialog } from '../ui';
import RecordForm from './RecordForm.vue';

const router = useRouter();
const workspace = useWorkspaceStore();
const toast = useToast();

const prefillMerged = computed(() => {
  const firstMod = workspace.modules.find((m) => !m.archived);
  const base: Record<string, unknown> = {
    module_id: firstMod?.id ?? null,
    stage_id: firstMod?.stages?.[0]?.id ?? null,
  };
  return { ...base, ...createDialogState.prefill };
});

function onClose(open: boolean) {
  if (!open) createDialogState.open = false;
}

function onCreated(item: { id: number; kind: string; title: string }) {
  createDialogState.open = false;
  toast.success(`已创建：${item.title}`, 2000);
  void router.push({ path: router.currentRoute.value.path, query: { ...router.currentRoute.value.query, rec: `${item.kind}:${item.id}`, create: undefined } });
}
</script>

<template>
  <UiDialog :open="createDialogState.open" :title="`新建${KIND_LABELS[createDialogState.kind] || '记录'}`" width="680px" @update:open="onClose">
    <RecordForm
      v-if="createDialogState.open"
      :key="`${createDialogState.kind}-${createDialogState.nonce}`"
      :create-kind="createDialogState.kind"
      :initial-values="prefillMerged"
      @created="onCreated"
      @cancel="createDialogState.open = false"
    />
  </UiDialog>
</template>
