<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { UiBadge, UiButton, UiDialog, UiInput, UiSelect } from '../../components/ui';
import MeetingActionIcon from './MeetingActionIcon.vue';
import MinutesV2GovEditor from './MinutesV2GovEditor.vue';
import MinutesV2BehaviorView from './MinutesV2BehaviorView.vue';
import { base, clock, connection, type Meeting, type Turn } from './recorder';
import type { DraftV2, StatusV2, V2Scenario, V2Template } from './minutesV2';

const props = defineProps<{ meeting: Meeting; section: string; locked: boolean; label: (n: number) => string }>();
const emit = defineEmits<{ replay: [turn: Turn]; show: [] }>();
const request = connection();
const apiPath = `/${props.meeting.id}/minutes-v2`;

const info = ref<StatusV2>();
const error = ref('');
const checking = ref(true);
const submitting = ref(false);
const deriving = ref(false);
const activeId = ref<string>('');
const setupOpen = ref(true);
const externalOpen = ref(false);
const activeDirty = ref(false);
const dimHint = ref('');
const cancelling = ref(false);
const elapsedSec = ref(0);
const editorRef = ref<InstanceType<typeof MinutesV2GovEditor>>();

const form = reactive({
  template: 'official' as V2Template,
  scenario: 'general' as V2Scenario,
  tier: 'normal',
  topic: '', time: '', place: '', host: '', attendees: '',
  footer: { recorder: '', org: '', date: '' },
  targetSpeaker: 0 as number | string,
  speakerLabels: {} as Record<string, string>,
  mappingConfirmed: false,
  dimensions: [] as string[],
  minTurn: '10',
  fillerScope: 'both' as 'both' | 'cn' | 'en',
});

let timer = 0;
let elapsedTimer = 0;
let closed = false;
let pollRevision = 0;

function applyPreset() {
  const p = info.value?.preset;
  if (!p) return;
  const d = p.defaults;
  form.template = p.template;
  form.scenario = p.scenario;
  form.topic = d.topic; form.time = d.time; form.place = d.place; form.host = d.host; form.attendees = d.attendees;
  form.footer = { ...d.footer };
  form.targetSpeaker = d.target_speaker;
  form.speakerLabels = { ...d.speaker_labels };
  form.mappingConfirmed = false;
  form.dimensions = [];
  form.minTurn = String(d.min_turn);
  form.fillerScope = d.filler_scope;
  const firstAvailable = (info.value?.tiers || []).find(t => t.available);
  if (firstAvailable && !info.value?.tiers.some(t => t.key === form.tier && t.available)) form.tier = firstAvailable.key;
  dimHint.value = '';
}

async function refresh(initial = false) {
  window.clearTimeout(timer);
  const rev = ++pollRevision;
  try {
    const wasRunning = info.value?.job?.state === 'running';
    const data = await request<StatusV2>(apiPath);
    if (closed || rev !== pollRevision) return;
    info.value = data;
    if (initial) {
      applyPreset();
      activeId.value = data.active_id || data.drafts[0]?.id || '';
      setupOpen.value = !data.drafts.length;
    }
    if (data.job.state === 'running') {
      timer = window.setTimeout(() => refresh(false), 1600);
    } else if (wasRunning) {
      if (data.job.state === 'failed') {
        error.value = data.job.error || '生成失败，已保留上次结果。';
      } else {
        error.value = '';
        activeId.value = data.active_id || activeId.value;
        setupOpen.value = false;
      }
    }
  } catch (e) {
    if (rev === pollRevision) error.value = e instanceof Error ? e.message : '读取纪要状态失败';
  } finally {
    checking.value = false;
  }
}

watch(
  () => info.value?.job?.state === 'running' || submitting.value,
  (active) => {
    window.clearInterval(elapsedTimer);
    if (active) {
      const tick = () => {
        const start = Number(info.value?.job?.started_at || 0);
        elapsedSec.value = start ? Math.max(0, Math.floor(Date.now() / 1000 - start)) : elapsedSec.value;
      };
      tick();
      elapsedTimer = window.setInterval(tick, 1000);
    } else {
      cancelling.value = false;
    }
  },
  { immediate: true },
);

