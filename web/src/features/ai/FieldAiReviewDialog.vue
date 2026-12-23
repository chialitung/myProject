<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { UiButton, UiDialog } from '../../components/ui';
import { aiFieldReview } from '../../api/ai';
import { ApiError } from '../../api/client';
import {
  buildAfterSegments,
  buildReviewCandidate,
  isReviewCandidateValid,
  prepareReviewItems,
  reviewSummaryText,
  type FieldReviewItem,
  type PreparedChange,
} from './fieldReviewLogic';

type DialogView = 'loading' | 'disabled' | 'error' | 'result';

const props = defineProps<{
  open: boolean;
  kind: string;
  field: string;
  label: string;
  text: string;
  context?: Record<string, string>;
}>();

const emit = defineEmits<{
  'update:open': [value: boolean];
  apply: [candidate: string];
}>();

const view = ref<DialogView>('loading');
const errorMsg = ref('');
const changes = ref<PreparedChange[]>([]);
const notes = ref<FieldReviewItem[]>([]);
const selected = ref<boolean[]>([]);

let seq = 0;

const isTitle = computed(() => props.field === 'title');
const selectedCount = computed(() => changes.value.reduce((sum, _, idx) => sum + (selected.value[idx] ? 1 : 0), 0));
const allSelected = computed(() => changes.value.length > 0 && selectedCount.value === changes.value.length);
const candidate = computed(() => buildReviewCandidate(props.text, changes.value, selected.value));
const applyDisabled = computed(() => (
  selectedCount.value === 0
  || candidate.value === props.text
  || !isReviewCandidateValid(candidate.value, isTitle.value)
));
const afterSegments = computed(() => buildAfterSegments(props.text, changes.value, selected.value));
const summaryText = computed(() => reviewSummaryText(props.text, changes.value, notes.value));
const beforeText = computed(() => props.text || (isTitle.value ? '（空标题 · 根据已填写参数生成）' : '（空）'));

function close() {
  seq += 1;
  emit('update:open', false);
}

function onUpdateOpen(value: boolean) {
  if (!value) close();
  else emit('update:open', value);
}

async function runAnalysis() {
  const mySeq = ++seq;
  view.value = 'loading';
  errorMsg.value = '';
  try {
    const res = await aiFieldReview({
      kind: props.kind,
      field: props.field,
      text: props.text,
      context: props.context,
      allow_external: true,
    });
    if (mySeq !== seq || !props.open) return;
    const prepared = prepareReviewItems(props.text, res.data.items || []);
    changes.value = prepared.changes;
    notes.value = prepared.notes;
    selected.value = prepared.changes.map(() => true);
    view.value = 'result';
  } catch (err) {
    if (mySeq !== seq || !props.open) return;
    errorMsg.value = err instanceof Error ? err.message : 'AI 分析失败，请重试';
    if (err instanceof ApiError && err.code === 'ai_not_configured') {
      view.value = 'disabled';
      return;
    }
    view.value = 'error';
  }
}

function startFlow() {
  changes.value = [];
  notes.value = [];
  selected.value = [];
  errorMsg.value = '';
  void runAnalysis();
}

function toggleAll() {
  const next = !allSelected.value;
  selected.value = changes.value.map(() => next);
}

function applyResult() {
  if (applyDisabled.value) return;
  const value = candidate.value;
  emit('apply', value);
  close();
}

watch(() => props.open, (open) => {
  if (open) startFlow();
  else seq += 1;
}, { immediate: true });
</script>

