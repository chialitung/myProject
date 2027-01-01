<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import type { ModuleNode, StageNode } from '../../api/types';
import { useWorkspaceStore } from '../../stores/workspace';
import { moduleTotalCount, stageTotalCount } from '../../components/layout/sidebarUtils';
import { PAGE_NAMES } from '../../components/layout/commandPaletteLogic';

const props = withDefaults(
  defineProps<{
    collapsed: boolean;
    mobileOpen?: boolean;
  }>(),
  { mobileOpen: false },
);

const emit = defineEmits<{
  'toggle-collapse': [];
  navigate: [];
}>();

const route = useRoute();
const router = useRouter();
const workspace = useWorkspaceStore();

const showLabels = computed(() => !props.collapsed || props.mobileOpen);
const projectName = computed(() => workspace.project?.name || '项目进展看板');
const visibleModules = computed(() => (Array.isArray(workspace.modules) ? workspace.modules : []));

const builtInViews = [
  { path: '/', label: PAGE_NAMES['/'], icon: 'M3 11 12 3l9 8v10h-6v-7H9v7H3Z' },
  { path: '/board', label: PAGE_NAMES['/board'], icon: 'M3 4h18v16H3zM9 4v16m6-16v16' },
  { path: '/gantt', label: '甘特', icon: 'M3 3v18h18M7 6h7m-4 5h10M6 16h6' },
];

function stagesOf(mod: ModuleNode): StageNode[] {
  return Array.isArray(mod.stages) ? mod.stages : [];
}

function isModuleActive(id: number): boolean {
  if (route.path !== '/board' || route.query.stage_id) return false;
  const queryId = Array.isArray(route.query.module_id) ? route.query.module_id[0] : route.query.module_id;
  return queryId !== undefined && Number(queryId) === id;
}

function isStageActive(id: number): boolean {
  if (route.path !== '/board') return false;
  const queryId = Array.isArray(route.query.stage_id) ? route.query.stage_id[0] : route.query.stage_id;
  return queryId !== undefined && Number(queryId) === id;
}

function goModule(mod: ModuleNode) {
  const query: Record<string, string | string[]> = {};
  if (route.query.view !== undefined) query.view = route.query.view as string | string[];
  query.module_id = String(mod.id);
  emit('navigate');
  void router.push({ path: '/board', query });
}

function goStage(mod: ModuleNode, stage: StageNode) {
  const query: Record<string, string | string[]> = {};
  if (route.query.view !== undefined) query.view = route.query.view as string | string[];
  query.module_id = String(mod.id ?? stage.module_id ?? '');
  query.stage_id = String(stage.id);
  emit('navigate');
  void router.push({ path: '/board', query });
}

function isBottomLinkActive(href: string): boolean {
  const [path, search] = href.split('?');
  if (route.path !== path) return false;
  if (!search) {
    if (path === '/settings') return route.query.tab !== 'knowledge';
    return true;
  }
  return route.query.tab === 'knowledge';
}

const isSidebarCollapsedVisual = computed(() => props.collapsed && !props.mobileOpen);
</script>