watch(() => [props.meeting.turns.length, props.meeting.turns.map(t => t.speaker).join(',')].join('|'), () => {
  if (info.value) void refresh(false);
});

const activeDraft = computed<DraftV2 | null>(() => {
  const drafts = info.value?.drafts || [];
  return drafts.find(d => d.id === activeId.value) || drafts[0] || null;
});
const activeIdModel = computed<string | number>({
  get: () => activeId.value || activeDraft.value?.id || '',
  set: (v) => {
    const target = String(v);
    if (activeDirty.value && editorRef.value) {
      void editorRef.value.save().then(() => {
        activeId.value = target;
        setupOpen.value = false;
      });
    } else {
      activeId.value = target;
      setupOpen.value = false;
    }
  },
});

const historyOptions = computed(() => {
  const list = info.value?.drafts || [];
  return list.map((d, i) => ({ value: d.id, label: draftLabel(d, list.length - i) }));
});
function draftLabel(d: DraftV2, ordinal: number): string {
  const time = d.generated ? new Date(d.generated).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
  return `${ordinal} · ${d.template_label}${d.template !== 'behavior' ? ' · ' + d.scenario_label : ''} · ${time}`;
}

const templateOptions = computed(() => (info.value?.templates || []).map(t => ({ value: t.key, label: t.label })));
const scenarioOptions = computed(() => (info.value?.scenarios || []).map(s => ({ value: s.key, label: s.label })));
const tierOptions = computed(() => (info.value?.tiers || []).map(t => ({
  value: t.key, label: t.available ? `${t.label}（${t.model}）` : `${t.label}（不可用）`, disabled: !t.available,
})));
const speakerOptions = computed(() => (info.value?.speaker_options || []).map(s => ({ value: s.value, label: s.label })));
const targetSpeakerModel = computed<string | number>({
  get: () => form.targetSpeaker,
  set: v => { form.targetSpeaker = Number(v); form.mappingConfirmed = false; },
});
const fillerOptions = [
  { value: 'both', label: '中英基础词表' },
  { value: 'cn', label: '仅中文词表' },
  { value: 'en', label: '仅英文词表' },
];

const currentTier = computed(() => (info.value?.tiers || []).find(t => t.key === form.tier));
const running = computed(() => submitting.value || info.value?.job?.state === 'running');
const showSetup = computed(() => setupOpen.value || !(info.value?.drafts.length));
const presetReason = computed(() => info.value?.preset?.reason || '');

const canGenerateReason = computed(() => {
  if (running.value) return '';
  if (currentTier.value && !currentTier.value.available) return currentTier.value.hint || '所选模型档位不可用';
  if (form.template === 'behavior' && !form.mappingConfirmed) return '请先勾选「已确认说话人映射关系无误」';
  return '';
});
const canGenerate = computed(() => !running.value && !canGenerateReason.value);

function toggleDim(name: string, checked: boolean) {
  const idx = form.dimensions.indexOf(name);
  if (!checked) {
    if (idx >= 0) form.dimensions.splice(idx, 1);
    dimHint.value = '';
    return;
  }
  if (idx >= 0) return;
  if (form.dimensions.length >= 3) {
    dimHint.value = '最多同时选择 3 个分析维度';
    return;
  }
  dimHint.value = '';
  form.dimensions.push(name);
}

function onRailClick() {
  if (props.locked) return;
  emit('show');
  if (!info.value?.drafts.length) setupOpen.value = true;
  requestAnimationFrame(() => {
    document.querySelector('[data-testid="minutes-v2-panel"]')?.scrollIntoView({ block: 'start', behavior: 'smooth' });
  });
}

function regenerateFromDraft(draft: DraftV2) {
  form.template = draft.template;
  form.scenario = draft.scenario;
  if (draft.behavior_meta) {
    form.targetSpeaker = draft.behavior_meta.target_speaker;
    form.speakerLabels = { ...draft.behavior_meta.speaker_labels };
    form.mappingConfirmed = false;
    form.dimensions = [...(draft.behavior_meta.dimensions || [])];
  } else if (draft.content) {
    form.topic = draft.content.topic;
    form.time = draft.content.time;
    form.place = draft.content.place;
    form.host = draft.content.host;
    form.attendees = draft.content.attendees.join('、');
    form.footer = { ...(draft.footer || { recorder: '', org: '', date: '' }) };
  }
  const t = (info.value?.tiers || []).find(x => x.key === draft.tier);
  if (t?.available) form.tier = t.key;
  setupOpen.value = true;
}

