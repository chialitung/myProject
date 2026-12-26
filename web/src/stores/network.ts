import { computed, ref } from 'vue';
import { defineStore } from 'pinia';

export const useNetworkStore = defineStore('network', () => {
  const browserOnline = ref(typeof navigator === 'undefined' ? true : navigator.onLine !== false);
  const serverUnreachable = ref(false);
  const backOnlinePending = ref(false);
  const notice = ref('');

  const isOffline = computed(() => !browserOnline.value || serverUnreachable.value);
  const offlineBannerVisible = computed(() => !browserOnline.value || serverUnreachable.value || backOnlinePending.value);

  function handleOffline() {
    browserOnline.value = false;
    backOnlinePending.value = false;
    notice.value = '';
  }

  function handleOnline() {
    const hadBanner = offlineBannerVisible.value;
    browserOnline.value = true;
    if (hadBanner) backOnlinePending.value = true;
  }

  function handleNetworkError() {
    serverUnreachable.value = true;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) browserOnline.value = false;
  }

  function handleNetworkReachable() {
    serverUnreachable.value = false;
    backOnlinePending.value = false;
  }

  function reconnect(): boolean {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      browserOnline.value = false;
      notice.value = '网络仍未连接，请检查网络后重试。';
      if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('tm2:reconnect'));
      return false;
    }
    browserOnline.value = true;
    serverUnreachable.value = false;
    backOnlinePending.value = false;
    notice.value = '';
    if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('tm2:reconnect'));
    return true;
  }

  return {
    browserOnline, serverUnreachable, backOnlinePending, notice, isOffline, offlineBannerVisible,
    handleOffline, handleOnline, handleNetworkError, handleNetworkReachable, reconnect,
  };
});