<template>
  <aside class="sidebar-nav" :class="{ 'is-collapsed': isSidebarCollapsedVisual }" aria-label="模块与视图导航">
    <div class="sidebar-brand" :title="projectName">
      <span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 24 24" width="20" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><path d="M4 6h9M9 12h11M4 18h6"/></svg></span>
      <span v-if="showLabels" class="brand-name">{{ projectName }}</span>
    </div>

    <nav class="sidebar-scroll" aria-label="模块与阶段">
      <div v-if="showLabels" class="section-caption">模块</div>
      <ul class="module-tree">
        <li v-for="mod in visibleModules" :key="mod.id">
          <button
            type="button"
            class="nav-row module-row"
            :class="{ 'is-active': isModuleActive(mod.id) }"
            :aria-label="showLabels ? undefined : mod.name"
            :aria-current="isModuleActive(mod.id) ? 'true' : undefined"
            :title="!showLabels ? mod.name : undefined"
            @click="goModule(mod)"
          >
            <span class="module-glyph" aria-hidden="true">{{ (mod.name || '模').slice(0, 1) }}</span>
            <template v-if="showLabels">
              <span class="nav-label">{{ mod.name }}</span>
              <span class="nav-count tabular">{{ moduleTotalCount(mod) }}</span>
            </template>
          </button>
          <ul v-if="showLabels && stagesOf(mod).length" class="stage-tree">
            <li v-for="stage in stagesOf(mod)" :key="stage.id">
              <button
                type="button"
                class="nav-row stage-row"
                :class="{ 'is-active': isStageActive(stage.id) }"
                :aria-current="isStageActive(stage.id) ? 'true' : undefined"
                @click="goStage(mod, stage)"
              >
                <span class="stage-dot" :class="`stage-dot--${stage.stage_key || 'dev'}`" aria-hidden="true" />
                <span class="nav-label">{{ stage.name }}</span>
                <span class="nav-count tabular">{{ stageTotalCount(stage) }}</span>
              </button>
            </li>
          </ul>
        </li>
      </ul>
    </nav>

    <div class="sidebar-bottom">
      <div v-if="showLabels" class="section-caption">项目视图</div>
      <RouterLink
        v-for="link in builtInViews"
        :key="link.path"
        :to="link.path"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === link.path }"
        :aria-label="link.label"
        :title="!showLabels ? link.label : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path :d="link.icon"/></svg>
        <span v-if="showLabels" class="nav-label">{{ link.label }}</span>
      </RouterLink>

      <div class="bottom-divider" />
      <RouterLink
        to="/settings?tab=knowledge"
        class="nav-row link-row"
        :class="{ 'is-active': isBottomLinkActive('/settings?tab=knowledge') }"
        aria-label="知识"
        :title="!showLabels ? '知识' : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 4q5-2 9 1 4-3 9-1v15q-5-2-9 1-4-3-9-1ZM12 5v15"/></svg>
        <span v-if="showLabels" class="nav-label">知识</span>
      </RouterLink>
      <RouterLink
        to="/ai/material"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/ai/material' }"
        aria-label="资料导入"
        :title="!showLabels ? '资料导入' : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M10 3q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 3v5m-2.5-2.5h5"/></svg>
        <span v-if="showLabels" class="nav-label">资料导入</span>
      </RouterLink>
      <RouterLink
        to="/meetings"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/meetings' }"
        aria-label="会议记录"
        :title="!showLabels ? '会议记录' : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6"/></svg>
        <span v-if="showLabels" class="nav-label">会议记录</span>
      </RouterLink>
      <RouterLink
        to="/library"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/library' }"
        aria-label="资料库"
        :title="!showLabels ? '资料库' : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 6h7l2 2h9v11H3z"/></svg>
        <span v-if="showLabels" class="nav-label">资料库</span>
      </RouterLink>
      <RouterLink
        to="/requirements"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/requirements' }"
        :aria-label="PAGE_NAMES['/requirements']"
        :title="!showLabels ? PAGE_NAMES['/requirements'] : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 14 6 4h12l3 10v6H3ZM3 14h6l1 2h4l1-2h6"/></svg>
        <span v-if="showLabels" class="nav-label">{{ PAGE_NAMES['/requirements'] }}</span>
      </RouterLink>
      <RouterLink
        to="/reports"
        class="nav-row link-row"
        :class="{ 'is-active': isBottomLinkActive('/reports') }"
        :aria-label="PAGE_NAMES['/reports']"
        :title="!showLabels ? PAGE_NAMES['/reports'] : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M5 3h10l4 4v14H5ZM9 10h6m-6 4h6m-6 4h4"/></svg>
        <span v-if="showLabels" class="nav-label">{{ PAGE_NAMES['/reports'] }}</span>
      </RouterLink>
      <RouterLink
        to="/settings"
        class="nav-row link-row"
        :class="{ 'is-active': isBottomLinkActive('/settings') }"
        :aria-label="PAGE_NAMES['/settings']"
        :title="!showLabels ? PAGE_NAMES['/settings'] : undefined"
        @click="emit('navigate')"
      >
        <svg class="view-icon" aria-hidden="true" viewBox="0 0 24 24"><path d="M3 6h4m4 0h10M3 12h11m4 0h3M3 18h5m4 0h9M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M14 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M8 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0"/></svg>
        <span v-if="showLabels" class="nav-label">{{ PAGE_NAMES['/settings'] }}</span>
      </RouterLink>

      <button
        type="button"
        class="nav-row collapse-btn"
        :aria-label="isSidebarCollapsedVisual ? '展开导航' : '折叠导航'"
        :title="isSidebarCollapsedVisual ? '展开导航' : '折叠导航'"
        @click="emit('toggle-collapse')"
      >
        <span class="collapse-arrow" :class="{ 'is-flipped': isSidebarCollapsedVisual }" aria-hidden="true">‹</span>
        <span v-if="showLabels" class="nav-label">折叠导航</span>
      </button>
    </div>
  </aside>
