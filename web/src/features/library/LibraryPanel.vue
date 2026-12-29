<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import {
  addMaterialLink,
  addMaterialRelation,
  addMaterialVersion,
  createCategory,
  createMaterial,
  deleteCategory,
  deleteMaterial,
  deleteMaterialLink,
  deleteMaterialRelation,
  deleteVersion,
  getMaterial,
  listCategories,
  listMaterials,
  revealVersion,
  scanMaterialFolder,
  searchLibraryFuzzy,
  updateCategory,
  updateMaterial,
  updateVersion,
  type FuzzySearchItem,
  type FuzzySource,
  type LibraryCategory,
  type MaterialDetail,
  type MaterialSummary,
  type VersionFull,
} from '../../api/library';
import {
  UiBadge,
  UiButton,
  UiDialog,
  UiDrawer,
  UiEmptyState,
  UiInput,
  UiSelect,
  UiSwitch,
  UiTextarea,
  useToast,
  type SelectOption,
} from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import FileBrowser from './FileBrowser.vue';
import FuzzySearchResults from './FuzzySearchResults.vue';
import LibraryFilterPanel from './LibraryFilterPanel.vue';
import MaterialDetailPanel from './MaterialDetailPanel.vue';
import {
  MATERIAL_KINDS,
  materialKindBadgeVariant,
  materialKindLabel,
  parseTagsInput,
  type AddVersionFormState,
  type LinkFormState,
  type MaterialEditForm,
  type RelFormState,
  type ScanFormState,
} from './libraryLogic';

const props = withDefaults(defineProps<{ initialSearch?: string }>(), { initialSearch: '' });
const emit = defineEmits<{ 'ask-question': [question: string] }>();
const workspace = useWorkspaceStore();
const toast = useToast();

const WIDE_QUERY = '(min-width: 1200px)';
const isWide = ref(true);
const filterOpen = ref(false);
const detailDrawerOpen = ref(false);
let wideMql: MediaQueryList | null = null;

function onWideChange(event: MediaQueryListEvent | MediaQueryList) {
  isWide.value = event.matches;
  if (event.matches) detailDrawerOpen.value = false;
}

const categories = ref<LibraryCategory[]>([]);
const materials = ref<MaterialSummary[]>([]);
const total = ref(0);
const listLoading = ref(false);
const listError = ref('');

const categoryId = ref<number | null>(null);
const kindFilter = ref('');
const tagFilter = ref('');

const fuzzySources: Array<{ key: FuzzySource; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'file', label: '资料原文' },
  { key: 'task', label: '工作项' },
  { key: 'risk', label: '风险' },
  { key: 'agenda', label: '事项' },
  { key: 'requirement', label: '需求' },
  { key: 'progress', label: '进展' },
];
const fuzzyQuery = ref(props.initialSearch || '');
const fuzzySource = ref<FuzzySource>('all');
const fuzzyItems = ref<FuzzySearchItem[]>([]);
const fuzzyKeywords = ref<string[]>([]);
const fuzzyFilterApplied = ref(false);
const fuzzyMoreItems = ref<FuzzySearchItem[]>([]);
const fuzzyFilterNote = ref('');
const fuzzyModeUsed = ref('');
const fuzzyTookMs = ref<number | undefined>(undefined);
const fuzzyDegradation = ref<string | null>(null);
const fuzzyLoading = ref(false);
const fuzzyDebouncing = ref(false);
const fuzzyError = ref('');
const fuzzyActionMsg = ref('');
const fuzzyActionError = ref('');
const isSearching = computed(() => Boolean(fuzzyQuery.value.trim()));
let fuzzyTimer: ReturnType<typeof setTimeout> | null = null;
let fuzzyAbort: AbortController | null = null;
let fuzzySeq = 0;

const selectedId = ref<number | null>(null);
const detail = ref<MaterialDetail | null>(null);
const detailLoading = ref(false);
let detailSeq = 0;

const editForm = reactive<MaterialEditForm>({
  title: '',
  kind: 'other',
  category_id: null,
  note: '',
});
const savingDetail = ref(false);
const editError = ref('');
const actionError = ref('');
const actionMsg = ref('');

const newCategoryName = ref('');
const renamingId = ref<number | null>(null);
const renameDraft = ref('');
const categoryBusy = ref(false);
const categoryError = ref('');
const deleteCategoryOpen = ref(false);
const categoryToDelete = ref<LibraryCategory | null>(null);

const createOpen = ref(false);
const createStep = ref<'form' | 'browse'>('form');
const creating = ref(false);
const createError = ref('');
const createForm = reactive<{
  title: string;
  kind: string;
  category_id: number | null;
  note: string;
  file_path: string;
}>({ title: '', kind: 'prototype', category_id: null, note: '', file_path: '' });

const versionPanel = ref<'add' | 'scan' | null>(null);
const addPanelMode = ref<'form' | 'browse'>('form');
const addVersionForm = reactive<AddVersionFormState>({ file_path: '', version_label: '', tagsText: '' });
const scanPanelMode = ref<'form' | 'browse'>('form');
const scanForm = reactive<ScanFormState>({ folder_path: '', recursive: true });
const versionBusy = ref(false);
const scanResultMsg = ref('');

const editVersionOpen = ref(false);
const editVersionSaving = ref(false);
const editVersionError = ref('');
const editVersionId = ref<number | null>(null);
const editVersionForm = reactive({
  version_label: '',
  version_seq: '1',
  version_date: '',
  tagsText: '',
  note: '',
  is_final: false,
});
const reopenDrawerAfterEdit = ref(false);

const deleteMaterialOpen = ref(false);
const deleteVersionOpen = ref(false);
const versionToDelete = ref<VersionFull | null>(null);
const deleting = ref(false);

const linkForm = reactive<LinkFormState>({ target_kind: 'module', target_id: '', version_mode: 'latest', pinned_version_id: null });
const linkBusy = ref(false);
const linkError = ref('');

