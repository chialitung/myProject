<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue';
import { apiClient } from '../../api/client';
import { getWorkspaceRevision } from '../../api/modules';
import type { RecordDetail, RecordLink } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { AGENDA_TYPE_LABELS, KIND_LABELS, statusBadgeVariant, STATUS_LABELS } from '../../features/records/format';
import {
  cacheRecordDetail,
  getCachedRecord,
  notifyRecordsChanged,
  onRecordsChanged,
} from '../../features/records/recordCache';
import { useWorkspaceStore } from '../../stores/workspace';
import { UiBadge, UiButton, UiCloseButton, UiDialog, UiSkeleton, UiTag } from '../ui';
import { parseEndpoint } from '../layout/drawerStackUtils';
import DeletePreviewDialog from './DeletePreviewDialog.vue';
import RecordForm from './RecordForm.vue';
import MaterialSourcePanel from '../../features/ai/MaterialSourcePanel.vue';

const props = defineProps<{
  endpoint: string;
  depth: number;
  stackedUnder?: boolean;
}>();

const emit = defineEmits<{
  'request-close': [];
  edit: [item: RecordDetail | null];
  openRef: [ref: string];
}>();

const workspace = useWorkspaceStore();
const toast = useToast();
const panelRef = ref<HTMLElement | null>(null);
const formRef = ref<{
  save: () => Promise<boolean>;
  getFeedback?: () => { state: string; notice: string; dirty: boolean };
} | null>(null);
const formSaving = ref(false);
const formFeedback = computed(() => formRef.value?.getFeedback?.() ?? { state: 'idle', notice: '', dirty: false });
const editing = ref(false);
const formDirty = ref(false);
const deleteOpen = ref(false);
const dirtyConfirmOpen = ref(false);
const dirtySaving = ref(false);
const closeRequested = ref(false);
const justSaved = ref(false);
const sourceBlockOpen = ref(false);
let savedBadgeTimer: ReturnType<typeof setTimeout> | null = null;

const state = reactive<{
  item: RecordDetail | null;
  loading: boolean;
  error: string;
  wsRevision: number;
}>({ item: null, loading: true, error: '', wsRevision: 0 });

const inflight = new Map<string, Promise<void>>();
let loadToken = 0;

async function fetchAndApply(force = false) {
  const ep = parseEndpoint(props.endpoint);
  if (!ep) {
    state.item = null;
    state.loading = false;
    state.error = '记录地址无效';
    return;
  }
  const token = ++loadToken;
  if (!state.item) state.loading = true;
  state.error = '';
  try {
    const res = await apiClient.get<RecordDetail>(`/records/${ep.kind}/${ep.id}`, force ? { params: { _ts: Date.now() } } : {});
    if (token !== loadToken) return;
    if (res.data) {
      state.item = res.data;
      state.wsRevision = res.revision ?? getWorkspaceRevision();
      cacheRecordDetail(res.data, state.wsRevision);
      if (res.revision) workspace.applyRevision(res.revision);
    }
    state.loading = false;
  } catch (err) {
    if (token !== loadToken) return;
    state.loading = false;
    if (!state.item) state.error = err instanceof Error ? err.message : '记录加载失败';
  }
}

function loadDetail(force = false) {
  const key = props.endpoint;
  const running = inflight.get(key);
  if (running && !force) return running;
  const p = fetchAndApply(force).finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}

watch(
  () => props.endpoint,
  (next, prev) => {
    closeRequested.value = false;
    dirtyConfirmOpen.value = false;
    if (prev && formDirty.value) toast.info('未保存草稿已保留在本地');
    editing.value = false;
    formDirty.value = false;
    sourceBlockOpen.value = false;
    const cached = getCachedRecord(next);
    state.item = cached?.item ?? null;
    state.wsRevision = cached?.workspaceRevision ?? 0;
    state.error = '';
    void loadDetail();
  },
  { immediate: true },
);

