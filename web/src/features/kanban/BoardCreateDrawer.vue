<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { trackWorkspaceRevision } from '../../api/modules';
import V1RecordEditor from '../home-v1/V1RecordEditor.vue';
import { UiCloseButton } from '../../components/ui';
import { lockBodyScroll as lockSharedScroll, unlockBodyScroll as unlockSharedScroll } from '../../components/ui/shared';
import type { RecordKind } from '../../api/types';

interface EditorHandle {
  isDirty: () => boolean;
  save: () => Promise<boolean>;
}

const props = defineProps<{
  open: boolean;
  kind: RecordKind;
  nonce: number;
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  saved: [payload: { kind: RecordKind; id: number; isNew: boolean }];
  'open-record': [kind: RecordKind, id: number];
  close: [];
}>();

const store = useHomeBoardStore();
const wsRef = ref<HTMLElement | null>(null);
const leaveDlgRef = ref<HTMLDialogElement | null>(null);
const conflictDlgRef = ref<HTMLDialogElement | null>(null);

let editorRef: EditorHandle | null = null;
function bindEditorRef(el: unknown) {
  editorRef = (el as EditorHandle | null) ?? null;
}

const entry = ref<{ uid: string; kind: RecordKind; label: string } | null>(null);
const saveBusy = ref(false);
const leaveSaveBusy = ref(false);
const leaveError = ref('');
const createTitle = computed(() => (entry.value ? `新建${entry.value.label}` : '新建记录'));
const saveButtonId = computed(() => `${entry.value?.kind === 'risk' ? 'rk' : entry.value?.kind === 'agenda' ? 'ag' : 'tk'}-save`);
const saveLabel = computed(() => `创建${entry.value?.label ?? '记录'}`);
const isOpen = computed(() => Boolean(entry.value));
const leaveTitle = ref('');
const conflictBusy = ref(false);
let conflictHandlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> } | null = null;
let openerElement: HTMLElement | null = null;
let loadSeq = 0;
let closeNotified = false;

const toastText = ref('');
const toastErr = ref(false);
const toastVisible = ref(false);
let toastTimer: ReturnType<typeof setTimeout> | null = null;

function showToast(msg: string, isErr = false) {
  toastText.value = msg;
  toastErr.value = Boolean(isErr);
  toastVisible.value = true;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastVisible.value = false; }, 2800);
}

function kindLabel(kind: RecordKind) {
  return kind === 'task' ? '工作项' : kind === 'risk' ? '风险项' : '事项';
}

let bodyScrollLockSaved: { overflow: string; paddingRight: string } | null = null;

function lockBodyScroll() {
  if (bodyScrollLockSaved) return;
  const body = document.body;
  bodyScrollLockSaved = {
    overflow: body.style.overflow,
    paddingRight: body.style.paddingRight,
  };
  const bodyWidthBefore = body.getBoundingClientRect().width;
  lockSharedScroll();
  const bodyWidthAfter = body.getBoundingClientRect().width;
  const widthDelta = bodyWidthAfter - bodyWidthBefore;
  if (widthDelta > 0) {
    const currentPadding = parseFloat(window.getComputedStyle(body).paddingRight) || 0;
    body.style.paddingRight = `${currentPadding + widthDelta}px`;
  }
}

function unlockBodyScroll() {
  if (!bodyScrollLockSaved) return;
  const saved = bodyScrollLockSaved;
  bodyScrollLockSaved = null;
  unlockSharedScroll();
  document.body.style.paddingRight = saved.paddingRight;
}

function restoreAfterClose(back: HTMLElement | null) {
  const target = back && back.isConnected && !back.closest('[inert]')
    ? back
    : document.querySelector<HTMLElement>('[data-testid="kanban-new-btn"]') ?? document.querySelector<HTMLElement>('main');
  if (!target) return;
  if (!target.matches('a, button, input, select, textarea') && target.tabIndex < 0 && !target.hasAttribute('tabindex')) {
    target.setAttribute('tabindex', '-1');
  }
  target.focus({ preventScroll: true });
}

