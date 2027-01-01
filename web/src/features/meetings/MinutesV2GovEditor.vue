<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { UiButton, UiInput, UiTextarea } from '../../components/ui';
import { connection, type Turn } from './recorder';
import MinutesV2Evidence from './MinutesV2Evidence.vue';
import {
  bufferSnapshot, fromEditBuffer, splitPending, toEditBuffer,
  type DraftV2, type FooterInfo, type GovEditBuffer,
} from './minutesV2';

const props = defineProps<{
  meetingId: string;
  draft: DraftV2;
  turns: Turn[];
  label: (n: number) => string;
}>();
const emit = defineEmits<{
  saved: [draft: DraftV2];
  replay: [turn: Turn];
  dirty: [dirty: boolean];
}>();

const request = connection();
const mode = ref<'preview' | 'edit'>('preview');
const showEvidence = ref(false);
const saving = ref(false);
const saveError = ref('');

function footerFrom(draft: DraftV2): FooterInfo {
  const f = draft.footer || { recorder: '', org: '', date: '' };
  return { recorder: f.recorder || '', org: f.org || '', date: f.date || '' };
}

const buf = ref<GovEditBuffer>(toEditBuffer(props.draft.content!));
const footer = ref<FooterInfo>(footerFrom(props.draft));
const baseRevision = ref(props.draft.revision);
const baseline = ref(bufferSnapshot(buf.value, footer.value));

watch(() => props.draft.id, (id, oldId) => {
  if (id === oldId) return;
  buf.value = toEditBuffer(props.draft.content!);
  footer.value = footerFrom(props.draft);
  baseRevision.value = props.draft.revision;
  baseline.value = bufferSnapshot(buf.value, footer.value);
  saveError.value = '';
  mode.value = 'preview';
  emit('dirty', false);
});

const dirty = computed(() => bufferSnapshot(buf.value, footer.value) !== baseline.value);
watch(dirty, value => emit('dirty', value), { immediate: true });

const isQuick = computed(() => props.draft.template === 'quick_card');
const titlePreview = computed(() => {
  const t = buf.value.topic || '';
  return t.endsWith('纪要') ? t : `${t}会议纪要`;
});

function topicLines(contentText: string): string[] {
  const lines = contentText.split('\n').map(s => s.trim()).filter(Boolean);
  return lines.length ? lines : ['【待核：议题内容】'];
}

function cnIndex(i: number): string {
  const nums = '一二三四五六七八九十';
  if (i <= 10) return nums[i - 1];
  if (i < 20) return '十' + nums[i - 11];
  if (i % 10 === 0) return nums[i / 10 - 1] + '十';
  return nums[Math.floor(i / 10) - 1] + '十' + nums[(i % 10) - 1];
}

function fv(key: keyof FooterInfo): string {
  const map = { recorder: '【待核：记录人】', org: '【待核：单位名称】', date: '【待核：成文日期】' };
  return footer.value[key].trim() || map[key];
}

function addTopic() {
  buf.value.topics.push({ title: '', contentText: '', refs: [] });
}
function addResolution() {
  buf.value.resolutions.push({ text: '', refs: [] });
}
function addTodo() {
  buf.value.todos.push({ desc: '', responsible: '', deadline: '', remark: '', refs: [] });
}

function resetBuffer() {
  buf.value = toEditBuffer(props.draft.content!);
  footer.value = footerFrom(props.draft);
}

async function save(): Promise<DraftV2 | null> {
  if (!dirty.value) return props.draft;
  saving.value = true;
  saveError.value = '';
  try {
    const res = await request<{ draft: DraftV2 }>(
      `/${props.meetingId}/minutes-v2/${props.draft.id}/save`,
      {
        base_revision: baseRevision.value,
        content: fromEditBuffer(buf.value),
        footer: { ...footer.value },
      },
    );
    const saved = res.draft;
    buf.value = toEditBuffer(saved.content!);
    footer.value = footerFrom(saved);
    baseRevision.value = saved.revision;
    baseline.value = bufferSnapshot(buf.value, footer.value);
    emit('saved', saved);
    return saved;
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : '保存失败，请重试';
    return null;
  } finally {
    saving.value = false;
  }
}

