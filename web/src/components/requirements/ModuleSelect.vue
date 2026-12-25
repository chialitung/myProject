<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { autoUpdate, flip, offset, shift, useFloating } from '@floating-ui/vue';
import type { FutureModule } from '../../api/futureModules';
import { createFutureModule, deleteFutureModule, renameFutureModule } from '../../api/futureModules';

const props = withDefaults(
  defineProps<{
    modelValue?: number | null;
    formalModules: Array<{ id: number | string; name: string }>;
    futureModules?: FutureModule[];
    modelLabel?: string;
    placeholder?: string;
    id?: string;
    testid?: string;
    disabled?: boolean;
  }>(),
  {
    modelValue: null,
    futureModules: () => [],
    modelLabel: '',
    placeholder: '请选择模块',
    id: undefined,
    testid: 'req-module-select',
    disabled: false,
  },
);

const emit = defineEmits<{
  'update:modelValue': [value: number | null];
  changed: [];
}>();

const autoId = useId();
const triggerId = computed(() => props.id ?? `module-select-${autoId}`);
const listboxId = computed(() => `${triggerId.value}-listbox`);
const open = ref(false);
const busy = ref(false);
const menuError = ref('');
const newName = ref('');
const renamingId = ref<number | null>(null);
const renameDraft = ref('');
const confirmingDeleteId = ref<number | null>(null);
const highlightedIndex = ref(-1);
const triggerWidth = ref(0);
const rootRef = ref<HTMLElement | null>(null);
const triggerRef = ref<HTMLButtonElement | null>(null);
const menuRef = ref<HTMLElement | null>(null);

const { floatingStyles } = useFloating(triggerRef, menuRef, {
  placement: 'bottom-start',
  middleware: [offset(4), flip(), shift({ padding: 8 })],
  whileElementsMounted: autoUpdate,
});

const activeFutureModules = computed(() => (props.futureModules ?? []).filter((m) => !m.deleted));
const selectableValues = computed(() => [
  ...props.formalModules.map((m) => Number(m.id)),
  ...activeFutureModules.value.map((m) => m.id),
]);
const selectedName = computed(() => {
  if (props.modelValue == null) return '';
  const formal = props.formalModules.find((m) => Number(m.id) === Number(props.modelValue));
  if (formal) return formal.name;
  return props.futureModules?.find((m) => m.id === props.modelValue)?.name ?? '';
});
const displayLabel = computed(() => selectedName.value || props.modelLabel || props.placeholder);
const isPlaceholder = computed(() => !selectedName.value && !props.modelLabel);
const menuStyle = computed(() => ({
  ...floatingStyles.value,
  width: triggerWidth.value ? `${triggerWidth.value}px` : undefined,
}));

function moveHighlight(step: number) {
  const total = selectableValues.value.length;
  if (!total) return;
  if (highlightedIndex.value < 0 || highlightedIndex.value >= total) {
    highlightedIndex.value = step > 0 ? 0 : total - 1;
    return;
  }
  highlightedIndex.value = (highlightedIndex.value + step + total) % total;
}

function openMenu(initial?: 'first' | 'last') {
  if (props.disabled) return;
  const selectedIndex = selectableValues.value.findIndex((value) => value === props.modelValue);
  highlightedIndex.value = selectedIndex >= 0
    ? selectedIndex
    : initial === 'last'
      ? selectableValues.value.length - 1
      : selectableValues.value.length ? 0 : -1;
  menuError.value = '';
  triggerWidth.value = triggerRef.value?.getBoundingClientRect().width ?? 0;
  open.value = true;
}

function closeMenu(restoreFocus = false) {
  open.value = false;
  menuError.value = '';
  renamingId.value = null;
  confirmingDeleteId.value = null;
  if (restoreFocus) triggerRef.value?.focus();
}

function chooseOption(index: number) {
  const value = selectableValues.value[index];
  if (value === undefined) return;
  emit('update:modelValue', value);
  closeMenu(true);
}

function onTriggerKeydown(event: KeyboardEvent) {
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const step = event.key === 'ArrowDown' ? 1 : -1;
    if (!open.value) openMenu(step > 0 ? 'first' : 'last');
    else moveHighlight(step);
  } else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    if (!open.value) openMenu();
    else if (highlightedIndex.value >= 0) chooseOption(highlightedIndex.value);
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  } else if (event.key === 'Tab' && open.value) {
    closeMenu(false);
  }
}

function onMenuKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeMenu(true);
  }
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

async function submitCreate() {
  const name = newName.value.trim();
  if (!name || busy.value) return;
  busy.value = true;
  menuError.value = '';
  try {
    const res = await createFutureModule(name);
    const created = res.data;
    newName.value = '';
    emit('update:modelValue', created.id);
    emit('changed');
    closeMenu(true);
  } catch (err) {
    menuError.value = errorMessage(err, '新增未来模块失败，请重试');
  } finally {
    busy.value = false;
  }
}

function startRename(m: FutureModule) {
  if (busy.value) return;
  confirmingDeleteId.value = null;
  renamingId.value = m.id;
  renameDraft.value = m.name;
  menuError.value = '';
}

function cancelRename() {
  if (busy.value) return;
  renamingId.value = null;
  renameDraft.value = '';
}

async function submitRename(m: FutureModule) {
  const name = renameDraft.value.trim();
  if (!name || busy.value) return;
  busy.value = true;
  menuError.value = '';
  try {
    await renameFutureModule(m.id, name);
    renamingId.value = null;
    renameDraft.value = '';
    emit('changed');
  } catch (err) {
    menuError.value = errorMessage(err, '重命名未来模块失败，请重试');
  } finally {
    busy.value = false;
  }
}

function startDelete(id: number) {
  if (busy.value) return;
  renamingId.value = null;
  confirmingDeleteId.value = id;
  menuError.value = '';
}

async function confirmDelete(m: FutureModule) {
  if (busy.value) return;
  busy.value = true;
  menuError.value = '';
  try {
    await deleteFutureModule(m.id);
    confirmingDeleteId.value = null;
    if (props.modelValue === m.id) emit('update:modelValue', null);
    emit('changed');
  } catch (err) {
    menuError.value = errorMessage(err, '删除未来模块失败，请重试');
  } finally {
    busy.value = false;
  }
}

function onDocPointerdown(event: PointerEvent) {
  const target = event.target as Node | null;
  if (!target) return;
  if (!rootRef.value?.contains(target) && !menuRef.value?.contains(target)) closeMenu(false);
}

function onWindowKeydownCapture(event: KeyboardEvent) {
  if (event.key !== 'Escape') return;
  event.preventDefault();
  event.stopPropagation();
  closeMenu(true);
}

watch(open, (value) => {
  if (value) {
    document.addEventListener('pointerdown', onDocPointerdown, true);
    window.addEventListener('keydown', onWindowKeydownCapture, true);
  } else {
    document.removeEventListener('pointerdown', onDocPointerdown, true);
    window.removeEventListener('keydown', onWindowKeydownCapture, true);
  }
});

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointerdown, true);
  window.removeEventListener('keydown', onWindowKeydownCapture, true);
});

defineExpose({
  focus: () => triggerRef.value?.focus(),
});
</script>

