<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { useRoute } from 'vue-router';
import { ApiError } from '../api/client';
import { freshWorkspaceRevision } from '../api/ai';
import {
  deleteRequirement,
  fetchRequirements,
  saveRequirement,
} from '../api/requirements';
import type { RequirementItem, RequirementLink } from '../api/requirements';
import { useWorkspaceStore } from '../stores/workspace';
import { UiBadge, UiButton, UiDialog, UiEmptyState, UiTag } from '../components/ui';
import {
  REQ_LINK_TYPE_LABELS,
  REQ_STATUS_LABELS,
  applyRequirementStatusChange,
  buildRequirementSavePayload,
  generateRequirementId,
  requirementFieldRules,
  todayIso,
  validateRequirementForm,
} from '../features/requirements/requirementLogic';
import type { RequirementFormState } from '../features/requirements/requirementLogic';

const route = useRoute();
const workspace = useWorkspaceStore();

const items = ref<RequirementItem[]>([]);
const allLinks = ref<RequirementLink[]>([]);
const linksDraft = ref<RequirementLink[]>([]);
const progress = ref<Array<{ id: string; date: string; body: string }>>([]);
const selectedId = ref<string>('');
const isCreate = ref(false);
const loading = ref(true);
const saving = ref(false);

const filterStatus = ref('');
const filterModule = ref('');
const searchQuery = ref(typeof route.query.q === 'string' ? route.query.q : '');

const form = reactive<RequirementFormState>({
  id: '', title: '', requester: '', proposed_at: todayIso(), description: '', status: 'review', version: '', reason: '', module_id: null,
});
const fieldErrors = reactive<Record<string, string>>({});
const bannerError = ref('');
const lastWas412 = ref(false);
const noticeMsg = ref('');

const linkType = ref('depends');
const linkTarget = ref('');
const deleteOpen = ref(false);
const deleting = ref(false);

const modules = computed(() => workspace.modules);
const rules = computed(() => requirementFieldRules(form.status));

const filteredItems = computed(() => {
  const q = searchQuery.value.trim().toLowerCase();
  return items.value.filter((it) => {
    if (filterStatus.value && it.status !== filterStatus.value) return false;
    if (filterModule.value && String(it.module_id) !== String(filterModule.value)) return false;
    if (q && !`${it.title} ${it.id} ${it.requester}`.toLowerCase().includes(q)) return false;
    return true;
  });
});

const visibleLinks = computed(() => linksDraft.value.filter((l) => l.from === form.id || l.to === form.id));

function clearErrors() {
  for (const k of Object.keys(fieldErrors)) delete fieldErrors[k];
  bannerError.value = '';
  lastWas412.value = false;
}

function assignFormFromItem(it: RequirementItem) {
  form.id = it.id;
  form.title = it.title;
  form.requester = it.requester;
  form.proposed_at = (it.proposed_at || '').slice(0, 10);
  form.description = it.description;
  form.status = it.status;
  form.version = it.version || '';
  form.reason = it.reason || '';
  form.module_id = Number(it.module_id);
  progress.value = Array.isArray(it.progress) ? it.progress.map((p) => ({ ...p })) : [];
  linksDraft.value = allLinks.value.map((l) => ({ ...l }));
}

async function loadAll(keepSelection = true) {
  loading.value = true;
  try {
    const res = await fetchRequirements();
    items.value = res.data.items ?? [];
    allLinks.value = res.data.links ?? [];
    linksDraft.value = allLinks.value.map((l) => ({ ...l }));
    if (!keepSelection || (!selectedId.value && !isCreate.value)) {
      const first = items.value[0];
      if (first) {
        selectedId.value = first.id;
        isCreate.value = false;
        assignFormFromItem(first);
      } else {
        startCreate();
      }
    } else if (selectedId.value && !isCreate.value) {
      const found = items.value.find((i) => i.id === selectedId.value);
      if (found) assignFormFromItem(found);
    }
  } catch (err) {
    bannerError.value = err instanceof Error ? err.message : '需求加载失败';
  } finally {
    loading.value = false;
  }
}

