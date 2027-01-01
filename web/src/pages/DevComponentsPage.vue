<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue';
import type { SevenState } from '../components/ui/shared';
import {
  UiBackLink, UiBadge, UiButton, UiCloseButton, UiDrawer, UiDropdownMenu, UiEmptyState, UiInput, UiPageHeader, UiPopover, UiSelect,
  UiSkeleton, UiSwitch, UiSyncStatus, UiTabs, UiTag, UiTextarea, UiToast, UiTooltip, UiDialog,
} from '../components/ui';
import { useToast } from '../composables/useToast';
import { clearAllAiBusyTasks, withAiBusy } from '../composables/aiBusyOverlay';

const palette = [
  ['画布', '--bg'], ['正文纸面', '--surface'], ['正文', '--text'],
  ['辅助信息', '--secondary'], ['分隔线', '--line'], ['主操作', '--primary'],
];
const seven: SevenState[] = ['default', 'hover', 'focus-visible', 'active', 'disabled', 'loading', 'error'];
const selectValue = ref<string | number | null>('a');
const switchValue = ref(true);
const dialogOpen = ref(false);
const drawerOpen = ref(false);
const toast = useToast();
const opts = [{ value: 'a', label: '选项 A' }, { value: 'b', label: '选项 B' }];
const syncPreviewText = ref('');
const syncPreviewBusy = ref(false);
let syncPreviewTimer: ReturnType<typeof setTimeout> | null = null;

function previewSyncStatus() {
  if (syncPreviewTimer !== null) clearTimeout(syncPreviewTimer);
  syncPreviewText.value = '';
  syncPreviewTimer = setTimeout(() => {
    syncPreviewBusy.value = true;
    syncPreviewText.value = '正在加载…';
    syncPreviewTimer = setTimeout(() => {
      syncPreviewText.value = '已同步';
      syncPreviewBusy.value = false;
      syncPreviewTimer = null;
    }, 1200);
  }, 30);
}

onBeforeUnmount(() => {
  if (syncPreviewTimer !== null) clearTimeout(syncPreviewTimer);
  if (aiDemoTimer !== null) clearTimeout(aiDemoTimer);
  clearAllAiBusyTasks();
});

let aiDemoTimer: ReturnType<typeof setTimeout> | null = null;
function previewAiBusyOverlay() {
  if (aiDemoTimer !== null) clearTimeout(aiDemoTimer);
  void withAiBusy(
    { title: '正在生成会议分析', description: '示例仅展示本地遮罩动效，不调用真实模型', detail: '方案 H · 神经网络自绘' },
    () => new Promise<void>((resolve) => { aiDemoTimer = setTimeout(resolve, 3000); }),
  );
}

type DrawerTier = 'sm' | 'md' | 'lg';
type DialogTier = 'sm' | 'md' | 'lg' | 'xl';

const demoEnv = ref<'production' | 'test'>('test');
const headerToolbarSearch = ref('');
const headerToolbarCount = ref(0);
const drawerDemoOpen = ref(false);
const drawerTier = ref<DrawerTier>('md');
const dialogDemoOpen = ref(false);
const dialogTier = ref<DialogTier>('md');
const alertOpen = ref(false);
const longDrawerOpen = ref(false);
const longBodyLastValue = ref('');

const drawerTierTitles: Record<DrawerTier, string> = { sm: '抽屉 S（400px）', md: '抽屉 M（560px）', lg: '抽屉 L（720px）' };
const dialogTierTitles: Record<DialogTier, string> = { sm: '弹窗 S（400px）', md: '弹窗 M（560px）', lg: '弹窗 L（720px）', xl: '弹窗 XL（880px）' };
const drawerDemoTitle = computed(() => drawerTierTitles[drawerTier.value]);
const dialogDemoTitle = computed(() => dialogTierTitles[dialogTier.value]);
const lastDemoAction = ref('none');
const lastDirtySaved = ref('初始草稿内容');

function openDrawerTier(size: DrawerTier) {
  drawerTier.value = size;
  drawerDemoOpen.value = true;
}

function openDialogTier(size: DialogTier) {
  dialogTier.value = size;
  dialogDemoOpen.value = true;
}

function confirmDemoAlert() {
  lastDemoAction.value = 'alert-confirmed';
  alertOpen.value = false;
}

const dirtyDrawerOpen = ref(false);
const dirtyConfirmOpen = ref(false);
const dirtyDraft = ref('初始草稿内容');
const isDirtyDraft = computed(() => dirtyDraft.value !== lastDirtySaved.value);

