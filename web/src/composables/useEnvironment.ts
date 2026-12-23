import { computed, ref } from 'vue';
import { getEnvironment, type EnvironmentInfo } from '../api/environment';

const envInfo = ref<EnvironmentInfo | null>(null);
let inflight: Promise<EnvironmentInfo> | null = null;

function storeScope(value: string) {
  try {
    localStorage.setItem('tm2.activeEnvironment', value === 'test' ? 'test' : 'production');
  } catch {
    // storage unavailable
  }
}

export function useEnvironment() {
  const isTest = computed(() => envInfo.value?.environment === 'test');

  function loadEnvironment(force = false): Promise<EnvironmentInfo> {
    if (inflight) return inflight;
    if (!force && envInfo.value) return Promise.resolve(envInfo.value);
    inflight = getEnvironment()
      .then((info) => {
        envInfo.value = info;
        storeScope(info.environment);
        return info;
      })
      .finally(() => {
        inflight = null;
      });
    return inflight;
  }

  return { envInfo, isTest, loadEnvironment, storeScope };
}
