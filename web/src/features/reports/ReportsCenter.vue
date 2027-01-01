<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import {
  createReportRun,
  deleteReportRun,
  finalizeReportRun,
  generateReportRun,
  getReportRun,
  getWeeklyMailSettings,
  issueReportProof,
  listReportRuns,
  reportDownloadUrl,
  reportHtmlUrl,
  sendReportArtifact,
} from '../../api/reports';
import type { ReportRunDetail, ReportRunSummary } from '../../api/reports';
import { getSmtpSettings } from '../../api/settings';
import { UiButton, UiDialog, UiPageHeader, useToast } from '../../components/ui';
import { withAiBusy } from '../../composables/aiBusyOverlay';
import '../../styles/v1/reports.css';

function localToday(): string {
  const d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  return d.toISOString().slice(0, 10);
}

const toast = useToast();
const runs = ref<ReportRunSummary[]>([]);
const reportDate = ref(localToday());
const listLoading = ref(false);
const listError = ref('');

const NEW_RUNS_STORAGE_KEY = 'tm2.reports.newRunIds';
const genDialogOpen = ref(false);
const genBusy = ref(false);
const genError = ref('');
const newRunIds = ref<string[]>(readStoredNewRunIds());

const smtpAuthorized = ref<string[]>([]);
const weeklyCc = ref<string[]>([]);
const weeklyEnabled = ref(true);
const weeklyRecipients = ref<string[]>([]);

const mailLoadingId = ref<string | null>(null);
const downloadBusyId = ref<string | null>(null);
const mailTarget = ref<ReportRunDetail | null>(null);
const sendDialogOpen = ref(false);
const sendRecipientsText = ref('');
const sendBusy = ref(false);
const sendError = ref('');

const deleteDialogOpen = ref(false);
const deleteTarget = ref<ReportRunSummary | null>(null);
const deleteBusy = ref(false);
const deleteError = ref('');

const sendStatusLabels: Record<string, string> = {
  not_sent: '未发送',
  sending: '发送中',
  sent: '已发送',
  failed: '发送失败',
  unknown: '结果未知',
};

const visibleRuns = computed(() =>
  runs.value
    .filter((r) => (r.status === 'ready' || r.status === 'finalized') && (r.artifact_count ?? 0) > 0)
    .slice(0, 10),
);

const targetArtifact = computed(() => mailTarget.value?.artifacts?.[0] || null);

const canConfirmSend = computed(() =>
  Boolean(
    mailTarget.value
      && targetArtifact.value
      && weeklyEnabled.value
      && targetArtifact.value.send_status === 'not_sent'
      && sendRecipientsText.value.trim()
      && !sendBusy.value,
  ),
);