<template>
  <div ref="rootRef" class="module-select">
    <button
      :id="triggerId"
      ref="triggerRef"
      type="button"
      class="module-select-trigger"
      :class="{ 'is-placeholder': isPlaceholder }"
      role="combobox"
      aria-haspopup="listbox"
      :aria-expanded="open"
      :aria-controls="listboxId"
      :disabled="disabled || undefined"
      :data-testid="testid"
      @click="open ? closeMenu() : openMenu()"
      @keydown="onTriggerKeydown"
    >
      <span class="module-select-value">{{ displayLabel }}</span>
      <span class="module-select-arrow" aria-hidden="true">▾</span>
    </button>
    <Teleport to="body">
      <div
        v-if="open"
        :id="listboxId"
        ref="menuRef"
        class="module-select-menu ui-select-menu"
        role="listbox"
        :aria-labelledby="triggerId"
        :style="menuStyle"
        @keydown="onMenuKeydown"
        @click.stop
      >
        <div class="module-select-group" role="group" aria-label="正式模块">
          <div class="module-select-group-title">正式模块</div>
          <div v-if="!formalModules.length" class="module-select-empty">暂无正式模块</div>
          <button
            v-for="(m, index) in formalModules"
            :key="m.id"
            type="button"
            class="module-select-option module-select-formal-option"
            :class="{ 'is-highlighted': highlightedIndex === index, 'is-selected': Number(m.id) === modelValue }"
            role="option"
            :aria-selected="Number(m.id) === modelValue"
            :data-testid="`${testid}-formal-option-${m.id}`"
            @mouseenter="highlightedIndex = index"
            @click="chooseOption(index)"
          >{{ m.name }}</button>
        </div>

        <div class="module-select-divider" role="separator"></div>

        <div class="module-select-group" role="group" aria-label="未来模块">
          <div class="module-select-group-title">未来模块</div>
          <div v-if="!activeFutureModules.length" class="module-select-empty">暂无未来模块</div>
          <div
            v-for="(m, futureIndex) in activeFutureModules"
            :key="m.id"
            class="module-select-future-row"
          >
            <template v-if="renamingId === m.id">
              <input
                v-model="renameDraft"
                type="text"
                class="module-select-input module-select-rename-input"
                :aria-label="`重命名 ${m.name}`"
                :data-testid="`${testid}-future-rename-input-${m.id}`"
                :disabled="busy"
                @keydown.enter.stop.prevent="submitRename(m)"
                @keydown.esc.stop.prevent="cancelRename"
              />
              <button
                type="button"
                class="module-select-mini module-select-mini-primary"
                :data-testid="`${testid}-future-rename-save-${m.id}`"
                :disabled="busy"
                @click="submitRename(m)"
              >保存</button>
              <button
                type="button"
                class="module-select-mini"
                :data-testid="`${testid}-future-rename-cancel-${m.id}`"
                :disabled="busy"
                @click="cancelRename"
              >取消</button>
            </template>
            <template v-else-if="confirmingDeleteId === m.id">
              <span class="module-select-confirm-label" title="已绑定需求保留原模块">{{ m.name }}</span>
              <button
                type="button"
                class="module-select-mini module-select-mini-danger"
                :aria-label="`确认删除未来模块 ${m.name}`"
                :data-testid="`${testid}-future-delete-confirm-${m.id}`"
                :disabled="busy"
                @click="confirmDelete(m)"
              >确认删除</button>
              <button
                type="button"
                class="module-select-mini"
                :data-testid="`${testid}-future-delete-cancel-${m.id}`"
                :disabled="busy"
                @click="confirmingDeleteId = null"
              >取消</button>
            </template>
            <template v-else>
              <button
                type="button"
                class="module-select-option module-select-future-option"
                :class="{
                  'is-highlighted': highlightedIndex === formalModules.length + futureIndex,
                  'is-selected': m.id === modelValue,
                }"
                role="option"
                :aria-selected="m.id === modelValue"
                :data-testid="`${testid}-future-option-${m.id}`"
                @mouseenter="highlightedIndex = formalModules.length + futureIndex"
                @click="chooseOption(formalModules.length + futureIndex)"
              >{{ m.name }}</button>
              <button
                type="button"
                class="module-select-mini"
                :aria-label="`重命名未来模块 ${m.name}`"
                :data-testid="`${testid}-future-rename-btn-${m.id}`"
                :disabled="busy"
                @click="startRename(m)"
              >改名</button>
              <button
                type="button"
                class="module-select-mini module-select-mini-text-danger"
                :aria-label="`删除未来模块 ${m.name}`"
                :data-testid="`${testid}-future-delete-btn-${m.id}`"
                :disabled="busy"
                @click="startDelete(m.id)"
              >删除</button>
            </template>
          </div>
          <div class="module-select-new">
            <input
              v-model="newName"
              type="text"
              class="module-select-input"
              placeholder="新增未来模块名称"
              aria-label="新增未来模块名称"
              :data-testid="`${testid}-future-new-input`"
              :disabled="busy"
              @keydown.enter.stop.prevent="submitCreate"
              @keydown.esc.stop.prevent="closeMenu(true)"
            />
            <button
              type="button"
              class="module-select-mini module-select-mini-primary module-select-new-btn"
              :data-testid="`${testid}-future-new-btn`"
              :disabled="busy"
              @click="submitCreate"
            >新增</button>
          </div>
        </div>
        <p v-if="menuError" class="module-select-error" role="alert">{{ menuError }}</p>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.module-select { width: 100%; min-width: 0; }
