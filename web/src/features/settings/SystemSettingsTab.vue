<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { getAutostartSettings, putAutostartSettings } from '../../api/settings';
import type { AutostartStatus } from '../../api/settings';
import { UiButton, UiSwitch } from '../../components/ui';

const status = ref<AutostartStatus | null>(null);
const loading = ref(false);
const saving = ref(false);
const errorMsg = ref('');

const switchDisabled = computed(() => Boolean(errorMsg.value && !status.value) || !status.value?.supported);

async function load() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await getAutostartSettings();
    status.value = res.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '读取开机自启动状态失败';
  } finally {
    loading.value = false;
  }
}

async function onToggle(next: boolean) {
  if (saving.value || !status.value?.supported) return;
  saving.value = true;
  errorMsg.value = '';
  try {
    const res = await putAutostartSettings(next);
    status.value = res.data;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '设置开机自启动失败';
  } finally {
    saving.value = false;
  }
}

onMounted(() => { void load(); });
</script>

<template>
  <section class="tab-panel" aria-label="系统设置">
    <div class="panel-head-row">
      <h2 class="panel-title">系统设置</h2>
      <UiButton size="sm" variant="secondary" :loading="loading" data-testid="system-settings-refresh" @click="load">刷新</UiButton>
    </div>

    <div class="surface-card autostart-row" data-testid="autostart-row">
      <span class="autostart-label">开机自启动</span>
      <div class="autostart-control">
        <span v-if="status && !status.supported" class="autostart-unsupported">当前系统不支持</span>
        <UiSwitch
          :model-value="status?.enabled ?? false"
          :disabled="switchDisabled"
          :loading="loading || saving"
          aria-label="开机自启动"
          data-testid="autostart-switch"
          @change="onToggle"
        />
      </div>
    </div>

    <div v-if="errorMsg" class="autostart-error" role="alert" data-testid="system-settings-error">
      <span>{{ errorMsg }}</span>
      <UiButton v-if="!status" size="sm" variant="secondary" data-testid="system-settings-retry" @click="load">重试</UiButton>
    </div>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-6); }
.panel-head-row { display: flex; align-items: center; justify-content: space-between; gap: var(--space-5); }
.panel-title { margin: 0; font-size: var(--fs-xl); font-weight: 600; line-height: 1.35; color: var(--text); }
.autostart-row { display: flex; align-items: center; justify-content: space-between; gap: var(--space-6); padding: var(--space-6) var(--space-7); }
.autostart-label { font-size: var(--fs-md); font-weight: 500; color: var(--text); }
.autostart-control { display: flex; align-items: center; gap: var(--space-5); }
.autostart-unsupported { font-size: var(--fs-sm); color: var(--secondary, var(--text)); }
.autostart-error { display: flex; align-items: center; justify-content: space-between; gap: var(--space-5); color: var(--danger); font-size: var(--fs-sm); }
</style>
