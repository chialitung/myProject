<script setup lang="ts">
import { computed } from 'vue';
import type { MaterialCandidate, MaterialReviewItem } from '../../api/ai';
import { UiButton } from '../../components/ui';
import {
  aiAdviceBadge,
  candidateDecisionBadges,
  compactSummaryLines,
  draftDiffersFromCandidate,
  operationGroupKey,
  OPERATION_LABELS,
  reviewType,
  REVIEW_DECISION_LABELS,
} from './materialDecision';
import type { ReviewDecision } from './materialDecision';
import type { MaterialDraft } from './materialLogic';

const props = defineProps<{
  candidate: MaterialCandidate;
  draft?: MaterialDraft | null;
  preview?: MaterialReviewItem | null;
  decision: ReviewDecision;
  checked: boolean;
  showType: boolean;
  applied?: boolean;
}>();

const emit = defineEmits<{
  check: [checked: boolean];
  decision: [value: ReviewDecision];
  detail: [];
}>();

const title = computed(() => props.draft?.title || props.candidate.title || '未命名候选');
const typeLabel = computed(() => reviewType(props.candidate, props.draft));
const opKey = computed(() => operationGroupKey(props.candidate, props.preview));
const advice = computed(() => aiAdviceBadge(props.candidate, props.preview));
const summaries = computed(() => compactSummaryLines(props.candidate, props.draft ?? undefined, props.preview));
const warning = computed(() => {
  const tags = candidateDecisionBadges(props.candidate);
  if (advice.value.key === 'quarantine') return advice.value.label;
  if (tags.includes('冲突')) return '冲突';
  if (props.preview && !props.preview.can_apply && !props.candidate.layer) return '预览校验未通过';
  return tags.find(tag => tag.includes('推断')) || (props.preview?.issues?.length || props.candidate.status === 'needs_review' ? '需复核' : '');
});
const edited = computed(() => draftDiffersFromCandidate(props.candidate, props.draft));
</script>

<template>
  <article
    class="candidate-card decision-card"
    :class="{ 'is-checked': checked, 'without-type': !showType }"
    :data-cid="candidate.candidate_id"
    :data-kind="candidate.kind ?? ''"
    :data-status="candidate.status"
    :data-decision="decision"
    :data-operation="opKey"
    data-testid="material-decision-card"
  >
      <span v-if="showType" class="dc-type" :data-kind-badge="candidate.kind ?? ''" :data-type="typeLabel">{{ typeLabel }}</span>
      <label class="cand-check-label" @click.stop>
        <input
          type="checkbox"
          class="cand-checkbox"
          :checked="checked"
          :aria-label="`批量选择 ${title}`"
          data-testid="candidate-batch-checkbox"
          @change="emit('check', ($event.target as HTMLInputElement).checked)"
        />
      </label>
      <div class="dc-content">
        <div class="dc-heading">
          <h3 class="dc-title">
            <button type="button" class="dc-open" data-testid="card-detail" aria-haspopup="dialog"
              :aria-label="`查看详情，${title}`" @click="emit('detail')">{{ title }}</button>
          </h3>
          <span v-if="opKey === 'update' && preview?.diff.some(d => d.field === 'status' && d.before !== d.after)">状态变化</span>
          <span v-else-if="opKey !== 'create' && draft?.extra.progress_note == null">{{ OPERATION_LABELS[opKey] }}</span>
          <span v-if="warning" class="dc-warning" data-testid="card-warning">{{ warning }}</span>
          <span v-if="decision !== 'pending'" data-testid="decision-badge">{{ REVIEW_DECISION_LABELS[decision] }}</span>
          <span v-if="applied" data-testid="applied-tag">已写入</span>
          <span v-else-if="edited" data-testid="draft-edited-tag">已修改</span>
        </div>
        <p v-if="draft?.extra.progress_note != null"><template v-if="preview?.target?.title">{{ preview.target.title }} ·</template> {{ draft.extra.progress_date || '' }} {{ draft.extra.progress_note }}</p>
        <ul v-else-if="summaries.length" class="dc-summaries" data-testid="card-summaries">
          <li v-for="line in summaries" :key="line.key" class="dc-summary-line" data-testid="card-summary-line">
            <template v-if="line.isDiff">
              <span class="dc-diff-label">{{ line.label }}：</span>
              <span class="dc-diff-before">{{ line.before }}</span>
              <span class="dc-arrow" aria-hidden="true"> → </span>
              <span class="sr-only">改为</span>
              <span class="dc-diff-after">{{ line.after }}</span>
            </template>
            <template v-else>{{ line.text }}</template>
          </li>
        </ul>
      </div>
      <div class="dc-decision-actions">
        <template v-if="applied">
          <UiButton size="sm" variant="secondary" data-testid="revise-review"
            @click="emit('decision', decision === 'rejected' ? 'accepted' : 'rejected')">
            {{ decision === 'rejected' ? '改为采纳' : '改为不采纳' }}
          </UiButton>
          <span>仅改结论，保留已写入记录</span>
        </template>
        <UiButton
          v-if="!applied && decision !== 'accepted'"
          size="sm"
          variant="primary"
          data-testid="decision-accept"
          @click="emit('decision', 'accepted')"
        >{{ candidate.layer && !preview?.preview_token ? '查看详情' : draft?.extra.progress_note != null && !preview?.can_apply ? '选择目标' : decision === 'rejected' ? '重新采纳' : '采纳' }}</UiButton>
        <UiButton
          v-if="!applied && decision !== 'rejected'"
          size="sm"
          variant="secondary"
          data-testid="decision-reject"
          @click="emit('decision', 'rejected')"
        >不采纳</UiButton>
      </div>
  </article>