async function cancelJob() {
  if (cancelling.value) return;
  cancelling.value = true;
  try {
    await request(`${apiPath}/cancel`, {});
    await refresh(false);
  } catch (e) {
    error.value = e instanceof Error ? e.message : '取消失败，请稍后重试';
    cancelling.value = false;
  }
}

function dismissError() {
  error.value = '';
  if (info.value?.job?.state === 'failed') info.value.job = { state: 'idle' };
}

async function doGenerate(allowExternal: boolean) {
  externalOpen.value = false;
  if (!canGenerate.value) return;
  error.value = '';
  if (info.value) info.value.job = { state: 'idle' };
  submitting.value = true;
  try {
    const overrides = form.template !== 'behavior' ? {
      topic: form.topic.trim(), time: form.time.trim(), place: form.place.trim(), host: form.host.trim(),
      attendees: form.attendees.trim(), footer: { ...form.footer },
    } : {};
    const behavior = form.template === 'behavior' ? {
      target_speaker: Number(form.targetSpeaker),
      speaker_labels: { ...form.speakerLabels },
      confirmed_mapping: form.mappingConfirmed,
      dimensions: [...form.dimensions],
      min_turn: Number(form.minTurn) || 10,
      filler_scope: form.fillerScope,
    } : undefined;
    await request(`${apiPath}/generate`, {
      template: form.template, scenario: form.scenario, tier: form.tier,
      model: currentTier.value?.model || '', target: currentTier.value?.target || '',
      allow_external: allowExternal, overrides, ...(behavior ? { behavior } : {}),
    });
    await refresh(false);
  } catch (e) {
    error.value = e instanceof Error ? e.message : '提交生成失败，请重试';
  } finally {
    submitting.value = false;
  }
}

async function setReviewed(draft: DraftV2 | null, reviewed: boolean) {
  if (!draft) return;
  try {
    const r = await request<{ draft: DraftV2 }>(`${apiPath}/${draft.id}/save`, { base_revision: draft.revision, reviewed });
    onDraftSaved(r.draft);
  } catch (e) {
    error.value = e instanceof Error ? e.message : '复核状态保存失败';
  }
}

function onDraftSaved(draft: DraftV2) {
  if (!info.value) return;
  const idx = info.value.drafts.findIndex(d => d.id === draft.id);
  if (idx >= 0) info.value.drafts[idx] = draft;
  activeDirty.value = false;
}

