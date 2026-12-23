<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { UiBadge, UiButton } from '../../components/ui';

interface DbColumn {
  name: string;
  type: string;
  notnull: boolean;
  default_value: unknown;
  pk: boolean;
}

interface DbForeignKey {
  column: string;
  ref_table: string;
  ref_column: string;
}

interface DbIndex {
  name: string;
  unique: boolean;
}

interface DbTableItem {
  name: string;
  row_count: number;
  internal: boolean;
  columns: DbColumn[];
  foreign_keys: DbForeignKey[];
  indexes: DbIndex[];
}

interface DbCheckItem {
  key: string;
  label: string;
  status: 'ok' | 'warn' | 'error';
  count: number;
  detail: string;
}

interface DbCheckResult {
  ok: boolean;
  checks: DbCheckItem[];
  checked_at: string;
}

const tables = ref<DbTableItem[]>([]);
const tablesLoading = ref(false);
const tablesError = ref('');
const tableSearch = ref('');
const showInternal = ref(false);
const selectedName = ref('');

const checkResult = ref<DbCheckResult | null>(null);
const checkLoading = ref(false);
const checkError = ref('');

const visibleTables = computed(() => {
  const q = tableSearch.value.trim().toLowerCase();
  return tables.value.filter((t) => {
    if (!showInternal.value && t.internal) return false;
    return !q || t.name.toLowerCase().includes(q);
  });
});

const selectedTable = computed<DbTableItem | null>(() => {
  const list = visibleTables.value;
  if (!list.length) return null;
  return list.find((t) => t.name === selectedName.value) ?? list[0];
});

const checkBadge = computed<{ variant: 'ok' | 'warn' | 'danger' | 'neutral'; text: string }>(() => {
  const r = checkResult.value;
  if (!r) return { variant: 'neutral', text: '未检查' };
  if (!r.ok) return { variant: 'danger', text: '异常' };
  if (r.checks.some((c) => c.status === 'warn')) return { variant: 'warn', text: '警告' };
  return { variant: 'ok', text: '正常' };
});

function statusBadge(status: string): { variant: 'ok' | 'warn' | 'danger'; text: string } {
  if (status === 'ok') return { variant: 'ok', text: '正常' };
  if (status === 'warn') return { variant: 'warn', text: '警告' };
  return { variant: 'danger', text: '异常' };
}

function fmtDefault(val: unknown): string {
  if (val === null || val === undefined || val === '') return '—';
  return String(val);
}

async function loadTables() {
  tablesLoading.value = true;
  tablesError.value = '';
  try {
    const res = await apiClient.get<{ schema_version: number; tables: DbTableItem[] }>('/database/tables');
    tables.value = res.data.tables ?? [];
    if (!selectedName.value && visibleTables.value.length) {
      selectedName.value = visibleTables.value[0].name;
    }
  } catch (err) {
    tablesError.value = err instanceof Error ? err.message : '数据库表结构加载失败';
  } finally {
    tablesLoading.value = false;
  }
}

async function runCheck() {
  if (checkLoading.value) return;
  checkLoading.value = true;
  checkError.value = '';
  try {
    const res = await apiClient.get<DbCheckResult>('/database/check');
    checkResult.value = res.data;
  } catch (err) {
    checkError.value = err instanceof Error ? err.message : '数据库自检失败';
  } finally {
    checkLoading.value = false;
  }
}

onMounted(() => {
  void loadTables();
});
</script>