<template>
  <UiDialog :open="open" title="AI 优化与审查" width="880px" @update:open="onUpdateOpen">
    <div class="ai-field-review" data-testid="field-ai-dialog">
      <p v-if="view === 'loading' || view === 'result'" class="ai-review-disclosure">
        已将本字段发送至 AI 分析（外部模型按量计费）。结果仅写入草稿，保存后生效。
      </p>
      <div v-if="view === 'loading'" class="ai-review-status" role="status" aria-busy="true">正在分析原文，请稍候…</div>

      <div v-else-if="view === 'disabled'" class="ai-review-message" data-testid="field-ai-disabled">
        <h3>AI 功能未启用或未配置</h3>
        <p class="ai-review-error" role="alert">{{ errorMsg }}</p>
        <p>原文未修改。可在配置中心的 AI 设置中检查启用开关与模型密钥。</p>
      </div>

      <div v-else-if="view === 'error'" class="ai-review-message" data-testid="field-ai-error">
        <h3>分析未完成</h3>
        <p class="ai-review-error" role="alert">{{ errorMsg }}</p>
      </div>

      <template v-else-if="view === 'result'">
        <template v-if="changes.length">
          <div class="ai-comparison">
            <section class="ai-compare-pane">
              <h3>优化前</h3>
              <pre data-ai-before class="ai-review-pre">{{ beforeText }}</pre>
            </section>
            <section class="ai-compare-pane">
              <h3>优化后 <small data-ai-length>{{ candidate ? `${Array.from(candidate).length} 字` : '' }}</small></h3>
              <pre data-ai-after class="ai-review-pre"><template v-for="(seg, i) in afterSegments" :key="i"><del v-if="seg.type === 'del'">{{ seg.text }}</del><ins v-else-if="seg.type === 'ins'">{{ seg.text }}</ins><span v-else>{{ seg.text }}</span></template></pre>
            </section>
          </div>

          <div class="ai-review-heading">
            <h3>{{ isTitle && !text.trim() ? '生成标题' : '可采纳的改写' }}</h3>
            <UiButton v-if="changes.length > 1" size="sm" variant="secondary" data-testid="field-ai-toggle-all" @click="toggleAll">
              {{ allSelected ? '取消全选' : '全选' }}
            </UiButton>
          </div>
          <article v-for="(c, idx) in changes" :key="c.index" class="ai-review-change">
            <label class="ai-choice">
              <input v-model="selected[idx]" type="checkbox" :data-change="c.index">
              <div class="ai-choice-body">
                <div class="ai-change-reason"><span>{{ idx + 1 }}.</span> <span class="ai-md-inline" v-safe-html="c.reason"></span></div>
                <div class="ai-fragment">
                  <template v-if="c.quote"><del>{{ c.quote }}</del> → </template><ins>{{ c.replacement }}</ins>
                </div>
                <div v-if="c.effect" class="ai-effect ai-md-inline" v-safe-html="c.effect"></div>
              </div>
            </label>
          </article>
        </template>

        <template v-else>
          <h3 data-review-summary class="ai-review-summary">{{ summaryText }}</h3>
          <pre data-ai-before class="ai-review-pre">{{ text }}</pre>
        </template>

        <template v-if="notes.length">
          <h3 class="ai-pending">审查意见 · 需你判断</h3>
          <article v-for="(n, i) in notes" :key="i" class="ai-review-note">
            <blockquote v-if="n.quote">{{ n.quote }}</blockquote>
            <p class="ai-note-reason"><b>{{ n.issue === '措辞' ? '措辞建议' : n.issue }}</b> · <span class="ai-md-inline" v-safe-html="n.reason"></span></p>
            <p v-if="n.question" class="ai-question">{{ n.question }}</p>
          </article>
        </template>
      </template>
    </div>

    <template #footer>
      <div v-if="view === 'loading'" class="ai-review-footer">
        <span></span>
        <UiButton size="sm" variant="secondary" data-testid="field-ai-cancel" @click="close">取消</UiButton>
      </div>
      <div v-else-if="view === 'disabled'" class="ai-review-footer">
        <span></span>
        <UiButton size="sm" variant="primary" data-testid="field-ai-cancel" @click="close">返回编辑</UiButton>
      </div>
      <div v-else-if="view === 'error'" class="ai-review-footer">
        <span></span>
        <div class="ai-review-actions">
          <UiButton size="sm" variant="secondary" data-testid="field-ai-cancel" @click="close">返回编辑</UiButton>
          <UiButton size="sm" variant="primary" data-testid="field-ai-retry" @click="runAnalysis">重试</UiButton>
        </div>
      </div>
      <div v-else-if="view === 'result' && changes.length" class="ai-review-footer">
        <span data-ai-count class="ai-count" role="status">已选 {{ selectedCount }} / {{ changes.length }} 处</span>
        <div class="ai-review-actions">
          <UiButton size="sm" variant="secondary" data-testid="field-ai-cancel" @click="close">不采纳</UiButton>
          <UiButton size="sm" variant="primary" data-testid="field-ai-apply" :disabled="applyDisabled" @click="applyResult">{{ allSelected ? '全部采纳' : '采纳所选' }}</UiButton>
        </div>
      </div>
      <div v-else class="ai-review-footer">
        <span></span>
        <UiButton size="sm" variant="primary" data-testid="field-ai-cancel" @click="close">返回编辑</UiButton>
      </div>
    </template>
  </UiDialog>
