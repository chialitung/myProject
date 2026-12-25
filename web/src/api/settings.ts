import { apiClient, formatIfMatch } from './client';
import type { RequestOptions } from './client';
import { trackWorkspaceRevision } from './modules';

export interface SmtpSettings {
  host: string;
  port: number;
  security: string;
  user: string;
  from_addr: string;
  has_password: boolean;
  authorized_recipients: string[];
  warning?: string;
  paused_plans?: string[];
  paused_count?: number;
}

export interface ReminderSchedule {
  kind: 'daily' | 'weekdays';
  time: string;
  timezone: string;
}

export interface ReminderPlan {
  id: string;
  name: string;
  enabled: boolean;
  schedule: ReminderSchedule;
  scope: { recipients?: string[]; [key: string]: unknown };
  template: { subject?: string; body?: string; [key: string]: unknown };
  authorized: boolean;
  pause_reason: string;
  revision: number;
  warning?: string;
}

export interface ReminderDelivery {
  id: number | string;
  plan_id?: string;
  slot_date?: string;
  status?: string;
  recipients?: string | string[];
  created_at?: string;
  sent_at?: string | null;
  error_message?: string | null;
  [key: string]: unknown;
}

export interface DiagnosticsData {
  database: Record<string, unknown> & { file_name?: string; size_bytes?: number; integrity_ok?: boolean; journal_mode?: string };
  job_queue: { by_status?: Record<string, number>; counts?: Record<string, number> };
  reminder_deliveries: { by_status?: Record<string, number>; counts?: Record<string, number> };
  ai_usage: { by_status?: Record<string, number>; unsettled_count?: number; unsettled?: number; [key: string]: unknown };
  knowledge: Record<string, unknown>;
  vector: Record<string, unknown>;
  filesystem: Record<string, unknown>;
  posix_permissions_effective: boolean;
  smtp_configured: boolean;
  warnings: string[];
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

export function getSmtpSettings() {
  return track(apiClient.get<SmtpSettings>('/settings/smtp'));
}

export function putSmtpSettings(body: Record<string, unknown>, rev?: number) {
  return track(apiClient.put<SmtpSettings>('/settings/smtp', body, rev !== undefined ? revOpt(rev) : {}));
}

export function listReminderPlans() {
  return track(apiClient.get<{ items: ReminderPlan[]; warning: string }>('/reminders/plans'));
}

export function createReminderPlan(body: Record<string, unknown>) {
  return track(apiClient.post<ReminderPlan>('/reminders/plans', body));
}

export function updateReminderPlan(id: string, body: Record<string, unknown>, rev: number) {
  return track(apiClient.patch<ReminderPlan>(`/reminders/plans/${encodeURIComponent(id)}`, body, revOpt(rev)));
}

export function deleteReminderPlan(id: string, rev: number) {
  return track(apiClient.post<Record<string, unknown>>(`/reminders/plans/${encodeURIComponent(id)}/delete`, {}, revOpt(rev)));
}

export function reauthorizeReminderPlan(id: string, rev: number) {
  return track(apiClient.post<ReminderPlan>(`/reminders/plans/${encodeURIComponent(id)}/reauthorize`, {}, revOpt(rev)));
}

export function listReminderDeliveries() {
  return track(apiClient.get<{ items: ReminderDelivery[]; total: number }>('/reminders/deliveries', { params: { limit: 50 } }));
}

export function tickReminders() {
  return track(apiClient.post<Record<string, number>>('/reminders/tick', {}));
}

export function getDiagnostics() {
  return track(apiClient.get<DiagnosticsData>('/diagnostics'));
}

export interface AutostartStatus {
  enabled: boolean;
  supported: boolean;
  platform: string;
  method: string;
}

export function getAutostartSettings() {
  return apiClient.get<AutostartStatus>('/settings/autostart');
}

export function putAutostartSettings(enabled: boolean) {
  return apiClient.put<AutostartStatus>('/settings/autostart', { enabled }, { skipIfMatch: true });
}

export function createExport(fmt: 'json' | 'xlsx') {
  return track(apiClient.post<{ file_name: string; download_url: string; size: number }>(`/exports/${fmt}`, {}));
}

export function createBackup() {
  return track(apiClient.post<{ backup_id: string; file_name: string; size: number; sha256: string }>('/backups', {}));
}

export function listBackups() {
  return track(apiClient.get<{ items: Array<{ file_name: string; size: number; created_at?: string }> }>('/backups'));
}

export function restoreCheckBackup(fileName: string) {
  return track(apiClient.post<{ ok: boolean; [key: string]: unknown }>('/backups/restore-check', { file_name: fileName }));
}

export function backupDownloadUrl(fileName: string): string {
  return `/api/v2/backups/${encodeURIComponent(fileName)}/download`;
}

export interface ImportSummary {
  modules: number;
  stages: number;
  tasks: number;
  risks: number;
  agendas: number;
  links: number;
  requirements: number;
}

export function previewImport(jsonData: string | Record<string, unknown>, mode: 'merge' | 'replace') {
  return track(apiClient.post<{ summary: ImportSummary; source_sha256: string; mode: string; issues?: unknown[] }>(
    '/import/preview',
    { json_data: jsonData, mode },
    { timeoutMs: 60000 },
  ));
}

export function applyImport(jsonData: string | Record<string, unknown>, mode: 'merge' | 'replace', confirmReplace: boolean, rev: number) {
  const body: Record<string, unknown> = { json_data: jsonData, mode };
  if (mode === 'replace') body.confirm_replace = confirmReplace;
  return track(apiClient.post<{ applied: Record<string, number>; backup_file: string; report: unknown }>(
    '/import/apply',
    body,
    { ...revOpt(rev), timeoutMs: 120000 },
  ));
}
