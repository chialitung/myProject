<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { ApiError } from '../../api/client';
import {
  createReportRun,
  exportReportEml,
  finalizeReportRun,
  generateReportRun,
  getReportRun,
  issueReportProof,
  listReportRuns,
  patchReportSlot,
  reportDownloadUrl,
  sendReportArtifact,
  triggerBlobDownload,
} from '../../api/reports';
import type { ReportArtifact, ReportRunDetail, ReportRunSummary } from '../../api/reports';
import { getSmtpSettings } from '../../api/settings';
import { UiBadge, UiButton, UiDialog, UiEmptyState } from '../../components/ui';

const runs = ref<ReportRunSummary[]>([]);
const currentRun = ref<ReportRunDetail | null>(null);
const selectedRunId = ref('');
const newReportDate = ref(new Date().toISOString().slice(0, 10));
const listLoading = ref(false);
const detailLoading = ref(false);
const creating = ref(false);
const pageError = ref('');

const slotDrafts = ref<Record<string, string>>({});
const previewSlots = ref<string[]>([]);
const savingSlotKey = ref('');
const slotNotices = reactive<Record<string, string>>({});
const slotErrors = reactive<Record<string, string>>({});

const genMode = ref<'local' | 'ai'>('local');
const approveExternal = ref(false);
const generating = ref(false);
const genError = ref('');
const genNotice = ref('');

const finalizeOpen = ref(false);
const finalizing = ref(false);
const finalizeError = ref('');

const sendDialogOpen = ref(false);
const sendTarget = ref<ReportArtifact | null>(null);
const sendRecipientsText = ref('');
const sendConfirm = ref(false);
const sendingMail = ref(false);
const sendError = ref('');
const sendStatusBanner = ref('');
const authorizedRecipients = ref<string[]>([]);

const emlBusyId = ref('');
const emlNotice = ref('');

const isFinalized = computed(() => currentRun.value?.status === 'finalized');
const editedSlotCount = computed(() => (currentRun.value?.slots ?? []).filter((s) => Boolean(s.edited_by_user)).length);
const canFinalize = computed(() => Boolean(currentRun.value && !isFinalized.value && currentRun.value.quality_review === 'passed'));

const sendStatusLabels: Record<string, string> = {
  not_sent: '未投递',
  sending: '投递中',
  sent: '已发送',
  failed: '发送失败',
  unknown: '结果未知',
};

const runStatusLabels: Record<string, string> = {
  draft: '草稿',
  generating: '生成中',
  ready: '已生成',
  finalized: '已定稿',
  failed: '失败',
};

function runStatusVariant(status: string) {
  if (status === 'finalized') return 'ok' as const;
  if (status === 'ready') return 'info' as const;
  if (status === 'failed') return 'danger' as const;
  return 'neutral' as const;
}

function syncSlotDrafts(detail: ReportRunDetail) {
  const next: Record<string, string> = {};
  for (const s of detail.slots) next[s.slot_key] = s.narrative_md;
  slotDrafts.value = next;
  for (const k of Object.keys(slotErrors)) delete slotErrors[k];
}

async function loadRunList() {
  listLoading.value = true;
  try {
    const res = await listReportRuns();
    runs.value = res.data.items ?? [];
  } catch (err) {
    pageError.value = err instanceof Error ? err.message : '周报列表加载失败';
  } finally {
    listLoading.value = false;
  }
}

async function loadRun(id: string) {
  detailLoading.value = true;
  pageError.value = '';
  try {
    const res = await getReportRun(id);
    currentRun.value = res.data;
    selectedRunId.value = id;
    syncSlotDrafts(res.data);
  } catch (err) {
    pageError.value = err instanceof Error ? err.message : '周报详情加载失败';
  } finally {
    detailLoading.value = false;
  }
}