function closeImmediate(restoreFocus = true) {
  if (!entry.value) return;
  entry.value = null;
  editorRef = null;
  emit('update:open', false);
  const back = restoreFocus ? openerElement : null;
  openerElement = null;
  const shouldNotify = !closeNotified;
  closeNotified = true;
  void nextTick(() => {
    if (shouldNotify) emit('close');
    restoreAfterClose(back);
  });
}

function requestClose() {
  if (!entry.value || document.querySelector('dialog[open]')) return;
  if (!editorRef?.isDirty()) {
    closeImmediate();
    return;
  }
  leaveTitle.value = kindLabel(entry.value.kind);
  leaveError.value = '';
  if (!leaveDlgRef.value?.open) leaveDlgRef.value?.showModal();
}

function onLeaveDiscard() {
  leaveDlgRef.value?.close();
  closeImmediate();
}

function onLeaveStay() {
  leaveDlgRef.value?.close();
  void nextTick(() => {
    wsRef.value?.querySelector<HTMLElement>('[aria-invalid="true"], #tk-title, #rk-title, #ag-title')?.focus({ preventScroll: true });
  });
}

async function saveEntry(): Promise<boolean> {
  if (!editorRef) return false;
  return editorRef.save();
}

async function onFooterSave() {
  if (saveBusy.value) return;
  saveBusy.value = true;
  try {
    await saveEntry();
  } finally {
    saveBusy.value = false;
  }
}

async function onLeaveSave() {
  if (leaveSaveBusy.value) return;
  leaveSaveBusy.value = true;
  leaveError.value = '';
  try {
    const ok = await saveEntry();
    if (ok) {
      leaveDlgRef.value?.close();
      if (entry.value) closeImmediate();
    } else {
      leaveError.value = '保存失败，草稿已保留在抽屉中。请修正错误后重试，或选择继续编辑。';
    }
  } finally {
    leaveSaveBusy.value = false;
  }
}

function onEditorSaved(payload: { kind: RecordKind; id: number; isNew: boolean }) {
  trackWorkspaceRevision(store.revision);
  leaveDlgRef.value?.close();
  closeImmediate();
  emit('saved', payload);
}

function onNeedConflict(handlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> }) {
  conflictHandlers = handlers;
  conflictDlgRef.value?.showModal();
}

async function onConflictKeepMine() {
  if (!conflictHandlers || conflictBusy.value) return;
  conflictBusy.value = true;
  try {
    const ok = await conflictHandlers.reloadMine();
    if (ok) conflictDlgRef.value?.close();
  } finally {
    conflictBusy.value = false;
  }
}

async function onConflictTakeLatest() {
  if (!conflictHandlers || conflictBusy.value) return;
  conflictBusy.value = true;
  try {
    await conflictHandlers.latestMine();
    conflictDlgRef.value?.close();
  } finally {
    conflictBusy.value = false;
  }
}

function onEditorOpenRecord(kind: RecordKind, id: number) {
  emit('open-record', kind, id);
}

function hasBlockingOverlay(): boolean {
  if (document.querySelector('dialog[open]') || document.querySelector('.record-drawer')) return true;
  for (const sel of ['.ui-overlay', '.ui-dialog-panel', '.ui-drawer-root', '.module-select-menu']) {
    for (const el of Array.from(document.querySelectorAll<HTMLElement>(sel))) {
      if (!el.closest('#workspace') && el.getClientRects().length > 0) return true;
    }
  }
  return false;
}

function drawerFocusables(): HTMLElement[] {
  const root = wsRef.value;
  if (!root) return [];
  return Array.from(root.querySelectorAll<HTMLElement>(
    'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), [contenteditable="true"]',
  )).filter((el) => el.getClientRects().length > 0 && !el.closest('[inert]'));
}

