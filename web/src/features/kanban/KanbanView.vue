<script setup lang="ts">
import UiTabTrack from '../../components/ui/UiTabTrack.vue';
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { fetchRecords, getWorkspaceRevision, updateRecord } from '../../api/modules';
import type { RecordKind, RecordSummary } from '../../api/types';
import { useToast } from '../../composables/useToast';
import { useMotion } from '../../composables/useMotion';
import { useWorkspaceStore } from '../../stores/workspace';
import CompletionDialog from '../records/CompletionDialog.vue';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { UiBackLink, UiBadge, UiButton, UiDialog, UiPageHeader, UiPopover, UiSkeleton, UiSwitch, UiTag } from '../../components/ui';
import { AGENDA_TYPE_LABELS, isRecordDone, localToday, statusBadgeVariant } from '../records/format';
import { cacheRecordSummaries, notifyRecordsChanged, onRecordsChanged } from '../records/recordCache';
import { useCompletionDialog } from '../records/useCompletionDialog';
import {
  buildKanbanColumns,
  buildKanbanMovePlan,
  defaultKanbanDateRange,
  itemMatchesColumn,
  KANBAN_STATUS_LABELS,
  KANBAN_TYPE_TABS,
  type KanbanTypeTabKey,
  normalizeKanbanStatus,
  queryForColumn,
  type KanbanColumnData,
  type KanbanGroupBy,
  type KanbanStatusColumn,
} from './kanbanLogic';

const emit = defineEmits<{ create: [kind: RecordKind] }>();

const route = useRoute();
const router = useRouter();
const toast = useToast();
const workspace = useWorkspaceStore();
const { push } = useDrawerStack();
const { flip } = useMotion();

const GROUP_LABELS: Record<KanbanGroupBy, string> = {
  status: '状态', module: '模块',
};

function normalizeGroup(val: unknown): KanbanGroupBy {
  return val === 'module' ? 'module' : 'status';
}

const groupBy = ref<KanbanGroupBy>(normalizeGroup(route.query.group));
function queryText(val: unknown): string {
  if (Array.isArray(val)) return String(val[0] ?? '');
  return val === undefined || val === null ? '' : String(val);
}

function queryId(val: unknown): number | undefined {
  const n = Number(queryText(val));
  return Number.isFinite(n) && n > 0 ? n : undefined;
}

const activeTypeTab = ref<KanbanTypeTabKey>('task');
const typeTabRefs = ref<Array<HTMLButtonElement | null>>([]);
const activeTabSpec = computed(
  () => KANBAN_TYPE_TABS.find((t) => t.key === activeTypeTab.value) ?? KANBAN_TYPE_TABS[0],
);
const activeKinds = computed<RecordKind[]>(() => [activeTabSpec.value.kind]);
const hideArchived = ref(true);
const localSearch = ref(queryText(route.query.q));
const moduleId = ref<number | undefined>(queryId(route.query.module_id));
const stageId = ref<number | undefined>(queryId(route.query.stage_id));

function routeDateRange(): { date_from: string; date_to: string } {
  if (route.query.date_from === undefined && route.query.date_to === undefined) {
    return defaultKanbanDateRange();
  }
  return { date_from: queryText(route.query.date_from), date_to: queryText(route.query.date_to) };
}

const initialDateRange = routeDateRange();
const dateFrom = ref(initialDateRange.date_from);
const dateTo = ref(initialDateRange.date_to);
const dateRangeError = computed(() =>
  dateFrom.value && dateTo.value && dateFrom.value > dateTo.value
    ? '开始日期不能晚于结束日期'
    : '',
);
const columns = ref<KanbanColumnData[]>([]);
const initialLoading = ref(false);
const columnError = ref('');
const cardErrors = ref<Record<string, string>>({});
const dragOverKey = ref<string | null>(null);
const draggingKey = ref<string | null>(null);

const stagePick = reactive({
  open: false,
  card: null as RecordSummary | null,
  targetKey: '',
  moduleId: 0,
  stages: [] as Array<{ id: number; name: string }>,
  chosenStageId: null as number | null,
});

let colLoadSeq = 0;

function queryBase() {
  const tab = activeTabSpec.value;
  const params: Record<string, string | number | undefined> = {
    kind: tab.kind,
    agenda_type: tab.agendaType,
    archived: hideArchived.value ? 0 : undefined,
    q: localSearch.value.trim() || undefined,
    module_id: moduleId.value,
    stage_id: stageId.value,
    date_from: dateFrom.value || undefined,
    date_to: dateTo.value || undefined,
  };
  return params;
}

async function loadColumnItems(col: KanbanColumnData, append = false) {
  if (col.loading || dateRangeError.value) return;
  col.loading = true;
  try {
    const res = await fetchRecords({
      ...queryBase(),
      ...queryForColumn(groupBy.value, col.key, activeKinds.value),
      sort: 'order_no',
      order: 'asc',
      limit: 100,
      cursor: append ? col.nextCursor : undefined,
    });
    const items = (res.data.items ?? []).filter((i) => itemMatchesColumn(groupBy.value, col.key, i));
    cacheRecordSummaries(res.data.items ?? [], res.revision ?? 0);
    if (append) {
      const seen = new Set(col.items.map((i) => `${i.kind}:${i.id}`));
      col.items = [...col.items, ...items.filter((i) => !seen.has(`${i.kind}:${i.id}`))];
    } else {
      col.items = items;
    }
    col.nextCursor = res.data.page?.next_cursor ?? null;
    col.hasMore = Boolean(res.data.page?.has_more);
    col.loaded = true;
    col.error = '';
  } catch (err) {
    col.error = (err as Error)?.message || '列加载失败';
  } finally {
    col.loading = false;
  }
}

let observer: IntersectionObserver | null = null;

function observeColumns() {
  observer?.disconnect();
  if (typeof IntersectionObserver === 'undefined') {
    for (const col of columns.value) if (!col.loaded) void loadColumnItems(col);
    return;
  }
  observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const key = (entry.target as HTMLElement).dataset.columnKey;
      const col = columns.value.find((c) => c.key === key);
      if (col && !col.loaded && !col.loading) void loadColumnItems(col);
    }
  }, { root: document.querySelector('.kanban-board-scroll') ?? null, rootMargin: '0px 400px 0px 400px' });
  for (const el of document.querySelectorAll<HTMLElement>('.kanban-column[data-column-key]')) {
    observer.observe(el);
  }
}

async function rebuildColumns() {
  if (dateRangeError.value) {
    colLoadSeq += 1;
    initialLoading.value = false;
    return;
  }
  const seq = ++colLoadSeq;
  initialLoading.value = true;
  columnError.value = '';
  observer?.disconnect();
  try {
    const prevByKey = new Map(columns.value.map((c) => [c.key, c]));
    const specs = buildKanbanColumns(groupBy.value, activeKinds.value, workspace.modules);
    columns.value = specs.map((s) => {
      const prev = prevByKey.get(s.key);
      return {
        ...s,
        items: prev ? [...prev.items] : [],
        nextCursor: null,
        hasMore: false,
        loading: false,
        loaded: false,
        renderLimit: prev?.renderLimit ?? 80,
      };
    });
    await nextTick();
    if (seq !== colLoadSeq) return;
    observeColumns();
    const eagerCount = columns.value.length <= 40 ? columns.value.length : 10;
    await Promise.all(columns.value.slice(0, eagerCount).map((col) => loadColumnItems(col)));
  } catch (err) {
    columnError.value = (err as Error)?.message || '看板加载失败';
  } finally {
    if (seq === colLoadSeq) initialLoading.value = false;
  }
}

watch([groupBy, activeTypeTab, hideArchived], () => {
  const q = { ...route.query, group: groupBy.value };
  void router.replace({ path: route.path, query: q });
  void rebuildColumns();
});

