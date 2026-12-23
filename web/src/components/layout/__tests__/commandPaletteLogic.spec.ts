import { describe, expect, it } from 'vitest';
import { buildPaletteItems, buildResultItems, filterQuickActions, moveSelection } from '../commandPaletteLogic';

describe('commandPaletteLogic', () => {
  it('上下选择支持 wrap 与空列表', () => {
    expect(moveSelection(0, 1, 3)).toBe(1);
    expect(moveSelection(2, 1, 3)).toBe(0);
    expect(moveSelection(0, -1, 3)).toBe(2);
    expect(moveSelection(1, -1, 3)).toBe(0);
    expect(moveSelection(0, 1, 1)).toBe(0);
    expect(moveSelection(0, 1, 0)).toBe(-1);
    expect(moveSelection(-1, 1, 3)).toBe(0);
  });

  it('检索词过滤固定动作避免遮挡检索结果，空检索词展示快速动作', () => {
    expect(filterQuickActions('')).toHaveLength(9);
    expect(filterQuickActions('开发')).toHaveLength(0);
    const items = buildPaletteItems('开发', {
      records: [{ id: 1, kind: 'task', title: '开发任务' }],
      modules: null,
      stages: undefined,
    });
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ kind: 'record', ref: 'task:1', label: '开发任务' });
  });

  it('容错分组空值并映射模块/阶段/需求跳转路径', () => {
    expect(buildResultItems(null)).toEqual([]);
    expect(buildResultItems({ records: null, modules: undefined })).toEqual([]);
    const items = buildResultItems({
      records: [{ id: 5, kind: 'risk', title: '延期风险' }, { id: null, kind: 'task' }],
      modules: [{ id: 3, name: '平台组' }],
      stages: [{ id: 8, name: '开发阶段' }],
      requirements: [{ id: 2, title: '导入需求' }],
    });
    expect(items.map((i) => i.ref ?? i.path)).toEqual([
      'risk:5',
      '/table?module_id=3',
      '/table?stage_id=8',
      '/requirements?req_id=2',
    ]);
  });
});
