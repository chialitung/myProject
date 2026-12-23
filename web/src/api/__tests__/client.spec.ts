import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiClient, ApiError, NetworkError, TimeoutError } from '../client';

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function clearCookies() {
  document.cookie.split(';').forEach((part) => {
    const key = part.trim().split('=')[0];
    if (key) document.cookie = `${key}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
  });
}

describe('ApiClient', () => {
  beforeEach(() => clearCookies());
  afterEach(() => vi.useRealTimers());

  it('injects CSRF cookie header, X-Requested-With and Content-Type on unsafe requests', async () => {
    document.cookie = 'tm2_csrf=tok-cookie; path=/';
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ data: { ok: true }, revision: 3 }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    const result = await client.post<{ ok: boolean }>('/records', { title: '任务' });
    expect(result.data).toEqual({ ok: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v2/records');
    const headers = new Headers(init.headers as HeadersInit);
    expect(headers.get('X-CSRF-Token')).toBe('tok-cookie');
    expect(headers.get('X-Requested-With')).toBe('XMLHttpRequest');
    expect(headers.get('Content-Type')).toBe('application/json');
  });

  it('ensureSession fetches session once and reuses session csrf token when cookie missing', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ data: { csrf_token: 'sess-tok' }, revision: 2 }))
      .mockResolvedValueOnce(jsonResponse({ data: { id: 1 }, revision: 3 }))
      .mockResolvedValueOnce(jsonResponse({ data: { id: 2 }, revision: 4 }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await client.ensureSession();
    await client.ensureSession();
    await client.post('/records', { kind: 'task' });
    await client.post('/records', { kind: 'task' });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v2/session');
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get('X-CSRF-Token')).toBe('sess-tok');
  });

  it('POST adds UUID Idempotency-Key and honors caller-provided key on retry', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse({ data: {}, revision: 1 }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await client.post('/records', { title: 'a' });
    const key1 = new Headers(fetchMock.mock.calls[0][1].headers).get('Idempotency-Key');
    expect(key1).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
    await client.post('/records', { title: 'a' }, { idempotencyKey: 'fixed-key-1' });
    await client.post('/records', { title: 'a' }, { idempotencyKey: 'fixed-key-1' });
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get('Idempotency-Key')).toBe('fixed-key-1');
    expect(new Headers(fetchMock.mock.calls[2][1].headers).get('Idempotency-Key')).toBe('fixed-key-1');
  });

  it('PATCH without If-Match or cached ETag throws local 428 without calling fetch', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn();
    const client = new ApiClient({ fetchImpl: fetchMock });
    await expect(client.patch('/records/task/1', { title: 'x' })).rejects.toMatchObject({
      name: 'ApiError',
      status: 428,
      code: 'precondition_required',
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('GET parses ETag rev-n into meta and PATCH reuses it when ifMatch omitted', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ data: { id: 1, title: '旧' }, revision: 7 }, 200, { ETag: '"rev-7"' }))
      .mockResolvedValueOnce(jsonResponse({ data: { item: { id: 1, title: '新' } }, revision: 8 }, 200, { ETag: '"rev-8"' }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    const got = await client.get<{ title: string }>('/records/task/1');
    expect(got.etag).toBe('"rev-7"');
    expect(got.meta.revision).toBe(7);
    await client.patch('/records/task/1', { changes: { title: '新' } });
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get('If-Match')).toBe('"rev-7"');
  });

  it('explicit numeric ifMatch is formatted as quoted rev-n and /commands requires If-Match', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse({ data: {}, revision: 12 }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await expect(client.post('/commands', { ops: [] })).rejects.toBeInstanceOf(ApiError);
    await client.patch('/records/task/1', { changes: {} }, { ifMatch: 11 });
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get('If-Match')).toBe('"rev-11"');
    await client.post('/commands', { ops: [{}] }, { ifMatch: 12 });
    expect(new Headers(fetchMock.mock.calls[1][1].headers).get('If-Match')).toBe('"rev-12"');
  });

  it('maps 428, 412, 409 and 422 envelopes into ApiError with currentRevision and details', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const cases = [
      { status: 428, code: 'precondition_required', details: null, current: undefined, bodyRevision: undefined },
      { status: 412, code: 'revision_conflict', details: { current_revision: 33 }, current: 33, bodyRevision: 33 },
      { status: 409, code: 'confirm_deletion', details: { confirmations: [{ type: 'task', id: 1 }] }, current: undefined, bodyRevision: undefined },
      { status: 422, code: 'validation_error', details: { fields: [{ field: 'title', code: 'required', message: '必填' }] }, current: undefined, bodyRevision: undefined },
    ];
    for (const item of cases) {
      const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
        error: { code: item.code, message: '业务错误消息', details: item.details, request_id: 'req-1' },
        ...(item.bodyRevision !== undefined ? { revision: item.bodyRevision } : {}),
      }, item.status));
      const client = new ApiClient({ fetchImpl: fetchMock });
      try {
        await client.get('/records');
        throw new Error('should have thrown');
      } catch (err) {
        expect(err).toBeInstanceOf(ApiError);
        const apiErr = err as ApiError;
        expect(apiErr.status).toBe(item.status);
        expect(apiErr.code).toBe(item.code);
        expect(apiErr.message).toBe('业务错误消息');
        expect(apiErr.details).toEqual(item.details);
        expect(apiErr.currentRevision).toBe(item.current);
        expect(apiErr.requestId).toBe('req-1');
      }
    }
  });

  it('extracts currentRevision from error.details when top-level revision is absent', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      error: { code: 'revision_conflict', message: '版本冲突', details: { current_revision: 99 } },
    }, 412));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await expect(client.patch('/records/task/1', {}, { ifMatch: 5 })).rejects.toMatchObject({
      status: 412,
      code: 'revision_conflict',
      currentRevision: 99,
    });
  });

  it('timeout aborts fetch and throws TimeoutError', async () => {
    document.cookie = 'tm2_csrf=c1; path=/';
    const fetchMock = vi.fn((_url, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
    }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await expect(client.get('/records', { timeoutMs: 25 })).rejects.toBeInstanceOf(TimeoutError);
    expect(fetchMock.mock.calls[0]![1]!.signal?.aborted).toBe(true);
  });

  it('external AbortSignal aborts request and does not become TimeoutError', async () => {
    const fetchMock = vi.fn((_url, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
    }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    const external = new AbortController();
    const promise = client.get('/records', { signal: external.signal });
    external.abort();
    await expect(promise).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('wraps fetch network rejection into NetworkError', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('fetch failed'));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await expect(client.get('/records')).rejects.toBeInstanceOf(NetworkError);
  });

  it('serializes query params including arrays and omits nullish values', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ data: { items: [] }, revision: 1 }));
    const client = new ApiClient({ fetchImpl: fetchMock });
    await client.get('/records', { params: { kind: 'task', status: ['todo', 'doing'], module_id: undefined, q: '' } });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v2/records?kind=task&status=todo%2Cdoing');
  });
});