function openDirtyDrawer() {
  dirtyDraft.value = lastDirtySaved.value;
  dirtyDrawerOpen.value = true;
}

function closeDirtyDrawerNow() {
  dirtyConfirmOpen.value = false;
  dirtyDrawerOpen.value = false;
}

function requestDirtyDrawerClose() {
  if (isDirtyDraft.value) {
    dirtyConfirmOpen.value = true;
  } else {
    closeDirtyDrawerNow();
  }
}

function onDirtyDrawerOpenChange(value: boolean) {
  if (value) dirtyDrawerOpen.value = true;
  else requestDirtyDrawerClose();
}

function onDirtyConfirmOpenChange(value: boolean) {
  dirtyConfirmOpen.value = value;
}

function discardDirtyDraft() {
  dirtyDraft.value = lastDirtySaved.value;
  closeDirtyDrawerNow();
  lastDemoAction.value = 'dirty-discarded';
}

function saveDirtyDraft() {
  lastDirtySaved.value = dirtyDraft.value;
  closeDirtyDrawerNow();
  lastDemoAction.value = 'dirty-saved';
}

const contractDialogOpen = ref(false);
const contractDraft = ref('初始契约草稿');
const contractVeto = ref(true);
const contractUpdateCount = ref(0);
const contractCancelCount = ref(0);
const contractCloseCount = ref(0);
const contractCloseSnapshot = ref('');
const stackedDialogOpen = ref(false);
const stackedDrawerOpen = ref(false);

function openContractDialog() {
  contractDraft.value = '初始契约草稿';
  contractVeto.value = true;
  contractUpdateCount.value = 0;
  contractCancelCount.value = 0;
  contractCloseCount.value = 0;
  contractCloseSnapshot.value = '';
  contractDialogOpen.value = true;
}

function onContractUpdateOpen(value: boolean) {
  if (!value) {
    contractUpdateCount.value += 1;
    if (!contractVeto.value) contractDialogOpen.value = false;
  }
}

function onParentDirectClose() {
  if (!contractVeto.value) contractDialogOpen.value = false;
}

function onContractClose() {
  contractCloseCount.value += 1;
  contractCloseSnapshot.value = JSON.stringify({
    open: contractDialogOpen.value,
    overflow: document.body.style.overflow,
    appInert: document.getElementById('app')?.hasAttribute('inert') ?? false,
    panelCount: document.querySelectorAll('.ui-dialog-panel').length,
  });
}
</script>