.module-select-trigger {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  min-height: 38px;
  padding: 8px 10px;
  border: 1px solid var(--theme-control, var(--line-strong));
  border-radius: var(--radius-sm);
  background: var(--card, var(--surface));
  color: var(--text);
  font: inherit;
  font-weight: 400;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
  transition: border-color var(--motion-fast, 120ms) var(--ease-standard, ease);
}
.module-select-trigger:hover:not(:disabled) { border-color: var(--primary); }
.module-select-trigger.is-placeholder .module-select-value { color: var(--muted, var(--secondary)); }
.module-select-value { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.module-select-arrow { flex: none; color: var(--muted, var(--secondary)); font-size: var(--fs-sm); }
.module-select-trigger:disabled { opacity: .55; cursor: not-allowed; }

.module-select-menu {
  z-index: calc(var(--z-dialog, 1200) + 20);
  box-sizing: border-box;
  min-width: 220px;
  max-width: calc(100vw - 16px);
  max-height: min(440px, calc(100dvh - 32px));
  overflow-y: auto;
  padding: var(--space-2);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background-color: var(--surface);
  color: var(--text);
  box-shadow: var(--shadow-pop);
}
.module-select-group { display: flex; flex-direction: column; gap: var(--space-1, 2px); }
.module-select-group-title { padding: var(--space-2); color: var(--muted, var(--secondary)); font-size: var(--fs-xs); font-weight: 600; line-height: 1.5; }
.module-select-divider { height: 1px; margin: var(--space-2) 0; background: var(--line); }
.module-select-empty { padding: var(--space-2); color: var(--muted, var(--secondary)); font-size: var(--fs-xs); }

.module-select-option {
  display: flex;
  align-items: center;
  box-sizing: border-box;
  min-height: 32px;
  padding: var(--space-2);
  border: 0;
  border-radius: var(--radius-xs);
  background: transparent;
  color: var(--text);
  font: inherit;
  font-size: var(--fs-md);
  font-weight: 400;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
}
.module-select-formal-option { width: 100%; }
.module-select-future-option { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.module-select-option:hover, .module-select-option.is-highlighted { background: var(--accent-soft); }
.module-select-option.is-selected { color: var(--primary); font-weight: 600; }

.module-select-future-row { display: flex; align-items: center; gap: var(--space-2); min-height: 34px; }
.module-select-new { display: flex; align-items: center; gap: var(--space-2); margin-top: var(--space-2); padding: 0 var(--space-1, 2px); }
.module-select-input {
  flex: 1;
  min-width: 0;
  min-height: 30px;
  box-sizing: border-box;
  padding: var(--space-1, 2px) var(--space-4);
  border: 1px solid var(--theme-control, var(--line-strong));
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-sm);
  line-height: 1.5;
}
.module-select-confirm-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text); font-size: var(--fs-sm); }

.module-select-mini {
  flex: none;
  min-height: 28px;
  padding: 0 var(--space-4);
  border: 1px solid var(--line);
  border-radius: var(--radius-xs);
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-xs);
  line-height: 1.4;
  cursor: pointer;
}
.module-select-mini:hover:not(:disabled) { border-color: var(--primary); }
.module-select-mini:disabled, .module-select-input:disabled { opacity: .55; cursor: not-allowed; }
.module-select-mini-primary { border-color: var(--primary); background: var(--primary); color: var(--on-primary); }
.module-select-mini-primary:hover:not(:disabled) { border-color: var(--primary-hover); background: var(--primary-hover); }
.module-select-mini-danger { border-color: var(--danger); background: var(--danger); color: var(--on-danger); }
.module-select-mini-text-danger { color: var(--danger); }
.module-select-new-btn { min-height: 30px; }

.module-select button:focus-visible, .module-select-input:focus-visible, .module-select-trigger:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 1px;
}
.module-select-menu button:focus-visible, .module-select-menu input:focus-visible {
  outline: 2px solid var(--focus-ring);
  outline-offset: 1px;
}
.module-select-error { margin: var(--space-2) 0 0; padding: 0 var(--space-2); color: var(--danger); font-size: var(--fs-xs); line-height: 1.5; overflow-wrap: anywhere; }

@media (prefers-reduced-motion: reduce) {
  .module-select-trigger, .module-select-menu { transition: none; animation: none; }
}
</style>
