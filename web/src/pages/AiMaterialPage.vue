<script setup lang="ts">
import { ref } from 'vue';
import { useRoute } from 'vue-router';
import MaterialStudio from '../features/ai/MaterialStudio.vue';
import DrawerStack from '../features/shell/DrawerStack.vue';
import { UiBackLink, UiButton, UiPageHeader } from '../components/ui';

// The studio removes the handoff query once the text is loaded.
const sourceMeeting = useRoute().query.meeting;
const fromMeeting = typeof sourceMeeting==='string' && sourceMeeting===sessionStorage.getItem('meeting-return');
const studio = ref<InstanceType<typeof MaterialStudio>>();
function backToImport(event: MouseEvent) {
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
  studio.value?.newImport();
}
</script>

<template>
  <div class="ai-material-page" data-view="ai-material">
    <header class="ui-page-header-shell">
      <UiPageHeader title="资料导入">
        <template #icon>
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 16V4m0 0L8 8m4-4 4 4M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>
          </svg>
        </template>
        <template #actions>
          <UiButton v-if="studio?.canViewSource" class="view-original" variant="ghost" data-testid="view-original"
            @click="studio.openOriginal()">查看原文</UiButton>
        </template>
        <template #back>
          <UiBackLink v-if="fromMeeting && (!studio || studio.composing)" to="/meetings" label="会议记录" />
          <UiBackLink v-else-if="!studio || studio.composing" />
          <UiButton v-else-if="studio.busy" disabled variant="secondary">返回</UiButton>
          <UiBackLink v-else to="/ai/material" label="" data-testid="back-to-import" @click="backToImport" />
        </template>
      </UiPageHeader>
    </header>
    <main><MaterialStudio ref="studio" /></main>
    <DrawerStack />
  </div>
</template>

<style scoped>
.ai-material-page { min-height: 100dvh; color: var(--text); background: var(--bg); }
.view-original { margin-left: auto; }
header :deep(.view-original + .ui-back-link:last-child) { margin-left: 0; }
header svg { color: var(--primary); }
main { max-width: 1500px; margin: auto; padding: var(--space-5) clamp(12px, 3vw, 48px); }
</style>
