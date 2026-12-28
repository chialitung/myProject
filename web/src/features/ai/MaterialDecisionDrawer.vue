<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import MaterialOriginal from './MaterialOriginal.vue';
import { apiClient } from '../../api/client';
import type { SearchResponseData } from '../../components/layout/commandPaletteLogic';
import type {
  MaterialCandidate,
  MaterialEvidence,
  MaterialReviewItem,
  MaterialReviewRelation,
} from '../../api/ai';
import { UiBadge, UiButton, UiTag } from '../../components/ui';
import { UiDrawer, UiPopover } from '../../components/ui';
import {
  aiAdviceBadge,
  reviewType,
  candidateDecisionBadges,
  isProgressClue,
  duplicateSummary,
  formatFullReviewValue,
  issueSeverityLabel,
  OPERATION_LABELS,
  operationGroupKey,
  previewRelationsForCandidate,
  REVIEW_DECISION_LABELS,
} from './materialDecision';
import type { ReviewDecision } from './materialDecision';
import { createMaterialDraft, kindLabel, mergeFieldLabel, relationTypeLabel } from './materialLogic';
import type { MaterialDraft, MergeConflictField } from './materialLogic';
import RequirementPicker from './RequirementPicker.vue';

const props = defineProps<{
  open: boolean;
  sourceText: string;
  candidate: MaterialCandidate | null;
  draft: MaterialDraft | null;
  preview: MaterialReviewItem | null;
  decision: ReviewDecision;
  applied?: boolean;
  relations: MaterialReviewRelation[];
  evidences: MaterialEvidence[];
  reasons: string[];
  modules: Array<{ id: number | string; name: string }>;
  clusterCount?: number;
  mergedLabel?: string;
  mergeConflicts?: MergeConflictField[];
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  'patch-draft': [patch: Partial<MaterialDraft>];
  decision: [value: ReviewDecision];
  merge: [];
  'conflict-pick': [field: string, value: string];
}>();

const opKey = computed(() => (props.candidate ? operationGroupKey(props.candidate, props.preview) : 'create'));
const editingExisting = computed(() => Boolean(props.candidate?.layer && opKey.value === 'update'));
const advice = computed(() => (props.candidate ? aiAdviceBadge(props.candidate, props.preview) : { label: '需复核', variant: 'warn' as const }));
const drawerTitle = computed(() => (props.draft?.title || props.candidate?.title || '候选详情'));
const currentRelations = computed(() =>
  props.candidate ? previewRelationsForCandidate(props.candidate.candidate_id, props.relations) : []);
const existingRelations = computed(() => props.preview?.existing_relations ?? []);
const diffRows = computed(() => props.preview?.diff ?? []);
const afterFallback = computed(() => {
  if (diffRows.value.length || !props.preview) return [];
  return Object.entries(props.preview.after ?? {})
    .filter(([, v]) => v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length))
    .slice(0, 12)
    .map(([field, after]) => ({ field, label: field, before: undefined, after }));
});

let bannerObserver: ResizeObserver | undefined;
const vScopeDrawerPanel = {
  mounted(el: HTMLElement) {
    const scopeAttr = Array.from(el.attributes).map((a) => a.name).find((n) => n.startsWith('data-v-'));
    const panel = el.closest<HTMLElement>('.ui-drawer-panel');
    if (scopeAttr && panel) {
      panel.classList.add('mdr-scoped-panel');
      panel.setAttribute(scopeAttr, '');
      const banner = document.querySelector('.global-test-banner');
      if (banner) {
        const fit = () => panel.style.setProperty('--material-banner-height', `${banner.getBoundingClientRect().height}px`);
        fit();
        if (typeof ResizeObserver !== 'undefined') {
          bannerObserver = new ResizeObserver(fit);
          bannerObserver.observe(banner);
        }
      }
    }
  },
  beforeUnmount() {
    bannerObserver?.disconnect();
    bannerObserver = undefined;
  },
};

function patch(field: keyof MaterialDraft, value: string) {
  emit('patch-draft', { [field]: value });
}

const selectedFields = computed<string[]>(() => {
  const fields = props.draft?.extra.selected_fields;
  return Array.isArray(fields) ? fields.filter((key): key is string => typeof key === 'string') : [];
});
const targetQuery = ref('');
const targets = ref<SearchResponseData['records']>([]);
const targetMessage = ref('');
const sourceIndex = ref<number | null>(null);
const editing = ref(false);
const editor = ref<HTMLFieldSetElement>();
const evidenceOpen = ref(false);
const evidenceButton = ref<HTMLButtonElement>();
const editButton = ref<HTMLButtonElement>();
const typeLabel = computed(() => props.candidate ? reviewType(props.candidate, props.draft) : '');
watch([() => props.open, () => props.candidate?.candidate_id], () => {
  sourceIndex.value = null;
  evidenceOpen.value = false;
  editing.value = false;
});