function triggerDownload(url: string) {
  const a = document.createElement('a');
  a.href = url;
  a.download = '';
  a.rel = 'noopener';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function download(fmt: string) {
  if (!activeDraft.value) return;
  error.value = '';
  try {
    if (editorRef.value?.isDirty()) {
      const saved = await editorRef.value.save();
      if (!saved) {
        error.value = '修改保存失败，未导出旧版本。请先处理保存错误。';
        return;
      }
    }
    triggerDownload(`${base}/${props.meeting.id}/minutes-v2/${activeDraft.value.id}/export/${fmt}`);
  } catch (e) {
    error.value = e instanceof Error ? e.message : '导出失败';
  }
}

async function deriveOfficial() {
  if (!activeDraft.value || deriving.value) return;
  deriving.value = true;
  error.value = '';
  try {
    if (editorRef.value?.isDirty()) {
      const saved = await editorRef.value.save();
      if (!saved) return;
    }
    const res = await request<{ draft: DraftV2 }>(`${apiPath}/${activeDraft.value.id}/derive`, { footer: null });
    await refresh(false);
    activeId.value = res.draft.id;
    setupOpen.value = false;
  } catch (e) {
    error.value = e instanceof Error ? e.message : '由速览卡生成公文纪要失败';
  } finally {
    deriving.value = false;
  }
}

function isPlayable(): boolean {
  return Boolean(props.meeting.length && (!props.meeting.audio_state || props.meeting.audio_state === 'available'));
}

onMounted(() => refresh(true));
onBeforeUnmount(() => { closed = true; pollRevision++; window.clearTimeout(timer); window.clearInterval(elapsedTimer); });
</script>

<template>
  <Teleport defer to="#meeting-analysis-tools">
    <UiButton variant="secondary" :disabled="locked || !meeting.turns.length" @click="onRailClick">
      <MeetingActionIcon name="analysis"/>会议纪要
    </UiButton>
  </Teleport>

  <section v-show="section === 'minutes'" class="insights mv2-root" aria-label="会议纪要" data-testid="minutes-v2-panel">
    <div class="actions insights-head">
      <h2>会议纪要 <span class="mv2-v">v2</span></h2>
      <div class="mv2-head-tools">
        <UiSelect v-if="info?.drafts.length" v-model="activeIdModel" label="历史稿" :options="historyOptions" class="mv2-history-select" />
        <UiButton v-if="info?.drafts.length" size="sm" variant="secondary" @click="setupOpen = !setupOpen">
          {{ setupOpen ? '收起新建面板' : '新建 / 换范本' }}
        </UiButton>
      </div>
    </div>

    <p v-if="checking" role="status">正在读取会议纪要…</p>

    <div v-if="running" class="mv2-running" role="status" aria-busy="true" data-testid="mv2-running">
      <div class="mv2-running-top">
        <strong>{{ info?.job?.stage || '正在生成会议纪要' }}（第 {{ info?.job?.part || 1 }} / {{ info?.job?.total || 1 }} 步）</strong>
        <UiButton size="sm" variant="secondary" :disabled="cancelling" data-testid="mv2-cancel-btn" @click="cancelJob">{{ cancelling ? '正在取消…' : '取消生成' }}</UiButton>
      </div>
      <small>已用时约 {{ elapsedSec }} 秒。本地模型抽取与合并均不设 75 秒硬掐断；长会议合并约需 30–90 秒，取消会立即断开模型调用并保留历史稿。</small>
    </div>

    <p v-if="!running && info?.job?.notice" class="mv2-job-notice" role="status">{{ info.job.notice }}</p>

    <div v-if="error" role="alert" class="mv2-error">
      <span>{{ error }}</span>
      <UiButton size="sm" variant="secondary" @click="dismissError">知道了</UiButton>
    </div>

    <!-- Generation setup -->
    <section v-if="showSetup && info" class="mv2-setup" aria-label="生成设置">
      <div class="mv2-setup-grid">
        <UiSelect v-model="form.template" label="纪要范本" :options="templateOptions" />
        <UiSelect v-if="form.template !== 'behavior'" v-model="form.scenario" label="会议场景" :options="scenarioOptions" />
        <UiSelect v-model="form.tier" label="模型档位" :options="tierOptions" />
      </div>
      <div class="mv2-setup-meta">
        <small>系统已按会议内容预选：{{ presetReason }}；可直接改选。</small>
        <UiButton v-if="presetReason" size="sm" variant="ghost" @click="applyPreset">恢复系统预选</UiButton>
      </div>

      <template v-if="form.template !== 'behavior'">
        <div class="mv2-strict-row">
          <label class="mv2-strict-label" title="方案 B 全量预分类预留位置，当前未启用">
            <input type="checkbox" disabled data-testid="mv2-strict-filter">
            <span>严格过滤无关内容（方案 B 全量预分类，开关位置已预留）</span>
          </label>
          <small class="mv2-hint">当前默认启用方案 A 同步过滤会前设备调试与纯闲聊，不加模型调用；方案 B 两阶段过滤后续接入。</small>
        </div>
        <div class="mv2-setup-grid">
          <UiInput v-model="form.topic" label="会议主题" />
          <UiInput v-model="form.time" label="会议时间" />
          <UiInput v-model="form.place" label="会议地点（留空自动提取）" />
          <UiInput v-model="form.host" label="主持人（留空自动提取）" />
          <UiInput v-model="form.attendees" class="mv2-span-2" label="参会人员（顿号分隔）" />
        </div>
        <p v-if="info.preset.defaults.import_time_note" class="mv2-note-warn">
          {{ info.preset.defaults.import_time_note }}，请核对填写实际召开时间；未填时按规则标【待核：时间】。
        </p>
        <details class="mv2-footer-details">
          <summary>落款信息（记录人 / 单位名称 / 成文日期，可后补）</summary>
          <div class="mv2-setup-grid three">
            <UiInput v-model="form.footer.recorder" label="记录人" />
            <UiInput v-model="form.footer.org" label="单位名称" />
            <UiInput v-model="form.footer.date" label="成文日期" />
          </div>
        </details>
      </template>

      <template v-else>
        <div class="mv2-setup-grid">
          <UiSelect v-model="targetSpeakerModel" label="分析对象（本人）" :options="speakerOptions" />
          <UiSelect v-model="form.fillerScope" label="填充词词表口径" :options="fillerOptions" />
          <UiInput v-model="form.minTurn" type="number" label="实质发言最短字数（打断阈值参数）" />
        </div>
        <fieldset class="mv2-dims">
          <legend>分析维度（选填 1–3 项，不选则按指标偏离自动选择）</legend>
          <label v-for="d in info.dimensions" :key="d" class="mv2-chip" :class="{ checked: form.dimensions.includes(d) }">
            <input type="checkbox" :value="d" :checked="form.dimensions.includes(d)" @change="e => toggleDim(d, (e.target as HTMLInputElement).checked)">
            <span>{{ d }}</span>
          </label>
        </fieldset>
        <p v-if="dimHint" class="mv2-note-warn">{{ dimHint }}</p>

        <div class="mv2-map-box">
          <h4>说话人映射表（确认后才能统计）</h4>
          <p class="mv2-hint">按本场实际身份核对姓名或代号；修改任何名字会要求重新确认。</p>
          <div class="mv2-map-grid">
            <label v-for="s in speakerOptions" :key="s.value" class="mv2-map-row">
              <span>说话人 {{ s.value }}</span>
              <input
                v-model="form.speakerLabels[String(s.value)]"
                class="mv2-map-input"
                :aria-label="`说话人 ${s.value} 映射名称`"
                @input="form.mappingConfirmed = false"
              >
            </label>
          </div>
          <label class="mv2-confirm-label">
            <input v-model="form.mappingConfirmed" type="checkbox" data-testid="mv2-confirm-mapping">
            <span>已确认以上说话人映射关系无误</span>
          </label>
        </div>
        <small class="mv2-hint">本场单场分析按规则标注「证据强度：低（仅作线索）」，不含跨场趋势章节；统计数值在本地计算，报告导出默认脱敏。</small>
      </template>

      <p v-if="currentTier?.external" class="mv2-ext-note">
        高级总结（{{ currentTier.model }}）会将发言文本发送至外部接口并计费。点击「同意外发并生成」即视为本次明确同意外发。
      </p>

      <div class="mv2-gen-bar">
        <UiButton
          v-if="!currentTier?.external"
          :disabled="!canGenerate || locked"
          :loading="submitting"
          data-testid="mv2-generate-btn"
          @click="doGenerate(false)"
        >{{ info.drafts.length ? '生成新稿（保留历史稿）' : '开始生成' }}</UiButton>
        <UiButton
          v-else
          :disabled="!canGenerate || locked"
          data-testid="mv2-external-btn"
          @click="externalOpen = true"
        >同意外发并生成</UiButton>
        <small v-if="canGenerateReason" class="mv2-hint">{{ canGenerateReason }}</small>
      </div>
    </section>

    <!-- Active draft -->
    <template v-if="activeDraft && !showSetup">
      <div class="mv2-draft-meta">
        <div class="mv2-meta-left">
          <UiBadge variant="primary">{{ activeDraft.template_label }}</UiBadge>
          <UiBadge v-if="activeDraft.template !== 'behavior'" variant="neutral">{{ activeDraft.scenario_label }}</UiBadge>
          <UiBadge v-if="activeDraft.provenance?.method?.includes('派生')" variant="ok">速览卡直接派生</UiBadge>
          <small>{{ activeDraft.tier === 'advanced' ? '高级总结' : '普通总结' }} · {{ activeDraft.model }} · {{ new Date(activeDraft.generated).toLocaleString('zh-CN') }}</small>
        </div>
        <UiButton v-if="activeDraft.stale" size="sm" variant="secondary" @click="regenerateFromDraft(activeDraft)">按当前发言重新生成</UiButton>
      </div>

      <div v-if="activeDraft.stale" class="mv2-stale-note" role="status">
        本场发言或说话人归属已变更。本历史稿保留旧版内容未删除，仅供核对，不应当作当前纪要直接下发。
      </div>

      <div v-if="activeDraft.template !== 'behavior'" class="mv2-quality" data-testid="mv2-quality">
        <div class="mv2-quality-line">
          <UiBadge :variant="activeDraft.quality.verdict === 'PASS' ? 'ok' : 'warn'">
            {{ activeDraft.quality.placeholder_count ? `${activeDraft.quality.placeholder_count} 处待核 · 待复核底稿` : activeDraft.quality.verdict === 'PASS' ? '要素齐全 · 无待核占位' : '底稿需复核' }}
          </UiBadge>
          <small>{{ activeDraft.quality.note }}</small>
          <label class="mv2-reviewed-label">
            <input
              type="checkbox"
              :checked="activeDraft.reviewed"
              @change="e => setReviewed(activeDraft, (e.target as HTMLInputElement).checked)"
            >
            <span>已人工复核</span>
          </label>
        </div>
        <details v-if="activeDraft.quality.warnings.length || activeDraft.quality.issues.length" class="mv2-quality-details">
          <summary>质检明细（{{ activeDraft.quality.warnings.length + activeDraft.quality.issues.length }} 条）</summary>
          <ul>
            <li v-for="(w, i) in activeDraft.quality.warnings" :key="'w' + i">{{ w }}</li>
            <li v-for="(w, i) in activeDraft.quality.issues" :key="'i' + i" class="mv2-issue">{{ w }}</li>
          </ul>
        </details>
        <small v-if="activeDraft.provenance?.note" class="mv2-hint">{{ activeDraft.provenance.note }}</small>
      </div>

      <div class="mv2-export-bar" aria-label="纪要导出与派生">
        <template v-if="activeDraft.template === 'official'">
          <UiButton size="sm" variant="secondary" data-testid="mv2-export-docx" @click="download('docx')">导出公文 Word</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('md')">导出 Markdown</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('json')">字段 JSON</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('todo-csv')">督办表 CSV</UiButton>
        </template>
        <template v-else-if="activeDraft.template === 'quick_card'">
          <UiButton size="sm" variant="secondary" @click="download('md')">导出速览卡 MD</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('json')">字段 JSON</UiButton>
          <UiButton size="sm" :loading="deriving" :disabled="deriving || running || locked" data-testid="mv2-derive-btn" @click="deriveOfficial">按此速览卡生成公文纪要</UiButton>
        </template>
        <template v-else>
          <UiButton size="sm" variant="secondary" data-testid="mv2-export-behavior-md" @click="download('md')">导出脱敏报告 (.md)</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('html')">HTML 版</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('stats-json')">stats.json</UiButton>
          <UiButton size="sm" variant="secondary" @click="download('mapping-json')">脱敏映射表</UiButton>
        </template>
        <small v-if="activeDirty" class="mv2-hint">有未保存修改，导出或派生前会自动保存</small>
      </div>

      <details v-if="activeDraft.template !== 'behavior'" class="mv2-offtopic" data-testid="mv2-offtopic-panel">
        <summary>已排除的会前会后无关发言（{{ (activeDraft.off_topic_ids || []).length }} 段）</summary>
        <p v-if="activeDraft.provenance?.off_topic_rescued" class="mv2-hint">
          另有 {{ activeDraft.provenance.off_topic_rescued }} 段被模型建议排除、但因含拍板或期限信号被程序自动保留，未列入剔除名单。
        </p>
        <p v-if="!(activeDraft.off_topic_ids || []).length" class="mv2-hint">未判定出需排除的无关发言；原始转写始终保持完整。</p>
        <ul v-else class="mv2-offtopic-list">
          <li v-for="id in activeDraft.off_topic_ids || []" :key="'ot' + id">
            <template v-if="meeting.turns[id - 1]">
              <div class="mv2-offtopic-head">
                <small>第 {{ id }} 段 · {{ clock(meeting.turns[id - 1].start) }} · {{ label(meeting.turns[id - 1].speaker) }}</small>
                <UiButton size="sm" variant="ghost" @click="emit('replay', meeting.turns[id - 1])">回听</UiButton>
              </div>
              <p>{{ meeting.turns[id - 1].text }}</p>
            </template>
          </li>
        </ul>
      </details>

      <MinutesV2GovEditor
        v-if="activeDraft.template !== 'behavior'"
        :key="activeDraft.id"
        ref="editorRef"
        :meeting-id="meeting.id"
        :draft="activeDraft"
        :turns="meeting.turns"
        :label="label"
        @saved="onDraftSaved"
        @dirty="v => activeDirty = v"
        @replay="t => emit('replay', t)"
      />
      <MinutesV2BehaviorView
        v-else
        :key="activeDraft.id"
        :draft="activeDraft"
        :turns="meeting.turns"
        :can-replay="isPlayable()"
        @replay="t => emit('replay', t)"
      />
    </template>

    <UiDialog :open="externalOpen" title="同意外发并生成？" size="sm" @update:open="v => externalOpen = v" @cancel="externalOpen = false">
      <p class="mv2-dialog-text">发言原文（含匿名说话人编号）将发送至 DeepSeek 官方接口并产生费用，是否同意外发并生成？</p>
      <template #footer>
        <UiButton variant="secondary" @click="externalOpen = false">取消</UiButton>
        <UiButton data-testid="mv2-confirm-external" :disabled="submitting" @click="doGenerate(true)">同意外发并生成</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.mv2-root { min-width: 0; padding-top: var(--space-8); display: grid; gap: var(--space-5); grid-template-columns: minmax(0, 1fr); overflow-wrap: anywhere; }
.actions { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
h2 { margin: 0; font-size: var(--fs-lg); display: flex; align-items: center; gap: var(--space-2); }
.mv2-v { font-size: var(--fs-sm); color: var(--primary); background: var(--accent-soft); border-radius: var(--radius-pill); padding: 0 8px; line-height: 1.8; }
.insights-head { justify-content: space-between; }
.mv2-head-tools { display: flex; align-items: flex-end; flex-wrap: wrap; gap: var(--space-3); min-width: 0; }
.mv2-history-select { width: 280px; max-width: 100%; min-width: 180px; }

.mv2-setup { border: 1px solid var(--line); border-radius: var(--radius-card); padding: var(--space-5); background: var(--bg); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-4); min-width: 0; }
.mv2-setup-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3); align-items: end; }
.mv2-setup-grid.three { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.mv2-span-2 { grid-column: span 2; }
.mv2-setup-meta { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2); }
.mv2-setup-meta small { color: var(--secondary); font-size: var(--fs-sm); }
.mv2-footer-details summary { cursor: pointer; font-size: var(--fs-sm); color: var(--secondary); }
.mv2-footer-details .mv2-setup-grid { margin-top: var(--space-3); }
.mv2-note-warn { margin: 0; color: var(--warn); font-size: var(--fs-sm); }
.mv2-ext-note { margin: 0; font-size: var(--fs-sm); color: var(--secondary); background: var(--surface); padding: var(--space-3); border-radius: var(--radius-sm); }
.mv2-gen-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }

