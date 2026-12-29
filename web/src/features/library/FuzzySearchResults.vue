<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import type { FuzzySearchItem } from '../../api/library';
import { UiBadge, UiButton, UiEmptyState } from '../../components/ui';
import { splitFuzzyHighlight } from './libraryLogic';

const props = withDefaults(defineProps<{
  items: FuzzySearchItem[];
  loading: boolean;
  error?: string;
  query: string;
  modeUsed?: string;
  tookMs?: number;
  degradationReason?: string | null;
  keywords?: string[];
  filterApplied?: boolean;
  moreItems?: FuzzySearchItem[];
  filterNote?: string;
}>(), {
  error: '',
  modeUsed: '',
  tookMs: undefined,
  degradationReason: null,
  keywords: () => [],
  filterApplied: false,
  moreItems: () => [],
  filterNote: '',
});

const emit = defineEmits<{
  'open-material': [materialId: number];
  reveal: [versionId: number, action: 'reveal' | 'open'];
  'clear-search': [];
  retry: [];
}>();

const expanded = reactive<Record<string, boolean>>({});
const moreOpen = ref(false);
const modeLabel = computed(() => (props.modeUsed === 'hybrid' ? '混合检索' : '关键词检索'));

watch(
  () => [props.items, props.moreItems] as const,
  () => {
    moreOpen.value = props.items.length === 0 && props.moreItems.length > 0;
  },
  { immediate: true },
);

function sourceBadgeVariant(source: FuzzySearchItem['source']): 'info' | 'warn' | 'neutral' {
  if (source === 'file') return 'info';
  if (source === 'risk') return 'warn';
  return 'neutral';
}

function toggleExpand(key: string) {
  expanded[key] = !expanded[key];
}
</script>

