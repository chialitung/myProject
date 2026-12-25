<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useHomeBoardStore } from '../../stores/homeBoard';
import { trackWorkspaceRevision } from '../../api/modules';
import V1RecordEditor from '../home-v1/V1RecordEditor.vue';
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
const isOpen = computed(() => Boolean(entry.value));
const leaveTitle = ref('');
const conflictBusy = ref(false);
let conflictHandlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> } | null = null;
let openerElement: HTMLElement | null = null;
let loadSeq = 0;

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
  const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth;
  bodyScrollLockSaved = {
    overflow: body.style.overflow,
    paddingRight: body.style.paddingRight,
  };
  if (scrollbarWidth > 0) {
    const currentPadding = parseFloat(window.getComputedStyle(body).paddingRight) || 0;
    body.style.paddingRight = `${currentPadding + scrollbarWidth}px`;
  }
  body.style.overflow = 'hidden';
}

function unlockBodyScroll() {
  if (!bodyScrollLockSaved) return;
  const saved = bodyScrollLockSaved;
  bodyScrollLockSaved = null;
  document.body.style.overflow = saved.overflow;
  document.body.style.paddingRight = saved.paddingRight;
}

function closeImmediate(restoreFocus = true) {
  entry.value = null;
  editorRef = null;
  emit('update:open', false);
  if (restoreFocus) {
    const back = openerElement;
    openerElement = null;
    void nextTick(() => {
      if (back?.isConnected) back.focus({ preventScroll: true });
    });
  }
}

function requestClose() {
  if (!entry.value || document.querySelector('dialog[open]')) return;
  if (!editorRef?.isDirty()) {
    closeImmediate();
    return;
  }
  leaveTitle.value = kindLabel(entry.value.kind);
  leaveDlgRef.value?.showModal();
}

function onLeaveDiscard() {
  leaveDlgRef.value?.close();
  closeImmediate();
}

async function saveEntry(): Promise<boolean> {
  if (!editorRef) return false;
  return editorRef.save();
}

async function onLeaveSave() {
  const ok = await saveEntry();
  if (ok) {
    leaveDlgRef.value?.close();
    if (entry.value) closeImmediate();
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

function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.isComposing || (event as KeyboardEvent & { keyCode?: number }).keyCode === 229) return;
  if (!entry.value) return;
  if (document.querySelector('dialog[open]') || document.querySelector('.record-drawer')) return;
  event.preventDefault();
  requestClose();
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
  window.addEventListener('keydown', onKeydown);
  window.addEventListener('tm2:save', onTm2Save);
});

onBeforeUnmount(() => {
  loadSeq += 1;
  document.body.classList.remove('v1-home-body');
  unlockBodyScroll();
  window.removeEventListener('keydown', onKeydown);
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
      style="--ws-w: 560px"
      data-testid="v1-workspace"
    >
      <div class="ws-panel" style="--ws-w: 560px">
        <div id="ws-source" aria-label="来源列表"></div>
        <div id="ws-current">
          <div v-if="entry" :key="entry.uid" class="ws-page">
            <V1RecordEditor
              :ref="bindEditorRef"
              :kind="entry.kind"
              :record-id="null"
              :preset="{}"
              :active="true"
              @request-close="requestClose"
              @saved="onEditorSaved"
              @open-record="onEditorOpenRecord"
              @toast="showToast"
              @need-conflict="onNeedConflict"
            />
          </div>
        </div>
      </div>
    </div>

    <dialog ref="leaveDlgRef" class="board-dialog" id="leave-dialog" aria-labelledby="leave-dialog-title" @cancel.prevent="leaveDlgRef?.close()">
      <h2 id="leave-dialog-title">保存对『{{ leaveTitle }}』的修改？</h2>
      <p class="leave-summary">本次未保存：字段修改或关联修改</p>
      <div class="leave-actions">
        <button type="button" class="btn ghost" data-leave-stay @click="leaveDlgRef?.close()">继续编辑</button>
        <button type="button" class="btn" data-leave-discard data-testid="board-leave-discard" @click="onLeaveDiscard">放弃修改</button>
        <button type="button" class="btn primary" data-leave-save @click="onLeaveSave">保存并关闭</button>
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