.mv2-dims { border: 1px solid var(--line); border-radius: var(--radius-sm); padding: var(--space-3); display: flex; flex-wrap: wrap; gap: var(--space-2); }
.mv2-dims legend { font-size: var(--fs-sm); color: var(--secondary); padding: 0 var(--space-2); }
.mv2-chip { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--line); border-radius: var(--radius-pill); padding: 3px 10px; cursor: pointer; font-size: var(--fs-sm); background: var(--surface); }
.mv2-chip.checked { border-color: var(--primary); color: var(--primary); background: var(--accent-soft); }
.mv2-chip input { cursor: pointer; }

.mv2-map-box { border: 1px solid var(--line); border-radius: var(--radius-sm); padding: var(--space-4); background: var(--surface); display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-3); min-width: 0; }
.mv2-map-box h4 { margin: 0; font-size: var(--fs-md); }
.mv2-map-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-3); }
.mv2-map-row { display: grid; grid-template-columns: 90px minmax(0, 1fr); align-items: center; gap: var(--space-2); font-size: var(--fs-sm); }
.mv2-map-input { width: 100%; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--surface); color: var(--text); padding: 6px 8px; font-size: var(--fs-sm); min-height: 32px; }
.mv2-map-input:focus { outline: 2px solid var(--primary); outline-offset: 1px; }
.mv2-confirm-label { display: flex; align-items: center; gap: var(--space-2); cursor: pointer; font-size: var(--fs-sm); font-weight: 600; }
.mv2-confirm-label input { cursor: pointer; }
.mv2-hint { color: var(--secondary); font-size: var(--fs-sm); line-height: 1.5; }

