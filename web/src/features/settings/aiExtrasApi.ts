import { apiClient } from '../../api/client';
import { saveAiSettings } from '../../api/ai';
import { trackWorkspaceRevision } from '../../api/modules';
import type { AiModelsResult, AiUsageData } from './settingsExtras';

function tracked<T>(promise: ReturnType<typeof apiClient.get<T>>) {
  return promise.then((res) => {
    trackWorkspaceRevision(res.revision);
    return res;
  });
}

export function fetchAiModels(body: {
  base_url?: string;
  model?: string;
  api_key?: string;
  allowed_hosts?: string[];
}) {
  return tracked(apiClient.post<AiModelsResult>(
    '/settings/ai/models',
    { ...body, confirm_external: true },
    { timeoutMs: 20000 },
  ));
}

export function clearAiApiKey(ifMatch: number) {
  return saveAiSettings({ clear_api_key: true }, ifMatch);
}

export function getAiUsageStats() {
  return tracked(apiClient.get<AiUsageData>('/ai/usage'));
}
