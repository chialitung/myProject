import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { useMaterials } from '../materials';
import { useSessionStore } from '../session';

describe('regional material preferences', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it('retains valid fields and ignores unknown or out-of-range values', () => {
    localStorage.setItem('tm2.materials', JSON.stringify({
      stats: { opacity: -1, blur: 48 }, tasks: { opacity: 100, blur: 49 },
      risks: { opacity: '80', blur: 1.5 }, unknown: { blur: 5 },
    }));
    const store = useMaterials();
    expect(store.changes).toEqual({ stats: { blur: 48 }, tasks: { opacity: 100 } });
    expect(store.values.stats.opacity).toBe(78);
    store.adjust('risks', 'opacity', 101);
    expect(store.values.risks.opacity).toBe(82);
  });

  it('keeps sidebar defaults on light themes and normalizes legacy dark theme requests', () => {
    const store = useMaterials();
    store.adjust('sidebar', 'blur', 0);
    expect(store.values.sidebar.opacity).toBe(58);
    useSessionStore().setTheme('cranberry-dark');
    expect(useSessionStore().theme).toBe('cranberry');
    expect(store.values.sidebar).toEqual({ opacity: 58, blur: 0 });
    store.adjust('sidebar', 'opacity', 0);
    useSessionStore().setTheme('jade');
    expect(store.values.sidebar.opacity).toBe(0);
    store.reset('sidebar');
    expect(store.values.sidebar).toEqual({ opacity: 58, blur: 30 });
  });

  it('keeps the last saved value if storage is full', () => {
    const store = useMaterials();
    store.adjust('menu', 'opacity', 61);
    const fail = vi.spyOn(localStorage, 'setItem').mockImplementation(() => { throw new Error('quota'); });
    try {
      store.adjust('menu', 'opacity', 88);
      expect(store.values.menu.opacity).toBe(61);
      expect(store.error).toContain('未能保存');
    } finally {
      fail.mockRestore();
    }
  });
});
