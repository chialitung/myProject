<script setup lang="ts">
import { ref, watch } from 'vue';
import { UiButton, UiDialog } from '../ui';

const props = defineProps<{
  open: boolean;
  fields: string[];
  myValues: Record<string, unknown>;
  serverItem: Record<string, unknown>;
  labels?: Record<string, string>;
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  merge: [choices: Record<string, 'mine' | 'server'>];
}>();

const choices = ref<Record<string, 'mine' | 'server'>>({});
const defaultLabels: Record<string, string> = {
  title: '标题', status: '状态', owner: '负责人', module_id: '模块', stage_id: '阶段',
  plan_start: '计划开始', due_date: '截止日期', detail: '详情', result: '结果',
  actual_date: '完成日期', need_info: '信息待补', desc: '风险描述', due: '风险日期',
  action: '应对措施', task_id: '归属工作项', agenda_type: '事项类型', conclusion: '结论',
  done_date: '完成日期', completion_task_id: '补录工作项', task_ids: '关联工作项', risk_ids: '关联风险',
};

watch(
  () => props.open,
  (open) => {
    if (!open) return;
    const map: Record<string, 'mine' | 'server'> = {};
    for (const f of props.fields) map[f] = 'mine';
    choices.value = map;
  },
);

function formatVal(v: unknown): string {
  if (v === null || v === undefined || v === '') return '（空）';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}
</script>

<template>
  <UiDialog :open="open" title="保存冲突：数据已被他人修改" size="lg" :close-on-overlay="false" confirm-capability="conflict-merge" @update:open="(v) => emit('update:open', v)">
    <div class="conflict-wrap" data-testid="conflict-dialog">
      <table class="conflict-table">
        <thead>
          <tr><th>字段</th><th>服务器当前值</th><th>我的草稿值</th><th>选择保留</th></tr>
        </thead>
        <tbody>
          <tr v-for="field in fields" :key="field" :data-conflict-field="field">
            <td class="cf-label">{{ labels?.[field] || defaultLabels[field] || field }}</td>
            <td class="cf-val">{{ formatVal(serverItem[field]) }}</td>
            <td class="cf-val">{{ formatVal(myValues[field]) }}</td>
            <td class="cf-choice">
              <label class="choice-label">
                <input v-model="choices[field]" type="radio" :name="`conflict-${field}`" value="server" />
                <span>服务器</span>
              </label>
              <label class="choice-label">
                <input v-model="choices[field]" type="radio" :name="`conflict-${field}`" value="mine" />
                <span>我的</span>
              </label>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!fields.length" class="cf-empty">本地无已修改字段，可刷新获取最新版本。</p>
    </div>
    <template #footer>
      <UiButton variant="secondary" @click="emit('update:open', false)">取消</UiButton>
      <UiButton variant="primary" data-testid="conflict-merge-save" @click="emit('merge', { ...choices })">合并并保存</UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.conflict-table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); }
.conflict-table th { text-align: left; padding: var(--space-2) var(--space-3); background-color: var(--neutral-soft); color: var(--secondary); font-weight: 600; border-bottom: 1px solid var(--line); }
.conflict-table td { padding: var(--space-3); border-bottom: 1px solid var(--line); vertical-align: top; }
.cf-label { font-weight: 600; color: var(--ink); white-space: nowrap; }
.cf-val { max-width: 220px; overflow-wrap: anywhere; color: var(--text); }
.cf-choice { white-space: nowrap; }
.choice-label { display: inline-flex; align-items: center; gap: var(--space-1); margin-right: var(--space-3); cursor: pointer; font-size: var(--fs-xs); }
.cf-empty { margin: 0; color: var(--muted); }
</style>