function selectRequirement(it: RequirementItem) {
  clearErrors();
  noticeMsg.value = '';
  selectedId.value = it.id;
  isCreate.value = false;
  assignFormFromItem(it);
}

function startCreate() {
  clearErrors();
  noticeMsg.value = '';
  isCreate.value = true;
  selectedId.value = '';
  Object.assign(form, {
    id: generateRequirementId(),
    title: '',
    requester: '',
    proposed_at: todayIso(),
    description: '',
    status: 'review',
    version: '',
    reason: '',
    module_id: modules.value[0]?.id ?? null,
  });
  progress.value = [];
}

function onStatusChange(next: string) {
  const updated = applyRequirementStatusChange({ ...form }, next);
  form.status = updated.status;
  form.version = updated.version;
  form.reason = updated.reason;
  delete fieldErrors.version;
  delete fieldErrors.reason;
}

function onGenId() {
  if (isCreate.value) form.id = generateRequirementId();
}

function addLink() {
  clearErrors();
  if (isCreate.value) {
    bannerError.value = '请先保存需求，再添加关系';
    return;
  }
  if (!linkTarget.value) return;
  const edge = { from: form.id, to: linkTarget.value, type: linkType.value };
  if (linksDraft.value.some((l) => l.from === edge.from && l.to === edge.to && l.type === edge.type)) {
    bannerError.value = '该关系已存在';
    return;
  }
  linksDraft.value = [...linksDraft.value, edge];
}

function removeLink(edge: RequirementLink) {
  linksDraft.value = linksDraft.value.filter((l) => !(l.from === edge.from && l.to === edge.to && l.type === edge.type));
}

async function onSave() {
  if (saving.value) return;
  clearErrors();
  noticeMsg.value = '';
  const localErrors = validateRequirementForm(form);
  if (Object.keys(localErrors).length) {
    Object.assign(fieldErrors, localErrors);
    bannerError.value = Object.values(localErrors).join('；');
    return;
  }
  saving.value = true;
  try {
    const rev = await freshWorkspaceRevision();
    const payload = buildRequirementSavePayload(form, isCreate.value ? undefined : progress.value);
    const res = await saveRequirement(payload, linksDraft.value, isCreate.value, rev);
    items.value = items.value.some((it) => it.id === res.data.item.id)
      ? items.value.map((it) => (it.id === res.data.item.id ? res.data.item : it))
      : [...items.value, res.data.item];
    allLinks.value = res.data.links ?? linksDraft.value;
    selectedId.value = res.data.item.id;
    isCreate.value = false;
    assignFormFromItem(res.data.item);
    noticeMsg.value = '需求已保存';
  } catch (err) {
    if (err instanceof ApiError) {
      bannerError.value = err.message;
      if (err.status === 412) lastWas412.value = true;
      const details = (err.details ?? {}) as { fields?: Array<{ field?: string; message?: string }> };
      for (const f of details.fields ?? []) {
        if (f.field && f.field in form) fieldErrors[f.field] = f.message || err.message;
      }
    } else {
      bannerError.value = err instanceof Error ? err.message : '保存失败';
    }
  } finally {
    saving.value = false;
  }
}

async function onReloadAfterConflict() {
  lastWas412.value = false;
  const prevSelected = selectedId.value;
  isCreate.value = false;
  selectedId.value = prevSelected;
  await loadAll(true);
}

async function onConfirmDelete() {
  if (deleting.value || !selectedId.value) return;
  deleting.value = true;
  try {
    const rev = await freshWorkspaceRevision();
    await deleteRequirement(selectedId.value, rev);
    deleteOpen.value = false;
    const idx = items.value.findIndex((i) => i.id === selectedId.value);
    items.value = items.value.filter((i) => i.id !== selectedId.value);
    allLinks.value = allLinks.value.filter((l) => l.from !== selectedId.value && l.to !== selectedId.value);
    const next = items.value[Math.max(0, idx - 1)] ?? items.value[0];
    if (next) selectRequirement(next);
    else startCreate();
  } catch (err) {
    bannerError.value = err instanceof Error ? err.message : '删除失败';
    deleteOpen.value = false;
  } finally {
    deleting.value = false;
  }
}