<template>
  <section class="fuzzy-results surface-card" data-testid="lib-fuzzy-results" aria-label="模糊搜索结果">
    <template v-if="!loading && !error">
      <div class="fuzzy-summary">
        <div class="fuzzy-summary-main">
          <strong>找到 {{ items.length }} 条相关结果</strong>
          <span v-if="tookMs !== undefined" class="fuzzy-muted tabular">{{ Math.round(tookMs) }} ms</span>
          <UiBadge v-if="modeUsed" variant="neutral">{{ modeLabel }}</UiBadge>
          <UiBadge v-if="filterApplied" variant="ok" data-testid="lib-fuzzy-filter-applied">Ollama 已筛选</UiBadge>
          <UiBadge v-else variant="warn" data-testid="lib-fuzzy-filter-degraded">按相关度排序</UiBadge>
        </div>
      </div>

      <div v-if="keywords.length" class="fuzzy-keywords" data-testid="lib-fuzzy-keywords">
        <span class="fuzzy-keywords-label">语义关键词</span>
        <span v-for="(kw, idx) in keywords" :key="`${kw}-${idx}`" class="fuzzy-kw-chip">{{ kw }}</span>
      </div>

      <p v-if="!filterApplied && filterNote" class="fuzzy-note" role="status" data-testid="lib-fuzzy-filter-note">{{ filterNote }}</p>
      <p v-if="degradationReason" class="fuzzy-note" role="status">{{ degradationReason }}</p>
    </template>

    <p v-if="loading" class="fuzzy-state fuzzy-muted" role="status" data-testid="lib-fuzzy-loading">正在做语义检索与筛选…</p>

    <div v-else-if="error" class="fuzzy-state fuzzy-error" role="alert">
      <span>{{ error }}</span>
      <UiButton size="sm" variant="secondary" @click="emit('retry')">重试</UiButton>
    </div>

    <template v-else>
      <UiEmptyState
        v-if="!items.length && !moreItems.length"
        compact
        title="未找到匹配的原文或出处"
        action-label="返回资料浏览"
        @action="emit('clear-search')"
      />

      <p v-else-if="!items.length && moreItems.length" class="fuzzy-note" role="status">未选出高度匹配结果，可查看下方检索候选</p>

      <ul v-if="items.length" class="fuzzy-grid" role="list" data-testid="lib-fuzzy-main-list">
        <li v-for="item in items" :key="item.key" class="fuzzy-card" data-testid="lib-fuzzy-item" :data-source="item.source">
          <div class="fuzzy-card-head">
            <UiBadge :variant="sourceBadgeVariant(item.source)">{{ item.source_label }}</UiBadge>
            <h3 class="fuzzy-title">{{ item.title }}</h3>
          </div>

          <div class="fuzzy-badges">
            <template v-if="item.source === 'file'">
              <span v-if="item.version_label" class="fuzzy-version tabular">{{ item.version_label }}</span>
              <UiBadge v-if="item.is_latest" variant="primary">最新版</UiBadge>
              <UiBadge v-if="item.is_final" variant="ok">最终版</UiBadge>
            </template>
            <span v-else-if="item.status" class="fuzzy-status">{{ item.status }}</span>
          </div>

          <div v-if="item.source === 'file'" class="fuzzy-origin" data-testid="lib-fuzzy-origin">
            <span v-if="item.locator">{{ item.locator }}</span>
            <span v-if="item.heading_path" class="fuzzy-ellipsis" :title="item.heading_path">{{ item.heading_path }}</span>
            <span v-if="item.file_path" class="fuzzy-ellipsis fuzzy-path" :title="item.file_path">{{ item.file_path }}</span>
          </div>
          <div v-else class="fuzzy-origin" data-testid="lib-fuzzy-origin">
            <span>来源：{{ item.source_label }} · {{ item.ref }}</span>
            <span v-if="item.module_name">所属模块：{{ item.module_name }}</span>
            <span v-if="item.locator">{{ item.locator }}</span>
          </div>

          <div class="fuzzy-snippet" data-testid="lib-fuzzy-snippet">
            <template v-for="(part, idx) in splitFuzzyHighlight(expanded[item.key] ? item.text : item.snippet, query)" :key="idx">
              <mark v-if="part.hit">{{ part.text }}</mark>
              <span v-else>{{ part.text }}</span>
            </template>
          </div>

          <div class="fuzzy-actions">
            <template v-if="item.source === 'file' && item.version_id">
              <UiButton size="sm" variant="secondary" :data-testid="'lib-fuzzy-reveal-' + item.version_id" @click="emit('reveal', item.version_id!, 'reveal')">所在文件夹</UiButton>
              <UiButton size="sm" variant="secondary" :data-testid="'lib-fuzzy-open-' + item.version_id" @click="emit('reveal', item.version_id!, 'open')">打开文件</UiButton>
            </template>
            <UiButton
              v-if="item.material_id !== null"
              size="sm"
              variant="ghost"
              :data-testid="'lib-fuzzy-goto-' + item.material_id"
              @click="emit('open-material', item.material_id)"
            >查看资料</UiButton>
            <button
              v-if="item.text && item.text !== item.snippet"
              type="button"
              class="fuzzy-expand-btn"
              :aria-expanded="Boolean(expanded[item.key])"
              :data-testid="'lib-fuzzy-expand-' + item.key"
              @click="toggleExpand(item.key)"
            >{{ expanded[item.key] ? '收起原文' : '展开原文' }}</button>
          </div>
        </li>
      </ul>

      <div v-if="moreItems.length" class="fuzzy-more" data-testid="lib-fuzzy-more">
        <UiButton
          size="sm"
          variant="ghost"
          :aria-expanded="moreOpen"
          aria-controls="lib-fuzzy-more-list"
          data-testid="lib-fuzzy-more-toggle"
          @click="moreOpen = !moreOpen"
        >其他检索候选（{{ moreItems.length }}）</UiButton>
        <ul v-if="moreOpen" id="lib-fuzzy-more-list" class="fuzzy-grid fuzzy-more-grid" role="list" data-testid="lib-fuzzy-more-list">
          <li v-for="item in moreItems" :key="item.key" class="fuzzy-card" data-testid="lib-fuzzy-item" :data-source="item.source">
            <div class="fuzzy-card-head">
              <UiBadge :variant="sourceBadgeVariant(item.source)">{{ item.source_label }}</UiBadge>
              <h3 class="fuzzy-title">{{ item.title }}</h3>
            </div>

            <div class="fuzzy-badges">
              <template v-if="item.source === 'file'">
                <span v-if="item.version_label" class="fuzzy-version tabular">{{ item.version_label }}</span>
                <UiBadge v-if="item.is_latest" variant="primary">最新版</UiBadge>
                <UiBadge v-if="item.is_final" variant="ok">最终版</UiBadge>
              </template>
              <span v-else-if="item.status" class="fuzzy-status">{{ item.status }}</span>
            </div>

            <div v-if="item.source === 'file'" class="fuzzy-origin" data-testid="lib-fuzzy-origin">
              <span v-if="item.locator">{{ item.locator }}</span>
              <span v-if="item.heading_path" class="fuzzy-ellipsis" :title="item.heading_path">{{ item.heading_path }}</span>
              <span v-if="item.file_path" class="fuzzy-ellipsis fuzzy-path" :title="item.file_path">{{ item.file_path }}</span>
            </div>
            <div v-else class="fuzzy-origin" data-testid="lib-fuzzy-origin">
              <span>来源：{{ item.source_label }} · {{ item.ref }}</span>
              <span v-if="item.module_name">所属模块：{{ item.module_name }}</span>
              <span v-if="item.locator">{{ item.locator }}</span>
            </div>

            <div class="fuzzy-snippet" data-testid="lib-fuzzy-snippet">
              <template v-for="(part, idx) in splitFuzzyHighlight(expanded[item.key] ? item.text : item.snippet, query)" :key="idx">
                <mark v-if="part.hit">{{ part.text }}</mark>
                <span v-else>{{ part.text }}</span>
              </template>
            </div>

            <div class="fuzzy-actions">
              <template v-if="item.source === 'file' && item.version_id">
                <UiButton size="sm" variant="secondary" :data-testid="'lib-fuzzy-reveal-' + item.version_id" @click="emit('reveal', item.version_id!, 'reveal')">所在文件夹</UiButton>
                <UiButton size="sm" variant="secondary" :data-testid="'lib-fuzzy-open-' + item.version_id" @click="emit('reveal', item.version_id!, 'open')">打开文件</UiButton>
              </template>
              <UiButton
                v-if="item.material_id !== null"
                size="sm"
                variant="ghost"
                :data-testid="'lib-fuzzy-goto-' + item.material_id"
                @click="emit('open-material', item.material_id)"
              >查看资料</UiButton>
              <button
                v-if="item.text && item.text !== item.snippet"
                type="button"
                class="fuzzy-expand-btn"
                :aria-expanded="Boolean(expanded[item.key])"
                :data-testid="'lib-fuzzy-expand-' + item.key"
                @click="toggleExpand(item.key)"
              >{{ expanded[item.key] ? '收起原文' : '展开原文' }}</button>
            </div>
          </li>
        </ul>
      </div>
    </template>
  </section>
