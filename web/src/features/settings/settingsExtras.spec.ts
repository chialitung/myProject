import { describe, expect, it } from 'vitest';
import {
  diffActionLabel,
  diffActionVariant,
  entityTypeLabel,
  formatCostYuan,
  formatDiffValue,
} from './settingsExtras';

describe('settingsExtras formatters', () => {
  it('formats yuan cost with four decimals and zero fallback', () => {
    expect(formatCostYuan(0)).toBe('0.0000');
    expect(formatCostYuan(undefined)).toBe('0.0000');
    expect(formatCostYuan(0.123456)).toBe('0.1235');
    expect(formatCostYuan(1.5)).toBe('1.5000');
  });

  it('formats empty diff values as dash and non-empty verbatim', () => {
    expect(formatDiffValue('')).toBe('—');
    expect(formatDiffValue(null)).toBe('—');
    expect(formatDiffValue(undefined)).toBe('—');
    expect(formatDiffValue(0)).toBe('0');
    expect(formatDiffValue('完成')).toBe('完成');
  });

  it('maps diff action and entity labels and badge variants', () => {
    expect(diffActionLabel('create')).toBe('新增');
    expect(diffActionLabel('update')).toBe('更新');
    expect(diffActionLabel('delete')).toBe('删除');
    expect(diffActionLabel('conflict')).toBe('冲突');
    expect(entityTypeLabel('requirement')).toBe('需求');
    expect(entityTypeLabel('module')).toBe('模块');
    expect(diffActionVariant('create')).toBe('ok');
    expect(diffActionVariant('delete')).toBe('danger');
    expect(diffActionVariant('conflict')).toBe('warn');
  });
});
