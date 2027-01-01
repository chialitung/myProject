<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { apiClient } from '../../api/client';
import { commandPaletteOpen } from '../../composables/useHotkeys';
import { useSessionStore } from '../../stores/session';
import { UiEmptyState, UiSkeleton } from '../../components/ui';
import { getFocusable, lockBodyScroll, managedModalCount, unlockBodyScroll } from '../../components/ui/shared';
import {
  buildPaletteItems,
  moveSelection,
  type PaletteItem,
  type SearchResponseData,
} from '../../components/layout/commandPaletteLogic';
import { useDrawerStack } from '../../components/layout/useDrawerStack';

const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{ 'update:open': [value: boolean]; close: [] }>();

const router = useRouter();
const session = useSessionStore();
const { push } = useDrawerStack();

const query = ref('');
const loading = ref(false);
const searchError = ref('');
const searchData = ref<SearchResponseData | null>(null);
const activeIndex = ref(0);
const inputRef = ref<HTMLInputElement | null>(null);
const panelRef = ref<HTMLElement | null>(null);

let debounceTimer: ReturnType<typeof setTimeout> | null = null;
let abortController: AbortController | null = null;
let requestSeq = 0;
let previousFocus: HTMLElement | null = null;
let suppressRestoreFocus = false;
let paletteLocked = false;
const paletteSuppressedByModal = ref(false);

function hasOpenNativeDialog(): boolean {
  if (typeof document === 'undefined') return false;
  return Array.from(document.querySelectorAll<HTMLElement>('dialog[open]'))
    .some((el) => window.getComputedStyle(el).display !== 'none' && window.getComputedStyle(el).visibility !== 'hidden');
}

function suppressPaletteForModal() {
  paletteSuppressedByModal.value = true;
  commandPaletteOpen.value = false;
  clearTimers();
  if (paletteLocked) {
    unlockBodyScroll();
    paletteLocked = false;
  }
}

const items = computed(() => buildPaletteItems(query.value, searchData.value));

function clearTimers() {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  abortController?.abort();
  abortController = null;
}

async function runSearch(text: string) {
  abortController?.abort();
  const controller = new AbortController();
  abortController = controller;
  const seq = ++requestSeq;
  loading.value = true;
  searchError.value = '';
  try {
    const res = await apiClient.get<SearchResponseData>('/search', {
      params: { q: text },
      signal: controller.signal,
    });
    if (seq !== requestSeq || !props.open) return;
    searchData.value = res.data ?? {};
    activeIndex.value = items.value.length ? Math.min(activeIndex.value, items.value.length - 1) : -1;
    if (activeIndex.value < 0) activeIndex.value = 0;
  } catch (err) {
    if (controller.signal.aborted || seq !== requestSeq) return;
    searchData.value = null;
    searchError.value = err instanceof Error ? err.message : '检索失败';
  } finally {
    if (seq === requestSeq) loading.value = false;
  }
}

watch(query, (value) => {
  clearTimers();
  activeIndex.value = 0;
  if (!value.trim()) {
    requestSeq += 1;
    loading.value = false;
    searchData.value = null;
    searchError.value = '';
    return;
  }
  loading.value = true;
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    void runSearch(value.trim());
  }, 150);
});

function restorePreviousFocus() {
  void nextTick(() => {
    const target = previousFocus;
    previousFocus = null;
    if (target && target !== document.body && target !== document.documentElement && target.isConnected && !target.closest('[inert]')) {
      target.focus();
      return;
    }
    document.querySelector<HTMLElement>('[data-palette-trigger]')?.focus();
  });
}

watch(
  () => props.open,
  (value, wasOpen) => {
    clearTimers();
    if (value) {
      if (paletteSuppressedByModal.value || managedModalCount.value > 0 || hasOpenNativeDialog()) {
        suppressPaletteForModal();
        emit('update:open', false);
        return;
      }
      previousFocus = (document.activeElement as HTMLElement | null) ?? null;
      suppressRestoreFocus = false;
      if (!paletteLocked) {
        lockBodyScroll();
        paletteLocked = true;
      }
      commandPaletteOpen.value = true;
      query.value = '';
      searchData.value = null;
      loading.value = false;
      searchError.value = '';
      activeIndex.value = 0;
      void nextTick(() => inputRef.value?.focus());
    } else {
      const wasSuppressed = paletteSuppressedByModal.value;
      paletteSuppressedByModal.value = false;
      commandPaletteOpen.value = false;
      if (paletteLocked) {
        unlockBodyScroll();
        paletteLocked = false;
      }
      const shouldRestore = wasOpen && !suppressRestoreFocus && !wasSuppressed;
      suppressRestoreFocus = false;
      if (shouldRestore) restorePreviousFocus();
      else previousFocus = null;
    }
  },
  { immediate: true },
);

watch(managedModalCount, (count) => {
  if (count > 0 && props.open && !paletteSuppressedByModal.value) {
    suppressPaletteForModal();
    emit('update:open', false);
    emit('close');
  }
});

