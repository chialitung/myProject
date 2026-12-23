import { describe, expect, it } from 'vitest';
import {
  buildDrawerQuery,
  closeTopDrawerRef,
  parseDrawerRefs,
  parseEndpoint,
  pushDrawerRef,
} from '../drawerStackUtils';
import { moduleTotalCount, stageTotalCount } from '../sidebarUtils';
import type { ModuleNode } from '../../../api/types';

describe('drawerStackUtils', () => {
  it('解析逗号分隔抽屉引用并忽略非法项', () => {
    expect(parseDrawerRefs('task:1,risk:2')).toEqual(['task:1', 'risk:2']);
    expect(parseDrawerRefs(' task:1 , bad , task:abc , risk:2, :3, task:1:2 ')).toEqual(['task:1', 'risk:2']);
    expect(parseDrawerRefs('javascript:1, <script>:2, task:-3, risk:-1, 0:2')).toEqual([]);
    expect(parseDrawerRefs(undefined)).toEqual([]);
    expect(parseDrawerRefs(null)).toEqual([]);
    expect(parseDrawerRefs('')).toEqual([]);
    expect(parseDrawerRefs(['task:7,risk:8'])).toEqual(['task:7', 'risk:8']);
  });

  it('抽屉栈最多保留 3 层', () => {
    expect(parseDrawerRefs('task:1,risk:2,agenda:3,task:4')).toEqual(['task:1', 'risk:2', 'agenda:3']);
    expect(pushDrawerRef(['task:1'], 'risk:2')).toEqual(['task:1', 'risk:2']);
    expect(pushDrawerRef(['task:1', 'risk:2', 'agenda:3'], 'task:4')).toEqual(['task:1', 'risk:2', 'task:4']);
    expect(pushDrawerRef(['task:1', 'risk:2'], 'task:1')).toEqual(['risk:2', 'task:1']);
    expect(pushDrawerRef(['task:1'], 'invalid')).toEqual(['task:1']);
  });

  it('关闭顶层与 query 生成保留 view 等参数', () => {
    expect(closeTopDrawerRef(['task:1', 'risk:2'])).toEqual(['task:1']);
    expect(closeTopDrawerRef([])).toEqual([]);
    expect(buildDrawerQuery({ view: 'board', rec: 'task:1', status: 'doing' }, ['task:1', 'risk:2'])).toEqual({
      view: 'board',
      status: 'doing',
      rec: 'task:1,risk:2',
    });
    expect(buildDrawerQuery({ view: 'board', rec: 'task:1' }, [])).toEqual({ view: 'board' });
    expect(parseEndpoint('task:12')).toEqual({ kind: 'task', id: 12 });
    expect(parseEndpoint('bad')).toBeNull();
  });
});

describe('sidebarUtils 容错计数', () => {
  it('优先 total_count，其次 counts 或阶段求和', () => {
    const mod = {
      id: 1,
      name: '平台',
      order_no: 1,
      stages: [{ id: 11, counts: { doing: 2, done: 1 } }, { id: 12 }],
    } as unknown as ModuleNode;
    expect(moduleTotalCount(mod)).toBe(3);
    expect(moduleTotalCount({ ...mod, total_count: 9 } as ModuleNode)).toBe(9);
    expect(moduleTotalCount(null)).toBe(0);
    expect(moduleTotalCount({ id: 1, name: 'x' } as ModuleNode)).toBe(0);
    expect(stageTotalCount(null)).toBe(0);
    expect(stageTotalCount({ total_count: 4 } as never)).toBe(4);
  });
});
