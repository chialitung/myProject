import { apiClient, formatIfMatch } from './client';
import type { RequestOptions } from './client';
import { trackWorkspaceRevision } from './modules';

export type RequirementStatus = 'review' | 'scheduled' | 'deferred' | 'discarded';
export type RequirementLinkType = 'contains' | 'depends' | 'evolves' | 'replaces' | 'duplicate';

export interface RequirementItem {
  id: string;
  title: string;
  requester: string;
  proposed_at: string;
  description: string;
  status: RequirementStatus | string;
  version: string;
  reason: string;
  module_id: number | null;
  progress: Array<{ id: string; date: string; body: string }>;
}

export interface RequirementLink {
  from: string;
  to: string;
  type: RequirementLinkType | string;
}

function revOpt(rev: number | string): RequestOptions {
  return { ifMatch: rev, headers: { 'If-Match': formatIfMatch(rev) } };
}

function track<T>(p: Promise<import('./client').ApiResult<T>>) {
  return p.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function fetchRequirements() {
  return track(apiClient.get<{ items: RequirementItem[]; links: RequirementLink[] }>('/requirements'));
}

export function assignRequirements(ids: string[], module_id: number, rev: number) {
  return track(apiClient.post<{ ids: string[] }>('/requirements/assign', { ids, module_id }, revOpt(rev)));
}

export function saveRequirement(
  item: Record<string, unknown>,
  links: RequirementLink[],
  create: boolean,
  rev: number,
) {
  return track(apiClient.post<{ item: RequirementItem; links: RequirementLink[] }>(
    '/requirements/save',
    { item, links, create },
    revOpt(rev),
  ));
}

export function deleteRequirement(id: string, rev: number) {
  return track(apiClient.post<{ id: string; deleted: boolean }>('/requirements/delete', { id }, revOpt(rev)));
}