function isDirty(): boolean {
  return dirty.value;
}

defineExpose({ save, isDirty });
</script>

<template>
  <div class="mv2-editor" data-testid="mv2-gov-editor">
    <div class="mv2-editor-bar">
      <div class="mv2-seg" role="group" aria-label="纪要查看方式">
        <button type="button" :aria-pressed="mode === 'preview'" @click="mode = 'preview'">阅读预览</button>
        <button type="button" :aria-pressed="mode === 'edit'" @click="mode = 'edit'">编辑字段</button>
      </div>
      <div class="mv2-editor-tools">
        <small v-if="dirty" class="mv2-unsaved">有未保存修改</small>
        <UiButton v-if="mode === 'preview'" size="sm" variant="ghost" :aria-pressed="showEvidence" @click="showEvidence = !showEvidence">
          {{ showEvidence ? '收起原话依据' : '查看原话依据' }}
        </UiButton>
      </div>
    </div>

    <!-- Preview -->
    <template v-if="mode === 'preview'">
      <article v-if="!isQuick" class="gov-paper" data-testid="mv2-official-preview">
        <h3 class="gov-title"><template v-for="(seg, i) in splitPending(titlePreview)" :key="i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></h3>
        <div class="gov-meta">
          <p><template v-for="(seg, i) in splitPending('会议时间：' + buf.time)" :key="'t' + i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></p>
          <p><template v-for="(seg, i) in splitPending('会议地点：' + buf.place)" :key="'p' + i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></p>
          <p><template v-for="(seg, i) in splitPending('主持人：' + buf.host)" :key="'h' + i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></p>
          <p><template v-for="(seg, i) in splitPending('参会人员：' + buf.attendeesText)" :key="'a' + i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></p>
        </div>

        <h4 class="gov-h1">一、会议议题</h4>
        <div v-for="(tp, i) in buf.topics" :key="'pt' + i" class="gov-topic">
          <p class="gov-h2">（{{ cnIndex(i + 1) }}）{{ tp.title }}</p>
          <p v-for="(line, j) in topicLines(tp.contentText)" :key="j" class="gov-body">
            <template v-for="(seg, k) in splitPending(line)" :key="k"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template>
          </p>
          <MinutesV2Evidence v-if="showEvidence" :refs="tp.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>

        <h4 class="gov-h1">二、会议决议</h4>
        <div v-for="(r, i) in (buf.resolutions.length ? buf.resolutions : [{ text: '【待核：决议事项】', refs: [] }])" :key="'pr' + i" class="gov-res-item">
          <p class="gov-body">{{ i + 1 }}．<template v-for="(seg, k) in splitPending(r.text)" :key="k"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></p>
          <MinutesV2Evidence v-if="showEvidence" :refs="r.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>

        <h4 class="gov-h1">三、待办事项</h4>
        <div v-if="buf.todos.length" class="mv2-table-wrap">
          <table class="mv2-todo-table">
            <thead><tr><th>序号</th><th>事项</th><th>责任人</th><th>期限</th><th>备注</th></tr></thead>
            <tbody>
              <tr v-for="(td, i) in buf.todos" :key="'todo' + i">
                <td class="num">{{ i + 1 }}</td>
                <td><template v-for="(seg, k) in splitPending(td.desc)" :key="k"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></td>
                <td><template v-for="(seg, k) in splitPending(td.responsible)" :key="k"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template></td>
                <td>{{ td.deadline }}</td>
                <td>{{ td.remark }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="gov-body"><mark class="pending-mark">【待核：本次会议暂无待办事项】</mark></p>

        <div class="gov-footer">
          <p v-for="k in (['recorder', 'org', 'date'] as const)" :key="k">
            <template v-for="(seg, i) in splitPending(fv(k))" :key="i"><mark v-if="seg.pending" class="pending-mark">{{ seg.text }}</mark><span v-else>{{ seg.text }}</span></template>
          </p>
        </div>
      </article>

      <section v-else class="quick-card" data-testid="mv2-quick-preview" aria-label="结构化速览卡">
        <dl class="quick-list">
          <div><dt>会议主题</dt><dd><template v-for="(s, i) in splitPending(buf.topic)" :key="i"><mark v-if="s.pending" class="pending-mark">{{ s.text }}</mark><span v-else>{{ s.text }}</span></template></dd></div>
          <div><dt>会议时间</dt><dd>{{ buf.time }}</dd></div>
          <div><dt>会议地点</dt><dd>{{ buf.place }}</dd></div>
          <div><dt>主持人</dt><dd>{{ buf.host }}</dd></div>
          <div><dt>参会人员</dt><dd>{{ buf.attendeesText }}</dd></div>
        </dl>
        <h4>议题</h4>
        <div v-for="(tp, i) in buf.topics" :key="'qt' + i" class="quick-item">
          <p><strong>{{ i + 1 }}. {{ tp.title }}</strong>：{{ tp.contentText.replace(/\n+/g, ' ') }}</p>
          <MinutesV2Evidence v-if="showEvidence" :refs="tp.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>
        <h4>决议事项</h4>
        <ol class="quick-ol"><li v-for="(r, i) in buf.resolutions" :key="'qr' + i">{{ r.text }}<MinutesV2Evidence v-if="showEvidence" :refs="r.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" /></li></ol>
        <h4>待办事项</h4>
        <div v-if="buf.todos.length" class="mv2-table-wrap">
          <table class="mv2-todo-table">
            <thead><tr><th>序号</th><th>事项</th><th>责任人</th><th>期限</th><th>备注</th></tr></thead>
            <tbody>
              <tr v-for="(td, i) in buf.todos" :key="'qtd' + i">
                <td class="num">{{ i + 1 }}</td><td>{{ td.desc }}</td><td>{{ td.responsible }}</td><td>{{ td.deadline }}</td><td>{{ td.remark }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="quick-none">暂无待办（保存后成稿将写【待核：本次会议暂无待办事项】）</p>
      </section>
    </template>

    <!-- Edit -->
    <div v-else class="mv2-edit-form">
      <div class="mv2-grid-2">
        <UiInput v-model="buf.topic" label="会议主题" />
        <UiInput v-model="buf.time" label="会议时间" />
        <UiInput v-model="buf.place" label="会议地点" />
        <UiInput v-model="buf.host" label="主持人" />
        <UiInput v-model="buf.attendeesText" class="mv2-span-2" label="参会人员（顿号分隔）" />
      </div>

      <section class="mv2-sec" aria-label="议题编辑">
        <div class="mv2-sec-head">
          <h4>一、会议议题</h4>
          <UiButton size="sm" variant="secondary" @click="addTopic">添加议题</UiButton>
        </div>
        <div v-for="(tp, i) in buf.topics" :key="'et' + i" class="mv2-edit-card">
          <div class="mv2-card-top">
            <UiInput v-model="tp.title" :label="`议题 ${i + 1} 标题`" class="grow" />
            <UiButton size="sm" variant="ghost" :disabled="saving" @click="buf.topics.splice(i, 1)">移除</UiButton>
          </div>
          <UiTextarea v-model="tp.contentText" label="要点归纳（每行一段）" :rows="3" />
          <MinutesV2Evidence :refs="tp.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>
      </section>

      <section class="mv2-sec" aria-label="决议编辑">
        <div class="mv2-sec-head">
          <h4>二、会议决议</h4>
          <UiButton size="sm" variant="secondary" @click="addResolution">添加决议</UiButton>
        </div>
        <div v-for="(r, i) in buf.resolutions" :key="'er' + i" class="mv2-edit-card">
          <div class="mv2-card-top">
            <UiTextarea v-model="r.text" :label="`决议 ${i + 1}`" :rows="2" class="grow" />
            <UiButton size="sm" variant="ghost" :disabled="saving" @click="buf.resolutions.splice(i, 1)">移除</UiButton>
          </div>
          <MinutesV2Evidence :refs="r.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>
      </section>

      <section class="mv2-sec" aria-label="待办编辑">
        <div class="mv2-sec-head">
          <h4>三、待办事项</h4>
          <UiButton size="sm" variant="secondary" @click="addTodo">添加待办</UiButton>
        </div>
        <div class="mv2-table-wrap">
          <table class="mv2-todo-table mv2-todo-edit">
            <thead><tr><th>序号</th><th>事项</th><th>责任人</th><th>期限</th><th>备注</th></tr></thead>
            <tbody>
              <tr v-for="(td, i) in buf.todos" :key="'etd' + i">
                <td class="num">
                  <span>{{ i + 1 }}</span>
                  <button type="button" class="mv2-row-del" :disabled="saving" :aria-label="`移除待办 ${i + 1}`" @click="buf.todos.splice(i, 1)">移除</button>
                </td>
                <td><input v-model="td.desc" class="mv2-cell-input" :aria-label="`待办 ${i + 1} 事项`"></td>
                <td><input v-model="td.responsible" class="mv2-cell-input" :aria-label="`待办 ${i + 1} 责任人`"></td>
                <td><input v-model="td.deadline" class="mv2-cell-input" :aria-label="`待办 ${i + 1} 期限`"></td>
                <td><input v-model="td.remark" class="mv2-cell-input" :aria-label="`待办 ${i + 1} 备注`"></td>
              </tr>
            </tbody>
          </table>
        </div>
        <small class="mv2-hint">期限建议写成 YYYY-MM-DD；责任人或期限未确定时保留【待核：…】，不要无依据补填。每行待办下可展开原话依据。</small>
        <div v-for="(td, i) in buf.todos" :key="'tev' + i" class="mv2-td-ev">
          <small v-if="td.refs.length">待办 {{ i + 1 }}：</small>
          <MinutesV2Evidence :refs="td.refs" :turns="turns" :label="label" @replay="t => emit('replay', t)" />
        </div>
      </section>

      <details class="mv2-footer-box" open>
        <summary>落款信息（成稿底部）</summary>
        <div class="mv2-grid-3">
          <UiInput v-model="footer.recorder" label="记录人" />
          <UiInput v-model="footer.org" label="单位名称" />
          <UiInput v-model="footer.date" label="成文日期" />
        </div>
      </details>

      <div class="mv2-save-bar">
        <small>{{ dirty ? '当前有未保存修改，保存后版本号更新' : '已保存当前内容' }}</small>
        <div class="mv2-save-actions">
          <UiButton v-if="dirty" size="sm" variant="ghost" :disabled="saving" @click="resetBuffer">放弃修改</UiButton>
          <UiButton size="sm" :loading="saving" :disabled="!dirty || saving" @click="save">保存修改</UiButton>
        </div>
      </div>
      <p v-if="saveError" role="alert" class="mv2-error">{{ saveError }}</p>
    </div>
  </div>
</template>

<style scoped>
.mv2-editor { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-5); min-width: 0; }
.mv2-editor-bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.mv2-seg { display: inline-flex; background: var(--bg); padding: 2px; border-radius: var(--radius-md); border: 1px solid var(--line); }
.mv2-seg button { border: 0; background: transparent; color: var(--secondary); font-size: var(--fs-sm); padding: 5px 12px; border-radius: var(--radius-sm); cursor: pointer; min-height: 28px; }
.mv2-seg button[aria-pressed="true"] { background: var(--surface); color: var(--primary); font-weight: 600; box-shadow: var(--shadow-card); }
.mv2-editor-tools { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.mv2-unsaved { color: var(--warn); font-size: var(--fs-sm); }

.gov-paper { min-width: 0; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-8) clamp(16px, 4vw, 48px); overflow-wrap: anywhere; }
.gov-title { text-align: center; font-size: var(--fs-xl); line-height: 1.5; margin: 0 0 var(--space-5); font-weight: 600; }
.gov-meta p { margin: 0 0 var(--space-1); font-size: var(--fs-md); line-height: 1.7; }
.gov-h1 { font-size: var(--fs-md); font-weight: 700; margin: var(--space-6) 0 var(--space-3); }
.gov-h2 { font-weight: 600; margin: var(--space-3) 0 var(--space-1); font-size: var(--fs-md); }
.gov-body { font-size: var(--fs-md); line-height: 1.75; margin: 0 0 var(--space-2); text-indent: 2em; overflow-wrap: anywhere; }
.gov-footer { margin-top: var(--space-7); display: grid; justify-items: end; gap: 2px; }
.gov-footer p { margin: 0; font-size: var(--fs-md); line-height: 1.7; }
.pending-mark { background: #ffe066; color: #1f1f1f; padding: 0 2px; border-radius: 2px; }

.quick-card { min-width: 0; border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-6); background: var(--surface); display: grid; gap: var(--space-4); min-width: 0; }
.quick-card h4 { margin: 0; font-size: var(--fs-md); }
.quick-list { margin: 0; display: grid; gap: var(--space-2); }
.quick-list div { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: var(--space-3); font-size: var(--fs-md); }
.quick-list dt { color: var(--secondary); font-size: var(--fs-sm); }
.quick-list dd { margin: 0; line-height: 1.6; overflow-wrap: anywhere; }
.quick-item p { margin: 0 0 var(--space-1); line-height: 1.65; font-size: var(--fs-md); }
.quick-ol { margin: 0; padding-left: 20px; line-height: 1.7; }
.quick-none, .mv2-hint { color: var(--secondary); font-size: var(--fs-sm); margin: 0; }

.mv2-table-wrap { width: 100%; max-width: 100%; min-width: 0; overflow-x: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); }
.mv2-todo-table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); min-width: 560px; }
.mv2-todo-table th, .mv2-todo-table td { border-bottom: 1px solid var(--line); border-right: 1px solid var(--line); padding: 7px 9px; text-align: left; vertical-align: top; line-height: 1.55; overflow-wrap: anywhere; }
.mv2-todo-table th:last-child, .mv2-todo-table td:last-child { border-right: 0; }
.mv2-todo-table th { background: var(--bg); font-weight: 600; }
.mv2-todo-table th:nth-child(1) { width: 56px; }
.mv2-todo-table th:nth-child(3) { width: 120px; }
.mv2-todo-table th:nth-child(4) { width: 130px; }
.mv2-todo-table th:nth-child(5) { width: 150px; }
.mv2-todo-table .num { text-align: center; font-variant-numeric: tabular-nums; }
.mv2-cell-input { width: 100%; min-width: 84px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); padding: 4px 6px; font-size: var(--fs-sm); }
.mv2-cell-input:focus { outline: 2px solid var(--primary); outline-offset: 1px; }
.mv2-row-del { display: block; margin: 4px auto 0; border: 0; background: transparent; color: var(--secondary); cursor: pointer; font-size: 12px; padding: 2px 4px; }
.mv2-row-del:hover { color: var(--danger); }

