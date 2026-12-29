<script setup lang="ts">
import { computed } from 'vue';
import type { LibraryCategory, MaterialDetail, MaterialSummary, VersionFull } from '../../api/library';
import {
  UiBadge,
  UiButton,
  UiDropdownMenu,
  UiEmptyState,
  UiInput,
  UiSelect,
  UiSwitch,
  type DropdownItem,
  type SelectOption,
} from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import FileBrowser from './FileBrowser.vue';
import {
  LINK_TARGET_KINDS,
  MATERIAL_KINDS,
  formatBytes,
  formatVersionDate,
  linkTargetKindLabel,
  materialKindLabel,
  sortVersionsAsc,
  versionIndexBadge,
  versionModeLabel,
  type AddVersionFormState,
  type LinkFormState,
  type MaterialEditForm,
  type RelFormState,
  type ScanFormState,
} from './libraryLogic';

const props = withDefaults(
  defineProps<{
    detail: MaterialDetail | null;
    detailLoading?: boolean;
    categories: LibraryCategory[];
    otherMaterials: MaterialSummary[];
    editForm: MaterialEditForm;
    linkForm: LinkFormState;
    relForm: RelFormState;
    addVersionForm: AddVersionFormState;
    scanForm: ScanFormState;
    savingDetail: boolean;
    versionBusy: boolean;
    linkBusy: boolean;
    relBusy: boolean;
    editError: string;
    linkError: string;
    relError: string;
    actionError: string;
    actionMsg: string;
    scanResultMsg: string;
  }>(),
  { detailLoading: false },
);

const versionPanel = defineModel<'add' | 'scan' | null>('versionPanel', { required: true });
const addPanelMode = defineModel<'form' | 'browse'>('addPanelMode', { required: true });
const scanPanelMode = defineModel<'form' | 'browse'>('scanPanelMode', { required: true });

const emit = defineEmits<{
  'select-material': [id: number];
  'save-meta': [];
  'change-policy': [policy: string];
  'delete-material': [];
  'toggle-version-panel': [panel: 'add' | 'scan'];
  'submit-add-version': [];
  'submit-scan': [];
  reveal: [vid: number, action: 'reveal' | 'open'];
  'set-final': [v: VersionFull];
  'edit-version': [v: VersionFull];
  'delete-version': [v: VersionFull];
  'add-link': [];
  'remove-link': [linkId: number];
  'add-relation': [];
  'remove-relation': [relId: number];
  'ask-changes': [];
}>();

const workspace = useWorkspaceStore();

const sortedVersions = computed(() => sortVersionsAsc(props.detail?.versions ?? []));
const moduleOptions = computed(() => (Array.isArray(workspace.modules) ? workspace.modules : []));
const stageOptions = computed(() => (Array.isArray(workspace.stages) ? workspace.stages : []));

const kindOptions: SelectOption[] = MATERIAL_KINDS.map((k) => ({ value: k.value, label: k.label }));
const policyOptions: SelectOption[] = [
  { value: 'all', label: '全部版本' },
  { value: 'final', label: '仅最终版' },
];
const categoryOptions = computed<SelectOption[]>(() => [
  { value: 0, label: '未分类' },
  ...props.categories.map((cat) => ({ value: cat.id, label: cat.name })),
]);
const linkKindOptions: SelectOption[] = LINK_TARGET_KINDS.map((k) => ({ value: k.value, label: k.label }));
const linkModeOptions: SelectOption[] = [
  { value: 'latest', label: '跟随最新' },
  { value: 'final', label: '最终版' },
  { value: 'pinned', label: '锁定版本' },
];
const moduleSelectOptions = computed<SelectOption[]>(() =>
  moduleOptions.value.map((m) => ({ value: String(m.id), label: m.name })),
);
const stageSelectOptions = computed<SelectOption[]>(() =>
  stageOptions.value.map((s) => ({ value: String(s.id), label: s.name })),
);
const pinnedVersionOptions = computed<SelectOption[]>(() => [
  { value: 0, label: '选择版本', disabled: true },
  ...sortedVersions.value.map((v) => ({ value: v.id, label: v.version_label })),
]);
const relTargetOptions = computed<SelectOption[]>(() => [
  { value: 0, label: '选择目标资料', disabled: true },
  ...props.otherMaterials.map((m) => ({ value: m.id, label: m.title })),
]);

