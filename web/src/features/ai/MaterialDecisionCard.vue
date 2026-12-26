<script setup lang="ts">
import { computed } from 'vue';
import type { MaterialCandidate, MaterialReviewItem } from '../../api/ai';
import { UiBadge, UiButton, UiTag } from '../../components/ui';
import {
  aiAdviceBadge,
  candidateDecisionBadges,
  compactSummaryLines,
  draftDiffersFromCandidate,
  OPERATION_LABELS,
  operationGroupKey,
  REVIEW_DECISION_LABELS,
} from './materialDecision';
import type { ReviewDecision } from './materialDecision';
import { kindLabel } from './materialLogic';
import type { MaterialDraft } from './materialLogic';

const props = defineProps<{
  candidate: MaterialCandidate;
  draft?: MaterialDraft | null;
  preview?: MaterialReviewItem | null;
  decision: ReviewDecision;
  checked: boolean;
  applied?: boolean;
  active?: boolean;
  relationCount?: number;
  existingRelationCount?: number;
  evidenceQuote?: string;
  mergedLabel?: string;
}>();

const emit = defineEmits<{
  check: [checked: boolean];
  decision: [value: ReviewDecision];
  detail: [];
  locate: [];
}>();

const title = computed(() => props.draft?.title || props.candidate.title || '未命名候选');
const opKey = computed(() => operationGroupKey(props.candidate, props.preview));
const advice = computed(() => aiAdviceBadge(props.candidate, props.preview));
const summaries = computed(() => compactSummaryLines(props.candidate, props.draft ?? undefined, props.preview));
const extraTags = computed(() => candidateDecisionBadges(props.candidate));
const edited = computed(() => draftDiffersFromCandidate(props.candidate, props.draft));
const shortQuote = computed(() => {
  const q = (props.evidenceQuote || props.candidate.evidence_quote || '').replace(/\s+/g, ' ').trim();
  return q.length > 38 ? `${q.slice(0, 38)}…` : q;
});
const decisionVariant = computed(() => {
  if (props.decision === 'accepted') return 'ok';
  if (props.decision === 'rejected') return 'danger';
  return 'neutral';
});
</script>

<template>
  <article
    class="candidate-card decision-card"
    :class="{ 'is-active': active, [`is-${decision}`]: true, 'is-applied': applied }"
    :data-cid="candidate.candidate_id"
    :data-kind="candidate.kind ?? ''"
    :data-status="candidate.status"
    :data-decision="decision"
    :data-operation="opKey"
    data-testid="material-decision-card"
  >
    <div class="dc-head">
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
      <div class="dc-head-main">
        <div class="dc-badges">
          <UiBadge variant="info" :data-kind-badge="candidate.kind ?? ''">{{ kindLabel(candidate.kind) }}</UiBadge>
          <UiBadge v-if="opKey === 'update'" variant="warn" data-testid="badge-update">{{ OPERATION_LABELS[opKey] }}</UiBadge>
          <UiBadge v-else-if="opKey === 'link'" variant="primary">{{ OPERATION_LABELS[opKey] }}</UiBadge>
          <UiTag v-else data-testid="badge-create">{{ OPERATION_LABELS[opKey] }}</UiTag>
          <UiBadge :variant="advice.variant" :data-advice="advice.key" data-testid="ai-advice-badge">{{ advice.label }}</UiBadge>
          <UiBadge :variant="decisionVariant" data-testid="decision-badge">{{ REVIEW_DECISION_LABELS[decision] }}</UiBadge>
          <UiTag v-if="applied" data-testid="applied-tag">已写入</UiTag>
          <UiTag v-if="edited" data-testid="draft-edited-tag">已修改</UiTag>
        </div>
        <h3 class="dc-title" :title="title">{{ title }}</h3>
      </div>
    </div>

    <div class="dc-badges dc-subbadges">
      <UiTag v-for="tag in extraTags" :key="tag" :data-testid="tag === '冲突' ? 'badge-conflict' : tag.includes('推断') ? 'badge-inferred' : undefined">{{ tag }}</UiTag>
      <UiTag v-if="preview && !preview.can_apply && !candidate.layer" class="dc-cant-apply">预览校验未通过</UiTag>
      <UiTag v-if="preview?.issues?.length" class="dc-issue-count">{{ preview.issues.length }} 个问题</UiTag>
    </div>

    <ul class="dc-summaries" data-testid="card-summaries">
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

    <div v-if="candidate.layer" class="dc-meta">
      <span>{{ preview?.match?.reason || candidate.layer_reason }}</span>
    </div>
    <div class="dc-meta">
      <span class="tabular" data-testid="card-relation-count">关联 {{ relationCount ?? 0 }}</span>
      <span v-if="existingRelationCount" class="tabular">已有关系 {{ existingRelationCount }}</span>
      <span v-if="shortQuote" class="dc-evidence" :title="evidenceQuote || candidate.evidence_quote">证据：{{ shortQuote }}</span>
      <span v-if="mergedLabel" class="dc-merged">{{ mergedLabel }}</span>
    </div>

    <div class="dc-foot">
      <div class="dc-decision-actions">
        <UiButton
          v-if="!applied && decision !== 'accepted'"
          size="sm"
          variant="primary"
          data-testid="decision-accept"
          @click="emit('decision', 'accepted')"
        >{{ candidate.layer && !preview?.preview_token ? '查看详情' : decision === 'rejected' ? '重新接受' : '接受' }}</UiButton>
        <UiButton
          v-if="!applied && decision === 'accepted'"
          size="sm"
          variant="secondary"
          data-testid="decision-pending"
          @click="emit('decision', 'pending')"
        >退回待处理</UiButton>
        <UiButton
          v-if="!applied && decision !== 'rejected'"
          size="sm"
          variant="secondary"
          data-testid="decision-reject"
          @click="emit('decision', 'rejected')"
        >拒绝</UiButton>
        <UiButton
          v-if="!applied && decision === 'rejected'"
          size="sm"
          variant="ghost"
          data-testid="decision-reset"
          @click="emit('decision', 'pending')"
        >标为待处理</UiButton>
      </div>
      <div class="dc-detail-actions">
        <UiButton size="sm" variant="ghost" data-testid="locate-evidence" @click="emit('locate')">定位原文</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="card-detail" @click="emit('detail')">详情</UiButton>
      </div>
    </div>
  </article>
