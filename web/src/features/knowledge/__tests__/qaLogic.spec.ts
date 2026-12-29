import { describe, expect, it } from 'vitest';
import { SseParser, parseSseFrame } from '../../../api/qa';
import {
  conclusionBadge,
  findBasisSource,
  formatLatency,
  isFileSource,
  isOllamaModelReady,
  originKindLabel,
  parseVersionIdFromRef,
  splitRefSegments,
} from '../qaLogic';

describe('SseParser', () => {
  it('buffers cross-chunk frames and joins multi-line data', () => {
    const frames: Array<{ event: string; data: string }> = [];
    const parser = new SseParser((f) => frames.push(f));
    parser.push('event: sources\r\ndata: {"items":[');
    parser.push('1,2]}\r\n\r\ndata: {\n');
    parser.push('data: "a": 1\ndata: }\r\n\r\n');
    expect(frames).toHaveLength(2);
    expect(frames[0]).toEqual({ event: 'sources', data: '{"items":[1,2]}' });
    expect(frames[1].data).toBe('{\n"a": 1\n}');
    expect(JSON.parse(frames[1].data)).toEqual({ a: 1 });
    expect(frames[1].event).toBe('message');
  });

  it('handles CRLF split across chunks and trailing frame on flush', () => {
    const frames: Array<{ event: string; data: string }> = [];
    const parser = new SseParser((f) => frames.push(f));
    parser.push('event: done\r\ndata: {"ok":true}\r');
    parser.push('\n\r');
    parser.push('\n');
    parser.push('event: extra\ndata: {"tail":1}');
    parser.flush();
    expect(frames).toEqual([
      { event: 'done', data: '{"ok":true}' },
      { event: 'extra', data: '{"tail":1}' },
    ]);
  });

  it('ignores comments and non-data keepalive blocks', () => {
    expect(parseSseFrame(': ping')).toBeNull();
    expect(parseSseFrame('retry: 1000')).toBeNull();
  });
});

describe('qaLogic', () => {
  it('splits ref citations into safe segments without dropping text', () => {
    const segs = splitRefSegments('按 [ref:file_version:12] 执行，另见 [ref:task:9]，<b onclick="x()">不解析HTML</b>');
    expect(segs.map((s) => s.type)).toEqual(['text', 'ref', 'text', 'ref', 'text']);
    expect(segs[1].ref).toBe('file_version:12');
    expect(segs[3].ref).toBe('task:9');
    expect(segs[4].text).toContain('<b onclick="x()">');
    expect(splitRefSegments('未闭合 [ref:abc')).toEqual([{ type: 'text', text: '未闭合 [ref:abc' }]);
    expect(splitRefSegments('')).toEqual([]);
  });

  it('parses version ids from file_version refs', () => {
    expect(parseVersionIdFromRef('file_version:42')).toBe(42);
    expect(parseVersionIdFromRef('task:42')).toBeNull();
    expect(isFileSource({ origin_kind: 'file', ref: 'x' })).toBe(true);
    expect(isFileSource({ origin_kind: 'task', ref: 'file_version:9' })).toBe(true);
    expect(isFileSource({ origin_kind: 'task', ref: 'task:1' })).toBe(false);
    expect(originKindLabel('risk')).toBe('风险');
  });

  it('maps conclusion labels to supported badge variants', () => {
    expect(conclusionBadge('可以').variant).toBe('ok');
    expect(conclusionBadge('不可以').variant).toBe('danger');
    expect(conclusionBadge('有条件可以').variant).toBe('warn');
    expect(conclusionBadge('情况说明').variant).toBe('neutral');
    expect(conclusionBadge('未找到明确依据').variant).toBe('warn');
  });

  it('finds current basis source and formats latency', () => {
    const item = { ref: 'file_version:3', version_label: 'V3' } as never;
    expect(findBasisSource([item], 'file_version:3')).toBe(item);
    expect(findBasisSource([item], 'file_version:99')).toBeUndefined();
    expect(formatLatency({ search_ms: 120, latency_ms: 2300 })).toBe('检索 120 ms · 生成 2.3 s');
    expect(formatLatency({ cache_hit: true })).toBe('已缓存结果');
  });

  it('checks Ollama qa_model readiness by exact or matching name and tag', () => {
    expect(isOllamaModelReady(['qwen3'], 'qwen3')).toBe(true);
    expect(isOllamaModelReady(['qwen3:latest'], 'qwen3')).toBe(true);
    expect(isOllamaModelReady(['qwen3:8b'], 'qwen3:8b')).toBe(true);
    expect(isOllamaModelReady(['qwen3:4b'], 'qwen3:8b')).toBe(false);
    expect(isOllamaModelReady(['qwen3:latest'], 'qwen2.5:7b-instruct-q4_k_m')).toBe(false);
    expect(isOllamaModelReady([], 'qwen3')).toBe(false);
    expect(isOllamaModelReady(['qwen3'], '')).toBe(false);
  });
});
