import { apiClient } from './client';
import type { ApiResult } from './client';
import { freshWorkspaceRevision } from './ai';
import { trackWorkspaceRevision } from './modules';

export interface FutureModule {
  id: number;
  name: string;
  deleted: boolean;
}

function track<T>(p: Promise<ApiResult<T>>) {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function fetchFutureModules() {
  return track(apiClient.get<{ items: FutureModule[] }>('/future-modules'));
}

export async function createFutureModule(name: string, rev?: number) {
  const currentRev = rev ?? (await freshWorkspaceRevision());
  return track(apiClient.post<FutureModule>('/future-modules', { name: name.trim() }, { ifMatch: currentRev }));
}

export async function renameFutureModule(id: number, name: string, rev?: number) {
  const currentRev = rev ?? (await freshWorkspaceRevision());
  return track(apiClient.patch<FutureModule>(`/future-modules/${id}`, { name: name.trim() }, { ifMatch: currentRev }));
}

export async function deleteFutureModule(id: number, rev?: number) {
  const currentRev = rev ?? (await freshWorkspaceRevision());
  return track(apiClient.post<{ id: number; deleted: true }>(`/future-modules/${id}/delete`, {}, { ifMatch: currentRev }));
}
