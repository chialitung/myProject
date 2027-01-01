<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { UiButton, UiDialog, UiSelect } from '../../components/ui';
import { hasOpenDrawerOrModal } from '../../components/ui/shared';
import MeetingActionIcon from './MeetingActionIcon.vue';
import MeetingAnalysisConfirm, { type SummaryTierOption } from './MeetingAnalysisConfirm.vue';
import { base, clock, connection, type Meeting, type Turn } from './recorder';
import { endAiBusy, startAiBusy, updateAiBusy } from '../../composables/aiBusyOverlay';

type Claim = {
  category: string; speaker: number; kind: '明确表达' | 'AI推断';
  text: string; reason: string; refs: number[];
};
type Analysis = {
  items: Claim[]; model: string; generated: string; rejected: number; parts: number;
  tier?: string; version?: string;
};
type Strain = { triggered: boolean; reasons: string[] };
type Status = {
  model: string; target: string; external: boolean;
  tiers?: SummaryTierOption[]; strain?: Strain;
  state: 'running' | 'idle' | 'failed'; part?: number; total?: number;
  error?: string; result?: Analysis | null;
};
const props = defineProps<{ meeting: Meeting; section: string; locked: boolean; label: (n: number) => string }>();
const emit = defineEmits<{ replay: [turn: Turn]; status: []; show: [] }>();
const request = connection();
const path = '/' + props.meeting.id + '/analysis';
const info = ref<Status>();
const error = ref('');
const submitting = ref(false);
const current = ref(0);
const checking = ref(true);
const tier = ref('');
const result = computed(() => info.value?.result);
const running = computed(() => submitting.value || info.value?.state === 'running');
const options = computed(() => [
  ...[...new Set(props.meeting.turns.map(t => t.speaker).filter(Boolean))]
    .sort((a,b) => a-b).map(value => ({ value, label: props.label(value) })),
]);
const personal = computed(() => props.section === 'people');
const speaker = computed(() => personal.value ? current.value : 0);
const strainOpen = ref(false);
const dismissedGenerated = ref(readDismissed());
const advancedOption = computed(() => info.value?.tiers?.find(t => t.key === 'advanced'));
const railTierOptions = computed(() => (info.value?.tiers || []).map(t => ({
  value: t.key,
  label: t.available ? t.label : `${t.label}（不可用）`,
  disabled: !t.available,
})));
let pendingNormalGenerated: string | null | undefined;
function dismissKey() { return 'tm2-meeting-strain-dismissed:' + props.meeting.id; }
function readDismissed(): string {
  try { return window.sessionStorage.getItem('tm2-meeting-strain-dismissed:' + props.meeting.id) || ''; }
  catch { return ''; }
}
function markDismissed(generated?: string) {
  const key = generated || '';
  dismissedGenerated.value = key;
  try { if (key) window.sessionStorage.setItem(dismissKey(), key); } catch { /* ignore */ }
}
const showStrainNotice = computed(() => {
  const res = result.value;
  return !!res && res.tier !== 'advanced' && !!info.value?.strain?.triggered
    && (info.value?.strain?.reasons?.length || 0) > 0;
});
watch(options, rows => {
  if (!rows.some(row => row.value === current.value)) current.value = rows[0]?.value || 0;
}, { immediate:true });
const sections = computed(() => (personal.value
  ? ['观点','态度','要求','目的'] : ['议题','决议','行动项','分歧','待确认']
).map(category => ({
  category, claims: result.value?.items.filter(c => c.speaker === speaker.value && c.category === category) || [],
})));
let timer = 0;
let closed = false;
let version = 0;
function maybeOpenStrain(generated: string) {
  const strain = info.value?.strain;
  const res = info.value?.result;
  if (!strain?.triggered || !strain.reasons.length || !res || res.tier === 'advanced') return;
  if (res.generated !== generated || props.locked) return;
  if (dismissedGenerated.value === generated) return;
  const adv = advancedOption.value;
  if (!adv || !adv.available) return;
  void nextTick(() => {
    if (!hasOpenDrawerOrModal()) strainOpen.value = true;
  });
}
function closeStrainSuggestion() {
  markDismissed(result.value?.generated);
  strainOpen.value = false;
}
const strainNoticeBtn = ref<InstanceType<typeof UiButton>>();
function onStrainOpenUpdate(value: boolean) {
  if (!value) closeStrainSuggestion();
}
function onStrainClosed() {
  nextTick(() => {
    if (document.activeElement === document.body && strainNoticeBtn.value) {
      const el = (strainNoticeBtn.value as unknown as { $el?: HTMLElement }).$el;
      el?.focus?.();
    }
  });
}
async function refresh() {
  const revision = ++version;
  window.clearTimeout(timer);
  try {
    const status = await request<Status>(path);
    if (closed || version !== revision) return;
    const wasRunning = info.value?.state === 'running';
    if (info.value?.state !== status.state && (info.value || status.state==='running')) emit('status');
    info.value = status;
    if (status.tiers?.length && !status.tiers.some(t => t.key === tier.value)) {
      const fromResult = status.result?.tier;
      tier.value = status.tiers.find(t => t.key === fromResult)?.key
        || status.tiers.find(t => t.available)?.key
        || status.tiers[0].key;
    }
    error.value = status.error || '';
    if (status.state !== 'running') {
      if (pendingNormalGenerated !== undefined) {
        const before = pendingNormalGenerated;
        pendingNormalGenerated = undefined;
        if (status.state !== 'failed' && status.result && status.result.generated !== before) {
          maybeOpenStrain(status.result.generated);
        }
      } else if (wasRunning && status.result && status.state !== 'failed') {
        maybeOpenStrain(status.result.generated);
      }
    }
    if (status.state === 'running') timer = window.setTimeout(refresh, 1600);
  } catch (e) {
    if (version === revision) error.value = e instanceof Error ? e.message : '读取分析状态失败';
  } finally { checking.value = false; }
}
async function submitChosen(chosen: SummaryTierOption, externalFallback = false) {
  if (info.value?.tiers?.length) {
    await request(path, {
      allow_external: chosen.external, model: chosen.model, target: chosen.target, tier: chosen.key,
    });
  } else if (info.value) {
    await request(path, {
      allow_external: externalFallback, model: info.value.model, target: info.value.target,
    });
  }
  await refresh();
}
async function generate() {
  if (!info.value || props.locked || running.value) return;
  if (props.section === 'transcript') emit('show');
  error.value = '';
  submitting.value = true;
  try {
    const chosen = info.value.tiers?.length
      ? info.value.tiers.find(t => t.key === tier.value)
        || info.value.tiers.find(t => t.available)
        || info.value.tiers[0]
      : undefined;
    if (chosen && !chosen.available) {
      error.value = chosen.hint || '当前总结档位不可用';
      return;
    }
    pendingNormalGenerated = chosen
      ? chosen.key === 'normal' ? (result.value?.generated ?? null) : undefined
      : (result.value?.generated ?? null);
    await submitChosen(chosen || { key: '', model: info.value.model, target: info.value.target, external: info.value.external, label: '', available: true, hint: '' }, info.value.external);
  } catch (e) {
    pendingNormalGenerated = undefined;
    error.value = e instanceof Error ? e.message : '提交失败，请重试';
  } finally { submitting.value = false; }
}
async function useAdvancedSummary() {
  const adv = advancedOption.value;
  if (!info.value || props.locked || running.value) return;
  if (!adv || !adv.available) {
    closeStrainSuggestion();
    error.value = adv?.hint || '高级总结当前不可用';
    return;
  }
  pendingNormalGenerated = undefined;
  closeStrainSuggestion();
  tier.value = adv.key;
  if (props.section === 'transcript') emit('show');
  error.value = '';
  submitting.value = true;
  try {
    await submitChosen(adv);
  } catch (e) {
    error.value = e instanceof Error ? e.message : '高级总结提交失败，请重试';
  } finally { submitting.value = false; }
}
watch(() => props.meeting.turns.map(t => t.speaker).join(','), () => {
  if (info.value) info.value.result = null;
  void refresh();
});
let analysisBusyToken: symbol | null = null;
function clearAnalysisBusy() {
  if (analysisBusyToken !== null) {
    endAiBusy(analysisBusyToken);
    analysisBusyToken = null;
  }
}
watch([running, () => info.value?.part, () => info.value?.total, personal], ([active, part, total, isPersonal]) => {
  if (!active) {
    clearAnalysisBusy();
    return;
  }
  const detail = part && total ? `分析进度 第 ${part} / ${total} 步` : '正在提交并启动模型';
  const title = isPersonal ? '正在生成个人发言分析' : '正在生成会议分析';
  if (analysisBusyToken === null) {
    analysisBusyToken = startAiBusy({
      title,
      description: '模型正在理解发言内容并归纳结论，请勿重复提交或关闭页面',
      detail,
    });
  } else {
    updateAiBusy(analysisBusyToken, { title, detail });
  }
});
onMounted(refresh);
onBeforeUnmount(() => { closed = true; window.clearTimeout(timer); clearAnalysisBusy(); });
</script>