watch(() => route.query.group, (val) => {
  const normalized = normalizeGroup(queryText(val));
  if (groupBy.value !== normalized) groupBy.value = normalized;
  else if (queryText(val) !== normalized) {
    void router.replace({ path: route.path, query: { ...route.query, group: normalized } });
  }
});

let searchSyncTimer: ReturnType<typeof setTimeout> | null = null;

watch(localSearch, (val) => {
  const q = val.trim();
  if (q === queryText(route.query.q)) return;
  if (searchSyncTimer) clearTimeout(searchSyncTimer);
  searchSyncTimer = setTimeout(() => {
    const next = { ...route.query };
    if (q) next.q = q;
    else delete next.q;
    void router.replace({ path: route.path, query: next });
  }, 250);
});

watch([dateFrom, dateTo], ([from, to]) => {
  if (route.query.date_from !== undefined || route.query.date_to !== undefined) {
    if (from === queryText(route.query.date_from) && to === queryText(route.query.date_to)) return;
  }
  void router.replace({
    path: route.path,
    query: { ...route.query, date_from: from, date_to: to },
  });
});

watch(
  [() => route.query.q, () => route.query.module_id, () => route.query.stage_id, () => route.query.date_from, () => route.query.date_to] as const,
  () => {
    const q = queryText(route.query.q);
    if (localSearch.value !== q) localSearch.value = q;
    moduleId.value = queryId(route.query.module_id);
    stageId.value = queryId(route.query.stage_id);
    const range = routeDateRange();
    dateFrom.value = range.date_from;
    dateTo.value = range.date_to;
    void rebuildColumns();
  },
);

function selectTypeTab(key: KanbanTypeTabKey) {
  activeTypeTab.value = key;
}

function onTypeTabKeydown(event: KeyboardEvent, index: number) {
  let next = -1;
  if (event.key === 'ArrowRight') next = (index + 1) % KANBAN_TYPE_TABS.length;
  else if (event.key === 'ArrowLeft') next = (index - 1 + KANBAN_TYPE_TABS.length) % KANBAN_TYPE_TABS.length;
  else if (event.key === 'Home') next = 0;
  else if (event.key === 'End') next = KANBAN_TYPE_TABS.length - 1;
  if (next < 0) return;
  event.preventDefault();
  activeTypeTab.value = KANBAN_TYPE_TABS[next].key as KanbanTypeTabKey;
  typeTabRefs.value[next]?.focus();
}

const displayedItems = computed(() => {
  const q = localSearch.value.trim().toLowerCase();
  const map = new Map<string, RecordSummary[]>();
  for (const col of columns.value) {
    let list = col.items;
    if (q) list = list.filter((i) => i.title.toLowerCase().includes(q) || (i.owner ?? '').toLowerCase().includes(q));
    const cap = q ? 300 : col.renderLimit;
    map.set(col.key, list.slice(0, cap));
  }
  return map;
});

function visibleCount(col: KanbanColumnData): number {
  return displayedItems.value.get(col.key)?.length ?? 0;
}

function openCard(item: RecordSummary) {
  cacheRecordSummaries([item], getWorkspaceRevision());
  void push(`${item.kind}:${item.id}`);
}

function captureCardRects(): Map<string, DOMRect> {
  const map = new Map<string, DOMRect>();
  for (const el of document.querySelectorAll<HTMLElement>('.kanban-card[data-card-key]')) {
    const key = el.dataset.cardKey;
    if (key && !map.has(key)) map.set(key, el.getBoundingClientRect());
  }
  return map;
}

function runFlipBeforeRects(before: Map<string, DOMRect>) {
  void nextTick(() => {
    for (const el of document.querySelectorAll<HTMLElement>('.kanban-card[data-card-key]')) {
      const key = el.dataset.cardKey;
      if (key && before.has(key)) flip(el, before.get(key)!);
    }
  });
}

function isOverdue(card: RecordSummary): boolean {
  return Boolean(card.due_date && card.due_date < localToday() && !isRecordDone(card.kind, card.status));
}

function cardStatusLabel(card: RecordSummary): string {
  return KANBAN_STATUS_LABELS[normalizeKanbanStatus(card.kind, card.status)];
}

function cardKindLabel(card: RecordSummary): string {
  if (card.kind === 'agenda') return AGENDA_TYPE_LABELS[String(card.agenda_type ?? '')] || '事项';
  return card.kind === 'risk' ? '风险项' : '工作';
}

const COMPACT_TOOLBAR_QUERY = '(max-width: 1024px)';
const isCompactToolbar = ref(
  typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(COMPACT_TOOLBAR_QUERY).matches
    : false,
);
let compactMedia: MediaQueryList | null = null;
const viewRootRef = ref<HTMLElement | null>(null);
const headerShellRef = ref<HTMLElement | null>(null);
let headerSizeObserver: ResizeObserver | null = null;
const boardScrollRef = ref<HTMLElement | null>(null);
const moduleScrollbarRef = ref<HTMLElement | null>(null);
const moduleScrollContentWidth = ref(0);
const moduleScrollClientWidth = ref(0);
const moduleScrollLeft = ref(0);
const moduleScrollVisible = ref(false);
const moduleScrollMax = computed(() => Math.max(0, moduleScrollContentWidth.value - moduleScrollClientWidth.value));
const moduleThumbWidth = computed(() => {
  if (!moduleScrollContentWidth.value) return 100;
  return Math.min(100, Math.max(8, moduleScrollClientWidth.value / moduleScrollContentWidth.value * 100));
});
const moduleThumbLeft = computed(() => {
  if (!moduleScrollContentWidth.value) return 0;
  return Math.min(100 - moduleThumbWidth.value, moduleScrollLeft.value / moduleScrollContentWidth.value * 100);
});
let moduleDrag: { pointerId: number; startX: number; startLeft: number } | null = null;
let boardSizeObserver: ResizeObserver | null = null;

function syncModuleScrollbar() {
  const board = boardScrollRef.value;
  if (!board || groupBy.value !== 'module') {
    moduleScrollVisible.value = false;
    moduleScrollContentWidth.value = 0;
    moduleScrollClientWidth.value = 0;
    moduleScrollLeft.value = 0;
    return;
  }
  moduleScrollContentWidth.value = board.scrollWidth;
  moduleScrollClientWidth.value = board.clientWidth;
  moduleScrollLeft.value = board.scrollLeft;
  moduleScrollVisible.value = board.scrollWidth > board.clientWidth + 1;
  viewRootRef.value?.style.setProperty(
    '--kanban-module-min-height',
    `${Math.max(0, Math.floor(window.innerHeight - board.getBoundingClientRect().top - 32))}px`,
  );
}

function setModuleScrollLeft(value: number) {
  const board = boardScrollRef.value;
  if (!board) return;
  board.scrollLeft = Math.max(0, Math.min(moduleScrollMax.value, value));
  moduleScrollLeft.value = board.scrollLeft;
}

function onBoardHorizontalScroll() {
  if (boardScrollRef.value) moduleScrollLeft.value = boardScrollRef.value.scrollLeft;
}

function onModuleTrackPointerDown(event: PointerEvent) {
  const track = moduleScrollbarRef.value;
  if (!track) return;
  const rect = track.getBoundingClientRect();
  const thumbWidth = rect.width * moduleThumbWidth.value / 100;
  setModuleScrollLeft((event.clientX - rect.left - thumbWidth / 2) / rect.width * moduleScrollContentWidth.value);
}

function onModuleThumbPointerDown(event: PointerEvent) {
  const board = boardScrollRef.value;
  const thumb = event.currentTarget as HTMLElement;
  if (!board) return;
  event.preventDefault();
  moduleDrag = { pointerId: event.pointerId, startX: event.clientX, startLeft: board.scrollLeft };
  thumb.setPointerCapture(event.pointerId);
}

