<script setup lang="ts">
import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import type { ThemeName } from '../../api/types';
import SavedViewsBar from '../../features/views/SavedViewsBar.vue';
import { useDraftStore } from '../../stores/draft';
import { useSessionStore } from '../../stores/session';
import { useWorkspaceStore } from '../../stores/workspace';
import { UiBadge } from '../ui';
import { copilotOpen, toggleCopilot } from '../../features/ai/copilotBus';

const emit = defineEmits<{
  'open-palette': [];
  'toggle-mobile-nav': [];
}>();

const route = useRoute();
const router = useRouter();
const session = useSessionStore();
const workspace = useWorkspaceStore();
const draftStore = useDraftStore();
const globalSearch = ref('');

function submitGlobalSearch() {
  const q = globalSearch.value.trim();
  void router.push({ path: '/table', query: q ? { q } : {} });
}

const views = [
  { path: '/', label: '总览' },
  { path: '/board', label: '看板' },
  { path: '/table', label: '表格' },
  { path: '/gantt', label: '甘特' },
  { path: '/graph', label: '关系图' },
  { path: '/dashboard', label: '仪表盘' },
];

const activeIndex = computed(() => views.findIndex((item) => item.path === route.path));

const aiEnabled = computed(() => Boolean(session.capabilities.ai ?? session.capabilities.ai_enabled));

const dirtyCount = computed(() =>
  Object.values(draftStore.drafts).filter((entry) => Array.isArray(entry.dirtyFields) && entry.dirtyFields.length > 0).length,
);

const THEME_CYCLE: Array<{ key: ThemeName; label: string }> = [
  { key: 'jade', label: '青绿' },
  { key: 'cranberry', label: '莓红' },
  { key: 'jade-dark', label: '暗色' },
];

const themeLabel = computed(() => {
  const found = THEME_CYCLE.find((entry) => entry.key === session.theme);
  if (found) return found.label;
  return session.theme.includes('dark') ? '暗色' : session.theme === 'cranberry' ? '莓红' : '青绿';
});

function cycleTheme() {
  const index = THEME_CYCLE.findIndex((entry) => entry.key === session.theme);
  const next = THEME_CYCLE[(index + 1) % THEME_CYCLE.length] ?? THEME_CYCLE[0];
  session.setTheme(next.key);
}

function goView(path: string) {
  if (route.path === path) return;
  void router.push({ path, query: route.query });
}
</script>

<template>
  <header class="top-context-bar glass-surface">
    <div class="top-left">
      <button type="button" class="mobile-menu-btn" aria-label="打开导航菜单" @click="emit('toggle-mobile-nav')">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
      </button>
      <nav class="view-segments" aria-label="视图切换">
        <div class="segment-track" role="tablist" aria-label="视图">
          <span
            v-if="activeIndex >= 0"
            class="segment-indicator"
            aria-hidden="true"
            :style="{ width: `calc((100% - 4px) / ${views.length})`, transform: `translateX(${activeIndex * 100}%)` }"
          />
          <button
            v-for="item in views"
            :key="item.path"
            type="button"
            role="tab"
            class="segment-btn"
            :class="{ 'is-active': item.path === route.path }"
            :aria-selected="item.path === route.path"
            @click="goView(item.path)"
          >{{ item.label }}</button>
        </div>
      </nav>
    </div>

    <div class="top-right">
      <input
        v-model="globalSearch"
        type="search"
        class="global-search-input"
        data-testid="global-search"
        aria-label="全局搜索"
        placeholder="全局搜索"
        @keyup.enter="submitGlobalSearch"
      />
      <SavedViewsBar />
      <button type="button" class="palette-trigger" data-palette-trigger aria-label="打开搜索与命令 Ctrl K" @click="emit('open-palette')">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
        <kbd>Ctrl K</kbd>
      </button>

      <button
        type="button"
        class="ai-dock-trigger"
        data-testid="copilot-toggle"
        :aria-pressed="copilotOpen"
        :aria-label="aiEnabled ? 'AI 可用：打开或关闭 AI 助手' : 'AI 未启用：打开或关闭 AI 助手'"
        title="AI 助手"
        @click="toggleCopilot"
      >
        <UiBadge class="ai-badge" :variant="aiEnabled ? 'ok' : 'neutral'">{{ aiEnabled ? 'AI 可用' : 'AI 未启用' }}</UiBadge>
      </button>

      <div class="sync-status tabular" data-testid="sync-status" aria-live="polite">
        <template v-if="workspace.loaded || workspace.lastKnownRevision > 0">
          <span>rev {{ workspace.lastKnownRevision }}</span>
          <span v-if="dirtyCount > 0" class="sync-dirty"> · {{ dirtyCount }} 未保存</span>
          <span v-else class="sync-clean"> · 已同步</span>
        </template>
        <span v-else>同步中</span>
      </div>

      <button type="button" class="theme-button" data-testid="theme-toggle" :title="`当前主题：${themeLabel}`" @click="cycleTheme">
        <span class="theme-swatch" aria-hidden="true" />
        <span class="sr-only">切换主题</span><span class="theme-label">{{ themeLabel }}</span>
      </button>
    </div>
  </header>
