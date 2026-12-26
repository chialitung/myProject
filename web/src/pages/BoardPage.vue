<script setup lang="ts">
import { ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import type { RecordKind } from '../api/types';
import DrawerStack from '../components/layout/DrawerStack.vue';
import { useDrawerStack } from '../components/layout/useDrawerStack';
import KanbanView from '../features/kanban/KanbanView.vue';
import BoardCreateDrawer from '../features/kanban/BoardCreateDrawer.vue';

const route = useRoute();
const router = useRouter();
const { push } = useDrawerStack();

const kanbanRef = ref<{ reload: () => Promise<void> } | null>(null);
const createOpen = ref(false);
const createKind = ref<RecordKind>('task');
const createNonce = ref(0);

function openCreate(kind: RecordKind) {
  createKind.value = kind;
  createNonce.value += 1;
  createOpen.value = true;
}

watch(
  () => route.query.create,
  (val) => {
    if (!val) return;
    const raw = Array.isArray(val) ? String(val[0]) : String(val);
    const kind: RecordKind = raw === 'risk' || raw === 'agenda' ? raw : 'task';
    openCreate(kind);
    const next = { ...route.query };
    delete next.create;
    void router.replace({ query: next });
  },
  { immediate: true },
);

function onCreateSaved() {
  void kanbanRef.value?.reload();
}

function onEditorOpenRecord(kind: RecordKind, id: number) {
  void push(`${kind}:${id}`);
}
</script>

<template>
  <div class="board-standalone" data-testid="board-standalone">
    <main class="board-standalone-body">
      <KanbanView ref="kanbanRef" @create="openCreate" />
    </main>
    <DrawerStack />
    <BoardCreateDrawer
      v-model:open="createOpen"
      :kind="createKind"
      :nonce="createNonce"
      @saved="onCreateSaved"
      @open-record="onEditorOpenRecord"
    />
  </div>
</template>

<style scoped>
.board-standalone { min-height: 100dvh; background: var(--bg); }
.board-standalone-body { min-width: 0; }
</style>