function onModuleThumbPointerMove(event: PointerEvent) {
  const track = moduleScrollbarRef.value;
  if (!moduleDrag || moduleDrag.pointerId !== event.pointerId || !track) return;
  const rect = track.getBoundingClientRect();
  const delta = (event.clientX - moduleDrag.startX) / rect.width * moduleScrollContentWidth.value;
  setModuleScrollLeft(moduleDrag.startLeft + delta);
}

function onModuleThumbPointerUp(event: PointerEvent) {
  if (!moduleDrag || moduleDrag.pointerId !== event.pointerId) return;
  const thumb = event.currentTarget as HTMLElement;
  if (thumb.hasPointerCapture(event.pointerId)) thumb.releasePointerCapture(event.pointerId);
  moduleDrag = null;
}

function onModuleThumbKeydown(event: KeyboardEvent) {
  const delta = event.key === 'ArrowLeft' ? -40 : event.key === 'ArrowRight' ? 40 : 0;
  if (delta) {
    event.preventDefault();
    setModuleScrollLeft(moduleScrollLeft.value + delta);
  } else if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault();
    setModuleScrollLeft(event.key === 'Home' ? 0 : moduleScrollMax.value);
  }
}

let modulePan: { pointerId: number; startX: number; startY: number; startLeft: number; active: boolean; element: HTMLElement } | null = null;

function onModuleAreaPointerDown(event: PointerEvent) {
  const board = boardScrollRef.value;
  const target = event.target as HTMLElement;
  if (groupBy.value !== 'module' || event.button !== 0 || !board || moduleDrag) return;
  if (target.closest('.kanban-card, button, input, select, textarea, a, [role="button"], [role="scrollbar"]')) return;
  modulePan = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    startLeft: board.scrollLeft,
    active: false,
    element: event.currentTarget as HTMLElement,
  };
}

function onModuleAreaPointerMove(event: PointerEvent) {
  if (!modulePan || modulePan.pointerId !== event.pointerId) return;
  const dx = event.clientX - modulePan.startX;
  const dy = event.clientY - modulePan.startY;
  if (!modulePan.active) {
    if (Math.abs(dy) > 6 && Math.abs(dy) > Math.abs(dx)) {
      modulePan = null;
      return;
    }
    if (Math.abs(dx) < 6 || Math.abs(dx) <= Math.abs(dy)) return;
    modulePan.active = true;
    modulePan.element.setPointerCapture(event.pointerId);
  }
  event.preventDefault();
  setModuleScrollLeft(modulePan.startLeft - dx);
}

function onModuleAreaPointerUp(event: PointerEvent) {
  if (!modulePan || modulePan.pointerId !== event.pointerId) return;
  if (modulePan.active) event.preventDefault();
  if (modulePan.element.hasPointerCapture(event.pointerId)) modulePan.element.releasePointerCapture(event.pointerId);
  modulePan = null;
}

watch([groupBy, () => columns.value.length], () => {
  void nextTick(syncModuleScrollbar);
});

function syncHeaderOffset() {
  const header = headerShellRef.value;
  const root = viewRootRef.value;
  if (!header || !root) return;
  const height = Math.ceil(header.getBoundingClientRect().height);
  if (height > 0) {
    root.style.setProperty('--kanban-header-h', `${height}px`);
    root.style.setProperty('--focus-scroll-margin-top', `${height + 24}px`);
  }
}

function onCompactMediaChange(event: MediaQueryListEvent) {
  isCompactToolbar.value = event.matches;
}

const createMenuOpen = ref(false);
const createMenuPinned = ref(false);
const createMenuRef = ref<HTMLElement | null>(null);
const createBtnRef = ref<{ focus: () => void } | null>(null);
let createCloseTimer: ReturnType<typeof setTimeout> | null = null;

function clearCreateCloseTimer() {
  if (createCloseTimer) {
    clearTimeout(createCloseTimer);
    createCloseTimer = null;
  }
}

function focusCreateTrigger() {
  createBtnRef.value?.focus();
}

function closeCreateMenu(returnFocus = false) {
  clearCreateCloseTimer();
  createMenuOpen.value = false;
  createMenuPinned.value = false;
  if (returnFocus) void nextTick(focusCreateTrigger);
}

function openCreateMenu(pin = false) {
  clearCreateCloseTimer();
  createMenuOpen.value = true;
  if (pin) createMenuPinned.value = true;
}

function onCreateMouseEnter() {
  openCreateMenu(false);
}

function onCreateMouseLeave() {
  if (createMenuPinned.value) return;
  clearCreateCloseTimer();
  createCloseTimer = setTimeout(() => {
    createCloseTimer = null;
    if (!createMenuPinned.value) createMenuOpen.value = false;
  }, 180);
}

function onCreateToggle() {
  if (createMenuOpen.value && createMenuPinned.value) closeCreateMenu(false);
  else openCreateMenu(true);
}

function onCreateFocusout(event: FocusEvent) {
  const next = event.relatedTarget as Node | null;
  if (next && createMenuRef.value?.contains(next)) return;
  closeCreateMenu(false);
}

function createMenuItems(): HTMLElement[] {
  return Array.from(createMenuRef.value?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);
}

function focusMenuItem(index: number) {
  const items = createMenuItems();
  if (!items.length) return;
  items[(index + items.length) % items.length]?.focus();
}

function onCreateMenuKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (!createMenuOpen.value) return;
    event.preventDefault();
    event.stopPropagation();
    closeCreateMenu(true);
    return;
  }
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const wasOpen = createMenuOpen.value;
    const currentBefore = createMenuItems().indexOf(document.activeElement as HTMLElement);
    openCreateMenu(true);
    void nextTick(() => {
      const items = createMenuItems();
      if (!wasOpen || currentBefore < 0) focusMenuItem(event.key === 'ArrowDown' ? 0 : items.length - 1);
      else focusMenuItem(currentBefore + (event.key === 'ArrowDown' ? 1 : -1));
    });
    return;
  }
  if (!createMenuOpen.value) return;
  if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault();
    focusMenuItem(event.key === 'Home' ? 0 : createMenuItems().length - 1);
  }
}

function onCreateDocClick(event: MouseEvent) {
  const target = event.target as Node | null;
  if (createMenuOpen.value && target && !createMenuRef.value?.contains(target)) closeCreateMenu(false);
}

function pickCreate(kind: RecordKind) {
  closeCreateMenu(false);
  focusCreateTrigger();
  emit('create', kind);
}

function normalizedStatus(card: RecordSummary): KanbanStatusColumn {
  return normalizeKanbanStatus(card.kind, card.status);
}

// Drag & drop
const dragSource = new Map<string, { fromColKey: string }>();

function onDragStart(event: DragEvent, card: RecordSummary, col: KanbanColumnData) {
  const key = `${card.kind}:${card.id}`;
  draggingKey.value = key;
  dragSource.set(key, { fromColKey: col.key });
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', key);
    event.dataTransfer.setData('application/json', JSON.stringify({ kind: card.kind, id: card.id, key }));
  }
}

function onDragEnd() {
  draggingKey.value = null;
  dragOverKey.value = null;
}

function onDragOver(event: DragEvent, col: KanbanColumnData) {
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
  dragOverKey.value = col.key;
}

function onDrop(event: DragEvent, targetCol: KanbanColumnData) {
  event.preventDefault();
  dragOverKey.value = null;
  draggingKey.value = null;
  const rawKey = event.dataTransfer?.getData('text/plain') ?? '';
  let key = rawKey;
  if (!key) {
    try {
      key = JSON.parse(event.dataTransfer?.getData('application/json') || '{}').key || '';
    } catch {
      key = '';
    }
  }
  const fromInfo = dragSource.get(key);
  const fromCol = columns.value.find((c) => c.key === (fromInfo?.fromColKey ?? '')) ?? columns.value.find((c) => c.items.some((i) => `${i.kind}:${i.id}` === key));
  const card = findCardByKey(key);
  if (!card || !fromCol) return;
  void moveCardTo(card, fromCol, targetCol);
}