async function selectRun(item: ReportRunSummary) {
  if (selectedRunId.value === item.id) return;
  genError.value = '';
  genNotice.value = '';
  sendStatusBanner.value = '';
  await loadRun(item.id);
}

async function onCreateRun() {
  if (!newReportDate.value || creating.value) return;
  creating.value = true;
  pageError.value = '';
  try {
    const res = await createReportRun(newReportDate.value);
    await loadRunList();
    currentRun.value = res.data;
    selectedRunId.value = res.data.id;
    syncSlotDrafts(res.data);
    genNotice.value = '';
    genError.value = '';
  } catch (err) {
    pageError.value = err instanceof ApiError ? err.message : '新建周报失败';
  } finally {
    creating.value = false;
  }
}

async function saveSlot(slotKey: string) {
  const run = currentRun.value;
  if (!run || isFinalized.value || savingSlotKey.value) return;
  savingSlotKey.value = slotKey;
  slotErrors[slotKey] = '';
  slotNotices[slotKey] = '';
  try {
    const res = await patchReportSlot(run.id, slotKey, slotDrafts.value[slotKey] ?? '', run.revision);
    const newRev = res.data.run_revision ?? res.revision;
    if (newRev !== null && newRev !== undefined) run.revision = newRev;
    run.slots = run.slots.map((s) => (s.slot_key === slotKey ? { ...s, ...res.data, edited_by_user: 1 } : s));
    slotNotices[slotKey] = '已保存';
  } catch (err) {
    if (err instanceof ApiError && err.status === 412) slotErrors[slotKey] = '该报告已被更新，刷新后重试';
    else slotErrors[slotKey] = err instanceof Error ? err.message : '槽位保存失败';
  } finally {
    savingSlotKey.value = '';
  }
}

function togglePreview(slotKey: string) {
  previewSlots.value = previewSlots.value.includes(slotKey)
    ? previewSlots.value.filter((k) => k !== slotKey)
    : [...previewSlots.value, slotKey];
}

async function onGenerate() {
  const run = currentRun.value;
  if (!run || isFinalized.value || generating.value) return;
  const useAi = genMode.value === 'ai';
  if (useAi && !approveExternal.value) {
    genError.value = '需先勾选同意外发授权，AI 生成不会自动发送数据';
    return;
  }
  generating.value = true;
  genError.value = '';
  genNotice.value = '';
  try {
    const res = await generateReportRun(run.id, { use_ai: useAi, approve_external: approveExternal.value }, run.revision);
    currentRun.value = res.data;
    selectedRunId.value = res.data.id;
    syncSlotDrafts(res.data);
    genNotice.value = `生成完成 · 质量核对 ${res.data.quality_review}`;
    void loadRunList();
  } catch (err) {
    if (err instanceof ApiError && err.code === 'scope_changed') genError.value = `范围已变化，请重新确认后生成：${err.message}`;
    else if (err instanceof ApiError && err.status === 412) genError.value = '该报告已被更新，刷新后重试';
    else genError.value = err instanceof Error ? err.message : '生成失败';
  } finally {
    generating.value = false;
  }
}

async function onFinalizeConfirm() {
  const run = currentRun.value;
  if (!run || finalizing.value) return;
  finalizing.value = true;
  finalizeError.value = '';
  try {
    await finalizeReportRun(run.id, run.revision, { scope_hash: run.scope_hash });
    finalizeOpen.value = false;
    await loadRun(run.id);
    await loadRunList();
    genNotice.value = '已定稿';
  } catch (err) {
    finalizeError.value = err instanceof Error ? err.message : '定稿失败';
  } finally {
    finalizing.value = false;
  }
}

