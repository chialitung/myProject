<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import KnowledgePanel from '../features/knowledge/KnowledgePanel.vue';
import { postEnvironment } from '../api/environment';
import { UiButton, UiDialog } from '../components/ui';
import AiSettingsTab from '../features/settings/AiSettingsTab.vue';
import AppearanceTab from '../features/settings/AppearanceTab.vue';
import DataSettingsTab from '../features/settings/DataSettingsTab.vue';
import DiagnosticsTab from '../features/settings/DiagnosticsTab.vue';
import SystemSettingsTab from '../features/settings/SystemSettingsTab.vue';
import RemindersTab from '../features/settings/RemindersTab.vue';
import SmtpSettingsTab from '../features/settings/SmtpSettingsTab.vue';
import StakeholdersTab from '../features/settings/StakeholdersTab.vue';
import MailTemplatesTab from '../features/settings/MailTemplatesTab.vue';
import WeeklyMailTab from '../features/settings/WeeklyMailTab.vue';
import ReportContextTab from '../features/settings/ReportContextTab.vue';
import DatabaseAdminTab from '../features/settings/DatabaseAdminTab.vue';
import { useWorkspaceStore } from '../stores/workspace';
import { useEnvironment } from '../composables/useEnvironment';
import '../features/settings/settings-v1.css';

const route = useRoute();
const router = useRouter();
const workspace = useWorkspaceStore();
const { envInfo, loadEnvironment, storeScope } = useEnvironment();

const envSwitchOpen = ref(false);
const envSwitchTarget = ref<'production' | 'test'>('test');
const envSwitchBusy = ref(false);
const envSwitchError = ref('');

function requestEnvSwitch(target: 'production' | 'test') {
  if (!envInfo.value?.switchable || envSwitchBusy.value) return;
  if (envInfo.value.environment === target) return;
  envSwitchTarget.value = target;
  envSwitchError.value = '';
  envSwitchOpen.value = true;
}

async function confirmHeaderEnvSwitch() {
  if (envSwitchBusy.value) return;
  envSwitchBusy.value = true;
  envSwitchError.value = '';
  try {
    const info = await postEnvironment(envSwitchTarget.value);
    storeScope(info.environment);
    window.location.reload();
  } catch (err) {
    envSwitchError.value = err instanceof Error ? err.message : '切换环境失败';
    envSwitchBusy.value = false;
  }
}


