<script setup lang="ts">
import { computed, reactive, ref } from 'vue';
import { useHomeBoardStore } from '../../stores/homeBoard';
import type { HomeStage, HomeTask } from '../../models/home/types';
import { STAGE_DEF, STAGE_MAP, STATUS_TEXT, addDays, fmtFull, mdText, stageDays, stageName, taskAlertLabels, taskScheduleText } from './v1Utils';
import { createStage, updateStage } from './boardApi';

const props = withDefaults(defineProps<{
  mode: 'stage' | 'add-stage';
  stageId?: number | null;
  moduleId?: number | null;
  active?: boolean;
}>(), {
  stageId: null,
  moduleId: null,
  active: true,
});

const emit = defineEmits<{
  'request-close': [];
  saved: [stageId?: number];
  toast: [msg: string, isErr?: boolean];
  'open-task': [taskId: number];
  'new-task': [stageId: number];
  'delete-stage': [stage: HomeStage];
  'need-conflict': [handlers: { reloadMine: () => Promise<boolean>; latestMine: () => Promise<void> }];
}>();

const store = useHomeBoardStore();
const isEdit = props.mode === 'stage';
const uid = Math.random().toString(36).slice(2, 8);
const fid = (s: string) => (props.active ? s : `stg-${uid}-${s}`);

const stage = computed(() => (props.stageId ? store.indexes.stageById.get(props.stageId) : undefined));
const moduleId = computed(() => stage.value?.moduleId || props.moduleId || 0);
const mod = computed(() => store.indexes.moduleById.get(moduleId.value));
const meta = computed(() => STAGE_MAP[stage.value?.stageKey || ''] || { name: '阶段', abbr: '阶段' });

const stForm = reactive({
  status: stage.value?.status || 'not_started',
  planStart: stage.value?.planStart || '',
  planEnd: stage.value?.planEnd || '',
});
const cleared = ref(false);
const stageDirty = computed(() =>
  stForm.status !== (stage.value?.status || 'not_started') ||
  stForm.planStart !== (stage.value?.planStart || '') ||
  stForm.planEnd !== (stage.value?.planEnd || ''),
);

const stagesOfMod = computed(() => store.indexes.stagesByModule.get(moduleId.value) || []);
const lastStage = stagesOfMod.value[stagesOfMod.value.length - 1];
const defaultStart = (lastStage?.planEnd ? addDays(lastStage.planEnd, 1) : store.today);
const defaultEnd = addDays(defaultStart, 14);

const nsForm = reactive({
  type: 'product',
  name: STAGE_DEF[0].name,
  planStart: defaultStart,
  planEnd: defaultEnd,
  status: 'not_started',
});
const nameTouched = ref(false);
function onNsTypeChange() {
  const d = STAGE_DEF.find((x) => x.key === nsForm.type);
  if (d && (!nameTouched.value || !nsForm.name.trim())) nsForm.name = d.name;
}
const nsInitial = JSON.stringify(nsForm);
const nsDirty = computed(() => JSON.stringify(nsForm) !== nsInitial);
const nsStageName = computed(() => (nsForm.name.trim() || (STAGE_DEF.find((d) => d.key === nsForm.type)?.name ?? '阶段')));

const tasks = computed(() => isEdit && props.stageId ? (store.indexes.tasksByStage.get(props.stageId) || []) : []);
const doneCount = computed(() => tasks.value.filter((t) => t.status === 'done').length);
const saving = ref(false);
const dateError = ref('');

function clearSchedule() {
  stForm.planStart = '';
  stForm.planEnd = '';
  cleared.value = true;
}

function isDirty() {
  return isEdit ? stageDirty.value : nsDirty.value;
}

function reset() {
  if (isEdit && stage.value) {
    stForm.status = stage.value.status || 'not_started';
    stForm.planStart = stage.value.planStart || '';
    stForm.planEnd = stage.value.planEnd || '';
    cleared.value = false;
  }
}

function validateDates(requirePair: boolean): boolean {
  dateError.value = '';
  if (isEdit) {
    const s = stForm.planStart, e = stForm.planEnd;
    if ((s && !e) || (!s && e)) {
      dateError.value = '计划开始与计划截止需成对填写，或点「清除排期」成对清空';
      return false;
    }
    if (s && e && e < s) { dateError.value = '计划截止不能早于计划开始'; return false; }
  } else {
    if (!nsForm.planStart || !nsForm.planEnd) { dateError.value = '请填写计划开始与计划截止日期'; return false; }
    if (nsForm.planEnd < nsForm.planStart) { dateError.value = '计划截止不能早于计划开始'; return false; }
    void requirePair;
  }
  return true;
}

