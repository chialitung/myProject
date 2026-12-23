export interface TableColumnDef {
  key: string;
  label: string;
  defaultWidth: number;
  editable?: boolean;
  editType?: 'text' | 'date' | 'select';
  field?: string;
}

export interface ColumnConfigItem {
  key: string;
  visible: boolean;
  width: number;
}

export const TABLE_COLUMNS: TableColumnDef[] = [
  { key: 'title', label: '标题', defaultWidth: 300, editable: true, editType: 'text', field: 'title' },
  { key: 'kind', label: '类型', defaultWidth: 90 },
  { key: 'status', label: '状态', defaultWidth: 116, editable: true, editType: 'select', field: 'status' },
  { key: 'owner', label: '负责人', defaultWidth: 120, editable: true, editType: 'text', field: 'owner' },
  { key: 'module_id', label: '模块', defaultWidth: 150, editable: true, editType: 'select', field: 'module_id' },
  { key: 'stage_id', label: '阶段', defaultWidth: 140, editable: true, editType: 'select', field: 'stage_id' },
  { key: 'plan_start', label: '计划开始', defaultWidth: 124, editable: true, editType: 'date', field: 'plan_start' },
  { key: 'due_date', label: '截止日期', defaultWidth: 124, editable: true, editType: 'date', field: 'due_date' },
  { key: 'actual_date', label: '完成日期', defaultWidth: 120, editable: true, editType: 'date', field: 'actual_date' },
  { key: 'id', label: 'ID', defaultWidth: 80 },
];

export const COLUMN_STORAGE_KEY = 'tm2.table.columns.v1';

export function defaultColumnConfig(): ColumnConfigItem[] {
  return TABLE_COLUMNS.map((c) => ({
    key: c.key,
    visible: ['title', 'kind', 'status', 'owner', 'module_id', 'due_date', 'plan_start'].includes(c.key),
    width: c.defaultWidth,
  }));
}

export function normalizeColumnConfig(raw: unknown): ColumnConfigItem[] {
  const def = defaultColumnConfig();
  if (!Array.isArray(raw)) return def;
  const byKey = new Map<string, Partial<ColumnConfigItem>>();
  for (const item of raw) {
    if (item && typeof item.key === 'string') byKey.set(item.key, item as Partial<ColumnConfigItem>);
  }
  const ordered: ColumnConfigItem[] = [];
  for (const item of raw) {
    const k = (item as ColumnConfigItem)?.key;
    const base = def.find((d) => d.key === k);
    if (base && !ordered.some((o) => o.key === k)) {
      const patch = byKey.get(k) ?? {};
      ordered.push({
        key: k,
        visible: typeof patch.visible === 'boolean' ? patch.visible : base.visible,
        width: typeof patch.width === 'number' && patch.width >= 64 && patch.width <= 600 ? Math.round(patch.width) : base.width,
      });
    }
  }
  for (const base of def) if (!ordered.some((o) => o.key === base.key)) ordered.push(base);
  return ordered;
}

export function loadColumnConfig(storage?: Pick<Storage, 'getItem'> | null): ColumnConfigItem[] {
  const st = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  if (!st) return defaultColumnConfig();
  try {
    const raw = st.getItem(COLUMN_STORAGE_KEY);
    return raw ? normalizeColumnConfig(JSON.parse(raw)) : defaultColumnConfig();
  } catch {
    return defaultColumnConfig();
  }
}

export function saveColumnConfig(config: ColumnConfigItem[], storage?: Pick<Storage, 'setItem'> | null): void {
  const st = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
  if (!st) return;
  try {
    st.setItem(COLUMN_STORAGE_KEY, JSON.stringify(config));
  } catch {
    // storage full or unavailable
  }
}

export function moveColumnKey(config: ColumnConfigItem[], index: number, delta: number): ColumnConfigItem[] {
  const target = index + delta;
  if (target < 0 || target >= config.length || index < 0 || index >= config.length) return config.slice();
  const next = config.slice();
  const [removed] = next.splice(index, 1);
  next.splice(target, 0, removed);
  return next;
}

export function replaceRowByKey<T extends { kind: string; id: number }>(rows: T[], nextRow: T): T[] {
  const key = `${nextRow.kind}:${nextRow.id}`;
  const idx = rows.findIndex((r) => `${r.kind}:${r.id}` === key);
  if (idx < 0) return rows;
  const next = rows.slice();
  next[idx] = nextRow;
  return next;
}
