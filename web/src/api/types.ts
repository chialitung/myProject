export type RecordKind = 'task' | 'risk' | 'agenda';
export type TaskStatus = 'todo' | 'doing' | 'done';
export type RiskStatus = 'open' | 'doing' | 'resolved' | 'ignored';
export type AgendaStatus = 'open' | 'doing' | 'done';
export type RecordStatus = TaskStatus | RiskStatus | AgendaStatus;
export type AgendaType = 'report' | 'communicate' | 'decide';
export type StageKey = 'product' | 'ui' | 'fs' | 'dev' | 'st' | 'uat' | 'deploy';
export type StageStatus = 'not_started' | 'in_progress' | 'done' | 'blocked' | 'na';
export type LinkType = 'related' | 'depends' | 'progress' | 'next';
export type ViewKind = 'workbench' | 'kanban' | 'table' | 'gantt' | 'graph' | 'dashboard';
export type ThemeName = 'jade' | 'cranberry' | 'jade-dark' | 'cranberry-dark';

export interface Envelope<T> {
  data: T;
  revision: number;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown> | null;
    request_id?: string;
  };
}

export interface Project {
  id: number;
  name: string;
  description?: string;
  status?: string;
  start_date?: string | null;
  end_date?: string | null;
  timezone?: string;
  updated_at?: string;
}

export interface StageNode {
  id: number;
  module_id: number;
  seq?: number;
  stage_key: StageKey;
  name: string;
  status: StageStatus;
  plan_start?: string | null;
  plan_end?: string | null;
  actual_start?: string | null;
  actual_end?: string | null;
  progress: number;
  next_action?: string | null;
  note?: string | null;
  is_estimated?: number | boolean;
  archived?: number | boolean;
  order_no: number;
  counts?: Record<string, number>;
  [key: string]: unknown;
}

export interface ModuleNode {
  id: number;
  project_id?: number;
  code?: string | null;
  name: string;
  source?: string | null;
  note?: string | null;
  order_no: number;
  archived?: number | boolean;
  stages: StageNode[];
  counts?: Record<string, number>;
  [key: string]: unknown;
}

export interface Stakeholder {
  id: number;
  name: string;
  role?: string;
  email?: string;
  note?: string;
  enabled?: number | boolean;
}

export interface RecordSummary {
  id: number;
  kind: RecordKind;
  title: string;
  status: RecordStatus;
  module_id?: number | null;
  stage_id?: number | null;
  owner?: string | null;
  order_no?: number;
  plan_start?: string | null;
  due_date?: string | null;
  actual_date?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  source_progress?: string | null;
  need_info?: number | boolean;
  archived?: number | boolean;
  revision: number;
  module_name?: string | null;
  stage_name?: string | null;
  stage_key?: StageKey | null;
  agenda_type?: AgendaType;
  [key: string]: unknown;
}

export interface ProgressEntry {
  id: string;
  date?: string;
  entry_date?: string;
  body: string;
  created_seq?: number | null;
}

export interface RecordLink {
  id?: number;
  src_kind: RecordKind;
  src_id: number;
  dst_kind: RecordKind;
  dst_id: number;
  type: LinkType;
  progress_id?: string | null;
  src_key?: string;
  dst_key?: string;
  [key: string]: unknown;
}

export interface RecordDetail extends RecordSummary {
  detail?: string;
  result?: string;
  description?: string;
  action?: string;
  note?: string;
  due?: string | null;
  resolved_at?: string | null;
  agenda_type?: AgendaType;
  conclusion?: string;
  done_date?: string | null;
  completion_task_id?: number | null;
  completion_task_pending?: number | boolean;
  task_ids?: number[];
  risk_ids?: number[];
  progress?: ProgressEntry[];
  links?: RecordLink[];
}

export interface PageInfo {
  next_cursor: string | null;
  has_more: boolean;
}

export interface Facets {
  status?: Record<string, number>;
  owner?: Record<string, number>;
  kind?: Record<string, number>;
  [key: string]: unknown;
}

export interface ListData<T> {
  items: T[];
  page: PageInfo;
  facets?: Facets;
}

export type ListResponse<T> = Envelope<ListData<T>>;

export interface SessionCapabilities {
  ai_enabled?: boolean;
  ai?: boolean;
  vector_enabled?: boolean;
  vector?: boolean;
  mail_enabled?: boolean;
  mail?: boolean;
  [key: string]: boolean | undefined;
}

export interface SessionData {
  csrf_token: string;
  capabilities?: SessionCapabilities;
  [key: string]: unknown;
}

export interface WorkspacePreferences {
  theme?: ThemeName;
  reduced_motion?: boolean;
  [key: string]: unknown;
}

export interface BootstrapData {
  project: Project | null;
  modules: ModuleNode[];
  stakeholders: Stakeholder[];
  preferences?: WorkspacePreferences;
  theme?: ThemeName;
  revision?: number;
}

export interface PrecheckIssue {
  field: string;
  severity: 'info' | 'warning' | 'error' | string;
  code: string;
  message: string;
}

export interface PrecheckDuplicate {
  kind: RecordKind;
  id: number;
  title: string;
  score: number;
  reason: string;
}

export interface PrecheckResult {
  issues: PrecheckIssue[];
  duplicates: PrecheckDuplicate[];
  can_save: boolean;
  check_ms: number;
}

export interface SavedView {
  id: string;
  name: string;
  view_kind: ViewKind;
  config_json: string | Record<string, unknown>;
  is_default?: number | boolean;
  updated_at?: string;
}

export interface GraphNode {
  id: string;
  kind: RecordKind | string;
  ref_id?: number | string;
  title: string;
  status?: string;
  module_id?: number | null;
  stage_key?: StageKey | null;
  x?: number;
  y?: number;
  [key: string]: unknown;
}

export interface GraphEdge {
  id?: string | number;
  source: string;
  target: string;
  type: LinkType | string;
  progress_id?: string | null;
  [key: string]: unknown;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated?: boolean;
  missing_endpoints?: string[];
}

export interface GanttRow {
  id: string;
  kind: 'module' | 'stage' | RecordKind | string;
  ref_id: number;
  parent_id?: number | null;
  title: string;
  plan_start?: string | null;
  plan_end?: string | null;
  due_date?: string | null;
  actual_start?: string | null;
  actual_end?: string | null;
  progress?: number;
  status?: string;
  stage_key?: StageKey;
  [key: string]: unknown;
}

export interface GanttDependency {
  from: string;
  to: string;
  type?: string;
  missing?: boolean;
}

export interface GanttData {
  rows: GanttRow[];
  dependencies?: GanttDependency[];
  edges?: GanttDependency[];
  window?: { start: string; end: string };
  [key: string]: unknown;
}

export interface RevisionNotice {
  revision: number;
  scopes?: string[];
  ids?: Array<string | number>;
  lastEventId?: string;
}
