export interface HomeProject {
  id: number;
  name: string;
  description?: string;
  status?: string;
  startDate?: string | null;
  endDate?: string | null;
  timezone?: string;
}

export interface HomeModule {
  id: number;
  projectId?: number;
  code?: string | null;
  name: string;
  source?: string | null;
  note?: string | null;
  keyFeatures?: string[];
  orderNo?: number | null;
  archived?: boolean | number;
}

export interface HomeStage {
  id: number;
  moduleId: number;
  seq: number;
  stageKey: string;
  name?: string | null;
  status: string;
  planStart?: string | null;
  planEnd?: string | null;
  actualStart?: string | null;
  actualEnd?: string | null;
  progress?: number;
  isEstimated?: number | boolean;
  nextAction?: string | null;
  note?: string | null;
  archived?: boolean | number;
  orderNo?: number | null;
  owner?: string;
}

export interface HomeProgress {
  id?: number | string;
  date?: string;
  entry_date?: string;
  body: string;
  createdSeq?: number;
}

export interface HomeTask {
  id: number;
  moduleId?: number | null;
  stageId?: number | null;
  title: string;
  detail?: string;
  status: string;
  owner?: string;
  planStart?: string | null;
  dueDate?: string | null;
  actualDate?: string | null;
  result?: string;
  needInfo?: number | boolean;
  orderNo?: number;
  createdAt?: string;
  progress?: HomeProgress[];
  sourceProgress?: unknown;
}

export interface HomeRisk {
  id: number;
  moduleId?: number | null;
  stageId?: number | null;
  taskId?: number | null;
  title: string;
  desc?: string;
  action?: string;
  owner?: string;
  due?: string | null;
  status: string;
  note?: string;
  createdAt?: string;
  resolvedAt?: string | null;
}

export interface HomeAgenda {
  id: number;
  moduleId?: number | null;
  stageId?: number | null;
  type: string;
  title: string;
  detail?: string;
  status: string;
  owner?: string;
  dueDate?: string | null;
  doneDate?: string | null;
  conclusion?: string;
  completionTaskId?: number | null;
  completionTaskPending?: number | boolean;
  createdAt?: string;
  taskIds?: number[];
  riskIds?: number[];
}

export interface HomeRecordLink {
  from: string;
  to: string;
  type: string;
  progressId?: string | number | null;
  notes?: unknown[];
}

export interface HomeStakeholder {
  id?: number;
  name: string;
  aliases?: string[];
  role?: string;
  active?: boolean | number;
  enabled?: boolean | number;
}

export interface HomeBoardData {
  today: string;
  project: HomeProject;
  modules: HomeModule[];
  stages: HomeStage[];
  tasks: HomeTask[];
  risks: HomeRisk[];
  agenda: HomeAgenda[];
  recordLinks: HomeRecordLink[];
  links?: Array<{ id?: number; from: number; to: number }>;
  stakeholders?: HomeStakeholder[];
}

export interface StageRowView extends HomeModule {
  stages: HomeStage[];
  completedCount: number;
  plannedCount: number;
  doneCount: number;
}

export interface MetricItem {
  label: string;
  rows: Array<HomeStage | HomeRisk>;
  tone: string;
  icon: string;
}

export interface RelationEdge {
  from: string;
  to: string;
  type: string;
  progressId: string | number | null;
  origin: string;
}
