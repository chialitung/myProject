<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { UiButton, UiDialog, UiInput } from '../../components/ui';

const props = defineProps<{ open: boolean }>();
const emit = defineEmits<{
  'update:open': [value: boolean];
  search: [query: string];
}>();

const keyword = ref('');
const errorMsg = ref('');
let focusTimer: ReturnType<typeof setTimeout> | null = null;

function clearFocusTimer() {
  if (focusTimer !== null) {
    clearTimeout(focusTimer);
    focusTimer = null;
  }
}

function focusInput(force = true) {
  const input = document.getElementById('home-fuzzy-search-input') as HTMLInputElement | null;
  if (!input || !props.open) return;
  const active = document.activeElement as HTMLElement | null;
  if (!force && active) {
    const canMoveFromDefault = active === document.body || active.classList.contains('ui-dialog-panel') || active.classList.contains('ui-close-btn');
    if (!canMoveFromDefault && input !== active) return;
  }
  input.focus();
  if (keyword.value && input !== active) input.select();
}

function onDialogOpenChange(val: boolean) {
  if (!val) {
    errorMsg.value = '';
    clearFocusTimer();
  }
  emit('update:open', val);
}

function submitSearch() {
  const q = keyword.value.trim();
  if (!q) {
    errorMsg.value = '请输入要搜索的内容';
    focusInput();
    return;
  }
  errorMsg.value = '';
  emit('search', q);
  emit('update:open', false);
}

function clearKeyword() {
  keyword.value = '';
  errorMsg.value = '';
  focusInput();
}

watch(keyword, () => {
  if (errorMsg.value) errorMsg.value = '';
});

watch(() => props.open, (isOpen) => {
  clearFocusTimer();
  if (isOpen) {
    errorMsg.value = '';
    void nextTick(() => {
      focusInput(false);
      focusTimer = setTimeout(() => {
        focusTimer = null;
        focusInput(false);
      }, 160);
    });
  }
});

onBeforeUnmount(clearFocusTimer);
</script>

<template>
  <UiDialog :open="open" title="搜索" size="md" @update:open="onDialogOpenChange">
    <template #header="{ titleId }">
      <h2 :id="titleId" class="home-search-sr-only">搜索</h2>
    </template>
    <form class="home-search-form" data-testid="home-search-form" novalidate @submit.prevent="submitSearch">
      <div class="home-search-bar" :class="{ 'is-error': Boolean(errorMsg) }">
        <svg class="home-search-icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true">
          <circle cx="10.75" cy="10.75" r="6.75" />
          <path d="m15.75 15.75 4.5 4.5" />
        </svg>
        <UiInput
          id="home-fuzzy-search-input"
          v-model="keyword"
          class="home-search-field"
          type="search"
          placeholder="搜索原文、资料名称或项目记录…"
          autocomplete="off"
          :error="errorMsg"
          data-testid="home-search-input"
        />
        <span v-if="!keyword" class="home-search-ph" aria-hidden="true">搜索原文、资料名称或项目记录…</span>
        <button
          v-if="keyword"
          type="button"
          class="home-search-clear"
          aria-label="清空搜索内容"
          @click="clearKeyword"
        >
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true">
            <path d="m3 3 6 6M9 3 3 9" />
          </svg>
        </button>
        <UiButton type="submit" variant="primary" class="home-search-submit" data-testid="home-search-submit">搜索</UiButton>
      </div>
    </form>
  </UiDialog>
</template>

<style>
.ui-overlay:has(.home-search-form) {
  align-items: flex-start;
  justify-content: center;
  padding: clamp(60px, 13vh, 132px) 16px 24px;
}

.ui-dialog-panel:has(.home-search-form) {
  --home-search-elevation: 0 10px 28px rgba(15, 23, 30, 0.09), 0 2px 6px rgba(15, 23, 30, 0.03);
  box-sizing: border-box;
  width: calc(560px + 4cm);
  border-radius: var(--radius-lg);
  border: 1px solid var(--line-strong);
  background-color: rgba(var(--glass-rgb), var(--mat-dialog-opacity, 72%));
  background-image: linear-gradient(color-mix(in srgb, var(--surface) 40%, transparent), color-mix(in srgb, var(--surface) 40%, transparent));
  -webkit-backdrop-filter: blur(var(--mat-dialog-blur, 32px)) saturate(1.8);
  backdrop-filter: blur(var(--mat-dialog-blur, 32px)) saturate(1.8);
  box-shadow: var(--home-search-elevation);
}

:root[data-theme$="-dark"] .ui-dialog-panel:has(.home-search-form) {
  --home-search-elevation: 0 12px 30px rgba(0, 0, 0, 0.22);
}

.ui-dialog-panel:has(.home-search-form):focus-within {
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--focus-ring) 16%, transparent), var(--home-search-elevation);
}

.ui-dialog-panel:has(.home-search-form) .ui-dialog-header {
  min-height: 0;
  height: 0;
  padding: 0;
  border-bottom: 0;
  overflow: hidden;
}

.ui-dialog-panel:has(.home-search-form) .ui-dialog-body {
  padding: 0;
  background-color: transparent;
  background-image: none;
  overflow: visible;
}

.home-search-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

.home-search-form {
  display: flex;
  flex-direction: column;
}

.home-search-bar {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr) auto auto;
  align-items: center;
  column-gap: 10px;
  padding: 8px 16px;
}

.home-search-icon {
  grid-column: 1;
  grid-row: 1;
  justify-self: center;
  color: var(--secondary);
  transition: color var(--motion-fast, 150ms) var(--ease-standard, ease);
}

