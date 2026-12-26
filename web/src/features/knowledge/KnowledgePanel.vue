<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { ApiError, apiClient } from '../../api/client';
import {
  addKnowledgeDocument,
  deleteKnowledgeDocument,
  getKnowledgeStatus,
  listKnowledgeDocuments,
  reindexKnowledge,
  searchKnowledge,
} from '../../api/knowledge';
import type { KnowledgeDoc, KnowledgeSearchResult, KnowledgeStatus } from '../../api/knowledge';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';

type KnowledgeControlStatus = KnowledgeStatus & {
  index_enabled?: boolean;
  index_paused?: boolean;
  semantic_user_enabled?: boolean;
};

const documents = ref<KnowledgeDoc[]>([]);
const status = ref<KnowledgeControlStatus | null>(null);
const loading = ref(false);
const busy = ref(false);
const errorMsg = ref('');

const docTitle = ref('');
const docText = ref('');
const searchQuery = ref('');
const searchResult = ref<KnowledgeSearchResult | null>(null);
const searching = ref(false);
const noticeMsg = ref('');

async function refreshAll() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const [docs, st] = await Promise.all([listKnowledgeDocuments(), getKnowledgeStatus()]);
    documents.value = docs.data.items ?? [];
    status.value = st.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '知识库加载失败';
  } finally {
    loading.value = false;
  }
}

async function onAddDoc() {
  if (!docTitle.value.trim() || !docText.value.trim() || busy.value) return;
  busy.value = true;
  errorMsg.value = '';
  try {
    await addKnowledgeDocument(docTitle.value.trim(), docText.value);
    docTitle.value = '';
    docText.value = '';
    noticeMsg.value = '文档已添加';
    await refreshAll();
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '添加文档失败';
  } finally {
    busy.value = false;
  }
}

async function onDeleteDoc(doc: KnowledgeDoc) {
  if (busy.value) return;
  busy.value = true;
  errorMsg.value = '';
  try {
    await deleteKnowledgeDocument(doc.id);
    noticeMsg.value = `已删除「${doc.title}」`;
    await refreshAll();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除文档失败';
  } finally {
    busy.value = false;
  }
}

async function onReindex() {
  if (busy.value) return;
  busy.value = true;
  errorMsg.value = '';
  try {
    await reindexKnowledge('full');
    noticeMsg.value = '索引重建完成';
    await refreshAll();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '重建索引失败';
  } finally {
    busy.value = false;
  }
}

async function onSearch() {
  if (!searchQuery.value.trim() || searching.value) return;
  searching.value = true;
  errorMsg.value = '';
  try {
    const res = await searchKnowledge(searchQuery.value.trim());
    searchResult.value = res.data;
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '检索失败';
  } finally {
    searching.value = false;
  }
}

const controlBusy = ref<string | null>(null);
const controlError = ref('');
const clearDialogOpen = ref(false);

async function runControl(action: string, notice: string): Promise<boolean> {
  if (controlBusy.value) return false;
  controlBusy.value = action;
  controlError.value = '';
  try {
    const res = await apiClient.post<KnowledgeControlStatus>('/knowledge/control', { action });
    status.value = res.data;
    noticeMsg.value = notice;
    await refreshAll();
    return true;
  } catch (err) {
    controlError.value = err instanceof Error ? err.message : '索引控制操作失败';
    return false;
  } finally {
    controlBusy.value = null;
  }
}

async function onToggleVector() {
  const action = status.value?.semantic_user_enabled === false ? 'enable_vector' : 'disable_vector';
  await runControl(action, action === 'enable_vector' ? '语义向量检索已开启' : '语义向量检索已停用');
}

async function onToggleIndex() {
  const action = status.value?.index_enabled === false ? 'enable_index' : 'disable_index';
  await runControl(action, action === 'enable_index' ? '知识索引已启用' : '知识索引已停用');
}

async function onTogglePause() {
  const paused = Boolean(status.value?.index_paused);
  await runControl(paused ? 'resume' : 'pause', paused ? '索引构建已恢复' : '索引构建已暂停');
}

async function onConfirmClearIndex() {
  const ok = await runControl('clear_index', '检索索引已清理并重建');
  if (ok) clearDialogOpen.value = false;
}

