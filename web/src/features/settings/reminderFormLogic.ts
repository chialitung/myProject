export const WEEKDAY_OPTIONS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 1, label: '周一' },
  { value: 2, label: '周二' },
  { value: 3, label: '周三' },
  { value: 4, label: '周四' },
  { value: 5, label: '周五' },
  { value: 6, label: '周六' },
  { value: 7, label: '周日' },
];

export const REMINDER_VARIABLES: ReadonlyArray<{ key: string; token: string; label: string }> = [
  { key: 'project', token: '{{project}}', label: '项目名' },
  { key: 'date', token: '{{date}}', label: '日期' },
  { key: 'count', token: '{{count}}', label: '条数' },
  { key: 'items', token: '{{items}}', label: '条目列表' },
];

export interface ScheduleDraftInput {
  kind: string;
  time: string;
  timezone: string;
  days: number[];
}

export interface ScopeDraftInput {
  scopeMode: string;
  recipients: string;
  stakeholderIds: number[];
}

export interface ReminderPreviewData {
  date: string;
  schedule_matched: boolean;
  day_matched?: boolean;
  count: number;
  items: Array<{ id: number | string; title: string; kind?: string; type?: string }>;
  recipients: string[];
  subject: string;
  body: string;
}

export interface ReminderTemplateItem {
  id: string;
  name: string;
  schedule: { kind: string; time: string; timezone: string; days?: number[] };
  scope: Record<string, unknown>;
  template: { subject?: string; body?: string };
  is_preset: boolean;
}

export function parseAddressList(raw: string): string[] {
  return Array.from(new Set(raw.split(/[,，;；\s]+/).map((s) => s.trim()).filter(Boolean)));
}

export function normalizeCustomDays(days: number[]): number[] {
  return Array.from(new Set(days.filter((d) => Number.isInteger(d) && d >= 1 && d <= 7))).sort((a, b) => a - b);
}

export function buildSchedulePayload(input: ScheduleDraftInput): Record<string, unknown> {
  const base: Record<string, unknown> = {
    kind: input.kind || 'daily',
    time: input.time || '09:00',
    timezone: (input.timezone || 'Asia/Shanghai').trim() || 'Asia/Shanghai',
  };
  if (base.kind === 'custom') base.days = normalizeCustomDays(input.days);
  return base;
}

export function buildScopePayload(input: ScopeDraftInput): Record<string, unknown> {
  if (input.scopeMode === 'stakeholders') {
    const ids = Array.from(new Set(input.stakeholderIds.filter((n) => Number.isInteger(n) && n > 0))).sort((a, b) => a - b);
    return { mode: 'stakeholders', recipient_stakeholder_ids: ids };
  }
  const emails = parseAddressList(input.recipients);
  return { mode: 'explicit', recipients: emails, emails };
}

export function insertTokenAtCursor(
  text: string,
  token: string,
  selectionStart?: number | null,
  selectionEnd?: number | null,
): { value: string; caret: number } {
  const start = selectionStart === null || selectionStart === undefined ? text.length : Math.max(0, Math.min(selectionStart, text.length));
  const end = selectionEnd === null || selectionEnd === undefined ? start : Math.max(start, Math.min(selectionEnd, text.length));
  const value = `${text.slice(0, start)}${token}${text.slice(end)}`;
  return { value, caret: start + token.length };
}
