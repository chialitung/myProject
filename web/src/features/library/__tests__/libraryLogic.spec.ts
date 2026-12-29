import { describe, expect, it } from 'vitest';
import {
  extractHighlightTerms,
  formatBytes,
  linkTargetKindLabel,
  materialKindLabel,
  parseTagsInput,
  sortVersionsAsc,
  splitFuzzyHighlight,
  versionIndexBadge,
  versionModeLabel,
} from '../libraryLogic';

describe('libraryLogic', () => {
  it('maps material kinds and link labels', () => {
    expect(materialKindLabel('prototype')).toBe('原型');
    expect(materialKindLabel('deliverable')).toBe('签发交付物');
    expect(materialKindLabel('screenshot')).toBe('截图');
    expect(materialKindLabel('rule')).toBe('规则');
    expect(materialKindLabel('other')).toBe('其他');
    expect(linkTargetKindLabel('module')).toBe('模块');
    expect(linkTargetKindLabel('task')).toBe('工作项');
    expect(versionModeLabel('final')).toBe('最终版');
  });

  it('parses comma separated tags and dedupes', () => {
    expect(parseTagsInput('确认, 规范，确认, ,草稿')).toEqual(['确认', '规范', '草稿']);
    expect(parseTagsInput('  ')).toEqual([]);
  });

  it('formats file sizes', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2.0 KB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatBytes(null)).toBe('—');
  });

  it('summarizes version index status by priority', () => {
    expect(versionIndexBadge({ chunk_count: 10, index_status: 'indexed', index_error: null }).variant).toBe('ok');
    expect(versionIndexBadge({ chunk_count: 0, index_status: 'scanned', index_error: null }).label).toBe('扫描件未向量化');
    expect(versionIndexBadge({ chunk_count: 3, index_status: 'error', index_error: '解析失败' })).toMatchObject({ label: '索引失败', variant: 'danger' });
    expect(versionIndexBadge({ chunk_count: 0, index_status: null, index_error: null }).label).toBe('未索引');
  });

  it('sorts versions ascending without mutating input', () => {
    const input = [
      { id: 2, version_seq: 3 },
      { id: 1, version_seq: 1 },
      { id: 3, version_seq: 2 },
    ];
    expect(sortVersionsAsc(input).map((v) => v.id)).toEqual([1, 3, 2]);
    expect(input[0].id).toBe(2);
  });

  it('extracts multi-character terms and filters single characters and punctuation', () => {
    expect(extractHighlightTerms('确认单, A 1 PDF2.0 资料库')).toEqual(['pdf2.0', '确认单', '资料库']);
  });

  it('splits highlight segments without treating markup as HTML', () => {
    const snippet = '<img src=x onerror=1><script>alert(1)</script>确认单规范';
    const parts = splitFuzzyHighlight(snippet, '确认单 <img>');
    expect(parts.map((p) => p.text).join('')).toBe(snippet);
    expect(parts.some((p) => p.hit && p.text === '确认单')).toBe(true);
    expect(splitFuzzyHighlight('abc', ' ')).toEqual([{ text: 'abc', hit: false }]);
  });
});
