<script setup lang="ts">
import { UiButton, UiInput, UiSelect, type SelectOption } from '../../components/ui';
import type { LibraryCategory } from '../../api/library';
import { MATERIAL_KINDS } from './libraryLogic';

const kindFilter = defineModel<string>('kindFilter', { required: true });
const tagFilter = defineModel<string>('tagFilter', { required: true });
const newCategoryName = defineModel<string>('newCategoryName', { required: true });
const renameDraft = defineModel<string>('renameDraft', { required: true });

defineProps<{
  categories: LibraryCategory[];
  categoryId: number | null;
  allTags: string[];
  renamingId: number | null;
  categoryBusy: boolean;
  categoryError: string;
  hasActiveFilters: boolean;
}>();

const emit = defineEmits<{
  'select-category': [id: number | null];
  'create-category': [];
  'start-rename': [cat: LibraryCategory];
  'save-rename': [cat: LibraryCategory];
  'cancel-rename': [];
  'delete-category': [cat: LibraryCategory];
  'apply-tag': [tag: string];
  'filter-change': [];
  'clear-filters': [];
}>();

const kindOptions: SelectOption[] = [
  { value: '', label: '全部类型' },
  ...MATERIAL_KINDS.map((k) => ({ value: k.value, label: k.label })),
];

function onKindChange(value: string | number) {
  kindFilter.value = String(value);
  emit('filter-change');
}
</script>

<template>
  <div class="lib-filter-content lib-select-scope">
    <div class="lib-side-section">
      <h3 class="lib-side-title">分类</h3>
      <ul class="lib-cat-list">
        <li>
          <button type="button" class="lib-cat-btn" :class="{ 'is-active': categoryId === null }" data-testid="lib-cat-all" @click="emit('select-category', null)">
            <span>全部资料</span>
          </button>
        </li>
        <li v-for="cat in categories" :key="cat.id" class="lib-cat-item">
          <div v-if="renamingId !== cat.id" class="lib-cat-row">
            <button type="button" class="lib-cat-btn" :class="{ 'is-active': categoryId === cat.id }" :data-cat-id="cat.id" @click="emit('select-category', cat.id)">
              <span class="lib-ellipsis">{{ cat.name }}</span>
              <span class="lib-cat-count tabular">{{ cat.material_count }}</span>
            </button>
            <div class="lib-cat-actions">
              <UiButton size="sm" variant="ghost" :aria-label="'重命名分类 ' + cat.name" @click="emit('start-rename', cat)">改名</UiButton>
              <UiButton size="sm" variant="ghost" :aria-label="'删除分类 ' + cat.name" @click="emit('delete-category', cat)">删除</UiButton>
            </div>
          </div>
          <div v-else class="lib-inline-form">
            <UiInput v-model="renameDraft" id="lib-rename-cat-input" label="分类名称" @enter="emit('save-rename', cat)" />
            <div class="lib-inline-actions">
              <UiButton size="sm" variant="primary" :disabled="categoryBusy" @click="emit('save-rename', cat)">保存</UiButton>
              <UiButton size="sm" variant="ghost" @click="emit('cancel-rename')">取消</UiButton>
            </div>
          </div>
        </li>
      </ul>
      <div class="lib-inline-form">
        <UiInput
          v-model="newCategoryName"
          id="lib-new-cat-input"
          label="新分类名称"
          placeholder="新分类名称"
          data-testid="lib-new-cat-input"
          @enter="emit('create-category')"
        />
        <UiButton size="sm" variant="secondary" :disabled="!newCategoryName.trim() || categoryBusy" data-testid="lib-new-cat-btn" @click="emit('create-category')">新增</UiButton>
      </div>
      <p v-if="categoryError" class="lib-error" role="alert">{{ categoryError }}</p>
    </div>

    <div class="lib-side-section">
      <UiSelect :model-value="kindFilter" :options="kindOptions" label="类型筛选" id="lib-kind-filter" data-testid="lib-kind-filter" @update:model-value="onKindChange" />
      <UiInput
        v-model="tagFilter"
        id="lib-tag-input"
        label="标签筛选"
        placeholder="输入标签"
        data-testid="lib-tag-input"
        @enter="emit('filter-change')"
      />
      <div v-if="allTags.length" class="lib-tags-wrap">
        <button v-for="tag in allTags" :key="tag" type="button" class="lib-chip lib-chip-btn" :class="{ 'is-active': tagFilter === tag }" :aria-pressed="tagFilter === tag" @click="emit('apply-tag', tag)">{{ tag }}</button>
      </div>
      <UiButton v-if="hasActiveFilters" size="sm" variant="ghost" data-testid="lib-clear-filters" @click="emit('clear-filters')">清除筛选</UiButton>
    </div>
  </div>
</template>

<style scoped>
.lib-filter-content { display: flex; flex-direction: column; gap: var(--space-4); min-width: 0; }
.lib-side-section { display: flex; flex-direction: column; gap: var(--space-2); min-width: 0; }
.lib-side-title { margin: 0; font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); }
.lib-cat-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.lib-cat-item { min-width: 0; }
.lib-cat-row { display: flex; align-items: center; gap: 2px; min-width: 0; }
.lib-cat-btn {
  flex: 1; min-width: 0; display: flex; align-items: center; justify-content: space-between; gap: var(--space-1);
  min-height: 28px; padding: 2px var(--space-2); border: 0; border-radius: var(--radius-sm);
  background: transparent; color: var(--text); font: inherit; font-size: var(--fs-sm); text-align: left; cursor: pointer;
}
.lib-cat-btn:hover { background: var(--neutral-soft); }
.lib-cat-btn.is-active { background: var(--accent-soft); color: var(--primary); font-weight: 600; }
.lib-cat-count { font-size: var(--fs-xs); color: var(--muted); flex-shrink: 0; }
.lib-cat-actions { display: flex; align-items: center; gap: 0; flex-shrink: 0; }
.lib-cat-actions :deep(.ui-btn--sm) { min-height: 28px; padding: 0 5px; font-size: var(--fs-xs); }
.lib-inline-form { display: flex; align-items: flex-end; gap: var(--space-2); flex-wrap: wrap; min-width: 0; }
.lib-inline-form :deep(.ui-field) { flex: 1; min-width: 110px; gap: 4px; }
.lib-inline-actions { display: flex; align-items: center; gap: var(--space-1); }
.lib-tags-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.lib-chip { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: var(--radius-xs); background: var(--neutral-soft); color: var(--secondary); font-size: var(--fs-xs); }
.lib-chip-btn { min-height: 24px; min-width: 24px; border: 1px solid transparent; cursor: pointer; }
.lib-chip-btn:hover { background: var(--accent-soft); color: var(--primary); }
.lib-chip-btn.is-active { background: var(--accent-soft); color: var(--primary); border-color: var(--primary); }
.lib-error { margin: 0; color: var(--danger); font-size: var(--fs-xs); }
.lib-ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.lib-filter-content :deep(.ui-field) { gap: 4px; }
</style>
