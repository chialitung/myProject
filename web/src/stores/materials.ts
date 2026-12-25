import { computed, ref } from 'vue';
import { defineStore } from 'pinia';
import { useSessionStore } from './session';

export const regions = [
  { key: 'toolbar', name: '顶部工具栏', group: 'home', opacity: 64, blur: 30 },
  { key: 'stats', name: '统计指标', group: 'home', opacity: 78, blur: 28 },
  { key: 'timeline', name: '甘特图', group: 'home', opacity: 85, blur: 24 },
  { key: 'tasks', name: '工作', group: 'home', opacity: 82, blur: 28 },
  { key: 'risks', name: '风险', group: 'home', opacity: 82, blur: 28 },
  { key: 'agenda', name: '汇报 / 沟通 / 决策', group: 'home', opacity: 82, blur: 28 },
  { key: 'fields', name: '表单输入框', group: 'home', opacity: 96, blur: 0 },
  { key: 'sidebar', name: '侧栏', group: 'shared', opacity: 58, blur: 30 },
  { key: 'topbar', name: '顶部导航', group: 'shared', opacity: 64, blur: 30 },
  { key: 'floating', name: '悬浮工具栏', group: 'shared', opacity: 64, blur: 30 },
  { key: 'menu', name: '菜单', group: 'shared', opacity: 72, blur: 30 },
  { key: 'dialog', name: '弹窗', group: 'shared', opacity: 72, blur: 32 },
  { key: 'drawer', name: '抽屉', group: 'shared', opacity: 72, blur: 32 },
] as const;

type Region = typeof regions[number];
type Key = Region['key'];
type Material = { opacity: number; blur: number };
type Changes = Partial<Record<Key, Partial<Material>>>;
const storageKey = 'tm2.materials';
export const limits = { opacity: 100, blur: 48 };

function valid(value: unknown, max: number): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= max;
}

function read(): Changes {
  const result: Changes = {};
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || '{}');
    for (const { key } of regions) {
      const item = stored?.[key];
      if (valid(item?.opacity, limits.opacity)) result[key] = { opacity: item.opacity };
      if (valid(item?.blur, limits.blur)) result[key] = { ...result[key], blur: item.blur };
    }
  } catch { /* Missing or invalid browser storage falls back to the design defaults. */ }
  return result;
}

export const useMaterials = defineStore('materials', () => {
  const session = useSessionStore();
  const changes = ref<Changes>(read());
  const error = ref('');
  const values = computed(() => {
    const result = {} as Record<Key, Material>;
    for (const { key, opacity, blur } of regions) {
      result[key] = {
        opacity: key === 'sidebar' && session.theme.endsWith('-dark') ? 60 : opacity,
        blur,
        ...changes.value[key],
      };
    }
    return result;
  });

  function save(next: Changes) {
    try {
      if (Object.keys(next).length) localStorage.setItem(storageKey, JSON.stringify(next));
      else localStorage.removeItem(storageKey);
      changes.value = next;
      error.value = '';
    } catch {
      error.value = '未能保存材质设置，请检查浏览器本地存储权限和剩余空间。';
    }
  }

  function adjust(key: Key, field: keyof Material, value: number) {
    if (!valid(value, limits[field])) return;
    save({ ...changes.value, [key]: { ...changes.value[key], [field]: value } });
  }

  function reset(key?: Key) {
    const next = { ...changes.value };
    if (key) delete next[key];
    save(key ? next : {});
  }

  function sync(event: StorageEvent) {
    if (event.key === storageKey || event.key === null) {
      changes.value = read();
      error.value = '';
    }
  }

  return { values, changes, error, adjust, reset, sync };
});