const stopSubscribe = onRecordsChanged((event) => {
  if (event.deletedKeys?.includes(props.endpoint)) {
    if (!editing.value) emit('request-close');
    return;
  }
  for (const row of event.upserts ?? []) {
    if (`${row.kind}:${row.id}` === props.endpoint && state.item && !formDirty.value) {
      state.item = { ...state.item, ...row };
      if (event.workspaceRevision) state.wsRevision = event.workspaceRevision;
    }
  }
});

onBeforeUnmount(() => {
  stopSubscribe();
  if (savedBadgeTimer) clearTimeout(savedBadgeTimer);
});

const item = computed(() => state.item);
const kindLabel = computed(() => KIND_LABELS[item.value?.kind ?? parseEndpoint(props.endpoint)?.kind ?? ''] ?? '记录');
const title = computed(() => item.value?.title || props.endpoint);
const statusLabel = computed(() => STATUS_LABELS[item.value?.status ?? ''] ?? item.value?.status ?? '—');

const moduleLabel = computed(() => {
  const current = item.value;
  if (!current) return '—';
  if (current.module_name) return current.module_name;
  return workspace.modules.find((m) => m.id === current.module_id)?.name ?? '—';
});

const stageLabel = computed(() => {
  const current = item.value;
  if (!current) return '—';
  if (current.stage_name) return current.stage_name;
  for (const mod of workspace.modules) {
    const found = (mod.stages ?? []).find((s) => s.id === current.stage_id);
    if (found) return found.name;
  }
  return '—';
});

const progressItems = computed(() => (Array.isArray(item.value?.progress) ? item.value.progress : []));

const relatedLinks = computed(() => {
  const links = Array.isArray(item.value?.links) ? item.value.links : [];
  const current = item.value;
  if (!current) return [];
  const result: Array<{ ref: string; label: string; type: string }> = [];
  for (const link of links) {
    let targetRef: string | null = null;
    let targetKind = '';
    if (link.src_kind === current.kind && Number(link.src_id) === current.id) {
      targetRef = `${link.dst_kind}:${link.dst_id}`;
      targetKind = link.dst_kind;
    } else if (link.dst_kind === current.kind && Number(link.dst_id) === current.id) {
      targetRef = `${link.src_kind}:${link.src_id}`;
      targetKind = link.src_kind;
    }
    if (targetRef && !result.some((r) => r.ref === targetRef)) {
      result.push({ ref: targetRef, label: `${KIND_LABELS[targetKind] ?? targetKind} #${targetRef.split(':')[1]}`, type: link.type });
    }
  }
  return result;
});

function toggleEdit() {
  editing.value = !editing.value;
  if (editing.value) emit('edit', item.value);
}

async function saveRecord(): Promise<boolean> {
  if (!formRef.value || formSaving.value) return false;
  formSaving.value = true;
  try {
    return Boolean(await formRef.value.save());
  } finally {
    formSaving.value = false;
  }
}

function requestClose() {
  if (closeRequested.value || formSaving.value || dirtyConfirmOpen.value) return;
  if (formDirty.value) {
    dirtyConfirmOpen.value = true;
    return;
  }
  confirmCloseNow();
}

function confirmCloseNow() {
  if (closeRequested.value) return;
  closeRequested.value = true;
  dirtyConfirmOpen.value = false;
  emit('request-close');
}

function onDirtyDiscard() {
  toast.info('未保存草稿已保留在本地');
  confirmCloseNow();
}

async function onDirtySave() {
  if (dirtySaving.value) return;
  dirtySaving.value = true;
  try {
    await saveRecord();
    dirtyConfirmOpen.value = false;
  } finally {
    dirtySaving.value = false;
  }
}

function onFormSaved(updated: RecordDetail, wsRev: number) {
  state.item = updated;
  state.wsRevision = wsRev;
  editing.value = false;
  formDirty.value = false;
  justSaved.value = true;
  if (savedBadgeTimer) clearTimeout(savedBadgeTimer);
  savedBadgeTimer = setTimeout(() => { justSaved.value = false; }, 3000);
  confirmCloseNow();
}