function onEditCategory(value: string | number) {
  const id = Number(value);
  props.editForm.category_id = id > 0 ? id : null;
}

function onLinkKind(value: string | number) {
  props.linkForm.target_kind = String(value) as LinkFormState['target_kind'];
}

function onLinkMode(value: string | number) {
  props.linkForm.version_mode = String(value) as LinkFormState['version_mode'];
}

function onPinnedVersion(value: string | number) {
  props.linkForm.pinned_version_id = Number(value) || null;
}

function onRelTarget(value: string | number) {
  props.relForm.dst_material_id = Number(value) || null;
}

function versionMoreItems(v: VersionFull): DropdownItem[] {
  return [
    { key: 'final', label: '设为最终版', disabled: Boolean(v.is_final) || props.versionBusy },
    { key: 'edit', label: '编辑' },
    { key: 'delete', label: '删除', danger: true },
  ];
}

function onVersionMore(v: VersionFull, item: DropdownItem) {
  if (item.key === 'final') {
    if (!v.is_final) emit('set-final', v);
  } else if (item.key === 'edit') {
    emit('edit-version', v);
  } else if (item.key === 'delete') {
    emit('delete-version', v);
  }
}
</script>

<template>
  <UiEmptyState
    v-if="!detail && !detailLoading"
    class="surface-card lib-detail-empty"
    title="选择资料查看版本与关联"
    data-testid="lib-detail-empty"
  />
  <p v-else-if="detailLoading && !detail" class="lib-muted lib-detail-loading" role="status">正在加载资料详情…</p>

  <div v-if="detail" class="surface-card lib-detail lib-select-scope" data-testid="lib-detail">
    <div class="lib-detail-head">
      <h2 class="lib-h2">{{ detail.title }}</h2>
      <UiButton size="sm" variant="danger" data-testid="lib-delete-material" @click="emit('delete-material')">删除资料</UiButton>
    </div>

    <div class="lib-meta-grid">
      <UiInput v-model="editForm.title" id="lib-edit-title" label="名称" data-testid="lib-edit-title" />
      <UiSelect :model-value="editForm.kind" :options="kindOptions" label="类型" id="lib-edit-kind" data-testid="lib-edit-kind" @update:model-value="editForm.kind = String($event)" />
      <UiSelect :model-value="editForm.category_id ?? 0" :options="categoryOptions" label="分类" id="lib-edit-category" data-testid="lib-edit-category" @update:model-value="onEditCategory" />
      <UiInput v-model="editForm.note" id="lib-edit-note" label="备注" data-testid="lib-edit-note" />
    </div>
    <div class="lib-meta-actions">
      <UiButton size="sm" variant="primary" :loading="savingDetail" data-testid="lib-save-material" @click="emit('save-meta')">保存资料</UiButton>
      <UiSelect
        :model-value="detail.version_policy === 'final' ? 'final' : 'all'"
        :options="policyOptions"
        label="版本策略"
        id="lib-detail-policy"
        data-testid="lib-detail-policy"
        class="lib-policy-field"
        @update:model-value="emit('change-policy', String($event))"
      />
    </div>
    <p v-if="editError" class="lib-error" role="alert">{{ editError }}</p>

    <div class="lib-section">
      <div class="lib-section-head">
        <h3 class="lib-h3">版本列表</h3>
        <span class="lib-muted">序号升序</span>
        <UiButton size="sm" variant="ghost" class="lib-head-right" data-testid="lib-ask-changes" @click="emit('ask-changes')">变化速览</UiButton>
      </div>
      <div class="lib-version-actions">
        <UiButton size="sm" variant="secondary" :aria-expanded="versionPanel === 'add'" data-testid="lib-add-version-btn" @click="emit('toggle-version-panel', 'add')">添加版本文件</UiButton>
        <UiButton size="sm" variant="secondary" :aria-expanded="versionPanel === 'scan'" data-testid="lib-scan-btn" @click="emit('toggle-version-panel', 'scan')">扫描文件夹收录</UiButton>
      </div>

      <div v-if="versionPanel === 'add'" class="lib-subpanel" data-testid="lib-add-version-panel">
        <template v-if="addPanelMode === 'form'">
          <div class="lib-inline-form">
            <UiInput v-model="addVersionForm.file_path" id="lib-add-version-path" label="文件路径" placeholder="磁盘文件路径" data-testid="lib-add-version-path" />
            <UiButton size="sm" variant="secondary" data-testid="lib-add-version-browse" @click="addPanelMode = 'browse'">浏览选择</UiButton>
          </div>
          <div class="lib-inline-form">
            <UiInput v-model="addVersionForm.version_label" id="lib-add-version-label" label="版本名（可选）" />
            <UiInput v-model="addVersionForm.tagsText" id="lib-add-version-tags" label="标签（逗号分隔）" />
            <UiButton size="sm" variant="primary" :loading="versionBusy" :disabled="!addVersionForm.file_path.trim()" data-testid="lib-add-version-submit" @click="emit('submit-add-version')">添加</UiButton>
          </div>
        </template>
        <template v-else>
          <div>
            <UiButton size="sm" variant="ghost" @click="addPanelMode = 'form'">返回填写</UiButton>
          </div>
          <FileBrowser mode="file" @select="addVersionForm.file_path = $event; addPanelMode = 'form'" />
        </template>
      </div>

      <div v-if="versionPanel === 'scan'" class="lib-subpanel" data-testid="lib-scan-panel">
        <template v-if="scanPanelMode === 'form'">
          <div class="lib-inline-form">
            <UiInput v-model="scanForm.folder_path" id="lib-scan-path" label="文件夹路径" placeholder="文件夹路径" data-testid="lib-scan-path" />
            <UiButton size="sm" variant="secondary" @click="scanPanelMode = 'browse'">选择文件夹</UiButton>
            <UiButton size="sm" variant="primary" :loading="versionBusy" :disabled="!scanForm.folder_path.trim()" data-testid="lib-scan-submit" @click="emit('submit-scan')">开始扫描</UiButton>
          </div>
          <UiSwitch v-model="scanForm.recursive" label="包含子文件夹" data-testid="lib-scan-recursive" />
        </template>
        <template v-else>
          <div>
            <UiButton size="sm" variant="ghost" @click="scanPanelMode = 'form'">返回填写</UiButton>
          </div>
          <FileBrowser mode="folder" @select="scanForm.folder_path = $event; scanPanelMode = 'form'" />
        </template>
      </div>

      <p v-if="scanResultMsg" class="lib-ok" role="status" data-testid="lib-scan-result">{{ scanResultMsg }}</p>
      <p v-if="actionError" class="lib-error" role="alert" data-testid="lib-action-error">{{ actionError }}</p>
      <p v-if="actionMsg" class="lib-ok" role="status" data-testid="lib-action-msg">{{ actionMsg }}</p>

      <UiEmptyState v-if="!sortedVersions.length" compact title="暂无版本文件" />
      <ol v-else class="lib-versions" data-testid="lib-versions">
        <li v-for="v in sortedVersions" :key="v.id" class="lib-version-item" :data-version-id="v.id" :data-testid="'lib-version-item-' + v.id">
          <div class="lib-version-head">
            <strong class="lib-version-label">{{ v.version_label }}</strong>
            <span class="lib-muted tabular">{{ formatVersionDate(v.version_date) }}</span>
            <UiBadge v-if="v.is_final" variant="ok" class="lib-version-final">最终版</UiBadge>
            <UiBadge v-if="detail.latest_version?.id === v.id" variant="info">最新版</UiBadge>
            <UiBadge :variant="versionIndexBadge(v).variant" :title="versionIndexBadge(v).title">{{ versionIndexBadge(v).label }}</UiBadge>
            <span class="lib-muted tabular">{{ formatBytes(v.byte_size) }}</span>
          </div>
          <p class="lib-version-path" :title="v.file_path">{{ v.file_path }}</p>
          <div v-if="v.tags?.length" class="lib-tags-wrap">
            <span v-for="t in v.tags" :key="t" class="lib-chip">{{ t }}</span>
          </div>
          <div class="lib-version-foot">
            <div class="lib-version-btns">
              <UiButton size="sm" variant="secondary" :data-testid="'lib-version-reveal-' + v.id" @click="emit('reveal', v.id, 'reveal')">所在文件夹</UiButton>
              <UiButton size="sm" variant="secondary" :data-testid="'lib-version-open-' + v.id" @click="emit('reveal', v.id, 'open')">打开</UiButton>
              <UiDropdownMenu
                label="更多"
                placement="bottom-end"
                class="lib-version-more"
                :items="versionMoreItems(v)"
                :data-testid="'lib-version-more-' + v.id"
                @select="onVersionMore(v, $event)"
              />
            </div>
          </div>
          <p v-if="v.note" class="lib-muted lib-version-note">{{ v.note }}</p>
        </li>
      </ol>
    </div>

    <div class="lib-section">
      <div class="lib-section-head"><h3 class="lib-h3">业务关联</h3></div>
      <ul v-if="detail.biz_links?.length" class="lib-simple-list">
        <li v-for="l in detail.biz_links" :key="l.id">
          <UiBadge variant="neutral">{{ linkTargetKindLabel(l.target_kind) }}</UiBadge>
          <span class="lib-ellipsis">{{ l.target_label || l.target_id }}</span>
          <span class="lib-muted">{{ versionModeLabel(l.version_mode) }}</span>
          <UiButton size="sm" variant="ghost" @click="emit('remove-link', l.id)">移除</UiButton>
        </li>
      </ul>
      <div class="lib-link-form">
        <UiSelect :model-value="linkForm.target_kind" :options="linkKindOptions" label="关联对象类型" id="lib-link-kind" data-testid="lib-link-kind" @update:model-value="onLinkKind" />
        <UiSelect v-if="linkForm.target_kind === 'module'" v-model="linkForm.target_id" :options="moduleSelectOptions" label="选择模块" id="lib-link-module" data-testid="lib-link-module" />
        <UiSelect v-else-if="linkForm.target_kind === 'stage'" v-model="linkForm.target_id" :options="stageSelectOptions" label="选择阶段" id="lib-link-stage" data-testid="lib-link-stage" />
        <UiInput v-else v-model="linkForm.target_id" id="lib-link-target-input" label="目标 ID" placeholder="数字 ID" data-testid="lib-link-target-input" />
        <UiSelect :model-value="linkForm.version_mode" :options="linkModeOptions" label="版本模式" id="lib-link-mode" data-testid="lib-link-mode" @update:model-value="onLinkMode" />
        <UiSelect v-if="linkForm.version_mode === 'pinned'" :model-value="linkForm.pinned_version_id ?? 0" :options="pinnedVersionOptions" label="锁定版本" id="lib-link-pinned" data-testid="lib-link-pinned" @update:model-value="onPinnedVersion" />
        <UiButton size="sm" variant="secondary" :loading="linkBusy" :disabled="!linkForm.target_id" data-testid="lib-link-add" @click="emit('add-link')">添加</UiButton>
      </div>
      <p v-if="linkError" class="lib-error" role="alert">{{ linkError }}</p>
    </div>

    <div class="lib-section">
      <div class="lib-section-head"><h3 class="lib-h3">资料互链</h3></div>
      <ul v-if="detail.relations_out?.length || detail.relations_in?.length" class="lib-simple-list">
        <li v-for="r in detail.relations_out || []" :key="'out-' + r.id">
          <span class="lib-muted">关联到</span>
          <button type="button" class="lib-link-btn" @click="emit('select-material', r.dst_material_id)">{{ r.dst_title }}</button>
          <UiBadge variant="neutral">{{ r.rel_type }}</UiBadge>
          <UiButton size="sm" variant="ghost" @click="emit('remove-relation', r.id)">移除</UiButton>
        </li>
        <li v-for="r in detail.relations_in || []" :key="'in-' + r.id">
          <span class="lib-muted">被关联自</span>
          <button type="button" class="lib-link-btn" @click="emit('select-material', r.src_material_id)">{{ r.src_title }}</button>
          <UiBadge variant="neutral">{{ r.rel_type }}</UiBadge>
        </li>
      </ul>
      <div class="lib-link-form">
        <UiSelect :model-value="relForm.dst_material_id ?? 0" :options="relTargetOptions" label="目标资料" id="lib-rel-target" data-testid="lib-rel-target" class="lib-rel-target" @update:model-value="onRelTarget" />
        <UiInput v-model="relForm.rel_type" id="lib-rel-type" label="关系类型" />
        <UiButton size="sm" variant="secondary" :loading="relBusy" :disabled="!relForm.dst_material_id" data-testid="lib-rel-add" @click="emit('add-relation')">添加互链</UiButton>
      </div>
      <p v-if="relError" class="lib-error" role="alert">{{ relError }}</p>
    </div>
  </div>
