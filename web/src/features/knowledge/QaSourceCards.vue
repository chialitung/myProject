<script setup lang="ts">
import { reactive, ref } from 'vue';
import { revealVersion } from '../../api/library';
import type { QaSourceItem } from '../../api/qa';
import { UiBadge, UiButton, useToast } from '../../components/ui';
import { isFileSource, originBadgeVariant, originKindLabel, parseVersionIdFromRef } from './qaLogic';

defineProps<{
  items: QaSourceItem[];
  modeUsed?: string;
  searchMs?: number;
  degradationReason?: string | null;
  generating?: boolean;
}>();

const toast = useToast();
const expanded = reactive<Record<string, boolean>>({});
const revealingRef = ref<string>('');
const cardErrors = reactive<Record<string, string>>({});

function cardKey(item: QaSourceItem): string {
  return item.ref + (item.chunk_id || '');
}

function toggleExpand(item: QaSourceItem) {
  const key = cardKey(item);
  expanded[key] = !expanded[key];
}

async function onReveal(item: QaSourceItem) {
  const vid = parseVersionIdFromRef(item.ref);
  cardErrors[cardKey(item)] = '';
  if (!vid) {
    cardErrors[cardKey(item)] = '未找到对应文件版本编号';
    return;
  }
  revealingRef.value = item.ref;
  try {
    await revealVersion(vid, 'reveal');
    toast.success('已打开所在文件夹');
  } catch (err) {
    const msg = err instanceof Error ? err.message : '打开所在文件夹失败';
    cardErrors[cardKey(item)] = msg;
    toast.error(msg);
  } finally {
    revealingRef.value = '';
  }
}
</script>

<template>
  <section class="qa-sources-section" aria-label="检索原文依据" data-testid="qa-sources">
    <div class="qa-sources-head">
      <h2 class="qa-section-title">检索原文依据</h2>
      <UiBadge variant="neutral">{{ items.length }} 条</UiBadge>
      <span v-if="modeUsed" class="qa-muted">{{ modeUsed === 'hybrid' ? '混合检索' : modeUsed === 'keyword' ? '关键词检索' : modeUsed }}</span>
      <span v-if="typeof searchMs === 'number'" class="qa-muted tabular">{{ Math.round(searchMs) }} ms</span>
      <span v-if="generating" class="qa-generating-hint" role="status" data-testid="qa-sources-generating">AI 正在依据这些材料生成答案…</span>
    </div>

    <p v-if="degradationReason" class="qa-degrade" role="status">{{ degradationReason }}</p>

    <div class="qa-source-grid" data-testid="qa-source-grid">
      <article v-for="item in items" :key="cardKey(item)" class="qa-source-card surface-card" :data-ref="item.ref" data-testid="qa-source-card">
        <div class="qa-source-top">
          <UiBadge :variant="originBadgeVariant(item.origin_kind)">{{ originKindLabel(item.origin_kind) }}</UiBadge>
          <h3 class="qa-source-title">{{ item.title }}</h3>
        </div>

        <div class="qa-source-meta">
          <template v-if="item.origin_kind === 'file'">
            <span v-if="item.version_label" class="qa-source-version tabular">{{ item.version_label }}</span>
            <UiBadge v-if="item.is_latest" variant="info">最新版</UiBadge>
            <UiBadge v-if="item.is_final" variant="ok">最终版</UiBadge>
          </template>
          <span v-if="item.module_name" class="qa-muted">{{ item.module_name }}</span>
          <UiBadge v-if="item.locator" variant="neutral">{{ item.locator }}</UiBadge>
        </div>

        <p class="qa-source-body">{{ expanded[cardKey(item)] ? (item.text || item.snippet) : (item.snippet || item.text) }}</p>
        <button
          v-if="item.text && item.text !== item.snippet"
          type="button"
          class="qa-link-btn"
          :data-testid="'qa-expand-' + item.ref"
          @click="toggleExpand(item)"
        >{{ expanded[cardKey(item)] ? '收起原文' : '展开原文' }}</button>

        <div class="qa-source-foot">
          <code class="ref-chip" :title="item.ref">{{ item.ref }}</code>
          <UiButton
            v-if="isFileSource(item)"
            size="sm"
            variant="ghost"
            :loading="revealingRef === item.ref"
            :data-testid="'qa-reveal-' + item.ref"
            @click="onReveal(item)"
          >打开所在文件夹</UiButton>
        </div>
        <p v-if="cardErrors[cardKey(item)]" class="qa-card-error" role="alert">{{ cardErrors[cardKey(item)] }}</p>
      </article>
    </div>
  </section>
</template>

<style scoped>
.qa-sources-section { display: flex; flex-direction: column; gap: var(--space-2); }
.qa-sources-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
.qa-section-title { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.qa-muted { font-size: var(--fs-xs); color: var(--muted); }
.qa-generating-hint { font-size: var(--fs-xs); color: var(--primary); font-weight: 500; }
.qa-degrade { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
.qa-source-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: var(--space-3); }
.qa-source-card { padding: var(--space-3); display: flex; flex-direction: column; gap: var(--space-2); }
.qa-source-top { display: flex; align-items: flex-start; gap: var(--space-2); }
.qa-source-card :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.qa-source-card :deep(.ui-badge > span) { white-space: nowrap; }
.qa-source-card :deep(.ui-btn) { white-space: nowrap; }
.qa-source-title { margin: 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink); line-height: 1.4; word-break: break-word; }
.qa-source-meta { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); font-size: var(--fs-xs); }
.qa-source-version { font-weight: 600; color: var(--text); }
.qa-source-body { margin: 0; font-size: var(--fs-xs); color: var(--text); line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
.qa-link-btn { align-self: flex-start; border: 0; padding: 0; background: transparent; color: var(--primary); font-size: var(--fs-xs); cursor: pointer; }
.qa-link-btn:hover { text-decoration: underline; }
.qa-source-foot { margin-top: auto; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); }
.ref-chip { font-family: var(--font-mono, ui-monospace, monospace); font-size: var(--fs-xs); color: var(--secondary); background: var(--neutral-soft); padding: 1px 5px; border-radius: var(--radius-xs); overflow-wrap: anywhere; }
.qa-card-error { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
</style>
