<script setup lang="ts">
import { ref } from 'vue';
import type { SevenState } from '../components/ui/shared';
import {
  UiBadge, UiButton, UiDrawer, UiDropdownMenu, UiEmptyState, UiInput, UiPopover, UiSelect,
  UiSkeleton, UiSwitch, UiTabs, UiTag, UiTextarea, UiToast, UiTooltip, UiDialog,
} from '../components/ui';
import { useToast } from '../composables/useToast';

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
    </section>
  </main>
</template>

<style scoped>
.dev-matrix { padding: var(--space-6); display: flex; flex-direction: column; gap: var(--space-4); }
.sample { display: inline-flex; align-items: center; gap: 6px; margin-right: 12px; }
.sample i { width: 24px; height: 24px; border: 1px solid var(--line); border-radius: 8px; }
.sample code { color: var(--secondary); font-size: var(--fs-xs); }
.row-card { padding: var(--space-6); display: flex; flex-wrap: wrap; gap: var(--space-4); align-items: center; }
.row-card h2 { width: 100%; margin: 0; font-size: var(--fs-sm); }
</style>
