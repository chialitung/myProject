import worklet from './pcm.js?url';
import { apiClient, createUuid, readCookie } from '../../api/client';

export const base = '/api/v2/meetings';
export type Span = { start: number; end: number };
export type Turn = Span & { text: string; speaker: number; final: boolean; manual?: boolean };
export type Mark = Span & { id?: string; comment: string };
export type RecordInfo = { recognized?: number; source?: "live"|"import"; time_is_import?: boolean; id: string; title: string; length: number; created: number; finished: boolean; active?: boolean; pending?: boolean; audio_state?: "available"|"missing"|"removed"; analysis?: string; has_turns?: boolean };
export type Person = { name: string; org: string; role: string; note: string; stakeholder_id: number | null; stakeholder_name?: string };
export type Meeting = RecordInfo & { revision?: number; note?: string; insights?: {items: {category:string; text:string; speaker:number}[]}; people?: Record<number, Person>; turns: Turn[]; marks: Mark[] };

export function clock(sample: number) {
  const seconds = Math.floor(sample / 16000);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(value => String(value).padStart(2, '0')).join(':');
}

export class MeetingRequestError extends Error {
  constructor(readonly code: string, message: string) { super(message); }
}

export function connection() {
  const session = createUuid();
  return async function request<T>(path: string, body?: object, keepalive = false): Promise<T> {
    const headers = new Headers({'X-Meeting-Session': session, 'X-Requested-With': 'XMLHttpRequest'});
    const method = body === undefined ? 'GET' : 'POST';
    if (body !== undefined) {
      const csrf = readCookie('tm2_csrf') || (await apiClient.ensureSession()).csrf_token;
      headers.set('X-CSRF-Token', csrf);
      headers.set('Content-Type', body instanceof ArrayBuffer ? 'application/octet-stream' : 'application/json');
    }
    const response = await fetch(base + path, {
      headers, method, keepalive, cache: 'no-store', signal: AbortSignal.timeout(30000),
      body: body instanceof ArrayBuffer ? body : JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new MeetingRequestError(data.error?.code, data.error?.message || '会议请求失败，请重试');
    return data;
  };
}

export class Capture {
  private context = new AudioContext({ sampleRate: 16000 });
  private stream?: MediaStream;
  private node?: AudioWorkletNode;
  private flushed?: () => void;
  private disposed = false;
  private disconnected?: () => void;

  async prepare(device: string, disconnected: () => void) {
    await this.context.resume();
    await this.context.audioWorklet.addModule(worklet);
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { deviceId: device ? {exact: device} : undefined, channelCount: 1 },
    });
    this.stream = stream;
    if (this.disposed) {
      stream.getTracks().forEach(track => track.stop());
      throw Error('已取消录制');
    }
    this.disconnected = disconnected;
    stream.getAudioTracks()[0].onended = disconnected;
  }

  listen(accept: (pcm: Int16Array) => void) {
    const node = this.node = new AudioWorkletNode(this.context, 'meeting-pcm');
    node.onprocessorerror = () => this.disconnected?.();
    node.port.onmessage = ({data}) => {
      if (data === null) this.flushed?.();
      else if (!this.disposed) accept(data);
    };
    this.context.createMediaStreamSource(this.stream!).connect(node);
    node.connect(this.context.destination);
  }

  async flush() {
    if (this.node && !this.disposed) {
      await new Promise<void>(resolve => {
        this.flushed = resolve;
        this.node!.port.postMessage('stop');
        window.setTimeout(resolve, 800);
      });
    }
    this.close();
  }

  close() {
    if (this.disposed) return;
    this.disposed = true;
    this.flushed?.();
    this.disconnected = undefined;
    this.stream?.getTracks().forEach(track => { track.onended = null; track.stop(); });
    this.node?.port.close();
    this.node?.disconnect();
    if (this.context.state !== 'closed') void this.context.close();
  }
}
