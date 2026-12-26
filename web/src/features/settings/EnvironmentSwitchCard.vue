<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { postEnvironment } from '../../api/environment';
import { UiButton, UiDialog } from '../../components/ui';
import { useEnvironment } from '../../composables/useEnvironment';

const { envInfo, isTest, loadEnvironment, storeScope } = useEnvironment();
const loading = ref(false);
const errorMsg = ref('');
const confirmOpen = ref(false);
const target = ref<'production' | 'test'>('test');
const busy = ref(false);

const targetLabel = computed(() => (target.value === 'test' ? '测试环境' : '生产环境'));

onMounted(async () => {
  loading.value = true;
  errorMsg.value = '';
  try {
    await loadEnvironment(true);
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '环境信息读取失败';
  } finally {
    loading.value = false;
  }
});

function openConfirm(next: 'production' | 'test') {
  target.value = next;
  confirmOpen.value = true;
}

async function doSwitch() {
  if (busy.value) return;
  busy.value = true;
  errorMsg.value = '';
  try {
    const info = await postEnvironment(target.value);
    storeScope(info.environment);
    window.location.reload();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '切换环境失败';
    busy.value = false;
    confirmOpen.value = false;
  }
}
</script>

<template>
  <section class="data-card surface-card env-card" data-testid="env-switch-card">
    <div class="env-head">
      <h3 class="card-heading">数据库环境</h3>
      <span class="env-badge" :class="{ 'is-test': isTest }" data-testid="env-current-badge">{{ envInfo?.label || '读取中…' }}</span>
    </div>
    <p v-if="errorMsg" class="error-banner" role="alert" data-testid="env-switch-error">{{ errorMsg }}</p>
    <dl v-if="envInfo" class="env-db-list">
      <div><dt>生产库</dt><dd class="tabular">{{ envInfo.production_db }}</dd></div>
      <div>
        <dt>测试库</dt>
        <dd class="tabular">{{ envInfo.test_db || '—' }}（{{ envInfo.test_db_exists ? '已创建' : '首次切换时复制生产库' }}）</dd>
      </div>
    </dl>
    <p v-if="envInfo && !envInfo.switchable" class="small-muted">当前实例由命令行指定数据库，不支持在网页切换环境。</p>
    <div v-if="envInfo?.switchable" class="btn-row">
      <UiButton v-if="!isTest" size="sm" variant="primary" :disabled="loading" data-testid="env-switch-to-test-btn" @click="openConfirm('test')">
        切换到测试环境
      </UiButton>
      <UiButton v-else size="sm" variant="primary" :disabled="loading" data-testid="env-switch-to-prod-btn" @click="openConfirm('production')">
        切换到生产环境
      </UiButton>
    </div>

    <UiDialog v-model:open="confirmOpen" title="切换数据库环境" variant="alert">
      <p class="env-confirm-text">
        将切换到{{ targetLabel }}，整个本机网页服务都会使用对应数据库，重启后仍保持该选择，切换后自动刷新页面。
      </p>
      <p v-if="target === 'test' && !envInfo?.test_db_exists" class="env-confirm-text">
        首次切换会从生产库在线复制生成测试库（存量工作项、风险项、事项标题加 T 前缀），不会修改生产库。
      </p>
      <template #footer>
        <UiButton size="sm" variant="secondary" :disabled="busy" @click="confirmOpen = false">取消</UiButton>
        <UiButton size="sm" variant="primary" :loading="busy" data-testid="env-confirm-btn" @click="doSwitch">确认切换</UiButton>
      </template>
    </UiDialog>
  </section>
</template>

<style scoped>
.env-card { display: flex; flex-direction: column; gap: var(--space-3); }
.env-head { display: flex; align-items: center; justify-content: space-between; gap: var(--space-3); }
.env-badge {
  display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: var(--fs-xs); font-weight: 600;
  background: var(--accent-soft); color: var(--primary);
}
.env-badge.is-test { background: var(--warn-soft); color: var(--warn, #8a4b06); border: 1px solid var(--warn, #d97706); }
.env-db-list { display: flex; flex-direction: column; gap: var(--space-2); margin: 0; }
.env-db-list dt { font-size: var(--fs-xs); color: var(--muted); }
.env-db-list dd { margin: 0; font-size: var(--fs-xs); overflow-wrap: anywhere; }
.env-confirm-text { margin: 0 0 var(--space-2); font-size: var(--fs-sm); line-height: 1.6; }
.small-muted { margin: 0; font-size: var(--fs-xs); color: var(--muted); }
</style>