async function doSave(): Promise<boolean> {
  if (isEdit && props.stageId) {
    await updateStage(props.stageId, {
      plan_start: cleared.value ? null : (stForm.planStart || null),
      plan_end: cleared.value ? null : (stForm.planEnd || null),
      status: stForm.status,
      is_estimated: 0,
    }, store.revision);
    await store.load();
    const newId = props.stageId;
    stForm.planStart = stage.value?.planStart || stForm.planStart;
    stForm.planEnd = stage.value?.planEnd || stForm.planEnd;
    cleared.value = false;
    emit('toast', '已保存阶段');
    emit('saved', newId);
    return true;
  }
  const def = STAGE_DEF.find((d) => d.key === nsForm.type) || STAGE_DEF[0];
  const name = nsForm.name.trim() || def.name;
  const maxSeq = stagesOfMod.value.reduce((mx, x) => Math.max(mx, x.seq || 0), 0);
  const res = await createStage({
    module_id: moduleId.value,
    stage_key: nsForm.type,
    name,
    seq: maxSeq + 1,
    plan_start: nsForm.planStart,
    plan_end: nsForm.planEnd,
    status: nsForm.status,
    progress: 0,
    is_estimated: 0,
  });
  store.expanded.add(moduleId.value);
  await store.load();
  emit('toast', '已添加阶段「' + name + '」');
  emit('saved', Number(res.data.id));
  return true;
}

async function save(): Promise<boolean> {
  if (saving.value) return false;
  if (!validateDates(true)) return false;
  saving.value = true;
  try {
    return await doSave();
  } catch (err) {
    const e = err as { status?: number; code?: string; message?: string };
    if (e?.status === 412 || e?.code === 'revision_conflict') {
      emit('need-conflict', {
        reloadMine: async () => { await store.load(); return save(); },
        latestMine: async () => { await store.load(); reset(); },
      });
    } else {
      dateError.value = e?.message || '保存失败';
    }
    return false;
  } finally {
    saving.value = false;
  }
}

defineExpose({ isDirty, save, discard: reset, summary: () => '阶段状态或排期' });
</script>

