export type PickerKind = 'task' | 'risk' | 'agenda';

export interface PickerCandidate {
  key: string;
  title: string;
  meta: string;
  moduleId: number | null;
  stageId: number | null;
}

export interface PickerGroup {
  kind: PickerKind;
  label: string;
  items: PickerCandidate[];
}

const GROUP_DEFS: Array<{ kind: PickerKind; label: string }> = [
  { kind: 'task', label: '工作项' },
  { kind: 'risk', label: '风险项' },
  { kind: 'agenda', label: '事项' },
];

export function groupFilteredPickerCandidates(
  source: Record<PickerKind, PickerCandidate[]>,
  options: { moduleId: string; stageId: string; query: string; excludedKeys: Set<string> },
): PickerGroup[] {
  const mid = options.moduleId ? Number(options.moduleId) : null;
  const sid = options.stageId ? Number(options.stageId) : null;
  const q = options.query.trim().toLowerCase();
  const groups: PickerGroup[] = [];
  for (const def of GROUP_DEFS) {
    const items = (source[def.kind] || []).filter((item) => {
      if (options.excludedKeys.has(item.key)) return false;
      if (mid != null && Number(item.moduleId) !== mid) return false;
      if (sid != null && Number(item.stageId) !== sid) return false;
      if (q && !item.title.toLowerCase().includes(q)) return false;
      return true;
    });
    if (items.length) groups.push({ kind: def.kind, label: def.label, items });
  }
  return groups;
}
