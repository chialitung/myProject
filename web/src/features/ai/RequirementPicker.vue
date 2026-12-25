<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { fetchRequirements } from '../../api/requirements';
import type { RequirementItem } from '../../api/requirements';
import { useWorkspaceStore } from '../../stores/workspace';

let sharedCache: Promise<RequirementItem[]> | null = null;

function loadSharedRequirements(force = false): Promise<RequirementItem[]> {
  if (!sharedCache || force) {
    sharedCache = fetchRequirements()
      .then((res) => res.data.items ?? [])
      .catch((err) => {
        sharedCache = null;
        throw err;
      });
  }
  return sharedCache;
}

const props = withDefaults(defineProps<{
  modelValue?: string;
  items?: RequirementItem[];
  modules?: Array<{ id: number | string; name: string }>;
  placeholder?: string;
  label?: string;
}>(), {
  modelValue: '',
  placeholder: '搜索需求标题、编号或描述',
  label: '目标需求',
});

const emit = defineEmits<{ 'update:modelValue': [value: string] }>();

const workspace = useWorkspaceStore();
const internalItems = ref<RequirementItem[]>([]);
const loading = ref(false);
const loadError = ref('');
const open = ref(false);
const query = ref('');
const filterModule = ref('');
const activeIndex = ref(0);
const rootRef = ref<HTMLElement | null>(null);

const modules = computed(() => props.modules ?? workspace.modules);

const items = computed<RequirementItem[]>(() => props.items ?? internalItems.value);

const selected = computed(() => items.value.find((it) => String(it.id) === String(props.modelValue || '')) ?? null);

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase();
  return items.value.filter((it) => {
    if (filterModule.value && String(it.module_id) !== String(filterModule.value)) return false;
    if (q && !`${it.title} ${it.id} ${it.requester} ${it.description || ''}`.toLowerCase().includes(q)) return false;
    return true;
  });
});

const visibleItems = computed(() => filtered.value.slice(0, 50));

function moduleName(id?: number | null): string {
  if (id == null) return '未指定模块';
  return modules.value.find((m) => Number(m.id) === Number(id))?.name ?? `模块 ${id}`;
}

async function ensureLoaded(force = false) {
  if (props.items || (internalItems.value.length && !force) || loading.value) return;
  loading.value = true;
  loadError.value = '';
  try {
    internalItems.value = await loadSharedRequirements(force);
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : '需求列表加载失败';
  } finally {
    loading.value = false;
  }
}

function toggleOpen() {
  open.value = !open.value;
  if (open.value) {
    activeIndex.value = 0;
    void ensureLoaded();
  }
}

function choose(id: string) {
  emit('update:modelValue', id);
  open.value = false;
  query.value = '';
}

function clear() {
  emit('update:modelValue', '');
}

function onKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape') {
    if (open.value) {
      ev.stopPropagation();
      open.value = false;
    }
    return;
  }
  if (!open.value && (ev.key === 'ArrowDown' || ev.key === 'Enter')) {
    ev.preventDefault();
    toggleOpen();
    return;
  }
  if (!open.value) return;
  if (ev.key === 'ArrowDown') {
    ev.preventDefault();
    if (visibleItems.value.length) activeIndex.value = (activeIndex.value + 1) % visibleItems.value.length;
  } else if (ev.key === 'ArrowUp') {
    ev.preventDefault();
    if (visibleItems.value.length) activeIndex.value = (activeIndex.value - 1 + visibleItems.value.length) % visibleItems.value.length;
  } else if (ev.key === 'Enter' && ev.target instanceof HTMLInputElement) {
    ev.preventDefault();
    const target = visibleItems.value[activeIndex.value];
    if (target) choose(String(target.id));
  }
}

function onDocumentClick(ev: MouseEvent) {
  if (open.value && rootRef.value && !rootRef.value.contains(ev.target as Node)) open.value = false;
}

watch(query, () => { activeIndex.value = 0; });

onMounted(() => {
  document.addEventListener('mousedown', onDocumentClick);
  void ensureLoaded();
});

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentClick);
});
</script>

