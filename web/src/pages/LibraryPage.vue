<script setup lang="ts">
import { computed } from 'vue';
import { useRoute } from 'vue-router';
import { UiPageHeader } from '../components/ui';
import LibraryPanel from '../features/library/LibraryPanel.vue';

const route = useRoute();
const initialSearch = computed(() => (typeof route.query.q === 'string' ? route.query.q : ''));
</script>

<template>
  <div class="library-page" data-view="library" data-testid="library-page">
    <header class="ui-page-header-shell">
      <UiPageHeader title="资料库" back-to="/">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M3 6h7l2 2h9v11H3z" />
            </svg>
          </span>
        </template>
      </UiPageHeader>
    </header>

    <div class="library-page-body">
      <LibraryPanel :initial-search="initialSearch" />
    </div>
  </div>
</template>

<style scoped>
.library-page { color: var(--text); min-height: 100dvh; background: var(--bg); }
.library-page :deep(.ui-page-header) { padding: 20px 24px 16px; }
.library-page :deep(.ui-page-header-main) { column-gap: 8px; row-gap: 4px; }
.library-page :deep(.ui-page-header-main h1) { font-size: 20px; line-height: 28px; font-weight: 600; }
.library-page :deep(.ui-page-header-main > .ui-back-link) { margin-left: auto; }
.library-page-body { padding: 16px 24px 24px; }
@media (max-width: 800px) {
  .library-page :deep(.ui-page-header) { padding: 14px 16px 12px; }
}
@media (max-width: 767px) {
  .library-page-body { padding: 16px 16px 20px; }
}
</style>

<style>
.library-page .ui-select-trigger,
.lib-select-scope .ui-select-trigger {
  display: flex;
  align-items: center;
  justify-content: space-between;
  text-align: left;
  gap: 8px;
}
.lib-select-scope .ui-select-trigger > span:first-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