function findCardByKey(key: string): RecordSummary | undefined {
  for (const col of columns.value) {
    const found = col.items.find((i) => `${i.kind}:${i.id}` === key);
    if (found) return found;
  }
  return undefined;
}

const { completionState, requestCompletion, submitCompletion } = useCompletionDialog();

async function moveCardTo(card: RecordSummary, fromCol: KanbanColumnData, targetCol: KanbanColumnData) {
  const plan = buildKanbanMovePlan(groupBy.value, targetCol.key, card, workspace.modules);
  if (!plan.ok) {
    if (plan.needsStagePick) {
      stagePick.open = true;
      stagePick.card = card;
      stagePick.targetKey = targetCol.key;
      stagePick.moduleId = plan.needsStagePick.moduleId;
      stagePick.stages = plan.needsStagePick.stages;
      stagePick.chosenStageId = plan.needsStagePick.stages[0]?.id ?? null;
      return;
    }
    if (!plan.reason.startsWith('已在')) toast.warn(plan.reason);
    return;
  }

  if (groupBy.value === 'status' && targetCol.key === 'done') {
    requestCompletion(card, {}, (updated) => {
      const before = captureCardRects();
      removeFromColumn(fromCol, card);
      addToColumn(targetCol, updated);
      notifyRecordsChanged({ upserts: [updated], workspaceRevision: getWorkspaceRevision() });
      runFlipBeforeRects(before);
    });
    return;
  }

  await performOptimisticMove(card, fromCol, targetCol, plan.changes);
}

async function performOptimisticMove(card: RecordSummary, fromCol: KanbanColumnData, targetCol: KanbanColumnData, changes: Record<string, unknown>) {
  const beforeRects = captureCardRects();
  const fromSnapshot = fromCol.items.slice();
  const toSnapshot = targetCol.items.slice();
  const optimistic = { ...card, ...changes };

  removeFromColumn(fromCol, card);
  addToColumn(targetCol, optimistic);
  runFlipBeforeRects(beforeRects);

  try {
    const res = await updateRecord(card.kind, card.id, changes, { ifMatch: getWorkspaceRevision() });
    const saved = res.data.item;
    targetCol.items = targetCol.items.map((i) => (i.id === card.id && i.kind === card.kind ? saved : i));
    if (!itemMatchesColumn(groupBy.value, targetCol.key, saved)) removeFromColumn(targetCol, saved);
    notifyRecordsChanged({ upserts: [saved], workspaceRevision: res.revision ?? undefined, source: 'kanban-move' });
  } catch (err) {
    fromCol.items = fromSnapshot;
    targetCol.items = toSnapshot;
    const key = `${card.kind}:${card.id}`;
    cardErrors.value = { ...cardErrors.value, [key]: (err as Error)?.message || '移动失败' };
    setTimeout(() => {
      const next = { ...cardErrors.value };
      delete next[key];
      cardErrors.value = next;
    }, 3500);
    toast.error((err as Error)?.message || '移动失败，已还原', undefined, () => void performOptimisticMove(card, fromCol, targetCol, changes));
  }
}

function removeFromColumn(col: KanbanColumnData, card: { id: number; kind: string }) {
  col.items = col.items.filter((i) => !(i.id === card.id && i.kind === card.kind));
}

function addToColumn(col: KanbanColumnData, item: RecordSummary) {
  if (col.items.some((i) => i.id === item.id && i.kind === item.kind)) {
    col.items = col.items.map((i) => (i.id === item.id && i.kind === item.kind ? item : i));
  } else {
    col.items = [item, ...col.items];
  }
}

function confirmStagePick() {
  if (!stagePick.card || !stagePick.chosenStageId) return;
  const card = stagePick.card;
  const fromCol = columns.value.find((c) => c.items.some((i) => i.id === card.id && i.kind === card.kind)) ?? columns.value[0];
  const targetCol = columns.value.find((c) => c.key === stagePick.targetKey);
  stagePick.open = false;
  if (!targetCol || !fromCol) return;
  void performOptimisticMove(card, fromCol, targetCol, { module_id: stagePick.moduleId, stage_id: stagePick.chosenStageId });
}

const stopRecordSync = onRecordsChanged((event) => {
  if (event.source === 'kanban-move') return;
  if (event.deletedKeys?.length) {
    const del = new Set(event.deletedKeys);
    for (const col of columns.value) col.items = col.items.filter((i) => !del.has(`${i.kind}:${i.id}`));
  }
  for (const up of event.upserts ?? []) {
    for (const col of columns.value) {
      const idx = col.items.findIndex((i) => i.id === up.id && i.kind === up.kind);
      if (idx >= 0) {
        const next = col.items.slice();
        next[idx] = { ...col.items[idx], ...up };
        col.items = next;
      }
    }
  }
});

defineExpose({ reload: rebuildColumns });

onMounted(() => {
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    compactMedia = window.matchMedia(COMPACT_TOOLBAR_QUERY);
    isCompactToolbar.value = compactMedia.matches;
    compactMedia.addEventListener?.('change', onCompactMediaChange);
  }
  syncHeaderOffset();
  if (typeof ResizeObserver !== 'undefined' && headerShellRef.value) {
    headerSizeObserver = new ResizeObserver(() => syncHeaderOffset());
    headerSizeObserver.observe(headerShellRef.value);
  }
  if (typeof ResizeObserver !== 'undefined' && boardScrollRef.value) {
    boardSizeObserver = new ResizeObserver(() => syncModuleScrollbar());
    boardSizeObserver.observe(boardScrollRef.value);
  }
  syncModuleScrollbar();
  window.addEventListener('resize', syncHeaderOffset);
  window.addEventListener('resize', syncModuleScrollbar);
  document.addEventListener('click', onCreateDocClick);
  const rawGroup = queryText(route.query.group);
  if (rawGroup && rawGroup !== groupBy.value) {
    void router.replace({ path: route.path, query: { ...route.query, group: groupBy.value } });
  }
  if (!workspace.modules.length) {
    // App.vue bootstrap may still be in flight; rebuild when it arrives.
    const stop = watch(() => workspace.modules.length, (len) => {
      if (len > 0) {
        stop();
        void rebuildColumns();
      }
    });
    setTimeout(() => {
      if (!columns.value.length) void rebuildColumns();
    }, 800);
  }
  void rebuildColumns();
});

onBeforeUnmount(() => {
  compactMedia?.removeEventListener?.('change', onCompactMediaChange);
  compactMedia = null;
  clearCreateCloseTimer();
  document.removeEventListener('click', onCreateDocClick);
  if (searchSyncTimer) clearTimeout(searchSyncTimer);
  stopRecordSync();
  headerSizeObserver?.disconnect();
  headerSizeObserver = null;
  boardSizeObserver?.disconnect();
  boardSizeObserver = null;
  window.removeEventListener('resize', syncHeaderOffset);
  window.removeEventListener('resize', syncModuleScrollbar);
  observer?.disconnect();
});
</script>

