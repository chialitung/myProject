import { describe, expect, it } from 'vitest';
import {
  BOARD_PREF_STORAGE_KEY,
  normalizeBoardPrefs,
  parseStoredBoardPrefs,
  readStoredBoardPrefs,
  serializeStoredBoardPrefs,
} from '../boardPrefLogic';
import { effectiveReporterId, filterStakeholders } from '../stakeholderLogic';

describe('boardPrefLogic', () => {
  it('normalizes values with whitelist fallback to defaults', () => {
    expect(normalizeBoardPrefs({ workScope: 'week', agendaOrder: 'due' })).toEqual({
      workScope: 'week', agendaOrder: 'due',
    });
    expect(normalizeBoardPrefs({ workScope: 'bad', agendaOrder: 1 })).toEqual({
      workScope: 'all', agendaOrder: 'new',
    });
    expect(normalizeBoardPrefs(null)).toEqual({ workScope: 'all', agendaOrder: 'new' });
  });

  it('parses and serializes localStorage payloads safely', () => {
    expect(parseStoredBoardPrefs('not-json')).toBeNull();
    expect(parseStoredBoardPrefs('[1,2]')).toBeNull();
    const raw = serializeStoredBoardPrefs({ workScope: 'late', agendaOrder: 'due' }, '{"keep":"yes"}');
    expect(JSON.parse(raw)).toEqual({ keep: 'yes', workScope: 'late', agendaOrder: 'due' });
    const fakeStorage = {
      getItem: (key: string) => (key === BOARD_PREF_STORAGE_KEY ? raw : null),
    };
    expect(readStoredBoardPrefs(fakeStorage)).toEqual({ workScope: 'late', agendaOrder: 'due' });
    expect(readStoredBoardPrefs({ getItem: () => { throw new Error('denied'); } })).toBeNull();
  });
});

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
