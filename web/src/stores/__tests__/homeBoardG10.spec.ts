import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { ApiError, apiClient } from '../../api/client';
import { useHomeBoardStore } from '../homeBoard';
import type { HomeBoardData } from '../../features/home-v1/types';

function coreBoard(): HomeBoardData {
  return {
    today: '2026-12-10',
    project: { id: 1, name: 'G10项目' },
    modules: [{ id: 1, name: '研发模块甲', orderNo: 1, archived: false }],
    stages: [
      { id: 11, moduleId: 1, seq: 1, stageKey: 'dev', name: '开发实施', status: 'in_progress', planStart: '2026-12-01', planEnd: '2026-12-20', isEstimated: 0 },
      { id: 12, moduleId: 1, seq: 2, stageKey: 'st', name: '系统测试', status: 'not_started', planStart: '2026-12-05', planEnd: '2026-12-25', isEstimated: 1 },
    ],
    tasks: [{ id: 5, moduleId: 1, stageId: 11, title: '工作甲', status: 'todo', owner: '张三', dueDate: '2026-12-18' }],
    risks: [{ id: 9, moduleId: 1, stageId: 11, title: '风险甲', status: 'open' }],
    agenda: [],
    recordLinks: [],
    stakeholders: [],
  };
}

function stageRows() {
  return [
    { id: 11, module_id: 1, seq: 1, stage_key: 'dev', name: '开发实施', status: 'in_progress', plan_start: '2026-12-01', plan_end: '2026-12-20', progress: 40, is_estimated: 0, archived: 0, order_no: 1 },
    { id: 12, module_id: 1, seq: 2, stage_key: 'st', name: '系统测试', status: 'not_started', plan_start: '2026-12-05', plan_end: '2026-12-25', progress: 0, is_estimated: 1, archived: 0, order_no: 2 },
  ];
}

function ok(data: unknown, revision = 7) {
  return { data, revision, etag: `"rev-${revision}"`, meta: { etag: `"rev-${revision}"`, revision, headers: new Headers() } };
}

describe('homeBoard G-10 分区状态与独立重试', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('load 并行请求核心与排期分区并把 /stages 字段映射为 HomeStage', async () => {
    const get = vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) =>
      path === '/home-board' ? ok(coreBoard()) as never : ok(stageRows()) as never);
    const store = useHomeBoardStore();
    await store.load();

    expect(get).toHaveBeenCalledWith('/home-board');
    expect(get).toHaveBeenCalledWith('/stages');
    expect(store.partitions.core.loaded).toBe(true);
    expect(store.partitions.schedule.loaded).toBe(true);
    expect(store.ganttStages).toHaveLength(2);
    expect(store.ganttStages[0]).toMatchObject({ id: 11, moduleId: 1, planStart: '2026-12-01', planEnd: '2026-12-20', stageKey: 'dev' });
    expect(store.ganttStages[1].isEstimated).toBe(1);
    expect(store.indexes.metricsBundle.percent).toBe(0);
  });

  it('排期分区首次 500：保留核心指标与风险，甘特不伪造空数据，重试只请求排期接口', async () => {
    let scheduleCalls = 0;
    let coreCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/home-board') { coreCalls += 1; return ok(coreBoard()) as never; }
      scheduleCalls += 1;
      if (scheduleCalls === 1) throw new ApiError(500, 'server_error', '排期服务暂时不可用');
      return ok(stageRows(), 8) as never;
    });
    const store = useHomeBoardStore();
    await store.load();

    expect(store.partitions.schedule.error).toContain('排期服务暂时不可用');
    expect(store.partitions.schedule.status).toBe(500);
    expect(store.partitions.schedule.loaded).toBe(false);
    expect(store.ganttStages).toHaveLength(0);
    expect(store.indexes.openRisks).toHaveLength(1);
    expect(store.indexes.workTasks).toHaveLength(1);
    expect(store.indexes.metricsBundle.metrics[1].rows.length).toBeGreaterThanOrEqual(0);
    expect(coreCalls).toBe(1);

    await store.loadSchedule();
    expect(scheduleCalls).toBe(2);
    expect(coreCalls).toBe(1);
    expect(store.partitions.schedule.error).toBe('');
    expect(store.ganttStages).toHaveLength(2);
  });

  it('排期刷新失败保留上次成功数据并标记分区仍可重试', async () => {
    let failNext = false;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/home-board') return ok(coreBoard()) as never;
      if (failNext) { failNext = false; throw new ApiError(500, 'server_error', '刷新排期失败'); }
      return ok(stageRows()) as never;
    });
    const store = useHomeBoardStore();
    await store.load();
    failNext = true;
    await store.loadSchedule();

    expect(store.partitions.schedule.loaded).toBe(true);
    expect(store.partitions.schedule.error).toBe('刷新排期失败');
    expect(store.ganttStages).toHaveLength(2);
  });

  it('核心分区失败不伪造指标/列表数据，独立 loadCore 只重发核心请求', async () => {
    let coreCalls = 0;
    let scheduleCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/stages') { scheduleCalls += 1; return ok(stageRows()) as never; }
      coreCalls += 1;
      if (coreCalls === 1) throw new ApiError(403, 'forbidden', '没有项目查看权限');
      return ok(coreBoard()) as never;
    });
    const store = useHomeBoardStore();
    await store.load();

    expect(store.partitions.core.status).toBe(403);
    expect(store.partitions.core.error).toBe('没有项目查看权限');
    expect(store.board).toBeNull();
    expect(scheduleCalls).toBe(1);

    await store.loadCore();
    expect(coreCalls).toBe(2);
    expect(scheduleCalls).toBe(1);
    expect(store.partitions.core.error).toBe('');
  });

  it.each([401, 403])('核心返回 %s 不自动重试', async (status) => {
    vi.useFakeTimers();
    try {
      let calls = 0;
      vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
        if (path === '/stages') return ok(stageRows()) as never;
        calls += 1;
        throw new ApiError(status, status === 401 ? 'unauthenticated' : 'forbidden', status === 401 ? '未登录' : '无权限');
      });
      const store = useHomeBoardStore();
      const p = store.loadCore();
      await vi.runAllTicks();
      await p;
      await vi.advanceTimersByTimeAsync(6000);
      expect(calls).toBe(1);
      expect(store.partitions.core.status).toBe(status);
    } finally {
      vi.useRealTimers();
    }
  });

  it('排期返回非数组异常结构视为错误而非空排期', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) =>
      path === '/home-board' ? ok(coreBoard()) as never : ok({ unexpected: true }) as never);
    const store = useHomeBoardStore();
    await store.load();
    expect(store.partitions.schedule.loaded).toBe(false);
    expect(store.partitions.schedule.error).toContain('格式');
  });
});

