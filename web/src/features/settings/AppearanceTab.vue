<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { apiClient } from '../../api/client';
import type { ThemeName } from '../../api/types';
import { useSessionStore } from '../../stores/session';
import {
  BOARD_PREF_STORAGE_KEY,
  DEFAULT_BOARD_PREFS,
  type AgendaOrder,
  type WorkScope,
  normalizeBoardPrefs,
  readStoredBoardPrefs,
  serializeStoredBoardPrefs,
} from './boardPrefLogic';

const session = useSessionStore();

const themes: Array<{ key: ThemeName; label: string }> = [
  { key: 'jade', label: '青绿' },
  { key: 'cranberry', label: '莓红' },
  { key: 'jade-dark', label: '暗夜青绿' },
  { key: 'cranberry-dark', label: '暗夜莓红' },
];

const DENSITY_KEY = 'tm2.density';
const MOTION_KEY = 'tm2.reducedMotion.manual';

const density = ref<string>(localStorage.getItem(DENSITY_KEY) || 'comfortable');
const reducedMotion = ref<boolean>(
  localStorage.getItem(MOTION_KEY) !== null ? localStorage.getItem(MOTION_KEY) === '1' : session.reducedMotion,
);

const workScope = ref<WorkScope>(DEFAULT_BOARD_PREFS.workScope);
const agendaOrder = ref<AgendaOrder>(DEFAULT_BOARD_PREFS.agendaOrder);
const prefRevision = ref(0);
const prefSaving = ref(false);
const prefLoading = ref(true);
const prefNotice = ref('');
const prefError = ref('');
const businessDate = ref('');

const initialPrefs = readStoredBoardPrefs();
if (initialPrefs) {
  workScope.value = initialPrefs.workScope;
  agendaOrder.value = initialPrefs.agendaOrder;
}

function applyDensity() {
  document.documentElement.dataset.density = density.value;
  document.documentElement.style.setProperty('--ui-density-scale', density.value === 'compact' ? '0.92' : '1');
  try { localStorage.setItem(DENSITY_KEY, density.value); } catch { /* ignore */ }
}

function applyMotion() {
  session.setReducedMotion(reducedMotion.value);
  document.documentElement.dataset.reducedMotion = reducedMotion.value ? '1' : '0';
  document.documentElement.classList.toggle('reduce-motion', reducedMotion.value);
  try { localStorage.setItem(MOTION_KEY, reducedMotion.value ? '1' : '0'); } catch { /* ignore */ }
}

function persistLocalPrefs() {
  try {
    const prev = localStorage.getItem(BOARD_PREF_STORAGE_KEY);
    localStorage.setItem(BOARD_PREF_STORAGE_KEY, serializeStoredBoardPrefs({
      workScope: workScope.value,
      agendaOrder: agendaOrder.value,
    }, prev));
  } catch { /* ignore */ }
}

async function loadBoardPrefs() {
  prefLoading.value = true;
  try {
    const res = await apiClient.get<Record<string, unknown>>('/settings/board-preferences');
    const data = (res.data && typeof res.data === 'object' ? res.data : {}) as Record<string, unknown>;
    const serverRev = Number(data.revision ?? res.revision ?? 0) || 0;
    prefRevision.value = serverRev;
    if (serverRev > 0 || !initialPrefs) {
      const normalized = normalizeBoardPrefs(data);
      workScope.value = normalized.workScope;
      agendaOrder.value = normalized.agendaOrder;
    }
    if (typeof data.business_date === 'string' && data.business_date) businessDate.value = data.business_date;
  } catch { /* fall back to defaults/local values */ }
  finally { prefLoading.value = false; }
}

async function savePreferences(message = '看板偏好已保存') {
  if (prefSaving.value) return;
  prefSaving.value = true;
  prefNotice.value = '';
  prefError.value = '';
  try {
    const res = await apiClient.put<Record<string, unknown>>(
      '/settings/board-preferences',
      { workScope: workScope.value, agendaOrder: agendaOrder.value, revision: prefRevision.value },
      { ifMatch: prefRevision.value },
    );
    const data = (res.data && typeof res.data === 'object' ? res.data : {}) as Record<string, unknown>;
    const saved = normalizeBoardPrefs(data);
    workScope.value = saved.workScope;
    agendaOrder.value = saved.agendaOrder;
    prefRevision.value = Number(data.revision ?? res.revision ?? prefRevision.value + 1) || prefRevision.value + 1;
    if (typeof data.business_date === 'string' && data.business_date) businessDate.value = data.business_date;
    persistLocalPrefs();
    prefNotice.value = message;
  } catch (err) {
    prefError.value = err instanceof Error ? err.message : '偏好保存失败';
  } finally {
    prefSaving.value = false;
  }
}

async function resetPreferences() {
  workScope.value = DEFAULT_BOARD_PREFS.workScope;
  agendaOrder.value = DEFAULT_BOARD_PREFS.agendaOrder;
  await savePreferences('已恢复默认偏好');
}

applyDensity();
applyMotion();
onMounted(() => { void loadBoardPrefs(); });
</script>