const relForm = reactive<RelFormState>({ dst_material_id: null, rel_type: '相关' });
const relBusy = ref(false);
const relError = ref('');

const moduleOptions = computed(() => (Array.isArray(workspace.modules) ? workspace.modules : []));
const otherMaterials = computed(() => materials.value.filter((m) => m.id !== selectedId.value));
const allTags = computed(() => {
  const set = new Set<string>();
  for (const m of materials.value) for (const t of m.tags ?? []) set.add(t);
  return Array.from(set).slice(0, 20);
});
const hasActiveFilters = computed(() => Boolean(kindFilter.value || tagFilter.value.trim() || categoryId.value !== null));
const activeFilterCount = computed(() => {
  let count = 0;
  if (kindFilter.value) count += 1;
  if (tagFilter.value.trim()) count += 1;
  if (categoryId.value !== null) count += 1;
  return count;
});
const kindOptions: SelectOption[] = MATERIAL_KINDS.map((k) => ({ value: k.value, label: k.label }));
const createCategoryOptions = computed<SelectOption[]>(() => [
  { value: 0, label: '未分类' },
  ...categories.value.map((cat) => ({ value: cat.id, label: cat.name })),
]);

watch(() => linkForm.target_kind, (kind) => {
  if (kind === 'module') linkForm.target_id = moduleOptions.value[0] ? String(moduleOptions.value[0].id) : '';
  else if (kind === 'stage') {
    const stages = Array.isArray(workspace.stages) ? workspace.stages : [];
    linkForm.target_id = stages[0] ? String(stages[0].id) : '';
  } else linkForm.target_id = '';
});

watch(fuzzyQuery, (val) => {
  if (fuzzyTimer) {
    clearTimeout(fuzzyTimer);
    fuzzyTimer = null;
  }
  if (!val.trim()) {
    resetFuzzySession();
    return;
  }
  fuzzyDebouncing.value = true;
  fuzzyTimer = setTimeout(() => {
    fuzzyTimer = null;
    void runFuzzySearch();
  }, 300);
});

watch(() => props.initialSearch, (val) => {
  if (val !== fuzzyQuery.value) fuzzyQuery.value = val || '';
});

watch(editVersionOpen, (open, wasOpen) => {
  if (wasOpen && !open && reopenDrawerAfterEdit.value) {
    reopenDrawerAfterEdit.value = false;
    void nextTick(() => {
      if (!isWide.value && detail.value) detailDrawerOpen.value = true;
    });
  }
});

onBeforeUnmount(() => {
  if (fuzzyTimer) clearTimeout(fuzzyTimer);
  fuzzyAbort?.abort();
  if (wideMql) {
    if (wideMql.removeEventListener) wideMql.removeEventListener('change', onWideChange);
    else wideMql.removeListener?.(onWideChange);
    wideMql = null;
  }
});

function fillEditForm(d: MaterialDetail) {
  editForm.title = d.title;
  editForm.kind = d.kind || 'other';
  editForm.category_id = d.category_id;
  editForm.note = d.note || '';
}

async function loadCategories() {
  try {
    const res = await listCategories();
    categories.value = res.data.items ?? [];
  } catch (err) {
    categoryError.value = err instanceof Error ? err.message : '分类加载失败';
  }
}

async function loadMaterials() {
  listLoading.value = true;
  listError.value = '';
  try {
    const res = await listMaterials({
      category_id: categoryId.value ?? undefined,
      kind: kindFilter.value || undefined,
      tag: tagFilter.value.trim() || undefined,
      limit: 200,
      offset: 0,
    });
    materials.value = res.data.items ?? [];
    total.value = res.data.total ?? materials.value.length;
  } catch (err) {
    listError.value = err instanceof Error ? err.message : '资料列表加载失败';
  } finally {
    listLoading.value = false;
  }
}

async function refreshLists() {
  await Promise.all([loadMaterials(), loadCategories()]);
}

