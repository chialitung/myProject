import { describe, expect, it } from 'vitest';
import { effectiveReporterId, filterStakeholders } from '../stakeholderLogic';

describe('stakeholderLogic', () => {
  const rows = [
    { id: 1, name: 'Alice', role: '客户', email: 'alice@x.com', note: '重点', enabled: false },
    { id: 2, name: 'Bob', role: ' sponsor ', email: 'b@x.com', note: '', enabled: true },
    { id: 3, name: '陈三', role: '研发', email: 'c@x.com', note: '接口人', enabled: true },
  ];

  it('filters by name, role, email and note case-insensitively without cloning', () => {
    expect(filterStakeholders(rows, 'ALICE')).toHaveLength(1);
    expect(filterStakeholders(rows, 'sponsor')).toHaveLength(1);
    expect(filterStakeholders(rows, 'B@X.COM')).toHaveLength(1);
    expect(filterStakeholders(rows, '接口人')).toHaveLength(1);
    const filtered = filterStakeholders(rows, 'bob');
    expect(filtered[0]).toBe(rows[1]);
  });

  it('computes effective reporter from enabled designated or first enabled row', () => {
    expect(effectiveReporterId(rows, null)).toBe(2);
    expect(effectiveReporterId(rows, 3)).toBe(3);
    expect(effectiveReporterId(rows, 1)).toBe(2);
    expect(effectiveReporterId(rows, 999)).toBe(2);
    expect(effectiveReporterId([], null)).toBeNull();
  });
});