.mv2-running { border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-4); background: var(--accent-soft); display: grid; gap: var(--space-1); }
.mv2-running small { color: var(--secondary); }
.mv2-running-top { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.mv2-job-notice { margin: 0; padding: var(--space-3) var(--space-4); background: var(--bg); border-radius: var(--radius-md); font-size: var(--fs-sm); color: var(--secondary); }
.mv2-error { color: var(--danger); display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); font-size: var(--fs-sm); }

.mv2-draft-meta { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-3); }
.mv2-meta-left { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.mv2-meta-left small { color: var(--secondary); font-size: var(--fs-sm); }
.mv2-stale-note { border-left: 3px solid var(--warn); background: var(--bg); padding: var(--space-3) var(--space-4); font-size: var(--fs-sm); line-height: 1.6; }

.mv2-quality { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-2); border: 1px solid var(--line); border-radius: var(--radius-sm); padding: var(--space-3) var(--space-4); background: var(--surface); }
.mv2-quality-line { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
.mv2-quality-line small { color: var(--secondary); font-size: var(--fs-sm); flex: 1; min-width: 200px; }
.mv2-reviewed-label { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-sm); cursor: pointer; white-space: nowrap; }
.mv2-reviewed-label input { cursor: pointer; }
.mv2-quality-details summary { cursor: pointer; font-size: var(--fs-sm); color: var(--primary); }
.mv2-quality-details ul { margin: var(--space-2) 0 0; padding-left: 20px; font-size: var(--fs-sm); line-height: 1.6; color: var(--secondary); }
.mv2-issue { color: var(--danger); }

