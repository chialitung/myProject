<script setup lang="ts">
import { computed, ref } from 'vue';
import { useMediaQuery } from '@vueuse/core';
import { regions, limits, useMaterials } from '../../stores/materials';
import { useHomeBackground } from './homeBackground';
import { UiButton } from '../../components/ui';

const store = useMaterials();
const { src, background } = useHomeBackground();
const groups = [{ key: 'home', name: '首页' }, { key: 'shared', name: '导航与浮层' }] as const;
const fields = [
  { key: 'opacity', name: '不透明度', unit: '%' },
  { key: 'blur', name: '模糊度', unit: ' px' },
] as const;
const active = ref<typeof regions[number]>(regions[0]);
const visible = computed(() => regions.filter(region => region.group === active.value.group));
const current = computed(() => store.values[active.value.key]);
const reduced = useMediaQuery('(prefers-reduced-transparency: reduce), (forced-colors: active)');
const supported = typeof CSS !== 'undefined' && (CSS.supports('backdrop-filter', 'blur(1px)') || CSS.supports('-webkit-backdrop-filter', 'blur(1px)'));
function selectGroup(group: typeof groups[number]['key']) {
  const first = regions.find(region => region.group === group);
  if (first) active.value = first;
}
const preview = computed(() => {
  const paper = active.value.group === 'home' && active.value.key !== 'toolbar';
  const color = paper ? 'var(--surface)' : 'rgb(var(--glass-rgb))';
  const filter = current.value.blur ? 'blur(' + current.value.blur + 'px) saturate(1.2)' : 'none';
  return {
    background: 'color-mix(in srgb, ' + color + ' ' + current.value.opacity + '%, transparent)',
    backdropFilter: filter, WebkitBackdropFilter: filter,
  };
});
function change(event: Event, region: typeof regions[number], field: keyof typeof limits) {
  active.value = region;
  const input = event.target as HTMLInputElement;
  store.adjust(region.key, field, input.valueAsNumber);
  input.value = String(store.values[region.key][field]);
}
</script>

<template>
  <section class="surface-card materials" aria-labelledby="material-title">
    <div class="material-heading">
      <h3 id="material-title">区域不透明度与模糊度</h3>
      <UiButton variant="ghost" size="sm" :disabled="!Object.keys(store.changes).length"
        @click="store.reset()">全部恢复默认</UiButton>
    </div>
    <div class="overview">
      <div class="material-controls">
        <div class="segments" role="group" aria-label="材质分组">
          <button v-for="group in groups" :key="group.key" type="button" :aria-pressed="active.group === group.key"
            @click="selectGroup(group.key)">{{ group.name }}</button>
        </div>
        <p>调节后自动保存在此浏览器。</p>
        <p v-if="reduced || !supported" role="status">当前系统或浏览器已停用透明效果，设置仍会保留。</p>
        <p v-if="store.error" role="alert">{{ store.error }}</p>
      </div>
      <div class="sample" aria-label="材质预览">
        <img v-if="src" :src="src" alt="" :style="{ filter: 'blur(' + background.blur / 5 + 'px)' }" />
        <div class="sample-pane" :style="reduced || !supported ? {} : preview">{{ active.name }}</div>
      </div>
    </div>
    <div class="material-row column-head" aria-hidden="true">
      <span>区域</span><span>不透明度</span><span>模糊度</span>
    </div>
    <div v-for="region in visible" :key="region.key" class="material-row" :data-material="region.key"
      :class="{ selected: region.key === active.key }">
      <button type="button" class="region-name" :aria-pressed="region.key === active.key"
        @click="active = region">{{ region.name }}</button>
      <label v-for="field in fields" :key="field.key">
        <span>{{ field.name }}</span>
        <input type="range" min="0" :max="limits[field.key]" step="1"
          :aria-label="region.name + field.name" :value="store.values[region.key][field.key]"
          :aria-valuetext="store.values[region.key][field.key] + field.unit"
          @focus="active = region" @input="change($event, region, field.key)" />
        <output>{{ store.values[region.key][field.key] }}{{ field.unit }}</output>
      </label>
      <button type="button" class="reset" :aria-label="'重置' + region.name" :disabled="!store.changes[region.key]"
        @click="active = region; store.reset(region.key)">重置</button>
    </div>
  </section>
</template>

<style scoped>
.materials { padding: 18px; container-type: inline-size; }
.material-heading, .overview { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.material-heading .ui-btn { flex-shrink: 0; }
.material-heading h3 { font-size: var(--fs-lg); }
.overview { margin: 10px 0 14px; }
.material-controls p, .column-head { color: var(--secondary); font-size: var(--fs-xs); }
.material-controls p { margin: 8px 0 0; }
.material-controls [role=alert] { color: var(--danger); }
.segments { display: inline-flex; background: var(--neutral-soft); padding: 3px; border-radius: 12px; }
.segments button, .region-name, .reset { background: transparent; border: 0; padding: 0; font-size: var(--fs-sm); color: var(--secondary); }
.segments button { padding: 5px 16px; border-radius: 10px; }
.segments [aria-pressed=true] { color: var(--primary); background: var(--surface); box-shadow: var(--shadow-card); font-weight: 600; }
.sample { position: relative; width: 40%; background: var(--chrome-base); padding: 14px 22px; overflow: hidden; border-radius: 12px; }
.sample img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 20%; }
.sample-pane { position: relative; text-align: center; padding: 14px 4px; border: 1px solid var(--glass-border); border-radius: 10px; background: var(--surface); font-weight: 600; }
.material-row { display: grid; grid-template-columns: 140px 1fr 1fr 40px; gap: 20px; padding: 6px 10px; align-items: center; }
.material-row + .material-row { border-top: 1px solid var(--line); }
.material-row.selected { background: var(--surface-subtle); }
.region-name { text-align: left; color: var(--text); }
.selected .region-name, .reset:enabled { color: var(--primary); font-weight: 600; }
.reset:disabled { opacity: .55; }
.material-row label { display: flex; align-items: center; gap: 8px; min-width: 0; }
.material-row label span { display: none; }
.material-row input { flex: 1; width: 0; height: 30px; margin: 0; cursor: pointer; }
.material-row output { font-size: var(--fs-sm); min-width: 44px; text-align: right; font-variant-numeric: tabular-nums; }
@container (max-width: 560px) {
  .overview { flex-direction: column; align-items: stretch; }
  .sample { width: 100%; }
  .material-row { grid-template-columns: 1fr auto; padding: 10px 0; gap: 4px; }
  .column-head { display: none; }
  .material-row label { grid-column: 1 / -1; }
  .material-row label span { display: block; width: 58px; font-size: var(--fs-xs); }
  .reset { grid-area: 1 / 2; }
}
</style>
