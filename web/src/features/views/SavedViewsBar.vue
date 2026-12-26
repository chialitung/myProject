<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { createSavedView, deleteSavedView, fetchViews, type SavedViewData } from '../../api/modules';
import type { ViewKind } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { UiButton, UiDialog, UiInput } from '../../components/ui';
import { applyViewExtras, collectViewExtras } from './viewExtras';

const route = useRoute();
const router = useRouter();
const toast = useToast();

const KIND_BY_PATH: Record<string, ViewKind> = {
  '/': 'workbench',
  '/board': 'kanban',
  '/gantt': 'gantt',
};

const currentViewKind = computed<ViewKind>(() => KIND_BY_PATH[route.path] ?? 'workbench');
const views = ref<SavedViewData[]>([]);
const selectedId = ref('');
const saveOpen = ref(false);
const saveName = ref('');
const saving = ref(false);
const errorText = ref('');

function storageKey(kind: string) {
  return `tm2.lastSavedView.${kind}`;
}

async function loadList() {
  try {
    const res = await fetchViews();
    views.value = (res.data || []).filter((v) => v.view_kind === currentViewKind.value);
  } catch {
    views.value = [];
  }
}

watch(
  () => route.query.view,
  (v) => {
    selectedId.value = typeof v === 'string' ? v : Array.isArray(v) ? String(v[0] ?? '') : '';
  },
  { immediate: true },
);

watch(currentViewKind, async () => {
  selectedId.value = typeof route.query.view === 'string' ? route.query.view : '';
  await loadList();
  if (!selectedId.value) {
    try {
      const last = localStorage.getItem(storageKey(currentViewKind.value));
      if (last && views.value.some((v) => v.id === last)) selectedId.value = last;
    } catch {
      // ignore
    }
  }
}, { immediate: true });

onMounted(loadList);

function cleanQueryForConfig(): Record<string, string | string[]> {
  const out: Record<string, string | string[]> = {};
  for (const [k, v] of Object.entries(route.query)) {
    if (k === 'view' || k === 'rec' || v === null || v === undefined) continue;
    out[k] = Array.isArray(v) ? v.map(String) : String(v);
  }
  return out;
}

async function onSelectChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value;
  errorText.value = '';
  selectedId.value = id;
  const found = views.value.find((v) => v.id === id);
  if (!found) {
    try { localStorage.removeItem(storageKey(currentViewKind.value)); } catch { /* ignore */ }
    if (route.query.view) {
      const next = { ...route.query };
      delete next.view;
      void router.push({ path: route.path, query: next });
    }
    return;
  }
  try { localStorage.setItem(storageKey(currentViewKind.value), id); } catch { /* ignore */ }
  applyViewExtras(currentViewKind.value, found.config ?? {});
  const cfgRoute = typeof found.config?.route === 'string' ? found.config.route : route.path;
  const cfgQuery = (found.config?.query && typeof found.config.query === 'object' ? found.config.query : {}) as Record<string, string | string[]>;
  const nextQuery: Record<string, string | string[]> = { ...cfgQuery, view: found.id };
  if (route.query.rec) nextQuery.rec = route.query.rec as string | string[];
  await router.push({ path: cfgRoute, query: nextQuery });
  applyViewExtras(currentViewKind.value, found.config ?? {});
}

function openSaveDialog() {
  errorText.value = '';
  saveName.value = `${route.path === '/' ? '总览' : route.path.slice(1)} 视图`;
  saveOpen.value = true;
  void loadList();
}

async function submitSave() {
  const name = saveName.value.trim();
  if (!name) {
    errorText.value = '请填写视图名称';
    return;
  }
  saving.value = true;
  errorText.value = '';
  try {
    const config: Record<string, unknown> = {
      route: route.path,
      query: cleanQueryForConfig(),
      ...collectViewExtras(currentViewKind.value),
    };
    const res = await createSavedView({ name, view_kind: currentViewKind.value, config, is_default: false });
    views.value = [res.data, ...views.value.filter((v) => v.id !== res.data.id)];
    selectedId.value = res.data.id;
    try { localStorage.setItem(storageKey(currentViewKind.value), res.data.id); } catch { /* ignore */ }
    const nextQuery = { ...route.query, view: res.data.id };
    await router.replace({ path: route.path, query: nextQuery });
    saveOpen.value = false;
    toast.success('视图已保存', 2000);
  } catch (err) {
    errorText.value = (err as Error)?.message || '保存失败';
  } finally {
    saving.value = false;
  }
}

async function removeSelected() {
  const targetId = selectedId.value;
  if (!targetId) return;
  errorText.value = '';
  try {
    await deleteSavedView(targetId);
    views.value = views.value.filter((v) => v.id !== targetId);
    if (selectedId.value === targetId) {
      selectedId.value = '';
      try { localStorage.removeItem(storageKey(currentViewKind.value)); } catch { /* ignore */ }
      const next = { ...route.query };
      delete next.view;
      await router.replace({ path: route.path, query: next });
    }
    toast.success('已删除视图', 2000);
  } catch (err) {
    const msg = (err as Error)?.message || '删除失败';
    errorText.value = msg;
    toast.error(msg);
  }
}
</script>

<template>
  <div class="saved-views-bar" data-testid="saved-views-bar">
    <select class="sv-select" :value="selectedId" aria-label="保存的视图" data-testid="saved-view-select" @change="onSelectChange">
      <option value="">当前视图</option>
      <option v-for="v in views" :key="v.id" :value="v.id">{{ v.name }}</option>
    </select>
    <button type="button" class="sv-btn" data-testid="save-view-btn" aria-label="保存当前视图" @click="openSaveDialog">保存当前视图</button>
    <button v-if="selectedId" type="button" class="sv-btn sv-del-btn" aria-label="删除所选视图" title="删除所选视图" @click="removeSelected">×</button>
    <span v-if="errorText && !saveOpen" class="sv-error" role="alert" data-testid="saved-view-error">{{ errorText }}</span>
  </div>

  <UiDialog :open="saveOpen" title="保存当前视图" size="sm" @update:open="(v) => { saveOpen = v; }">
    <UiInput v-model="saveName" label="视图名称" data-testid="save-view-name-input" @enter="submitSave" />
    <p v-if="errorText" class="ui-field-error" role="alert">{{ errorText }}</p>
    <template #footer>
      <UiButton variant="secondary" @click="saveOpen = false">取消</UiButton>
      <UiButton variant="primary" :loading="saving" data-testid="save-view-submit" @click="submitSave">保存</UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.saved-views-bar { display: flex; align-items: center; gap: var(--space-2); }
.sv-select {
  height: 28px; max-width: 128px; padding: 0 var(--space-2); font-size: var(--fs-xs);
  border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--secondary);
}
.sv-btn {
  height: 28px; padding: 0 var(--space-2); font-size: var(--fs-xs); white-space: nowrap;
  border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--secondary);
}
.sv-btn:hover { color: var(--ink); border-color: var(--line-strong); }
.sv-error { color: var(--danger); font-size: var(--fs-xs); }
.sv-del-btn { width: 24px; padding: 0; font-size: 14px; }
@media (max-width: 1180px) { .sv-select { display: none; } }
@media (max-width: 1024px) { .saved-views-bar { display: none; } }
</style>