<template>
  <div ref="viewRootRef" class="kanban-view" :class="{ 'is-module-group': groupBy === 'module' }" data-testid="kanban-view" data-view-root="board" :data-loading="initialLoading ? 'true' : 'false'">
    <header ref="headerShellRef" class="ui-page-header-shell">
      <UiPageHeader main-class="kanban-topbar kanban-title-row">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><rect x="4" y="4" width="4.5" height="16" rx="1.2" /><rect x="9.75" y="4" width="4.5" height="11" rx="1.2" /><rect x="15.5" y="4" width="4.5" height="14" rx="1.2" /></svg>
          </span>
        </template>
        <template #title>
          <h1 class="view-title">工作看板</h1>
        </template>
        <template #context>
          <div class="group-switch" role="group" aria-label="分组方式">
            <button
              v-for="g in (['status', 'module'] as KanbanGroupBy[])"
              :key="g"
              type="button"
              class="group-btn"
              :class="{ 'is-active': groupBy === g }"
              :data-group="g"
              :aria-pressed="groupBy === g"
              @click="groupBy = g"
            >{{ GROUP_LABELS[g] }}</button>
          </div>
        </template>
        <template #back>
          <UiBackLink class="board-back" />
        </template>
      </UiPageHeader>
    </header>

    <div class="kanban-filters ui-tab-bar">
      <div class="kind-toggles" role="tablist" aria-label="记录类型">
        <UiTabTrack>
          <button
            v-for="(tab, index) in KANBAN_TYPE_TABS"
            :id="`kanban-type-tab-${tab.key}`"
            :key="tab.key"
            :ref="(el) => { typeTabRefs[index] = el as HTMLButtonElement | null }"
            type="button"
            role="tab"
            class="kind-chip"
            :class="{ 'is-active': activeTypeTab === tab.key }"
            :data-tab="tab.key"
            :data-kind="tab.kind"
            :aria-selected="activeTypeTab === tab.key"
            aria-controls="kanban-board-scroll"
            :tabindex="activeTypeTab === tab.key ? 0 : -1"
            @click="selectTypeTab(tab.key as KanbanTypeTabKey)"
            @keydown="onTypeTabKeydown($event, index)"
          >
            <svg class="tab-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path v-if="tab.key === 'task'" d="M8 4h8m-9 1H5v16h14V5h-2M8 13l3 3 5-6" />
              <path v-else-if="tab.key === 'risk'" d="M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3zM12 10v4m0 3v.1" />
              <path v-else-if="tab.key === 'report'" d="M4 4v16h17M9 15v-4m5 4V6m5 9V9" />
              <path v-else-if="tab.key === 'communicate'" d="M6 4h12a3 3 0 0 1 3 3v8a3 3 0 0 1-3 3H9l-5 3v-4a3 3 0 0 1-1-2V7a3 3 0 0 1 3-3zM8 9h8m-8 4h5" />
              <path v-else d="M12 2 22 12 12 22 2 12zM8.5 12l2.5 2.5 4.5-5" />
            </svg>
            {{ tab.label }}
          </button>
        </UiTabTrack>
      </div>
      <input
        v-model="localSearch"
        type="search"
        class="board-search"
        data-testid="board-search"
        aria-label="搜索看板卡片"
        placeholder="搜索看板卡片"
      />
      <template v-if="!isCompactToolbar">
        <div class="date-range-filter" role="group" aria-label="截止日期筛选">
          <span class="date-range-label">截止</span>
          <input
            v-model="dateFrom"
            type="date"
            class="date-input"
            data-testid="kanban-date-from"
            aria-label="开始日期"
            :aria-invalid="dateRangeError ? 'true' : 'false'"
          />
          <span class="date-range-sep" aria-hidden="true">至</span>
          <input
            v-model="dateTo"
            type="date"
            class="date-input"
            data-testid="kanban-date-to"
            aria-label="结束日期"
            :aria-invalid="dateRangeError ? 'true' : 'false'"
          />
        </div>
        <UiSwitch v-model="hideArchived" label="隐藏归档" />
      </template>
      <UiPopover v-else placement="bottom-start" aria-label="筛选条件">
        <template #reference="{ open }">
          <UiButton size="sm" variant="secondary" data-testid="kanban-filter-btn" :aria-expanded="open" aria-haspopup="dialog">筛选</UiButton>
        </template>
        <div class="filter-popover-body">
          <div class="date-range-filter" role="group" aria-label="截止日期筛选">
            <span class="date-range-label">截止</span>
            <input
              v-model="dateFrom"
              type="date"
              class="date-input"
              data-testid="kanban-date-from"
              aria-label="开始日期"
              :aria-invalid="dateRangeError ? 'true' : 'false'"
            />
            <span class="date-range-sep" aria-hidden="true">至</span>
            <input
              v-model="dateTo"
              type="date"
              class="date-input"
              data-testid="kanban-date-to"
              aria-label="结束日期"
              :aria-invalid="dateRangeError ? 'true' : 'false'"
            />
          </div>
          <UiSwitch v-model="hideArchived" label="隐藏归档" />
        </div>
      </UiPopover>
      <UiButton size="sm" variant="secondary" data-testid="kanban-refresh-btn" @click="rebuildColumns">
        <svg class="refresh-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10a8 8 0 1 0-1 7M20 4v6h-6" /></svg>
        刷新
      </UiButton>
      <div
        ref="createMenuRef"
        class="create-menu"
        data-testid="kanban-create-menu"
        @mouseenter="onCreateMouseEnter"
        @mouseleave="onCreateMouseLeave"
        @focusout="onCreateFocusout"
        @keydown="onCreateMenuKeydown"
      >
        <UiButton
          ref="createBtnRef"
          size="sm"
          variant="primary"
          class="create-trigger"
          data-testid="kanban-new-btn"
          aria-haspopup="menu"
          :aria-expanded="createMenuOpen"
          aria-controls="kanban-create-menu-list"
          @click="onCreateToggle"
        >
          新建
          <svg class="create-caret" :class="{ 'is-open': createMenuOpen }" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </UiButton>
        <div v-if="createMenuOpen" class="create-menu-pop">
          <div id="kanban-create-menu-list" class="create-menu-panel" role="menu" aria-label="新建类型" data-testid="kanban-create-menu-list">
            <button type="button" role="menuitem" class="create-menu-item" data-testid="kanban-create-task" @click="pickCreate('task')">新建工作</button>
            <button type="button" role="menuitem" class="create-menu-item" data-testid="kanban-create-risk" @click="pickCreate('risk')">新建风险项</button>
            <button type="button" role="menuitem" class="create-menu-item" data-testid="kanban-create-agenda" @click="pickCreate('agenda')">新建事项</button>
          </div>
        </div>
      </div>
    </div>

    <p v-if="dateRangeError" class="kanban-date-error" data-testid="kanban-date-error" role="alert">{{ dateRangeError }}</p>
    <p v-if="columnError" class="kanban-error" role="alert">{{ columnError }}</p>

    <div id="kanban-board-scroll" ref="boardScrollRef" class="kanban-board-scroll" :class="`is-${groupBy}`" role="tabpanel" :aria-labelledby="`kanban-type-tab-${activeTypeTab}`" data-testid="kanban-board-scroll" @scroll="onBoardHorizontalScroll">
      <section
        v-for="col in columns"
        :key="col.key"
        class="kanban-column surface-card"
        :class="{ 'is-drag-over': dragOverKey === col.key }"
        :data-column-key="col.key"
        :data-testid="`kanban-col-${col.key}`"
        @pointerdown="onModuleAreaPointerDown"
        @pointermove="onModuleAreaPointerMove"
        @pointerup="onModuleAreaPointerUp"
        @pointercancel="onModuleAreaPointerUp"
      >
        <header
          class="kanban-col-header"
          :data-drop-key="col.key"
          @dragover.prevent="onDragOver($event, col)"
          @drop.prevent="onDrop($event, col)"
        >
          <div class="col-title-wrap">
            <div class="col-title-line">
              <span v-if="groupBy === 'status'" class="col-status-dot" :class="`is-${col.key}`" aria-hidden="true" />
              <span class="col-title">{{ col.label }}</span>
            </div>
            <span v-if="col.sublabel" class="col-sub">{{ col.sublabel }}</span>
          </div>
          <span class="col-count tabular" :data-count-for="col.key">{{ col.items.length }}</span>
        </header>

        <div
          class="kanban-drop-zone"
          :class="{ 'is-over': dragOverKey === col.key }"
          @dragover.prevent="onDragOver($event, col)"
          @dragleave="(e) => { if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node | null)) dragOverKey = null; }"
          @drop.prevent="onDrop($event, col)"
        >
          <article
            v-for="card in displayedItems.get(col.key) || []"
            :key="`${card.kind}:${card.id}`"
            class="kanban-card surface-card"
            :class="[`kind-${card.kind}`, { 'is-dragging': draggingKey === `${card.kind}:${card.id}`, 'has-error': cardErrors[`${card.kind}:${card.id}`] }]"
            draggable="true"
            :data-kind="card.kind"
            :data-card-key="`${card.kind}:${card.id}`"
            tabindex="-1"
            @dragstart="onDragStart($event, card, col)"
            @dragend="onDragEnd"
            @click="(e) => { if (!(e.target as HTMLElement).closest('button, select, input')) openCard(card); }"
            @keydown.enter.self="openCard(card)"
          >
            <button type="button" class="card-open" @click="openCard(card)">
              <div class="card-top">
                <span class="kind-badge" :data-kind-badge="card.kind">{{ cardKindLabel(card) }}</span>
                <UiBadge v-if="groupBy !== 'status'" :variant="statusBadgeVariant(card.status)">{{ cardStatusLabel(card) }}</UiBadge>
                <UiTag v-if="card.need_info">待补</UiTag>
              </div>
              <p class="card-context">
                <span class="card-module">{{ card.module_name || '未分配模块' }}</span>
                <template v-if="card.stage_name">
                  <span class="card-context-separator" aria-hidden="true">/</span>
                  <span class="card-stage">{{ card.stage_name }}</span>
                </template>
              </p>
              <p class="card-title">{{ card.title }}</p>
            </button>
            <p v-if="cardErrors[`${card.kind}:${card.id}`]" class="card-inline-error" role="alert">{{ cardErrors[`${card.kind}:${card.id}`] }}</p>
            <div class="card-bottom">
              <div class="card-meta tabular">
                <span v-if="card.owner" class="card-owner">
                  <span class="owner-initial" aria-hidden="true">{{ Array.from(card.owner.trim())[0] }}</span>
                  {{ card.owner }}
                </span>
                <span v-if="card.due_date" class="card-due" :class="{ 'is-overdue': isOverdue(card) }">
                  <svg v-if="!isOverdue(card)" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
                    <rect x="3" y="5" width="18" height="16" rx="3" /><path d="M7 3v4m10-4v4M3 10h18" />
                  </svg>
                  <span v-if="isOverdue(card)" class="overdue-icon" aria-label="逾期">!</span>{{ card.due_date.slice(5) }}
                </span>
              </div>
              <span
                class="status-glyph"
                :class="`is-${normalizedStatus(card)}`"
                role="img"
                :aria-label="KANBAN_STATUS_LABELS[normalizedStatus(card)]"
                :title="cardStatusLabel(card)"
              >
                <svg v-if="normalizedStatus(card) === 'todo'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" />
                </svg>
                <svg v-else-if="normalizedStatus(card) === 'doing'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" /><path d="M10 8.5l5.2 3.5-5.2 3.5z" fill="currentColor" stroke="none" />
                </svg>
                <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="12" r="8.5" /><path d="M8 12.2l2.7 2.7 5.5-5.8" />
                </svg>
              </span>
            </div>
          </article>
          <div v-if="col.loading && !col.items.length" class="col-skeleton"><UiSkeleton :lines="4" /></div>
          <div v-else-if="col.loaded && !visibleCount(col)" class="col-empty" :data-empty-for="col.key">
            {{ localSearch.trim() ? '无匹配卡片' : '暂无卡片' }}
          </div>
        </div>

        <footer class="kanban-col-footer">
          <UiButton
            v-if="visibleCount(col) < col.items.length"
            size="sm"
            variant="ghost"
            @click="col.renderLimit += 80"
          >显示更多</UiButton>
          <UiButton
            v-if="col.hasMore"
            size="sm"
            variant="secondary"
            :loading="col.loading"
            :data-testid="`kanban-load-more-${col.key}`"
            @click="loadColumnItems(col, true)"
          >加载更多</UiButton>
        </footer>
      </section>

      <div v-if="!columns.length && !initialLoading" class="kanban-empty surface-card">暂无匹配列</div>
    </div>

    <div v-if="groupBy === 'module'" v-show="moduleScrollVisible" class="kanban-horizontal-scrollbar" data-testid="kanban-horizontal-scrollbar">
      <div ref="moduleScrollbarRef" class="kanban-horizontal-scrollbar-track" @pointerdown.self="onModuleTrackPointerDown">
        <div
          class="kanban-horizontal-scrollbar-thumb"
          role="scrollbar"
          aria-label="横向浏览模块"
          aria-orientation="horizontal"
          aria-controls="kanban-board-scroll"
          :aria-valuemin="0"
          :aria-valuemax="moduleScrollMax"
          :aria-valuenow="moduleScrollLeft"
          tabindex="0"
          :style="{ width: `${moduleThumbWidth}%`, left: `${moduleThumbLeft}%` }"
          @pointerdown="onModuleThumbPointerDown"
          @pointermove="onModuleThumbPointerMove"
          @pointerup="onModuleThumbPointerUp"
          @pointercancel="onModuleThumbPointerUp"
          @keydown="onModuleThumbKeydown"
        ></div>
      </div>
    </div>

    <CompletionDialog
      :open="completionState.open"
      :item="completionState.item"
      :on-submit="submitCompletion"
      @update:open="(v) => { completionState.open = v; }"
    />

    <UiDialog :open="stagePick.open" title="选择目标模块阶段" size="sm" @update:open="(v) => { stagePick.open = v; }">
      <label class="sp-label" for="stage-pick-select">目标阶段</label>
      <select id="stage-pick-select" v-model="stagePick.chosenStageId" class="sp-select" data-testid="stage-pick-select">
        <option v-for="s in stagePick.stages" :key="s.id" :value="s.id">{{ s.name }}</option>
      </select>
      <template #footer>
        <UiButton variant="secondary" @click="stagePick.open = false">取消</UiButton>
        <UiButton variant="primary" :disabled="!stagePick.chosenStageId" data-testid="stage-pick-confirm" @click="confirmStagePick">确认移动</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.kanban-view {
  --board-inset: var(--space-7);
  --board-paper: var(--bg);
  --board-lane: color-mix(in srgb, var(--secondary) 6%, var(--bg));
  isolation: isolate;
  background: var(--board-paper);
  display: flex;
  flex-direction: column;
  min-height: 100dvh;
  box-sizing: border-box;
  padding: 0 0 var(--space-6);
  gap: var(--space-6);
}
:root[data-theme$="-dark"] .kanban-view {
  --board-lane: color-mix(in srgb, var(--primary) 3%, var(--bg));
}
.kanban-view.is-module-group { padding-bottom: 0; }
.kanban-view > :not(.ui-page-header-shell) { margin-inline: var(--board-inset); }
.view-title { margin: 0; font-size: 20px; line-height: 28px; color: var(--ink); font-weight: 600; }
.group-switch { display: flex; max-width: 100%; padding: 2px; border-radius: var(--radius-md); background: var(--neutral-soft); }
.group-btn { min-height: 28px; height: auto; padding: 0 var(--space-5); border: 0; border-radius: 8px; background-color: transparent; color: var(--secondary); font: inherit; font-size: var(--fs-sm); cursor: pointer; transition: background-color var(--motion-fast) var(--ease-standard), color var(--motion-fast) var(--ease-standard); }
.group-btn:hover { color: var(--primary); background: var(--accent-soft); }
.group-btn.is-active { background-color: var(--surface); color: var(--ink); font-weight: 600; box-shadow: var(--shadow-card), 0 0 0 1px var(--line); }
.group-btn:focus-visible, .kind-chip:focus-visible, .board-search:focus-visible, .date-input:focus-visible, .create-menu-item:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.kanban-filters { position: relative; display: flex; align-items: center; column-gap: var(--space-4); row-gap: var(--space-2); flex-wrap: wrap; min-width: 0; width: auto; }
.filter-popover-body { display: flex; flex-direction: column; gap: var(--space-4); padding: var(--space-2); min-width: min(260px, calc(100vw - 88px)); max-width: 100%; }
/* Keep wrapped controls on the same paper as the selected tab. */
.kanban-filters::before {
  content: '';
  position: absolute;
  z-index: -1;
  inset-inline: calc(-1 * var(--board-inset));
  top: calc(-1 * var(--space-6));
  bottom: 0;
  background: var(--tab-bar-fill);
  pointer-events: none;
}
.kind-toggles { --tab-paper: var(--board-paper); max-width: 100%; overflow-x: auto; }
.kind-chip { display: inline-flex; align-items: center; justify-content: center; gap: var(--space-3); min-height: var(--tab-bar-height); padding: var(--space-1) var(--space-6); border: 0; background: transparent; color: var(--tab-label); font: inherit; font-size: var(--fs-md); font-weight: 600; cursor: pointer; }
.kind-chip:focus-visible { outline-offset: -2px; }
.date-range-filter { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2) var(--space-3); min-width: 0; max-width: 100%; }
.date-range-label, .date-range-sep { color: var(--secondary); font-size: var(--fs-sm); white-space: nowrap; }
.date-input { width: 130px; min-width: 0; max-width: 100%; min-height: 30px; height: auto; padding: 0 var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; }
.date-input[aria-invalid="true"] { border-color: var(--danger); }
.board-search { min-height: 32px; height: auto; margin-left: auto; padding: 0 var(--space-5); border: 1px solid var(--line); border-radius: var(--radius-sm); background-color: var(--surface-subtle); color: var(--text); font-size: var(--fs-sm); width: 180px; min-width: 110px; flex: 0 1 180px; }
.kanban-filters > .date-range-filter {
  background: var(--surface-subtle);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 0 var(--space-4);
  gap: var(--space-2);
}
.kanban-filters > .date-range-filter .date-input {
  width: 122px;
  border-color: transparent;
  background: transparent;
}
.kanban-filters > .date-range-filter .date-input[aria-invalid="true"] { border-color: var(--danger); }
.kanban-filters > .date-range-filter .date-input:focus-visible { outline-offset: -1px; }
.board-search::placeholder { color: var(--muted); }
.kanban-filters > .ui-btn, .create-menu .create-trigger { min-height: 32px; padding-inline: var(--space-5); }
.kanban-filters > .ui-btn:not(:hover) { border-color: var(--line); }
.kanban-date-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.create-menu { position: relative; flex: none; }
.create-caret { margin-left: 2px; transition: transform var(--motion-fast) var(--ease-standard); }
.create-caret.is-open { transform: rotate(180deg); }
.create-menu-pop { position: absolute; top: 100%; right: 0; z-index: var(--z-dropdown); padding-top: 4px; }
.create-menu-panel { min-width: 156px; padding: var(--space-2); border: 1px solid var(--line); border-radius: 12px; background: var(--surface); box-shadow: var(--shadow-pop); }
.create-menu-item { display: flex; align-items: center; width: 100%; height: 34px; padding: 0 var(--space-5); border: 0; border-radius: 8px; background: transparent; color: var(--text); font: inherit; font-size: var(--fs-sm); text-align: left; cursor: pointer; white-space: nowrap; }
.create-menu-item:hover, .create-menu-item:focus-visible { background: var(--accent-soft); color: var(--primary); outline-offset: -2px; }
.kanban-error { margin: 0; color: var(--danger); font-size: var(--fs-sm); }
.kanban-board-scroll { display: flex; align-items: stretch; gap: var(--space-5); min-width: 0; max-width: 100%; overflow: visible; padding-bottom: var(--space-4); }
.kanban-column { flex: 1 1 0; min-width: 0; background: var(--board-lane); border-color: transparent; box-shadow: none; border-radius: var(--radius-lg); display: flex; flex-direction: column; height: auto; max-height: none; overflow: visible; transition: background-color var(--motion-fast) var(--ease-standard), border-color var(--motion-fast) var(--ease-standard), box-shadow var(--motion-fast) var(--ease-standard); }
.kanban-board-scroll.is-status { overflow: visible; }
.kanban-board-scroll.is-module { overflow-x: auto; overflow-y: visible; padding-bottom: 32px; scrollbar-width: none; }
.kanban-board-scroll.is-module::-webkit-scrollbar { display: none; }
.kanban-horizontal-scrollbar { position: fixed; z-index: var(--z-sticky); left: var(--space-7); right: var(--space-7); bottom: 0; height: 16px; margin-inline: 0; padding: 4px 0; box-sizing: border-box; border-top: 1px solid var(--line-strong); background: var(--surface); }
.kanban-horizontal-scrollbar-track { position: relative; width: 100%; height: 8px; overflow: hidden; background: var(--neutral-soft); }
.kanban-horizontal-scrollbar-thumb { position: absolute; top: 0; bottom: 0; min-height: 8px; border: 0; border-radius: var(--radius-pill); background: var(--secondary); cursor: grab; touch-action: none; user-select: none; }
.kanban-horizontal-scrollbar-thumb:hover { background: var(--primary); }
.kanban-horizontal-scrollbar-thumb:active { cursor: grabbing; }
.kanban-horizontal-scrollbar-thumb:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
.kanban-board-scroll.is-module .kanban-column { flex: 0 0 calc(20% + 5.6px); width: calc(20% + 5.6px); max-width: none; min-height: var(--kanban-module-min-height, 240px); cursor: grab; touch-action: pan-y; }
.kanban-board-scroll.is-module .kanban-column:active { cursor: grabbing; }
.kanban-board-scroll.is-module .kanban-col-header { position: relative; top: auto; }
.kanban-column.is-drag-over { background-color: color-mix(in srgb, var(--accent-soft) 65%, var(--board-lane)); border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary); }
.kanban-col-header { position: relative; z-index: 5; display: flex; align-items: center; gap: var(--space-4); min-height: 42px; padding: var(--space-5) var(--space-6) 0; border-radius: var(--radius-lg) var(--radius-lg) 0 0; background: var(--board-lane); }
@media (min-width: 801px) {
  .kanban-col-header { position: sticky; top: var(--kanban-header-h, 73px); }
}
.col-title-wrap { min-width: 0; display: flex; flex-direction: column; gap: var(--space-1); }
.col-title-line { display: flex; align-items: center; gap: var(--space-4); min-width: 0; }
.col-status-dot { width: 14px; height: 14px; flex: none; border-radius: 50%; border: 2px solid var(--secondary); }
.col-status-dot.is-todo { border-style: dashed; }
.col-status-dot.is-doing { border-color: var(--info); background: linear-gradient(90deg, var(--info) 50%, transparent 50%); }
.col-status-dot.is-done { border-color: var(--ok); background: var(--ok); box-shadow: inset 0 0 0 2px var(--board-lane); }
.col-title { font-size: var(--fs-md); font-weight: 600; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.col-sub { font-size: var(--fs-xs); color: var(--secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.col-count { flex: none; min-width: 34px; box-sizing: border-box; text-align: center; font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); background-color: var(--surface); padding: 2px 9px; border-radius: 7px; }
.kanban-drop-zone { flex: 1 1 auto; overflow: visible; padding: var(--space-5); display: flex; flex-direction: column; gap: var(--space-5); min-height: 120px; border-radius: 0 0 13px 13px; transition: background-color var(--motion-fast) var(--ease-standard), box-shadow var(--motion-fast) var(--ease-standard); }
.kanban-drop-zone.is-over { background: color-mix(in srgb, var(--primary) 6%, transparent); box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--primary) 45%, transparent); }
.kanban-card { border-radius: 13px; padding: var(--space-6); box-shadow: var(--shadow-card), 0 4px 10px color-mix(in srgb, var(--ink) 3%, transparent); background-color: var(--surface); border-color: var(--line); cursor: grab; transition: transform var(--motion-fast) var(--ease-standard), border-color var(--motion-fast) var(--ease-standard), box-shadow var(--motion-fast) var(--ease-standard); }
.kanban-card:hover { transform: translateY(-1px); border-color: color-mix(in srgb, var(--primary) 48%, var(--line)); box-shadow: var(--shadow-pop); }
.kanban-card:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
.kanban-card:active { cursor: grabbing; }
.kanban-card.is-dragging { opacity: 0.45; }
.kanban-card.has-error { border-color: var(--danger); background-color: var(--danger-soft); }
.card-top { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.kind-badge { display: inline-flex; align-items: center; min-height: 22px; padding: 1px var(--space-4); border-radius: 6px; font-size: var(--fs-xs); font-weight: 600; line-height: 1.4; }
.kind-task .kind-badge { color: var(--primary); background: color-mix(in srgb, var(--primary) 13%, var(--surface)); }
.kind-risk .kind-badge { color: var(--danger); background: color-mix(in srgb, var(--danger) 11%, var(--surface)); }
.kind-agenda .kind-badge { color: var(--warn); background: color-mix(in srgb, var(--warn) 14%, var(--surface)); }
.card-context { flex: 1 1 100px; min-width: 0; display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); margin: 0; color: var(--secondary); font-size: var(--fs-xs); line-height: 1.5; }
.card-module { font-weight: 500; overflow-wrap: anywhere; }
.card-stage { overflow-wrap: anywhere; }
.card-context-separator { color: var(--secondary); }
.card-title { width: 100%; margin: 0; font-size: var(--fs-lg); font-weight: 600; color: var(--text); line-height: 1.5; overflow-wrap: anywhere; }
.kanban-card:hover .card-title { color: var(--primary); }
.card-bottom { display: flex; align-items: center; justify-content: space-between; gap: var(--space-4); margin-top: var(--space-6); min-height: 24px; }
.card-meta { flex: 1; min-width: 0; display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2) var(--space-6); font-size: var(--fs-xs); color: var(--secondary); }
.card-owner, .card-due { display: inline-flex; align-items: center; gap: var(--space-3); min-width: 0; overflow-wrap: anywhere; }
.owner-initial { display: inline-grid; place-items: center; flex: none; width: 24px; height: 24px; border-radius: 50%; background: var(--accent-soft); color: var(--primary); font-weight: 600; }
.card-due.is-overdue { color: var(--danger); font-weight: 600; }
.overdue-icon { display: inline-flex; align-items: center; justify-content: center; width: 14px; height: 14px; border-radius: 50%; background-color: var(--danger); color: var(--on-danger); font-size: 10px; margin-right: 3px; }
.status-glyph { flex: none; display: inline-flex; align-items: center; justify-content: center; }
.status-glyph svg { width: 19px; height: 19px; }
.status-glyph.is-todo { color: var(--warn); }
.status-glyph.is-doing { color: var(--info); }
.status-glyph.is-done { color: var(--ok); }
.card-inline-error { margin: var(--space-3) 0 0; font-size: var(--fs-xs); color: var(--danger); }
.card-open { display: flex; flex-wrap: wrap; gap: var(--space-4); align-items: center; width: 100%; margin: 0; padding: 0; border: 0; border-radius: var(--radius-sm); background: transparent; color: inherit; font: inherit; text-align: left; cursor: pointer; }
.card-open:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 3px; }
.col-skeleton { min-height: 120px; box-sizing: border-box; padding: var(--space-3); }
.col-empty { margin: var(--space-3); min-height: 96px; display: flex; align-items: center; justify-content: center; border: 1px dashed var(--line-strong); border-radius: 12px; color: var(--secondary); font-size: var(--fs-xs); }
.kanban-col-footer { margin-top: auto; padding: var(--space-2) var(--space-5); border-top: 1px solid var(--line); border-radius: 0 0 13px 13px; background: var(--surface); display: flex; justify-content: center; gap: var(--space-2); min-height: 38px; }
.kanban-col-footer:empty { display: none; }
.kanban-empty { padding: var(--space-6); color: var(--secondary); }
.sp-label { display: block; font-size: var(--fs-xs); color: var(--secondary); margin-bottom: var(--space-2); }
.sp-select { width: 100%; height: 34px; border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); padding: 0 var(--space-2); }
@media (min-width: 701px) {
  .kanban-filters > :not(.kind-toggles) { margin-bottom: var(--space-5); }
  .kanban-filters > .date-range-filter, .board-search, .kanban-filters > .ui-btn:not(:disabled) {
    color-scheme: dark;
    color: white;
    background: rgb(255 255 255 / 9%);
    border-color: rgb(255 255 255 / 42%);
  }
  .kanban-filters > .date-range-filter :is(.date-input, .date-range-label, .date-range-sep),
  .kanban-filters > .ui-switch, .board-search::placeholder { color: white; }
  .kanban-filters > .date-range-filter .date-input[aria-invalid="true"] { border-color: white; border-style: dashed; }
  .kanban-filters > .ui-switch :deep(.ui-switch-track) { background: transparent; box-shadow: inset 0 0 0 1px white; }
  .kanban-filters > .ui-switch :deep(.ui-switch-thumb) { background: white; }
  .kanban-filters > .ui-switch[aria-checked="true"] :deep(.ui-switch-track) { background: white; }
  .kanban-filters > .ui-switch[aria-checked="true"] :deep(.ui-switch-thumb) { background: var(--tab-bar-fill); }
  .kanban-filters > .ui-btn:hover:not(:disabled) { background: rgb(255 255 255 / 18%); }
  .create-menu .create-trigger { background: white; color: var(--tab-bar-fill); border-color: transparent; }
  .create-menu .create-trigger:hover { background: color-mix(in srgb, white 90%, var(--tab-bar-fill)); }
  .kanban-filters :is(.board-search, .date-input, .ui-switch, .ui-btn):focus-visible { outline-color: white; }
}
@media (min-width: 1200px) and (max-width: 1299px) {
  .kind-chip { padding-inline: var(--space-5); }
  .board-search { flex-basis: 140px; }
}
@media (min-width: 1025px) and (max-width: 1100px) {
  .board-search { flex-basis: 112px; }
}
@media (max-width: 700px) {
  .kanban-filters::before { bottom: auto; height: calc(var(--space-6) + var(--tab-bar-height)); }
  .kind-toggles { flex-basis: 100%; }
  .kind-toggles .kind-chip { flex: 1 0 auto; }
  .kanban-filters .board-search { flex-basis: 90px; }
}
@media (max-width: 1199px) {
  .tab-icon, .refresh-icon { display: none; }
  .kind-chip { padding-inline: var(--space-5); }
  .kanban-filters > .ui-btn, .create-menu .create-trigger { padding-inline: var(--space-4); }
}
@media (max-width: 767px) {
  .kanban-view { --board-inset: var(--space-4); padding: 0 0 var(--space-4); }
  .group-btn { flex: 1 1 0; padding: 0 var(--space-2); }
  .kanban-filters { column-gap: var(--space-4); row-gap: var(--space-5); }
  .board-search { flex: 1 1 140px; min-width: 0; width: auto; }
  .kanban-horizontal-scrollbar { left: var(--space-4); right: var(--space-4); }
  .kanban-board-scroll { gap: var(--space-4); }
  .kanban-board-scroll.is-status { flex-direction: column; overflow: visible; }
  .kanban-board-scroll.is-status .kanban-column { flex: 1 1 auto; width: auto; max-width: none; }
  .kanban-board-scroll.is-module { flex-direction: row; }
  .kanban-board-scroll.is-module .kanban-column { flex-basis: calc(60% + 12px); width: calc(60% + 12px); }
}
</style>