</template>

<style scoped>
.top-context-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  height: 48px;
  padding: 0 var(--space-5);
  border-radius: 0;
  border-top: 0;
  border-right: 0;
  border-left: 0;
  background-color: var(--glass-bg);
  box-shadow: none;
  min-width: 0;
}
.top-left, .top-right { display: flex; align-items: center; gap: var(--space-3); min-width: 0; }
.global-search-input {
  width: 148px; height: 28px; padding: 0 var(--space-3); font-size: var(--fs-xs);
  border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text);
}
@media (max-width: 1180px) { .global-search-input { width: 112px; } }
@media (max-width: 1024px) { .global-search-input { display: none; } }
.top-right { flex-shrink: 0; }
.view-segments { min-width: 0; overflow-x: auto; scrollbar-width: none; }
.view-segments::-webkit-scrollbar { display: none; }
.segment-track {
  position: relative;
  display: flex;
  align-items: center;
  padding: var(--space-1);
  border-radius: var(--radius-md);
  background-color: var(--neutral-soft);
  border: 1px solid var(--line);
}
.segment-indicator {
  position: absolute;
  top: var(--space-1);
  bottom: var(--space-1);
  left: var(--space-1);
  border-radius: var(--radius-sm);
  background-color: var(--surface);
  box-shadow: var(--shadow-card);
  transition: transform var(--motion-slide) var(--ease-standard);
  pointer-events: none;
}
.segment-btn {
  position: relative;
  z-index: 1;
  flex: 1 0 auto;
  height: 28px;
  padding: 0 var(--space-4);
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--secondary);
  font-size: var(--fs-sm);
  white-space: nowrap;
}
.segment-btn:hover { color: var(--ink); }
.segment-btn.is-active { color: var(--primary); font-weight: 600; }
.ai-dock-trigger { display: inline-flex; align-items: center; padding: 0; border: 0; background: transparent; cursor: pointer; border-radius: var(--radius-sm); }
.ai-dock-trigger:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.palette-trigger, .theme-button {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  height: 30px;
  padding: 0 var(--space-3);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background-color: var(--surface);
  color: var(--secondary);
  font-size: var(--fs-xs);
  white-space: nowrap;
}
.palette-trigger:hover, .theme-button:hover { border-color: var(--line-strong); color: var(--ink); }
.palette-trigger kbd { font-family: var(--font-sans); font-size: var(--fs-xs); color: var(--muted); }
.sync-status { font-size: var(--fs-xs); color: var(--secondary); white-space: nowrap; }
.sync-dirty { color: var(--warn); }
.theme-swatch { width: 10px; height: 10px; border-radius: 50%; background-color: var(--primary); border: 1px solid var(--line-strong); }
.mobile-menu-btn {
  display: none;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--ink);
}
@media (max-width: 1279px) {
  .top-context-bar { padding: 0 var(--space-4); }
  .segment-btn { padding: 0 var(--space-3); }
  .sync-status .sync-clean { display: none; }
}
@media (max-width: 1024px) {
  .theme-label, .ai-badge { display: none; }
}
@media (max-width: 767px) {
  .mobile-menu-btn { display: inline-flex; flex-shrink: 0; }
  .top-right { gap: var(--space-2); }
  .palette-trigger kbd, .sync-status { display: none; }
}
</style>