<template>
  <Teleport defer to="#meeting-analysis-tools">
    <MeetingAnalysisConfirm v-if="info && !running && !result" v-model:tier="tier" :tiers="info.tiers" :external="info.external" :disabled="locked" hide-tier-select @confirm="generate">
      <MeetingActionIcon name="analysis"/>
    </MeetingAnalysisConfirm>
    <UiButton v-else variant="secondary" :disabled="locked || checking" @click="emit('show')">
      <MeetingActionIcon name="analysis"/>{{ running ? '正在分析…' : '会议纪要与分析' }}
    </UiButton>
  </Teleport>
  <Teleport defer to="#meeting-tier-tools">
    <UiSelect v-if="info?.tiers?.length && !result && !running" v-model="tier" label="总结档位" :options="railTierOptions" :disabled="locked" class="rail-tier-select" />
  </Teleport>
  <UiDialog :open="strainOpen" title="建议使用高级总结" size="sm" @update:open="onStrainOpenUpdate" @cancel="closeStrainSuggestion" @close="onStrainClosed">
    <div class="strain-body" data-testid="meeting-strain-dialog">
      <p class="strain-summary" data-testid="meeting-strain-summary">普通总结可能有偏差</p>
    </div>
    <template #footer>
      <UiButton variant="secondary" :disabled="submitting" @click="closeStrainSuggestion">暂不升级</UiButton>
      <UiButton :disabled="submitting || !advancedOption?.available || locked" @click="useAdvancedSummary">同意外发用高级总结</UiButton>
    </template>
  </UiDialog>
  <section v-show="section!=='transcript'" class="insights" aria-label="会议分析">
    <div v-if="section!=='transcript'" class="actions insights-head">
      <h2>{{ personal ? '参会人分析' : '会议纪要' }}</h2>
      <div class="insights-tools">
        <a v-if="result" class="ui-btn ui-btn--secondary" :href="base+'/'+meeting.id+'/minutes'" download>导出纪要与分析</a>
        <div v-if="info && !running" :class="{ 'compact-analysis': !result }">
          <MeetingAnalysisConfirm v-model:tier="tier" :tiers="info.tiers" :repeat="!!result" :external="info.external" :disabled="locked" @confirm="generate"/>
        </div>
      </div>
    </div>
    <p v-if="!result && !running && info && !error" class="reason">{{ personal ? '生成后可按参会人查看观点、态度、要求和目的。' : '生成后可查看议题、决议、行动项和待确认事项。' }}</p>
    <div v-if="checking || running" role="status" aria-busy="true">
      {{ checking ? '正在读取分析状态…' : submitting ? '正在提交…' : '正在分析，第 '+info?.part+' / '+info?.total+' 段…' }}
      <span v-if="result">下方为上次保存的结果。</span>
    </div>
    <div v-if="error" role="alert" class="actions">
      {{ error }}{{ result ? ' 已保留上次结果。' : '' }}
      <UiButton variant="secondary" size="sm" @click="refresh">刷新状态</UiButton>
    </div>
    <small v-if="locked">请先完成说话人复核或保存编辑。</small>
    <small v-if="meeting.turns.some(t=>!t.speaker)">待确认发言可用于纪要，确认归属后才能纳入个人分析。</small>
    <template v-if="result">
      <div class="actions">
        <UiSelect v-if="personal && options.length" v-model="current" label="参会人" :options="options" />
        <small>{{ result.tier === 'advanced' ? '高级总结 · ' : result.tier === 'normal' ? '普通总结 · ' : '' }}{{ result.model }} · {{ new Date(result.generated).toLocaleString('zh-CN') }}</small>
      </div>
      <small v-if="result.rejected">已排除 {{ result.rejected }} 条未通过校验的结果。</small>
      <small v-if="result.parts>1">会议按时间分段整理，请核对后续发言是否修订早先结论。</small>
      <div v-if="showStrainNotice" class="strain-notice" role="status" data-testid="meeting-strain-notice">
        <small>普通总结可能有偏差</small>
        <UiButton v-if="advancedOption?.available" ref="strainNoticeBtn" size="sm" variant="secondary" :disabled="locked || running" @click="strainOpen = true">改用高级总结</UiButton>
        <small v-else>{{ advancedOption?.hint || '高级总结当前不可用' }}</small>
      </div>
      <small v-if="!meeting.finished">{{meeting.source==='import' ? '仅依据已转写部分。' : '仅依据中断前保存的发言。'}}</small>
      <div v-if="!personal || speaker" class="results">
        <section v-for="group in sections" :key="current+'-'+group.category" class="category">
          <h3>{{ group.category }}</h3>
          <small v-if="!group.claims.length">暂无充分依据</small>
          <div v-else>
            <div v-for="(claim,i) in group.claims" :key="i" class="claim">
              <p><b :class="{ inferred: claim.kind==='AI推断' }">{{ claim.kind }}</b>{{ claim.text }}</p>
              <p v-if="claim.reason" class="reason">推断理由　{{ claim.reason }}</p>
              <details>
                <summary>发言原文 · {{ claim.refs.length }} 段</summary>
                <blockquote v-for="id in claim.refs" :key="id">
                  <div class="actions">
                    <small>第 {{ id }} 段 · {{ clock(meeting.turns[id-1].start) }} · {{ label(meeting.turns[id-1].speaker) }}</small>
                    <UiButton v-if="meeting.length && (!meeting.audio_state || meeting.audio_state === 'available')" size="sm" variant="ghost" @click="$emit('replay',meeting.turns[id-1])">回听原话</UiButton>
                  </div>
                  {{ meeting.turns[id-1].text }}
                </blockquote>
              </details>
            </div>
          </div>
        </section>
      </div>
    </template>
  </section>