function focusPanel() {
  panelRef.value?.focus();
}

defineExpose({ focusPanel, panelRef, requestClose });
</script>

<template>
  <div
    ref="panelRef"
    role="dialog"
    :aria-modal="!stackedUnder"
    :aria-label="title"
    :aria-busy="state.loading || undefined"
    tabindex="-1"
    class="record-drawer glass-surface ui-drawer-panel ui-drawer-panel--md drawer-panel-enter-active"
    :class="{ 'drawer-panel--stacked-under': stackedUnder }"
    :style="{ zIndex: 1101 + depth }"
    :inert="stackedUnder || undefined"
    :data-endpoint="endpoint"
    :data-depth="depth"
  >
    <header class="ui-drawer-header drawer-header">
      <UiCloseButton label="关闭抽屉" class="record-close-btn" @click.stop="requestClose" />
      <div class="drawer-title-wrap">
        <UiBadge variant="info">{{ kindLabel }}</UiBadge>
        <h2 class="drawer-title ui-drawer-title">{{ title }}</h2>
      </div>
    </header>

    <div class="drawer-body ui-drawer-body" :class="{ 'is-editing': editing }">
      <UiSkeleton v-if="state.loading && !item" :lines="7" />
      <div v-else-if="state.error && !item" class="drawer-error">
        <p role="alert" class="ui-field-error">{{ state.error }}</p>
        <UiButton size="sm" variant="secondary" @click="loadDetail(true)">重试</UiButton>
      </div>

      <RecordForm
        v-else-if="item && editing"
        :key="`${item.kind}:${item.id}:${editing}`"
        ref="formRef"
        :item="item"
        :base-workspace-revision="state.wsRevision"
        :stacked-under="stackedUnder"
        :external-footer="true"
        @saved="onFormSaved"
        @cancel="editing = false"
        @open-ref="(r) => emit('openRef', r)"
        @dirty-change="formDirty = $event"
      />

      <template v-else-if="item">
        <div class="drawer-status-row">
          <UiBadge :variant="statusBadgeVariant(item.status)" :data-status="item.status">{{ statusLabel }}</UiBadge>
          <UiTag v-if="item.need_info">信息待补</UiTag>
          <UiBadge v-if="justSaved" variant="ok" data-testid="drawer-saved-flag">已保存</UiBadge>
          <span class="drawer-ref tabular">{{ endpoint }}</span>
          <span class="drawer-rev tabular" data-testid="drawer-record-rev">rev {{ item.revision }}</span>
        </div>

        <dl class="summary-grid" data-testid="drawer-summary">
          <div class="summary-row summary-full">
            <dt>标题</dt>
            <dd>{{ item.title || '—' }}</dd>
          </div>
          <div class="summary-row">
            <dt>状态</dt>
            <dd>{{ statusLabel }}</dd>
          </div>
          <div class="summary-row">
            <dt>负责人</dt>
            <dd>{{ item.owner || '—' }}</dd>
          </div>
          <div class="summary-row">
            <dt>模块</dt>
            <dd>{{ moduleLabel }}</dd>
          </div>
          <div class="summary-row">
            <dt>阶段</dt>
            <dd>{{ stageLabel }}</dd>
          </div>
          <div class="summary-row">
            <dt>计划日期</dt>
            <dd class="tabular">{{ item.plan_start || '—' }}</dd>
          </div>
          <div class="summary-row">
            <dt>截止日期</dt>
            <dd class="tabular">{{ item.due_date || item.due || '—' }}</dd>
          </div>
          <template v-if="item.kind === 'task'">
            <div class="summary-row">
              <dt>完成日期</dt>
              <dd class="tabular">{{ item.actual_date || '—' }}</dd>
            </div>
            <div class="summary-row">
              <dt>结果</dt>
              <dd class="md-content" v-safe-html="item.result || '—'"></dd>
            </div>
          </template>
          <template v-else-if="item.kind === 'risk'">
            <div class="summary-row">
              <dt>风险日期</dt>
              <dd class="tabular">{{ item.due || '—' }}</dd>
            </div>
            <div class="summary-row summary-full">
              <dt>应对措施</dt>
              <dd class="md-content" v-safe-html="item.action || '—'"></dd>
            </div>
          </template>
          <template v-else>
            <div class="summary-row">
              <dt>事项类型</dt>
              <dd>{{ AGENDA_TYPE_LABELS[String(item.agenda_type)] || '—' }}</dd>
            </div>
            <div class="summary-row">
              <dt>完成日期</dt>
              <dd class="tabular">{{ item.done_date || '—' }}</dd>
            </div>
            <div class="summary-row summary-full">
              <dt>结论</dt>
              <dd class="md-content" v-safe-html="item.conclusion || '—'"></dd>
            </div>
          </template>
        </dl>

        <div v-if="item.kind !== 'risk' && item.detail" class="drawer-section rich-summary md-content" v-safe-html="item.detail" />
        <div v-else-if="item.kind === 'risk' && item.desc" class="drawer-section rich-summary md-content" v-safe-html="item.desc"></div>

        <section class="drawer-section" aria-label="进展">
          <h3 class="section-heading">进展</h3>
          <ul v-if="progressItems.length" class="progress-list">
            <li v-for="entry in progressItems" :key="String(entry.id)">
              <span v-if="entry.date || entry.entry_date" class="progress-date tabular">{{ entry.date || entry.entry_date }}</span>
              <div class="progress-body md-content" v-safe-html="entry.body"></div>
            </li>
          </ul>
          <p v-else class="empty-inline">暂无进展</p>
        </section>

        <section v-if="relatedLinks.length" class="drawer-section" aria-label="关联记录">
          <h3 class="section-heading">关联记录</h3>
          <div class="related-links">
            <UiButton
              v-for="link in relatedLinks"
              :key="link.ref"
              size="sm"
              variant="secondary"
              :data-open-ref="link.ref"
              @click="emit('openRef', link.ref)"
            >{{ link.label }}</UiButton>
          </div>
        </section>

        <details
          :key="endpoint"
          class="drawer-section material-source-details"
          data-testid="record-source-details"
          @toggle="sourceBlockOpen = ($event.target as HTMLDetailsElement).open"
        >
          <summary class="source-summary">材料来源</summary>
          <MaterialSourcePanel v-if="sourceBlockOpen" :target-kind="item.kind" :target-id="item.id" />
        </details>
      </template>
    </div>

    <footer class="ui-drawer-footer record-drawer-footer">
      <div class="record-footer-start">
        <UiButton v-if="item" size="sm" variant="danger" data-testid="drawer-delete-btn" aria-label="删除记录" @click="deleteOpen = true">删除</UiButton>
        <span v-if="editing" class="save-feedback" aria-live="polite">
          <span v-if="formFeedback.state === 'saved'" class="save-ok" data-testid="form-saved-flag">✓ {{ formFeedback.notice }}</span>
          <span v-else-if="formFeedback.dirty" class="save-dirty">未保存</span>
          <span v-else-if="formFeedback.notice" class="save-muted">{{ formFeedback.notice }}</span>
        </span>
      </div>
      <template v-if="editing">
        <UiButton size="sm" variant="secondary" :disabled="formSaving" @click="editing = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="formSaving" data-testid="form-save-btn" @click="saveRecord">保存</UiButton>
      </template>
      <UiButton v-else size="sm" variant="primary" :disabled="state.loading || !item" data-testid="drawer-edit-btn" @click="toggleEdit">编辑</UiButton>
    </footer>

    <DeletePreviewDialog
      :open="deleteOpen"
      :target="item ? { kind: item.kind, id: item.id, name: item.title } : null"
      @update:open="(v) => { deleteOpen = v; }"
      @deleted="() => { notifyRecordsChanged({ deletedKeys: [endpoint] }); toast.success('已删除'); confirmCloseNow(); }"
    />

    <UiDialog
      :open="dirtyConfirmOpen"
      title="保存对当前记录的修改？"
      variant="alert"
      @update:open="(v) => { dirtyConfirmOpen = v; }"
    >
      <p>当前记录有未保存的修改。你可以继续编辑、放弃修改，或保存后关闭。</p>
      <template #footer>
        <UiButton variant="secondary" data-dirty-action="stay" data-testid="record-dirty-stay" :disabled="dirtySaving" @click="dirtyConfirmOpen = false">继续编辑</UiButton>
        <UiButton variant="secondary" data-dirty-action="discard" data-testid="record-dirty-discard" :disabled="dirtySaving" @click="onDirtyDiscard">放弃修改</UiButton>
        <UiButton variant="primary" data-dirty-action="save" data-testid="record-dirty-save" :loading="dirtySaving" :disabled="dirtySaving" @click="onDirtySave">{{ dirtySaving ? '保存中…' : '保存并关闭' }}</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.record-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: 560px;
  max-width: 100vw;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  border-radius: 0;
  border-top: 0;
  border-right: 0;
  border-bottom: 0;
  background-color: var(--glass-strong);
  outline: none;
  transition: transform var(--motion-base) var(--ease-standard), opacity var(--motion-base) var(--ease-standard);
}
.record-drawer:focus-visible { outline: none; box-shadow: var(--shadow-pop), inset 2px 0 0 var(--focus-ring); }
.drawer-panel--stacked-under { pointer-events: auto; }
.drawer-header { flex-shrink: 0; }
.drawer-title-wrap { display: flex; flex: 1 1 auto; align-items: center; gap: var(--space-3); min-width: 0; }
.drawer-title { margin: 0; font-size: var(--fs-lg); line-height: 24px; color: var(--ink); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.record-footer-start { display: flex; align-items: center; gap: var(--space-4); min-width: 0; margin-right: auto; }
.save-feedback { font-size: var(--fs-xs); color: var(--secondary); white-space: nowrap; }
.save-ok { color: var(--ok); font-weight: 600; }
.save-dirty { color: var(--warn); }
.save-muted { color: var(--muted); }
.drawer-body { background: var(--surface); min-height: 0; position: relative; }
.drawer-status-row { display: flex; align-items: center; gap: var(--space-3); margin-bottom: var(--space-4); flex-wrap: wrap; }
.drawer-ref { font-size: var(--fs-xs); color: var(--muted); }
.drawer-rev { font-size: var(--fs-xs); color: var(--secondary); margin-left: auto; }
.drawer-error { display: flex; flex-direction: column; align-items: flex-start; gap: var(--space-4); }
.summary-grid { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-4) var(--space-6); margin: 0; padding: var(--space-4); background-color: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-card); }
.summary-row dt { font-size: var(--fs-xs); color: var(--muted); margin-bottom: var(--space-1); }
.summary-row dd { margin: 0; color: var(--text); font-size: var(--fs-md); overflow-wrap: anywhere; }
.summary-full { grid-column: 1 / -1; }
.drawer-section { margin-top: var(--space-5); }
.section-heading { margin: 0 0 var(--space-3); font-size: var(--fs-md); color: var(--ink); font-weight: 600; }
.progress-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.progress-list li { padding: var(--space-3) var(--space-4); background-color: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-sm); }
.progress-date { font-size: var(--fs-xs); color: var(--muted); }
.related-links { display: flex; flex-wrap: wrap; gap: var(--space-3); }
.rich-summary { padding: var(--space-4); background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); line-height: 1.6; font-size: var(--fs-md); }
.empty-inline { margin: 0; color: var(--muted); font-size: var(--fs-sm); }
.source-summary { font-size: var(--fs-md); color: var(--ink); font-weight: 600; cursor: pointer; }
.source-summary:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; border-radius: var(--radius-sm); }
</style>