<template>
  <main class="dev-matrix">
    <h1>基础组件七态</h1>
    <section class="surface-card row-card">
      <h2>当前主题</h2>
      <span v-for="[name, token] in palette" :key="token" class="sample">
        <i aria-hidden="true" :style="{ backgroundColor: 'var(' + token + ')' }" />
        {{ name }} <code>{{ token }}</code>
      </span>
    </section>
    <section v-for="s in seven" :key="s" class="surface-card row-card" :data-state-row="s">
      <h2>{{ s }}</h2>
      <UiButton :state="s">按钮</UiButton>
      <UiInput :state="s" model-value="示例" error="字段校验未通过" />
      <UiTextarea :state="s" model-value="文本" />
      <UiSelect :state="s" :model-value="selectValue" :options="opts" />
      <UiBadge :state="s" variant="ok">正常</UiBadge>
      <UiTag :state="s" label="标签" closable />
      <UiSwitch :state="s" :model-value="switchValue" />
      <UiDropdownMenu :state="s" :items="[{ key: '1', label: '编辑' }]" />
    </section>
    <section class="surface-card row-card">
      <UiBackLink />
      <UiCloseButton label="关闭示例" />
      <UiTooltip content="提示气泡"><UiButton variant="secondary">悬停气泡</UiButton></UiTooltip>
      <UiPopover title="详情"><template #reference><UiButton variant="secondary">打开 Popover</UiButton></template><span>内容</span></UiPopover>
      <UiButton variant="secondary" @click="dialogOpen = true">弹窗</UiButton>
      <UiButton variant="secondary" @click="drawerOpen = true">抽屉</UiButton>
      <UiTabs model-value="a" :tabs="[{ key: 'a', label: 'A' }, { key: 'b', label: 'B' }]" />
      <UiSkeleton :lines="2" />
      <UiEmptyState title="暂无记录" action-label="新建" @action="toast.success('已触发新建')" />
      <UiDialog v-model:open="dialogOpen" title="示例弹窗">弹窗内容</UiDialog>
      <UiDrawer v-model:open="drawerOpen" title="示例抽屉">抽屉内容</UiDrawer>
      <UiToast />
      <UiButton variant="secondary" data-testid="preview-sync-status" @click="previewSyncStatus">预览同步状态</UiButton>
      <UiSyncStatus :text="syncPreviewText" :busy="syncPreviewBusy" />
    </section>

    <section class="surface-card dev-section" data-testid="dev-page-headers">
      <h2 class="dev-section-title">页面 Header 示例</h2>
      <div class="dev-header-grid">
        <div class="dev-header-item">
          <h3 class="dev-item-title">基础</h3>
          <div class="dev-preview-frame" data-testid="dev-header-basic">
            <UiPageHeader>
              <template #title><h4 class="ui-page-header-title">工作看板</h4></template>
            </UiPageHeader>
          </div>
        </div>

        <div class="dev-header-item">
          <h3 class="dev-item-title">上下文 + 操作</h3>
          <div class="dev-preview-frame" data-testid="dev-header-context-actions">
            <UiPageHeader>
              <template #title><h4 class="ui-page-header-title">需求管理</h4></template>
              <template #context><span>128 条</span></template>
              <template #actions>
                <UiButton size="sm" variant="secondary" data-testid="header-demo-filter" @click="toast.success('已触发筛选（示例）')">筛选</UiButton>
                <UiButton size="sm" variant="primary" data-testid="header-demo-new" @click="toast.success('已触发新建（示例）')">新建</UiButton>
              </template>
            </UiPageHeader>
          </div>
        </div>

        <div class="dev-header-item">
          <h3 class="dev-item-title">第二工具行</h3>
          <div class="dev-preview-frame" data-testid="dev-header-with-toolbar">
            <UiPageHeader>
              <template #title><h4 class="ui-page-header-title">看板视图</h4></template>
              <template #toolbar>
                <div class="dev-toolbar-row">
                  <input v-model="headerToolbarSearch" type="search" class="ui-input dev-toolbar-search" aria-label="示例工具行搜索" placeholder="搜索看板卡片">
                  <UiButton size="sm" variant="secondary" data-testid="header-toolbar-refresh" @click="headerToolbarCount += 1">刷新</UiButton>
                  <span v-if="headerToolbarCount" class="dev-inline-state" aria-live="polite">已刷新 {{ headerToolbarCount }} 次</span>
                </div>
              </template>
            </UiPageHeader>
          </div>
        </div>

        <div class="dev-header-item">
          <h3 class="dev-item-title">图标 + 环境切换</h3>
          <div class="dev-preview-frame" data-testid="dev-header-icon-env">
            <header class="ui-page-header-shell">
              <UiPageHeader>
                <template #icon>
                  <span class="ui-page-header-icon" aria-hidden="true">
                    <svg viewBox="0 0 24 24"><path d="M4 7h8m4 0h4M4 17h4m4 0h8" /><circle cx="14" cy="7" r="2.2" /><circle cx="10" cy="17" r="2.2" /></svg>
                  </span>
                </template>
                <template #title><h4 class="ui-page-header-title">配置中心</h4></template>
                <template #actions>
                  <div class="dev-env-switch" role="group" aria-label="示例环境切换">
                    <button type="button" data-testid="dev-env-prod" :aria-pressed="demoEnv === 'production'" @click="demoEnv = 'production'">生产环境</button>
                    <button type="button" data-testid="dev-env-test" :aria-pressed="demoEnv === 'test'" @click="demoEnv = 'test'">测试环境</button>
                  </div>
                </template>
              </UiPageHeader>
            </header>
          </div>
        </div>
      </div>
    </section>

    <section
      class="surface-card dev-section"
      data-testid="dev-overlay-examples"
      :data-demo-action="lastDemoAction"
      :data-saved-draft="lastDirtySaved"
    >
      <h2 class="dev-section-title">浮层与关闭守卫示例</h2>
      <div class="dev-overlay-groups">
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">三档抽屉</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-drawer-sm" @click="openDrawerTier('sm')">抽屉 S</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="open-drawer-md" @click="openDrawerTier('md')">抽屉 M</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="open-drawer-lg" @click="openDrawerTier('lg')">抽屉 L</UiButton>
        </div>
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">四档弹窗</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-dialog-sm" @click="openDialogTier('sm')">弹窗 S</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="open-dialog-md" @click="openDialogTier('md')">弹窗 M</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="open-dialog-lg" @click="openDialogTier('lg')">弹窗 L</UiButton>
          <UiButton size="sm" variant="secondary" data-testid="open-dialog-xl" @click="openDialogTier('xl')">弹窗 XL</UiButton>
        </div>
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">Alert</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-demo-alert" @click="alertOpen = true">删除确认 Alert</UiButton>
        </div>
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">长正文</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-long-drawer" @click="longDrawerOpen = true">长正文抽屉</UiButton>
        </div>
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">未保存关闭确认</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-dirty-drawer" @click="openDirtyDrawer">编辑带守卫抽屉</UiButton>
        </div>
        <div
          class="dev-overlay-group"
          data-testid="contract-group"
          :data-update-count="contractUpdateCount"
          :data-cancel-count="contractCancelCount"
          :data-close-count="contractCloseCount"
          :data-close-snapshot="contractCloseSnapshot"
        >
          <h3 class="dev-item-title">关闭与叠放契约</h3>
          <UiButton size="sm" variant="secondary" data-testid="open-close-contract" @click="openContractDialog">契约示例弹窗</UiButton>
        </div>
        <div class="dev-overlay-group">
          <h3 class="dev-item-title">AI 等待遮罩</h3>
          <UiButton size="sm" variant="secondary" data-testid="dev-ai-busy-demo" @click="previewAiBusyOverlay">预览 AI 遮罩（3 秒）</UiButton>
        </div>
      </div>
    </section>

    <UiDrawer v-model:open="drawerDemoOpen" :size="drawerTier" :title="drawerDemoTitle">
      <p>当前档位内容可滚动，正文使用纸面底色。</p>
      <UiInput label="示例字段" model-value="示例值" />
      <template #header-actions>
        <UiButton size="sm" variant="ghost" data-testid="drawer-header-action" @click="toast.success('已触发标题栏操作（示例）')">更多</UiButton>
      </template>
      <template #footer>
        <UiButton variant="danger" class="ui-footer-start" data-testid="drawer-danger-btn" @click="lastDemoAction = 'drawer-danger'; drawerDemoOpen = false">删除</UiButton>
        <UiButton variant="secondary" data-testid="drawer-cancel-btn" @click="drawerDemoOpen = false">取消</UiButton>
        <UiButton variant="primary" data-testid="drawer-primary-btn" @click="lastDemoAction = 'drawer-primary'; drawerDemoOpen = false">保存</UiButton>
      </template>
    </UiDrawer>

    <UiDialog v-model:open="dialogDemoOpen" :size="dialogTier" :title="dialogDemoTitle">
      <p>普通弹窗内容，右上角关闭。</p>
      <template #footer>
        <UiButton variant="secondary" data-testid="dialog-cancel-btn" @click="dialogDemoOpen = false">取消</UiButton>
        <UiButton variant="primary" data-testid="dialog-confirm-btn" @click="dialogDemoOpen = false">确认</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="alertOpen" variant="alert" title="确认删除示例项">
      <p>删除后不可恢复。</p>
      <template #footer>
        <UiButton variant="secondary" data-testid="demo-alert-cancel" @click="alertOpen = false">取消</UiButton>
        <UiButton variant="danger" data-testid="demo-alert-confirm" @click="confirmDemoAlert">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDrawer v-model:open="longDrawerOpen" size="md" title="长正文抽屉">
      <div class="dev-long-body" data-testid="long-body-content">
        <p v-for="i in 40" :key="i">示例段落 {{ i }}：用于验证正文为唯一滚动区且底栏固定不遮挡末尾字段。</p>
        <UiInput id="long-body-last-input" v-model="longBodyLastValue" label="末尾输入项" data-testid="long-body-last-field" />
        <p>末尾说明文字。</p>
      </div>
      <template #footer>
        <UiButton variant="secondary" data-testid="long-drawer-cancel" @click="longDrawerOpen = false">取消</UiButton>
        <UiButton variant="primary" data-testid="long-drawer-confirm" @click="lastDemoAction = 'long-confirmed'; longDrawerOpen = false">完成</UiButton>
      </template>
    </UiDrawer>

    <UiDrawer :open="dirtyDrawerOpen" size="md" title="编辑示例草稿" @update:open="onDirtyDrawerOpenChange">
      <UiInput v-model="dirtyDraft" id="dirty-draft-input" label="草稿标题" />
      <template #footer>
        <UiButton variant="secondary" data-testid="dirty-cancel-btn" @click="requestDirtyDrawerClose">取消</UiButton>
        <UiButton variant="primary" data-testid="dirty-save-btn" @click="saveDirtyDraft">保存</UiButton>
      </template>
    </UiDrawer>

    <UiDialog variant="alert" :open="dirtyConfirmOpen" title="放弃未保存的修改？" @update:open="onDirtyConfirmOpenChange">
      <p>当前草稿有未保存的修改。</p>
      <template #footer>
        <UiButton variant="secondary" data-testid="dirty-guard-cancel" @click="dirtyConfirmOpen = false">取消</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="alert-try-third" @click="stackedDialogOpen = true">再开弹窗</UiButton>
        <UiButton variant="danger" data-testid="dirty-guard-discard" @click="discardDirtyDraft">放弃修改</UiButton>
      </template>
    </UiDialog>

    <UiDialog
      :open="contractDialogOpen"
      title="关闭契约示例"
      size="md"
      @update:open="onContractUpdateOpen"
      @cancel="contractCancelCount += 1"
      @close="onContractClose"
    >
      <input v-model="contractDraft" class="ui-input" aria-label="契约草稿" data-testid="contract-draft-input" />
      <div class="contract-actions">
        <UiButton size="sm" variant="secondary" data-testid="contract-veto-toggle" :aria-pressed="contractVeto" @click="contractVeto = !contractVeto">{{ contractVeto ? '关闭拦截中' : '允许直接关闭' }}</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="contract-try-dialog" @click="stackedDialogOpen = true">再开普通弹窗</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="contract-try-drawer" @click="stackedDrawerOpen = true">再开抽屉</UiButton>
      </div>
      <template #footer>
        <UiButton variant="secondary" data-testid="contract-cancel-btn" @click="onParentDirectClose">取消</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="stackedDialogOpen" title="叠放普通弹窗" size="sm">
      <p data-testid="stacked-dialog-body">第二层普通弹窗内容</p>
    </UiDialog>
    <UiDrawer v-model:open="stackedDrawerOpen" title="叠放抽屉" size="sm">
      <p data-testid="stacked-drawer-body">第二层抽屉内容</p>
    </UiDrawer>
  </main>