<template>
  <div class="drawer-inner">
    <div v-if="isEdit && stage" class="dr-scroll" :id="fid('stage-scroll')" :data-stage-id="stage.id">
      <div class="dr-head">
        <div>
          <h3>{{ mdText(mod?.name) }} · {{ meta.abbr }}<template v-if="stage.planStart && stage.planEnd"> · {{ stageDays(stage) }} 天</template></h3>
          <h2 :id="active ? 'ws-title' : undefined">{{ mdText(stageName(stage)) }}</h2>
        </div>
        <button type="button" class="dr-x" aria-label="关闭" @click="emit('request-close')">×</button>
      </div>
      <div class="dr-sect" style="border-top:0;padding-top:0;margin-top:18px">
        <label class="field"><span>当前状态</span>
          <select :id="fid('st-status')" v-model="stForm.status">
            <option v-for="(txt, val) in STATUS_TEXT" :key="val" :value="val">{{ txt }}</option>
          </select>
        </label>
        <div class="row2">
          <label class="field"><span>计划开始</span><input :id="fid('st-start')" type="date" v-model="stForm.planStart" :aria-invalid="dateError ? 'true' : undefined" /></label>
          <label class="field"><span>计划截止</span><input :id="fid('st-end')" type="date" v-model="stForm.planEnd" :aria-invalid="dateError ? 'true' : undefined" /></label>
        </div>
        <div class="controls" style="margin-bottom:8px">
          <button v-if="stage.planStart || stage.planEnd || stForm.planStart || stForm.planEnd" type="button" class="btn tiny ghost" data-stage-clear-schedule @click="clearSchedule">清除排期</button>
          <span v-if="stage.isEstimated" class="tag task doing">系统推算 · 修改日期并保存后转为确认值</span>
        </div>
        <div v-if="dateError" class="field-err" role="alert">{{ dateError }}</div>
      </div>
      <div class="dr-sect">
        <div class="tl-head">
          <span>工作项 <b>{{ tasks.length }}</b> · 完成 <b>{{ doneCount }}</b></span>
          <button type="button" class="btn tiny primary" :id="fid('btn-new-task')" @click="emit('new-task', stage.id)">新增工作项</button>
        </div>
        <div class="timeline">
          <div v-for="t in tasks" :key="t.id" class="tl-item" :class="t.status === 'done' ? 'done' : (taskAlertLabels(t, store.today).some(l => l.includes('逾期')) ? 'late' : 'normal')" :data-task="t.id" @click="emit('open-task', t.id)">
            <span class="tl-dot"></span>
            <div class="tl-body">
              <div class="tl-title"><button type="button" class="record-jump tl-open" @click.stop="emit('open-task', t.id)">{{ t.title }}</button></div>
              <div class="tl-sub">
                <span v-if="t.status === 'done'" class="tl-tick">✓ <span>{{ t.actualDate ? '实际完成 ' + fmtFull(t.actualDate) : '计划完成 ' + fmtFull(t.dueDate) }}</span></span>
                <span v-else class="tl-date">{{ t.dueDate ? '计划 ' + fmtFull(t.dueDate) : '未定日期' }}</span>
                <span v-if="taskScheduleText(t, store.today)" class="task-plan">{{ taskScheduleText(t, store.today) }}</span>
                <span v-for="al in taskAlertLabels(t, store.today)" :key="al" class="task-alert" :class="{ pending: al === '待补信息' }">{{ al }}</span>
                <span v-if="t.owner" class="tl-owner">{{ mdText(t.owner) }}</span>
              </div>
            </div>
          </div>
          <div v-if="!tasks.length" class="tl-empty">还没有工作项，点右上角新增</div>
        </div>
      </div>
    </div>

    <div v-else-if="!isEdit" class="dr-scroll">
      <div class="dr-head">
        <div><h3>{{ mdText(mod?.name) }}</h3><h2 :id="active ? 'ws-title' : undefined">新增阶段</h2></div>
        <button type="button" class="dr-x" aria-label="关闭" @click="emit('request-close')">×</button>
      </div>
      <div class="dr-sect" style="border-top:0;padding-top:0;margin-top:18px">
        <label class="field"><span>阶段类型</span>
          <select :id="fid('ns-type')" v-model="nsForm.type" @change="onNsTypeChange">
            <option v-for="d in STAGE_DEF" :key="d.key" :value="d.key">{{ d.name }}</option>
          </select>
        </label>
        <div class="field md-field" data-md-title>
          <label :for="fid('ns-name')">阶段名称</label>
          <textarea :id="fid('ns-name')" v-model="nsForm.name" class="rich-input md-content" rows="1" style="--editor-rows:1" placeholder="默认同类型名，可自定义" @input="nameTouched = true"></textarea>
        </div>
        <div class="row2">
          <label class="field"><span>计划开始 <b class="req">*</b></span><input :id="fid('ns-start')" type="date" v-model="nsForm.planStart" :aria-invalid="dateError ? 'true' : undefined" /></label>
          <label class="field"><span>计划截止 <b class="req">*</b></span><input :id="fid('ns-end')" type="date" v-model="nsForm.planEnd" :aria-invalid="dateError ? 'true' : undefined" /></label>
        </div>
        <div v-if="dateError" class="field-err" role="alert">{{ dateError }}</div>
        <label class="field"><span>状态</span>
          <select :id="fid('ns-status')" v-model="nsForm.status">
            <option v-for="(txt, val) in STATUS_TEXT" :key="val" :value="val">{{ txt }}</option>
          </select>
        </label>
      </div>
    </div>

    <footer v-if="isEdit ? stageDirty || saving : true" class="dr-footer controls">
      <template v-if="isEdit">
        <span class="small muted" style="margin-right:auto">{{ stageDirty ? '未保存' : '' }}</span>
        <button type="button" class="btn primary" :id="fid('st-save')" data-ws-save :disabled="saving" @click="save">保存阶段</button>
      </template>
      <template v-else>
        <span class="small muted" style="margin-right:auto" data-ws-dirty-text>{{ nsDirty ? '未保存' : '' }}</span>
        <button type="button" class="btn ghost" :id="fid('ns-cancel')" @click="emit('request-close')">取消</button>
        <button type="button" class="btn primary" :id="fid('ns-save')" data-ws-save :disabled="saving" @click="save">创建阶段</button>
      </template>
    </footer>
  </div>
</template>