async function onDownloadEml(artifact: ReportArtifact) {
  const run = currentRun.value;
  if (!run || emlBusyId.value) return;
  emlBusyId.value = artifact.id;
  emlNotice.value = '';
  pageError.value = '';
  try {
    const proofRes = await issueReportProof(run.id, { artifact_id: artifact.id, kind: 'eml' });
    const blob = await exportReportEml(artifact.id, proofRes.data.proof);
    triggerBlobDownload(blob, `report-${run.report_date}.eml`);
    emlNotice.value = `邮件草稿已生成（${blob.size} 字节）`;
  } catch (err) {
    pageError.value = err instanceof Error ? err.message : '获取邮件草稿失败';
  } finally {
    emlBusyId.value = '';
  }
}

async function openSendDialog(artifact: ReportArtifact) {
  if (artifact.send_status !== 'not_sent') return;
  sendTarget.value = artifact;
  sendConfirm.value = false;
  sendError.value = '';
  sendRecipientsText.value = (artifact.recipient_snapshot ?? []).join(', ');
  if (!sendRecipientsText.value && authorizedRecipients.value.length) {
    sendRecipientsText.value = authorizedRecipients.value.join(', ');
  }
  sendDialogOpen.value = true;
  try {
    const res = await getSmtpSettings();
    authorizedRecipients.value = res.data.authorized_recipients ?? [];
    if (!sendRecipientsText.value.trim() && authorizedRecipients.value.length) {
      sendRecipientsText.value = authorizedRecipients.value.join(', ');
    }
  } catch {
    // leave recipient input editable
  }
}

function parseRecipients(): string[] {
  return Array.from(new Set(
    sendRecipientsText.value.split(/[,;\n，；\s]+/).map((s) => s.trim()).filter(Boolean),
  ));
}

async function onSendConfirm() {
  const run = currentRun.value;
  const target = sendTarget.value;
  const recipients = parseRecipients();
  if (!run || !target || sendingMail.value) return;
  if (!recipients.length) {
    sendError.value = '收件人列表不能为空';
    return;
  }
  sendingMail.value = true;
  sendError.value = '';
  sendStatusBanner.value = '';
  try {
    const proofRes = await issueReportProof(run.id, { artifact_id: target.id, kind: 'send', recipients });
    const res = await sendReportArtifact(target.id, {
      confirm_send: true,
      send_proof: proofRes.data.proof,
      recipients,
    });
    sendStatusBanner.value = `投递结果：${res.data.send_status}`;
    sendDialogOpen.value = false;
    await loadRun(run.id);
  } catch (err) {
    const statusFromErr = err instanceof ApiError && err.details && typeof err.details.send_status === 'string'
      ? String(err.details.send_status)
      : '';
    sendError.value = err instanceof Error ? err.message : '发送失败';
    await loadRun(run.id);
    const freshArtifact = currentRun.value?.artifacts.find((a) => a.id === target.id);
    const effectiveStatus = statusFromErr || freshArtifact?.send_status || '';
    if (effectiveStatus === 'unknown') {
      sendError.value = '发送结果未知，请前往邮箱核实，系统已禁止自动重发';
      sendStatusBanner.value = sendError.value;
      sendDialogOpen.value = false;
    } else if (effectiveStatus === 'failed' || effectiveStatus === 'sent') {
      sendStatusBanner.value = `投递状态：${effectiveStatus}（${sendError.value}）`;
      sendDialogOpen.value = false;
    }
  } finally {
    sendingMail.value = false;
  }
}

onMounted(async () => {
  await loadRunList();
  if (runs.value.length) await loadRun(runs.value[0].id);
});
</script>