.ui-dialog-panel:has(.home-search-form) .home-search-bar:focus-within .home-search-icon {
  color: var(--primary);
}

.home-search-field {
  display: contents;
}

.home-search-form .ui-field-loading {
  grid-column: 2;
  grid-row: 1;
  min-width: 0;
  display: flex;
  align-items: center;
}

.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input,
.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input:hover,
.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input:active {
  width: 100%;
  height: 40px;
  min-height: 40px;
  padding: 0;
  border: 0;
  border-radius: 0;
  background-color: transparent;
  background-image: none;
  box-shadow: none;
  color: var(--text);
  font-size: var(--fs-xl);
  line-height: 40px;
  font-weight: 400;
  letter-spacing: -0.01em;
  caret-color: var(--primary);
}

body.v1-home-page .ui-dialog-panel .home-search-field input.ui-input:focus-visible {
  outline: none !important;
  border-color: transparent;
  background-color: transparent;
}

.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input::placeholder {
  color: transparent !important;
  opacity: 1;
}

.home-search-ph {
  grid-column: 2;
  grid-row: 1;
  align-self: center;
  justify-self: stretch;
  font-size: calc(20px - 4pt);
  line-height: 20px;
  letter-spacing: 0;
  color: var(--secondary);
  pointer-events: none;
  user-select: none;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transform: translateY(0.75px);
}

.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input::selection {
  background-color: color-mix(in srgb, var(--primary) 24%, transparent);
  color: var(--text);
}

.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input::-webkit-search-decoration,
.ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input::-webkit-search-cancel-button {
  -webkit-appearance: none;
  appearance: none;
  display: none;
}

.home-search-form .home-search-bar.is-error .home-search-icon {
  color: var(--danger);
}

.home-search-clear {
  grid-column: 3;
  grid-row: 1;
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background-color: color-mix(in srgb, var(--secondary) 16%, transparent);
  color: var(--secondary);
  cursor: pointer;
  transition: background-color var(--motion-fast, 150ms) ease, color var(--motion-fast, 150ms) ease;
}

.home-search-clear:hover {
  background-color: color-mix(in srgb, var(--secondary) 26%, transparent);
  color: var(--text);
}

.home-search-form .ui-btn.home-search-submit {
  grid-column: 4;
  grid-row: 1;
  height: 34px;
  min-height: 34px;
  padding: 0 20px;
  border: 1px solid var(--primary);
  border-radius: var(--radius-pill);
  background-color: var(--primary);
  color: var(--on-primary);
  font-size: var(--fs-md);
  font-weight: 600;
  box-shadow: none;
  transition: background-color var(--motion-fast, 150ms) ease, border-color var(--motion-fast, 150ms) ease, transform 120ms ease;
}

.home-search-form .ui-btn.home-search-submit:hover:not(:disabled) {
  background-color: var(--primary-hover);
  border-color: var(--primary-hover);
  color: var(--on-primary);
}

.home-search-form .ui-btn.home-search-submit:active:not(:disabled) {
  transform: scale(0.97);
  background-color: var(--primary-hover);
  border-color: var(--primary-hover);
}

.home-search-form .ui-field-error {
  grid-column: 2 / -1;
  grid-row: 2;
  justify-self: start;
  margin: 0 0 8px;
  padding: 0;
  background: transparent;
  color: var(--danger);
  font-size: var(--fs-xs);
  font-weight: 500;
  line-height: 18px;
}

.ui-dialog-enter-from .ui-dialog-panel:has(.home-search-form),
.ui-dialog-leave-to .ui-dialog-panel:has(.home-search-form) {
  transform: translateY(-8px) scale(0.985);
}

@media (prefers-reduced-transparency: reduce), (forced-colors: active) {
  .ui-dialog-panel:has(.home-search-form) {
    background-color: var(--surface);
    background-image: none;
  }
}

@media (prefers-contrast: more) {
  .ui-dialog-panel:has(.home-search-form),
  .ui-dialog-panel:has(.home-search-form):focus-within {
    box-shadow: none;
  }
  body.v1-home-page .ui-dialog-panel .home-search-field input.ui-input:focus-visible {
    outline: 2px solid var(--focus-ring) !important;
    outline-offset: 2px;
    border-radius: var(--radius-xs);
  }
}

@media (forced-colors: active) {
  .ui-dialog-panel:has(.home-search-form) {
    background-color: Canvas;
    color: CanvasText;
    border: 1px solid CanvasText;
    box-shadow: none;
  }
  .home-search-icon,
  .home-search-clear {
    color: ButtonText;
    background-color: Canvas;
  }
  .ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input,
  .ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input:hover,
  .ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input:active {
    color: CanvasText;
    background-color: Canvas;
    caret-color: CanvasText;
  }
  body.v1-home-page .ui-dialog-panel .home-search-field input.ui-input:focus-visible {
    outline: 2px solid Highlight !important;
    outline-offset: 2px;
    border-radius: 4px;
  }
  .ui-dialog-panel:has(.home-search-form) .home-search-field input.ui-input::placeholder {
    color: transparent !important;
  }
  .home-search-ph {
    color: GrayText;
  }
  .ui-dialog-panel:has(.home-search-form) .home-search-submit.ui-btn {
    background-color: ButtonFace;
    color: ButtonText;
    border: 1px solid ButtonText;
    box-shadow: none;
  }
  .home-search-form .ui-field-error {
    background: transparent;
    color: CanvasText;
  }
}
</style>