async function selectMaterial(id: number) {
  selectedId.value = id;
  detailLoading.value = true;
  actionError.value = '';
  actionMsg.value = '';
  editError.value = '';
  const seq = ++detailSeq;
  try {
    const res = await getMaterial(id);
    if (seq !== detailSeq) return;
    detail.value = res.data;
    fillEditForm(res.data);
    syncRelTargetDefault();
  } catch (err) {
    if (seq === detailSeq) {
      detail.value = null;
      actionError.value = err instanceof Error ? err.message : '资料详情加载失败';
    }
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

function onSelectRow(id: number) {
  if (!isWide.value) detailDrawerOpen.value = true;
  void selectMaterial(id);
}

function syncRelTargetDefault() {
  const first = otherMaterials.value[0];
  relForm.dst_material_id = first ? first.id : null;
}

function selectCategory(id: number | null) {
  categoryId.value = id;
  void loadMaterials();
}

function applyFilterNow() {
  void loadMaterials();
}

function clearFilters() {
  kindFilter.value = '';
  tagFilter.value = '';
  categoryId.value = null;
  void loadMaterials();
}

function resetFuzzySession() {
  if (fuzzyTimer) {
    clearTimeout(fuzzyTimer);
    fuzzyTimer = null;
  }
  fuzzySeq += 1;
  fuzzyAbort?.abort();
  fuzzyAbort = null;
  fuzzyLoading.value = false;
  fuzzyDebouncing.value = false;
  fuzzyError.value = '';
  fuzzyItems.value = [];
  fuzzyKeywords.value = [];
  fuzzyFilterApplied.value = false;
  fuzzyMoreItems.value = [];
  fuzzyFilterNote.value = '';
  fuzzyModeUsed.value = '';
  fuzzyTookMs.value = undefined;
  fuzzyDegradation.value = null;
  fuzzyActionMsg.value = '';
  fuzzyActionError.value = '';
}

function clearFuzzySearch() {
  resetFuzzySession();
  fuzzyQuery.value = '';
}

async function runFuzzySearch() {
  if (fuzzyTimer) {
    clearTimeout(fuzzyTimer);
    fuzzyTimer = null;
  }
  const q = fuzzyQuery.value.trim();
  if (!q) {
    clearFuzzySearch();
    return;
  }
  const seq = ++fuzzySeq;
  fuzzyAbort?.abort();
  const controller = new AbortController();
  fuzzyAbort = controller;
  fuzzyDebouncing.value = false;
  fuzzyLoading.value = true;
  fuzzyError.value = '';
  fuzzyItems.value = [];
  fuzzyKeywords.value = [];
  fuzzyFilterApplied.value = false;
  fuzzyMoreItems.value = [];
  fuzzyFilterNote.value = '';
  fuzzyActionMsg.value = '';
  fuzzyActionError.value = '';
  try {
    const res = await searchLibraryFuzzy({ q, source: fuzzySource.value, limit: 60 }, controller.signal);
    if (seq !== fuzzySeq || controller.signal.aborted) return;
    fuzzyItems.value = res.data.items ?? [];
    fuzzyKeywords.value = res.data.keywords ?? [];
    fuzzyFilterApplied.value = Boolean(res.data.filter_applied);
    fuzzyMoreItems.value = res.data.more_items ?? [];
    fuzzyFilterNote.value = res.data.filter_note || '';
    fuzzyModeUsed.value = res.data.mode_used || '';
    fuzzyTookMs.value = typeof res.data.took_ms === 'number' ? res.data.took_ms : undefined;
    fuzzyDegradation.value = res.data.degradation_reason || null;
  } catch (err) {
    if (seq !== fuzzySeq || controller.signal.aborted) return;
    fuzzyError.value = err instanceof Error ? err.message : '搜索失败，请稍后重试';
    fuzzyItems.value = [];
  } finally {
    if (seq === fuzzySeq) fuzzyLoading.value = false;
  }
}

function selectFuzzySource(source: FuzzySource) {
  fuzzySource.value = source;
  if (fuzzyQuery.value.trim()) void runFuzzySearch();
}

async function openMaterialFromSearch(materialId: number) {
  clearFuzzySearch();
  await nextTick();
  if (!isWide.value) detailDrawerOpen.value = true;
  await selectMaterial(materialId);
  await nextTick();
  const target = isWide.value
    ? document.querySelector('[data-testid="lib-detail-inline"]')
    : document.querySelector('[data-testid="lib-detail-drawer-content"]');
  target?.scrollIntoView?.({ block: 'start' });
}

async function runFuzzyReveal(vid: number, action: 'reveal' | 'open') {
  fuzzyActionMsg.value = '';
  fuzzyActionError.value = '';
  try {
    await revealVersion(vid, action);
    fuzzyActionMsg.value = action === 'reveal' ? '已打开所在文件夹' : '已请求打开文件';
  } catch (err) {
    fuzzyActionError.value = err instanceof Error ? err.message : '文件路径操作失败';
  }
}

function applyTagFilter(tag: string) {
  tagFilter.value = tagFilter.value === tag ? '' : tag;
  applyFilterNow();
}

async function applyMaterialPatch(id: number, body: Parameters<typeof updateMaterial>[1]) {
  const res = await updateMaterial(id, body);
  const updated = res.data;
  const row = materials.value.find((m) => m.id === id);
  if (row) {
    row.qa_enabled = updated.qa_enabled;
    row.version_policy = updated.version_policy;
    row.title = updated.title;
    row.kind = updated.kind;
    row.note = updated.note;
    row.category_id = updated.category_id;
    row.category_name = updated.category_name;
  }
  if (detail.value?.id === id) {
    detail.value = { ...detail.value, ...updated, versions: detail.value.versions };
  }
  return updated;
}

async function onChangeDetailPolicy(policy: string) {
  if (!detail.value) return;
  try {
    await applyMaterialPatch(detail.value.id, { version_policy: policy });
  } catch (err) {
    editError.value = err instanceof Error ? err.message : '版本策略更新失败';
  }
}

async function saveMaterialMeta() {
  if (!detail.value || !editForm.title.trim()) return;
  savingDetail.value = true;
  editError.value = '';
  try {
    await applyMaterialPatch(detail.value.id, {
      title: editForm.title.trim(),
      kind: editForm.kind,
      category_id: editForm.category_id,
      note: editForm.note,
    });
    await loadMaterials();
    actionMsg.value = '资料信息已保存';
    toast.success('资料信息已保存');
  } catch (err) {
    editError.value = err instanceof Error ? err.message : '保存失败';
  } finally {
    savingDetail.value = false;
  }
}

async function onCreateCategory() {
  const name = newCategoryName.value.trim();
  if (!name || categoryBusy.value) return;
  categoryBusy.value = true;
  categoryError.value = '';
  try {
    await createCategory({ name });
    newCategoryName.value = '';
    await loadCategories();
  } catch (err) {
    categoryError.value = err instanceof Error ? err.message : '新建分类失败';
  } finally {
    categoryBusy.value = false;
  }
}

function startRenameCategory(cat: LibraryCategory) {
  renamingId.value = cat.id;
  renameDraft.value = cat.name;
}

async function saveRenameCategory(cat: LibraryCategory) {
  const name = renameDraft.value.trim();
  if (!name) return;
  categoryBusy.value = true;
  categoryError.value = '';
  try {
    await updateCategory(cat.id, { name });
    renamingId.value = null;
    await loadCategories();
    if (detail.value?.id) await selectMaterial(detail.value.id);
  } catch (err) {
    categoryError.value = err instanceof Error ? err.message : '重命名失败';
  } finally {
    categoryBusy.value = false;
  }
}

function confirmDeleteCategory(cat: LibraryCategory) {
  categoryToDelete.value = cat;
  deleteCategoryOpen.value = true;
}

async function onConfirmDeleteCategory() {
  const target = categoryToDelete.value;
  if (!target || deleting.value) return;
  deleting.value = true;
  categoryError.value = '';
  try {
    await deleteCategory(target.id);
    deleteCategoryOpen.value = false;
    if (categoryId.value === target.id) categoryId.value = null;
    await refreshLists();
    if (detail.value?.id) await selectMaterial(detail.value.id);
  } catch (err) {
    categoryError.value = err instanceof Error ? err.message : '删除分类失败';
  } finally {
    deleting.value = false;
  }
}

function openCreateDialog() {
  createForm.title = '';
  createForm.kind = 'prototype';
  createForm.category_id = categoryId.value;
  createForm.note = '';
  createForm.file_path = '';
  createError.value = '';
  createStep.value = 'form';
  createOpen.value = true;
}

function onPickFirstFile(path: string) {
  createForm.file_path = path;
  if (!createForm.title.trim()) {
    const name = path.split(/[\\/]/).pop() ?? '';
    createForm.title = name.replace(/\.[^.]+$/, '') || name;
  }
  createStep.value = 'form';
}

function onCreateCategoryChange(value: string | number) {
  const id = Number(value);
  createForm.category_id = id > 0 ? id : null;
}

async function submitCreateMaterial() {
  if (!createForm.title.trim() || creating.value) return;
  creating.value = true;
  createError.value = '';
  try {
    const res = await createMaterial({
      title: createForm.title.trim(),
      kind: createForm.kind,
      category_id: createForm.category_id,
      note: createForm.note,
      version_policy: 'all',
      file_paths: createForm.file_path.trim() ? [createForm.file_path.trim()] : undefined,
    });
    createOpen.value = false;
    await refreshLists();
    await selectMaterial(res.data.id);
  } catch (err) {
    createError.value = err instanceof Error ? err.message : '新增资料失败';
  } finally {
    creating.value = false;
  }
}

function toggleVersionPanel(panel: 'add' | 'scan') {
  versionPanel.value = versionPanel.value === panel ? null : panel;
  actionError.value = '';
  scanResultMsg.value = '';
  if (panel === 'add') addPanelMode.value = 'form';
  if (panel === 'scan') scanPanelMode.value = 'form';
}

async function submitAddVersion() {
  if (!detail.value || !addVersionForm.file_path.trim() || versionBusy.value) return;
  versionBusy.value = true;
  actionError.value = '';
  actionMsg.value = '';
  try {
    const res = await addMaterialVersion(detail.value.id, {
      file_path: addVersionForm.file_path.trim(),
      version_label: addVersionForm.version_label.trim() || undefined,
      tags: parseTagsInput(addVersionForm.tagsText),
    });
    detail.value = res.data;
    addVersionForm.file_path = '';
    addVersionForm.version_label = '';
    addVersionForm.tagsText = '';
    versionPanel.value = null;
    await refreshLists();
    actionMsg.value = '版本文件已收录';
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '添加版本失败';
  } finally {
    versionBusy.value = false;
  }
}

async function submitScan() {
  if (!detail.value || !scanForm.folder_path.trim() || versionBusy.value) return;
  versionBusy.value = true;
  actionError.value = '';
  scanResultMsg.value = '';
  try {
    const res = await scanMaterialFolder(detail.value.id, {
      folder_path: scanForm.folder_path.trim(),
      recursive: scanForm.recursive,
    });
    detail.value = res.data.material;
    scanResultMsg.value = `扫描完成：新增 ${res.data.added_version_ids.length} 个版本，跳过 ${res.data.skipped_count} 个文件`;
    versionPanel.value = null;
    await refreshLists();
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '扫描文件夹失败';
  } finally {
    versionBusy.value = false;
  }
}

async function runReveal(vid: number, action: 'reveal' | 'open') {
  actionError.value = '';
  actionMsg.value = '';
  try {
    await revealVersion(vid, action);
    actionMsg.value = action === 'reveal' ? '已打开所在文件夹' : '已请求打开文件';
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '文件路径操作失败';
  }
}

async function setFinalVersion(v: VersionFull) {
  if (versionBusy.value) return;
  versionBusy.value = true;
  actionError.value = '';
  try {
    const res = await updateVersion(v.id, { is_final: true });
    detail.value = res.data;
    await refreshLists();
    toast.success(`已将「${v.version_label}」设为最终版`);
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '设置最终版失败';
  } finally {
    versionBusy.value = false;
  }
}

function openEditVersion(v: VersionFull) {
  if (!isWide.value && detailDrawerOpen.value) {
    reopenDrawerAfterEdit.value = true;
    detailDrawerOpen.value = false;
  }
  editVersionId.value = v.id;
  editVersionForm.version_label = v.version_label;
  editVersionForm.version_seq = String(v.version_seq);
  editVersionForm.version_date = v.version_date || '';
  editVersionForm.tagsText = (v.tags ?? []).join(', ');
  editVersionForm.note = v.note || '';
  editVersionForm.is_final = Boolean(v.is_final);
  editVersionError.value = '';
  editVersionOpen.value = true;
}

async function saveEditVersion() {
  if (!editVersionId.value || editVersionSaving.value) return;
  editVersionSaving.value = true;
  editVersionError.value = '';
  try {
    const res = await updateVersion(editVersionId.value, {
      version_label: editVersionForm.version_label.trim() || undefined,
      version_seq: Number(editVersionForm.version_seq) || undefined,
      version_date: editVersionForm.version_date.trim() || undefined,
      tags: parseTagsInput(editVersionForm.tagsText),
      note: editVersionForm.note,
      is_final: editVersionForm.is_final,
    });
    detail.value = res.data;
    editVersionOpen.value = false;
    await refreshLists();
  } catch (err) {
    editVersionError.value = err instanceof Error ? err.message : '保存版本失败';
  } finally {
    editVersionSaving.value = false;
  }
}

async function confirmDeleteMaterial() {
  if (!detail.value || deleting.value) return;
  deleting.value = true;
  editError.value = '';
  try {
    await deleteMaterial(detail.value.id);
    deleteMaterialOpen.value = false;
    selectedId.value = null;
    detail.value = null;
    detailDrawerOpen.value = false;
    await refreshLists();
  } catch (err) {
    editError.value = err instanceof Error ? err.message : '删除资料失败';
  } finally {
    deleting.value = false;
  }
}

function confirmDeleteVersion(v: VersionFull) {
  versionToDelete.value = v;
  deleteVersionOpen.value = true;
}

async function onConfirmDeleteVersion() {
  if (!versionToDelete.value || deleting.value) return;
  deleting.value = true;
  actionError.value = '';
  try {
    const res = await deleteVersion(versionToDelete.value.id);
    detail.value = res.data;
    deleteVersionOpen.value = false;
    versionToDelete.value = null;
    await refreshLists();
    toast.success('版本记录已删除，磁盘原文件保留');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '删除版本失败';
  } finally {
    deleting.value = false;
  }
}

async function submitAddLink() {
  if (!detail.value || !linkForm.target_id.trim() || linkBusy.value) return;
  linkBusy.value = true;
  linkError.value = '';
  try {
    const res = await addMaterialLink(detail.value.id, {
      target_kind: linkForm.target_kind,
      target_id: linkForm.target_id.trim(),
      version_mode: linkForm.version_mode,
      pinned_version_id: linkForm.version_mode === 'pinned' ? linkForm.pinned_version_id : null,
    });
    detail.value = res.data;
    toast.success('业务关联已添加');
  } catch (err) {
    linkError.value = err instanceof Error ? err.message : '添加业务关联失败';
  } finally {
    linkBusy.value = false;
  }
}

async function removeLink(linkId: number) {
  try {
    await deleteMaterialLink(linkId);
    if (detail.value) detail.value = { ...detail.value, biz_links: detail.value.biz_links.filter((l) => l.id !== linkId) };
  } catch (err) {
    linkError.value = err instanceof Error ? err.message : '移除关联失败';
  }
}

async function submitAddRelation() {
  if (!detail.value || !relForm.dst_material_id || relBusy.value) return;
  relBusy.value = true;
  relError.value = '';
  try {
    const res = await addMaterialRelation(detail.value.id, {
      dst_material_id: Number(relForm.dst_material_id),
      rel_type: relForm.rel_type.trim() || '相关',
    });
    detail.value = res.data;
  } catch (err) {
    relError.value = err instanceof Error ? err.message : '添加资料互链失败';
  } finally {
    relBusy.value = false;
  }
}

async function removeRelation(relId: number) {
  try {
    await deleteMaterialRelation(relId);
    if (detail.value) detail.value = { ...detail.value, relations_out: detail.value.relations_out.filter((r) => r.id !== relId) };
  } catch (err) {
    relError.value = err instanceof Error ? err.message : '移除互链失败';
  }
}

function askAboutChanges() {
  if (!detail.value) return;
  emit('ask-question', `「${detail.value.title}」这份资料各版本有什么变化？`);
}

function reload() {
  void refreshLists();
  if (selectedId.value) void selectMaterial(selectedId.value);
}

defineExpose({ reload });

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    wideMql = window.matchMedia(WIDE_QUERY);
    isWide.value = wideMql.matches;
    if (wideMql.addEventListener) wideMql.addEventListener('change', onWideChange);
    else wideMql.addListener?.(onWideChange);
  }
  void refreshLists();
  if (!linkForm.target_id && moduleOptions.value[0]) linkForm.target_id = String(moduleOptions.value[0].id);
  if (fuzzyQuery.value.trim()) void runFuzzySearch();
});
</script>

