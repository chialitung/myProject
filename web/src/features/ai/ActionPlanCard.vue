<script setup lang="ts">
import { ref, watch } from 'vue';
import type { ActionPlan, CopilotApplyResponse } from '../../api/ai';
import { UiBadge, UiButton } from '../../components/ui';
import {
  actionKindLabel,
  applyStatusLabel,
  buildPlanOverrides,
  defaultActionPlanSelection,
  isEditableDiffField,
  precheckStatusLabel,
} from './actionPlanLogic';

const props = defineProps<{
  plan: ActionPlan;
  applying?: boolean;
  applyResult?: CopilotApplyResponse | null;
  undoAvailable?: boolean;
  undoing?: boolean;
  undoMessage?: string;
}>();

const emit = defineEmits<{
  apply: [selectedIds: string[], overrides: Record<string, Record<string, unknown>>];
  undo: [];
}>();

const selected = ref<string[]>([]);
const editingPid = ref<string | null>(null);
const editDrafts = ref<Record<string, string>>({});
const itemEdits = ref<Record<string, Record<string, string>>>({});

watch(
  () => props.plan.plan_id,
  () => {
    selected.value = defaultActionPlanSelection(props.plan.items);
    editingPid.value = null;
    editDrafts.value = {};
    itemEdits.value = {};
  },
  { immediate: true },
);

function toggleItem(pid: string, checked: boolean) {
  if (checked) {
    if (!selected.value.includes(pid)) selected.value = [...selected.value, pid];
  } else {
    selected.value = selected.value.filter((id) => id !== pid);
  }
}

function toggleEdit(pid: string) {
  if (editingPid.value === pid) {
    saveEdit(pid);
    return;
  }
  const item = props.plan.items.find((it) => it.plan_item_id === pid);
  const drafts: Record<string, string> = { ...(itemEdits.value[pid] ?? {}) };
  for (const d of item?.diff ?? []) {
    if (!(d.field in drafts)) drafts[d.field] = d.after === null || d.after === undefined ? '' : String(d.after);
  }
  editDrafts.value = drafts;
  editingPid.value = pid;
}

function saveEdit(pid: string) {
  itemEdits.value = { ...itemEdits.value, [pid]: { ...editDrafts.value } };
  editingPid.value = null;
}

function precheckVariant(status: string) {
  if (status === 'ready') return 'ok' as const;
  if (status === 'conflict') return 'warn' as const;
  return 'danger' as const;
}

function resultFor(pid: string) {
  return props.applyResult?.results.find((r) => r.plan_item_id === pid);
}

function onApply() {
  emit('apply', [...selected.value], buildPlanOverrides(itemEdits.value));
}
</script>