</template>

<style scoped>
.lib-detail { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); min-width: 0; }
.lib-detail-empty { min-height: 140px; }
.lib-detail-loading { padding: var(--space-3); }
.lib-detail :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.lib-detail :deep(.ui-btn) { white-space: nowrap; flex-shrink: 0; }
.lib-detail :deep(.ui-switch) { min-height: 28px; }
.lib-detail :deep(.ui-field) { gap: 4px; min-width: 0; }
.lib-h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.lib-h3 { margin: 0; font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); }
.lib-detail-head, .lib-meta-actions, .lib-section-head, .lib-version-actions, .lib-version-head, .lib-version-btns, .lib-version-foot {
  display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap;
}
.lib-detail-head { justify-content: space-between; }
.lib-meta-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; }
.lib-meta-actions { align-items: flex-end; gap: 12px; }
.lib-meta-actions :deep(.ui-switch) { min-height: 34px; }
.lib-meta-actions .lib-policy-field { width: 148px; flex: none; }
@media (max-width: 520px) { .lib-meta-grid { grid-template-columns: minmax(0, 1fr); } }
.lib-section { display: flex; flex-direction: column; gap: var(--space-2); padding-top: var(--space-3); border-top: 1px solid var(--line); min-width: 0; }
.lib-section-head .lib-head-right { margin-left: auto; }
.lib-subpanel { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: var(--space-2); }
.lib-inline-form { display: flex; align-items: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.lib-inline-form :deep(.ui-field) { flex: 1; min-width: 130px; }
.lib-versions { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.lib-version-item { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.lib-version-head { font-size: var(--fs-xs); }
.lib-version-label { font-size: var(--fs-sm); color: var(--ink); }
.lib-version-path { margin: 0; font-size: var(--fs-xs); color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lib-version-note { margin: 0; font-size: var(--fs-xs); }
.lib-version-btns { gap: var(--space-2); }
.lib-version-more :deep(.ui-btn) { min-height: 28px; height: 28px; padding: 0 var(--space-3); font-size: var(--fs-sm); }
.lib-tags-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; }
.lib-chip { display: inline-flex; align-items: center; padding: 1px 6px; border-radius: var(--radius-xs); background: var(--neutral-soft); color: var(--secondary); font-size: var(--fs-xs); }
.lib-simple-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: var(--fs-xs); }
.lib-simple-list li { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.lib-link-form { display: flex; align-items: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.lib-link-form :deep(.ui-field) { flex: 1; min-width: 120px; }
.lib-link-form :deep(.lib-rel-target) { flex: 2; min-width: 150px; }
.lib-link-btn {
  min-height: 24px; min-width: 24px; display: inline-flex; align-items: center; border: 0; padding: 0; background: transparent;
  color: var(--primary); font: inherit; font-size: var(--fs-xs); cursor: pointer;
}
.lib-link-btn:hover { text-decoration: underline; }
.lib-muted { color: var(--muted); font-size: var(--fs-xs); font-weight: 400; }
.lib-error { margin: 0; color: var(--danger); font-size: var(--fs-xs); display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.lib-ok { margin: 0; color: var(--ok); font-size: var(--fs-xs); }
.lib-ellipsis { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
</style>