<template>
  <section class="lib-panel" data-testid="library-panel" aria-label="资料库管理">
    <div class="lib-fuzzy-bar surface-card" data-testid="lib-fuzzy-bar">
      <div class="lib-fuzzy-row">
        <UiInput
          v-model="fuzzyQuery"
          id="lib-fuzzy-input"
          label="原文与出处搜索"
          type="search"
          autocomplete="off"
          placeholder="搜索原文、文件名称或项目记录"
          data-testid="lib-fuzzy-input"
          class="lib-fuzzy-input"
          @enter="runFuzzySearch"
        />
        <div class="lib-fuzzy-buttons">
          <UiButton variant="primary" :loading="fuzzyLoading && isSearching" data-testid="lib-fuzzy-submit" @click="runFuzzySearch">搜索</UiButton>
          <UiButton v-if="isSearching" variant="secondary" data-testid="lib-fuzzy-clear" @click="clearFuzzySearch">返回资料浏览</UiButton>
        </div>
      </div>
      <div class="lib-fuzzy-sources" role="group" aria-label="搜索来源">
        <button
          v-for="src in fuzzySources"
          :key="src.key"
          type="button"
          class="lib-fuzzy-chip"
          :class="{ 'is-active': fuzzySource === src.key }"
          :aria-pressed="fuzzySource === src.key"
          :data-testid="'lib-fuzzy-source-' + src.key"
          @click="selectFuzzySource(src.key)"
        >{{ src.label }}</button>
      </div>
    </div>

    <div v-if="!isSearching" class="lib-grid" :class="{ 'is-wide': isWide }">
      <aside v-if="isWide" class="lib-sidebar surface-card" aria-label="分类与筛选">
        <LibraryFilterPanel
          v-model:kind-filter="kindFilter"
          v-model:tag-filter="tagFilter"
          v-model:new-category-name="newCategoryName"
          v-model:rename-draft="renameDraft"
          :categories="categories"
          :category-id="categoryId"
          :all-tags="allTags"
          :renaming-id="renamingId"
          :category-busy="categoryBusy"
          :category-error="categoryError"
          :has-active-filters="hasActiveFilters"
          @select-category="selectCategory"
          @create-category="onCreateCategory"
          @start-rename="startRenameCategory"
          @save-rename="saveRenameCategory"
          @cancel-rename="renamingId = null"
          @delete-category="confirmDeleteCategory"
          @apply-tag="applyTagFilter"
          @filter-change="applyFilterNow"
          @clear-filters="clearFilters"
        />
      </aside>

      <div class="lib-list-pane surface-card">
        <div class="lib-toolbar">
          <h2 class="lib-h2">资料列表 <span class="lib-muted tabular">{{ total }}</span></h2>
          <div class="lib-toolbar-actions">
            <UiButton
              v-if="!isWide"
              size="sm"
              variant="secondary"
              :aria-expanded="filterOpen"
              aria-controls="lib-inline-filter-panel"
              data-testid="lib-filter-toggle"
              @click="filterOpen = !filterOpen"
            >{{ activeFilterCount ? `筛选(${activeFilterCount})` : '筛选' }}</UiButton>
          </div>
        </div>

        <div v-if="!isWide && filterOpen" id="lib-inline-filter-panel" class="lib-inline-filter" data-testid="lib-filter-inline">
          <LibraryFilterPanel
            v-model:kind-filter="kindFilter"
            v-model:tag-filter="tagFilter"
            v-model:new-category-name="newCategoryName"
            v-model:rename-draft="renameDraft"
            :categories="categories"
            :category-id="categoryId"
            :all-tags="allTags"
            :renaming-id="renamingId"
            :category-busy="categoryBusy"
            :category-error="categoryError"
            :has-active-filters="hasActiveFilters"
            @select-category="selectCategory"
            @create-category="onCreateCategory"
            @start-rename="startRenameCategory"
            @save-rename="saveRenameCategory"
            @cancel-rename="renamingId = null"
            @delete-category="confirmDeleteCategory"
            @apply-tag="applyTagFilter"
            @filter-change="applyFilterNow"
            @clear-filters="clearFilters"
          />
        </div>

        <p v-if="listError" class="lib-error" role="alert" data-testid="lib-list-error">
          {{ listError }}
          <UiButton size="sm" variant="secondary" @click="loadMaterials">重试</UiButton>
        </p>
        <p v-if="listLoading && !materials.length" class="lib-muted" role="status">正在加载资料列表…</p>

        <UiEmptyState
          v-if="!listLoading && !materials.length"
          compact
          :title="hasActiveFilters ? '没有符合筛选条件的资料' : '暂无资料'"
          :action-label="hasActiveFilters ? '清除筛选' : '新增资料'"
          @action="hasActiveFilters ? clearFilters() : openCreateDialog()"
        />

        <ul v-if="materials.length" class="lib-rows" data-testid="lib-list" role="list" aria-label="资料列表">
          <li v-for="m in materials" :key="m.id" class="lib-row" :class="{ 'is-selected': selectedId === m.id }" :data-material-id="m.id" data-testid="lib-row">
            <div class="lib-row-main">
              <button type="button" class="lib-title-btn" :data-testid="'lib-open-' + m.id" @click="onSelectRow(m.id)">{{ m.title }}</button>
              <div class="lib-row-sub">
                <UiBadge :variant="materialKindBadgeVariant(m.kind)" class="lib-kind-badge">{{ materialKindLabel(m.kind) }}</UiBadge>
                <span class="lib-cat-text">{{ m.category_name || '未分类' }}</span>
                <span class="lib-muted tabular lib-ver-count">版本 {{ m.version_count }}</span>
              </div>
              <div class="lib-ver-summary" :data-testid="'lib-ver-summary-' + m.id">
                <span>最新 <span class="tabular">{{ m.latest_version?.version_label || '—' }}</span></span>
                <span class="lib-ver-sep"> · </span>
                <span class="lib-final-badge">最终版 <span class="tabular" :data-version="m.final_version?.version_label || ''">{{ m.final_version?.version_label || '—' }}</span></span>
              </div>
            </div>

            <div class="lib-row-side">
              <UiButton
                class="lib-reveal-btn"
                size="sm"
                variant="ghost"
                :disabled="!m.latest_version"
                :data-testid="'lib-row-reveal-' + m.id"
                aria-label="打开所在文件夹"
                title="打开所在文件夹"
                @click="m.latest_version && runReveal(m.latest_version.id, 'reveal')"
              >打开目录</UiButton>
            </div>
          </li>
        </ul>
        <p v-if="actionError && (!isWide || !detail)" class="lib-error" role="alert">{{ actionError }}</p>
      </div>

      <div v-if="isWide" class="lib-detail-pane" data-testid="lib-detail-inline">
        <MaterialDetailPanel
          v-model:version-panel="versionPanel"
          v-model:add-panel-mode="addPanelMode"
          v-model:scan-panel-mode="scanPanelMode"
          :detail="detail"
          :detail-loading="detailLoading"
          :categories="categories"
          :other-materials="otherMaterials"
          :edit-form="editForm"
          :link-form="linkForm"
          :rel-form="relForm"
          :add-version-form="addVersionForm"
          :scan-form="scanForm"
          :saving-detail="savingDetail"
          :version-busy="versionBusy"
          :link-busy="linkBusy"
          :rel-busy="relBusy"
          :edit-error="editError"
          :link-error="linkError"
          :rel-error="relError"
          :action-error="actionError"
          :action-msg="actionMsg"
          :scan-result-msg="scanResultMsg"
          @select-material="onSelectRow"
          @save-meta="saveMaterialMeta"
          @change-policy="onChangeDetailPolicy"
          @delete-material="deleteMaterialOpen = true"
          @toggle-version-panel="toggleVersionPanel"
          @submit-add-version="submitAddVersion"
          @submit-scan="submitScan"
          @reveal="runReveal"
          @set-final="setFinalVersion"
          @edit-version="openEditVersion"
          @delete-version="confirmDeleteVersion"
          @add-link="submitAddLink"
          @remove-link="removeLink"
          @add-relation="submitAddRelation"
          @remove-relation="removeRelation"
          @ask-changes="askAboutChanges"
        />
      </div>
    </div>

    <div v-else class="lib-fuzzy-view">
      <p v-if="fuzzyActionMsg" class="lib-fuzzy-feedback" role="status" data-testid="lib-fuzzy-status">{{ fuzzyActionMsg }}</p>
      <p v-if="fuzzyActionError" class="lib-error" role="alert" data-testid="lib-fuzzy-action-error">{{ fuzzyActionError }}</p>
      <FuzzySearchResults
        :items="fuzzyItems"
        :loading="fuzzyLoading || fuzzyDebouncing"
        :error="fuzzyError"
        :query="fuzzyQuery.trim()"
        :mode-used="fuzzyModeUsed"
        :took-ms="fuzzyTookMs"
        :degradation-reason="fuzzyDegradation"
        :keywords="fuzzyKeywords"
        :filter-applied="fuzzyFilterApplied"
        :more-items="fuzzyMoreItems"
        :filter-note="fuzzyFilterNote"
        @open-material="openMaterialFromSearch"
        @reveal="runFuzzyReveal"
        @clear-search="clearFuzzySearch"
        @retry="runFuzzySearch"
      />
    </div>

    <UiDrawer v-if="!isWide" v-model:open="detailDrawerOpen" :title="detail?.title || '资料详情'" size="lg">
      <div class="lib-drawer-detail" data-testid="lib-detail-drawer-content">
        <MaterialDetailPanel
          v-if="detail || detailLoading"
          v-model:version-panel="versionPanel"
          v-model:add-panel-mode="addPanelMode"
          v-model:scan-panel-mode="scanPanelMode"
          :detail="detail"
          :detail-loading="detailLoading"
          :categories="categories"
          :other-materials="otherMaterials"
          :edit-form="editForm"
          :link-form="linkForm"
          :rel-form="relForm"
          :add-version-form="addVersionForm"
          :scan-form="scanForm"
          :saving-detail="savingDetail"
          :version-busy="versionBusy"
          :link-busy="linkBusy"
          :rel-busy="relBusy"
          :edit-error="editError"
          :link-error="linkError"
          :rel-error="relError"
          :action-error="actionError"
          :action-msg="actionMsg"
          :scan-result-msg="scanResultMsg"
          @select-material="onSelectRow"
          @save-meta="saveMaterialMeta"
          @change-policy="onChangeDetailPolicy"
          @delete-material="deleteMaterialOpen = true"
          @toggle-version-panel="toggleVersionPanel"
          @submit-add-version="submitAddVersion"
          @submit-scan="submitScan"
          @reveal="runReveal"
          @set-final="setFinalVersion"
          @edit-version="openEditVersion"
          @delete-version="confirmDeleteVersion"
          @add-link="submitAddLink"
          @remove-link="removeLink"
          @add-relation="submitAddRelation"
          @remove-relation="removeRelation"
          @ask-changes="askAboutChanges"
        />
      </div>
    </UiDrawer>

    <UiDialog v-model:open="createOpen" :title="createStep === 'browse' ? '选择首个版本文件' : '新增资料'" size="lg">
      <div v-if="createStep === 'form'" class="lib-dialog-form lib-select-scope">
        <UiInput v-model="createForm.title" id="lib-new-title" label="名称" placeholder="资料名称" data-testid="lib-new-title" />
        <div class="lib-form-row">
          <UiSelect v-model="createForm.kind" :options="kindOptions" label="类型" id="lib-new-kind" data-testid="lib-new-kind" />
          <UiSelect :model-value="createForm.category_id ?? 0" :options="createCategoryOptions" label="分类" id="lib-new-category" data-testid="lib-new-category" @update:model-value="onCreateCategoryChange" />
        </div>
        <UiTextarea v-model="createForm.note" id="lib-create-note" label="备注" :rows="2" />
        <div class="lib-inline-form">
          <UiInput v-model="createForm.file_path" id="lib-new-file-path" label="首个版本文件（可选）" placeholder="本地磁盘文件路径" data-testid="lib-new-file-path" />
          <UiButton size="sm" variant="secondary" data-testid="lib-new-browse-file" @click="createStep = 'browse'">选择本地文件</UiButton>
        </div>
        <p v-if="createError" class="lib-error" role="alert" data-testid="lib-create-error">{{ createError }}</p>
      </div>
      <div v-else class="lib-dialog-form lib-select-scope">
        <FileBrowser mode="file" @select="onPickFirstFile" />
      </div>
      <template #footer>
        <template v-if="createStep === 'form'">
          <UiButton size="sm" variant="ghost" @click="createOpen = false">取消</UiButton>
          <UiButton size="sm" variant="primary" :loading="creating" :disabled="!createForm.title.trim()" data-testid="lib-create-submit" @click="submitCreateMaterial">创建资料</UiButton>
        </template>
        <UiButton v-else size="sm" variant="secondary" data-testid="lib-create-browse-back" @click="createStep = 'form'">返回填写</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="editVersionOpen" title="编辑版本" size="md">
      <div class="lib-dialog-form lib-select-scope">
        <div class="lib-form-row">
          <UiInput v-model="editVersionForm.version_label" id="lib-ev-label" label="版本标签" data-testid="lib-ev-label" />
          <UiInput v-model="editVersionForm.version_seq" id="lib-ev-seq" type="number" label="版本序号" class="lib-seq-field" />
        </div>
        <UiInput v-model="editVersionForm.version_date" id="lib-ev-date" label="版本日期" placeholder="YYYY-MM-DD" />
        <UiInput v-model="editVersionForm.tagsText" id="lib-ev-tags" label="标签（逗号分隔）" data-testid="lib-ev-tags" />
        <UiTextarea v-model="editVersionForm.note" id="lib-ev-note" label="备注" :rows="2" />
        <UiSwitch v-model="editVersionForm.is_final" label="设为最终版" data-testid="lib-ev-final" />
        <p v-if="editVersionError" class="lib-error" role="alert">{{ editVersionError }}</p>
      </div>
      <template #footer>
        <UiButton size="sm" variant="ghost" @click="editVersionOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="editVersionSaving" data-testid="lib-ev-save" @click="saveEditVersion">保存</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="deleteMaterialOpen" title="删除资料" variant="alert">
      <p class="lib-confirm-text">只删除资料库记录与索引，不删除磁盘原文件。确认删除「{{ detail?.title }}」？</p>
      <template #footer>
        <UiButton size="sm" variant="ghost" @click="deleteMaterialOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" data-testid="lib-confirm-delete-material" @click="confirmDeleteMaterial">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="deleteVersionOpen" title="删除版本记录" variant="alert">
      <p class="lib-confirm-text">将移除版本「{{ versionToDelete?.version_label }}」的资料库记录与索引，不删除磁盘原文件。</p>
      <template #footer>
        <UiButton size="sm" variant="ghost" @click="deleteVersionOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" data-testid="lib-confirm-delete-version" @click="onConfirmDeleteVersion">确认删除</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="deleteCategoryOpen" title="删除分类" variant="alert">
      <p class="lib-confirm-text">确认删除分类「{{ categoryToDelete?.name }}」？资料本身保留。</p>
      <template #footer>
        <UiButton size="sm" variant="ghost" @click="deleteCategoryOpen = false">取消</UiButton>
        <UiButton size="sm" variant="danger" :loading="deleting" data-testid="lib-confirm-delete-category" @click="onConfirmDeleteCategory">确认删除</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.lib-panel { color: var(--text); min-width: 0; display: flex; flex-direction: column; gap: 16px; }
