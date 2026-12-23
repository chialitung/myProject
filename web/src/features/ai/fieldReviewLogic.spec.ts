import { describe, expect, it } from 'vitest';
import {
  buildAfterSegments,
  buildReviewCandidate,
  isReviewCandidateValid,
  prepareReviewItems,
  reviewSummaryText,
  type FieldReviewItem,
} from './fieldReviewLogic';

function item(partial: Partial<FieldReviewItem>): FieldReviewItem {
  return { issue: '措辞', quote: '', replacement: '', reason: '更通顺', ...partial };
}

describe('fieldReviewLogic', () => {
  it('收录唯一出现的措辞改写并默认选中', () => {
    const { changes, notes } = prepareReviewItems('今天完成联调。', [
      item({ quote: '完成联调', replacement: '完成接口联调', effect: '更明确' }),
    ]);
    expect(changes).toHaveLength(1);
    expect(notes).toHaveLength(0);
    expect(changes[0]).toMatchObject({ index: 0, start: 2, end: 6, replacement: '完成接口联调', effect: '更明确' });
    expect(reviewSummaryText('今天完成联调。', changes, notes)).toBe('');
  });

  it('逻辑、歧义、缺失及措辞标签不准确的项进入 notes', () => {
    const { changes, notes } = prepareReviewItems('用户登录系统', [
      item({ issue: '逻辑', quote: '登录', replacement: '认证' }),
      item({ issue: '歧义', quote: '用户', replacement: '访客' }),
      item({ issue: '缺失', quote: '系统', replacement: '后台系统' }),
      item({ issue: '逻辑', quote: '系统', replacement: '平台', reason: '非措辞' }),
    ]);
    expect(changes).toHaveLength(0);
    expect(notes).toHaveLength(4);
    expect(reviewSummaryText('用户登录系统', changes, notes)).toBe('本次仅有审查意见，没有可直接采纳的改写。');
  });

  it('quote 重复出现、未出现或为空时进入 notes', () => {
    const { changes, notes } = prepareReviewItems('重复 重复', [
      item({ quote: '重复', replacement: '复现' }),
      item({ quote: '不存在', replacement: '新词' }),
      item({ quote: '', replacement: '补充标题' }),
    ]);
    expect(changes).toHaveLength(0);
    expect(notes).toHaveLength(3);
  });

  it('区间重叠的后项进入 notes，且结果按 start 排序', () => {
    const { changes, notes } = prepareReviewItems('abcdef', [
      item({ quote: 'def', replacement: 'XYZ' }),
      item({ quote: 'bcd', replacement: 'BCD' }),
      item({ quote: 'abc', replacement: 'ABC' }),
    ]);
    expect(changes.map((c) => c.quote)).toEqual(['abc', 'def']);
    expect(changes.map((c) => c.index)).toEqual([0, 1]);
    expect(notes).toHaveLength(1);
    expect(notes[0].quote).toBe('bcd');
  });

  it('replacement 为空、纯空白或与 quote 相同的项进入 notes', () => {
    const { changes, notes } = prepareReviewItems('原文内容', [
      item({ quote: '原文', replacement: '' }),
      item({ quote: '原文', replacement: '   ' }),
      item({ quote: '原文', replacement: '原文' }),
    ]);
    expect(changes).toHaveLength(0);
    expect(notes).toHaveLength(3);
  });

  it('空标题生成只取第一条合法单行 40 字内的建议，其余进 notes', () => {
    const longText = '长'.repeat(41);
    const { changes, notes } = prepareReviewItems('', [
      item({ quote: '', replacement: longText }),
      item({ quote: '', replacement: '含\n换行标题' }),
      item({ quote: '非空引文', replacement: '合法标题' }),
      item({ quote: '', replacement: '第一个合法标题' }),
      item({ quote: '', replacement: '第二个合法标题' }),
    ]);
    expect(changes).toHaveLength(1);
    expect(changes[0].replacement).toBe('第一个合法标题');
    expect(notes).toHaveLength(4);
    expect(reviewSummaryText('', [], [])).toBe('本次未生成标题。');
    expect(reviewSummaryText('', changes, notes)).toBe('');
  });

  it('边界处与已收录改写不重叠的相邻项可以同时收录', () => {
    const { changes } = prepareReviewItems('abcd', [
      item({ quote: 'ab', replacement: 'AB' }),
      item({ quote: 'cd', replacement: 'CD' }),
    ]);
    expect(changes).toHaveLength(2);
  });

  it('部分勾选与全选、取消全选拼接正确', () => {
    const source = '第一处，第二处，第三处。';
    const { changes } = prepareReviewItems(source, [
      item({ quote: '第一处', replacement: '首处' }),
      item({ quote: '第二处', replacement: '次处' }),
      item({ quote: '第三处', replacement: '末处' }),
    ]);
    expect(buildReviewCandidate(source, changes, [true, true, true])).toBe('首处，次处，末处。');
    expect(buildReviewCandidate(source, changes, [true, false, true])).toBe('首处，第二处，末处。');
    expect(buildReviewCandidate(source, changes, [false, false, false])).toBe(source);
    const segs = buildAfterSegments(source, changes, [true, false, false]);
    expect(segs).toEqual([
      { type: 'ins', text: '首处' },
      { type: 'text', text: '，' },
      { type: 'del', text: '第二处' },
      { type: 'text', text: '，' },
      { type: 'del', text: '第三处' },
      { type: 'text', text: '。' },
    ]);
  });

  it('空标题按勾选状态生成或保留空文本', () => {
    const { changes } = prepareReviewItems('', [item({ quote: '', replacement: '新标题' })]);
    expect(buildReviewCandidate('', changes, [true])).toBe('新标题');
    expect(buildReviewCandidate('', changes, [false])).toBe('');
    expect(buildAfterSegments('', changes, [true])).toEqual([{ type: 'ins', text: '新标题' }]);
  });

  it('candidate 与原文相同或无勾选项时由外部禁用条件识别，长度与换行校验正确', () => {
    const { changes } = prepareReviewItems('原文不变', [item({ quote: '原文不变', replacement: '原文不变哦' })]);
    const candidate = buildReviewCandidate('原文不变', changes, [true]);
    expect(candidate).toBe('原文不变哦');
    const unchanged = buildReviewCandidate('原文不变', changes, [false]);
    expect(unchanged === '原文不变').toBe(true);
    expect(isReviewCandidateValid('短标题', true)).toBe(true);
    expect(isReviewCandidateValid('   ', true)).toBe(false);
    expect(isReviewCandidateValid('字'.repeat(40), true)).toBe(true);
    expect(isReviewCandidateValid('字'.repeat(41), true)).toBe(false);
    expect(isReviewCandidateValid('第一行\n第二行', true)).toBe(false);
    expect(isReviewCandidateValid('第一行\r第二行', true)).toBe(false);
    expect(isReviewCandidateValid('字'.repeat(4000), false)).toBe(true);
    expect(isReviewCandidateValid('字'.repeat(4001), false)).toBe(false);
    expect(isReviewCandidateValid('', false)).toBe(false);
  });

  it('XSS 字符串原样保留在 candidate 与 segments 纯文本中', () => {
    const payload = '<img src=x onerror=alert(1)><script>alert(2)</script>';
    const source = `前缀 ${payload} 后缀`;
    const { changes } = prepareReviewItems(source, [
      item({ quote: payload, replacement: payload }),
      item({ quote: '前缀', replacement: '<b onclick="x()">粗</b>' }),
    ]);
    expect(changes).toHaveLength(1);
    expect(changes[0].replacement).toBe('<b onclick="x()">粗</b>');
    const candidate = buildReviewCandidate(source, changes, [true]);
    expect(candidate).toContain('<b onclick="x()">粗</b>');
    expect(candidate).toContain('<img src=x onerror=alert(1)>');
    const segs = buildAfterSegments(source, changes, [true]);
    expect(segs.some((s) => s.type === 'ins' && s.text === '<b onclick="x()">粗</b>')).toBe(true);
  });
});
