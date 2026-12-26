import { defineStore } from 'pinia';
import type { SessionCapabilities, SessionData, ThemeName } from '../api/types';

export const THEME_STORAGE_KEY = 'tm2.theme';
const THEMES: ThemeName[] = ['jade', 'cranberry', 'jade-dark', 'cranberry-dark'];

function normalizeTheme(theme: ThemeName): ThemeName {
  if (theme === 'jade-dark') return 'jade';
  if (theme === 'cranberry-dark') return 'cranberry';
  return theme;
}

export function resolveTheme(theme: ThemeName): ThemeName {
  const brand = normalizeTheme(theme);
  const dark = typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-color-scheme: dark)').matches
    : false;
  return dark ? `${brand}-dark` as ThemeName : brand;
}

function readInitialTheme(): ThemeName {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY) as ThemeName | null;
    if (saved && THEMES.includes(saved)) {
      const normalized = normalizeTheme(saved);
      if (normalized !== saved) localStorage.setItem(THEME_STORAGE_KEY, normalized);
      return normalized;
    }
  } catch {
    // storage unavailable
  }
  return 'jade';
}

function initialReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
    : false;
}

export const useSessionStore = defineStore('session', {
  state: () => ({
    csrfToken: '',
    capabilities: {} as SessionCapabilities,
    theme: readInitialTheme(),
    reducedMotion: initialReducedMotion(),
  }),
  actions: {
    setTheme(theme: ThemeName) {
      theme = normalizeTheme(theme);
      this.theme = theme;
      try {
        localStorage.setItem(THEME_STORAGE_KEY, theme);
      } catch {
        // storage unavailable
      }
      if (typeof document !== 'undefined') document.documentElement.dataset.theme = resolveTheme(theme);
    },
    setReducedMotion(value: boolean) {
      this.reducedMotion = value;
    },
    applySession(data: SessionData) {
      if (data.csrf_token) this.csrfToken = data.csrf_token;
      if (data.capabilities) this.capabilities = { ...data.capabilities };
    },
  },
});
