<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { ApiError } from '../../api/client';
import {
  createReportRun,
  exportReportEml,
  finalizeReportRun,
  generateReportRun,
  getReportRun,
  getWeeklyMailSettings,
  issueReportProof,
  listReportRuns,
  reportDownloadUrl,
  reportHtmlUrl,
  sendReportArtifact,
  triggerBlobDownload,
} from '../../api/reports';
import type { ReportRunDetail, ReportRunSummary } from '../../api/reports';
import { getSmtpSettings } from '../../api/settings';
import { UiButton, UiDialog } from '../../components/ui';
import { useWorkspaceStore } from '../../stores/workspace';
import '../../styles/v1/reports.css';

function localToday(): string {
  const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  return d.toISOString().slice(0, 10);
}

const workspace = useWorkspaceStore();
const runs = ref<ReportRunSummary[]>([]);
const currentRun = ref<ReportRunDetail | null>(null);
const reportDate = ref(localToday());
const loading = ref(true);
const listLoading = ref(false);

const genMode = ref<'local' | 'ai'>('local');
const approveExternal = ref(false);
const genBusy = ref(false);
const genMessage = ref('');

const smtpAuthorized = ref<string[]>([]);
const smtpFrom = ref('');
const weeklyCc = ref<string[]>([]);
const weeklyEnabled = ref(true);
const weeklyRecipients = ref<string[]>([]);
const deliveryMsg = ref('');
const sendBanner = ref('');
const sendBusy = ref(false);
const refreshBusy = ref(false);

const sendDialogOpen = ref(false);
const sendRecipientsText = ref('');
const sendConfirm = ref(false);
const sendError = ref('');

const mailDrawerOpen = ref(false);
const draftTo = ref('');
const draftCc = ref('');
const draftStatus = ref('');
const draftBusy = ref(false);

const projectTitle = computed(() => `${workspace.project?.name || '项目进展看板'} · 周报`);

const runStatusLabels: Record<string, string> = {
  draft: '草稿',
  generating: '生成中',
  ready: '已生成',
  finalized: '已定稿',
  failed: '失败',
};

const sendStatusLabels: Record<string, string> = {
  not_sent: '未投递',
  sending: '投递中',
  sent: '已发送',
  failed: '发送失败',
  unknown: '结果未知',
};

function runStatusLabel(s: string): string {
  return runStatusLabels[s] || s || '草稿';
}

const weekRangeText = computed(() => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(reportDate.value)) return '';
  const d = new Date(`${reportDate.value}T00:00:00`);
  const dow = d.getDay() || 7;
  const mon = new Date(d);
  mon.setDate(d.getDate() - dow + 1);
  const sun = new Date(d);
  sun.setDate(d.getDate() + (7 - dow));
  const fmt = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  return `汇报周 ${fmt(mon)} 至 ${fmt(sun)}`;
});

const runForDate = computed(() =>
  currentRun.value && currentRun.value.report_date === reportDate.value ? currentRun.value : null,
);
const primaryArtifact = computed(() => runForDate.value?.artifacts?.[0] || null);
const overviewText = computed(() =>
  runForDate.value?.slots.find((s) => s.slot_key === 'overview')?.narrative_md || '',
);

const scopeBadge = computed(() => {
  if (genBusy.value) return { text: '正在生成', state: 'busy' };
  const run = runForDate.value;
  if (run?.status === 'finalized') return { text: '已定稿', state: 'done' };
  if (run?.status === 'failed') return { text: '生成失败', state: 'error' };
  if (run?.status === 'ready') return { text: '已生成', state: 'ready' };
  if (run?.status === 'draft') return { text: '已有草稿', state: 'ready' };
  if (!reportDate.value) return { text: '待选择日期', state: 'warn' };
  return { text: '已选择日期', state: 'idle' };
});

const noticeText = computed(() => (overviewText.value ? overviewText.value : ''));

