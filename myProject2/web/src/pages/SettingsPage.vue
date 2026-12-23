<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import KnowledgePanel from '../features/knowledge/KnowledgePanel.vue';
import AiSettingsTab from '../features/settings/AiSettingsTab.vue';
import AppearanceTab from '../features/settings/AppearanceTab.vue';
import DataSettingsTab from '../features/settings/DataSettingsTab.vue';
import DiagnosticsTab from '../features/settings/DiagnosticsTab.vue';
import RemindersTab from '../features/settings/RemindersTab.vue';
import SmtpSettingsTab from '../features/settings/SmtpSettingsTab.vue';
import StakeholdersTab from '../features/settings/StakeholdersTab.vue';
import { useWorkspaceStore } from '../stores/workspace';
import '../features/settings/settings-v1.css';

const route = useRoute();
const router = useRouter();
const workspace = useWorkspaceStore();

const tabs = [
  { key: 'appearance', label: '外观与偏好', icon: 'M3 4h18v16H3zM3 9h18M10 9v11' },
  { key: 'ai', label: 'AI 模型', icon: 'M12 3l2 5.8L20 11l-6 2.2L12 19l-2-5.8L4 11l6-2.2L12 3z' },
  { key: 'smtp', label: 'SMTP 服务', icon: 'M3 5h18v14H3zM3 7l9 6 9-6' },
  { key: 'reminders', label: '提醒计划', icon: 'M4 5h16v16H4zM8 3v4m8-4v4M4 10h16' },
  { key: 'stakeholders', label: '干系人', icon: 'M12 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM5 20a7 7 0 0 1 14 0' },
  { key: 'data', label: '数据管理', icon: 'M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0M4 6v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0' },
  { key: 'knowledge', label: '知识库', icon: 'M4 4h6a2 2 0 0 1 2 2v14a2 2 0 0 0-2-2H4zM20 4h-6a2 2 0 0 0-2 2v14a2 2 0 0 1 2-2h6z' },
  { key: 'diagnostics', label: '运行诊断', icon: 'M3 12h4l3-8 4 16 3-8h4' },
] as const;

type TabKey = (typeof tabs)[number]['key'];

const navGroups: Array<{ label: string; keys: readonly TabKey[] }> = [
  { label: 'AI 与知识', keys: ['ai', 'knowledge'] },
  { label: '看板与数据', keys: ['stakeholders', 'appearance', 'data'] },
  { label: '邮件与提醒', keys: ['smtp', 'reminders'] },
  { label: '系统', keys: ['diagnostics'] },
];

const groups = computed(() =>
  navGroups.map((g) => ({
    label: g.label,
    items: g.keys.map((k) => tabs.find((t) => t.key === k)!),
  })),
);

const validKeys = tabs.map((t) => t.key) as readonly string[];
const projectName = computed(() => workspace.project?.name || '项目进展看板');

const activeTab = computed(() => {
  const raw = Array.isArray(route.query.tab) ? route.query.tab[0] : route.query.tab;
  const aliased = raw === 'deepseek' ? 'ai' : raw;
  const key = aliased === 'general' || !aliased ? 'appearance' : String(aliased);
  return validKeys.includes(key) ? key : 'appearance';
});

const linksRef = ref<HTMLElement | null>(null);

watch(
  activeTab,
  async () => {
    await nextTick();
    if (typeof window === 'undefined' || window.innerWidth > 860 || !linksRef.value) return;
    const activeEl = linksRef.value.querySelector<HTMLElement>('.settings-nav-link.is-active');
    if (activeEl) {
      const left = activeEl.offsetLeft - linksRef.value.clientWidth / 2 + activeEl.clientWidth / 2;
      linksRef.value.scrollTo({ left: Math.max(0, left), behavior: 'auto' });
    }
  },
  { immediate: true },
);

function selectTab(key: string) {
  if (key === activeTab.value) return;
  void router.push({ path: '/settings', query: { ...route.query, tab: key } });
}
</script>

<template>
  <div class="settings-v1" data-view="settings">
    <header class="settings-header">
      <div class="settings-width settings-header-inner">
        <div class="settings-brand">
          <span class="settings-brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M4 7h8m4 0h4M4 17h4m4 0h8" /><circle cx="14" cy="7" r="2.2" /><circle cx="10" cy="17" r="2.2" /></svg>
          </span>
          <h1>配置中心</h1>
        </div>
        <bdi id="settings-project">{{ projectName }}</bdi>
        <router-link to="/" id="back-to-board">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12H4m7-7-7 7 7 7" /></svg>
          返回看板
        </router-link>
      </div>
    </header>

    <div class="settings-width settings-layout">
      <nav id="settings-nav" class="settings-nav" role="tablist" aria-label="配置分组" aria-orientation="vertical">
        <div ref="linksRef" class="settings-links" role="presentation">
          <div v-for="g in groups" :key="g.label" class="settings-group" role="presentation">
            <h2 aria-hidden="true">{{ g.label }}</h2>
            <button
              v-for="t in g.items"
              :key="t.key"
              type="button"
              role="tab"
              class="settings-nav-link"
              :class="{ 'is-active': activeTab === t.key, active: activeTab === t.key }"
              :aria-selected="activeTab === t.key"
              :data-testid="'settings-tab-' + t.key"
              @click="selectTab(t.key)"
            >
              <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="t.icon" /></svg>
              <span>{{ t.label }}</span>
            </button>
          </div>
        </div>
      </nav>

      <main class="settings-content settings-v1-content" role="tabpanel" :data-active-tab="activeTab">
        <AppearanceTab v-if="activeTab === 'appearance'" />
        <AiSettingsTab v-else-if="activeTab === 'ai'" />
        <SmtpSettingsTab v-else-if="activeTab === 'smtp'" />
        <RemindersTab v-else-if="activeTab === 'reminders'" />
        <StakeholdersTab v-else-if="activeTab === 'stakeholders'" />
        <DataSettingsTab v-else-if="activeTab === 'data'" />
        <div v-else-if="activeTab === 'knowledge'" data-testid="settings-knowledge">
          <KnowledgePanel />
        </div>
        <DiagnosticsTab v-else-if="activeTab === 'diagnostics'" />
      </main>
    </div>
  </div>
</template>