</template>

<style scoped>
.dev-matrix { padding: var(--space-6); display: flex; flex-direction: column; gap: var(--space-4); }
.sample { display: inline-flex; align-items: center; gap: 6px; margin-right: 12px; }
.sample i { width: 24px; height: 24px; border: 1px solid var(--line); border-radius: 8px; }
.sample code { color: var(--secondary); font-size: var(--fs-xs); }
.row-card { padding: var(--space-6); display: flex; flex-wrap: wrap; gap: var(--space-4); align-items: center; }
.row-card h2 { width: 100%; margin: 0; font-size: var(--fs-sm); }
.dev-section { padding: var(--space-6); display: flex; flex-direction: column; gap: var(--space-4); }
.dev-section-title { margin: 0; font-size: var(--fs-lg); line-height: 24px; font-weight: 600; color: var(--ink); }
.dev-header-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.dev-header-item { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.dev-item-title { margin: 0; font-size: var(--fs-sm); line-height: 20px; font-weight: 600; color: var(--secondary); }
.dev-preview-frame { border: 1px solid var(--line); border-radius: var(--radius-md); background: var(--surface); overflow: hidden; min-width: 0; }
.dev-toolbar-row { display: flex; align-items: center; flex-wrap: wrap; column-gap: 8px; row-gap: 4px; width: 100%; }
.dev-toolbar-search { flex: 1 1 180px; max-width: 280px; min-height: 32px; height: 32px; padding-block: 0; }
.dev-inline-state { font-size: var(--fs-xs); color: var(--secondary); }
.dev-env-switch { display: inline-flex; align-items: center; flex: none; height: 32px; padding: 2px; box-sizing: border-box; border: 1px solid var(--line); border-radius: 10px; background: var(--neutral-soft); }
.dev-env-switch button { display: inline-flex; align-items: center; justify-content: center; height: 26px; border: 0; border-radius: 7px; padding: 0 8px; background: transparent; color: var(--secondary); font-size: 13px; line-height: 1; cursor: pointer; }
.dev-env-switch button[aria-pressed="true"] { background: var(--primary); color: var(--on-primary); font-weight: 600; }
.dev-env-switch button:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.dev-overlay-groups { display: flex; flex-direction: column; gap: var(--space-5); }
.dev-overlay-group { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-4); }
.dev-overlay-group .dev-item-title { flex: 0 0 120px; }
.dev-long-body { display: flex; flex-direction: column; gap: var(--space-4); }
@media (max-width: 960px) {
  .dev-header-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