</template>

<style scoped>
.decision-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding: var(--space-3) var(--space-4);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  background: var(--surface);
  color: var(--text);
  font-size: var(--fs-md);
  min-width: 0;
}
.decision-card.is-accepted { border-left: 3px solid var(--ok); }
.decision-card.is-rejected { opacity: 0.86; }
.decision-card.is-active { border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary); }
.dc-head { display: flex; align-items: flex-start; gap: var(--space-2); min-width: 0; }
.cand-check-label { display: inline-flex; align-items: center; justify-content: center; min-width: 28px; min-height: 32px; cursor: pointer; flex: none; }
.cand-checkbox { width: 16px; height: 16px; margin: 0; accent-color: var(--primary); }
.cand-checkbox:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.dc-head-main { display: flex; flex-direction: column; gap: var(--space-1); min-width: 0; flex: 1; }
.dc-badges { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-2); }
.dc-subbadges:empty { display: none; }
.dc-title { margin: 0; font-size: var(--fs-md); font-weight: 600; line-height: 1.45; color: var(--ink); overflow-wrap: anywhere; }
.dc-summaries { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.dc-summary-line { font-size: var(--fs-md); line-height: 1.5; color: var(--text); overflow-wrap: anywhere; }
.dc-diff-label { color: var(--secondary); }
.dc-diff-before { color: var(--secondary); text-decoration: line-through; text-decoration-color: var(--line-strong); }
.dc-arrow { color: var(--secondary); }
.dc-diff-after { color: var(--text); font-weight: 500; }
.dc-meta { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1) var(--space-3); font-size: var(--fs-xs); color: var(--secondary); }
.dc-evidence { overflow-wrap: anywhere; min-width: 0; }
.dc-merged { color: var(--primary); font-weight: 600; }
.dc-cant-apply, .dc-issue-count { color: var(--warn); }
.dc-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--space-2); padding-top: var(--space-1); border-top: 1px solid var(--line); }
.dc-decision-actions, .dc-detail-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-1); }
.dc-detail-actions { margin-left: auto; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0, 0, 0, 0); }
@media (max-width: 640px) {
  .decision-card { padding: var(--space-3); }
  .dc-foot { flex-direction: column; align-items: stretch; }
  .dc-decision-actions, .dc-detail-actions { margin-left: 0; }
  .dc-detail-actions { justify-content: flex-end; }
  .decision-card :deep(.ui-btn), .cand-check-label { min-height: 44px; min-width: 44px; }
}
</style>