.mv2-export-bar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-2); }
.mv2-dialog-text { margin: 0; font-size: var(--fs-md); line-height: 1.6; }
.mv2-strict-row { display: grid; gap: var(--space-1); padding: var(--space-2) var(--space-3); border: 1px dashed var(--line); border-radius: var(--radius-sm); background: var(--surface); }
.mv2-strict-label { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--secondary); cursor: not-allowed; }
.mv2-offtopic { border: 1px solid var(--line); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); background: var(--bg); }
.mv2-offtopic summary { cursor: pointer; font-size: var(--fs-sm); font-weight: 600; color: var(--secondary); }
.mv2-offtopic-list { list-style: none; margin: var(--space-3) 0 0; padding: 0; display: grid; gap: var(--space-2); }
.mv2-offtopic-list li { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); padding: var(--space-2) var(--space-3); }
.mv2-offtopic-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); }
.mv2-offtopic-head small { color: var(--secondary); font-size: var(--fs-sm); }
.mv2-offtopic-list p { margin: 2px 0 0; font-size: var(--fs-sm); line-height: 1.6; color: var(--secondary); }

@media (max-width: 800px) {
  .mv2-setup-grid, .mv2-setup-grid.three, .mv2-map-grid { grid-template-columns: minmax(0, 1fr); }
  .mv2-span-2 { grid-column: auto; }
  .mv2-history-select { width: 100%; }
}
</style>
