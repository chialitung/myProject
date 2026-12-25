<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { useSessionStore } from '../stores/session';
import type { ThemeName } from '../api/types';
import { apiClient } from '../api/client';
import { useWorkspaceStore } from '../stores/workspace';
import { UiBadge, UiButton, UiInput, UiSelect, UiSwitch, UiTabs, UiToast, useToast } from '../components/ui';

const session = useSessionStore();
const workspace = useWorkspaceStore();
const toast = useToast();

const themes: Array<{ key: ThemeName; label: string }> = [
  { key: 'jade', label: '青绿' },
  { key: 'cranberry', label: '莓红' },
  { key: 'jade-dark', label: '青绿暗色' },
  { key: 'cranberry-dark', label: '莓红暗色' },
];

const keyword = ref('');
const density = ref<string | number | null>('compact');
const notify = ref(true);
const tab = ref('board');
const sessionReady = ref(false);
const tabs = [
  { key: 'board', label: '工作看板' },
  { key: 'table', label: '表格' },
  { key: 'gantt', label: '甘特' },
];

onMounted(async () => {
  document.documentElement.dataset.theme = session.theme;
  try {
    const sessionInfo = await apiClient.ensureSession();
    session.applySession(sessionInfo);
    sessionReady.value = true;
  } catch {
    sessionReady.value = false;
  }
  if (!workspace.loaded) {
    try {
      const boot = await apiClient.bootstrap();
      workspace.applyBootstrap(boot.data, boot.revision ?? undefined);
    } catch {
      // static shell remains usable when backend is offline
    }
  }
});
</script>

<template>
  <main class="shell-preview">
    <header class="surface-card top-bar">
      <h1 class="page-title">项目进展看板 2.0</h1>
      <div class="top-controls">
        <UiSelect
          :model-value="session.theme"
          :options="themes.map((t) => ({ value: t.key, label: t.label }))"
          aria-label="主题"
          style="width: 150px"
          @update:model-value="session.setTheme($event as ThemeName)"
        />
        <UiBadge :variant="sessionReady ? 'ok' : 'neutral'">{{ sessionReady ? '已连接' : '离线预览' }}</UiBadge>
      </div>
    </header>

    <section class="surface-card smoke-card">
      <UiTabs v-model="tab" :tabs="tabs" />
      <div class="smoke-row">
        <UiInput v-model="keyword" label="检索" placeholder="标题 / 负责人" style="width: 260px" />
        <UiSelect v-model="density" label="密度" :options="[{ value: 'compact', label: '紧凑' }, { value: 'comfortable', label: '舒适' }]" style="width: 150px" />
        <UiSwitch v-model="notify" label="通知" />
      </div>
      <div class="smoke-row">
        <UiButton @click="toast.success('操作已完成')">新建工作项</UiButton>
        <UiButton variant="secondary" @click="session.setTheme(session.theme === 'jade' ? 'cranberry' : 'jade')">切换主题</UiButton>
      </div>
    </section>
    <UiToast />
  </main>
</template>

<style scoped>
.shell-preview { max-width: 1200px; margin: 0 auto; padding: var(--space-8); display: flex; flex-direction: column; gap: var(--space-6); }
.top-bar { display: flex; align-items: center; justify-content: space-between; padding: var(--space-5) var(--space-6); gap: var(--space-6); }
.page-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); }
.top-controls { display: flex; align-items: center; gap: var(--space-4); }
.smoke-card { padding: var(--space-6); display: flex; flex-direction: column; gap: var(--space-5); }
.smoke-row { display: flex; align-items: flex-end; gap: var(--space-5); flex-wrap: wrap; }
</style>
