import { computed, onScopeDispose, ref } from 'vue';
import earth from '../../assets/earth-horizon.jpg';
import berry from '../../assets/berry-gradient.jpg';

type Background = { mode: 'earth' | 'berry' | 'plain' | 'custom'; blur: number; custom: string };
const storageKey = 'tm2.homeBackground';
const defaults: Background = { mode: 'earth', blur: 1, custom: '' };
const imageData = /^data:image\/(jpeg|png|webp);base64,[a-zA-Z0-9+/]+=*$/;

function readBackground(): Background {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || '{}');
    const custom = typeof saved.custom === 'string' && imageData.test(saved.custom) ? saved.custom : '';
    const mode = saved.mode === 'berry' || saved.mode === 'plain' || (saved.mode === 'custom' && custom) ? saved.mode : 'earth';
    const blur = Number.isInteger(saved.blur) && saved.blur >= 0 && saved.blur <= 16 ? saved.blur : defaults.blur;
    return { mode, blur, custom };
  } catch {
    return defaults;
  }
}

export function useHomeBackground() {
  const background = ref(readBackground());
  const error = ref('');
  const src = computed(() => {
    const { mode, custom } = background.value;
    return mode === 'plain' ? '' : mode === 'custom' ? custom : mode === 'berry' ? berry : earth;
  });
  function update(change: Partial<Background>) {
    const next = { ...background.value, ...change };
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      background.value = next;
      error.value = '';
    } catch {
      error.value = '浏览器未能保存背景。请检查本地存储权限或换用较小的图片。';
    }
  }
  function sync(event: StorageEvent) {
    if (!event.key || event.key === storageKey) background.value = readBackground();
  }
  window.addEventListener('storage', sync);
  onScopeDispose(() => window.removeEventListener('storage', sync));
  return { background, src, error, update };
}