.lib-fuzzy-bar { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.lib-fuzzy-row { display: flex; align-items: flex-end; gap: var(--space-2); min-width: 0; }
.lib-fuzzy-input { flex: 1; min-width: 180px; }
.lib-fuzzy-buttons { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; flex-shrink: 0; }
.lib-fuzzy-sources { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; }
.lib-fuzzy-chip {
  min-height: 28px; min-width: 28px; padding: 2px 10px; border: 1px solid var(--line); border-radius: var(--radius-sm);
  background: var(--surface); color: var(--secondary); font: inherit; font-size: var(--fs-xs); cursor: pointer;
}
.lib-fuzzy-chip:hover { background: var(--accent-soft); color: var(--primary); }
.lib-fuzzy-chip.is-active { background: var(--accent-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.lib-fuzzy-chip:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.lib-fuzzy-view { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.lib-fuzzy-feedback { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
@media (max-width: 640px) {
  .lib-fuzzy-row { flex-wrap: wrap; }
  .lib-fuzzy-input { flex: 1 1 100%; }
}
.lib-grid { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; align-items: start; }
.lib-grid.is-wide { grid-template-columns: 200px minmax(320px, 400px) minmax(0, 1fr); }
.lib-sidebar, .lib-list-pane, .lib-detail-pane { min-width: 0; }
.lib-sidebar, .lib-list-pane { padding: var(--space-3); }
.lib-sidebar { overflow: hidden; }
.lib-list-pane { display: flex; flex-direction: column; gap: var(--space-2); }
.lib-panel :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.lib-panel :deep(.ui-btn) { white-space: nowrap; flex-shrink: 0; }
.lib-panel :deep(.ui-switch) { min-height: 28px; min-width: 36px; }
.lib-panel :deep(.ui-field) { gap: 4px; }
.lib-h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.lib-toolbar { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); flex-wrap: wrap; }
.lib-toolbar-actions { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.lib-inline-filter { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.lib-rows { list-style: none; margin: 0; padding: 0; border: 1px solid var(--line); border-radius: var(--radius-sm); overflow: hidden; }
.lib-row {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--space-2); align-items: center;
  padding: 8px 10px; background: var(--surface); border-bottom: 1px solid var(--line); min-width: 0;
}
.lib-row:last-child { border-bottom: 0; }
.lib-row.is-selected { background: var(--accent-soft); }
.lib-row-main { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.lib-row-sub { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; min-width: 0; font-size: var(--fs-xs); }
.lib-cat-text { max-width: 120px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--secondary); }
.lib-ver-count { white-space: nowrap; flex-shrink: 0; }
.lib-ver-summary { font-size: var(--fs-xs); color: var(--secondary); line-height: 18px; overflow-wrap: anywhere; min-width: 0; }
.lib-ver-summary .lib-final-badge { color: var(--ok); }
.lib-title-btn {
  align-self: stretch; display: inline-flex; align-items: center; min-height: 24px; min-width: 24px; max-width: 100%;
  border: 0; padding: 0; background: transparent; color: var(--primary); font: inherit; font-weight: 600;
  font-size: var(--fs-sm); line-height: 20px; text-align: left; cursor: pointer; overflow-wrap: break-word; word-break: normal;
}
.lib-title-btn:hover { color: var(--primary-hover); text-decoration: underline; }
.lib-title-btn:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; border-radius: var(--radius-xs); }
.lib-row-side { display: flex; align-items: center; flex-shrink: 0; gap: 4px; }
.lib-reveal-btn { padding: 0 8px; min-height: 28px; }
.lib-row-side :deep(.ui-btn) { min-height: 28px; }
.lib-drawer-detail { min-width: 0; }
.lib-drawer-detail :deep(.lib-detail) { padding: var(--space-2); border: 0; box-shadow: none; background: transparent; }
.lib-muted { color: var(--muted); font-size: var(--fs-xs); font-weight: 400; }
.lib-error { margin: 0; color: var(--danger); font-size: var(--fs-xs); display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.lib-confirm-text { margin: 0; font-size: var(--fs-sm); color: var(--text); }
.lib-dialog-form { display: flex; flex-direction: column; gap: var(--space-3); }
.lib-form-row { display: flex; gap: var(--space-3); flex-wrap: wrap; }
.lib-form-row > * { flex: 1; min-width: 120px; }
.lib-form-row :deep(.lib-seq-field) { flex: 0 0 110px; min-width: 90px; }
.lib-inline-form { display: flex; align-items: flex-end; gap: var(--space-2); flex-wrap: wrap; }
.lib-inline-form :deep(.ui-field) { flex: 1; min-width: 180px; }
@media (max-width: 520px) {
  .lib-row { grid-template-columns: minmax(0, 1fr); }
  .lib-row-side { justify-content: flex-end; }
}
</style>
