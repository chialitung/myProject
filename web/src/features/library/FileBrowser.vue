<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { browseLibrary, listRoots, type BrowseDir, type BrowseFile, type LibraryRoot } from '../../api/library';
import { UiButton, UiEmptyState, UiInput, UiSelect, type SelectOption } from '../../components/ui';
import { formatBytes } from './libraryLogic';

const props = withDefaults(
  defineProps<{
    mode?: 'file' | 'folder';
    initialPath?: string;
    initialExt?: string;
  }>(),
  { mode: 'file', initialPath: '', initialExt: '.docx,.pdf,.md,.txt' },
);

const emit = defineEmits<{
  select: [path: string];
}>();

const currentPath = ref(props.initialPath);
const pathInput = ref(props.initialPath);
const parentPath = ref<string | null>(null);
const dirs = ref<BrowseDir[]>([]);
const files = ref<BrowseFile[]>([]);
const truncated = ref(false);
const ext = ref(props.mode === 'folder' ? '' : props.initialExt);
const roots = ref<LibraryRoot[]>([]);
const loading = ref(false);
const errorMsg = ref('');

const extOptions: SelectOption[] = [
  { value: '.docx,.pdf,.md,.txt', label: '常用文档（docx/pdf/md/txt）' },
  { value: '', label: '全部格式' },
  { value: '.pdf', label: 'PDF（.pdf）' },
  { value: '.docx', label: 'Word（.docx）' },
  { value: '.md,.txt', label: '文本与 Markdown' },
];

async function load(path: string) {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await browseLibrary({ path: path || undefined, ext: ext.value || undefined });
    currentPath.value = res.data.path || path;
    pathInput.value = currentPath.value;
    parentPath.value = res.data.parent;
    dirs.value = res.data.dirs ?? [];
    files.value = res.data.files ?? [];
    truncated.value = Boolean(res.data.truncated);
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '目录读取失败';
  } finally {
    loading.value = false;
  }
}

function navigate(path: string) {
  void load(path);
}

function onExtChange(value: string | number) {
  ext.value = String(value);
  void load(currentPath.value);
}

function pickFile(filePath: string) {
  emit('select', filePath);
}

function pickCurrentFolder() {
  if (currentPath.value) emit('select', currentPath.value);
}

onMounted(() => {
  void load(props.initialPath);
  listRoots().then((res) => {
    roots.value = res.data.items ?? [];
  }).catch(() => {
    roots.value = [];
  });
});
</script>

<template>
  <div class="fb-root lib-select-scope" :data-mode="mode" data-testid="file-browser">
    <div class="fb-path-bar">
      <UiButton size="sm" variant="secondary" :disabled="loading || !parentPath" data-testid="fb-up" @click="parentPath && navigate(parentPath)">上级</UiButton>
      <UiInput
        v-model="pathInput"
        id="fb-path-input"
        type="text"
        class="fb-path-field"
        placeholder="输入或浏览目录路径"
        data-testid="fb-path-input"
        @enter="navigate(pathInput.trim())"
      />
      <UiButton size="sm" variant="secondary" :disabled="loading" data-testid="fb-go" @click="navigate(pathInput.trim())">跳转</UiButton>
    </div>

    <div v-if="roots.length" class="fb-roots" aria-label="常用根目录">
      <UiButton
        v-for="root in roots"
        :key="root.id"
        size="sm"
        variant="ghost"
        @click="navigate(root.path)"
      >{{ root.label || root.path }}</UiButton>
    </div>

    <div v-if="mode === 'file'" class="fb-filter-bar">
      <UiSelect :model-value="ext" :options="extOptions" label="格式" id="fb-ext" class="fb-ext-field" data-testid="fb-ext" @update:model-value="onExtChange" />
      <span class="fb-current tabular" :title="currentPath">{{ currentPath || '默认位置' }}</span>
    </div>

    <p v-if="errorMsg" class="fb-error" role="alert" data-testid="fb-error">{{ errorMsg }}</p>
    <div v-if="loading" class="fb-loading" role="status">正在读取目录…</div>

    <UiEmptyState v-else-if="!errorMsg && !dirs.length && !files.length" compact title="此目录暂无匹配内容" />

    <ul v-if="!loading && (dirs.length || files.length)" class="fb-list" data-testid="fb-list">
      <li v-for="dir in dirs" :key="dir.path">
        <button type="button" class="fb-row" :data-dir-path="dir.path" @click="navigate(dir.path)">
          <svg class="fb-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h7l2 2h9v11H3z"/></svg>
          <span class="fb-name">{{ dir.name }}</span>
          <span class="fb-meta">进入</span>
        </button>
      </li>
      <li v-for="file in files" :key="file.path">
        <button type="button" class="fb-row" :data-file-path="file.path" @click="pickFile(file.path)">
          <svg class="fb-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h9l4 4v14H6zM14 3v5h5"/></svg>
          <span class="fb-name">{{ file.name }}</span>
          <span class="fb-meta tabular">{{ formatBytes(file.byte_size) }}</span>
        </button>
      </li>
    </ul>

    <p v-if="truncated" class="fb-truncated">结果较多，仅显示前一部分，请进入子目录缩小范围。</p>

    <div v-if="mode === 'folder'" class="fb-folder-actions">
      <UiButton size="sm" variant="primary" :disabled="!currentPath || loading" data-testid="fb-pick-folder" @click="pickCurrentFolder">选择当前文件夹</UiButton>
    </div>
  </div>
</template>

<style scoped>
.fb-root { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.fb-path-bar { display: flex; align-items: flex-end; gap: var(--space-2); }
.fb-path-field { flex: 1; min-width: 0; }
.fb-roots { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.fb-filter-bar { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--space-3); font-size: var(--fs-xs); color: var(--secondary); }
.fb-ext-field { width: 240px; max-width: 60%; flex-shrink: 0; }
.fb-current { flex: 1; min-width: 0; text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--muted); }
.fb-error { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.fb-loading { padding: var(--space-4); text-align: center; font-size: var(--fs-xs); color: var(--muted); }
.fb-list { list-style: none; margin: 0; padding: 0; max-height: 320px; overflow-y: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.fb-row {
  display: flex; align-items: center; gap: var(--space-2); width: 100%; min-height: 30px;
  padding: 4px var(--space-3); border: 0; border-bottom: 1px solid var(--line); background: transparent;
  color: var(--text); font: inherit; font-size: var(--fs-sm); text-align: left; cursor: pointer;
}
.fb-row:hover { background: var(--accent-soft); color: var(--ink); }
.fb-row:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
li:last-child > .fb-row { border-bottom: 0; }
.fb-icon { width: 16px; height: 16px; fill: none; stroke: var(--secondary); stroke-width: 1.7; stroke-linejoin: round; flex-shrink: 0; }
.fb-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fb-meta { font-size: var(--fs-xs); color: var(--muted); flex-shrink: 0; }
.fb-truncated { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
.fb-folder-actions { display: flex; justify-content: flex-end; padding-top: var(--space-1); }
</style>
