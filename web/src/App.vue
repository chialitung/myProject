<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watchEffect, watch } from 'vue';
import { RouterView, useRoute } from 'vue-router';
import { apiClient } from './api/client';
import AppShell from './components/layout/AppShell.vue';
import CommandPalette from './components/layout/CommandPalette.vue';
import { UiButton, UiToast } from './components/ui';
import { useEnvironment } from './composables/useEnvironment';
import { useHotkeys } from './composables/useHotkeys';
import { useReducedMotion } from './composables/useMotion';
import { regions, useMaterials } from './stores/materials';
import { useSessionStore } from './stores/session';
import { useWorkspaceStore } from './stores/workspace';

const session = useSessionStore();
const workspace = useWorkspaceStore();
const materials = useMaterials();

// Set these on the root so teleported dialogs and menus inherit them too.
watchEffect(() => {
  const style = document.documentElement.style;
  for (const { key } of regions) {
    const { opacity, blur } = materials.values[key];
    style.setProperty(`--mat-${key}-opacity`, opacity + '%');
    style.setProperty(`--mat-${key}-blur`, blur + 'px');
    if (key === 'fields') style.setProperty('--field-filter', blur ? 'blur(var(--mat-fields-blur))' : 'none');
  }
});
onMounted(() => window.addEventListener('storage', materials.sync));
onUnmounted(() => window.removeEventListener('storage', materials.sync));
const { isTest, loadEnvironment } = useEnvironment();
const route = useRoute();
const isBare = computed(() => Boolean(route.meta.bare));

const paletteOpen = ref(false);
const bootstrapError = ref('');
const retrying = ref(false);

watch(
  () => route.path,
  (path) => {
    if (typeof document !== 'undefined') document.body.classList.toggle('v1-home-page', path === '/');
  },
  { immediate: true },
);

watch(
  () => session.theme,
  (theme) => {
    if (typeof document !== 'undefined') document.documentElement.dataset.theme = theme;
  },
  { immediate: true },
);

const reducedMotion = useReducedMotion();
watch(reducedMotion, (value) => session.setReducedMotion(value), { immediate: true });

async function loadInitialData() {
  retrying.value = true;
  bootstrapError.value = '';
  const errors: string[] = [];

  try {
    const sessionWithEnsure = session as unknown as { ensureSession?: () => Promise<unknown> };
    if (typeof sessionWithEnsure.ensureSession === 'function') {
      await sessionWithEnsure.ensureSession();
    } else {
      const data = await apiClient.ensureSession();
      session.applySession(data);
    }
  } catch (err) {
    errors.push(err instanceof Error && err.message ? err.message : '会话初始化失败');
  }

  try {
    const workspaceWithBootstrap = workspace as unknown as { bootstrap?: () => Promise<unknown> };
    if (typeof workspaceWithBootstrap.bootstrap === 'function') {
      await workspaceWithBootstrap.bootstrap();
    } else {
      const result = await apiClient.bootstrap();
      workspace.applyBootstrap(result.data, result.revision ?? undefined);
    }
  } catch (err) {
    errors.push(err instanceof Error && err.message ? err.message : '初始化数据加载失败');
  }

  bootstrapError.value = errors.join('；');
  retrying.value = false;
}

useHotkeys({
  onOpenPalette: () => {
    paletteOpen.value = !paletteOpen.value;
  },
  onSave: () => {
    window.dispatchEvent(new CustomEvent('tm2:save'));
  },
});

onMounted(() => {
  void loadInitialData();
  void loadEnvironment().catch(() => undefined);
});
</script>

<template>
  <div v-if="isTest" class="global-test-banner" data-testid="global-test-banner" role="status">
    测试环境 · 当前连接测试数据库（与生产库隔离）
  </div>
  <template v-if="isBare">
    <div v-if="bootstrapError" class="bootstrap-banner" role="alert" data-testid="bootstrap-error">
      <span class="bootstrap-error-text">{{ bootstrapError }}</span>
      <UiButton size="sm" variant="secondary" :loading="retrying" @click="loadInitialData">重试</UiButton>
      <button type="button" class="ui-close-btn" aria-label="关闭错误条" @click="bootstrapError = ''">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
      </button>
    </div>
    <RouterView />
  </template>
  <AppShell v-else @open-palette="paletteOpen = true">
    <div v-if="bootstrapError" class="bootstrap-banner" role="alert" data-testid="bootstrap-error">
      <span class="bootstrap-error-text">{{ bootstrapError }}</span>
      <UiButton size="sm" variant="secondary" :loading="retrying" @click="loadInitialData">重试</UiButton>
      <button type="button" class="ui-close-btn" aria-label="关闭错误条" @click="bootstrapError = ''">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
      </button>
    </div>
    <RouterView />
  </AppShell>
  <CommandPalette v-model:open="paletteOpen" />
  <UiToast />
</template>

<style scoped>
.bootstrap-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  margin: var(--space-4) var(--space-6) 0;
  padding: var(--space-2) var(--space-5);
  border: 1px solid var(--danger);
  border-radius: var(--radius-sm);
  background-color: var(--danger-soft);
  color: var(--danger);
}
.bootstrap-error-text { flex: 1; font-size: var(--fs-sm); }
.global-test-banner {
  position: relative; z-index: 1500; padding: 6px 12px; text-align: center;
  background-color: var(--warn-soft, #FDF3E3); color: var(--warn, #8A4B06);
  border-bottom: 1px solid var(--warn, #D97706); font-size: var(--fs-xs); font-weight: 600;
}
</style>
