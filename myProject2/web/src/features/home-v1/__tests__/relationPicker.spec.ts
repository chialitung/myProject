import { describe, expect, it } from 'vitest';
import { groupFilteredPickerCandidates, type PickerCandidate } from '../relationPicker';

const c = (key: string, title: string, moduleId: number | null, stageId: number | null): PickerCandidate => ({
  key, title, meta: '', moduleId, stageId,
});

describe('groupFilteredPickerCandidates', () => {
  const source = {
    task: [c('task:1', '本模块任务甲', 10, 101), c('task:2', '本模块任务乙', 10, 102), c('task:3', '他模块任务', 20, 201)],
    risk: [c('risk:1', '本模块风险', 10, 101), c('risk:2', '他模块风险', 20, 202)],
    agenda: [c('agenda:1', '本模块事项', 10, null), c('agenda:2', '无模块事项', null, null)],
  };

  it('默认按指定模块过滤并按工作项、风险项、事项分组排序', () => {
    const groups = groupFilteredPickerCandidates(source, { moduleId: '10', stageId: '', query: '', excludedKeys: new Set(['task:9']) });
    expect(groups.map((g) => g.label)).toEqual(['工作项', '风险项', '事项']);
    expect(groups.map((g) => g.items.map((i) => i.key))).toEqual([
      ['task:1', 'task:2'], ['risk:1'], ['agenda:1'],
    ]);
  });

  it('切换阶段缩小范围，切换全部模块扩大范围，排除自身与已关联键', () => {
    const narrowed = groupFilteredPickerCandidates(source, { moduleId: '10', stageId: '101', query: '', excludedKeys: new Set(['task:1', 'agenda:1']) });
    expect(narrowed.map((g) => [g.kind, g.items.length])).toEqual([['risk', 1]]);

    const allModules = groupFilteredPickerCandidates(source, { moduleId: '', stageId: '', query: '', excludedKeys: new Set(['task:9']) });
    expect(allModules.reduce((n, g) => n + g.items.length, 0)).toBe(7);
  });

  it('支持标题子串搜索（忽略大小写）并省略无结果分组', () => {
    const groups = groupFilteredPickerCandidates(source, { moduleId: '', stageId: '', query: 'RISK', excludedKeys: new Set() });
    expect(groups).toHaveLength(0);
    const groups2 = groupFilteredPickerCandidates(source, { moduleId: '', stageId: '', query: '风险', excludedKeys: new Set() });
    expect(groups2.map((g) => g.kind)).toEqual(['risk']);
    expect(groupFilteredPickerCandidates(source, { moduleId: '', stageId: '', query: '', excludedKeys: new Set(['task:1', 'task:2', 'task:3', 'risk:1', 'risk:2', 'agenda:1', 'agenda:2']) })).toEqual([]);
  });
});
