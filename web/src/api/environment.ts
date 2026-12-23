import { apiClient } from './client';

export interface EnvironmentInfo {
  environment: string;
  label: string;
  switchable: boolean;
  active_db: string;
  production_db: string;
  test_db: string | null;
  test_db_exists: boolean;
}

export async function getEnvironment(): Promise<EnvironmentInfo> {
  const res = await apiClient.get<EnvironmentInfo>('/environment');
  return res.data;
}

export async function postEnvironment(target: 'production' | 'test'): Promise<EnvironmentInfo> {
  const res = await apiClient.post<EnvironmentInfo>('/environment', { environment: target });
  return res.data;
}
