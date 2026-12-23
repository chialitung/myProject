import { describe, expect, it } from 'vitest';
import {
  buildMentionInsertText, extractMentionToken, filterMentionCandidates,
  findMentionSpans, mentionButtonInsertText, sortedMentionNames,
  type MentionPerson,
} from '../mentions';

describe('mentions', () => {
  const people: MentionPerson[] = [
    { id: 1, name: 'Alex Kim', role: '项目管理', enabled: 1, aliases: ['Alex'] },
    { id: 2, name: 'June Wu', role: '产品验收', enabled: 1, active: true },
    { id: 3, name: 'Old User', role: '停用', enabled: 0, active: false },
    { id: 4, name: '张三', role: '研发负责人', enabled: 1 },
  ];

  it('从光标前文本提取 @ / ＠ 触发词，排除邮箱和代码相邻字符', () => {
    expect(extractMentionToken('请@')).toEqual({ offset: 1, length: 1, query: '' });
    expect(extractMentionToken('请联系＠June W')).toEqual({ offset: 3, length: 7, query: 'june w' });
    expect(extractMentionToken('a@example.com')).toBeNull();
    expect(extractMentionToken('foo/@bar')).toBeNull();
    expect(extractMentionToken('@abc')).not.toBeNull();
    expect(extractMentionToken('@abc，')).toBeNull();
    expect(extractMentionToken('已@Alex Kim 后面空格')).not.toBeNull();
  });

  it('候选仅包含启用人员，按姓名、角色、别名不区分大小写子串匹配', () => {
    expect(filterMentionCandidates(people, '').map((p) => p.name)).toEqual(['Alex Kim', 'June Wu', '张三']);
    expect(filterMentionCandidates(people, 'WOOD')).toEqual([]);
    expect(filterMentionCandidates(people, '验收').map((p) => p.name)).toEqual(['June Wu']);
    expect(filterMentionCandidates(people, 'alex').map((p) => p.name)).toEqual(['Alex Kim']);
    expect(filterMentionCandidates(people, '研发').map((p) => p.name)).toEqual(['张三']);
    expect(filterMentionCandidates(null, '')).toEqual([]);
  });

  it('插入文本在需要时补空格，@ 按钮在邮箱/标识符后补前导空格', () => {
    expect(buildMentionInsertText('June Wu', '确认，明天反馈')).toBe('@June Wu ');
    expect(buildMentionInsertText('June Wu', '，明天')).toBe('@June Wu');
    expect(buildMentionInsertText('June Wu', '')).toBe('@June Wu ');
    expect(mentionButtonInsertText('')).toBe('@');
    expect(mentionButtonInsertText('（')).toBe('@');
    expect(mentionButtonInsertText('a')).toBe(' @');
    expect(mentionButtonInsertText('@')).toBe(' @');
  });

  it('高亮目录包含停用人员与别名并按长度降序，识别姓名边界且跳过邮箱', () => {
    const names = sortedMentionNames(people);
    expect(names[0].length).toBeGreaterThanOrEqual(names[names.length - 1].length);
    const sample = '@June Wu 和 @张三，以及 @Old User、@JuneWu 与 a@Alex.com';
    expect(findMentionSpans(sample, names).map((s) => sample.slice(s.start, s.end))).toEqual([
      '@June Wu', '@张三', '@Old User',
    ]);
  });
});
