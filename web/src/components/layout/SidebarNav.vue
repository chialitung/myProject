<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import type { ModuleNode, StageNode } from '../../api/types';
import { useWorkspaceStore } from '../../stores/workspace';
import { moduleTotalCount, stageTotalCount } from './sidebarUtils';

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
  { path: '/', label: '首页看板' },
  { path: '/board', label: '看板' },
  { path: '/table', label: '表格' },
  { path: '/gantt', label: '甘特' },
  { path: '/graph', label: '关系图' },
];

function stagesOf(mod: ModuleNode): StageNode[] {
  return Array.isArray(mod.stages) ? mod.stages : [];
}

function isModuleActive(id: number): boolean {
  if (route.path !== '/table' || route.query.stage_id) return false;
  const queryId = Array.isArray(route.query.module_id) ? route.query.module_id[0] : route.query.module_id;
  return queryId !== undefined && Number(queryId) === id;
}

function isStageActive(id: number): boolean {
  if (route.path !== '/table') return false;
  const queryId = Array.isArray(route.query.stage_id) ? route.query.stage_id[0] : route.query.stage_id;
  return queryId !== undefined && Number(queryId) === id;
}

function goModule(mod: ModuleNode) {
  const query: Record<string, string | string[]> = {};
  if (route.query.view !== undefined) query.view = route.query.view as string | string[];
  query.module_id = String(mod.id);
  emit('navigate');
  void router.push({ path: '/table', query });
}

function goStage(mod: ModuleNode, stage: StageNode) {
  const query: Record<string, string | string[]> = {};
  if (route.query.view !== undefined) query.view = route.query.view as string | string[];
  query.module_id = String(mod.id ?? stage.module_id ?? '');
  query.stage_id = String(stage.id);
  emit('navigate');
  void router.push({ path: '/table', query });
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
      <span class="brand-mark" aria-hidden="true">T</span>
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
      <div v-if="showLabels" class="section-caption">保存视图</div>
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
        <span class="view-dot" aria-hidden="true" />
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
        <span class="view-dot" aria-hidden="true" />
        <span v-if="showLabels" class="nav-label">知识</span>
      </RouterLink>
      <RouterLink
        to="/ai/material"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/ai/material' }"
        aria-label="AI 整理"
        :title="!showLabels ? 'AI 整理' : undefined"
        @click="emit('navigate')"
      >
        <span class="view-dot" aria-hidden="true" />
        <span v-if="showLabels" class="nav-label">AI 整理</span>
      </RouterLink>
      <RouterLink
        to="/requirements"
        class="nav-row link-row"
        :class="{ 'is-active': route.path === '/requirements' }"
        aria-label="需求池"
        :title="!showLabels ? '需求池' : undefined"
        @click="emit('navigate')"
      >
        <span class="view-dot" aria-hidden="true" />
        <span v-if="showLabels" class="nav-label">需求池</span>
      </RouterLink>
      <RouterLink
        to="/reports"
        class="nav-row link-row"
        :class="{ 'is-active': isBottomLinkActive('/reports') }"
        aria-label="周报"
        :title="!showLabels ? '周报' : undefined"
        @click="emit('navigate')"
      >
        <span class="view-dot" aria-hidden="true" />
        <span v-if="showLabels" class="nav-label">周报</span>
      </RouterLink>
      <RouterLink
        to="/settings"
        class="nav-row link-row"
        :class="{ 'is-active': isBottomLinkActive('/settings') }"
        aria-label="配置"
        :title="!showLabels ? '配置' : undefined"
        @click="emit('navigate')"
      >
        <span class="view-dot" aria-hidden="true" />
        <span v-if="showLabels" class="nav-label">配置</span>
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
  background-color: var(--surface);
  border-right: 1px solid var(--line);
  color: var(--text);
  overflow: hidden;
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
.sidebar-scroll { flex: 1; overflow-y: auto; padding: var(--space-4) var(--space-2); }
.section-caption { padding: var(--space-2) var(--space-3); font-size: var(--fs-xs); color: var(--muted); }
.module-tree, .stage-tree { list-style: none; margin: 0; padding: 0; }
.stage-tree { margin: var(--space-1) 0 var(--space-2); }
.nav-row {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  width: 100%;
  min-height: 32px;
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
.stage-row { padding-left: var(--space-8); min-height: 28px; font-size: var(--fs-xs); }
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
.sidebar-bottom { flex-shrink: 0; padding: var(--space-2) var(--space-2) var(--space-3); border-top: 1px solid var(--line); }
.view-dot { width: 7px; height: 7px; margin: 0 7px; border: 1.5px solid currentColor; border-radius: 50%; flex-shrink: 0; }
.bottom-divider { height: 1px; background-color: var(--line); margin: var(--space-3) var(--space-2); }
.collapse-btn { margin-top: var(--space-2); color: var(--muted); }
.collapse-arrow { font-size: 18px; line-height: 1; }
.collapse-arrow.is-flipped { transform: rotate(180deg); }
</style>