onBeforeUnmount(() => {
  clearTimers();
  if (paletteLocked) {
    unlockBodyScroll();
    paletteLocked = false;
  }
  commandPaletteOpen.value = false;
});

function closePalette() {
  emit('update:open', false);
  emit('close');
}

async function executeItem(item: PaletteItem | undefined) {
  if (!item) return;
  if (item.kind === 'action') {
    if (item.actionKey === 'theme' && item.theme) {
      session.setTheme(item.theme);
      closePalette();
      return;
    }
    suppressRestoreFocus = true;
    closePalette();
    if (item.path) await router.push(item.path);
    return;
  }
  suppressRestoreFocus = true;
  closePalette();
  if (item.kind === 'record' && item.ref) {
    await push(item.ref);
    return;
  }
  if (item.path) await router.push(item.path);
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closePalette();
    return;
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    activeIndex.value = moveSelection(activeIndex.value, 1, items.value.length);
    return;
  }
  if (event.key === 'ArrowUp') {
    event.preventDefault();
    activeIndex.value = moveSelection(activeIndex.value, -1, items.value.length);
    return;
  }
  if (event.key === 'Enter') {
    if ((event.target as HTMLElement | null)?.tagName === 'BUTTON') return;
    event.preventDefault();
    void executeItem(items.value[activeIndex.value]);
    return;
  }
  if (event.key === 'Tab') {
    const panel = panelRef.value;
    if (!panel) return;
    const focusables = getFocusable(panel);
    if (!focusables.length) {
      event.preventDefault();
      inputRef.value?.focus();
      return;
    }
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    const current = document.activeElement as HTMLElement | null;
    if (event.shiftKey && current === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && current === last) {
      event.preventDefault();
      first.focus();
    }
  }
}

const showEmpty = computed(() => Boolean(query.value.trim()) && !loading.value && items.value.length === 0 && !searchError.value);
</script>

<template>
  <Teleport to="body">
    <div v-if="open && !paletteSuppressedByModal && managedModalCount === 0" class="palette-overlay" data-testid="command-palette" @mousedown.self="closePalette" @keydown="onKeydown">
      <div ref="panelRef" role="dialog" aria-modal="true" aria-label="命令面板" class="palette-panel glass-surface">
        <div class="palette-input-row">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input
            ref="inputRef"
            v-model="query"
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-listbox"
            :aria-activedescendant="items[activeIndex] ? items[activeIndex].id : undefined"
            aria-autocomplete="list"
            aria-label="搜索记录或命令"
            placeholder="搜索记录或命令"
            autocomplete="off"
            autofocus
          />
          <kbd>Esc</kbd>
        </div>
        <UiSkeleton v-if="loading" :lines="1" height="4px" class="palette-loading" />
        <div id="command-palette-listbox" role="listbox" aria-label="命令与搜索结果" class="palette-list">
          <template v-for="(item, index) in items" :key="item.id">
            <div v-if="index === 0 || items[index - 1].group !== item.group" class="palette-group-label">{{ item.group }}</div>
            <div
              :id="item.id"
              role="option"
              :aria-selected="index === activeIndex"
              class="palette-option"
              :class="{ 'is-active': index === activeIndex }"
              @mouseenter="activeIndex = index"
              @click="executeItem(item)"
            >
              <span class="palette-option-label">{{ item.label }}</span>
              <span v-if="item.ref" class="palette-option-ref tabular">{{ item.ref }}</span>
            </div>
          </template>
          <UiEmptyState v-if="showEmpty" title="无匹配结果" compact />
          <p v-if="searchError" role="alert" class="ui-field-error palette-error">{{ searchError }}</p>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.palette-overlay {
  position: fixed;
  inset: 0;
  z-index: 1250;
  background-color: var(--overlay-backdrop);
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 14vh var(--space-6) var(--space-6);
}
.palette-panel {
  width: min(600px, 100%);
  max-height: 70vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--glass-strong);
}
.palette-input-row {
  display: flex;
  align-items: center;
  gap: var(--space-4);
  padding: var(--space-4) var(--space-6);
  border-bottom: 1px solid var(--line);
  color: var(--secondary);
}
.palette-input-row input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text);
  font-size: var(--fs-lg);
}
.palette-input-row input:focus-visible { outline: none; }
.palette-input-row kbd {
  font-size: var(--fs-xs);
  padding: var(--space-1) var(--space-3);
  border: 1px solid var(--line);
  border-radius: var(--radius-xs);
  color: var(--muted);
}
.palette-loading { padding: 0 var(--space-6); }
.palette-list { overflow-y: auto; padding: var(--space-3); }
.palette-group-label { padding: var(--space-2) var(--space-4); font-size: var(--fs-xs); color: var(--muted); }
.palette-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-sm);
  cursor: pointer;
  color: var(--text);
}
.palette-option.is-active { background-color: var(--accent-soft); color: var(--ink); }
.palette-option-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.palette-option-ref { font-size: var(--fs-xs); color: var(--muted); flex-shrink: 0; }
.palette-error { padding: var(--space-3) var(--space-4); margin: 0; }
</style>