const generateStateBadge = computed(() => {
  if (genBusy.value) return { text: '生成中', state: 'busy' };
  const run = runForDate.value;
  if (!run) return { text: '待生成', state: 'idle' };
  if (run.status === 'finalized') return { text: '已定稿', state: 'done' };
  if (run.status === 'ready') return { text: '已生成', state: 'done' };
  if (run.status === 'failed') return { text: '失败', state: 'error' };
  if (run.status === 'generating') return { text: '生成中', state: 'busy' };
  return { text: '待定稿', state: 'ready' };
});

const generateDisabled = computed(() =>
  genBusy.value || !reportDate.value || (genMode.value === 'ai' && !approveExternal.value),
);

const hasResult = computed(() => Boolean(
  runForDate.value && (runForDate.value.artifacts.length > 0 || ['ready', 'finalized'].includes(runForDate.value.status)),
));

const evidenceJson = computed(() => {
  const run = runForDate.value;
  if (!run) return '';
  return JSON.stringify({
    report_date: run.report_date,
    status: run.status,
    quality_review: run.quality_review,
    scope_hash: run.scope_hash,
    run_revision: run.revision,
    artifacts: run.artifacts.map((a) => ({ id: a.id, sha256: a.artifact_sha })),
    ungrounded_numbers: run.ungrounded_numbers || [],
  }, null, 2);
});

const defaultRecipients = computed(() => {
  if (weeklyRecipients.value.length) return weeklyRecipients.value;
  if (smtpAuthorized.value.length) return smtpAuthorized.value;
  return primaryArtifact.value?.recipient_snapshot || [];
});

const deliveryBadge = computed(() => {
  const a = primaryArtifact.value;
  if (!a) return { text: '待生成周报', state: 'idle' };
  if (a.send_status === 'sent') return { text: '已发送', state: 'done' };
  if (a.send_status === 'not_sent') return { text: '待投递', state: 'ready' };
  if (a.send_status === 'failed') return { text: '发送失败', state: 'error' };
  return { text: sendStatusLabels[a.send_status] || a.send_status, state: 'warn' };
});

const canSend = computed(() =>
  Boolean(weeklyEnabled.value && primaryArtifact.value && primaryArtifact.value.send_status === 'not_sent' && !sendBusy.value),
);

const weeklyStatusText = computed(() => {
  const a = primaryArtifact.value;
  const prefix = weeklyEnabled.value ? '' : '周报邮件投递未启用，请在配置中心开启';
  if (!a) return [prefix, deliveryMsg.value].filter(Boolean).join(' · ');
  const label = `投递状态：${sendStatusLabels[a.send_status] || a.send_status}`;
  return [prefix, label, deliveryMsg.value].filter(Boolean).join(' · ');
});

const receiptTimeText = computed(() => {
  const sentAt = primaryArtifact.value?.sent_at;
  return sentAt ? `完成时间：${sentAt}` : '';
});

const mailSubject = computed(() => `项目进展周报 ${reportDate.value}`);
const mailAttachmentName = computed(() =>
  primaryArtifact.value ? `report-${reportDate.value}-${primaryArtifact.value.id.slice(0, 8)}.html` : '',
);
const mailBodyPreview = computed(() =>
  overviewText.value || `本期周报 ${reportDate.value} 已定稿，附件为独立 HTML 文件。`,
);

function parseList(raw: string): string[] {
  return Array.from(new Set(raw.split(/[,;\n，；\s]+/).map((s) => s.trim()).filter(Boolean)));
}

async function loadRunList() {
  listLoading.value = true;
  try {
    const res = await listReportRuns();
    runs.value = res.data.items || [];
  } catch (err) {
    genMessage.value = err instanceof Error ? err.message : '历史周报读取失败';
  } finally {
    listLoading.value = false;
  }
}

async function loadRunDetail(id: string) {
  const res = await getReportRun(id);
  currentRun.value = res.data;
  return res.data;
}