<template>
  <section class="db-admin-tab" data-testid="db-admin-tab" aria-label="数据库结构与自检">
    <div class="db-card surface-card">
      <div class="db-card-head">
        <div class="db-card-title-row">
          <h2 class="db-h2">数据库自检</h2>
          <UiBadge :variant="checkBadge.variant" data-testid="db-admin-check-status">{{ checkBadge.text }}</UiBadge>
        </div>
        <UiButton size="sm" variant="primary" :loading="checkLoading" data-testid="db-admin-run-check" @click="runCheck">
          运行数据库自检
        </UiButton>
      </div>
      <p v-if="checkError" class="db-error" role="alert">{{ checkError }}</p>
      <div class="db-table-wrap">
        <table class="db-table" data-testid="db-admin-check-table">
          <thead>
            <tr><th scope="col">检查项</th><th scope="col">状态</th><th scope="col">数量</th><th scope="col">说明</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in checkResult?.checks || []" :key="item.key">
              <td>{{ item.label }}</td>
              <td><UiBadge :variant="statusBadge(item.status).variant">{{ statusBadge(item.status).text }}</UiBadge></td>
              <td class="tabular">{{ item.count }}</td>
              <td>{{ item.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="db-card surface-card">
      <div class="db-card-head">
        <h2 class="db-h2">数据库表结构</h2>
        <UiButton size="sm" variant="ghost" :loading="tablesLoading" @click="loadTables">刷新</UiButton>
      </div>
      <p v-if="tablesError" class="db-error" role="alert">{{ tablesError }}</p>

      <div class="db-schema-layout">
        <div class="db-schema-sidebar">
          <label class="db-search-label">
            <span class="sr-only">搜索表名</span>
            <input v-model="tableSearch" type="search" class="db-input" placeholder="搜索表名" aria-label="搜索表名" data-testid="db-admin-table-search" />
          </label>
          <label class="db-check-label">
            <input v-model="showInternal" type="checkbox" data-testid="db-admin-show-internal" />
            <span>显示内部表</span>
          </label>
          <table class="db-table db-table-list" data-testid="db-admin-table-list">
            <thead>
              <tr><th scope="col">表名</th><th scope="col">行数</th></tr>
            </thead>
            <tbody>
              <tr v-for="t in visibleTables" :key="t.name" :class="{ 'is-active': selectedTable?.name === t.name }">
                <td>
                  <button
                    type="button"
                    class="db-table-btn"
                    :data-testid="`db-admin-table-select-${t.name}`"
                    @click="selectedName = t.name"
                  >
                    <span class="db-table-name">{{ t.name }}</span>
                    <UiBadge v-if="t.internal" variant="neutral">内部</UiBadge>
                    <span class="db-table-count tabular">{{ t.row_count }} 行</span>
                  </button>
                </td>
                <td class="tabular">{{ t.row_count }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div v-if="selectedTable" :key="selectedTable.name" class="db-schema-detail">
          <h3 class="db-h3">{{ selectedTable.name }} <span class="tabular db-row-meta">({{ selectedTable.row_count }} 行)</span></h3>

          <div>
            <h4 class="db-h4">字段</h4>
            <table class="db-table" data-testid="db-admin-column-table">
              <thead>
                <tr><th scope="col">字段名</th><th scope="col">类型</th><th scope="col">非空</th><th scope="col">主键</th><th scope="col">默认值</th></tr>
              </thead>
              <tbody>
                <tr v-for="col in selectedTable.columns" :key="col.name">
                  <td class="db-mono">{{ col.name }}</td>
                  <td class="db-mono">{{ col.type || '—' }}</td>
                  <td>{{ col.notnull ? '是' : '否' }}</td>
                  <td>{{ col.pk ? '是' : '否' }}</td>
                  <td class="db-mono">{{ fmtDefault(col.default_value) }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div>
            <h4 class="db-h4">外键关系</h4>
            <div data-testid="db-admin-fk-list">
              <ul v-if="selectedTable.foreign_keys.length" class="db-kv-list">
                <li v-for="(fk, idx) in selectedTable.foreign_keys" :key="`${fk.column}-${idx}`" class="db-mono">
                  {{ fk.column }} → {{ fk.ref_table }}.{{ fk.ref_column }}
                </li>
              </ul>
              <p v-else class="db-muted">无外键关系</p>
            </div>
          </div>

          <div>
            <h4 class="db-h4">索引</h4>
            <div data-testid="db-admin-index-list">
              <ul v-if="selectedTable.indexes.length" class="db-kv-list">
                <li v-for="idx in selectedTable.indexes" :key="idx.name">
                  <span class="db-mono">{{ idx.name }}</span>
                  <UiBadge v-if="idx.unique" variant="info">唯一</UiBadge>
                </li>
              </ul>
              <p v-else class="db-muted">无索引</p>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.db-admin-tab { display: flex; flex-direction: column; gap: var(--space-4); }
.db-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.db-card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; }
.db-card-title-row { display: flex; align-items: center; gap: var(--space-2); }
.db-h2 { margin: 0; font-size: var(--fs-md); color: var(--ink); }
.db-h3 { margin: 0; font-size: var(--fs-sm); color: var(--ink); }
.db-h4 { margin: 0 0 var(--space-1); font-size: var(--fs-xs); color: var(--secondary); font-weight: 500; }
.db-schema-layout { display: grid; grid-template-columns: minmax(260px, 0.9fr) minmax(0, 1.6fr); gap: var(--space-4); align-items: start; }
.db-schema-sidebar, .db-schema-detail { display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.db-table-wrap { overflow-x: auto; }
.db-table { width: 100%; border-collapse: collapse; font-size: var(--fs-xs); color: var(--text); }
.db-table th, .db-table td { text-align: left; padding: var(--space-2); border-bottom: 1px solid var(--line); }
.db-table th { color: var(--secondary); font-weight: 500; }
.db-table tr.is-active { background: var(--surface-hover, rgba(0, 0, 0, 0.03)); }
.db-table-btn { display: inline-flex; align-items: center; gap: var(--space-2); width: 100%; border: 0; background: transparent; padding: 0; font: inherit; color: var(--ink); cursor: pointer; text-align: left; }
.db-table-name { font-weight: 600; }
.db-table-count { color: var(--secondary); margin-left: auto; }
.db-input { width: 100%; box-sizing: border-box; height: 34px; padding: 0 var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); font: inherit; color: var(--text); background: var(--surface); }
.db-check-label { display: inline-flex; align-items: center; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.db-kv-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); }
.db-kv-list li { display: flex; align-items: center; gap: var(--space-2); }
.db-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; overflow-wrap: anywhere; }
.db-muted { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.db-row-meta { font-weight: 400; color: var(--secondary); }
.db-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.tabular { font-variant-numeric: tabular-nums; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
@media (max-width: 1000px) { .db-schema-layout { grid-template-columns: 1fr; } }
</style>