<template>
  <div ref="rootRef" class="req-picker" @keydown="onKeydown">
    <div class="req-picker-trigger-row">
      <button
        type="button"
        class="req-picker-trigger"
        :aria-expanded="open"
        aria-haspopup="listbox"
        data-testid="req-picker-toggle"
        @click="toggleOpen"
      >
        <span v-if="selected" class="req-picker-selected">{{ selected.id }} · {{ selected.title }}</span>
        <span v-else-if="modelValue" class="req-picker-selected">{{ modelValue }}</span>
        <span v-else class="req-picker-placeholder">选择已有需求</span>
      </button>
      <button
        v-if="modelValue"
        type="button"
        class="req-picker-clear"
        :aria-label="`清除${label}`"
        data-testid="req-picker-clear"
        @click="clear"
      >×</button>
    </div>

    <div v-if="open" class="req-picker-panel" data-testid="req-picker-panel">
      <div class="req-picker-filters">
        <input
          v-model="query"
          type="search"
          class="form-input req-picker-search"
          :placeholder="placeholder"
          aria-label="搜索已有需求"
          data-testid="req-picker-search"
        />
        <select v-model="filterModule" class="form-select req-picker-module" aria-label="按模块筛选需求" data-testid="req-picker-module">
          <option value="">全部模块</option>
          <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
        </select>
      </div>
      <div v-if="loading" class="req-picker-status" role="status">加载需求中…</div>
      <div v-else-if="loadError" class="req-picker-status error-text" role="alert">
        {{ loadError }}
        <button type="button" class="req-picker-retry" @click="ensureLoaded(true)">重试</button>
      </div>
      <ul v-else class="req-picker-list" role="listbox" aria-label="需求列表">
        <li
          v-for="(it, idx) in visibleItems"
          :key="it.id"
          role="option"
          :aria-selected="String(it.id) === String(modelValue)"
          class="req-picker-option"
          :class="{ 'is-highlighted': idx === activeIndex, 'is-selected': String(it.id) === String(modelValue) }"
          :data-req-id="it.id"
          @mouseenter="activeIndex = idx"
          @click="choose(String(it.id))"
        >
          <span class="req-picker-title">{{ it.title }}</span>
          <span class="req-picker-meta">{{ it.id }} · {{ moduleName(it.module_id) }}</span>
        </li>
        <li v-if="!visibleItems.length" class="req-picker-status">无匹配需求</li>
      </ul>
      <div v-if="!loading && !loadError && filtered.length > visibleItems.length" class="req-picker-more">
        共 {{ filtered.length }} 条，输入关键词缩小范围
      </div>
    </div>
  </div>
</template>

<style scoped>
.req-picker { position: relative; display: flex; flex-direction: column; gap: 4px; min-width: 0; width: 100%; }
.req-picker-trigger-row { display: flex; align-items: center; gap: 4px; min-width: 0; }
.req-picker-trigger { flex: 1; min-width: 0; height: 28px; padding: 0 8px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-xs); text-align: left; cursor: pointer; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.req-picker-trigger:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.req-picker-placeholder { color: var(--secondary); }
.req-picker-clear { flex: none; width: 26px; height: 28px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); color: var(--secondary); cursor: pointer; }
.req-picker-clear:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.req-picker-panel { display: flex; flex-direction: column; gap: 6px; padding: 8px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); box-shadow: var(--shadow-pop); }
.req-picker-filters { display: flex; flex-wrap: wrap; gap: 6px; }
.req-picker-search { flex: 1 1 140px; min-width: 0; height: 28px; }
.req-picker-module { flex: 0 1 130px; height: 28px; }
.req-picker-list { list-style: none; margin: 0; padding: 0; max-height: 200px; overflow-y: auto; }
.req-picker-option { display: flex; flex-direction: column; gap: 2px; padding: 6px 8px; border-radius: var(--radius-xs); cursor: pointer; }
.req-picker-option.is-highlighted { background: var(--accent-soft); }
.req-picker-option.is-selected { font-weight: 600; }
.req-picker-title { font-size: var(--fs-xs); color: var(--text); overflow-wrap: anywhere; }
.req-picker-meta { font-size: 11px; color: var(--secondary); }
.req-picker-status { font-size: var(--fs-xs); color: var(--secondary); padding: 4px 0; }
.req-picker-retry { border: 0; background: transparent; color: var(--primary); cursor: pointer; font-size: var(--fs-xs); text-decoration: underline; }
.req-picker-more { font-size: 11px; color: var(--secondary); }
.error-text { color: var(--danger); }
.form-input, .form-select { padding: 0 8px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-xs); }
.form-input:focus-visible, .form-select:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
</style>