async function selectRunIntoPage(item: ReportRunSummary) {
  genMessage.value = '';
  sendBanner.value = '';
  deliveryMsg.value = '';
  reportDate.value = item.report_date;
  await loadRunDetail(item.id);
}

function triggerHtmlDownload() {
  const artifact = primaryArtifact.value;
  const run = runForDate.value;
  if (!run) return;
  const a = document.createElement('a');
  a.href = artifact ? reportDownloadUrl(artifact.id) : reportHtmlUrl(run.id);
  a.download = `report-${run.report_date}.html`;
  a.target = '_self';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function onGenerateAndDownload() {
  if (generateDisabled.value) return;
  genBusy.value = true;
  genMessage.value = '正在汇总看板事实并生成…';
  try {
    const reusable = currentRun.value
      && currentRun.value.report_date === reportDate.value
      && currentRun.value.status === 'draft';
    let runId: string;
    if (reusable && currentRun.value) {
      runId = currentRun.value.id;
    } else {
      const created = await createReportRun(reportDate.value);
      runId = created.data.id;
    }
    genMessage.value = '正在生成周报内容…';
    const beforeGen = await getReportRun(runId);
    const genRes = await generateReportRun(
      runId,
      { use_ai: genMode.value === 'ai', approve_external: approveExternal.value },
      beforeGen.data.revision,
    );
    genMessage.value = '正在定稿并生成 HTML…';
    await finalizeReportRun(runId, genRes.data.revision, { scope_hash: genRes.data.scope_hash });
    await loadRunDetail(runId);
    await loadRunList();
    triggerHtmlDownload();
    genMessage.value = '已生成、定稿并下载独立 HTML 周报';
  } catch (err) {
    genMessage.value = err instanceof ApiError ? err.message : (err instanceof Error ? err.message : '生成失败');
  } finally {
    genBusy.value = false;
  }
}

function openSendDialog() {
  if (!canSend.value) return;
  sendRecipientsText.value = defaultRecipients.value.join(', ');
  sendConfirm.value = false;
  sendError.value = '';
  sendDialogOpen.value = true;
}

async function onSendConfirm() {
  const run = runForDate.value;
  const artifact = primaryArtifact.value;
  if (!run || !artifact || sendBusy.value) return;
  const recipients = parseList(sendRecipientsText.value);
  if (!recipients.length) {
    sendError.value = '收件人列表不能为空';
    return;
  }
  if (!sendConfirm.value) {
    sendError.value = '请先勾选确认发送';
    return;
  }
  sendBusy.value = true;
  sendError.value = '';
  sendBanner.value = '';
  try {
    const cc = [...weeklyCc.value];
    const proof = await issueReportProof(run.id, { artifact_id: artifact.id, kind: 'send', recipients, cc });
    const res = await sendReportArtifact(artifact.id, {
      confirm_send: true,
      send_proof: proof.data.proof,
      recipients,
      cc,
    });
    sendDialogOpen.value = false;
    sendBanner.value = `投递结果：${res.data.send_status}（${sendStatusLabels[res.data.send_status] || res.data.send_status}）`;
    await loadRunDetail(run.id);
    await loadRunList();
  } catch (err) {
    sendError.value = err instanceof Error ? err.message : '发送失败';
    await loadRunDetail(run.id);
    const freshStatus = primaryArtifact.value?.send_status || '';
    if (freshStatus && freshStatus !== 'not_sent') {
      sendDialogOpen.value = false;
      sendBanner.value = `投递状态：${sendStatusLabels[freshStatus] || freshStatus}（${sendError.value}）`;
      deliveryMsg.value = sendError.value;
      sendError.value = '';
    }
  } finally {
    sendBusy.value = false;
  }
}

function openCompose() {
  if (!primaryArtifact.value) return;
  draftTo.value = defaultRecipients.value.join(', ');
  draftCc.value = weeklyCc.value.join(', ');
  draftStatus.value = '';
  mailDrawerOpen.value = true;
}

async function downloadDraftEml() {
  const run = runForDate.value;
  const artifact = primaryArtifact.value;
  if (!run || !artifact || draftBusy.value) return;
  const toList = parseList(draftTo.value);
  if (!toList.length) {
    draftStatus.value = '请至少填写一个收件邮箱';
    return;
  }
  draftBusy.value = true;
  draftStatus.value = '正在生成邮件草稿…';
  try {
    const proof = await issueReportProof(run.id, { artifact_id: artifact.id, kind: 'eml' });
    const blob = await exportReportEml(artifact.id, proof.data.proof, {
      recipients: toList,
      cc: parseList(draftCc.value),
    });
    triggerBlobDownload(blob, `report-${reportDate.value}.eml`);
    draftStatus.value = `邮件草稿已下载（${blob.size} 字节）`;
  } catch (err) {
    draftStatus.value = err instanceof Error ? err.message : '邮件草稿生成失败';
  } finally {
    draftBusy.value = false;
  }
}

async function loadDeliveryRouting() {
  try {
    const smtp = await getSmtpSettings();
    smtpAuthorized.value = smtp.data.authorized_recipients || [];
    smtpFrom.value = smtp.data.from_addr || smtp.data.user || '';
  } catch {
    smtpAuthorized.value = [];
  }
  try {
    const weekly = await getWeeklyMailSettings();
    weeklyEnabled.value = weekly.data.enabled !== false;
    weeklyCc.value = [...(weekly.data.cc || [])];
    weeklyRecipients.value = weekly.data.recipients?.length
      ? [...weekly.data.recipients]
      : [...(weekly.data.effective_recipients || [])];
  } catch {
    weeklyRecipients.value = [];
    weeklyCc.value = [];
    weeklyEnabled.value = true;
  }
}

async function refreshDelivery() {
  if (!currentRun.value || refreshBusy.value) return;
  refreshBusy.value = true;
  deliveryMsg.value = '';
  try {
    await loadRunDetail(currentRun.value.id);
    await loadDeliveryRouting();
    deliveryMsg.value = '已刷新投递状态';
  } catch (err) {
    deliveryMsg.value = err instanceof Error ? err.message : '刷新失败';
  } finally {
    refreshBusy.value = false;
  }
}

onMounted(async () => {
  document.title = '周报中心 · 项目进展看板';
  window.addEventListener('keydown', onKeydown);
  await loadDeliveryRouting();
  await loadRunList();
  const runParam = new URLSearchParams(window.location.search).get('run');
  const found = runParam ? runs.value.find((r) => r.id === runParam) : undefined;
  if (found) {
    reportDate.value = found.report_date;
    await loadRunDetail(found.id);
  }
  loading.value = false;
});

function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || e.isComposing) return;
  if (sendDialogOpen.value) sendDialogOpen.value = false;
  else if (mailDrawerOpen.value) mailDrawerOpen.value = false;
}

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <div class="rep-v1-page" data-view="reports">
    <header class="site-header"><div><h1>周报中心</h1><RouterLink to="/">返回项目看板</RouterLink></div></header>
    <main>
      <ol class="workflow" aria-label="周报生成与投递流程">
        <li class="step">
          <section class="step-card" aria-labelledby="project">
            <header class="step-head">
              <span class="step-number" aria-hidden="true">1</span>
              <div class="step-heading"><h2 id="project">{{ projectTitle }}</h2></div>
              <span class="step-badge" id="scope-state" :data-state="scopeBadge.state" data-testid="scope-state">{{ scopeBadge.text }}</span>
            </header>
            <form id="make" @submit.prevent="onGenerateAndDownload">
              <label for="report-date">汇报日期
                <input type="date" id="report-date" v-model="reportDate" min="1900-01-01" max="9997-12-31" required data-testid="report-date">
              </label>
              <div id="range" class="muted"><span id="week-range">{{ weekRangeText }}</span><span id="mark">{{ reportDate ? `橙线 ${reportDate}` : '' }}</span></div>
            </form>
            <div class="scope-box" id="scope-box" :data-active="genMode === 'ai'">
              <p id="notice">{{ noticeText }}</p>
              <details id="scope">
                <summary id="scope-label">生成方式与外发设置</summary>
                <div class="gen-options">
                  <label class="gen-radio"><input type="radio" name="gen-mode" value="local" v-model="genMode" data-testid="gen-mode-local"> 本地事实模板（不上传外部）</label>
                  <label class="gen-radio"><input type="radio" name="gen-mode" value="ai" v-model="genMode" data-testid="gen-mode-ai"> AI 叙事生成（DeepSeek）</label>
                  <label v-if="genMode === 'ai'" class="gen-consent" data-testid="gen-consent-required">
                    <input type="checkbox" v-model="approveExternal"> 同意将本期事实摘要发送至 DeepSeek（按量计费）
                  </label>
                </div>
                <p id="scope-info">{{ genMode === 'ai' ? '选择 AI 生成后需勾选同意外发，生成内容仍需通过质量核对才能定稿。' : '本地模式根据本期看板事实直接生成四个段落骨架，不上传任何内容。' }}</p>
                <pre id="payload">{{ runForDate ? JSON.stringify({ slots: runForDate.slots.map((s) => s.title), facts_keys: Object.keys(runForDate.facts || {}) }, null, 2) : '将在生成时按所选日期汇总看板事实。' }}</pre>
              </details>
            </div>
          </section>
        </li>

        <li class="step">
          <section class="step-card" aria-labelledby="generate-step-title">
            <header class="step-head">
              <span class="step-number" aria-hidden="true">2</span>
              <div class="step-heading"><h2 id="generate-step-title">生成与下载</h2></div>
              <span class="step-badge" id="generate-state" :data-state="generateStateBadge.state" data-testid="generate-state">{{ generateStateBadge.text }}</span>
            </header>
            <div class="generate-bar">
              <button id="generate" type="button" data-testid="generate-weekly-btn" :aria-describedby="genMessage ? 'message' : undefined" :disabled="generateDisabled" @click="onGenerateAndDownload">生成并下载周报</button>
              <p id="message" role="status" aria-live="polite">{{ genMessage || (loading ? '正在读取历史周报…' : '选择汇报日期后生成并下载') }}</p>
            </div>
            <section v-if="hasResult && runForDate" id="result" class="result-panel" aria-labelledby="title" data-testid="result-panel">
              <div class="row result-head"><h3 id="title">{{ mailSubject }}</h3><a id="view" :href="reportHtmlUrl(runForDate.id)" target="_blank" rel="noopener noreferrer" data-testid="view-html-link">打开周报 ↗</a></div>
              <p id="summary">{{ overviewText }}</p>
              <p class="muted" id="origin">模型：{{ runForDate.model || '本地事实模板' }} · 状态：{{ runStatusLabel(runForDate.status) }} · 质量核对 {{ runForDate.quality_review }}</p>
              <div class="row separator result-actions">
                <a v-if="primaryArtifact" id="download" class="result-download" :href="reportDownloadUrl(primaryArtifact.id)" :download="mailAttachmentName" data-testid="download-html-link">下载独立 HTML</a>
              </div>
              <details id="audit"><summary>查看生成依据</summary><pre id="evidence">{{ evidenceJson }}</pre></details>
            </section>
          </section>
        </li>

        <li class="step">
          <section class="step-card" aria-labelledby="delivery-title">
            <header class="step-head">
              <span class="step-number" aria-hidden="true">3</span>
              <div class="step-heading"><h2 id="delivery-title" tabindex="-1">核对名单并投递</h2></div>
              <span class="step-badge" id="delivery-state" :data-state="deliveryBadge.state" data-testid="delivery-state">{{ deliveryBadge.text }}</span>
            </header>
            <div class="step-tools"><RouterLink to="/settings?tab=smtp">设置投递与名单</RouterLink></div>
            <p v-if="!primaryArtifact" id="delivery-empty" class="empty-hint">尚未选择周报。</p>
            <div v-else id="delivery-body">
              <dl class="weekly-delivery-info">
                <dt>默认收件人</dt><dd id="weekly-to">{{ defaultRecipients.join(', ') || '未配置默认收件人' }}</dd>
                <dt>默认抄送</dt><dd id="weekly-cc">{{ weeklyCc.join(', ') || '—' }}</dd>
                <dt>主题</dt><dd id="subject">{{ mailSubject }}</dd>
                <dt>附件</dt><dd id="attachment">{{ mailAttachmentName }}</dd>
              </dl>
              <p id="weekly-note">地址对所有收件人可见。</p>
              <p v-if="!weeklyEnabled" id="weekly-disabled-note" class="weekly-disabled-note" data-testid="weekly-disabled-note">周报邮件投递未启用，请在配置中心开启（仍可下载 .eml 草稿）</p>
              <div class="row weekly-actions">
                <button type="button" id="send-weekly" data-testid="send-email-btn" aria-describedby="weekly-note" :disabled="!canSend" @click="openSendDialog">发送周报邮件</button>
                <button type="button" class="weekly-secondary" id="compose" data-testid="eml-compose-btn" :disabled="!primaryArtifact" @click="openCompose">编辑邮件草稿</button>
                <button type="button" class="weekly-secondary" id="weekly-refresh" data-testid="delivery-refresh-btn" :disabled="!currentRun || refreshBusy" @click="refreshDelivery">刷新投递状态</button>
              </div>
              <div class="receipt-box" id="receipt-box" :data-tone="primaryArtifact?.send_status === 'failed' ? 'error' : 'info'">
                <p class="weekly-status" id="weekly-status" role="status" aria-live="polite" data-testid="weekly-status">{{ weeklyStatusText }}</p>
                <div v-if="sendBanner" class="send-banner" data-testid="send-status-banner">{{ sendBanner }}</div>
                <small v-if="receiptTimeText" id="weekly-receipt-time">{{ receiptTimeText }}</small>
              </div>
              <details id="delivery-preview"><summary>查看邮件正文</summary><p id="body">{{ mailBodyPreview }}</p></details>
            </div>
          </section>
        </li>
      </ol>

      <details v-if="runs.length" id="recent" data-testid="recent-runs">
        <summary>历史周报</summary>
        <div id="history">
          <div v-for="r in runs" :key="r.id" class="row separator" :data-run-id="r.id">
            <span class="history-label">{{ r.report_date }} · {{ runStatusLabel(r.status) }}</span>
            <div class="row history-actions">
              <a :href="reportHtmlUrl(r.id)" target="_blank" rel="noopener noreferrer">打开周报 ↗</a>
              <button type="button" class="weekly-secondary" :data-testid="'load-run-' + r.id" @click="selectRunIntoPage(r)">查看与投递</button>
            </div>
          </div>
        </div>
      </details>
      <details id="report-guide">
        <summary>周报说明</summary>
        <p>选择汇报日期后，点击「生成并下载周报」会自动汇总本期看板事实、核对质量并定稿，产出可离线阅读的独立 HTML。</p>
        <p>直接发送使用 SMTP 设置中保存的授权收件人名单，可在邮件草稿抽屉单独下载 .eml 文件。展开「历史周报」可载入过往周报查看投递状态。</p>
      </details>
    </main>

    <div v-if="mailDrawerOpen" id="mail" class="mp-drawer is-open" role="dialog" aria-labelledby="mail-title" data-testid="mail-drawer">
      <header class="mp-head">
        <div class="mp-heading">
          <h2 id="mail-title" tabindex="-1">编辑邮件草稿</h2>
          <p class="muted">仅下载 .eml 草稿，不通过看板发送</p>
        </div>
        <button type="button" class="weekly-secondary drawer-x" id="mail-close" aria-label="关闭" @click="mailDrawerOpen = false">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </header>
      <div class="mp-scroll">
        <form id="send-form" @submit.prevent="downloadDraftEml">
          <p class="muted">多个邮箱用逗号或换行分隔。这里的修改只用于本次下载的草稿。</p>
          <dl class="draft-summary">
            <dt>主题</dt><dd id="draft-subject">{{ mailSubject }}</dd>
            <dt>附件</dt><dd id="draft-attachment">{{ mailAttachmentName }}</dd>
          </dl>
          <label for="to">收件人</label>
          <textarea id="to" v-model="draftTo" required rows="3" maxlength="26000" placeholder="name@example.com" autocomplete="off" spellcheck="false" data-testid="draft-to"></textarea>
          <label for="cc">抄送人（选填）</label>
          <textarea id="cc" v-model="draftCc" rows="2" maxlength="26000" autocomplete="off" spellcheck="false" data-testid="draft-cc"></textarea>
        </form>
      </div>
      <footer class="mp-foot">
        <p id="mail-status" role="status" aria-live="polite" data-testid="eml-notice">{{ draftStatus }}</p>
        <div class="controls">
          <button type="button" class="weekly-secondary" id="mail-cancel" @click="mailDrawerOpen = false">取消</button>
          <button id="send" type="submit" form="send-form" data-testid="eml-download-btn" :disabled="draftBusy || !draftTo.trim()">下载邮件草稿</button>
        </div>
      </footer>
    </div>

    <UiDialog v-model:open="sendDialogOpen" title="发送周报邮件" width="460px">
      <div class="send-dialog-body">
        <label class="send-label">收件人（须在 SMTP 授权名单内）
          <textarea v-model="sendRecipientsText" rows="3" data-testid="send-recipients"></textarea>
        </label>
        <label class="send-check"><input type="checkbox" v-model="sendConfirm" data-testid="send-confirm-check"> 确认向以上名单发送定稿周报邮件</label>
        <p v-if="sendError" class="send-error" data-testid="send-error" role="alert">{{ sendError }}</p>
      </div>
      <template #footer>
        <UiButton variant="secondary" size="sm" :disabled="sendBusy" @click="sendDialogOpen = false">取消</UiButton>
        <UiButton variant="primary" size="sm" :loading="sendBusy" :disabled="!sendConfirm || !sendRecipientsText.trim()" data-testid="send-confirm-btn" @click="onSendConfirm">确认发送</UiButton>
      </template>
    </UiDialog>
  </div>