</template>

<style scoped>
.fuzzy-results { padding: var(--space-4); min-width: 0; display: flex; flex-direction: column; gap: var(--space-3); }
.fuzzy-summary, .fuzzy-summary-main { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); min-width: 0; }
.fuzzy-summary { justify-content: space-between; }
.fuzzy-summary strong { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.fuzzy-muted { color: var(--secondary); font-size: var(--fs-xs); }
.fuzzy-keywords { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; }
.fuzzy-keywords-label { font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); margin-right: 2px; }
.fuzzy-kw-chip { display: inline-flex; align-items: center; min-height: 24px; padding: 1px 8px; border-radius: var(--radius-xs); background: var(--accent-soft); color: var(--primary); font-size: var(--fs-xs); overflow-wrap: anywhere; }
.fuzzy-note { margin: 0; display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); font-size: var(--fs-xs); color: var(--secondary); }
.fuzzy-state { margin: 0; display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); min-height: 40px; }
.fuzzy-error { color: var(--danger); }
.fuzzy-more { display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-2); min-width: 0; padding-top: var(--space-2); border-top: 1px solid var(--line); }
.fuzzy-more-grid { width: 100%; }
.fuzzy-grid { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: var(--space-3); min-width: 0; width: 100%; }
.fuzzy-card { min-width: 0; display: flex; flex-direction: column; gap: 8px; padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); overflow: hidden; }
.fuzzy-card-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-width: 0; }
.fuzzy-title { margin: 0; font-size: var(--fs-md); line-height: 22px; font-weight: 600; color: var(--ink); overflow-wrap: anywhere; min-width: 0; }
.fuzzy-badges { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-height: 0; font-size: var(--fs-xs); }
.fuzzy-badges:empty { display: none; }
.fuzzy-version, .fuzzy-status { color: var(--secondary); font-size: var(--fs-xs); }
.fuzzy-origin { display: flex; flex-direction: column; gap: 2px; min-width: 0; font-size: var(--fs-xs); color: var(--secondary); line-height: 18px; }
.fuzzy-ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; max-width: 100%; display: block; }
.fuzzy-path { color: var(--muted); }
.fuzzy-snippet { font-size: var(--fs-sm); line-height: 22px; color: var(--text); overflow-wrap: anywhere; word-break: break-word; min-width: 0; white-space: pre-wrap; }
.fuzzy-snippet mark { background: var(--accent-soft); color: var(--primary); font-weight: 600; border-radius: 2px; padding: 0 1px; }
.fuzzy-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-top: auto; min-width: 0; }
.fuzzy-expand-btn { min-height: 28px; padding: 0 8px; border: 0; border-radius: var(--radius-xs); background: transparent; color: var(--primary); font: inherit; font-size: var(--fs-xs); cursor: pointer; }
.fuzzy-expand-btn:hover { background: var(--accent-soft); }
.fuzzy-expand-btn:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.fuzzy-results :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.fuzzy-results :deep(.ui-btn) { white-space: nowrap; min-height: 28px; }
@media (max-width: 767px) {
  .fuzzy-grid { grid-template-columns: minmax(0, 1fr); }
}
</style>
