<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watchEffect, watch } from 'vue';
import { RouterView, useRoute } from 'vue-router';
import { apiClient } from './api/client';
import AppShell from './features/shell/AppShell.vue';
import CommandPalette from './features/shell/CommandPalette.vue';
import { UiAiLoadingOverlay, UiButton, UiToast } from './components/ui';
import { aiBusyCurrentInfo, aiBusyElapsedSeconds, aiBusyVisible, clearAllAiBusyTasks } from './composables/aiBusyOverlay';
import { hasOpenDrawerOrModal } from './components/ui/shared';
import { useEnvironment } from './composables/useEnvironment';
import { useHotkeys } from './composables/useHotkeys';
import { applyReducedMotionDom, MANUAL_MOTION_KEY, manualReducedMotion, readManualReducedMotion, useReducedMotion } from './composables/useMotion';
import { regions, useMaterials } from './stores/materials';
import { useNetworkStore } from './stores/network';
import { resolveTheme, useSessionStore } from './stores/session';
import { useWorkspaceStore } from './stores/workspace';

const session = useSessionStore();
const workspace = useWorkspaceStore();
const materials = useMaterials();
const network = useNetworkStore();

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
const darkMedia = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  ? window.matchMedia('(prefers-color-scheme: dark)')
  : null;
const systemDark = ref(darkMedia?.matches ?? false);
function onDarkChange(event: MediaQueryListEvent) {
  systemDark.value = event.matches;
}
function onStorage(event: StorageEvent) {
  materials.sync(event);
  if (event.key === MANUAL_MOTION_KEY || event.key === null) {
    manualReducedMotion.value = readManualReducedMotion();
  }
}
onMounted(() => {
  window.addEventListener('storage', onStorage);
  window.addEventListener('offline', network.handleOffline);
  window.addEventListener('online', network.handleOnline);
  window.addEventListener('tm2:network-error', network.handleNetworkError);
  window.addEventListener('tm2:network-reachable', network.handleNetworkReachable);
  darkMedia?.addEventListener?.('change', onDarkChange);
});
onUnmounted(() => {
  window.removeEventListener('storage', onStorage);
  window.removeEventListener('offline', network.handleOffline);
  window.removeEventListener('online', network.handleOnline);
  window.removeEventListener('tm2:network-error', network.handleNetworkError);
  window.removeEventListener('tm2:network-reachable', network.handleNetworkReachable);
  darkMedia?.removeEventListener?.('change', onDarkChange);
});
const { isTest, loadEnvironment } = useEnvironment();
const route = useRoute();
watch(() => route.path, () => clearAllAiBusyTasks());
const isBare = computed(() => Boolean(route.meta.bare));

const paletteOpen = ref(false);
const bootstrapError = ref('');
const retrying = ref(false);

function applyStoredDensity() {
  if (typeof document === 'undefined') return;
  let density = 'comfortable';
  try { density = localStorage.getItem('tm2.density') || 'comfortable'; } catch { /* ignore */ }
  document.documentElement.dataset.density = density;
  document.documentElement.style.setProperty('--ui-density-scale', density === 'compact' ? '0.92' : '1');
}
applyStoredDensity();

watch(
  () => route.path,
  (path) => {
    if (typeof document !== 'undefined') document.body.classList.toggle('v1-home-page', path === '/');
  },
  { immediate: true },
);

watch(
  [() => session.theme, systemDark],
  ([theme]) => {
    if (typeof document !== 'undefined') document.documentElement.dataset.theme = resolveTheme(theme);
  },
  { immediate: true },
);

const systemReducedMotion = useReducedMotion();
watch(
  [manualReducedMotion, systemReducedMotion],
  ([manual, system]) => {
    const effective = Boolean(manual || system);
    session.setReducedMotion(effective);
    applyReducedMotionDom(effective);
  },
  { immediate: true },
);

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

function openPalette() {
  if (typeof document !== 'undefined' && hasOpenDrawerOrModal(document)) return;
  paletteOpen.value = true;
}