</template>

<style>
.rep-v1-page .gen-options { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
.rep-v1-page .gen-options label.gen-radio, .rep-v1-page .gen-options label.gen-consent {
  display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 500; cursor: pointer;
}
.rep-v1-page .gen-options input[type="radio"], .rep-v1-page .gen-options input[type="checkbox"] {
  width: 16px; height: 16px; min-height: 0; margin: 0; flex: none; padding: 0;
}
.rep-v1-page .send-banner { margin-top: 6px; font-size: 13px; color: var(--ok); font-weight: 600; }
.send-dialog-body { display: flex; flex-direction: column; gap: 10px; }
.send-label { display: flex; flex-direction: column; gap: 6px; font-size: 14px; font-weight: 600; }
.send-label textarea {
  width: 100%; padding: 8px 12px; border: 1px solid var(--line-strong, #6b7f87); border-radius: 8px;
  background: var(--surface, #fff); color: var(--text, #162e37); font: inherit; line-height: 1.5;
}
.send-check { display: flex; align-items: center; gap: 8px; font-size: 13px; cursor: pointer; }
.send-check input[type="checkbox"] { width: 16px; height: 16px; margin: 0; }
.send-error { color: var(--danger, #b12f39); margin: 0; font-size: 13px; }
.rep-v1-page .history-actions a { font-weight: 600; }
</style>
