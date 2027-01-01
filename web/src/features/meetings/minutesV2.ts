import type { SummaryTierOption } from './MeetingAnalysisConfirm.vue';

export type V2Template = 'official' | 'quick_card' | 'behavior';
export type V2Scenario = 'general' | 'assessment' | 'shareholder' | 'supervision' | 'acceptance';

export interface GovTopic { title: string; content: string[]; refs: number[] }
export interface GovResolution { text: string; refs: number[] }
export interface GovTodo { desc: string; responsible: string; deadline: string; remark: string; refs: number[] }
export interface GovContent {
  topic: string; time: string; place: string; host: string;
  attendees: string[]; topics: GovTopic[]; resolutions: GovResolution[]; todos: GovTodo[];
}
export interface FooterInfo { recorder: string; org: string; date: string }

export interface QualityInfo {
  verdict: 'PASS' | 'REVIEW'; issues: string[]; warnings: string[];
  placeholder_count: number; placeholders: string[];
  resolution_count?: number; todo_count?: number; todo_complete_count?: number; note?: string;
}

export interface ContextQuote { id: number; timestamp: string; quote: string; label: string; speaker: number }
export interface BehaviorPattern {
  code: string; related_count: number; dimension: string; title: string; impact: string;
  id: number; timestamp: string; speaker: number; label: string; quote: string;
  context_quotes: ContextQuote[]; what: string; why: string; better: string;
  action: string; trigger: string; target: string;
}
export interface ParticipationRow { speaker: string; turns: number; avg_turn_chars: number; share_chars: number; share_words: number; question_ratio: number; is_target: boolean }
export interface HighlightItem { behavior_text: string; effect: string; evidence: Array<{ id: number; timestamp: string; quote: string; speaker: number; label: string }> }
export interface ListeningItem { ref: number; timestamp: string; heard: string; action: string; alternative: string; quote: string; speaker: number; label: string }
export interface KeyMetric { name: string; value: string; scope: string; ref: string; judgement: string }
export interface BehaviorReport {
  target_label: string;
  header: {
    target: string; scope: string; duration: string; dimensions: string[]; params: string;
    strength: string; strength_reason: string; stats_source: string; data_note: string;
  };
  participation_rows: ParticipationRow[]; reading_note: string;
  patterns: BehaviorPattern[]; highlights: HighlightItem[]; listening: ListeningItem[];
  key_metrics: KeyMetric[]; actions: Array<{ behavior: string; trigger: string; script: string; target: string }>;
  boundary: string;
}

export interface DraftV2 {
  id: string; revision: number; template: V2Template; scenario: V2Scenario;
  template_label: string; scenario_label: string;
  tier: string; model: string; generated: string; updated: string;
  stale: boolean; reviewed: boolean;
  content?: GovContent; footer?: FooterInfo;
  behavior?: BehaviorReport; stats?: Record<string, unknown>;
  behavior_meta?: { target_speaker: number; speaker_labels: Record<string, string>; dimensions: string[] };
  quality: QualityInfo;
  derived_from?: string;
  off_topic_ids?: number[];
  provenance?: { method?: string; note?: string; off_topic_rescued?: number; skipped_batches?: number[] };
}

export interface PresetDefaults {
  topic: string; time: string; place: string; host: string; attendees: string;
  footer: FooterInfo; meeting_date: string; import_time_note: string;
  target_speaker: number; speaker_labels: Record<string, string>;
  min_turn: number; filler_scope: 'both' | 'cn' | 'en';
}

export interface StatusV2 {
  tiers: SummaryTierOption[];
  templates: Array<{ key: V2Template; label: string }>;
  scenarios: Array<{ key: V2Scenario; label: string }>;
  dimensions: string[];
  preset: { template: V2Template; scenario: V2Scenario; reason: string; defaults: PresetDefaults };
  speaker_options: Array<{ value: number; label: string }>;
  drafts: DraftV2[];
  active_id: string | null;
  job: { state: 'idle' | 'running' | 'failed'; part?: number; total?: number; error?: string; stage?: string; started_at?: number; notice?: string; template?: V2Template; scenario?: V2Scenario };
}

export interface TopicEdit { title: string; contentText: string; refs: number[] }
export interface GovEditBuffer {
  topic: string; time: string; place: string; host: string; attendeesText: string;
  topics: TopicEdit[]; resolutions: Array<{ text: string; refs: number[] }>;
  todos: Array<{ desc: string; responsible: string; deadline: string; remark: string; refs: number[] }>;
}

export function splitPending(text: string): Array<{ text: string; pending: boolean }> {
  const parts = String(text ?? '').split(/(【待核[：:][^】]*】)/g);
  return parts.filter(p => p !== '').map(p => ({ text: p, pending: /^【待核[：:]/.test(p) }));
}

export function toEditBuffer(content: GovContent): GovEditBuffer {
  return {
    topic: content.topic || '', time: content.time || '', place: content.place || '', host: content.host || '',
    attendeesText: (content.attendees || []).join('、'),
    topics: (content.topics || []).map(t => ({ title: t.title, contentText: (t.content || []).join('\n'), refs: [...(t.refs || [])] })),
    resolutions: (content.resolutions || []).map(r => ({ text: r.text, refs: [...(r.refs || [])] })),
    todos: (content.todos || []).map(t => ({ ...t, refs: [...(t.refs || [])] })),
  };
}

export function fromEditBuffer(buf: GovEditBuffer): GovContent {
  return {
    topic: buf.topic.trim(), time: buf.time.trim(), place: buf.place.trim(), host: buf.host.trim(),
    attendees: buf.attendeesText.split(/[、，,；;\n]+/).map(s => s.trim()).filter(Boolean),
    topics: buf.topics.map(t => ({
      title: t.title.trim(),
      content: t.contentText.split('\n').map(s => s.trim()).filter(Boolean),
      refs: [...t.refs],
    })).filter(t => t.title || t.content.length),
    resolutions: buf.resolutions.map(r => ({ text: r.text.trim(), refs: [...r.refs] })).filter(r => r.text),
    todos: buf.todos.map(t => ({
      desc: t.desc.trim(), responsible: t.responsible.trim(), deadline: t.deadline.trim(),
      remark: t.remark.trim(), refs: [...t.refs],
    })).filter(t => t.desc),
  };
}

export function bufferSnapshot(buf: GovEditBuffer, footer: FooterInfo): string {
  return JSON.stringify(fromEditBuffer(buf)) + '|' + JSON.stringify(footer);
}

export function draftOptionLabel(draft: DraftV2, index: number): string {
  const time = draft.generated ? new Date(draft.generated).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
  return `${index} · ${draft.template_label}${draft.template !== 'behavior' ? ' · ' + draft.scenario_label : ''} · ${time}`;
}