function onKeydown(event: KeyboardEvent) {
  if (!entry.value) return;
  if (event.key === 'Escape') {
    if (event.isComposing || (event as KeyboardEvent & { keyCode?: number }).keyCode === 229) return;
    if (hasBlockingOverlay()) return;
    event.preventDefault();
    event.stopPropagation();
    requestClose();
    return;
  }
  if (event.key !== 'Tab' || event.defaultPrevented || hasBlockingOverlay()) return;
  const focusables = drawerFocusables();
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement as HTMLElement | null;
  if (event.shiftKey && (active === first || !wsRef.value?.contains(active))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (active === last || !wsRef.value?.contains(active))) {
    event.preventDefault();
    first.focus();
  }
}

function onTm2Save() {
  if (!entry.value || document.querySelector('dialog[open]')) return;
  void saveEntry();
}

watch(isOpen, (open) => {
  document.body.classList.toggle('v1-home-body', open);
  if (open) lockBodyScroll();
  else unlockBodyScroll();
});

watch(
  () => [props.open, props.nonce] as const,
  async ([open]) => {
    if (!open) {
      if (entry.value) closeImmediate();
      return;
    }
    const seq = ++loadSeq;
    await store.load();
    if (seq !== loadSeq || !props.open) return;
    if (!entry.value) openerElement = document.activeElement as HTMLElement | null;
    closeNotified = false;
    leaveError.value = '';
    entry.value = {
      uid: `${Date.now().toString(36)}-${seq}`,
      kind: props.kind,
      label: kindLabel(props.kind),
    };
    await nextTick();
    wsRef.value?.querySelector<HTMLElement>('#tk-title, #rk-title, #ag-title')?.focus({ preventScroll: true });
  },
  { immediate: true },
);

onMounted(() => {
  document.addEventListener('keydown', onKeydown);
  window.addEventListener('tm2:save', onTm2Save);
});

onBeforeUnmount(() => {
  loadSeq += 1;
  document.body.classList.remove('v1-home-body');
  unlockBodyScroll();
  document.removeEventListener('keydown', onKeydown);
  window.removeEventListener('tm2:save', onTm2Save);
  if (toastTimer) clearTimeout(toastTimer);
});
</script>

