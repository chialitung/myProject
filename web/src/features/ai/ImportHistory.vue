<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import { UiButton } from '../../components/ui';
import { jobLabel } from './materialDecision';

defineEmits<{ select: [id: string] }>();
defineProps<{ disabled: boolean }>();
interface Entry { job_id: string; created_at: string; title: string; status: string; progress: number }
const items = ref<Entry[]>([]);
const offset = ref(0);
const more = ref(false);
const error = ref('');
const loading = ref(false);
let timer: ReturnType<typeof setTimeout>;
let disposed = false;
async function refresh(start = offset.value) {
  if (loading.value) return;
  clearTimeout(timer);
  loading.value = true;
  try {
    const { data } = await apiClient.get<{ items: Entry[]; more: boolean }>(`/ai/material/jobs?offset=${start}`);
    items.value = data.items;
    more.value = data.more;
    offset.value = start;
    error.value = '';
    if (!disposed && items.value.some(i => ['queued','running','pending'].includes(i.status)))
      timer = setTimeout(refresh, 3000);
  } catch { error.value = '导入记录加载失败'; }
  finally { loading.value = false; }
}
onMounted(() => refresh());
onBeforeUnmount(() => { disposed = true; clearTimeout(timer); });
</script>

<template>
  <aside class="surface-card history" aria-label="导入记录">
    <div class="history-head">
      <h2>导入记录</h2>
      <UiButton variant="ghost" size="sm" :disabled="loading" @click="refresh()">刷新</UiButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!items.length" class="empty">
      <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true">
        <path d="M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l4 2"/>
      </svg>{{ loading ? '正在加载…' : '暂无导入记录' }}</p>
    <button v-for="i in items" :key="i.job_id" class="entry" :disabled="disabled" @click="$emit('select', i.job_id)">
      <strong>{{ i.title || '粘贴的资料' }}</strong>
      <span>{{ new Date(i.created_at).toLocaleString() }} <b>{{ jobLabel(i.status) }} ›</b></span>
      <progress v-if="['queued','running'].includes(i.status)" :value="i.progress" max="1" aria-label="分析进度" />
    </button>
    <div v-if="offset || more" class="history-head">
      <UiButton size="sm" :disabled="!offset || loading" @click="refresh(offset - 20)">上一页</UiButton>
      <UiButton size="sm" :disabled="!more || loading" @click="refresh(offset + 20)">下一页</UiButton>
    </div>
  </aside>
</template>

<style scoped>
.history { min-width: 0; max-height: 70dvh; overflow: auto; background: var(--surface); }
.history-head, .entry span { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); flex-wrap: wrap; }
.history-head, .entry, p { padding: var(--space-5) var(--space-6); }
h2, p { margin: 0; font-size: var(--fs-md); }
.empty { display: grid; place-items: center; align-content: center; gap: var(--space-5); min-height: 180px; border-top: 1px solid var(--line); }
.entry { display: grid; grid-template-columns: minmax(0,1fr); width: 100%; text-align: left; color: var(--text); font: inherit; border: 0; border-top: 1px solid var(--line); background: transparent; cursor: pointer; gap: var(--space-2); }
.entry:hover, .entry:focus-visible { background: var(--accent-soft); }
.entry:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
.entry:disabled { cursor: default; opacity: .6; }
.entry:active { background: var(--bg); }
strong { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
span, p { font-size: var(--fs-xs); color: var(--secondary); }
b { color: var(--primary); }
progress { width: 100%; height: 5px; accent-color: var(--primary); }
</style>
