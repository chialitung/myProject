<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue';

const props = withDefaults(
  defineProps<{
    closeDelayMs?: number;
  }>(),
  { closeDelayMs: 200 },
);

const open = ref(false);
const pinned = ref(false);
const pointerInside = ref(false);
const groupRef = ref<HTMLElement | null>(null);
const triggerBtnRef = ref<HTMLButtonElement | null>(null);
let closeTimer: ReturnType<typeof setTimeout> | null = null;

function cancelClose() {
  if (closeTimer !== null) {
    clearTimeout(closeTimer);
    closeTimer = null;
  }
}

function closeMenu() {
  cancelClose();
  open.value = false;
  pinned.value = false;
  pointerInside.value = false;
}

function onEnter() {
  pointerInside.value = true;
  cancelClose();
  open.value = true;
}

function onLeave() {
  pointerInside.value = false;
  cancelClose();
  if (props.closeDelayMs <= 0) {
    if (!pinned.value) open.value = false;
    return;
  }
  closeTimer = setTimeout(() => {
    closeTimer = null;
    if (!pinned.value && !pointerInside.value) {
      open.value = false;
    }
  }, props.closeDelayMs);
}

function onTriggerClick() {
  cancelClose();
  if (open.value && pinned.value) {
    closeMenu();
  } else {
    open.value = true;
    pinned.value = true;
  }
}

function onLinkClick() {
  closeMenu();
}

function onFocusout(event: FocusEvent) {
  const next = event.relatedTarget as Node | null;
  if (!next || groupRef.value?.contains(next)) return;
  closeMenu();
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && open.value) {
    event.preventDefault();
    event.stopPropagation();
    closeMenu();
    triggerBtnRef.value?.focus();
    return;
  }
  if (event.key === 'ArrowDown' && event.target === triggerBtnRef.value) {
    event.preventDefault();
    open.value = true;
    void nextTick(() => {
      groupRef.value?.querySelector<HTMLElement>('.doc-mgmt-item')?.focus();
    });
  }
}

function onDocPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (open.value && target && groupRef.value && !groupRef.value.contains(target)) {
    closeMenu();
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocPointerdown, true);
});

onBeforeUnmount(() => {
  cancelClose();
  document.removeEventListener('pointerdown', onDocPointerdown, true);
});
</script>

<template>
  <div
    ref="groupRef"
    class="action-group doc-mgmt-group"
    data-testid="doc-management"
    @mouseenter="onEnter"
    @mouseleave="onLeave"
    @focusout="onFocusout"
    @keydown="onKeydown"
  >
    <button
      id="doc-management-trigger"
      ref="triggerBtnRef"
      class="action-toggle doc-mgmt-trigger"
      type="button"
      aria-haspopup="menu"
      aria-controls="doc-management-menu"
      :aria-expanded="open ? 'true' : 'false'"
      data-testid="doc-management-trigger"
      @click="onTriggerClick"
    >
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" /></svg>
      <span>文档管理</span>
    </button>
    <div
      v-if="open"
      id="doc-management-menu"
      class="action-panel doc-mgmt-panel"
      role="menu"
      aria-label="文档管理子菜单"
      data-testid="doc-management-menu"
      @click.stop
    >
      <RouterLink id="ai-material" class="doc-mgmt-item" to="/ai/material" role="menuitem" data-testid="doc-menu-import" @click="onLinkClick">
        <span class="doc-item-label">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4m0 0L8 8m4-4 4 4M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" /></svg>
          <span>资料导入</span>
        </span>
      </RouterLink>
      <RouterLink id="archive-warehouse-link" class="doc-mgmt-item" to="/library" role="menuitem" data-testid="doc-menu-archive" @click="onLinkClick">
        <span class="doc-item-label">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v4H4zM5 9h14v10H5zM10 12h4" /></svg>
          <span>档案仓库</span>
        </span>
      </RouterLink>
      <RouterLink id="meeting-link" class="doc-mgmt-item" to="/meetings" role="menuitem" data-testid="doc-menu-meetings" @click="onLinkClick">
        <span class="doc-item-label">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M9 22h6" /></svg>
          <span>会议记录</span>
        </span>
      </RouterLink>
    </div>
  </div>
</template>

<style scoped>
.doc-mgmt-group { position: relative; }
.doc-mgmt-trigger { width: 100%; }
.doc-mgmt-panel {
  min-width: max(100%, 164px);
  overflow: visible;
  white-space: nowrap;
}
.doc-mgmt-panel > .doc-mgmt-item {
  justify-content: flex-start;
  gap: 8px;
  min-height: 32px;
  padding: 6px 10px;
  color: var(--text);
  text-decoration: none;
  border-radius: var(--radius-sm, 6px);
}
.doc-mgmt-panel > .doc-mgmt-item svg {
  width: 16px;
  height: 16px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.7;
  stroke-linecap: round;
  stroke-linejoin: round;
  color: var(--primary);
}
.doc-item-label { display: inline-flex; align-items: center; gap: 8px; }
.doc-mgmt-panel > .doc-mgmt-item:focus-visible {
  outline: 2px solid var(--focus-ring, var(--primary));
  outline-offset: -2px;
  background: var(--tint);
  color: var(--primary);
}
</style>