<template>
  <Teleport to="body">
    <div class="drawer-mask" id="board-editor-mask" :class="{ show: isOpen }" @click="requestClose"></div>
    <div
      id="workspace"
      ref="wsRef"
      role="dialog"
      aria-modal="true"
      aria-labelledby="ws-title"
      :hidden="!isOpen"
      :class="{ open: isOpen }"
      class="board-create-drawer"
      data-testid="v1-workspace"
    >
      <header class="ui-drawer-header board-create-header">
        <UiCloseButton label="关闭" class="board-create-close" @click="requestClose" />
        <h2 id="ws-title" class="ui-drawer-title">{{ createTitle }}</h2>
      </header>
      <div class="ui-drawer-body board-create-body">
        <div v-if="entry" :key="entry.uid" class="ws-page">
          <V1RecordEditor
            :ref="bindEditorRef"
            :kind="entry.kind"
            :record-id="null"
            :preset="{}"
            :active="true"
            :external-chrome="true"
            @request-close="requestClose"
            @saved="onEditorSaved"
            @open-record="onEditorOpenRecord"
            @toast="showToast"
            @need-conflict="onNeedConflict"
          />
        </div>
      </div>
      <footer class="ui-drawer-footer board-create-footer">
        <button type="button" class="btn ghost" data-form-back @click="requestClose">取消</button>
        <button
          type="button"
          class="btn primary"
          :id="saveButtonId"
          data-ws-save
          data-testid="form-save-btn"
          :disabled="saveBusy"
          @click="onFooterSave"
        >{{ saveBusy ? '保存中…' : saveLabel }}</button>
      </footer>
    </div>

    <dialog ref="leaveDlgRef" class="board-dialog" id="leave-dialog" aria-labelledby="leave-dialog-title" @cancel.prevent="onLeaveStay">
      <h2 id="leave-dialog-title">保存对『{{ leaveTitle }}』的修改？</h2>
      <p class="leave-summary">本次未保存：字段修改或关联修改</p>
      <p v-if="leaveError" class="ui-field-error leave-error" role="alert" data-testid="leave-save-error">{{ leaveError }}</p>
      <div class="leave-actions">
        <button type="button" class="btn ghost" data-leave-stay data-dirty-action="stay" :disabled="leaveSaveBusy" @click="onLeaveStay">继续编辑</button>
        <button type="button" class="btn" data-leave-discard data-dirty-action="discard" data-testid="board-leave-discard" :disabled="leaveSaveBusy" @click="onLeaveDiscard">放弃修改</button>
        <button type="button" class="btn primary" data-leave-save data-dirty-action="save" :disabled="leaveSaveBusy" @click="onLeaveSave">{{ leaveSaveBusy ? '保存中…' : '保存并关闭' }}</button>
      </div>
    </dialog>

    <dialog ref="conflictDlgRef" class="board-dialog" id="board-conflict-dialog" aria-labelledby="board-conflict-title" data-testid="board-conflict-dialog" @cancel.prevent="conflictDlgRef?.close()">
      <header class="dr-head"><h2 id="board-conflict-title">数据已被他人修改</h2><button type="button" class="dr-x" aria-label="关闭" @click="conflictDlgRef?.close()">×</button></header>
      <p class="leave-summary">当前记录在工作区已有更新，为避免覆盖他人修改，请选择处理方式。你的未保存内容仍保留在当前表单中。</p>
      <div class="leave-actions">
        <button type="button" class="btn ghost" @click="conflictDlgRef?.close()">继续编辑</button>
        <button type="button" class="btn" data-testid="board-conflict-take-latest" :disabled="conflictBusy" @click="onConflictTakeLatest">放弃修改并查看最新</button>
        <button type="button" class="btn primary" data-testid="board-conflict-keep-mine" :disabled="conflictBusy" @click="onConflictKeepMine">{{ conflictBusy ? '正在处理…' : '保留我的修改重新加载最新版本后重试' }}</button>
      </div>
    </dialog>

    <div class="toast" id="board-v1-toast" :class="{ show: toastVisible, err: toastErr }" role="status" aria-live="polite">{{ toastText }}</div>
  </Teleport>
</template>

<style scoped>
#board-editor-mask { z-index: calc(var(--z-drawer, 1100) - 1); }
.leave-error { margin: 10px 0 0; }
#workspace.board-create-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  left: auto;
  z-index: var(--z-drawer, 1100);
  display: flex;
  flex-direction: column;
  justify-content: flex-start;
  width: 560px;
  max-width: 100vw;
  height: 100dvh;
  background: var(--theme-glass-strong);
  border-radius: 0;
  box-shadow: var(--theme-shadow-drawer);
  overflow: hidden;
  pointer-events: auto;
  opacity: 1;
  transform: none;
  transition: none;
}

#workspace.board-create-drawer.open {
  animation: board-create-drawer-in 200ms var(--ease-enter);
}

.board-create-header {
  flex: none;
}

.board-create-body {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 0;
  padding: 0;
  overflow: hidden;
}

#workspace.board-create-drawer .board-create-body .ws-page {
  flex: 1 1 auto;
  min-height: 0;
  width: 100%;
}

#workspace.board-create-drawer .board-create-body :deep(.drawer-inner) {
  flex: 1 1 auto;
  min-height: 0;
  height: 100%;
}

#workspace.board-create-drawer .board-create-body :deep(.dr-scroll) {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 24px 24px;
}

.board-create-footer {
  flex: none;
}

@keyframes board-create-drawer-in {
  from { opacity: 0; transform: translateX(16px); }
  to { opacity: 1; transform: translateX(0); }
}

@media (prefers-reduced-motion: reduce) {
  #workspace.board-create-drawer.open { animation: none; }
}

html.reduce-motion #workspace.board-create-drawer.open {
  animation: none;
}
</style>