function formatGeneratedAt(run: ReportRunSummary): string {
  const raw = run.updated_at || run.created_at;
  if (!raw) return '—';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return raw;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

function parseList(raw: string): string[] {
  return Array.from(new Set(raw.split(/[,;\n，；\s]+/).map((s) => s.trim()).filter(Boolean)));
}

function readStoredNewRunIds(): string[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(NEW_RUNS_STORAGE_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : [];
  } catch {
    return [];
  }
}

function saveNewRunIds(ids: string[]) {
  newRunIds.value = ids;
  try {
    localStorage.setItem(NEW_RUNS_STORAGE_KEY, JSON.stringify(ids));
  } catch {
    return;
  }
}

function clearNewRun(id: string) {
  if (newRunIds.value.includes(id)) {
    saveNewRunIds(newRunIds.value.filter((item) => item !== id));
  }
}

async function loadRunList() {
  listLoading.value = true;
  listError.value = '';
  try {
    const res = await listReportRuns();
    runs.value = res.data.items || [];
    const existingIds = new Set(runs.value.map((r) => r.id));
    const remainingNewIds = newRunIds.value.filter((id) => existingIds.has(id));
    if (remainingNewIds.length !== newRunIds.value.length) {
      saveNewRunIds(remainingNewIds);
    }
  } catch (err) {
    listError.value = errorMessage(err, '周报清单加载失败');
  } finally {
    listLoading.value = false;
  }
}

function openGenerateDialog() {
  if (genBusy.value || !reportDate.value) return;
  genError.value = '';
  genDialogOpen.value = true;
}

function onGenerateDialogOpenChange(value: boolean) {
  if (!value && genBusy.value) return;
  genDialogOpen.value = value;
}

async function runGenerate() {
  if (genBusy.value || !reportDate.value) return;
  const targetDate = reportDate.value;
  genBusy.value = true;
  genError.value = '';
  try {
    const created = await createReportRun(targetDate);
    const runId = created.data.id;
    const generated = await withAiBusy(
      { title: 'AI 正在撰写周报叙述', description: '模型正在根据本周事实数据生成周报各栏目内容，完成后自动打开周报' },
      () => generateReportRun(
        runId,
        { use_ai: true, approve_external: true },
        created.data.revision,
      ),
    );
    await finalizeReportRun(runId, generated.data.revision, { scope_hash: generated.data.scope_hash });
    await loadRunList();
    saveNewRunIds(Array.from(new Set([...newRunIds.value, runId])));
    genDialogOpen.value = false;
    toast.success('周报已生成');
  } catch (err) {
    genError.value = errorMessage(err, '周报生成失败');
  } finally {
    genBusy.value = false;
  }
}

async function onDownload(item: ReportRunSummary) {
  if (downloadBusyId.value) return;
  downloadBusyId.value = item.id;
  try {
    const res = await getReportRun(item.id);
    const artifact = res.data.artifacts[0];
    if (!artifact) {
      toast.error('该周报暂无下载产物', undefined, () => void onDownload(item));
      return;
    }
    const link = document.createElement('a');
    link.href = reportDownloadUrl(artifact.id);
    link.download = `report-${res.data.report_date}.html`;
    link.target = '_self';
    document.body.appendChild(link);
    link.click();
    link.remove();
    clearNewRun(item.id);
  } catch (err) {
    toast.error(errorMessage(err, '周报下载失败'), undefined, () => void onDownload(item));
  } finally {
    downloadBusyId.value = null;
  }
}

async function loadDeliveryRouting() {
  try {
    const smtp = await getSmtpSettings();
    smtpAuthorized.value = smtp.data.authorized_recipients || [];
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

async function openSendDialog(item: ReportRunSummary) {
  if (mailLoadingId.value || sendBusy.value) return;
  mailLoadingId.value = item.id;
  try {
    const [detailRes] = await Promise.all([getReportRun(item.id), loadDeliveryRouting()]);
    const detail = detailRes.data;
    const artifact = detail.artifacts[0];
    if (!artifact) {
      toast.error('该周报暂无邮件产物');
      return;
    }
    mailTarget.value = detail;
    const defaults = weeklyRecipients.value.length
      ? weeklyRecipients.value
      : smtpAuthorized.value.length
        ? smtpAuthorized.value
        : artifact.recipient_snapshot || [];
    sendRecipientsText.value = defaults.join(', ');
    sendError.value = '';
    sendDialogOpen.value = true;
  } catch (err) {
    toast.error(errorMessage(err, '周报信息读取失败'), undefined, () => void openSendDialog(item));
  } finally {
    mailLoadingId.value = null;
  }
}

async function refreshAfterSend(runId: string) {
  await Promise.all([
    getReportRun(runId)
      .then((res) => { mailTarget.value = res.data; })
      .catch(() => undefined),
    loadRunList(),
  ]);
}

async function onSendConfirm() {
  const run = mailTarget.value;
  const artifact = targetArtifact.value;
  if (!run || !artifact || sendBusy.value) return;
  const recipients = parseList(sendRecipientsText.value);
  if (!recipients.length) {
    sendError.value = '收件人列表不能为空';
    return;
  }
  sendBusy.value = true;
  sendError.value = '';
  try {
    const cc = [...weeklyCc.value];
    const proof = await issueReportProof(run.id, { artifact_id: artifact.id, kind: 'send', recipients, cc });
    const res = await sendReportArtifact(artifact.id, {
      confirm_send: true,
      send_proof: proof.data.proof,
      recipients,
      cc,
    });
    if (res.data.send_status === 'sent') clearNewRun(run.id);
    sendDialogOpen.value = false;
    toast.success(res.data.send_status === 'sent' ? '周报邮件已发送' : `投递状态：${sendStatusLabels[res.data.send_status] || res.data.send_status}`);
    await refreshAfterSend(run.id);
  } catch (err) {
    sendError.value = errorMessage(err, '发送失败');
    await refreshAfterSend(run.id);
  } finally {
    sendBusy.value = false;
  }
}

function openDeleteDialog(item: ReportRunSummary) {
  deleteTarget.value = item;
  deleteError.value = '';
  deleteDialogOpen.value = true;
}

async function confirmDelete() {
  const target = deleteTarget.value;
  if (!target || deleteBusy.value) return;
  deleteBusy.value = true;
  deleteError.value = '';
  try {
    await deleteReportRun(target.id);
    clearNewRun(target.id);
    deleteDialogOpen.value = false;
    if (mailTarget.value?.id === target.id) {
      mailTarget.value = null;
      sendDialogOpen.value = false;
    }
    toast.success('周报已删除');
    await loadRunList();
  } catch (err) {
    deleteError.value = errorMessage(err, '删除失败');
  } finally {
    deleteBusy.value = false;
  }
}

onMounted(() => {
  document.title = '周报中心 · 项目进展看板';
  void loadDeliveryRouting();
  void loadRunList();
});
</script>

<template>
  <div class="rep-v1-page" data-view="reports">
    <header class="ui-page-header-shell rep-header-shell">
      <UiPageHeader title="周报中心" main-class="rep-titlebar">
        <template #icon>
          <span class="ui-page-header-icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path d="M4 19.5h16" /><path d="M7 16v-5" /><path d="M12 16V6.5" /><path d="M17 16v-8" /></svg>
          </span>
        </template>
      </UiPageHeader>
    </header>
    <main class="rep-shell rep-main">

      <section class="surface-card rep-card gen-card" aria-labelledby="gen-title">
        <h2 id="gen-title">生成周报</h2>
        <form class="gen-form" @submit.prevent="openGenerateDialog">
          <div class="date-field">
            <label for="report-date">汇报日期</label>
            <input
              id="report-date"
              v-model="reportDate"
              type="date"
              min="1900-01-01"
              max="9997-12-31"
              required
              :disabled="genBusy"
              data-testid="report-date"
            >
          </div>
          <button
            type="submit"
            class="rep-primary-btn"
            :disabled="genBusy || !reportDate"
            :aria-busy="genBusy || undefined"
            data-testid="generate-weekly-btn"
          >
            生成周报
          </button>
        </form>
      </section>

      <section class="surface-card rep-card list-card" aria-labelledby="list-title" :aria-busy="listLoading || undefined">
        <div class="list-head">
          <h2 id="list-title">周报清单</h2>
          <span v-if="listLoading && visibleRuns.length" class="list-sync" role="status">正在刷新…</span>
        </div>

        <div v-if="listError" class="list-error" role="alert" data-testid="list-error">
          <span>{{ listError }}</span>
          <UiButton variant="secondary" size="sm" class="rep-action-btn" :loading="listLoading" data-testid="list-retry-btn" @click="loadRunList">重试</UiButton>
        </div>

        <div v-if="listLoading && !visibleRuns.length" class="list-feedback" role="status" data-testid="list-loading">
          正在加载周报…
        </div>
        <p v-else-if="!listError && !visibleRuns.length" class="list-feedback empty-text" data-testid="report-empty">暂无周报</p>

        <table v-if="visibleRuns.length" class="rep-table" data-testid="recent-runs">
          <thead>
            <tr><th scope="col">汇报日期</th><th scope="col">生成时间</th><th scope="col">操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in visibleRuns" :key="r.id" :data-run-id="r.id">
              <td class="date-cell" data-label="汇报日期">{{ r.report_date }}</td>
              <td class="time-cell" data-label="生成时间">{{ formatGeneratedAt(r) }}</td>
              <td class="ops-cell" data-label="操作">
                <div class="rep-actions">
                  <a
                    class="ui-btn ui-btn--secondary ui-btn--sm rep-action-btn rep-preview-btn"
                    :href="reportHtmlUrl(r.id)"
                    target="_blank"
                    rel="noopener noreferrer"
                    :aria-label="'预览 ' + r.report_date"
                    :data-testid="'preview-run-' + r.id"
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12s3.5-6.5 9.5-6.5 9.5 6.5 9.5 6.5-3.5 6.5-9.5 6.5S2.5 12 2.5 12Z" /><circle cx="12" cy="12" r="2.8" /></svg>
                    预览
                  </a>
                  <UiButton
                    variant="secondary"
                    size="sm"
                    class="rep-action-btn"
                    :loading="downloadBusyId === r.id"
                    :disabled="!r.artifact_count"
                    aria-label="下载"
                    :data-testid="'download-run-' + r.id"
                    @click="onDownload(r)"
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11m0 0-4-4m4 4 4-4M5 20h14" /></svg>
                    下载
                  </UiButton>
                  <UiButton
                    variant="secondary"
                    size="sm"
                    class="rep-action-btn"
                    :loading="mailLoadingId === r.id"
                    aria-label="邮件"
                    :data-testid="'email-run-' + r.id"
                    @click="openSendDialog(r)"
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m3 7 9 6 9-6" /></svg>
                    邮件
                  </UiButton>
                  <UiButton
                    variant="secondary"
                    size="sm"
                    class="rep-action-btn rep-delete-btn"
                    :aria-label="'删除 ' + r.report_date"
                    :data-testid="'delete-run-' + r.id"
                    @click="openDeleteDialog(r)"
                  >
                    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13" /></svg>
                    删除
                  </UiButton>
                  <span
                    v-if="newRunIds.includes(r.id)"
                    class="new-run-badge"
                    aria-label="新周报，尚未下载或发送"
                    :data-testid="'new-run-' + r.id"
                  >
                    <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2l1.7 4.1 4.3.3-3.3 2.8 1.1 4.2L8 11l-3.8 2.4 1.1-4.2L2 6.4l4.3-.3L8 2z" /></svg>
                    NEW
                  </span>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </section>
    </main>

    <UiDialog
      :open="genDialogOpen"
      title="生成周报"
      size="sm"
      :close-on-overlay="false"
      @update:open="onGenerateDialogOpenChange"
    >
      <div
        class="rep-dialog-body generate-dialog-body"
        :class="{ 'gen-busy': genBusy }"
        :aria-busy="genBusy"
        data-testid="generate-dialog"
      >
        <template v-if="genBusy">
          <p class="generate-date">汇报日期：{{ reportDate }}</p>
          <p class="generate-busy-text" role="status">
            <svg class="rep-spinner" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9" /></svg>
            正在生成周报，请稍候…
          </p>
        </template>
        <template v-else-if="genError">
          <p class="generate-date">汇报日期：{{ reportDate }}</p>
          <p class="rep-error-text" role="alert" data-testid="generate-error">{{ genError }}</p>
        </template>
        <p v-else class="generate-date">汇报日期：{{ reportDate }}</p>
      </div>
      <template #footer>
        <template v-if="genError && !genBusy">
          <UiButton variant="secondary" data-testid="generate-close-btn" @click="onGenerateDialogOpenChange(false)">关闭</UiButton>
          <UiButton variant="primary" data-testid="generate-retry-btn" @click="runGenerate">重试</UiButton>
        </template>
        <template v-else>
          <UiButton variant="secondary" :disabled="genBusy" @click="onGenerateDialogOpenChange(false)">取消</UiButton>
          <UiButton variant="primary" :disabled="genBusy" data-testid="generate-confirm-btn" @click="runGenerate">确认生成</UiButton>
        </template>
      </template>
    </UiDialog>

    <UiDialog v-model:open="sendDialogOpen" title="发送周报邮件" size="sm" :close-on-overlay="!sendBusy">
      <div class="rep-dialog-body send-dialog-body">
        <label class="rep-field-label" for="send-recipients-input">
          收件人（须在 SMTP 授权名单内）
          <textarea
            id="send-recipients-input"
            v-model="sendRecipientsText"
            rows="3"
            maxlength="26000"
            autocomplete="off"
            spellcheck="false"
            :disabled="sendBusy"
            data-testid="send-recipients"
          ></textarea>
        </label>
        <p v-if="targetArtifact && targetArtifact.send_status !== 'not_sent'" class="rep-dialog-note" role="status">
          投递状态：{{ sendStatusLabels[targetArtifact.send_status] || targetArtifact.send_status }}
        </p>
        <p v-if="!weeklyEnabled" class="rep-error-text" role="alert">周报邮件投递未启用，请在配置中心开启</p>
        <p v-if="sendError" class="rep-error-text" role="alert" data-testid="send-error">{{ sendError }}</p>
      </div>
      <template #footer>
        <UiButton variant="secondary" :disabled="sendBusy" data-testid="send-cancel-btn" @click="sendDialogOpen = false">取消</UiButton>
        <UiButton variant="primary" :loading="sendBusy" :disabled="!canConfirmSend" data-testid="send-confirm-btn" @click="onSendConfirm">确认发送</UiButton>
      </template>
    </UiDialog>

    <UiDialog v-model:open="deleteDialogOpen" title="删除周报" size="sm" :close-on-overlay="!deleteBusy">
      <div class="rep-dialog-body delete-dialog-body">
        <p>确定删除以下周报吗？</p>
        <p class="delete-date">汇报日期：{{ deleteTarget?.report_date }}</p>
        <p class="delete-warning">删除后无法恢复。</p>
        <p v-if="deleteError" class="rep-error-text" role="alert" data-testid="delete-error">{{ deleteError }}</p>
      </div>
      <template #footer>
        <UiButton variant="secondary" :disabled="deleteBusy" data-testid="delete-cancel-btn" @click="deleteDialogOpen = false">取消</UiButton>
        <UiButton variant="danger" :loading="deleteBusy" data-testid="delete-confirm-btn" @click="confirmDelete">确认删除</UiButton>
      </template>
    </UiDialog>
  </div>
</template>
