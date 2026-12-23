import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SseClient, type LockManagerLike } from '../sse';
import type { RevisionNotice } from '../../api/types';

class MockEventSource {
  static instances: MockEventSource[] = [];
  url: string;
  closed = false;
  onopen: ((ev?: unknown) => void) | null = null;
  onerror: ((ev?: unknown) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  private listeners = new Map<string, Array<(ev: Event) => void>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, cb: (ev: Event) => void) {
    const list = this.listeners.get(type) ?? [];
    list.push(cb);
    this.listeners.set(type, list);
  }

  removeEventListener() {}

  close() {
    this.closed = true;
  }

  emitOpen() {
    this.onopen?.({});
  }

  emitError() {
    this.onerror?.({});
  }

  emitMessage(data: string, lastEventId = '') {
    const ev = new MessageEvent('message', { data, lastEventId });
    this.onmessage?.(ev);
  }

  emitRevision(data: string, lastEventId = '') {
    const ev = new MessageEvent('revision', { data, lastEventId });
    for (const cb of this.listeners.get('revision') ?? []) cb(ev);
  }
}

class MockBroadcastChannel {
  static channels = new Map<string, Set<MockBroadcastChannel>>();
  onmessage: ((ev: MessageEvent) => void) | null = null;
  name: string;
  closed = false;

  constructor(name: string) {
    this.name = name;
    const set = MockBroadcastChannel.channels.get(name) ?? new Set();
    set.add(this);
    MockBroadcastChannel.channels.set(name, set);
  }

  postMessage(data: unknown) {
    for (const peer of MockBroadcastChannel.channels.get(this.name) ?? []) {
      if (peer !== this && !peer.closed) peer.onmessage?.(new MessageEvent('message', { data }));
    }
  }

  close() {
    this.closed = true;
    MockBroadcastChannel.channels.get(this.name)?.delete(this);
  }
}

class MockLockManager implements LockManagerLike {
  private queue: Array<() => void> = [];
  private held = false;

  request(_name: string, _options: { mode: 'exclusive'; signal?: AbortSignal }, callback: (lock: unknown) => Promise<void>): Promise<unknown> {
    return new Promise((resolve, reject) => {
      const run = () => {
        this.held = true;
        callback(null).then((value) => {
          this.held = false;
          this.drain();
          resolve(value);
        }, reject);
      };
      _options.signal?.addEventListener('abort', () => {
        if (this.held) return;
        const idx = this.queue.indexOf(run);
        if (idx >= 0) this.queue.splice(idx, 1);
        reject(new DOMException('Aborted', 'AbortError'));
      });
      if (this.held) this.queue.push(run);
      else run();
    });
  }

  private drain() {
    const next = this.queue.shift();
    next?.();
  }
}

describe('SseClient', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockEventSource.instances = [];
    MockBroadcastChannel.channels.clear();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('connects to /api/v2/events, parses revision events, ignores heartbeat and broadcasts to other tabs', () => {
    const receivedA: RevisionNotice[] = [];
    const receivedB: RevisionNotice[] = [];
    const channelFactory = (name: string) => new MockBroadcastChannel(name) as unknown as BroadcastChannel;
    const esFactory = (url: string) => new MockEventSource(url) as unknown as EventSource;
    const opts = { eventSourceFactory: esFactory, channelFactory, locks: null as LockManagerLike | null };

    const leader = new SseClient({ ...opts, tabId: 't1', onRevision: (n) => receivedA.push(n) });
    const follower = new SseClient({ ...opts, tabId: 't2', onRevision: (n) => receivedB.push(n) });
    leader.start();
    follower.start();
    expect(MockEventSource.instances.length).toBeGreaterThanOrEqual(1);
    const source = MockEventSource.instances[0];
    source.emitMessage(': ping');
    source.emitMessage('ping');
    expect(receivedA).toHaveLength(0);
    source.emitRevision(JSON.stringify({ revision: 15, scopes: ['record.changed'], ids: ['task:1'] }), '42');
    expect(receivedA).toHaveLength(1);
    expect(receivedA[0].revision).toBe(15);
    expect(receivedB.map((n) => n.revision)).toContain(15);
    expect(leader.lastEventId).toBe('42');
    leader.stop();
    follower.stop();
  });

  it('reconnects with exponential backoff 1s -> 2s and carries lastEventId in URL', () => {
    const esFactory = (url: string) => new MockEventSource(url) as unknown as EventSource;
    const client = new SseClient({ eventSourceFactory: esFactory, channelFactory: () => null, locks: null, baseDelayMs: 1000, maxDelayMs: 30000 });
    client.start();
    const first = MockEventSource.instances[0];
    first.emitMessage(JSON.stringify({ revision: 3 }), 'ev-99');
    first.emitOpen();
    first.emitError();
    expect(first.closed).toBe(true);
    vi.advanceTimersByTime(999);
    expect(MockEventSource.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(MockEventSource.instances).toHaveLength(2);
    expect(MockEventSource.instances[1].url).toContain('lastEventId=ev-99');
    MockEventSource.instances[1].emitError();
    vi.advanceTimersByTime(1999);
    expect(MockEventSource.instances).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(MockEventSource.instances).toHaveLength(3);
    client.stop();
  });

  it('broadcasts messages from other tabs to local listeners without infinite rebroadcast', () => {
    const received: RevisionNotice[] = [];
    const client = new SseClient({
      locks: new MockLockManager(),
      eventSourceFactory: (url) => new MockEventSource(url) as unknown as EventSource,
      channelFactory: (name) => new MockBroadcastChannel(name) as unknown as BroadcastChannel,
      onRevision: (n) => received.push(n),
    });
    client.start();
    const peerChannel = new MockBroadcastChannel('tm2-events');
    peerChannel.postMessage({ kind: 'revision', sender: 'other-tab', notice: { revision: 88 } });
    expect(received.map((n) => n.revision)).toContain(88);
    client.stop();
    peerChannel.close();
  });

  it('elects exactly one SSE leader among 3 tabs with locks and hands over on stop', async () => {
    const locks = new MockLockManager();
    const clients = ['a', 'b', 'c'].map((tabId) => new SseClient({
      tabId,
      locks,
      eventSourceFactory: (url) => new MockEventSource(url) as unknown as EventSource,
      channelFactory: (name) => new MockBroadcastChannel(name) as unknown as BroadcastChannel,
    }));
    clients.forEach((c) => c.start());
    expect(MockEventSource.instances).toHaveLength(1);
    expect(clients.filter((c) => c.leader)).toHaveLength(1);
    clients[0].stop();
    await Promise.resolve();
    await Promise.resolve();
    expect(MockEventSource.instances).toHaveLength(2);
    expect(clients[1].leader).toBe(true);
    clients[1].stop();
    await Promise.resolve();
    await Promise.resolve();
    expect(MockEventSource.instances).toHaveLength(3);
    expect(clients[2].leader).toBe(true);
    clients[2].stop();
  });
});
