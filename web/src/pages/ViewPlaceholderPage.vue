<script setup lang="ts">
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { useWorkspaceStore } from '../stores/workspace';
import { moduleTotalCount } from '../components/layout/sidebarUtils';
import { UiEmptyState, UiSkeleton } from '../components/ui';

const props = defineProps<{
  title: string;
  viewKey: string;
}>();

const workspace = useWorkspaceStore();
const router = useRouter();
const modules = computed(() => (Array.isArray(workspace.modules) ? workspace.modules : []));

function openModule(moduleId: number) {
  void router.push({ path: '/table', query: { module_id: String(moduleId) } });
}
</script>

<template>
  <div class="view-placeholder" :data-view="viewKey">
    <header class="view-placeholder-header">
      <h1 class="view-title">{{ title }}</h1>
      <span class="module-total tabular" data-testid="module-total">模块 {{ workspace.loaded ? modules.length : '—' }}</span>
    </header>
    <UiSkeleton v-if="!workspace.loaded" :lines="5" class="surface-card loading-skeleton" />
    <div v-else-if="!modules.length" class="surface-card empty-card">
      <UiEmptyState title="暂无模块" compact />
    </div>
    <ul v-else class="module-grid">
      <li v-for="mod in modules" :key="mod.id">
        <button type="button" class="module-tile surface-card" @click="openModule(mod.id)">
          <span class="module-name">{{ mod.name }}</span>
          <span class="module-count tabular">{{ moduleTotalCount(mod) }}</span>
          <span class="stage-count tabular">{{ Array.isArray(mod.stages) ? mod.stages.length : 0 }} 阶段</span>
        </button>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.view-placeholder { padding: var(--space-6); display: flex; flex-direction: column; gap: var(--space-5); max-width: 1440px; margin: 0 auto; }
.view-placeholder-header { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.module-total { font-size: var(--fs-sm); color: var(--secondary); padding: var(--space-1) var(--space-3); border-radius: var(--radius-pill); background-color: var(--surface); border: 1px solid var(--line); }
.loading-skeleton { padding: var(--space-6); }
.empty-card { padding: var(--space-6); }
.module-grid { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: var(--space-4); }
.module-tile { width: 100%; display: grid; grid-template-columns: 1fr auto; align-items: center; gap: var(--space-2) var(--space-4); padding: var(--space-5); text-align: left; cursor: pointer; color: var(--text); }
.module-tile:hover { border-color: var(--primary); }
.module-name { font-size: var(--fs-md); font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.module-count { font-size: var(--fs-xl); color: var(--primary); font-weight: 600; grid-row: span 2; }
.stage-count { font-size: var(--fs-xs); color: var(--muted); }
</style>