</template>

<style scoped>
.sidebar-nav {
  display: flex;
  flex-direction: column;
  height: 100%;
  width: 100%;
  background-color: var(--sidebar-glass, var(--glass-bg));
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  border-right: 1px solid var(--glass-border);
  color: var(--text);
  overflow-y: auto;
}
.sidebar-brand {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  height: 48px;
  padding: 0 var(--space-5);
  border-bottom: 1px solid var(--line);
  flex-shrink: 0;
}
.is-collapsed .sidebar-brand { justify-content: center; padding: 0; }
.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border-radius: var(--radius-sm);
  background-color: var(--primary);
  color: var(--on-primary);
  font-weight: 700;
  font-size: var(--fs-md);
  flex-shrink: 0;
}
.brand-name { font-size: var(--fs-md); font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sidebar-scroll { min-height: 128px; flex: 1; overflow-y: auto; padding: 12px 10px; }
.section-caption { padding: var(--space-2) var(--space-3); font-size: var(--fs-xs); color: var(--muted); }
.module-tree, .stage-tree { list-style: none; margin: 0; padding: 0; }
.stage-tree { margin: var(--space-1) 0 var(--space-2); }
.nav-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 34px;
  padding: var(--space-1) var(--space-3);
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--secondary);
  text-decoration: none;
  font-size: var(--fs-sm);
  text-align: left;
  cursor: pointer;
}
.nav-row:hover { background-color: var(--neutral-soft); color: var(--ink); }
.nav-row.is-active { background-color: var(--accent-soft); color: var(--primary); font-weight: 600; }
.module-row { margin-top: var(--space-1); }
.stage-row { padding-left: 34px; min-height: 28px; font-size: var(--fs-xs); }
.module-glyph {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: var(--radius-xs);
  background-color: var(--neutral-soft);
  color: var(--ink);
  font-size: var(--fs-xs);
  flex-shrink: 0;
}
.module-row.is-active .module-glyph { background-color: var(--primary); color: var(--on-primary); }
.is-collapsed .nav-row { justify-content: center; padding: var(--space-1) 0; }
.nav-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nav-count { font-size: var(--fs-xs); color: var(--muted); flex-shrink: 0; }
.stage-dot { width: 7px; height: 7px; border-radius: 50%; background-color: var(--muted); flex-shrink: 0; }
.stage-dot--product { background-color: var(--stage-product); }
.stage-dot--ui { background-color: var(--stage-ui); }
.stage-dot--fs { background-color: var(--stage-fs); }
.stage-dot--dev { background-color: var(--stage-dev); }
.stage-dot--st { background-color: var(--stage-st); }
.stage-dot--uat { background-color: var(--stage-uat); }
.stage-dot--deploy { background-color: var(--stage-deploy); }
.sidebar-bottom { flex-shrink: 0; padding: 8px 10px; border-top: 1px solid var(--line); }
.view-icon { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; flex-shrink: 0; }
.bottom-divider { height: 1px; background-color: var(--line); margin: var(--space-3) var(--space-2); }
.collapse-btn { margin-top: var(--space-2); color: var(--muted); }
.collapse-arrow { font-size: 18px; line-height: 1; }
.collapse-arrow.is-flipped { transform: rotate(180deg); }
</style>
