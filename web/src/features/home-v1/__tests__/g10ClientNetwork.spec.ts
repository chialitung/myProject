import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { ApiClient, ApiError, NetworkError } from '../../../api/client';
import { useNetworkStore } from '../../../stores/network';

const originalOnLine = Object.getOwnPropertyDescriptor(Navigator.prototype, 'onLine')
  || Object.getOwnPropertyDescriptor(navigator, 'onLine');

function setOnLine(value: boolean) {
  Object.defineProperty(navigator, 'onLine', { configurable: true, get: () => value });
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('apiClient G-10 离线写保护与冲突错误归一', () => {
  beforeEach(() => {
    document.cookie = 'tm2_csrf=testcsrf; path=/';
  });
  afterEach(() => {
    if (originalOnLine) Object.defineProperty(navigator, 'onLine', originalOnLine);
  });

  it('离线时阻止写请求且不发出网络调用，错误码为 offline 并保留原因说明', async () => {
    setOnLine(false);
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ data: { id: 1 } }));
    const client = new ApiClient({ fetchImpl });
    await expect(client.patch('/records/task/5', { changes: { title: '离线草稿' } }, { ifMatch: 3 }))
      .rejects.toMatchObject({ status: 0, code: 'offline' });
    expect(fetchImpl).not.toHaveBeenCalled();
    await expect(client.post('/records', { kind: 'task', data: {} })).rejects.toBeInstanceOf(ApiError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it('恢复在线后写请求正常发送', async () => {
    setOnLine(true);
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ data: { id: 5 }, revision: 4 }));
    const client = new ApiClient({ fetchImpl });
    const res = await client.patch('/records/task/5', { changes: { title: '在线保存' } }, { ifMatch: 3 });
    expect(res.data).toEqual({ id: 5 });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('保存接口 409 版本冲突映射为 revision_conflict，依赖未完成 409 保持原业务码', async () => {
    setOnLine(true);
    const fetchImpl = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: '版本冲突：他人已修改' }, 409))
      .mockResolvedValueOnce(jsonResponse({ detail: '数据版本过旧' }, 409))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'unfinished_dependencies', message: '仍有未完成依赖' } }, 409))
      .mockResolvedValueOnce(jsonResponse({ detail: '备份目标已存在' }, 409));
    const client = new ApiClient({ fetchImpl });

    const e1 = await client.patch('/records/task/5', { changes: {} }, { ifMatch: 3 }).catch((e) => e);
    expect(e1).toBeInstanceOf(ApiError);
    expect(e1.status).toBe(409);
    expect(e1.code).toBe('revision_conflict');
    expect(e1.message).toBe('版本冲突：他人已修改');

    const e2 = await client.patch('/stages/11', { changes: {} }, { ifMatch: 3 }).catch((e) => e);
    expect(e2.code).toBe('revision_conflict');

    const e3 = await client.patch('/records/task/5', { changes: {} }, { ifMatch: 3 }).catch((e) => e);
    expect(e3.code).toBe('unfinished_dependencies');

    const e4 = await client.post('/database/restore', { file: 'x' }).catch((e) => e);
    expect(e4.code).not.toBe('revision_conflict');
  });

  it('模块与阶段显式重复 ID 的真实 409 conflict 包络保留业务码，不进版本冲突', async () => {
    setOnLine(true);
    const dupBody = {
      error: { code: 'conflict', message: '该 ID 已存在', details: { kind: 'module', id: 12 } },
      revision: 12,
    };
    const fetchImpl = vi.fn()
      .mockResolvedValueOnce(jsonResponse(dupBody, 409))
      .mockResolvedValueOnce(jsonResponse({ ...dupBody, error: { ...dupBody.error, details: { kind: 'stage', id: 11, current_revision: 15 } } }, 409))
      .mockResolvedValueOnce(jsonResponse({ detail: '该 ID 已存在' }, 409))
      .mockResolvedValueOnce(jsonResponse({ error: { code: 'conflict', message: '资源状态冲突' } }, 409))
      .mockResolvedValueOnce(jsonResponse({ detail: '版本冲突：revision 不一致' }, 409));
    const client = new ApiClient({ fetchImpl });

    const modDup = await client.post('/modules', { id: 12, name: '重复' }).catch((e) => e);
    expect(modDup).toMatchObject({ status: 409, code: 'conflict', message: '该 ID 已存在' });

    const stgDup = await client.post('/stages', { id: 11, name: '重复阶段' }).catch((e) => e);
    expect(stgDup).toMatchObject({ status: 409, code: 'conflict', message: '该 ID 已存在' });

    const detailDup = await client.post('/modules', { id: 12 }).catch((e) => e);
    expect(detailDup.code).toBe('http_409');

    const genericConflict = await client.patch('/stages/11', { changes: {} }, { ifMatch: 4 }).catch((e) => e);
    expect(genericConflict.code).toBe('conflict');

    const realVer = await client.patch('/stages/11', { changes: {} }, { ifMatch: 4 }).catch((e) => e);
    expect(realVer.code).toBe('revision_conflict');
  });

  it('网络不可达发送 network-error 事件，下一次可达响应发送 network-reachable 事件', async () => {
    setOnLine(true);
    const events: string[] = [];
    const onErr = () => events.push('err');
    const onOk = () => events.push('ok');
    window.addEventListener('tm2:network-error', onErr);
    window.addEventListener('tm2:network-reachable', onOk);
    try {
      const fetchImpl = vi.fn()
        .mockRejectedValueOnce(new TypeError('Failed to fetch'))
        .mockResolvedValueOnce(jsonResponse({ data: [] }));
      const client = new ApiClient({ fetchImpl });
      await expect(client.get('/stages')).rejects.toBeInstanceOf(NetworkError);
      await client.get('/stages');
      expect(events).toEqual(['err', 'ok']);
    } finally {
      window.removeEventListener('tm2:network-error', onErr);
      window.removeEventListener('tm2:network-reachable', onOk);
    }
  });
});

describe('network store 离线持续与恢复状态', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });
  afterEach(() => {
    if (originalOnLine) Object.defineProperty(navigator, 'onLine', originalOnLine);
  });

  it('离线后保持提示，浏览器 online 后等待手动重新连接再派发刷新事件', () => {
    setOnLine(true);
    const store = useNetworkStore();
    const reconnects = vi.fn();
    window.addEventListener('tm2:reconnect', reconnects);

    setOnLine(false);
    store.handleOffline();
    expect(store.isOffline).toBe(true);
    expect(store.offlineBannerVisible).toBe(true);

    setOnLine(true);
    store.handleOnline();
    expect(store.offlineBannerVisible).toBe(true);
    expect(reconnects).not.toHaveBeenCalled();

    expect(store.reconnect()).toBe(true);
    expect(store.offlineBannerVisible).toBe(false);
    expect(reconnects).toHaveBeenCalledTimes(1);
    window.removeEventListener('tm2:reconnect', reconnects);
  });

  it('网络仍未恢复时点击重新连接保留离线提示', () => {
    setOnLine(false);
    const store = useNetworkStore();
    store.handleOffline();
    expect(store.reconnect()).toBe(false);
    expect(store.offlineBannerVisible).toBe(true);
    expect(store.notice).toContain('仍未连接');
  });
});
