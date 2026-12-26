import type { ApiErrorBody, BootstrapData, Envelope, SessionData } from './types';

export interface ResponseMeta {
  etag: string | null;
  revision: number | null;
  headers: Headers;
}

export interface ApiResult<T> {
  data: T;
  revision: number | null;
  etag: string | null;
  meta: ResponseMeta;
}

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  ifMatch?: number | string | null;
  idempotencyKey?: string;
  headers?: Record<string, string>;
  params?: Record<string, string | number | boolean | null | undefined | Array<string | number>>;
  skipIfMatch?: boolean;
}

type FetchLike = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown> | null;
  readonly currentRevision?: number;
  readonly requestId?: string;

  constructor(status: number, code: string, message: string, details: Record<string, unknown> | null = null, options?: { currentRevision?: number; requestId?: string }) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
    this.currentRevision = options?.currentRevision;
    this.requestId = options?.requestId;
  }
}

export class NetworkError extends Error {
  readonly cause?: unknown;

  constructor(message = '网络连接失败，请稍后重试', cause?: unknown) {
    super(message);
    this.name = 'NetworkError';
    this.cause = cause;
  }
}

export class TimeoutError extends Error {
  readonly timeoutMs: number;

  constructor(timeoutMs: number) {
    super(`请求超时（${timeoutMs}ms）`);
    this.name = 'TimeoutError';
    this.timeoutMs = timeoutMs;
  }
}

export function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(';')) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      try {
        return decodeURIComponent(trimmed.slice(prefix.length));
      } catch {
        return trimmed.slice(prefix.length);
      }
    }
  }
  return null;
}

export function formatIfMatch(value: number | string): string {
  if (typeof value === 'number') return `"rev-${value}"`;
  const trimmed = value.trim();
  if (trimmed.startsWith('"') && trimmed.endsWith('"')) return trimmed;
  if (/^\d+$/.test(trimmed)) return `"rev-${trimmed}"`;
  if (trimmed.startsWith('rev-')) return `"${trimmed}"`;
  return trimmed;
}

export function parseEtagRevision(etag: string | null): number | null {
  if (!etag) return null;
  const match = /rev-(\d+)/.exec(etag);
  return match ? Number(match[1]) : null;
}