useHotkeys({
  onOpenPalette: () => {
    if (paletteOpen.value) {
      paletteOpen.value = false;
      return;
    }
    openPalette();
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
  <div class="app-root" :class="{ 'is-bare': isBare, 'has-test-banner': isTest, 'has-offline-banner': network.offlineBannerVisible }">
    <div v-if="isTest" class="global-test-banner" data-testid="global-test-banner" role="status">
      测试环境 · 当前连接测试数据库（与生产库隔离）
    </div>
    <div v-if="network.offlineBannerVisible" class="offline-banner" data-testid="offline-banner" role="status" aria-live="polite">
      <span class="offline-banner-text">
        <template v-if="network.backOnlinePending && network.browserOnline">网络连接已恢复。点击「重新连接」刷新数据并关闭离线提示。</template>
        <template v-else>当前处于离线状态：页面保留已加载的数据，本地草稿仍可编辑；未提交的修改不会保存到服务器。{{ network.notice ? ' ' + network.notice : '' }}</template>
      </span>
      <button type="button" class="offline-reconnect-btn" data-testid="offline-reconnect" @click="network.reconnect">
        {{ network.backOnlinePending && network.browserOnline ? '重新连接' : '重试连接' }}
      </button>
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
    <AppShell v-else @open-palette="openPalette">
      <div v-if="bootstrapError" class="bootstrap-banner" role="alert" data-testid="bootstrap-error">
        <span class="bootstrap-error-text">{{ bootstrapError }}</span>
        <UiButton size="sm" variant="secondary" :loading="retrying" @click="loadInitialData">重试</UiButton>
        <button type="button" class="ui-close-btn" aria-label="关闭错误条" @click="bootstrapError = ''">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12" /></svg>
        </button>
      </div>
      <RouterView />
    </AppShell>
  </div>
  <CommandPalette v-model:open="paletteOpen" />
  <UiAiLoadingOverlay
    v-if="aiBusyVisible"
    :title="aiBusyCurrentInfo.title"
    :description="aiBusyCurrentInfo.description"
    :detail="aiBusyCurrentInfo.detail"
    :elapsed-seconds="aiBusyElapsedSeconds"
  />
  <UiToast />
</template>

<style scoped>
.app-root { display: contents; }
.app-root.has-test-banner:not(.is-bare),
.app-root.has-offline-banner:not(.is-bare) {
  display: flex;
  flex-direction: column;
  height: 100dvh;
}
.app-root.has-test-banner:not(.is-bare) :deep(.app-shell),
.app-root.has-offline-banner:not(.is-bare) :deep(.app-shell) {
  flex: 1;
  min-height: 0;
  height: auto;
}
.offline-banner {
  position: relative;
  z-index: 1400;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  flex-shrink: 0;
  padding: 8px 16px;
  border-bottom: 1px solid var(--warn, #b45309);
  background-color: var(--surface, #ffffff);
  color: var(--text, #1f2937);
  font-size: var(--fs-sm, 13px);
  line-height: 1.5;
}
.offline-banner-text { flex: 1 1 360px; }
.offline-reconnect-btn {
  flex-shrink: 0;
  min-height: 28px;
  padding: 4px 12px;
  border: 1px solid var(--primary, #2563eb);
  border-radius: var(--radius-sm, 6px);
  background: var(--surface, #ffffff);
  color: var(--primary, #2563eb);
  font: inherit;
  font-weight: 600;
  cursor: pointer;
}
.offline-reconnect-btn:focus-visible {
  outline: 2px solid var(--primary, #2563eb);
  outline-offset: 2px;
}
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
  position: relative; z-index: 1050; flex-shrink: 0; padding: 6px 12px; text-align: center;
  background-color: var(--warn-soft, #FDF3E3); color: var(--warn, #8A4B06);
  border-bottom: 1px solid var(--warn, #D97706); font-size: var(--fs-xs); font-weight: 600;
}
</style>
