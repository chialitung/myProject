import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { resolveTheme, useSessionStore } from '../session';
import { useWorkspaceStore } from '../workspace';
import { useViewStore } from '../view';
import { DRAFT_STORAGE_PREFIX, useDraftStore } from '../draft';
import type { RecordSummary } from '../../api/types';

function row(id: number, kind: 'task' | 'risk' = 'task', extra: Partial<RecordSummary> = {}): RecordSummary {
  return { id, kind, title: `记录 ${kind}-${id}`, status: kind === 'task' ? 'todo' : 'open', revision: 1, ...extra };
}

describe('Pinia stores', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it('session defaults to jade, persists theme to tm2.theme and applies document dataset', () => {
    const store = useSessionStore();
    expect(store.theme).toBe('jade');
    store.setTheme('cranberry');
    expect(localStorage.getItem('tm2.theme')).toBe('cranberry');
    expect(document.documentElement.dataset.theme).toBe('cranberry');
    setActivePinia(createPinia());
    expect(useSessionStore().theme).toBe('cranberry');
    localStorage.setItem('tm2.theme', 'jade-dark');
    setActivePinia(createPinia());
    expect(useSessionStore().theme).toBe('jade');
    store.setTheme('cranberry-dark');
    expect(store.theme).toBe('cranberry');
    expect(localStorage.getItem('tm2.theme')).toBe('cranberry');
  });

  it('resolveTheme 与 setTheme 跟随系统深浅色但只持久化品牌色', () => {
    const spy = vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => ({
      matches: query === '(prefers-color-scheme: dark)',
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent: () => false,
    }));
    try {
      expect(resolveTheme('jade')).toBe('jade-dark');
      expect(resolveTheme('cranberry-dark')).toBe('cranberry-dark');
      const store = useSessionStore();
      store.setTheme('cranberry');
      expect(store.theme).toBe('cranberry');
      expect(localStorage.getItem('tm2.theme')).toBe('cranberry');
      expect(document.documentElement.dataset.theme).toBe('cranberry-dark');

      spy.mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener() {},
        removeListener() {},
        addEventListener() {},
        removeEventListener() {},
        dispatchEvent: () => false,
      }));
      expect(resolveTheme('jade')).toBe('jade');
      store.setTheme('jade');
      expect(document.documentElement.dataset.theme).toBe('jade');
    } finally {
      spy.mockRestore();
      document.documentElement.dataset.theme = 'jade';
    }
  });

  it('workspace applyBootstrap stores light dictionaries and monotonic lastKnownRevision', () => {
    const store = useWorkspaceStore();
    store.applyBootstrap({
      project: { id: 1, name: '演示项目' },
      modules: [{ id: 10, name: '模块A', order_no: 1, stages: [{ id: 100, module_id: 10, name: '开发', stage_key: 'dev', status: 'in_progress', progress: 30, order_no: 1 }] }],
      stakeholders: [{ id: 1, name: '张三' }],
      revision: 5,
    });
    expect(store.project?.name).toBe('演示项目');
    expect(store.stages).toHaveLength(1);
    expect(store.lastKnownRevision).toBe(5);
    store.applyRevision(3);
    expect(store.lastKnownRevision).toBe(5);
  });

  it('view applyServerPage resets or appends pages with deduplication and cursor updates', () => {
    const store = useViewStore();
    store.applyServerPage({
      items: [row(1), row(2)],
      page: { next_cursor: 'cur-2', has_more: true },
      facets: { status: { todo: 10 } },
      revision: 12,
    });
    expect(store.items.map((r) => r.id)).toEqual([1, 2]);
    expect(store.next_cursor).toBe('cur-2');
    expect(store.has_more).toBe(true);
    store.applyServerPage({ items: [row(2, 'task', { title: '更新2' }), row(3)], page: { next_cursor: null, has_more: false } }, { append: true });
    expect(store.items.map((r) => r.id)).toEqual([1, 2, 3]);
    expect(store.items[1].title).toBe('更新2');
    expect(store.has_more).toBe(false);
    expect(store.next_cursor).toBeNull();
  });

  it('view upsertItem replaces only target row and preserves unchanged row references', () => {
    const store = useViewStore();
    const a = row(1);
    const b = row(2);
    const c = row(1, 'risk');
    store.applyServerPage({ items: [a, b, c], page: { next_cursor: null, has_more: false } });
    const updated = row(1, 'task', { title: '新标题', revision: 2 });
    store.upsertItem(updated);
    expect(store.items[0]).toBe(updated);
    expect(store.items[1]).toBe(b);
    expect(store.items[2]).toBe(c);
  });

  it('view applyRevisionNotice only reacts to higher revision, marks stale and debounces listeners', () => {
    vi.useFakeTimers();
    const store = useViewStore();
    store.revision = 10;
    const listener = vi.fn();
    store.onRevisionNotice(listener);
    store.applyRevisionNotice(10);
    expect(store.stale).toBe(false);
    store.applyRevisionNotice(11);
    store.applyRevisionNotice(12);
    expect(store.stale).toBe(true);
    expect(listener).not.toHaveBeenCalled();
    vi.advanceTimersByTime(149);
    expect(listener).not.toHaveBeenCalled();
    vi.advanceTimersByTime(2);
    expect(listener).toHaveBeenCalledTimes(1);
    expect(listener).toHaveBeenCalledWith(12);
    vi.useRealTimers();
  });

  it('draft tracks dirtyFields, writes localStorage and restores after new Pinia instance', () => {
    const store = useDraftStore();
    const base = { id: 1, title: '原题', owner: '李四', revision: 7 };
    store.openDraft('task', 1, base);
    store.updateField('task', 1, 'title', '改后标题');
    store.updateField('task', 1, 'owner', '王五');
    store.updateField('task', 1, 'title', '再次修改');
    expect(store.getDraft('task', 1)?.dirtyFields).toEqual(['title', 'owner']);
    expect(store.getDraft('task', 1)?.values.title).toBe('再次修改');
    expect(localStorage.getItem(`${DRAFT_STORAGE_PREFIX}task:1`)).toBeTruthy();

    setActivePinia(createPinia());
    const fresh = useDraftStore();
    const restored = fresh.getDraft('task', 1);
    expect(restored?.values.title).toBe('再次修改');
    expect(restored?.dirtyFields).toEqual(['title', 'owner']);
    expect(restored?.baseRevision).toBe(7);
  });

  it('draft hasConflict detects overlap of server-changed and dirty fields only when server revision advanced', () => {
    const store = useDraftStore();
    store.openDraft('task', 2, { id: 2, title: 'A', owner: '张三', revision: 5 });
    store.updateField('task', 2, 'title', 'B');
    expect(store.hasConflict('task:2', 6, { id: 2, title: '服务器改动', owner: '张三', revision: 6 })).toBe(true);
    expect(store.hasConflict('task:2', 6, { id: 2, title: 'A', owner: '赵六', revision: 6 })).toBe(false);
    expect(store.hasConflict('task:2', 5, { id: 2, title: '服务器改动', owner: '张三', revision: 5 })).toBe(false);
    expect(store.hasConflict('task', 2, 6, { id: 2, title: '服务器改动', owner: '张三', revision: 6 })).toBe(true);
  });

  it('draft mergeServer updates non-dirty fields without overwriting dirty draft values', () => {
    const store = useDraftStore();
    store.openDraft('risk', 3, { id: 3, title: '风险', owner: '张三', revision: 2 });
    store.updateField('risk', 3, 'title', '本地风险标题');
    store.mergeServer('risk', 3, { id: 3, title: '远端标题', owner: '远端负责人', revision: 3 });
    const draft = store.getDraft('risk', 3);
    expect(draft?.values.title).toBe('本地风险标题');
    expect(draft?.values.owner).toBe('远端负责人');
  });

  it('draft save, markConflict and clear persist/clean localStorage', () => {
    const store = useDraftStore();
    store.openDraft('task', 9, { id: 9, title: 'T', revision: 1 });
    store.markConflict('task:9', { id: 9, title: '服务端', revision: 4 });
    expect(store.getDraft('task', 9)?.conflict).toBe(true);
    expect(store.getDraft('task', 9)?.serverRevision).toBe(4);
    expect(store.saveDraft('task', 9)?.draftKey).toBe('task:9');
    store.clearDraft('task', 9);
    expect(store.getDraft('task', 9)).toBeUndefined();
    expect(localStorage.getItem(`${DRAFT_STORAGE_PREFIX}task:9`)).toBeNull();
  });
});
