<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { UiBadge, UiButton, UiEmptyState } from '../../components/ui';

interface DeliveryRow {
  id: string;
  plan_id: string;
  plan_name: string;
  slot_date: string;
  recipient_masked: string;
  status: string;
  attempts: number;
  error_message: string;
  message_id: string;
  sent_at: string | null;
  updated_at: string;
}

interface DeliveryListPayload {
  items: DeliveryRow[];
  total: number;
  unknown_count: number;
}

interface PlanOption {
  id: string;
  name: string;
}

const PAGE_SIZE = 20;
const rows = ref<DeliveryRow[]>([]);
const plans = ref<PlanOption[]>([]);
const total = ref(0);
const unknownCount = ref(0);
const status = ref('');
const planId = ref('');
const loading = ref(false);
const errorMsg = ref('');

const statusOptions = [
  { value: '', label: '全部状态' },
  { value: 'sent', label: '已发送' },
  { value: 'queued', label: '排队中' },
  { value: 'sending', label: '发送中' },
  { value: 'failed', label: '发送失败' },
  { value: 'failed_no_smtp', label: '未配置 SMTP' },
  { value: 'skipped_unauthorized', label: '未授权跳过' },
  { value: 'unknown', label: '结果未知（待核实）' },
];

function statusBadgeVariant(s: string): 'ok' | 'warn' | 'danger' | 'neutral' {
  if (s === 'sent') return 'ok';
  if (s === 'unknown') return 'warn';
  if (s.startsWith('failed')) return 'danger';
  return 'neutral';
}

async function load(reset = true) {
  if (loading.value) return;
  loading.value = true;
  errorMsg.value = '';
  try {
    const offset = reset ? 0 : rows.value.length;
    const res = await apiClient.get<DeliveryListPayload>('/reminders/deliveries', {
      params: { limit: PAGE_SIZE, offset, status: status.value, plan_id: planId.value },
    });
    const incoming = res.data.items || [];
    rows.value = reset ? incoming : [...rows.value, ...incoming];
    total.value = res.data.total || 0;
    unknownCount.value = res.data.unknown_count || 0;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '投递记录加载失败';
  } finally {
    loading.value = false;
  }
}

async function loadPlans() {
  try {
    const res = await apiClient.get<{ items: PlanOption[] }>('/reminders/plans');
    plans.value = res.data.items || [];
  } catch {
    plans.value = [];
  }
}

defineExpose({ refresh: () => load(true) });

onMounted(() => {
  void loadPlans();
  void load(true);
});
</script>

<template>
  <section class="deliveries-card surface-card" aria-label="投递记录" data-testid="delivery-panel">
    <div class="delivery-head">
      <h3 class="sub-heading">投递记录</h3>
      <UiButton size="sm" variant="secondary" :loading="loading" data-testid="delivery-refresh" @click="load(true)">刷新记录</UiButton>
    </div>

    <div v-if="unknownCount > 0" class="unknown-alert" role="alert" data-testid="delivery-unknown-alert">
      待核实告警：{{ unknownCount }} 条投递结果状态为 unknown，请先到邮箱服务商核实是否送达。
    </div>

    <div class="delivery-filters">
      <label class="filter-label">状态
        <select v-model="status" class="form-select" data-testid="delivery-status-filter" @change="load(true)">
          <option v-for="opt in statusOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
      </label>
      <label class="filter-label">计划
        <select v-model="planId" class="form-select" data-testid="delivery-plan-filter" @change="load(true)">
          <option value="">全部计划</option>
          <option v-for="p in plans" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
      </label>
      <span class="total-text tabular">共 {{ total }} 条</span>
    </div>

    <p v-if="errorMsg" class="error-banner" role="alert">{{ errorMsg }}</p>
    <UiEmptyState v-if="!rows.length && !loading" title="暂无投递记录" compact />
    <div v-else class="table-wrap">
      <table class="data-table" data-testid="delivery-table">
        <thead>
          <tr>
            <th scope="col">ID</th>
            <th scope="col">计划</th>
            <th scope="col">日期</th>
            <th scope="col">收件人</th>
            <th scope="col">状态</th>
            <th scope="col">尝试</th>
            <th scope="col">失败原因</th>
            <th scope="col">Message-ID</th>
            <th scope="col">时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id" data-testid="delivery-row">
            <td class="tabular mono" :title="row.id">{{ row.id.slice(0, 10) }}…</td>
            <td>{{ row.plan_name }}</td>
            <td class="tabular">{{ row.slot_date }}</td>
            <td class="tabular">{{ row.recipient_masked }}</td>
            <td><UiBadge :variant="statusBadgeVariant(row.status)">{{ row.status }}</UiBadge></td>
            <td class="tabular">{{ row.attempts }}</td>
            <td class="error-cell" :title="row.error_message">{{ row.error_message || '—' }}</td>
            <td class="mono cell-clip" :title="row.message_id">{{ row.message_id || '—' }}</td>
            <td class="tabular cell-time">{{ row.sent_at || row.updated_at || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="rows.length < total" class="more-row">
      <UiButton size="sm" variant="secondary" :loading="loading" data-testid="delivery-load-more" @click="load(false)">加载更多</UiButton>
    </div>
  </section>
</template>

<style scoped>
.deliveries-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.delivery-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.sub-heading { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.unknown-alert { padding: var(--space-3); border: 1px solid var(--warn); background: var(--warn-soft); color: var(--warn); border-radius: var(--radius-sm); font-size: var(--fs-sm); font-weight: 600; }
.delivery-filters { display: flex; align-items: flex-end; flex-wrap: wrap; gap: var(--space-3); }
.filter-label { display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); color: var(--secondary); min-width: 180px; }
.form-select { height: 36px; padding: 0 10px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; }
.total-text { font-size: var(--fs-xs); color: var(--secondary); margin-left: auto; }
.table-wrap { overflow-x: auto; }
.data-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); color: var(--text); }
.data-table th, .data-table td { text-align: left; padding: var(--space-2); border-bottom: 1px solid var(--line); vertical-align: top; }
.data-table th { color: var(--secondary); white-space: nowrap; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.cell-clip { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cell-time { white-space: nowrap; }
.error-cell { max-width: 220px; color: var(--danger); word-break: break-word; }
.more-row { display: flex; justify-content: center; }
.error-banner { margin: 0; padding: var(--space-3); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
</style>
