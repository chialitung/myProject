import type { ModuleNode, StageNode } from '../../api/types';

type CountLike = {
  total_count?: unknown;
  counts?: Record<string, number> | null;
  stages?: Array<Partial<StageNode> | null> | null;
};

function asNonNegativeNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value) && value >= 0) return value;
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value))) {
    const n = Number(value);
    if (n >= 0) return n;
  }
  return null;
}

export function stageTotalCount(stage: Partial<StageNode> | null | undefined): number {
  if (!stage || typeof stage !== 'object') return 0;
  const direct = asNonNegativeNumber((stage as CountLike).total_count);
  if (direct !== null) return direct;
  const counts = stage.counts;
  if (counts && typeof counts === 'object') {
    const total = asNonNegativeNumber(counts.total);
    if (total !== null) return total;
    return Object.values(counts).reduce((sum, value) => sum + (asNonNegativeNumber(value) ?? 0), 0);
  }
  return 0;
}

export function moduleTotalCount(mod: Partial<ModuleNode> | null | undefined): number {
  if (!mod || typeof mod !== 'object') return 0;
  const direct = asNonNegativeNumber((mod as CountLike).total_count);
  if (direct !== null) return direct;
  const counts = mod.counts;
  if (counts && typeof counts === 'object') {
    const total = asNonNegativeNumber(counts.total);
    if (total !== null) return total;
  }
  const stages = Array.isArray(mod.stages) ? mod.stages : [];
  if (stages.length) return stages.reduce<number>((sum, stage) => sum + stageTotalCount(stage), 0);
  return Object.values(counts ?? {}).reduce<number>((sum, value) => sum + (asNonNegativeNumber(value) ?? 0), 0);
}