<template>
  <div class="reports-center" data-view="reports">
    <header class="reports-header">
      <h1 class="reports-title">周报中心</h1>
      <form class="new-run-bar" @submit.prevent="onCreateRun">
        <label class="date-label">汇报日期
          <input v-model="newReportDate" type="date" class="run-date-input" aria-label="汇报日期" data-testid="report-date" required />
        </label>
        <UiButton type="submit" size="sm" variant="primary" :loading="creating" data-testid="create-run-btn">新建周报</UiButton>
      </form>
    </header>

    <p v-if="pageError" class="banner-error" role="alert" data-testid="reports-error">{{ pageError }}</p>

    <div class="reports-layout">
      <aside class="runs-sidebar surface-card" aria-label="周报运行列表">
        <div class="runs-list-head"><strong>历史运行</strong><UiButton size="sm" variant="ghost" :loading="listLoading" @click="loadRunList">刷新</UiButton></div>
        <UiEmptyState v-if="!runs.length" title="暂无周报记录" action-label="新建本周周报" @action="onCreateRun" />
        <ul v-else class="runs-list">
          <li v-for="r in runs" :key="r.id">
            <button type="button" class="run-item" :class="{ 'is-active': selectedRunId === r.id }" :data-run-id="r.id" @click="selectRun(r)">
              <span class="run-date">{{ r.report_date }}</span>
              <UiBadge :variant="runStatusVariant(r.status)" :data-status="r.status">{{ runStatusLabels[r.status] ?? r.status }}</UiBadge>
            </button>
          </li>
        </ul>
      </aside>

      <section class="run-main" aria-label="周报详情">
        <UiEmptyState v-if="!currentRun && !detailLoading" title="请选择或新建一份周报" action-label="新建周报" @action="onCreateRun" />

        <template v-if="currentRun">
          <div class="run-summary surface-card">
            <div class="run-summary-top">
              <h2 class="run-heading">{{ currentRun.report_date }} 周报</h2>
              <UiBadge :variant="runStatusVariant(currentRun.status)" data-testid="run-status">{{ runStatusLabels[currentRun.status] ?? currentRun.status }}</UiBadge>
              <UiBadge :variant="currentRun.quality_review === 'passed' ? 'ok' : 'warn'" data-testid="run-quality-review">质量：{{ currentRun.quality_review }}</UiBadge>
              <span class="run-rev tabular" data-testid="run-revision">rev {{ currentRun.revision }}</span>
            </div>

            <div class="gen-controls">
              <div class="gen-modes" role="group" aria-label="生成模式">
                <button type="button" class="gen-mode-btn" :class="{ 'is-active': genMode === 'local' }" :aria-pressed="genMode === 'local'" data-testid="gen-mode-local" :disabled="isFinalized" @click="genMode = 'local'">本地事实模板</button>
                <button type="button" class="gen-mode-btn" :class="{ 'is-active': genMode === 'ai' }" :aria-pressed="genMode === 'ai'" data-testid="gen-mode-ai" :disabled="isFinalized" @click="genMode = 'ai'">AI 叙事生成</button>
              </div>
              <UiButton variant="secondary" size="sm" :loading="generating" :disabled="isFinalized || (genMode === 'ai' && !approveExternal)" data-testid="generate-run-btn" @click="onGenerate">生成/刷新内容</UiButton>
              <UiButton variant="primary" size="sm" :disabled="!canFinalize" :title="!canFinalize && !isFinalized ? '质量核对未通过，不能定稿' : undefined" data-testid="finalize-run-btn" @click="finalizeError = ''; finalizeOpen = true">定稿</UiButton>
            </div>

            <label v-if="genMode === 'ai' && !isFinalized" class="ai-consent-row">
              <input v-model="approveExternal" type="checkbox" data-testid="gen-approve-external" />
              <span>允许将本周事实摘要发送至 DeepSeek 生成叙事（会产生 token 费用）</span>
            </label>
            <p v-if="genMode === 'ai' && !approveExternal && !isFinalized" class="consent-block-fact" data-testid="gen-consent-required">需确认外发同意后才能开始 AI 生成</p>

            <div class="run-fact-tags">
              <span v-if="editedSlotCount > 0" class="manual-protect-tag" data-testid="manual-slots-fact">手改槽位 {{ editedSlotCount }} 个，重新生成不会覆盖</span>
              <span v-if="!canFinalize && !isFinalized" class="quality-block-fact" data-testid="finalize-block-reason">质量核对状态为 {{ currentRun.quality_review }}，通过后方可定稿</span>
              <span v-if="isFinalized" class="finalized-fact">已定稿，内容只读</span>
            </div>
            <p v-if="genError" class="field-error-text" role="alert" data-testid="generate-error">{{ genError }}</p>
            <p v-if="genNotice" class="ok-notice" aria-live="polite" data-testid="generate-notice">{{ genNotice }}</p>
          </div>

          <div class="slots-list">
            <article v-for="slot in currentRun.slots" :key="slot.slot_key" class="slot-card surface-card" :data-slot-key="slot.slot_key">
              <div class="slot-head">
                <h3 class="slot-title">{{ slot.title }}</h3>
                <span class="slot-key tabular">{{ slot.slot_key }}</span>
                <UiBadge v-if="slot.edited_by_user" variant="warn" :data-testid="`slot-manual-${slot.slot_key}`">已手改</UiBadge>
                <UiButton size="sm" variant="ghost" @click="togglePreview(slot.slot_key)">{{ previewSlots.includes(slot.slot_key) ? '编辑' : '预览' }}</UiButton>
                <UiButton size="sm" variant="secondary" :loading="savingSlotKey === slot.slot_key" :disabled="isFinalized" :data-slot-key="slot.slot_key" data-testid="slot-save-btn" @click="saveSlot(slot.slot_key)">保存</UiButton>
              </div>
              <textarea
                v-if="!previewSlots.includes(slot.slot_key)"
                v-model="slotDrafts[slot.slot_key]"
                class="slot-editor"
                :class="{ 'is-readonly': isFinalized }"
                rows="5"
                :readonly="isFinalized"
                :aria-label="`槽位 ${slot.title}`"
                :data-testid="`slot-editor-${slot.slot_key}`"
              />
              <div v-else class="slot-preview rich-body" v-safe-html="slotDrafts[slot.slot_key]" />
              <p v-if="slotErrors[slot.slot_key]" class="field-error-text" role="alert" :data-slot-error="slot.slot_key">{{ slotErrors[slot.slot_key] }}</p>
              <p v-if="slotNotices[slot.slot_key]" class="slot-saved-inline" aria-live="polite">{{ slotNotices[slot.slot_key] }}</p>
            </article>
          </div>

          <section class="artifacts-card surface-card" aria-label="定稿产物">
            <h3 class="slot-title">定稿产物</h3>
            <p v-if="emlNotice" class="ok-notice" data-testid="eml-notice">{{ emlNotice }}</p>
            <p v-if="sendStatusBanner" class="send-banner" data-testid="send-status-banner" role="status">{{ sendStatusBanner }}</p>
            <UiEmptyState v-if="!currentRun.artifacts.length" title="尚无定稿产物" compact>
              <template #actions>
                <span class="artifact-pending-tag">定稿后生成</span>
              </template>
            </UiEmptyState>
            <ul v-else class="artifact-list">
              <li v-for="a in currentRun.artifacts" :key="a.id" class="artifact-item" :data-artifact-id="a.id" data-testid="report-artifact">
                <div class="artifact-meta">
                  <span class="sha-text tabular" data-testid="artifact-sha">{{ a.artifact_sha.slice(0, 12) }}</span>
                  <UiBadge :variant="a.send_status === 'sent' ? 'ok' : a.send_status === 'unknown' || a.send_status === 'failed' ? 'danger' : 'neutral'" data-testid="artifact-send-status">{{ sendStatusLabels[a.send_status] ?? a.send_status }}</UiBadge>
                </div>
                <p v-if="a.send_status === 'unknown'" class="unknown-warn" role="alert">发送结果未知，请前往邮箱核实，系统已禁止自动重发</p>
                <div class="artifact-actions">
                  <a class="ui-anchor-btn" :href="reportDownloadUrl(a.id)" :download="`report-${currentRun.report_date}.html`" data-testid="download-html-btn">下载 HTML</a>
                  <UiButton size="sm" variant="secondary" :loading="emlBusyId === a.id" data-testid="eml-btn" @click="onDownloadEml(a)">获取邮件草稿 (.eml)</UiButton>
                  <UiButton size="sm" variant="primary" :disabled="a.send_status !== 'not_sent'" :data-artifact-id="a.id" data-testid="send-email-btn" @click="openSendDialog(a)">投递邮件</UiButton>
                </div>
              </li>
            </ul>
          </section>
        </template>
      </section>
    </div>

    <UiDialog v-model:open="finalizeOpen" title="确认定稿周报" width="440px">
      <p class="dialog-fact">定稿后槽位将锁定且不可再修改。是否确认定稿？</p>
      <p v-if="finalizeError" class="field-error-text" role="alert">{{ finalizeError }}</p>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="finalizeOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="finalizing" data-testid="confirm-finalize-btn" @click="onFinalizeConfirm">确认定稿</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="sendDialogOpen" title="投递周报邮件" width="520px">
      <div class="send-dialog-body">
        <label class="send-label">收件人（逗号分隔，须在 SMTP 授权名单内）
          <textarea v-model="sendRecipientsText" rows="3" class="recipients-input" data-testid="send-recipients" />
        </label>
        <p class="dialog-fact">发送凭证有效期 15 分钟，逾期需重新获取。</p>
        <p v-if="authorizedRecipients.length" class="dialog-fact">当前授权名单：{{ authorizedRecipients.join('、') }}</p>
        <label class="send-check-label">
          <input v-model="sendConfirm" type="checkbox" data-testid="send-confirm-check" />
          <span>确认投递到上述收件人</span>
        </label>
        <p v-if="sendError" class="field-error-text" role="alert" data-testid="send-error">{{ sendError }}</p>
      </div>
      <template #footer>
        <UiButton size="sm" variant="secondary" @click="sendDialogOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="sendingMail" :disabled="!sendConfirm || !parseRecipients().length" data-testid="send-confirm-btn" @click="onSendConfirm">确认投递</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style scoped>