function statusVariant(status: string) {
  if (status === 'scheduled') return 'ok' as const;
  if (status === 'discarded') return 'neutral' as const;
  if (status === 'deferred') return 'warn' as const;
  return 'info' as const;
}

onMounted(async () => {
  if (!workspace.modules.length) {
    const { apiClient } = await import('../api/client');
    const res = await apiClient.bootstrap();
    workspace.applyBootstrap(res.data, res.revision ?? undefined);
  }
  await loadAll(false);
});
</script>

<template>
  <div class="requirements-page" data-view="requirements">
    <header class="req-header">
      <h1 class="req-title">需求池</h1>
      <UiButton size="sm" variant="primary" data-testid="req-new-btn" @click="startCreate">新建需求</UiButton>
    </header>

    <div class="req-layout">
      <aside class="req-sidebar surface-card" aria-label="需求列表与筛选">
        <div class="filters">
          <label class="filter-label">状态
            <select v-model="filterStatus" class="filter-select" aria-label="状态筛选" data-testid="req-filter-status">
              <option value="">全部</option>
              <option value="review">评审中</option>
              <option value="scheduled">已排期</option>
              <option value="deferred">已延期</option>
              <option value="discarded">已废弃</option>
            </select>
          </label>
          <label class="filter-label">模块
            <select v-model="filterModule" class="filter-select" aria-label="模块筛选" data-testid="req-filter-module">
              <option value="">全部模块</option>
              <option v-for="m in modules" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
            </select>
          </label>
          <input v-model="searchQuery" type="search" class="filter-search" placeholder="搜索标题 / 编号 / 提出人" aria-label="搜索需求" data-testid="req-search" />
        </div>
        <UiEmptyState v-if="!loading && !filteredItems.length" title="无匹配需求" action-label="新建需求" @action="startCreate" />
        <ul v-else class="req-list" data-testid="req-list">
          <li v-for="it in filteredItems" :key="it.id">
            <button type="button" class="req-item" :class="{ 'is-active': selectedId === it.id }" :data-req-id="it.id" @click="selectRequirement(it)">
              <div class="req-item-top">
                <span class="req-item-title">{{ it.title }}</span>
                <UiBadge :variant="statusVariant(it.status)" :data-status="it.status">{{ REQ_STATUS_LABELS[it.status] ?? it.status }}</UiBadge>
              </div>
              <div class="req-item-meta">
                <span class="tabular">{{ it.id }}</span>
                <span>{{ it.requester }}</span>
                <UiTag v-if="it.version">{{ it.version }}</UiTag>
              </div>
            </button>
          </li>
        </ul>
      </aside>

      <section class="req-editor surface-card" aria-label="需求详情编辑">
        <UiEmptyState v-if="loading" title="正在加载需求" loading compact>
          <template #actions><span /></template>
        </UiEmptyState>
        <form v-else class="req-form" @submit.prevent="onSave">
          <div class="form-head">
            <h2 class="form-heading">{{ isCreate ? '新建需求' : `需求 ${form.id}` }}</h2>
            <UiButton v-if="!isCreate && selectedId" size="sm" variant="ghost" data-testid="req-delete-btn" @click="deleteOpen = true">删除</UiButton>
          </div>

          <div v-if="bannerError" class="req-error-banner" role="alert" data-testid="req-error">
            <span>{{ bannerError }}</span>
            <UiButton v-if="lastWas412" size="sm" variant="secondary" data-testid="req-reload-btn" @click="onReloadAfterConflict">刷新重载</UiButton>
          </div>
          <p v-if="noticeMsg" class="req-notice" aria-live="polite" data-testid="req-saved-notice">{{ noticeMsg }}</p>

          <div class="form-grid-2">
            <div class="field-cell">
              <label class="field-label">需求编号
                <input v-model="form.id" type="text" class="form-input" :readonly="!isCreate" data-testid="req-id" />
              </label>
              <UiButton v-if="isCreate" size="sm" variant="ghost" @click="onGenId">生成编号</UiButton>
              <p v-if="fieldErrors.id" class="field-err" role="alert">{{ fieldErrors.id }}</p>
            </div>
            <label class="field-label">状态
              <select :value="form.status" class="form-input" data-testid="req-status" @change="onStatusChange(($event.target as HTMLSelectElement).value)">
                <option value="review">评审中</option>
                <option value="scheduled">已排期</option>
                <option value="deferred">已延期</option>
                <option value="discarded">已废弃</option>
              </select>
            </label>
            <label class="field-label span-2">需求标题
              <input v-model="form.title" type="text" class="form-input" data-testid="req-title" />
              <span v-if="fieldErrors.title" class="field-err" role="alert">{{ fieldErrors.title }}</span>
            </label>
            <label class="field-label">提出人
              <input v-model="form.requester" type="text" class="form-input" data-testid="req-requester" />
              <span v-if="fieldErrors.requester" class="field-err" role="alert">{{ fieldErrors.requester }}</span>
            </label>
            <label class="field-label">提出日期
              <input v-model="form.proposed_at" type="date" class="form-input" data-testid="req-proposed-at" />
              <span v-if="fieldErrors.proposed_at" class="field-err" role="alert">{{ fieldErrors.proposed_at }}</span>
            </label>
            <label class="field-label">所属模块
              <select :value="form.module_id ?? ''" class="form-input" data-testid="req-module" @change="form.module_id = ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null">
                <option value="">请选择模块</option>
                <option v-for="m in modules" :key="m.id" :value="m.id">{{ m.name }}</option>
              </select>
              <span v-if="fieldErrors.module_id" class="field-err" role="alert">{{ fieldErrors.module_id }}</span>
            </label>
            <label v-if="rules.showVersion" class="field-label" data-testid="req-version-wrap">目标版本
              <input v-model="form.version" type="text" class="form-input" data-testid="req-version" />
              <span v-if="fieldErrors.version" class="field-err" role="alert">{{ fieldErrors.version }}</span>
            </label>
            <label v-if="rules.showReason" class="field-label" data-testid="req-reason-wrap">废弃原因
              <input v-model="form.reason" type="text" class="form-input" data-testid="req-reason" />
              <span v-if="fieldErrors.reason" class="field-err" role="alert">{{ fieldErrors.reason }}</span>
            </label>
            <label class="field-label span-2">需求描述
              <textarea v-model="form.description" rows="4" class="form-textarea" data-testid="req-description" />
              <span v-if="fieldErrors.description" class="field-err" role="alert">{{ fieldErrors.description }}</span>
            </label>
          </div>

          <div v-if="!isCreate && progress.length" class="progress-section" aria-label="需求进展">
            <h3 class="sub-h">版本进展记录</h3>
            <ul class="prog-list">
              <li v-for="p in progress" :key="p.id"><span class="tabular">{{ p.date }}</span> · {{ p.body }}</li>
            </ul>
          </div>

          <section class="links-section" aria-label="需求关系">
            <h3 class="sub-h">需求关系</h3>
            <div v-if="!isCreate" class="link-add-bar">
              <select v-model="linkType" class="form-input link-type-select" aria-label="关系类型" data-testid="req-link-type">
                <option v-for="(label, t) in REQ_LINK_TYPE_LABELS" :key="t" :value="t">{{ label }} {{ t }}</option>
              </select>
              <select v-model="linkTarget" class="form-input" aria-label="目标需求" data-testid="req-link-target">
                <option value="">选择目标需求</option>
                <option v-for="it in items.filter((x) => x.id !== form.id)" :key="it.id" :value="it.id">{{ it.id }} · {{ it.title }}</option>
              </select>
              <UiButton type="button" size="sm" variant="secondary" data-testid="req-link-add" @click="addLink">添加关系</UiButton>
            </div>
            <ul v-if="visibleLinks.length" class="link-list">
              <li v-for="l in visibleLinks" :key="`${l.from}-${l.type}-${l.to}`" class="link-row-item">
                <span class="tabular">{{ l.from }}</span>
                <UiTag>{{ REQ_LINK_TYPE_LABELS[l.type] ?? l.type }}</UiTag>
                <span class="tabular">{{ l.to }}</span>
                <UiButton type="button" size="sm" variant="ghost" @click="removeLink(l)">移除</UiButton>
              </li>
            </ul>
          </section>

          <div class="save-bar">
            <UiButton type="submit" variant="primary" :loading="saving" data-testid="req-save-btn">保存</UiButton>
          </div>
        </form>
      </section>
    </div>

    <UiDialog v-model:open="deleteOpen" title="确认删除需求" width="380px">
      <p class="dialog-fact">删除需求 {{ form.id }}「{{ form.title }}」及其关联关系？</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="deleteOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" data-testid="req-confirm-delete" @click="onConfirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.requirements-page { padding: var(--space-5) var(--space-6); max-width: 1500px; margin: 0 auto; display: flex; flex-direction: column; gap: var(--space-4); }