const tabs = [
  { key: 'appearance', label: '外观与偏好', icon: 'M3 4h18v16H3zM3 9h18M10 9v11' },
  { key: 'ai', label: 'AI 模型', icon: 'M12 3l2 5.8L20 11l-6 2.2L12 19l-2-5.8L4 11l6-2.2L12 3z' },
  { key: 'smtp', label: 'SMTP 服务', icon: 'M3 5h18v14H3zM3 7l9 6 9-6' },
  { key: 'weekly-mail', label: '周报邮件', icon: 'M3 5h18v14H3zM7 10h10M7 14h6' },
  { key: 'reminders', label: '提醒计划', icon: 'M4 5h16v16H4zM8 3v4m8-4v4M4 10h16' },
  { key: 'templates', label: '邮件模板', icon: 'M5 3h14v18H5zM8 7h8M8 11h8M8 15h5' },
  { key: 'stakeholders', label: '干系人', icon: 'M12 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM5 20a7 7 0 0 1 14 0' },
  { key: 'report-context', label: '周报背景', icon: 'M4 4h16v16H4zM8 8h8M8 12h8M8 16h4' },
  { key: 'data', label: '数据管理', icon: 'M4 6a8 3 0 1 0 16 0a8 3 0 1 0 -16 0M4 6v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0' },
  { key: 'database', label: '数据库自检', icon: 'M12 3c5 0 8 1.5 8 3s-3 3-8 3-8-1.5-8-3 3-3 8-3zM4 6v12c0 1.5 3 3 8 3s8-1.5 8-3V6' },
  { key: 'knowledge', label: '知识库', icon: 'M4 4h6a2 2 0 0 1 2 2v14a2 2 0 0 0-2-2H4zM20 4h-6a2 2 0 0 0-2 2v14a2 2 0 0 1 2-2h6z' },
  { key: 'diagnostics', label: '运行诊断', icon: 'M3 12h4l3-8 4 16 3-8h4' },
  { key: 'system', label: '系统设置', icon: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v3m0 14v3M2 12h3m14 0h3M4.9 4.9 7 7m10 10 2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1' },
] as const;

type TabKey = (typeof tabs)[number]['key'];

const navGroups: Array<{ label: string; keys: readonly TabKey[] }> = [
  { label: 'AI 与知识', keys: ['ai', 'report-context', 'knowledge'] },
  { label: '看板与数据', keys: ['stakeholders', 'appearance', 'data', 'database'] },
  { label: '邮件与提醒', keys: ['smtp', 'weekly-mail', 'reminders', 'templates'] },
  { label: '系统', keys: ['system', 'diagnostics'] },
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

onMounted(() => {
  void loadEnvironment().catch(() => undefined);
  const hash = String(route.hash || '').replace(/^#/, '');
  const hashMap: Record<string, string> = {
    'mail-plans': 'reminders', 'mail-templates': 'templates', 'report-mail': 'weekly-mail',
    'smtp': 'smtp', 'mail-log': 'reminders', 'stakeholders': 'stakeholders',
    'preferences': 'appearance', 'report-context': 'report-context', 'deepseek': 'ai',
    'data': 'data', 'database': 'database', 'updates': 'diagnostics',
  };
  const target = hashMap[hash];
  if (target && !route.query.tab) void router.replace({ path: '/settings', query: { ...route.query, tab: target } });
});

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
        <div id="environment-switch" role="group" aria-label="数据库环境" data-testid="settings-env-switch">
          <button type="button" data-environment="production" :aria-pressed="envInfo?.environment === 'production'" :disabled="!envInfo?.switchable || envSwitchBusy" data-testid="env-btn-production" @click="requestEnvSwitch('production')">生产环境</button>
          <button type="button" data-environment="test" :aria-pressed="envInfo?.environment === 'test'" :disabled="!envInfo?.switchable || envSwitchBusy" data-testid="env-btn-test" @click="requestEnvSwitch('test')">测试环境</button>
        </div>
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
        <MailTemplatesTab v-else-if="activeTab === 'templates'" />
        <WeeklyMailTab v-else-if="activeTab === 'weekly-mail'" />
        <ReportContextTab v-else-if="activeTab === 'report-context'" />
        <DatabaseAdminTab v-else-if="activeTab === 'database'" />
        <StakeholdersTab v-else-if="activeTab === 'stakeholders'" />
        <DataSettingsTab v-else-if="activeTab === 'data'" />
        <div v-else-if="activeTab === 'knowledge'" data-testid="settings-knowledge">
          <KnowledgePanel />
        </div>
        <SystemSettingsTab v-else-if="activeTab === 'system'" />
        <DiagnosticsTab v-else-if="activeTab === 'diagnostics'" />
      </main>
    </div>

    <UiDialog v-model:open="envSwitchOpen" :title="`切换到${envSwitchTarget === 'test' ? '测试环境' : '生产环境'}`" width="460px">
      <div class="env-dialog-body">
        <p>切换后，整个本机网页服务都会使用该数据库，重启后仍保持该选择，切换后自动刷新页面。</p>
        <p v-if="envSwitchTarget === 'test' && !envInfo?.test_db_exists">首次切换会从生产库在线复制生成测试库（存量工作项、风险项、事项标题加 T 前缀），不会修改生产库。</p>
        <p v-if="envSwitchError" class="env-dialog-error" role="alert">{{ envSwitchError }}</p>
      </div>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="envSwitchBusy" @click="envSwitchOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="envSwitchBusy" data-testid="settings-env-confirm-btn" @click="confirmHeaderEnvSwitch">确认切换</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.env-dialog-body { display: flex; flex-direction: column; gap: 8px; font-size: var(--fs-sm); line-height: 1.6; }
.env-dialog-body p { margin: 0; }
.env-dialog-error { color: var(--danger); }
</style>
