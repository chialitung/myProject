<script setup lang="ts">
import { computed, reactive } from 'vue';
import type { QaEvolutionGroup, QaEvolutionNode } from '../../api/qa';
import { UiBadge } from '../../components/ui';

const props = defineProps<{
  groups: QaEvolutionGroup[];
  evolutionSummary?: string;
  doneReceived?: boolean;
}>();

const showSummary = computed(() => Boolean(props.evolutionSummary) || (!props.doneReceived && props.groups.length > 0));
const summaryText = computed(() => props.evolutionSummary || '');

const expandedPreviews = reactive<Record<string, boolean>>({});

function nodeKey(node: QaEvolutionNode, idx: number): string {
  return `${node.ref || 'node'}-${idx}`;
}

function togglePreview(key: string) {
  expandedPreviews[key] = !expandedPreviews[key];
}
</script>

<template>
  <section class="qa-evo-section" aria-label="变化过程" data-testid="qa-evolution">
    <div v-if="showSummary" class="qa-evo-summary surface-card" data-testid="qa-evo-summary">
      <h3 class="qa-summary-title">版本变化总结</h3>
      <p v-if="summaryText" class="qa-summary-text">{{ summaryText }}</p>
      <p v-else class="qa-pending-text" role="status">正在归纳…</p>
    </div>

    <h2 class="qa-section-title qa-evo-section-title">变化过程</h2>

    <article v-for="group in groups" :key="group.group_key" class="qa-evo-card surface-card" :data-group-key="group.group_key" data-testid="qa-evo-group">
      <header class="qa-evo-card-head">
        <h3 class="qa-evo-card-title">{{ group.title }}</h3>
        <UiBadge :variant="group.axis_type === 'version' ? 'info' : 'neutral'">
          {{ group.axis_type === 'version' ? '版本轴' : '日期轴' }}
        </UiBadge>
      </header>

      <ol v-if="group.axis_type === 'version'" class="qa-timeline">
        <li v-for="(node, idx) in group.nodes" :key="node.ref || idx" class="qa-tl-node">
          <div class="qa-tl-head">
            <span class="qa-tl-node-title">{{ node.version_label || (node.version_seq ? `v${node.version_seq}` : node.ref) }}</span>
            <span v-if="node.date" class="qa-muted tabular">{{ String(node.date).slice(0, 10) }}</span>
            <UiBadge v-if="node.is_final" variant="ok">最终版</UiBadge>
            <UiBadge v-if="node.is_latest" variant="info">最新版</UiBadge>
            <UiBadge v-if="node.collapsed_count && node.collapsed_count > 0" variant="neutral">
              含 {{ node.collapsed_count }} 个未变化版本
            </UiBadge>
          </div>

          <ul v-if="node.added?.length" class="qa-diff-list" aria-label="新增内容">
            <li v-for="(line, i) in node.added" :key="'add-' + i" class="qa-diff-add">+ {{ line }}</li>
          </ul>
          <ul v-if="node.removed?.length" class="qa-diff-list" aria-label="移除内容">
            <li v-for="(line, i) in node.removed" :key="'rem-' + i" class="qa-diff-remove">− {{ line }}</li>
          </ul>

          <p v-if="idx === 0 && !node.added?.length && !node.removed?.length && node.preview_text" class="qa-initial-text">
            {{ node.preview_text }}
          </p>

          <template v-if="node.preview_text && !(idx === 0 && !node.added?.length && !node.removed?.length)">
            <button type="button" class="qa-link-btn" :data-testid="'qa-preview-toggle-' + idx" @click="togglePreview(nodeKey(node, idx))">
              {{ expandedPreviews[nodeKey(node, idx)] ? '收起版本原文' : '查看版本原文' }}
            </button>
            <p v-if="expandedPreviews[nodeKey(node, idx)]" class="qa-preview-text">{{ node.preview_text }}</p>
          </template>
        </li>
      </ol>

      <ol v-else class="qa-timeline">
        <li v-for="(node, idx) in group.nodes" :key="node.ref || idx" class="qa-tl-node">
          <div class="qa-tl-head">
            <span class="qa-tl-node-title tabular">{{ node.date || '—' }}</span>
            <UiBadge v-if="node.kind === 'progress'" variant="info">进展</UiBadge>
            <UiBadge v-else-if="node.kind === 'create'" variant="ok">创建</UiBadge>
            <UiBadge v-else variant="neutral">记录</UiBadge>
          </div>
          <p v-if="node.kind === 'progress' && node.text" class="qa-tl-body">{{ node.text }}</p>
          <p v-else-if="node.kind === 'create'" class="qa-tl-body">{{ node.text ? `创建记录：${node.text}` : '创建此条记录' }}</p>
          <ul v-if="node.field_changes?.length" class="qa-field-changes">
            <li v-for="(fc, i) in node.field_changes" :key="i">{{ fc.label }}：{{ fc.from }} → {{ fc.to }}</li>
          </ul>
          <p v-else-if="node.kind !== 'progress' && node.kind !== 'create' && node.text" class="qa-tl-body">{{ node.text }}</p>
        </li>
      </ol>
    </article>
  </section>