</template>

<style scoped>
.insights { min-width:0; padding-top:var(--space-8); display:grid; gap:var(--space-6); grid-template-columns:minmax(0,1fr); overflow-wrap:anywhere; }
.actions { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-3); }
h2 { margin:0; font-size:var(--fs-lg); }
.insights-head { justify-content:space-between; }
.insights-tools { display:flex; align-items:flex-end; flex-wrap:wrap; gap:var(--space-3); }
.insights-tools :deep(.tier-confirm) { flex-wrap:nowrap; align-items:flex-end; gap:var(--space-2); }
.insights-tools :deep(.tier-select) { width:132px; min-width:132px; }
.insights-tools :deep(.ui-popover-reference) { display:inline-flex; align-items:center; }
h3, p { font-size:var(--fs-md); margin:0; line-height:1.7; }
small, .reason { color:var(--secondary); font-size:var(--fs-sm); }
blockquote { background:var(--bg); padding:var(--space-3); margin:var(--space-2) 0; border-radius:var(--radius-sm); }

.category { border-top:1px solid var(--line); display:grid; grid-template-columns:90px minmax(0,1fr); padding:var(--space-7) 0; }
.claim + .claim { margin-top:var(--space-4); }
b { color:var(--primary); margin-right:var(--space-2); font-size:var(--fs-sm); }
.inferred { color:var(--warn); }
summary { cursor:pointer; font-size:var(--fs-sm); color:var(--primary); width:fit-content; margin-top:var(--space-1); }
[role=alert] { color:var(--danger); }
.strain-body { font-size:var(--fs-md); line-height:1.6; }
.strain-summary { margin:0; }
.strain-notice { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-3); }
.actions :deep(.ui-field) { max-width:100%; min-width:0; }
@media(max-width:600px) { .category { grid-template-columns:minmax(0,1fr); gap:var(--space-2); } }
</style>