<template>
  <section class="tab-panel" aria-label="外观设置">
    <h2 class="panel-title">外观与偏好</h2>
    <div class="theme-grid" role="radiogroup" aria-label="主题选择">
      <label v-for="t in themes" :key="t.key" class="theme-card" :class="{ 'is-active': session.theme === t.key }" :data-theme-key="t.key">
        <span class="theme-card-head">
          <input v-model="session.theme" type="radio" name="appearance-theme" :value="t.key" :checked="session.theme === t.key" @change="session.setTheme(t.key)" />
          <strong>{{ t.label }}</strong>
        </span>
        <span class="swatch-row" aria-hidden="true">
          <span class="swatch" :class="`swatch-${t.key}`" />
        </span>
      </label>
    </div>

    <div class="pref-block surface-card">
      <h3 class="card-heading">看板偏好</h3>
      <label class="pref-label">
        <span class="pref-label-text">界面密度</span>
        <select v-model="density" class="ui-native-select" data-testid="density-select" @change="applyDensity">
          <option value="comfortable">舒适</option>
          <option value="compact">紧凑</option>
        </select>
      </label>
      <label class="pref-check">
        <input v-model="reducedMotion" type="checkbox" data-testid="reduced-motion-check" @change="applyMotion" />
        <span>减少动态效果</span>
      </label>
      <label class="pref-label">
        <span class="pref-label-text">工作范围</span>
        <select v-model="workScope" class="ui-native-select" :disabled="prefLoading || prefSaving" data-testid="pref-work-scope">
          <option value="all">全部</option>
          <option value="late">逾期</option>
          <option value="week">本周</option>
          <option value="next">下周</option>
        </select>
      </label>
      <label class="pref-label">
        <span class="pref-label-text">事项排序</span>
        <select v-model="agendaOrder" class="ui-native-select" :disabled="prefLoading || prefSaving" data-testid="pref-agenda-order">
          <option value="new">默认顺序</option>
          <option value="due">到期优先</option>
        </select>
      </label>
      <p class="pref-info" data-testid="pref-timezone-info">当前业务日期：{{ businessDate || '—' }}；时区：Asia/Shanghai</p>
      <div class="pref-actions">
        <button type="button" class="pref-btn primary" data-testid="pref-save" :disabled="prefLoading || prefSaving" @click="savePreferences()">保存偏好</button>
        <button type="button" class="pref-btn" data-testid="pref-reset" :disabled="prefLoading || prefSaving" @click="resetPreferences">恢复默认</button>
      </div>
      <p class="pref-notice" data-testid="pref-notice" aria-live="polite">{{ prefNotice }}</p>
      <p v-if="prefError" class="pref-error" role="alert">{{ prefError }}</p>
    </div>
  </section>
</template>

<style scoped>
.tab-panel { display: flex; flex-direction: column; gap: var(--space-4); }
.panel-title { margin: 0; font-size: var(--fs-lg); color: var(--ink); }
.theme-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; align-items: stretch; }
.theme-card { padding: 16px; border: 1px solid var(--line); border-radius: 12px; background: #fff; display: flex; flex-direction: column; gap: 10px; cursor: pointer; }
.theme-card.is-active { background: var(--theme-accent-wash); border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary); }
.theme-card-head { display: flex; align-items: center; gap: 8px; }
.swatch-row { display: block; width: 100%; }
.swatch { width: 100%; height: 22px; border-radius: 6px; display: block; }
.swatch-jade { background: #006d68; }
.swatch-cranberry { background: #d31145; }
.swatch-jade-dark { background: #13292b; border: 2px solid #3ab7ae; box-sizing: border-box; }
.swatch-cranberry-dark { background: #2b1820; border: 2px solid #f0608b; box-sizing: border-box; }
.pref-block { padding: 20px; display: flex; flex-direction: column; gap: 14px; max-width: none; width: 100%; background: #fff; }
.card-heading { margin: 0; font-size: 16px; font-weight: 600; color: var(--ink); }
.pref-label { display: flex; align-items: center; justify-content: flex-start; gap: 12px; font-size: 14px; color: var(--text); }
.pref-label-text { white-space: nowrap; flex: none; }
.ui-native-select { width: 160px; flex: none; height: 38px; padding: 0 11px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; }
.pref-check { display: flex; align-items: center; gap: 8px; font-size: 14px; color: var(--text); cursor: pointer; }
.pref-info { margin: 0; font-size: 13px; color: var(--secondary); }
.pref-actions { display: flex; align-items: center; gap: 10px; }
.pref-btn { height: 36px; padding: 0 16px; border: 1px solid var(--line-strong); border-radius: 8px; background: #fff; color: var(--text); font-size: 14px; cursor: pointer; }
.pref-btn.primary { background: var(--primary); border-color: var(--primary); color: #fff; }
.pref-btn:disabled { opacity: 0.6; cursor: not-allowed; }
.pref-notice { margin: 0; font-size: 13px; color: var(--primary); }
.pref-notice:empty { display: none; }
.pref-error { margin: 0; font-size: 13px; color: var(--danger); }
</style>
