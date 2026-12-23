export const BOARD_PREF_STORAGE_KEY = 'tm-board-preferences';

export type WorkScope = 'all' | 'late' | 'week' | 'next';
export type AgendaOrder = 'new' | 'due';

export interface BoardPrefValues {
  workScope: WorkScope;
  agendaOrder: AgendaOrder;
}

export const DEFAULT_BOARD_PREFS: BoardPrefValues = { workScope: 'all', agendaOrder: 'new' };

const WORK_SCOPES: readonly WorkScope[] = ['all', 'late', 'week', 'next'];
const AGENDA_ORDERS: readonly AgendaOrder[] = ['new', 'due'];

export function isWorkScope(value: unknown): value is WorkScope {
  return typeof value === 'string' && (WORK_SCOPES as readonly string[]).includes(value);
}

export function isAgendaOrder(value: unknown): value is AgendaOrder {
  return typeof value === 'string' && (AGENDA_ORDERS as readonly string[]).includes(value);
}

export function normalizeBoardPrefs(raw: unknown): BoardPrefValues {
  const obj = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  return {
    workScope: isWorkScope(obj.workScope) ? obj.workScope : DEFAULT_BOARD_PREFS.workScope,
    agendaOrder: isAgendaOrder(obj.agendaOrder) ? obj.agendaOrder : DEFAULT_BOARD_PREFS.agendaOrder,
  };
}

export function parseStoredBoardPrefs(raw: string | null | undefined): BoardPrefValues | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    return normalizeBoardPrefs(parsed);
  } catch {
    return null;
  }
}

export function readStoredBoardPrefs(storage?: Pick<Storage, 'getItem'> | null): BoardPrefValues | null {
  try {
    const store = storage !== undefined
      ? storage
      : (typeof localStorage !== 'undefined' ? localStorage : null);
    return store ? parseStoredBoardPrefs(store.getItem(BOARD_PREF_STORAGE_KEY)) : null;
  } catch {
    return null;
  }
}

export function serializeStoredBoardPrefs(prefs: BoardPrefValues, previousRaw?: string | null): string {
  let base: Record<string, unknown> = {};
  if (previousRaw) {
    try {
      const parsed = JSON.parse(previousRaw) as unknown;
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        base = parsed as Record<string, unknown>;
      }
    } catch { /* ignore invalid previous value */ }
  }
  return JSON.stringify({ ...base, workScope: prefs.workScope, agendaOrder: prefs.agendaOrder });
}