.req-header { display: flex; align-items: center; justify-content: space-between; }
.req-title { margin: 0; font-size: var(--fs-xl); font-weight: 600; color: var(--ink); }
.req-layout { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: var(--space-4); align-items: start; }
.req-sidebar { overflow: hidden; display: flex; flex-direction: column; max-height: calc(100vh - 130px); }
.filters { padding: var(--space-3); border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: var(--space-2); }
.filter-label { display: flex; align-items: center; justify-content: space-between; font-size: var(--fs-xs); color: var(--secondary); gap: var(--space-2); }
.filter-select, .filter-search { height: 30px; padding: 0 var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-xs); }
.filter-select { flex: 1; max-width: 220px; }
.req-list { list-style: none; margin: 0; padding: var(--space-2); overflow-y: auto; display: flex; flex-direction: column; gap: var(--space-1); }
.req-item { width: 100%; text-align: left; padding: var(--space-3); border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; cursor: pointer; display: flex; flex-direction: column; gap: var(--space-2); }
.req-item:hover { background: var(--neutral-soft); }
.req-item.is-active { background: var(--accent-soft); border-color: var(--primary); }
.req-item-top { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.req-item-title { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.req-item-meta { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-xs); color: var(--secondary); }
.req-editor { padding: var(--space-5); min-width: 0; }
.req-form { display: flex; flex-direction: column; gap: var(--space-4); }
.form-head { display: flex; align-items: center; justify-content: space-between; }
.form-heading { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.req-error-banner { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); flex-wrap: wrap; padding: var(--space-3) var(--space-4); border: 1px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-soft); color: var(--danger); font-size: var(--fs-sm); }
.req-notice { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.form-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: var(--space-4); }
.span-2 { grid-column: span 2; }
.field-cell { display: flex; align-items: flex-end; gap: var(--space-2); }
.field-cell .field-label { flex: 1; }
.field-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.form-input { width: 100%; box-sizing: border-box; height: 34px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); }
.form-input[readonly] { background: var(--neutral-soft); color: var(--secondary); }
.form-input:focus-visible, .form-textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.form-textarea { width: 100%; box-sizing: border-box; padding: var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); font-family: inherit; }
.field-err { font-size: var(--fs-xs); color: var(--danger); }
.sub-h { margin: 0 0 var(--space-2); font-size: var(--fs-md); color: var(--ink); }
.progress-section { border-top: 1px solid var(--line); padding-top: var(--space-3); }
.prog-list { margin: 0; padding-left: var(--space-5); font-size: var(--fs-xs); color: var(--text); display: flex; flex-direction: column; gap: 4px; }
.links-section { border-top: 1px solid var(--line); padding-top: var(--space-3); }
.link-add-bar { display: grid; grid-template-columns: 180px minmax(0, 1fr) auto; gap: var(--space-2); align-items: center; }
.link-list { list-style: none; padding: 0; margin: var(--space-2) 0 0; display: flex; flex-direction: column; gap: var(--space-1); }
.link-row-item { display: flex; align-items: center; gap: var(--space-3); font-size: var(--fs-xs); color: var(--text); padding: 4px 0; border-bottom: 1px solid var(--line); }
.save-bar { display: flex; justify-content: flex-end; border-top: 1px solid var(--line); padding-top: var(--space-3); }
.dialog-fact { margin: 0; font-size: var(--fs-sm); color: var(--text); }
@media (max-width: 960px) { .req-layout { grid-template-columns: 1fr; } }
</style>