async function enterEdit(field?: string) {
  if (props.applied) return;
  editing.value = true;
  await nextTick();
  const selector = field === 'target_requirement_id' ? '.req-picker button' : `[data-field="${field}"]`;
  const control = (field && editor.value?.querySelector<HTMLElement>(selector))
    || editor.value?.querySelector<HTMLElement>('input,select,textarea,button');
  control?.focus();
}

async function finishEdit() {
  editing.value = false;
  await nextTick();
  editButton.value?.focus();
}

function locateSource(index: number) {
  evidenceOpen.value = false;
  sourceIndex.value = index;
  evidenceButton.value?.focus();
}

type ReviewField = { key: string; label: string; value: string; wide: boolean; change: string };
const readFields = computed(() => {
  const { candidate: c, draft: d, preview } = props;
  const fields: ReviewField[] = [];
  if (!c || !d) return fields;
  const base = createMaterialDraft(c);
  const progress = d.extra.progress_note != null;
  const updating = editingExisting.value;
  const creating = opKey.value === 'create';
  const add = (name: Exclude<keyof MaterialDraft, 'extra'>, label: string, wide = false, key: string = name, value = d[name]) => {
    const diff = diffRows.value.find(row => row.field === key || row.field === name);
    const edited = d[name] !== base[name];
    const changed = edited || (diff && diff.before !== diff.after);
    // Prefer the proposed value while preserving unsaved input during a preview refresh.
    if (!edited && diff && !['module_id', 'stage_id', 'status', 'agenda_type'].includes(name)) {
      value = diff.after == null ? '' : formatFullReviewValue(diff.after);
    }
    if (!value && !changed && !['title', 'description', 'owner', 'target_requirement_id'].includes(name)) return;
    const change = creating && value ? '新增' : changed ? '修改' : '';
    fields.push({ key, label, value, wide, change });
  };
  if (progress) {
    fields.push({ key: 'progress_note', label: '进展正文', value: String(d.extra.progress_note), wide: true, change: '新增' },
      { key: 'progress_date', label: '进展日期', value: String(d.extra.progress_date || '默认业务日'), wide: false, change: '' });
  } else if (!c.layer || !['link', 'duplicate'].includes(preview?.operation ?? '')) {
    const req = c.kind === 'requirement';
    const risk = c.kind === 'risk';
    add('title', '标题', true);
    add('description', descriptionLabel(c.kind), true, req ? 'statement' : risk ? 'desc' : 'detail');
    if (!updating) add('status', '状态', false, 'status', statusOptions(c.kind).find(opt => opt.value === d.status)?.label || d.status);
    if (req) {
      add('requester', '提出人');
      add('proposed_at', '提出日期');
      if (!c.layer) add('target_requirement_id', '目标需求');
      if (!updating) {
        add('user_story', '用户故事', true);
        add('acceptance_criteria', '验收标准', true);
        add('open_questions', '待核查问题', true);
      }
    } else if (c.kind === 'agenda') {
      add('agenda_type', '事项类型', false, 'agenda_type', typeLabel.value);
    } else {
      add('owner', '负责人');
      add('due_date', '截止日期', false, risk ? 'due' : 'due_date');
      if (risk) {
        if (!updating) add('review_date', '复核日期');
        add('event', '风险事件', true);
        if (!updating) {
          add('cause', '原因');
          add('impact', '影响');
          add('trigger', '触发条件', true);
        }
        add('mitigation', '应对措施', true);
      }
    }
  }
  if ((c.layer && (c.layer !== 'isolated' || d.extra.corrected) && preview?.match?.operation !== 'duplicate') || (!c.layer && c.kind !== 'requirement')) {
    fields.push({ key: 'operation', label: '写入方式', value: progress ? '追加进展' : OPERATION_LABELS[opKey.value], wide: false, change: '' });
    if (!creating || progress) fields.push({ key: 'target_id', label: '目标记录', value: String(d.extra.target_id || preview?.target?.title || preview?.match?.target_id || c.data?.target_id || ''), wide: false, change: '' });
  }
  return fields;
});
watch(() => props.candidate?.candidate_id, () => { targetQuery.value = ''; });
watch(targetQuery, (q, _, cleanup) => {
  targets.value = [];
  targetMessage.value = '';
  if (!q.trim()) return;
  const controller = new AbortController();
  const timer = setTimeout(async () => {
    try {
      const { data } = await apiClient.get<SearchResponseData>('/search', {
        params: { q: q.trim(), limit: 50 }, signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      targets.value = data.records?.filter(row => row.kind === props.candidate?.kind) ?? [];
      if (!targets.value.length) targetMessage.value = '未找到同类记录，可直接输入编号';
    } catch { if (!controller.signal.aborted) targetMessage.value = '搜索失败，可直接输入编号'; }
  }, 250);
  cleanup(() => { clearTimeout(timer); controller.abort(); });
});
function changeOperation(value: string) {
  changeExtra(value === 'progress'
    ? { operation: 'update', progress_note: props.candidate?.data?.progress_note || props.candidate?.evidence_quote || props.draft?.description || '',
        progress_date: props.candidate?.data?.progress_date || '' }
    : { operation: value, progress_note: null, progress_date: null });
}
function changeExtra(extra: Record<string, unknown>) {
  emit('patch-draft', { extra: { ...props.draft?.extra, ...extra } });
}
function toggleField(key: string, enabled: boolean) {
  const fields = new Set(selectedFields.value);
  if (enabled) fields.add(key);
  else fields.delete(key);
  changeExtra({ selected_fields: Array.from(fields) });
}

function statusOptions(kind: string | null | undefined) {
  if (kind === 'requirement') {
    return [
      { value: 'review', label: '待评估' },
      { value: 'scheduled', label: '已进版' },
      { value: 'deferred', label: '暂缓' },
      { value: 'discarded', label: '已废弃' },
    ];
  }
  if (kind === 'task') return [{ value: 'todo', label: '待办' }, { value: 'doing', label: '进行中' }, { value: 'done', label: '已完成' }];
  if (kind === 'risk') return [{ value: 'open', label: '未关闭' }, { value: 'resolved', label: '已解决' }, { value: 'ignored', label: '已忽略' }];
  return [{ value: 'open', label: '待办' }, { value: 'done', label: '已完成' }];
}

function descriptionLabel(kind: string | null | undefined): string {
  if (kind === 'requirement') return '需求陈述';
  if (kind === 'risk') return '风险描述';
  return '描述';
}

function endpointText(rel: MaterialReviewRelation, side: 'src' | 'dst'): string {
  const label = side === 'src' ? rel.src_label : rel.dst_label;
  return label || String(side === 'src' ? rel.src ?? '' : rel.dst ?? '');
}

function decide(value: ReviewDecision) {
  emit('decision', value);
  emit('update:open', false);
}

function relationCountText(rel: MaterialReviewRelation): string {
  return rel.exists === true ? '已存在' : rel.exists === false ? '本次新增' : '关系';
}

</script>

<template>
  <UiDrawer
    :open="open"
    :title="`${typeLabel} · ${drawerTitle}`"
    size="lg"
    @update:open="emit('update:open', $event)"
  >
    <div v-if="candidate && draft" v-scope-drawer-panel class="mdr-body" data-testid="material-decision-drawer-body">
      <div class="mdr-badges">
        <UiBadge variant="neutral">{{ draft.extra.progress_note != null ? '追加进展' : OPERATION_LABELS[opKey] }}</UiBadge>
        <UiBadge :variant="advice.variant" data-testid="drawer-ai-advice">{{ advice.label }}</UiBadge>
        <UiBadge :variant="decision === 'accepted' ? 'ok' : decision === 'rejected' ? 'danger' : 'neutral'" data-testid="drawer-decision-badge">
          {{ REVIEW_DECISION_LABELS[decision] }}
        </UiBadge>
        <UiTag v-for="tag in candidateDecisionBadges(candidate)" :key="tag">{{ tag }}</UiTag>
        <UiTag v-if="isProgressClue(candidate) && draft.extra.progress_note == null">进展线索</UiTag>
        <UiTag v-if="applied" data-testid="drawer-applied-tag">已写入</UiTag>
        <span v-if="mergedLabel" class="mdr-merged">{{ mergedLabel }}</span>
        <div class="mdr-tools">
          <UiPopover v-model:open="evidenceOpen" title="原文证据与 AI 原因" placement="bottom-end">
            <template #reference>
              <button ref="evidenceButton" class="mdr-tool" type="button" aria-label="查看证据" data-testid="drawer-evidence-button">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M14 3H5a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h7M14 3l5 5v3m-5-8v5h5M8 9h2m-2 4h2"/>
                  <circle cx="16" cy="16" r="4"/><path d="m19 19 3 3"/>
                </svg>
                证据
              </button>
            </template>
            <div class="mdr-evidence-popover">
              <ul v-if="evidences.length" class="mdr-plain-list" data-testid="drawer-evidences">
                <li v-for="(ev, idx) in evidences" :key="`${ev.evidence_id ?? idx}-${idx}`" class="mdr-evidence-row" data-testid="drawer-evidence">
                  <div class="mdr-evidence-head">
                    <UiTag>出处 {{ idx + 1 }}</UiTag>
                    <UiTag v-if="ev.status">{{ ev.status }}</UiTag>
                    <UiButton size="sm" variant="ghost" data-testid="drawer-evidence-locate" @click="locateSource(idx)">原文定位</UiButton>
                  </div>
                  <blockquote class="mdr-quote">{{ ev.quote }}</blockquote>
                </li>
              </ul>
              <p v-else class="mdr-muted">未提取到引用原文</p>
              <ul v-if="reasons.length" class="mdr-reasons" aria-label="AI 原因码" data-testid="drawer-reasons">
                <li v-for="(r, idx) in reasons" :key="idx" class="mdr-reason-item">{{ r }}</li>
              </ul>
            </div>
          </UiPopover>
          <button v-if="!applied" ref="editButton" type="button" class="mdr-tool" data-testid="drawer-edit"
            @click="editing ? finishEdit() : enterEdit()">{{ editing ? '完成编辑' : '编辑' }}</button>
        </div>
      </div>
      <section v-if="sourceIndex !== null" class="mdr-section">
        <UiButton size="sm" variant="ghost" @click="sourceIndex = null; evidenceButton?.focus()">收起原文</UiButton>
        <MaterialOriginal :source-text="sourceText" :active-evidences="evidences" :index="sourceIndex" />
      </section>

      <section class="mdr-section" :aria-label="typeLabel + '详情'">
        <div v-if="!editing" class="mdr-edit-grid" data-testid="drawer-read">
          <p v-if="candidate.layer_reason" class="mdr-wide">{{ candidate.layer_reason }}</p>
          <p v-if="preview?.match?.reason" class="mdr-wide">{{ preview.match.reason }}</p>
          <button v-for="field in readFields" :key="field.key" type="button" :disabled="applied"
            class="mdr-read" :class="{ 'mdr-wide': field.wide }" :data-read-field="field.key"
            :data-change="field.change || undefined" @click="enterEdit(field.key)">
            <span class="mdr-read-label">{{ field.label }}<span v-if="field.change === '修改'"> · 已修改</span></span>
            <span class="mdr-read-value">{{ field.value || (field.change === '修改' ? '已清空' : '未填写') }}</span>
          </button>
        </div>
        <fieldset v-show="editing" ref="editor" class="mdr-form-fieldset" :disabled="applied" data-testid="drawer-target-fieldset">
        <div v-if="candidate.layer" class="mdr-edit-grid" data-testid="local-match">
          <div class="mdr-field mdr-wide">
            <p>{{ candidate.layer_reason }}</p>
            <label v-if="candidate.layer === 'isolated'">
              <input type="checkbox" :checked="draft.extra.corrected === true"
                @change="changeExtra({ corrected: ($event.target as HTMLInputElement).checked, operation: 'create' })" />
              已核对原文并人工改正标题，移入主清单复核
            </label>
            <p v-if="preview?.match">{{ preview.match.reason }}</p>
            <UiButton v-if="candidate.layer === 'reference' && candidate.review !== 'conflict' && preview?.match?.operation !== 'duplicate'"
              size="sm" variant="secondary" data-testid="toggle-promote"
              @click="changeExtra({ promoted: !draft.extra.promoted })">
              {{ draft.extra.promoted ? '移回备查' : '移入主清单' }}
            </UiButton>
          </div>
          <template v-if="(candidate.layer !== 'isolated' || draft.extra.corrected) && preview?.match?.operation !== 'duplicate'">
            <label class="mdr-field">写入操作
              <select class="form-select" data-field="operation" data-testid="layered-operation" :value="draft.extra.operation ?? preview?.operation"
                @change="changeExtra({ operation: ($event.target as HTMLSelectElement).value, selected_fields: [] })">
                <option disabled value="choose">请选择操作</option>
                <option v-if="!candidate.progress_only" value="create">新建</option>
                <option value="update">更新选中字段</option>
                <option value="link">仅关联原文</option>
              </select>
            </label>
            <label v-if="(draft.extra.operation ?? preview?.operation) !== 'create'" class="mdr-field">目标编号
              <input class="form-input" list="material-local-targets" data-field="target_id" data-testid="layered-target"
                :value="draft.extra.target_id ?? preview?.match?.target_id ?? ''" placeholder="输入编号或选择相近记录"
                @input="changeExtra({ target_id: ($event.target as HTMLInputElement).value, selected_fields: [] })" />
              <datalist id="material-local-targets">
                <option v-for="target in preview?.match?.options" :key="target.id" :value="target.id">
                  {{ target.title }} · {{ modules.find(m => m.id === target.module_id)?.name || '待归类' }}
                </option>
              </datalist>
              <span v-if="preview?.match?.truncated">仅列出前 16 项，可直接输入目标编号</span>
            </label>
            <div v-if="preview?.operation === 'update'" class="mdr-field mdr-wide">
              <span>仅更新勾选字段。需求正文将追加到原描述。</span>
              <label v-for="key in preview.available_fields" :key="key">
                <input type="checkbox" :checked="selectedFields.includes(key)" :data-confirm-field="key"
                  @change="toggleField(key, ($event.target as HTMLInputElement).checked)" />
                {{ mergeFieldLabel(key) }} {{ preview.match?.suggested_fields.includes(key) ? '（建议）' : '' }}
                <span v-if="preview.field_options?.[key]" class="mdr-confirm-field">
                  {{ preview.field_options[key].before || '空' }} → {{ preview.field_options[key].value }}
                </span>
              </label>
            </div>
          </template>
        </div>
        <div v-if="!candidate.layer && candidate.kind !== 'requirement'" class="mdr-edit-grid">
          <label class="mdr-field">写入方式
            <select data-field="operation" class="form-select" :value="draft.extra.progress_note != null ? 'progress' : draft.extra.operation || candidate.operation || candidate.data?.operation || 'create'"
              @change="changeOperation(($event.target as HTMLSelectElement).value)">
              <option value="create">新增</option><option value="update">完善已有记录</option>
              <option value="link">仅关联</option><option value="progress">追加进展</option>
            </select>
          </label>
          <label v-if="(draft.extra.operation || candidate.operation || candidate.data?.operation || 'create') !== 'create'" class="mdr-field">
            目标编号
            <input data-field="target_id" class="form-input" :value="draft.extra.target_id ?? candidate.data?.target_id" @input="changeExtra({ target_id: ($event.target as HTMLInputElement).value })" />
          </label>
          <div v-if="(draft.extra.operation || candidate.operation || candidate.data?.operation || 'create') !== 'create'" class="mdr-field mdr-wide">
            <input class="form-input" type="search" v-model="targetQuery" placeholder="搜索已有记录" aria-label="搜索已有记录" />
            <span role="status">{{ targetMessage }}</span>
            <UiButton v-for="row in targets" :key="String(row.id)" size="sm" variant="ghost"
              @click="changeExtra({ target_id: row.id }); targetQuery = ''">{{ row.title }} · {{ row.id }}</UiButton>
          </div>
          <label v-if="draft.extra.progress_note != null" class="mdr-field">进展日期（默认业务日）
            <input data-field="progress_date" class="form-input" type="date" :value="String(draft.extra.progress_date || '')"
              @input="changeExtra({ progress_date: ($event.target as HTMLInputElement).value })" />
          </label>
          <label v-if="draft.extra.progress_note != null" class="mdr-field mdr-wide">进展正文
            <textarea data-field="progress_note" rows="4" class="form-textarea" :value="String(draft.extra.progress_note)" @input="changeExtra({ progress_note: ($event.target as HTMLTextAreaElement).value })" />
          </label>
        </div>
        <div v-if="draft.extra.progress_note == null && (!candidate.layer || !['link', 'duplicate'].includes(preview?.operation ?? ''))" class="mdr-edit-grid">
          <label class="mdr-field mdr-wide">标题
            <input :value="draft.title" type="text" class="form-input" data-field="title" aria-label="候选标题" @input="patch('title', ($event.target as HTMLInputElement).value)" />
          </label>
          <label class="mdr-field mdr-wide">{{ descriptionLabel(candidate.kind) }}
            <textarea :value="draft.description" class="form-textarea" rows="3" :data-field="candidate.kind === 'requirement' ? 'statement' : candidate.kind === 'risk' ? 'desc' : 'detail'" @input="patch('description', ($event.target as HTMLTextAreaElement).value)" />
          </label>

          <template v-if="candidate.kind === 'requirement'">
            <label v-if="!editingExisting" class="mdr-field">状态
              <select :value="draft.status" class="form-select" data-field="status" aria-label="需求状态" @change="patch('status', ($event.target as HTMLSelectElement).value)">
                <option value="">未指定</option>
                <option v-for="opt in statusOptions(candidate.kind)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </label>
            <label class="mdr-field">提出人
              <input :value="draft.requester" type="text" class="form-input" list="material-requester-options" data-field="requester" @input="patch('requester', ($event.target as HTMLInputElement).value)" />
            </label>
            <label class="mdr-field">提出日期
              <input :value="draft.proposed_at" type="date" class="form-input" data-field="proposed_at" @input="patch('proposed_at', ($event.target as HTMLInputElement).value)" />
            </label>
            <div v-if="!candidate.layer" class="mdr-field mdr-wide">
              <span class="mdr-label">{{ opKey === 'update' ? '更新目标需求' : '目标需求' }}</span>
              <RequirementPicker
                :model-value="draft.target_requirement_id"
                :modules="modules"
                data-testid="candidate-req-picker"
                @update:model-value="patch('target_requirement_id', $event)"
              />
              <UiBadge v-if="opKey === 'update' && !draft.target_requirement_id" variant="warn">待选择目标需求</UiBadge>
            </div>
            <label v-if="!editingExisting" class="mdr-field mdr-wide">用户故事
              <textarea :value="draft.user_story" class="form-textarea" rows="2" data-field="user_story" @input="patch('user_story', ($event.target as HTMLTextAreaElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">验收标准
              <textarea :value="draft.acceptance_criteria" class="form-textarea" rows="3" placeholder="每行一条" data-field="acceptance_criteria" @input="patch('acceptance_criteria', ($event.target as HTMLTextAreaElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">待核查问题
              <textarea :value="draft.open_questions" class="form-textarea" rows="3" placeholder="每行一条" data-field="open_questions" @input="patch('open_questions', ($event.target as HTMLTextAreaElement).value)" />
            </label>
          </template>

          <template v-else-if="candidate.kind === 'risk'">
            <label class="mdr-field">负责人
              <input :value="draft.owner" type="text" class="form-input" data-field="owner" @input="patch('owner', ($event.target as HTMLInputElement).value)" />
            </label>
            <label class="mdr-field">截止日期
              <input :value="draft.due_date" type="date" class="form-input" data-field="due" @input="patch('due_date', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">状态
              <select :value="draft.status" class="form-select" data-field="status" @change="patch('status', ($event.target as HTMLSelectElement).value)">
                <option v-for="opt in statusOptions(candidate.kind)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </label>
            <label v-if="!editingExisting" class="mdr-field">复核日期
              <input :value="draft.review_date" type="date" class="form-input" data-field="review_date" @input="patch('review_date', ($event.target as HTMLInputElement).value)" />
            </label>
            <label class="mdr-field">风险事件
              <input :value="draft.event" type="text" class="form-input" data-field="event" @input="patch('event', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">原因
              <input :value="draft.cause" type="text" class="form-input" data-field="cause" @input="patch('cause', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">影响
              <input :value="draft.impact" type="text" class="form-input" data-field="impact" @input="patch('impact', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">触发条件
              <input :value="draft.trigger" type="text" class="form-input" data-field="trigger" @input="patch('trigger', ($event.target as HTMLInputElement).value)" />
            </label>
            <label class="mdr-field mdr-wide">应对措施
              <input :value="draft.mitigation" type="text" class="form-input" data-field="mitigation" @input="patch('mitigation', ($event.target as HTMLInputElement).value)" />
            </label>
          </template>

          <template v-else>
            <label v-if="!candidate.layer || candidate.kind === 'task'" class="mdr-field">负责人
              <input :value="draft.owner" type="text" class="form-input" data-field="owner" @input="patch('owner', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!candidate.layer || candidate.kind === 'task'" class="mdr-field">截止日期
              <input :value="draft.due_date" type="date" class="form-input" data-field="due_date" @input="patch('due_date', ($event.target as HTMLInputElement).value)" />
            </label>
            <label v-if="!editingExisting" class="mdr-field">状态
              <select :value="draft.status" class="form-select" data-field="status" @change="patch('status', ($event.target as HTMLSelectElement).value)">
                <option v-for="opt in statusOptions(candidate.kind)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
            </label>
            <label v-if="candidate.kind === 'agenda'" class="mdr-field">事项类型
              <select :value="draft.agenda_type" class="form-select" data-field="agenda_type" @change="patch('agenda_type', ($event.target as HTMLSelectElement).value)">
                <option value="report">汇报</option>
                <option value="communicate">沟通</option>
                <option value="decide">决策</option>
              </select>
            </label>
          </template>
        </div>
        </fieldset>
      </section>

      <section class="mdr-section" aria-labelledby="mdr-diff-heading">
        <h3 id="mdr-diff-heading" class="mdr-heading">写入预览</h3>
        <p v-if="preview?.target" class="mdr-target" data-testid="drawer-target">
          目标：{{ kindLabel(preview.target.kind) }} {{ preview.target.title }}（{{ preview.target.id }}）
        </p>
        <ul v-if="diffRows.length" class="mdr-diff-list" data-testid="drawer-diff">
          <li v-for="(row, idx) in diffRows" :key="`${row.field}-${idx}`" class="mdr-diff-row" data-testid="drawer-diff-row" :data-field="row.field">
            <span class="mdr-diff-label">{{ row.label || row.field }}</span>
            <div class="mdr-diff-values">
              <span class="mdr-diff-before"><span class="sr-only">修改前：</span>{{ formatFullReviewValue(row.before) }}</span>
              <span class="mdr-diff-arrow" aria-hidden="true">→</span>
              <span class="mdr-diff-after"><span class="sr-only">修改后：</span>{{ formatFullReviewValue(row.after) }}</span>
            </div>
          </li>
        </ul>
        <ul v-else-if="afterFallback.length" class="mdr-diff-list" data-testid="drawer-create-fields">
          <li v-for="row in afterFallback" :key="row.field" class="mdr-diff-row">
            <span class="mdr-diff-label">{{ row.label }}</span>
            <div class="mdr-diff-values"><span class="mdr-diff-after">{{ formatFullReviewValue(row.after) }}</span></div>
          </li>
        </ul>
        <p v-else class="mdr-muted">暂无字段差异预览</p>
      </section>

      <section v-if="preview?.issues?.length || preview?.duplicates?.length" class="mdr-section" aria-labelledby="mdr-issues-heading">
        <h3 id="mdr-issues-heading" class="mdr-heading">校验问题与重复提示</h3>
        <ul v-if="preview?.issues?.length" class="mdr-plain-list" data-testid="drawer-issues">
          <li v-for="(issue, idx) in preview.issues" :key="`${issue.code}-${idx}`" class="mdr-issue-row">
            <UiBadge :variant="issue.severity === 'error' ? 'danger' : 'warn'">{{ issueSeverityLabel(issue.severity) }}</UiBadge>
            <span class="mdr-issue-field">{{ issue.field }}</span>
            <span>{{ issue.message }}</span>
          </li>
        </ul>
        <ul v-if="preview?.duplicates?.length" class="mdr-plain-list" data-testid="drawer-duplicates">
          <li v-for="(dup, idx) in preview.duplicates" :key="idx" class="mdr-plain-row">相似记录：{{ duplicateSummary(dup) }}</li>
        </ul>
      </section>

      <section class="mdr-section" aria-labelledby="mdr-rel-heading">
        <h3 id="mdr-rel-heading" class="mdr-heading">本次关系</h3>
        <ul v-if="currentRelations.length" class="mdr-plain-list" data-testid="drawer-current-relations">
          <li v-for="(rel, idx) in currentRelations" :key="`${rel.src}-${rel.dst}-${rel.type}-${idx}`" class="mdr-rel-row" data-testid="drawer-relation">
            <UiTag>{{ relationTypeLabel(rel.type) }}</UiTag>
            <span class="mdr-rel-ends">{{ endpointText(rel, 'src') }} → {{ endpointText(rel, 'dst') }}</span>
            <UiBadge :variant="rel.exists ? 'neutral' : 'info'">{{ relationCountText(rel) }}</UiBadge>
          </li>
        </ul>
        <p v-else class="mdr-muted">本次没有关联该候选的关系</p>

        <template v-if="existingRelations.length">
          <h4 class="mdr-subheading">当前已有关系</h4>
          <ul class="mdr-plain-list" data-testid="drawer-existing-relations">
            <li v-for="(rel, idx) in existingRelations" :key="`${rel.src}-${rel.dst}-${rel.type}-${idx}`" class="mdr-rel-row" data-testid="drawer-existing-relation">
              <UiTag>{{ relationTypeLabel(rel.type) }}</UiTag>
              <span class="mdr-rel-ends">{{ rel.src_label }} → {{ rel.dst_label }}</span>
              <UiTag>已存在</UiTag>
            </li>
          </ul>
        </template>
      </section>

      <section v-if="clusterCount && clusterCount > 1 || mergeConflicts?.length || mergedLabel" class="mdr-section" aria-labelledby="mdr-merge-heading">
        <h3 id="mdr-merge-heading" class="mdr-heading">相似候选合并</h3>
        <UiButton v-if="clusterCount && clusterCount > 1" size="sm" variant="secondary" data-testid="merge-cluster" @click="emit('merge')">
          合并相似项（{{ clusterCount }}）
        </UiButton>
        <ul v-if="mergeConflicts?.length" class="mdr-plain-list mdr-conflict-list" aria-label="合并冲突字段" data-testid="merge-conflicts">
          <li v-for="conflict in mergeConflicts" :key="conflict.field" class="mdr-conflict-row">
            <span class="mdr-conflict-name">冲突：{{ mergeFieldLabel(conflict.field) }}</span>
            <select
              class="form-select mdr-conflict-select"
              aria-label="选择冲突字段保留值"
              data-testid="merge-conflict-select"
              value=""
              @change="emit('conflict-pick', conflict.field, ($event.target as HTMLSelectElement).value)"
            >
              <option value="">暂不覆盖</option>
              <option v-for="val in conflict.values" :key="val" :value="val">{{ val }}</option>
            </select>
          </li>
        </ul>
      </section>

    </div>

    <template #footer>
      <div class="mdr-footer">
        <UiButton variant="secondary" :disabled="applied || decision === 'rejected'" data-testid="drawer-reject" @click="decide('rejected')">不采纳</UiButton>
        <UiButton variant="primary" :disabled="applied || decision === 'accepted' || (draft?.extra.progress_note != null && !preview?.can_apply) || (!!candidate?.layer && !preview?.preview_token)" data-testid="drawer-accept" @click="decide('accepted')">
          {{ decision === 'rejected' ? '重新采纳' : '采纳' }}
        </UiButton>
      </div>
    </template>
  </UiDrawer>
</template>

<style scoped>
.mdr-body { display: flex; flex-direction: column; gap: var(--space-5); font-size: var(--fs-md); color: var(--text); min-width: 0; }
.mdr-badges { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.mdr-tools { display: flex; align-items: center; margin-left: auto; gap: var(--space-2); }
.mdr-tool, .mdr-read { padding: var(--space-3); background: transparent; font: inherit; color: var(--text); border: 0; border-radius: var(--radius-sm); text-align: left; }
.mdr-tool { display: inline-flex; gap: var(--space-2); align-items: center; color: var(--primary); }
.mdr-tool:hover, .mdr-tool[aria-expanded=true], .mdr-read:enabled:hover { background: var(--accent-soft); cursor: pointer; }
.mdr-tool:focus-visible, .mdr-read:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.mdr-evidence-popover { width: min(320px, calc(100vw - 64px)); max-height: 46dvh; overflow: auto; overflow-wrap: anywhere; }
.mdr-read { display: flex; flex-direction: column; gap: var(--space-2); line-height: 1.55; overflow-wrap: anywhere; min-width: 0; }
.mdr-read-label { font-size: var(--fs-sm); color: var(--secondary); }
.mdr-read-value { white-space: pre-wrap; }
.mdr-read[data-change] .mdr-read-value { color: var(--danger); font-weight: 500; }
.mdr-form-fieldset .mdr-edit-grid + .mdr-edit-grid { margin-top: var(--space-4); }
.mdr-merged { font-size: var(--fs-xs); color: var(--primary); font-weight: 600; }
.mdr-section { display: flex; flex-direction: column; gap: var(--space-3); padding: var(--space-4); border: 1px solid var(--line); border-radius: var(--radius-card); background: var(--surface); min-width: 0; }
.mdr-heading { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.mdr-subheading { margin: var(--space-2) 0 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.mdr-edit-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3); }
.mdr-field { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); min-width: 0; }
.mdr-wide { grid-column: 1 / -1; }
.mdr-form-fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
.mdr-form-fieldset:disabled { opacity: 0.78; }
.mdr-label { font-size: var(--fs-xs); }
.form-input, .form-select, .form-textarea { width: 100%; box-sizing: border-box; padding: var(--space-2) var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); font-size: var(--fs-md); font-family: inherit; }
.form-input, .form-select { min-height: 36px; }
.form-textarea { line-height: 1.5; resize: vertical; }
.form-input:focus-visible, .form-select:focus-visible, .form-textarea:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; border-color: var(--primary); }
.mdr-target { margin: 0; font-size: var(--fs-xs); color: var(--secondary); overflow-wrap: anywhere; }
.mdr-diff-list, .mdr-plain-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.mdr-diff-row { display: flex; flex-direction: column; gap: 4px; padding: var(--space-2) var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); }
.mdr-diff-label { font-size: var(--fs-xs); font-weight: 600; color: var(--secondary); }
.mdr-diff-values { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--space-2); overflow-wrap: anywhere; }
.mdr-diff-before { color: var(--secondary); text-decoration: line-through; text-decoration-color: var(--line-strong); white-space: pre-wrap; }
.mdr-diff-arrow { color: var(--secondary); }
.mdr-diff-after { color: var(--danger); font-weight: 500; white-space: pre-wrap; }
.mdr-issue-row, .mdr-rel-row { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-2) 0; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
.mdr-issue-field { color: var(--secondary); font-size: var(--fs-xs); }
.mdr-rel-ends { flex: 1; min-width: 160px; }
.mdr-plain-row { font-size: var(--fs-xs); color: var(--secondary); overflow-wrap: anywhere; }
.mdr-muted { margin: 0; font-size: var(--fs-xs); color: var(--secondary); }
.mdr-conflict-list { padding: var(--space-2); border: 1px solid var(--warn); border-radius: var(--radius-sm); background: var(--warn-soft); }
.mdr-conflict-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); }
.mdr-conflict-name { font-size: var(--fs-xs); color: var(--text); font-weight: 600; }
.mdr-conflict-select { max-width: 240px; min-height: 36px; padding: var(--space-1) var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); }
.mdr-evidence-row { display: flex; flex-direction: column; gap: var(--space-1); padding: var(--space-2) 0; border-bottom: 1px solid var(--line); }
.mdr-evidence-head { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.mdr-quote { margin: 0; padding: 0; border: 0; color: var(--text); line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.mdr-reasons { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: var(--space-2); }
.mdr-reason-item { font-size: var(--fs-xs); color: var(--text); background: var(--warn-soft); border-radius: var(--radius-xs); padding: 2px var(--space-2); }
.mdr-confirm-field { display: block; color: var(--secondary); white-space: pre-line; overflow-wrap: anywhere; padding-left: var(--space-4); }
.mdr-footer { display: flex; flex-wrap: nowrap; align-items: center; justify-content: flex-end; gap: var(--space-2); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
@media (max-width: 640px) {
  .mdr-body { gap: var(--space-3); }
  .mdr-section { padding: var(--space-3); }
  .mdr-edit-grid { grid-template-columns: minmax(0, 1fr); }
  .mdr-wide { grid-column: auto; }
  .mdr-rel-ends { min-width: 0; flex-basis: 100%; }
  .form-input, .form-select { min-height: 44px; }
  .mdr-body :deep(.ui-btn), .mdr-footer :deep(.ui-btn) { min-height: 44px; }
  .mdr-footer { width: 100%; justify-content: flex-end; flex-wrap: nowrap; }
}
</style>

<style scoped>
.mdr-scoped-panel { top: var(--material-banner-height, 0px); height: calc(100dvh - var(--material-banner-height, 0px)); }
.mdr-scoped-panel :deep(.ui-drawer-header .ui-drawer-title) { min-width: 0; flex: 1; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.mdr-scoped-panel :deep(.ui-drawer-header .ui-close-btn) { flex: none; }
</style>
