export interface ViewExtrasHandler {
  getConfig: () => Record<string, unknown>;
  applyConfig: (config: Record<string, unknown>) => void;
}

const handlers = new Map<string, ViewExtrasHandler>();

export function registerViewExtras(viewKind: string, handler: ViewExtrasHandler): void {
  handlers.set(viewKind, handler);
}

export function unregisterViewExtras(viewKind: string, handler: ViewExtrasHandler): void {
  if (handlers.get(viewKind) === handler) handlers.delete(viewKind);
}

export function collectViewExtras(viewKind: string): Record<string, unknown> {
  return handlers.get(viewKind)?.getConfig() ?? {};
}

export function applyViewExtras(viewKind: string, config: Record<string, unknown>): void {
  handlers.get(viewKind)?.applyConfig(config);
}

export async function loadSavedViewLayout(viewId: string): Promise<Record<string, unknown> | null> {
  try {
    const { fetchViews } = await import('../../api/modules');
    const res = await fetchViews();
    const found = res.data.find((v) => v.id === viewId);
    return found ? (found.config ?? null) : null;
  } catch {
    return null;
  }
}