</template>

<style scoped>
.ai-field-review { display: flex; flex-direction: column; gap: 12px; color: var(--text, var(--theme-body-text)); }
.ai-field-review h3 { margin: 0; font-size: 14px; font-weight: 600; }
.ai-review-disclosure { margin: 0; font-size: 12px; color: var(--text-2, var(--muted)); }
.ai-review-status, .ai-review-message { padding: 20px 8px; line-height: 1.6; }
.ai-review-status { padding: 16px 4px; }
.ai-review-error { margin: 6px 0; color: var(--danger, #b12f39); }
.ai-comparison { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.ai-compare-pane { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.ai-review-pre {
  margin: 0; padding: 10px 12px; max-height: 220px; overflow: auto;
  white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; font-size: 13px; line-height: 1.6;
  background: var(--card, var(--theme-paper, #f8fafc)); border: 1px solid var(--line, #d8dee4); border-radius: 8px;
}
.ai-review-pre ins { background: #dff5ea; color: #0b6b4f; text-decoration: none; padding: 0 2px; border-radius: 3px; }
.ai-review-pre del { background: #fde8e8; color: #a32d2d; text-decoration: line-through; padding: 0 2px; border-radius: 3px; }
.ai-review-heading { display: flex; align-items: center; justify-content: space-between; margin-top: 4px; }
.ai-review-change, .ai-review-note {
  padding: 10px 12px; border: 1px solid var(--line, #d8dee4); border-radius: 8px;
  background: var(--card, #fff);
}
.ai-choice { display: flex; align-items: flex-start; gap: 10px; cursor: pointer; }
.ai-choice input[type="checkbox"] { margin-top: 3px; width: 16px; height: 16px; flex: none; accent-color: var(--primary, var(--theme-primary)); }
.ai-choice-body { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; font-size: 13px; }
.ai-fragment { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; line-height: 1.6; }
.ai-fragment del { color: #a32d2d; background: #fde8e8; }
.ai-fragment ins { color: #0b6b4f; background: #dff5ea; text-decoration: none; }
.ai-effect { color: var(--text-2, var(--muted)); font-size: 12px; }
.ai-md-inline :deep(p) { display: inline; margin: 0; }
.ai-md-inline :deep(p + p) { display: block; margin-top: 4px; }
.ai-pending { margin-top: 8px; color: var(--text-2, #8b4b0d); }
.ai-review-note { font-size: 13px; }
.ai-review-note blockquote {
  margin: 0 0 6px; padding: 4px 10px; border-left: 3px solid var(--line, #d8dee4);
  color: var(--text-2, var(--muted)); white-space: pre-wrap; overflow-wrap: anywhere;
}
.ai-note-reason { margin: 4px 0; line-height: 1.6; }
.ai-question { margin: 4px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.ai-review-footer { display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 12px; flex: 1; }
.ai-review-actions { display: flex; align-items: center; gap: 8px; }
.ai-count { font-size: 13px; color: var(--text-2, var(--muted)); }
</style>