.reports-center { display: flex; flex-direction: column; gap: var(--space-4); }
.reports-header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-4); }
.reports-title { margin: 0; font-size: var(--fs-xl); font-weight: 600; color: var(--ink); }
.new-run-bar { display: flex; align-items: flex-end; gap: var(--space-3); }
.date-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.run-date-input { height: 32px; padding: 0 var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); }
.banner-error { margin: 0; padding: var(--space-3) var(--space-4); border: 1px solid var(--danger); background: var(--danger-soft); color: var(--danger); border-radius: var(--radius-sm); font-size: var(--fs-sm); }
.reports-layout { display: grid; grid-template-columns: 250px minmax(0, 1fr); gap: var(--space-4); align-items: start; }
.runs-sidebar { overflow: hidden; }
.runs-list-head { display: flex; align-items: center; justify-content: space-between; padding: var(--space-3) var(--space-3); border-bottom: 1px solid var(--line); font-size: var(--fs-sm); color: var(--ink); }
.runs-list { list-style: none; margin: 0; padding: var(--space-2); display: flex; flex-direction: column; gap: var(--space-1); }
.run-item { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: var(--space-2); padding: var(--space-2) var(--space-3); border: 1px solid transparent; border-radius: var(--radius-sm); background: transparent; color: var(--text); cursor: pointer; }
.run-item:hover { background: var(--neutral-soft); }
.run-item.is-active { background: var(--accent-soft); border-color: var(--primary); }
.run-date { font-size: var(--fs-sm); font-weight: 500; }
.run-main { display: flex; flex-direction: column; gap: var(--space-4); min-width: 0; }
.run-summary { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.run-summary-top { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
.run-heading { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.run-rev { margin-left: auto; font-size: var(--fs-xs); color: var(--secondary); }
.gen-controls { display: flex; align-items: center; flex-wrap: wrap; gap: var(--space-3); }
.gen-modes { display: inline-flex; border: 1px solid var(--line); border-radius: var(--radius-sm); overflow: hidden; }
.gen-mode-btn { height: 30px; padding: 0 var(--space-3); border: 0; background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); cursor: pointer; }
.gen-mode-btn.is-active { background: var(--accent-soft); color: var(--primary); font-weight: 600; }
.gen-mode-btn:disabled { opacity: 0.55; cursor: not-allowed; }
.ai-consent-row { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--text); cursor: pointer; }
.consent-block-fact { margin: 0; font-size: var(--fs-xs); color: var(--warn); }
.run-fact-tags { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: center; }
.manual-protect-tag { font-size: var(--fs-xs); color: var(--warn); background: var(--warn-soft); border-radius: var(--radius-xs); padding: 2px 8px; font-weight: 600; }
.quality-block-fact { font-size: var(--fs-xs); color: var(--secondary); }
.finalized-fact { font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.slots-list { display: flex; flex-direction: column; gap: var(--space-3); }
.slot-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-2); }
.slot-head { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.slot-title { margin: 0; font-size: var(--fs-md); font-weight: 600; color: var(--ink); }
.slot-key { font-size: var(--fs-xs); color: var(--muted); margin-right: auto; }
.slot-editor { width: 100%; box-sizing: border-box; padding: var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); line-height: 1.65; font-family: inherit; }
.slot-editor:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 1px; }
.slot-editor.is-readonly { background: var(--neutral-soft); color: var(--secondary); }
.slot-preview { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); font-size: var(--fs-sm); line-height: 1.65; }
.slot-saved-inline { margin: 0; font-size: var(--fs-xs); color: var(--ok); }
.field-error-text { margin: 0; font-size: var(--fs-xs); color: var(--danger); }
.ok-notice { margin: 0; font-size: var(--fs-xs); color: var(--ok); font-weight: 600; }
.artifacts-card { padding: var(--space-4); display: flex; flex-direction: column; gap: var(--space-3); }
.artifact-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-2); }
.artifact-item { padding: var(--space-3); border: 1px solid var(--line); border-radius: var(--radius-sm); display: flex; flex-direction: column; gap: var(--space-2); }
.artifact-meta { display: flex; align-items: center; gap: var(--space-3); }
.sha-text { font-size: var(--fs-xs); color: var(--ink); font-weight: 600; }
.artifact-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.ui-anchor-btn { display: inline-flex; align-items: center; height: 28px; padding: 0 var(--space-3); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--surface); color: var(--secondary); font-size: var(--fs-xs); text-decoration: none; }
.ui-anchor-btn:hover { color: var(--primary); border-color: var(--primary); }
.artifact-pending-tag { font-size: var(--fs-xs); color: var(--muted); }
.unknown-warn { margin: 0; font-size: var(--fs-xs); color: var(--danger); font-weight: 600; }
.send-banner { margin: 0; padding: var(--space-2) var(--space-3); background: var(--neutral-soft); border-radius: var(--radius-xs); font-size: var(--fs-xs); color: var(--ink); font-weight: 600; }
.dialog-fact { margin: 0 0 var(--space-3); font-size: var(--fs-sm); color: var(--text); }
.send-dialog-body { display: flex; flex-direction: column; gap: var(--space-3); }
.send-label { display: flex; flex-direction: column; gap: var(--space-1); font-size: var(--fs-xs); color: var(--secondary); }
.recipients-input { padding: var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background: var(--bg); color: var(--text); font-size: var(--fs-sm); }
.send-check-label { display: flex; align-items: center; gap: var(--space-2); font-size: var(--fs-sm); color: var(--ink); cursor: pointer; }
@media (max-width: 900px) { .reports-layout { grid-template-columns: 1fr; } }
</style>