describe('homeBoard R1 快照 revision 与通知 revision 隔离', () => {
  function deferred<T>() {
    let resolve!: (v: T) => void;
    const promise = new Promise<T>((r) => { resolve = r; });
    return { promise, resolve };
  }

  function boardWithName(name: string): HomeBoardData {
    const b = coreBoard();
    return { ...b, project: { id: 1, name } };
  }

  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it.each(['core-first', 'schedule-first'] as const)('核心 rev9 与排期 rev12 在 %s 完成顺序下写入 revision 只取核心快照', async (order) => {
    const coreDef = deferred<ReturnType<typeof ok>>();
    const schedDef = deferred<ReturnType<typeof ok>>();
    vi.spyOn(apiClient, 'get').mockImplementation((path: string) =>
      path === '/home-board' ? coreDef.promise as never : schedDef.promise as never);
    const store = useHomeBoardStore();
    const p = store.load();

    if (order === 'core-first') {
      coreDef.resolve(ok(boardWithName('核心rev9快照'), 9));
      await coreDef.promise;
      await new Promise((r) => setTimeout(r, 10));
      schedDef.resolve(ok(stageRows(), 12));
    } else {
      schedDef.resolve(ok(stageRows(), 12));
      await schedDef.promise;
      await new Promise((r) => setTimeout(r, 10));
      coreDef.resolve(ok(boardWithName('核心rev9快照'), 9));
    }
    await p;

    expect(store.coreRevision).toBe(9);
    expect(store.revision).toBe(9);
    expect(store.scheduleRevision).toBe(12);
    expect(store.board?.project?.name).toBe('核心rev9快照');
    expect(store.ganttStages).toHaveLength(2);
  });

  it('并发本地写已推进核心 revision 时丢弃过期核心响应并自动补拉，revision 不倒退', async () => {
    const first = deferred<ReturnType<typeof ok>>();
    let calls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation((path: string) => {
      if (path !== '/home-board') return Promise.resolve(ok(stageRows(), 8) as never);
      calls += 1;
      if (calls === 1) return first.promise as never;
      return Promise.resolve(ok(boardWithName('rev10最新快照'), 10) as never);
    });
    const store = useHomeBoardStore();
    const p = store.loadCore();
    store.revision = 10;
    first.resolve(ok(boardWithName('rev8过期快照'), 8));
    await p;

    expect(calls).toBe(2);
    expect(store.revision).toBe(10);
    expect(store.board?.project?.name).toBe('rev10最新快照');
  });

  it('并发排期写推进排期 revision 时旧排期响应不倒退也不触碰核心写入 revision', async () => {
    const first = deferred<ReturnType<typeof ok>>();
    let schedCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation((path: string) => {
      if (path === '/home-board') return Promise.resolve(ok(boardWithName('核心rev9'), 9) as never);
      schedCalls += 1;
      if (schedCalls === 1) return first.promise as never;
      return Promise.resolve(ok(stageRows(), 11) as never);
    });
    const store = useHomeBoardStore();
    await store.loadCore();
    const p = store.loadSchedule();
    store.scheduleRevision = 10;
    first.resolve(ok(stageRows(), 6));
    await p;

    expect(schedCalls).toBe(2);
    expect(store.scheduleRevision).toBe(11);
    expect(store.revision).toBe(9);
  });

  it('SSE 通知只推进 noticeRevision，不直接改写写入使用的核心快照 revision', async () => {
    let coreCalls = 0;
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      if (path === '/stages') return ok(stageRows(), 9) as never;
      coreCalls += 1;
      return ok(boardWithName(`核心rev${coreCalls > 1 ? 11 : 9}`), coreCalls > 1 ? 11 : 9) as never;
    });

    const instances: Array<{ onmessage: ((ev: { data: string }) => void) | null }> = [];
    class FakeEventSource {
      onmessage: ((ev: { data: string }) => void) | null = null;
      constructor() { instances.push(this); }
      addEventListener() {}
      close() {}
    }
    vi.stubGlobal('EventSource', FakeEventSource);
    try {
      const store = useHomeBoardStore();
      await store.load();
      expect(store.revision).toBe(9);
      store.startRealtime();
      instances[0]?.onmessage?.({ data: JSON.stringify({ revision: 15 }) });
      expect(store.noticeRevision).toBe(15);
      expect(store.revision).toBe(9);

      await new Promise((r) => setTimeout(r, 300));
      expect(coreCalls).toBe(2);
      expect(store.revision).toBe(11);
      expect(store.noticeRevision).toBe(15);
      store.stopRealtime();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