<template>
  <section class="action-plan-card surface-card" data-testid="action-plan-card" aria-label="修改建议计划">
    <div class="plan-head">
      <strong class="plan-summary">{{ plan.summary }}</strong>
      <span class="plan-count tabular">共 {{ plan.items.length }} 项</span>
    </div>
    <div class="plan-items">
      <article
        v-for="item in plan.items"
        :key="item.plan_item_id"
        class="plan-item"
        :class="{ 'is-unselected': !selected.includes(item.plan_item_id) }"
        :data-pid="item.plan_item_id"
        :data-precheck="item.precheck_status"
      >
        <div class="plan-item-head">
          <label class="plan-check">
            <input
              type="checkbox"
              class="plan-item-checkbox"
              :checked="selected.includes(item.plan_item_id)"
              :aria-label="`选择操作 ${item.description}`"
              @change="toggleItem(item.plan_item_id, ($event.target as HTMLInputElement).checked)"
            />
            <span class="plan-desc">{{ item.description }}</span>
          </label>
          <UiBadge :variant="item.action_kind === 'polish_only' ? 'info' : 'warn'">{{ actionKindLabel(item.action_kind) }}</UiBadge>
          <UiBadge :variant="precheckVariant(item.precheck_status)" :data-status="item.precheck_status">
            {{ precheckStatusLabel(item.precheck_status) }}
          </UiBadge>
        </div>
        <p v-if="item.precheck_message" class="plan-warn-msg">{{ item.precheck_message }}</p>
        <p v-if="item.error_message" class="plan-err-msg" role="alert">{{ item.error_message }}</p>
        <table v-if="item.diff.length" class="diff-table">
          <thead>
            <tr><th scope="col">字段</th><th scope="col">修改前</th><th scope="col">修改后</th></tr>
          </thead>
          <tbody>
            <tr v-for="row in item.diff" :key="row.field">
              <td class="tabular">{{ row.field }}</td>
              <td class="diff-before">{{ row.before === null || row.before === undefined ? '—' : String(row.before) }}</td>
              <td class="diff-after">
                <input
                  v-if="editingPid === item.plan_item_id && isEditableDiffField(row.field)"
                  v-model="editDrafts[row.field]"
                  type="text"
                  class="diff-edit-input"
                  :aria-label="`编辑字段 ${row.field}`"
                />
                <span v-else>{{ row.after === null || row.after === undefined ? '—' : String(row.after) }}</span>
              </td>
            </tr>
          </tbody>
        </table>
        <div class="plan-item-foot">
          <span v-if="item.target_ref" class="plan-ref tabular">{{ item.target_ref }}</span>
          <UiButton
            v-if="item.diff.some((d) => isEditableDiffField(d.field))"
            size="sm"
            variant="ghost"
            @click="toggleEdit(item.plan_item_id)"
          >{{ editingPid === item.plan_item_id ? '完成编辑' : '编辑' }}</UiButton>
          <UiBadge v-if="resultFor(item.plan_item_id)" :variant="resultFor(item.plan_item_id)?.status === 'applied' ? 'ok' : 'danger'">
            {{ applyStatusLabel(resultFor(item.plan_item_id)!.status) }}
          </UiBadge>
        </div>
      </article>
    </div>

    <div v-if="applyResult" class="apply-receipt" data-testid="action-plan-receipt" aria-live="polite">
      <p class="receipt-summary">成功 {{ applyResult.applied_count }} 条 · 跳过 {{ applyResult.skipped_count }} 条 · 失败 {{ applyResult.failed_count }} 条</p>
      <p v-for="r in applyResult.results.filter((x) => x.error)" :key="`err-${r.plan_item_id}`" class="plan-err-msg">{{ r.error }}</p>
    </div>
    <p v-if="undoMessage" class="plan-warn-msg" aria-live="polite">{{ undoMessage }}</p>

    <div class="plan-actions">
      <UiButton
        variant="primary"
        size="sm"
        :loading="applying"
        :disabled="selected.length === 0"
        data-testid="apply-plan-btn"
        @click="onApply"
      >应用所选 ({{ selected.length }})</UiButton>
      <UiButton
        v-if="undoAvailable"
        variant="secondary"
        size="sm"
        :loading="undoing"
        data-testid="undo-plan-btn"
        @click="emit('undo')"
      >撤销本次 AI 修改</UiButton>
    </div>
  </section>
</template>

<style scoped>
.action-plan-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.plan-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); }
.plan-summary { font-size: var(--fs-sm); color: var(--ink); line-height: 1.5; }
.plan-count { font-size: var(--fs-xs); color: var(--secondary); white-space: nowrap; }
.plan-items { display: flex; flex-direction: column; gap: var(--space-3); }
.plan-item { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.plan-item.is-unselected { opacity: 0.72; }
.plan-item-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.plan-check { display: inline-flex; align-items: center; gap: var(--space-2); flex: 1; min-width: 160px; cursor: pointer; }
.plan-desc { font-size: var(--fs-sm); color: var(--ink); font-weight: 500; }
.diff-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); }
.diff-table th, .diff-table td { text-align: left; padding: var(--space-1) var(--space-2); border-bottom: 1px solid var(--line); color: var(--text); vertical-align: top; word-break: break-word; }
.diff-table th { color: var(--secondary); font-weight: 500; }
.diff-before { color: var(--muted); }
.diff-edit-input { width: 100%; min-width: 90px; padding: 2px 4px; border: 1px solid var(--line-strong); border-radius: var(--radius-xs); background: var(--bg); color: var(--text); font-size: var(--fs-xs); }
.plan-item-foot { display: flex; align-items: center; justify-content: flex-end; gap: var(--space-2); }
.plan-ref { margin-right: auto; font-size: var(--fs-xs); color: var(--muted); }
.plan-err-msg { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.plan-warn-msg { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
.apply-receipt { padding: var(--space-2) var(--space-3); background: var(--neutral-soft); border-radius: var(--radius-sm); display: flex; flex-direction: column; gap: var(--space-1); }
.receipt-summary { margin: 0; font-size: var(--fs-xs); color: var(--ink); font-weight: 600; }
.plan-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); }
</style>