export function createUuid(): string {
  const cryptoObj = globalThis.crypto;
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') return cryptoObj.randomUUID();
  const bytes = new Uint8Array(16);
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') cryptoObj.getRandomValues(bytes);
  else for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

function isUnsafeMethod(method: string): boolean {
  return !['GET', 'HEAD', 'OPTIONS'].includes(method);
}

let transportFailureNotified = false;

function notifyTransportState(state: 'failed' | 'reachable'): void {
  if (typeof window === 'undefined' || typeof CustomEvent !== 'function') return;
  if (state === 'failed') {
    if (transportFailureNotified) return;
    transportFailureNotified = true;
    window.dispatchEvent(new CustomEvent('tm2:network-error'));
    return;
  }
  if (!transportFailureNotified) return;
  transportFailureNotified = false;
  window.dispatchEvent(new CustomEvent('tm2:network-reachable'));
}

function isVersionConflictCode(status: number, code: string, details: Record<string, unknown> | null, url: string, message: string): boolean {
  if (code === 'revision_conflict' || code === 'version_conflict' || code === 'revision_mismatch' || code === 'version_mismatch') return true;
  if (status !== 409 || code === 'conflict') return false;
  if (code === 'unfinished_dependencies' || code === 'id_conflict' || code === 'retired_id' || code === 'confirm_deletion') return false;
  if (!/\/(records|stages|modules)(\/|$|\?)/.test(url) && !url.includes('/commands')) return false;
  if (/版本/.test(message) || /\b(revision|version)\b/i.test(message)) {
    return /冲突|过旧|过期|落后|不一致|不匹配|已变更|已更新|conflict|mismatch|outdated|stale/i.test(message);
  }
  return /数据已被(他人)?修改/.test(message) || (typeof details?.current_revision === 'number' && code !== 'http_409');
}

function requiresIfMatch(method: string, path: string, options: RequestOptions): boolean {
  if (options.skipIfMatch) return false;
  if (method === 'PATCH' || method === 'PUT' || method === 'DELETE') return true;
  return method === 'POST' && path.includes('/commands');
}

export class ApiClient {
  readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;
  private readonly etags = new Map<string, { etag: string; revision: number | null }>();
  private sessionPromise: Promise<SessionData> | null = null;
  private csrfToken: string | null = null;

  constructor(options: { baseUrl?: string; fetchImpl?: FetchLike } = {}) {
    this.baseUrl = (options.baseUrl ?? '/api/v2').replace(/\/$/, '');
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init));
  }

  getEtag(path: string): string | null {
    return this.etags.get(this.resolveUrl(path, {}))?.etag ?? this.etags.get(this.buildUrl(path))?.etag ?? null;
  }

  private buildUrl(path: string, params?: RequestOptions['params']): string {
    const base = path.startsWith('/api/') || /^https?:\/\//.test(path)
      ? path
      : `${this.baseUrl}/${path.replace(/^\//, '')}`;
    if (!params || Object.keys(params).length === 0) return base;
    const url = new URL(base, 'http://tm-board2.local');
    for (const [key, value] of Object.entries(params)) {
      if (value === undefined || value === null || value === '') continue;
      if (Array.isArray(value)) {
        if (value.length) url.searchParams.set(key, value.join(','));
      } else {
        url.searchParams.set(key, String(value));
      }
    }
    const query = url.searchParams.toString();
    const relative = base.startsWith('http://') || base.startsWith('https://') ? url.toString() : `${url.pathname}${url.search}`;
    return relative || query;
  }

  private resolveUrl(path: string, options: RequestOptions): string {
    return this.buildUrl(path, options.params);
  }

  async ensureSession(force = false): Promise<SessionData> {
    if (!force && this.sessionPromise) return this.sessionPromise;
    this.sessionPromise = (async () => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 10000);
      try {
        const response = await this.fetchImpl(this.buildUrl('/session'), {
          method: 'GET',
          credentials: 'same-origin',
          signal: controller.signal,
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
        });
        if (!response.ok) throw await this.toApiError(response, this.buildUrl('/session'));
        const body = (await response.json()) as Envelope<SessionData> | SessionData;
        const data = (body && typeof body === 'object' && 'data' in body ? (body as Envelope<SessionData>).data : body) as SessionData;
        if (data?.csrf_token) this.csrfToken = data.csrf_token;
        const etag = response.headers.get('ETag');
        const revision = (body as Envelope<SessionData>).revision ?? parseEtagRevision(etag);
        this.etags.set(this.buildUrl('/session'), { etag: etag ?? '', revision });
        return data;
      } finally {
        clearTimeout(timer);
      }
    })();
    try {
      return await this.sessionPromise;
    } catch (error) {
      this.sessionPromise = null;
      throw this.normalizeTransportError(error, 10000);
    }
  }

  get<T>(path: string, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.request<T>('GET', path, undefined, options);
  }

  post<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.request<T>('POST', path, body, options);
  }

  put<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.request<T>('PUT', path, body, options);
  }

  patch<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.request<T>('PATCH', path, body, options);
  }

  del<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.request<T>('DELETE', path, body, options);
  }

  delete<T>(path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    return this.del<T>(path, body, options);
  }

  bootstrap(): Promise<ApiResult<BootstrapData>> {
    return this.get<BootstrapData>('/bootstrap');
  }

  async request<T>(method: string, path: string, body?: unknown, options: RequestOptions = {}): Promise<ApiResult<T>> {
    const upperMethod = method.toUpperCase();
    const url = this.buildUrl(path, options.params);
    if (isUnsafeMethod(upperMethod) && typeof navigator !== 'undefined' && navigator.onLine === false) {
      notifyTransportState('failed');
      throw new ApiError(0, 'offline', '当前处于离线状态，修改未提交到服务器；本地输入已保留，请恢复网络后重试。');
    }
    const headers = new Headers(options.headers);
    headers.set('X-Requested-With', 'XMLHttpRequest');
    headers.set('Accept', 'application/json');

    if (isUnsafeMethod(upperMethod)) {
      let csrf = readCookie('tm2_csrf') ?? this.csrfToken;
      if (!csrf) {
        const session = await this.ensureSession();
        csrf = readCookie('tm2_csrf') ?? session.csrf_token ?? this.csrfToken;
      }
      if (csrf) headers.set('X-CSRF-Token', csrf);

      const explicitIfMatch = options.ifMatch !== undefined && options.ifMatch !== null && options.ifMatch !== '';
      if (requiresIfMatch(upperMethod, url, options) || explicitIfMatch) {
        const cached = this.etags.get(url)?.etag ?? this.getEtag(path);
        const candidate = options.ifMatch ?? cached;
        if (candidate === undefined || candidate === null || candidate === '') {
          throw new ApiError(428, 'precondition_required', '缺少 If-Match 版本条件');
        }
        headers.set('If-Match', typeof candidate === 'number' || /^\d+$/.test(String(candidate)) || String(candidate).startsWith('rev-')
          ? formatIfMatch(candidate)
          : String(candidate));
      }

      if (upperMethod === 'POST') {
        headers.set('Idempotency-Key', options.idempotencyKey ?? createUuid());
      }
    }

    if (body !== undefined) headers.set('Content-Type', 'application/json');

    const timeoutMs = options.timeoutMs ?? (upperMethod === 'GET' || upperMethod === 'HEAD' ? 10000 : 20000);
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const onExternalAbort = () => controller.abort();
    if (options.signal) {
      if (options.signal.aborted) controller.abort();
      else options.signal.addEventListener('abort', onExternalAbort, { once: true });
    }

    try {
      const response = await this.fetchImpl(url, {
        method: upperMethod,
        credentials: 'same-origin',
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      notifyTransportState('reachable');

      if (!response.ok) throw await this.toApiError(response, url);

      if (response.status === 204) {
        return { data: undefined as T, revision: null, etag: response.headers.get('ETag'), meta: { etag: response.headers.get('ETag'), revision: null, headers: response.headers } };
      }

      const raw = (await response.json()) as Envelope<T> | T;
      const etag = response.headers.get('ETag');
      const etagRev = parseEtagRevision(etag);
      let data: T = raw as T;
      let revision: number | null = etagRev;
      if (raw && typeof raw === 'object' && 'data' in raw && ('revision' in raw || Object.keys(raw).length === 1 || etag !== null)) {
        const envelope = raw as Envelope<T>;
        data = envelope.data;
        if (typeof envelope.revision === 'number') revision = envelope.revision;
      }
      if (etag) this.etags.set(url, { etag, revision });
      return { data, revision, etag, meta: { etag, revision, headers: response.headers } };
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.status === 403 && error.code === 'csrf_failed') {
          this.sessionPromise = null;
          this.csrfToken = null;
        }
        throw error;
      }
      const normalized = this.normalizeTransportError(error, timeoutMs, timedOut);
      if (normalized instanceof NetworkError) notifyTransportState('failed');
      throw normalized;
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener('abort', onExternalAbort);
    }
  }

  private normalizeTransportError(error: unknown, timeoutMs: number, timedOut = false): Error {
    if (timedOut) return new TimeoutError(timeoutMs);
    if (error instanceof TimeoutError || error instanceof NetworkError) return error;
    if (error instanceof DOMException && error.name === 'AbortError') return error;
    return new NetworkError('网络连接失败，请稍后重试', error);
  }

  private async toApiError(response: Response, requestUrl = response.url): Promise<ApiError> {
    let body: Partial<ApiErrorBody> = {};
    let envelopeRevision: number | undefined;
    try {
      const parsed = (await response.json()) as Partial<ApiErrorBody> & { revision?: number };
      body = parsed ?? {};
      if (typeof parsed.revision === 'number') envelopeRevision = parsed.revision;
    } catch {
      // ignore non-JSON error body
    }
    const err = body.error;
    const rawDetail = (body as { detail?: unknown }).detail;
    const detailMessage = typeof rawDetail === 'string' && rawDetail.trim() ? rawDetail : '';
    const details = err?.details && typeof err.details === 'object' ? err.details : null;
    const rawCurrent = details && typeof details.current_revision === 'number' ? details.current_revision : envelopeRevision;
    const rawCode = err?.code ?? `http_${response.status}`;
    const message = err?.message || detailMessage || `请求失败（${response.status}）`;
    const code = isVersionConflictCode(response.status, rawCode, details, requestUrl, message) ? 'revision_conflict' : rawCode;
    return new ApiError(
      response.status,
      code,
      message,
      details,
      { currentRevision: rawCurrent, requestId: err?.request_id },
    );
  }
}

export const apiClient = new ApiClient();
