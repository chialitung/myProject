import { apiClient, createUuid, formatIfMatch, readCookie } from './client';
import type { RequestOptions } from './client';
import { trackWorkspaceRevision } from './modules';

export interface ReportRunSummary {
  id: string;
  report_date: string;
  scope_hash: string;
  status: string;
  quality_review: string;
  model?: string;
  prompt_version?: string;
  revision: number;
  created_at?: string;
  updated_at?: string;
  slot_count?: number;
  artifact_count?: number;
}

export interface ReportSlot {
  run_id?: string;
  slot_key: string;
  title: string;
  narrative_md: string;
  edited_by_user: number | boolean;
  version: number;
  source_hash?: string;
  facts?: Record<string, unknown>;
  run_revision?: number;
}

export interface ReportArtifact {
  id: string;
  run_id: string;
  artifact_sha: string;
  send_status: string;
  recipient_snapshot: string[];
  created_at?: string;
  sent_at?: string | null;
}

export interface ReportRunDetail extends ReportRunSummary {
  facts: Record<string, unknown>;
  slots: ReportSlot[];
  artifacts: ReportArtifact[];
  ungrounded_numbers?: unknown[];
}

function revOpt(rev: number | string): RequestOptions {
  return { ifMatch: rev, headers: { 'If-Match': formatIfMatch(rev) } };
}

function track<T>(p: Promise<import('./client').ApiResult<T>>) {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function listReportRuns() {
  return track(apiClient.get<{ items: ReportRunSummary[] }>('/reports/runs'));
}

export function createReportRun(reportDate: string, businessDate?: string) {
  return track(apiClient.post<ReportRunDetail>('/reports/runs', {
    report_date: reportDate,
    ...(businessDate ? { business_date: businessDate } : {}),
  }));
}

export function getReportRun(runId: string) {
  return track(apiClient.get<ReportRunDetail>(`/reports/runs/${encodeURIComponent(runId)}`));
}

export function deleteReportRun(runId: string) {
  return track(apiClient.del<{ id: string; deleted: boolean }>(
    `/reports/runs/${encodeURIComponent(runId)}`,
    undefined,
    { skipIfMatch: true },
  ));
}

export function patchReportSlot(runId: string, slotKey: string, narrativeMd: string, runRev: number) {
  return track(apiClient.patch<ReportSlot>(
    `/reports/runs/${encodeURIComponent(runId)}/slots/${encodeURIComponent(slotKey)}`,
    { narrative_md: narrativeMd },
    revOpt(runRev),
  ));
}

export function generateReportRun(runId: string, body: { use_ai: boolean; approve_external?: boolean }, runRev: number) {
  return track(apiClient.post<ReportRunDetail>(
    `/reports/runs/${encodeURIComponent(runId)}/generate`,
    body,
    { ...revOpt(runRev), timeoutMs: 90000 },
  ));
}

export function finalizeReportRun(runId: string, runRev: number, body: { scope_hash?: string; recipients?: string[] } = {}) {
  return track(apiClient.post<{ run_id: string; status: string; artifacts: ReportArtifact[] }>(
    `/reports/runs/${encodeURIComponent(runId)}/finalize`,
    body,
    revOpt(runRev),
  ));
}

export function issueReportProof(runId: string, body: { artifact_id: string; kind: 'eml' | 'send'; recipients?: string[]; cc?: string[] }) {
  return track(apiClient.post<{ proof: string; expires_at: string; kind: string }>(
    `/reports/runs/${encodeURIComponent(runId)}/proof`,
    body,
  ));
}

export function sendReportArtifact(artifactId: string, body: { confirm_send: true; send_proof: string; recipients: string[]; cc?: string[] }) {
  return track(apiClient.post<{ send_status: string; artifact_id: string }>(
    `/reports/artifacts/${encodeURIComponent(artifactId)}/send`,
    body,
    { timeoutMs: 45000 },
  ));
}

export interface WeeklyMailSettings {
  recipients: string[];
  cc: string[];
  enabled: boolean;
  revision: number;
  effective_recipients: string[];
  smtp_changed: boolean;
  smtp_authorized_recipients?: string[];
}

export function getWeeklyMailSettings() {
  return track(apiClient.get<WeeklyMailSettings>('/settings/weekly-mail'));
}

export function reportDownloadUrl(artifactId: string): string {
  return `/api/v2/reports/artifacts/${encodeURIComponent(artifactId)}/download`;
}

export function reportHtmlUrl(runId: string): string {
  return `/api/v2/reports/runs/${encodeURIComponent(runId)}/html`;
}

export async function exportReportEml(
  artifactId: string,
  proof: string,
  extra: { recipients?: string[]; cc?: string[] } = {},
): Promise<Blob> {
  await apiClient.ensureSession();
  const csrf = readCookie('tm2_csrf') ?? '';
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'message/rfc822',
    'X-Requested-With': 'XMLHttpRequest',
    'Idempotency-Key': createUuid(),
  };
  if (csrf) headers['X-CSRF-Token'] = csrf;
  const body: Record<string, unknown> = { confirm_send: false, proof };
  if (extra.recipients !== undefined) body.recipients = extra.recipients;
  if (extra.cc !== undefined) body.cc = extra.cc;
  const response = await fetch(`${apiClient.baseUrl}/reports/artifacts/${encodeURIComponent(artifactId)}/eml`, {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const parsed = await response.json().catch(() => null) as { error?: { code?: string; message?: string } } | null;
    const { ApiError } = await import('./client');
    throw new ApiError(response.status, parsed?.error?.code ?? `http_${response.status}`, parsed?.error?.message ?? '导出邮件草稿失败');
  }
  return response.blob();
}

export function triggerBlobDownload(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName;
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
