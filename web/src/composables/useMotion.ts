import { computed, onMounted, ref, type Ref } from 'vue';

const QUERY = '(prefers-reduced-motion: reduce)';

function queryReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia(QUERY).matches
    : false;
}

export const MANUAL_MOTION_KEY = 'tm2.reducedMotion.manual';

export function readManualReducedMotion(): boolean {
  try {
    return typeof localStorage !== 'undefined' && localStorage.getItem(MANUAL_MOTION_KEY) === '1';
  } catch {
    return false;
  }
}

export const prefersReducedMotion = ref(queryReducedMotion());
export const manualReducedMotion = ref(readManualReducedMotion());
export const effectiveReducedMotion = computed(() => manualReducedMotion.value || prefersReducedMotion.value);

export function applyReducedMotionDom(effective: boolean) {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.reducedMotion = effective ? '1' : '0';
  document.documentElement.classList.toggle('reduce-motion', effective);
}

export function setManualReducedMotion(value: boolean) {
  manualReducedMotion.value = value;
  try {
    localStorage.setItem(MANUAL_MOTION_KEY, value ? '1' : '0');
  } catch {
    // storage unavailable
  }
}

let mediaBound = false;

function ensureMediaBinding() {
  if (mediaBound || typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
  mediaBound = true;
  const mql = window.matchMedia(QUERY);
  const update = (event: MediaQueryListEvent | MediaQueryList) => {
    prefersReducedMotion.value = event.matches;
  };
  prefersReducedMotion.value = mql.matches;
  if (typeof mql.addEventListener === 'function') mql.addEventListener('change', update);
  else if (typeof mql.addListener === 'function') mql.addListener(update);
}

export interface FlipRect {
  left: number;
  top: number;
  width?: number;
  height?: number;
}

export function flip(el: HTMLElement, beforeRect: FlipRect): Animation | undefined {
  ensureMediaBinding();
  if (effectiveReducedMotion.value || queryReducedMotion()) return undefined;
  if (typeof el.animate !== 'function') return undefined;
  const after = el.getBoundingClientRect();
  const dx = beforeRect.left - after.left;
  const dy = beforeRect.top - after.top;
  if (dx === 0 && dy === 0) return undefined;
  return el.animate(
    [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'translate(0, 0)' }],
    { duration: 180, easing: 'cubic-bezier(0.2, 0, 0, 1)' },
  );
}

export function useReducedMotion(): Readonly<Ref<boolean>> {
  ensureMediaBinding();
  return prefersReducedMotion;
}

export function useMotion() {
  ensureMediaBinding();
  onMounted(() => {
    prefersReducedMotion.value = queryReducedMotion();
  });
  return { prefersReducedMotion: useReducedMotion(), flip };
}