</template>

<style scoped>
.decision-card {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  grid-template-rows: 1fr auto;
  min-height: 150px;
  box-sizing: border-box;
  align-items: start;
  gap: var(--space-3) var(--space-5);
  padding: var(--space-6);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  background: var(--surface);
  color: var(--text);
  font-size: var(--fs-md);
}
.decision-card:hover, .is-checked { border-color: var(--primary); }
.is-checked { background: var(--accent-soft); }
.dc-type {
  display: grid;
  place-items: center;
  width: 46px;
  aspect-ratio: 1;
  border-radius: var(--radius-sm);
  background: var(--accent-soft);
  color: var(--primary);
  font-weight: 600;
}
.dc-type[data-type="风险"] { color: var(--warn); background: var(--warn-soft); }
.dc-type[data-type="进展"] { color: var(--ok); background: var(--ok-soft); }
.dc-type:is([data-type="汇报"], [data-type="沟通"], [data-type="决策"]) { color: var(--ink); background: var(--bg); }
.dc-type[data-type="需求"] { color: var(--info); background: var(--info-soft); }
.cand-check-label, .dc-decision-actions { position: relative; z-index: 1; display: flex; align-items: center; justify-content: center; }
.cand-check-label { grid-area: 1 / 3; min-width: 28px; min-height: 32px; cursor: pointer; }
.cand-checkbox { width: 16px; height: 16px; margin: 0; accent-color: var(--primary); }
.cand-checkbox:focus-visible, .dc-open:focus-visible::after { outline: 2px solid var(--focus-ring); outline-offset: -2px; }
.without-type .dc-content { grid-column: 1 / 3; }
.without-type .dc-decision-actions { grid-column: 1 / -1; }
.dc-content { grid-area: 1 / 2; overflow-wrap: anywhere; }
.dc-heading, .dc-decision-actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2) var(--space-4); color: var(--secondary); font-size: var(--fs-sm); }
.dc-title { margin: 0; font-size: var(--fs-lg); font-weight: 600; line-height: 1.5; color: var(--ink); }
.dc-open { display: block; background: transparent; color: inherit; font: inherit; text-align: left; border: 0; padding: 0; cursor: pointer; overflow-wrap: anywhere; }
.dc-open::after { content: ''; position: absolute; inset: 0; border-radius: var(--radius-card); }
.dc-warning { color: var(--warn); }
.dc-summaries, .dc-content p { list-style: none; margin: var(--space-2) 0 0; padding: 0; line-height: 1.6; }
.dc-summary-line { max-width: 76em; }
.dc-summary-line + .dc-summary-line, .dc-diff-label, .dc-diff-before, .dc-arrow { color: var(--secondary); }
.dc-diff-before { text-decoration: line-through; }
.dc-decision-actions { grid-column: 2 / -1; justify-self: end; justify-content: flex-end; gap: var(--space-3); }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
@media (max-width: 640px) {
  .decision-card { padding: var(--space-4); gap: var(--space-3); }
  .dc-type { width: 40px; }
  .dc-decision-actions { grid-column: 1 / -1; }
  .decision-card :deep(.ui-btn), .cand-check-label, .dc-open { min-height: 44px; min-width: 44px; }
}
</style>