</template>

<style scoped>
.qa-evo-section { display: flex; flex-direction: column; gap: var(--space-3); }
.qa-evo-section :deep(.ui-badge) { white-space: nowrap; flex-shrink: 0; }
.qa-evo-summary { padding: var(--space-3) var(--space-4); border-left: 3px solid var(--primary); display: flex; flex-direction: column; gap: var(--space-2); }
.qa-summary-title { margin: 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.qa-summary-text { margin: 0; font-size: var(--fs-sm); color: var(--text); line-height: 1.6; white-space: pre-wrap; }
.qa-pending-text { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
.qa-evo-section-title { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.qa-section-title { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.qa-evo-card { padding: var(--space-3) var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.qa-evo-card-head { display: flex; align-items: center; gap: var(--space-2); }
.qa-evo-card-title { margin: 0; font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.qa-timeline { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.qa-tl-node { position: relative; padding: 0 0 var(--space-3) var(--space-4); margin-left: 6px; border-left: 2px solid var(--line-strong); display: flex; flex-direction: column; gap: 4px; }
.qa-tl-node:last-child { border-left-color: transparent; padding-bottom: 0; }
.qa-tl-node::before { content: ''; position: absolute; left: -5px; top: 6px; width: 8px; height: 8px; border-radius: 50%; background: var(--primary); }
.qa-tl-head { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.qa-tl-node-title { font-size: var(--fs-sm); font-weight: 600; color: var(--ink); }
.qa-muted { font-size: var(--fs-xs); color: var(--muted); }
.qa-diff-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.qa-diff-add { color: var(--ok); background: var(--ok-soft); border-radius: var(--radius-xs); padding: 2px 6px; font-size: var(--fs-xs); line-height: 1.5; }
.qa-diff-remove { color: var(--danger); background: var(--danger-soft); border-radius: var(--radius-xs); padding: 2px 6px; font-size: var(--fs-xs); line-height: 1.5; text-decoration: line-through; }
.qa-initial-text, .qa-preview-text { margin: 0; font-size: var(--fs-xs); color: var(--secondary); background: var(--neutral-soft); padding: var(--space-2); border-radius: var(--radius-xs); white-space: pre-wrap; }
.qa-link-btn { align-self: flex-start; border: 0; padding: 2px 0; background: transparent; color: var(--primary); font-size: var(--fs-xs); cursor: pointer; }
.qa-link-btn:hover { text-decoration: underline; }
.qa-field-changes { list-style: none; margin: 0; padding: 0; font-size: var(--fs-xs); color: var(--text); display: flex; flex-direction: column; gap: 2px; }
.qa-tl-body { margin: 0; font-size: var(--fs-xs); color: var(--text); line-height: 1.6; }
</style>