.mv2-edit-form { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-6); }
.mv2-grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.mv2-grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--space-3); margin-top: var(--space-3); }
.mv2-span-2 { grid-column: span 2; }
.mv2-sec { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); border-top: 1px solid var(--line); padding-top: var(--space-5); }
.mv2-sec-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.mv2-sec-head h4 { margin: 0; font-size: var(--fs-md); }
.mv2-edit-card { border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-4); display: grid; gap: var(--space-3); background: var(--surface); }
.mv2-card-top { display: flex; align-items: flex-start; gap: var(--space-3); }
.mv2-card-top .grow { flex: 1; min-width: 0; }
.mv2-td-ev { display: flex; align-items: flex-start; gap: var(--space-2); flex-wrap: wrap; }
.mv2-td-ev small { color: var(--secondary); padding-top: 4px; }
.mv2-footer-box { border-top: 1px solid var(--line); padding-top: var(--space-4); }
.mv2-footer-box summary { cursor: pointer; font-size: var(--fs-sm); font-weight: 600; }
.mv2-save-bar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); border-top: 1px solid var(--line); padding-top: var(--space-4); }
.mv2-save-bar small { color: var(--secondary); font-size: var(--fs-sm); }
.mv2-save-actions { display: flex; align-items: center; gap: var(--space-2); }
.mv2-error { color: var(--danger); margin: 0; font-size: var(--fs-sm); }

@media (max-width: 800px) {
  .mv2-grid-2, .mv2-grid-3 { grid-template-columns: minmax(0, 1fr); }
  .mv2-span-2 { grid-column: auto; }
  .gov-paper { padding: var(--space-5); }
}
</style>
