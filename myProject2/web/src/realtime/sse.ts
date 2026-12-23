import type { RevisionNotice } from '../api/types';

export type SseStatus = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'stopped';

export interface LockManagerLike {
  request(
    name: string,
    options: { mode: 'exclusive'; signal?: AbortSignal },
    callback: (lock: unknown) => Promise<void>,
  ): Promise<unknown>;
}

export interface SseClientOptions {
  url?: string;
  channelName?: string;
  lockName?: string;
  eventSourceFactory?: (url: string) => EventSource;
  channelFactory?: (name: string) => BroadcastChannel | null;
  locks?: LockManagerLike | null;
  onRevision?: (notice: RevisionNotice) => void;
  baseDelayMs?: number;
  maxDelayMs?: number;
  tabId?: string;
}

let fallbackLeaderActive = false;

function randomId(): string {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return `tab-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function withQuery(url: string, key: string, value: string): string {
  const [base, query] = url.split('?');
  const params = new URLSearchParams(query ?? '');
  params.set(key, value);
  return `${base}?${params.toString()}`;
}

export class SseClient {
  readonly url: string;
  readonly tabId: string;
  private readonly channelName: string;
  private readonly lockName: string;
  private readonly esFactory: (url: string) => EventSource;
  private readonly channelFactory: (name: string) => BroadcastChannel | null;
  private readonly locks: LockManagerLike | null;
  private readonly listeners = new Set<(notice: RevisionNotice) => void>();
  private readonly baseDelayMs: number;
  private readonly maxDelayMs: number;

  private source: EventSource | null = null;
  private channel: BroadcastChannel | null = null;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private attempts = 0;
  private running = false;
  private isLeader = false;
  private usedFallbackLeader = false;
  private lockAbort: AbortController | null = null;
  private releaseLock: (() => void) | null = null;
  lastEventId = '';
  status: SseStatus = 'idle';

  constructor(options: SseClientOptions = {}) {
    this.url = options.url ?? '/api/v2/events';
    this.channelName = options.channelName ?? 'tm2-events';
    this.lockName = options.lockName ?? 'tm2-sse-leader';
    this.tabId = options.tabId ?? randomId();
    this.esFactory = options.eventSourceFactory ?? ((url) => new EventSource(url));
    this.channelFactory = options.channelFactory ?? ((name) => {
      try {
        return typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel(name) : null;
      } catch {
        return null;
      }
    });
    this.locks = options.locks !== undefined
      ? options.locks
      : (typeof navigator !== 'undefined' && navigator.locks ? (navigator.locks as unknown as LockManagerLike) : null);
    this.baseDelayMs = options.baseDelayMs ?? 1000;
    this.maxDelayMs = options.maxDelayMs ?? 30000;
    if (options.onRevision) this.listeners.add(options.onRevision);
  }

  get leader(): boolean {
    return this.isLeader;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.status = 'connecting';
    this.channel = this.channelFactory(this.channelName);
    if (this.channel) {
      this.channel.onmessage = (event: MessageEvent) => this.handleChannelMessage(event.data);
    }

    if (this.locks) {
      this.lockAbort = new AbortController();
      this.locks.request(
        this.lockName,
        { mode: 'exclusive', signal: this.lockAbort.signal },
        () => {
          if (!this.running) return Promise.resolve();
          this.isLeader = true;
          this.connectSource();
          return new Promise<void>((resolve) => {
            this.releaseLock = resolve;
          });
        },
      ).catch(() => {
        // lock aborted on stop
      });
    } else {
      if (!fallbackLeaderActive) {
        fallbackLeaderActive = true;
        this.usedFallbackLeader = true;
        this.isLeader = true;
        this.connectSource();
      }
    }
  }

  stop(): void {
    if (!this.running) return;
    this.running = false;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.closeSource();
    this.isLeader = false;
    if (this.usedFallbackLeader) {
      fallbackLeaderActive = false;
      this.usedFallbackLeader = false;
    }
    const release = this.releaseLock;
    this.releaseLock = null;
    if (release) release();
    this.lockAbort?.abort();
    this.lockAbort = null;
    if (this.channel) {
      this.channel.onmessage = null;
      this.channel.close();
      this.channel = null;
    }
    this.status = 'stopped';
  }

  onRevision(listener: (notice: RevisionNotice) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private connectSource(): void {
    if (!this.running) return;
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.closeSource();
    this.status = this.attempts === 0 ? 'connecting' : 'reconnecting';
    const target = this.lastEventId ? withQuery(this.url, 'lastEventId', this.lastEventId) : this.url;
    const source = this.esFactory(target);
    this.source = source;
    source.onopen = () => {
      if (!this.running || this.source !== source) return;
      this.attempts = 0;
      this.status = 'open';
    };
    source.onerror = () => {
      if (!this.running || this.source !== source) return;
      this.scheduleReconnect();
    };
    source.onmessage = (event: MessageEvent) => this.handleRawMessage(event);
    if (typeof source.addEventListener === 'function') {
      source.addEventListener('revision', (event) => this.handleRawMessage(event as MessageEvent));
    }
  }

  private scheduleReconnect(): void {
    this.closeSource();
    this.status = 'reconnecting';
    const delay = Math.min(this.maxDelayMs, this.baseDelayMs * 2 ** this.attempts);
    this.attempts += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connectSource();
    }, delay);
  }

  private closeSource(): void {
    if (this.source) {
      this.source.onopen = null;
      this.source.onerror = null;
      this.source.onmessage = null;
      try {
        this.source.close();
      } catch {
        // ignore close errors from mocks
      }
      this.source = null;
    }
  }

  private handleRawMessage(event: MessageEvent): void {
    const raw = event?.data;
    if (typeof raw === 'string') {
      const trimmed = raw.trim();
      if (!trimmed || trimmed.startsWith(':') || trimmed === 'ping') return;
      try {
        const parsed = JSON.parse(trimmed) as { revision?: number; scopes?: string[]; ids?: Array<string | number> };
        this.publishNotice(parsed, event.lastEventId || undefined);
      } catch {
        // ignore malformed event payload
      }
      return;
    }
    if (raw && typeof raw === 'object') this.publishNotice(raw as { revision?: number }, event.lastEventId || undefined);
  }

  private publishNotice(parsed: { revision?: number; scopes?: string[]; ids?: Array<string | number> }, lastEventId?: string): void {
    if (typeof parsed.revision !== 'number') return;
    if (lastEventId) this.lastEventId = lastEventId;
    const notice: RevisionNotice = { revision: parsed.revision, scopes: parsed.scopes, ids: parsed.ids, lastEventId: this.lastEventId || undefined };
    this.emitLocal(notice);
    if (this.isLeader && this.channel) {
      this.channel.postMessage({ kind: 'revision', notice, sender: this.tabId });
    }
  }

  private handleChannelMessage(data: unknown): void {
    if (!data || typeof data !== 'object') return;
    const msg = data as { kind?: string; notice?: RevisionNotice; sender?: string };
    if (msg.kind !== 'revision' || !msg.notice || msg.sender === this.tabId) return;
    if (msg.notice.lastEventId) this.lastEventId = msg.notice.lastEventId;
    this.emitLocal(msg.notice);
  }

  private emitLocal(notice: RevisionNotice): void {
    for (const listener of this.listeners) listener(notice);
  }
}

export { SseClient as SseManager };