function fmtBytes(n: number): string {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

onMounted(() => {
  void refreshAll();
});
</script>

<template>
  <section class="knowledge-panel" data-testid="knowledge-panel" aria-label="知识库管理">
    <h2 class="panel-title">知识库</h2>
    <div class="kb-top-grid">
      <div class="kb-status-card surface-card">
        <div class="kb-card-head">
          <h2 class="kb-h2">索引与向量状态</h2>
          <UiButton size="sm" variant="secondary" :loading="busy" data-testid="kb-reindex-btn" @click="onReindex">重建索引</UiButton>
        </div>
        <dl v-if="status" class="kb-kv" data-testid="kb-status-card">
          <div><dt>当前代际</dt><dd class="tabular" data-testid="kb-generation">{{ status.active_generation }}</dd></div>
          <div><dt>构建代际</dt><dd class="tabular">{{ status.building_generation ?? '—' }}</dd></div>
          <div><dt>文档数</dt><dd class="tabular">{{ status.doc_count }}</dd></div>
          <div><dt>文本块数</dt><dd class="tabular">{{ status.chunk_count }}</dd></div>
          <div><dt>向量服务</dt><dd><UiBadge :variant="status.vector_status === 'ready' ? 'ok' : 'neutral'">{{ status.vector_status }}</UiBadge></dd></div>
          <div><dt>模型状态</dt><dd class="tabular">{{ status.model_status }}</dd></div>
          <div><dt>检索模式</dt><dd>{{ status.mode === 'hybrid' ? '混合检索' : '关键词检索' }}</dd></div>
        </dl>
        <div v-if="status?.degradation_reason" class="kb-degradation" data-testid="kb-degradation-reason" role="status">
          <p class="kb-degrade-reason">{{ status.degradation_reason }}</p>
        </div>
        <div class="kb-controls" data-testid="kb-index-controls">
          <div class="kb-controls-head">
            <h3 class="kb-h3">索引与向量控制</h3>
            <div class="kb-control-badges">
              <UiBadge v-if="status?.index_enabled === false" variant="warn">索引已停用</UiBadge>
              <UiBadge v-if="status?.index_paused" variant="warn">构建已暂停</UiBadge>
              <UiBadge v-if="status?.semantic_user_enabled === false" variant="neutral">语义向量已停用</UiBadge>
            </div>
          </div>
          <div class="kb-control-actions">
            <UiButton
              size="sm"
              variant="secondary"
              :loading="controlBusy === 'enable_vector' || controlBusy === 'disable_vector'"
              :disabled="controlBusy !== null"
              data-testid="kb-toggle-vector"
              @click="onToggleVector"
            >语义向量：{{ status?.semantic_user_enabled === false ? '已关闭' : '已开启' }}</UiButton>
            <UiButton
              size="sm"
              variant="secondary"
              :loading="controlBusy === 'enable_index' || controlBusy === 'disable_index'"
              :disabled="controlBusy !== null"
              data-testid="kb-toggle-index"
              @click="onToggleIndex"
            >索引：{{ status?.index_enabled === false ? '已停用' : '已启用' }}</UiButton>
            <UiButton
              size="sm"
              variant="secondary"
              :loading="controlBusy === 'pause' || controlBusy === 'resume'"
              :disabled="controlBusy !== null"
              data-testid="kb-toggle-pause"
              @click="onTogglePause"
            >{{ status?.index_paused ? '继续构建' : '暂停构建' }}</UiButton>
            <UiButton
              size="sm"
              variant="danger"
              :disabled="controlBusy !== null"
              data-testid="kb-clear-index"
              @click="clearDialogOpen = true"
            >清理并重建索引</UiButton>
          </div>
          <p v-if="controlError" class="kb-error" role="alert" data-testid="kb-control-error">{{ controlError }}</p>
        </div>
      </div>

      <form class="kb-add-card surface-card" @submit.prevent="onAddDoc">
        <h2 class="kb-h2">添加知识文档</h2>
        <label class="kb-label"><span>文档标题</span>
          <input v-model="docTitle" type="text" class="kb-input" data-testid="kb-doc-title" required />
        </label>
        <label class="kb-label"><span>正文内容</span>
          <textarea v-model="docText" rows="5" class="kb-textarea" data-testid="kb-doc-text" required />
        </label>
        <div class="kb-form-actions">
          <UiButton type="submit" size="sm" variant="primary" :loading="busy" :disabled="!docTitle.trim() || !docText.trim()" data-testid="kb-add-doc-btn">添加文档</UiButton>
        </div>
      </form>
    </div>

    <p v-if="errorMsg" class="kb-error" role="alert">{{ errorMsg }}</p>
    <p v-if="noticeMsg" class="kb-notice" aria-live="polite">{{ noticeMsg }}</p>

    <div class="kb-docs surface-card">
      <h2 class="kb-h2 kb-docs-title">文档列表</h2>
      <UiEmptyState v-if="!documents.length" title="暂无知识文档" action-label="刷新列表" @action="refreshAll" />
      <table v-else class="kb-table">
        <thead>
          <tr><th scope="col">标题</th><th scope="col">块数</th><th scope="col">大小</th><th scope="col">创建时间</th><th scope="col">操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="doc in documents" :key="doc.id" :data-doc-id="doc.id">
            <td>{{ doc.title }}</td>
            <td class="tabular">{{ doc.chunk_count }}</td>
            <td class="tabular">{{ fmtBytes(doc.byte_size) }}</td>
            <td class="tabular">{{ (doc.created_at || '').slice(0, 19).replace('T', ' ') }}</td>
            <td><UiButton size="sm" variant="ghost" :disabled="busy" data-testid="kb-doc-delete" @click="onDeleteDoc(doc)">删除</UiButton></td>
          </tr>
        </tbody>
      </table>
    </div>

    <UiDialog v-model:open="clearDialogOpen" title="清理并重建索引" variant="alert">
      <p class="kb-confirm-text">仅清理并重建检索索引与向量，不会删除文档或业务记录。</p>
      <template #footer>
        <UiButton size="sm" variant="ghost" :disabled="controlBusy !== null" data-testid="kb-clear-index-cancel" @click="clearDialogOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="controlBusy === 'clear_index'" :disabled="controlBusy !== null" data-testid="kb-clear-index-confirm" @click="onConfirmClearIndex">确认重建</UiButton>
      </template>
    </UiDialog>

    <div class="kb-search-card surface-card">
      <h2 class="kb-h2">检索测试</h2>
      <form class="kb-search-bar" @submit.prevent="onSearch">
        <input v-model="searchQuery" type="search" class="kb-input kb-search-input" placeholder="输入检索词" aria-label="知识库检索词" data-testid="kb-search-input" />
        <UiButton type="submit" size="sm" variant="primary" :loading="searching" :disabled="!searchQuery.trim()" data-testid="kb-search-btn">搜索</UiButton>
      </form>
      <template v-if="searchResult">
        <div class="kb-search-meta" data-testid="kb-search-meta">
          <UiBadge variant="info" data-testid="kb-mode-used">{{ searchResult.mode_used }}</UiBadge>
          <span v-if="searchResult.degradation_reason" class="kb-degrade-inline">{{ searchResult.degradation_reason }}</span>
          <span class="kb-hit-count tabular">命中 {{ searchResult.hits.length }} 条</span>
        </div>
        <ul class="kb-hits" data-testid="kb-search-results">
          <li v-for="hit in searchResult.hits" :key="hit.chunk_id" class="kb-hit-item">
            <div class="kb-hit-head">
              <strong>{{ hit.title }}</strong>
              <span class="kb-hit-score tabular">score {{ hit.score }}</span>
            </div>
            <p class="kb-hit-snippet">{{ hit.snippet || hit.text }}</p>
          </li>
        </ul>
      </template>
    </div>
  </section>
</template>

<style scoped>
.knowledge-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.kb-top-grid { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); gap: var(--space-4); align-items: start; }
.kb-status-card, .kb-add-card, .kb-docs, .kb-search-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.kb-card-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.kb-h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.kb-docs-title { margin: 0; }
.kb-kv { margin: 0; display: grid; grid-template-columns: 1fr; gap: var(--space-1); }
.kb-kv div { display: flex; justify-content: space-between; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); border-bottom: 1px solid var(--line); padding-bottom: 4px; }
.kb-kv dt { color: var(--secondary); }
.kb-kv dd { margin: 0; color: var(--ink); }
.kb-degradation { padding: var(--space-2) var(--space-3); border-radius: var(--radius-sm); background: var(--warn-soft); border: 1px solid var(--line); }
.kb-degrade-reason { margin: 0; font-size: var(--fs-xs); color: var(--warn); font-weight: 600; }
.kb-controls { display: flex; flex-direction: column; gap: var(--space-2); padding-top: var(--space-2); border-top: 1px solid var(--line); }
.kb-controls-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); flex-wrap: wrap; }
.kb-h3 { margin: 0; font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); }
.kb-control-badges { display: flex; gap: var(--space-1); flex-wrap: wrap; }
.kb-control-actions { display: flex; flex-wrap: wrap; gap: var(--space-2); }
.kb-confirm-text { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.kb-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.kb-input, .kb-textarea { width: 100%; box-sizing: border-box; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: 14px; font-family: inherit; }
.kb-input { height: 38px; }
.kb-textarea { padding: 7px 11px; }
.kb-input:focus-visible, .kb-textarea:focus-visible { border-color: var(--primary); outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.kb-form-actions { display: flex; justify-content: flex-start; }
.kb-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.kb-notice { margin: 0; color: var(--ok); font-size: var(--fs-xs); }
.kb-table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); color: var(--text); }
.kb-table th, .kb-table td { text-align: left; padding: var(--space-2) var(--space-3); border-bottom: 1px solid var(--line); }
.kb-table th { font-size: var(--fs-xs); color: var(--secondary); font-weight: 500; }
.kb-search-bar { display: flex; gap: var(--space-2); }
.kb-search-input { flex: 1; }
.kb-search-meta { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.kb-degrade-inline { font-size: var(--fs-xs); color: var(--warn); }
.kb-hit-count { font-size: var(--fs-xs); color: var(--secondary); }
.kb-hits { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.kb-hit-item { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.kb-hit-head { display: flex; justify-content: space-between; font-size: var(--fs-sm); color: var(--ink); }
.kb-hit-score { font-size: var(--fs-xs); color: var(--secondary); }
.kb-hit-snippet { margin: var(--space-1) 0 0; font-size: var(--fs-xs); color: var(--text); line-height: 1.6; }
@media (max-width: 1000px) { .kb-top-grid { grid-template-columns: 1fr; } }
</style>
