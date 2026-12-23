import { describe, expect, it } from 'vitest';
import {
  buildSchedulePayload,
  buildScopePayload,
  insertTokenAtCursor,
  normalizeCustomDays,
  parseAddressList,
} from '../reminderFormLogic';

describe('reminderFormLogic', () => {
  it('normalizes custom weekdays and builds schedule payload', () => {
    expect(normalizeCustomDays([5, 1, 5, 0, 9, 3])).toEqual([1, 3, 5]);
    expect(buildSchedulePayload({ kind: 'custom', time: '08:30', timezone: '', days: [3, 1] })).toEqual({
      kind: 'custom',
      time: '08:30',
      timezone: 'Asia/Shanghai',
      days: [1, 3],
    });
    expect(buildSchedulePayload({ kind: 'daily', time: '08:00', timezone: 'UTC', days: [1] })).toEqual({
      kind: 'daily',
      time: '08:00',
      timezone: 'UTC',
    });
  });

  it('builds explicit and stakeholder scope payloads', () => {
    expect(parseAddressList('a@x.com, b@x.com；a@x.com\nc@x.com')).toEqual(['a@x.com', 'b@x.com', 'c@x.com']);
    expect(buildScopePayload({ scopeMode: 'explicit', recipients: 'a@x.com, b@x.com', stakeholderIds: [] })).toEqual({
      mode: 'explicit',
      recipients: ['a@x.com', 'b@x.com'],
      emails: ['a@x.com', 'b@x.com'],
    });
    expect(buildScopePayload({ scopeMode: 'stakeholders', recipients: '', stakeholderIds: [4, 2, 4, -1] })).toEqual({
      mode: 'stakeholders',
      recipient_stakeholder_ids: [2, 4],
    });
  });

  it('inserts variables at selection and replaces selected text', () => {
    expect(insertTokenAtCursor('你好世界', '{{project}}', 2, 2)).toEqual({
      value: '你好{{project}}世界',
      caret: 2 + '{{project}}'.length,
    });
    expect(insertTokenAtCursor('abc', '{{items}}', 1, 2).value).toBe('a{{items}}c');
    expect(insertTokenAtCursor('abc', '{{date}}').value).toBe('abc{{date}}');
  });
});
