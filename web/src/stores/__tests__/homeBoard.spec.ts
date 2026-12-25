import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import { apiClient } from '../../api/client';
import { useHomeBoardStore } from '../homeBoard';
import { mdBlock, mdInline, mdText, riskTitle } from '../../features/home-v1/v1Utils';
import type { HomeBoardData } from '../../features/home-v1/types';

function sampleBoard(revTitle = '甲'): HomeBoardData {
  return {
    today: '2026-12-22',
    project: { id: 1, name: '测试项目' },
    modules: [
      { id: 1, name: '模块一', orderNo: 1, archived: false },
      { id: 2, name: '模块二', orderNo: 2, archived: false },
      { id: 3, name: '归档模块', orderNo: 3, archived: true },
    ],
    stages: [
      { id: 10, moduleId: 1, seq: 1, stageKey: 'product', name: '产品设计', status: 'done', planStart: '2026-12-01', planEnd: '2026-12-10' },
      { id: 11, moduleId: 1, seq: 2, stageKey: 'dev', name: '开发实施', status: 'in_progress', planStart: '2026-12-11', planEnd: '2026-12-25' },
      { id: 12, moduleId: 1, seq: 3, stageKey: 'st', name: '系统测试', status: 'not_started', planStart: '2026-12-05', planEnd: '2026-12-18', isEstimated: 1 },
      { id: 13, moduleId: 2, seq: 1, stageKey: 'ui', name: 'UI设计', status: 'not_started', planStart: '2026-12-20', planEnd: '2026-12-28' },
      { id: 14, moduleId: 3, seq: 1, stageKey: 'dev', name: '归档阶段', status: 'not_started', planStart: '2026-12-20', planEnd: '2026-12-28' },
    ],
    tasks: [
      { id: 1, moduleId: 1, stageId: 11, title: `任务${revTitle}`, status: 'todo', owner: '张三', planStart: '2026-12-20', dueDate: '2026-12-19', detail: '详情', progress: [{ id: 1, date: '2026-12-21', body: '已有进展' }] },
      { id: 5, moduleId: 1, stageId: 11, title: '同日先序任务', status: 'todo', owner: '赵六', planStart: '2027-01-05', dueDate: '2026-12-25', detail: '详情' },
      { id: 2, moduleId: 1, stageId: 11, title: '本周任务', status: 'doing', owner: '李四', dueDate: '2026-12-25', detail: '详情' },
      { id: 3, moduleId: 2, stageId: 13, title: '远期任务', status: 'todo', owner: '王五', planStart: '2027-01-10', dueDate: '2027-01-15', detail: '详情' },
      { id: 4, moduleId: 1, stageId: 11, title: '无日期任务', status: 'doing', owner: '王五', detail: '详情' },
      { id: 6, moduleId: 1, stageId: 11, title: '已完成任务', status: 'done', owner: '李四', dueDate: '2026-12-20', detail: '详情' },
      { id: 7, moduleId: 3, stageId: 14, title: '归档模块任务', status: 'todo', owner: '李四', planStart: '2026-12-10', dueDate: '2026-12-20', detail: '详情' },
    ],
    risks: [
      { id: 1, moduleId: 1, stageId: 11, title: '延期风险', desc: '长'.repeat(60), status: 'open', due: '2026-12-24' },
      { id: 2, moduleId: 1, stageId: 11, title: '跟进中风险A', desc: '跟进', status: 'doing', due: '2026-12-20' },
      { id: 3, moduleId: 1, stageId: 11, title: '跟进中风险B', desc: '跟进', status: 'doing', due: '2026-12-20' },
      { id: 4, moduleId: 1, stageId: 11, title: '无日期风险', desc: '跟进', status: 'doing' },
      { id: 5, moduleId: 1, stageId: 11, title: '已解决风险', desc: '', status: 'resolved', due: '2026-12-19' },
      { id: 6, moduleId: 1, stageId: 11, title: '已忽略风险', desc: '', status: 'ignored', due: '2026-12-19' },
    ],
    agenda: [
      { id: 1, moduleId: 1, type: 'report', title: '汇报事项', status: 'open', dueDate: '2026-12-23', taskIds: [1], riskIds: [] },
      { id: 2, moduleId: 1, type: 'communicate', title: '沟通事项', status: 'doing', dueDate: '2026-12-20' },
      { id: 3, moduleId: 1, type: 'decide', title: '无日期决策', status: 'open' },
      { id: 4, moduleId: 1, type: 'report', title: '已完成事项', status: 'done', dueDate: '2026-12-19' },
    ],
    recordLinks: [{ from: 'task:1', to: 'risk:1', type: 'related' }],
    stakeholders: [{ name: 'Charlie Dong', active: true }],
  };
}

describe('homeBoard store', () => {
  beforeEach(() => {
    localStorage.clear();
    setActivePinia(createPinia());
  });

  it('derives 1.0 metrics, unified queues and O(1) relation edges', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data: sampleBoard(), revision: 5, etag: '"rev-5"', meta: { etag: '"rev-5"', revision: 5, headers: new Headers() } });
    const store = useHomeBoardStore();
    await store.load();

    expect(store.revision).toBe(5);
    expect(store.indexes.modulesWithStages).toHaveLength(3);
    expect(store.indexes.activeModules).toHaveLength(2);
    expect(store.indexes.metricsBundle.percent).toBe(25);
    const labels = store.indexes.metricsBundle.metrics.map((m) => m.label);
    expect(labels).toEqual(['整体进度', '已完成阶段', '逾期阶段', '7 天内到期', '待解决风险']);
    expect(store.indexes.metricsBundle.metrics[1].rows.map((r) => r.id)).toEqual([10]);
    expect(store.indexes.metricsBundle.metrics[2].rows.map((r) => r.id)).toEqual([12]);
    expect(store.indexes.workTasks.map((t) => t.id)).toEqual([1, 5, 2, 3, 4]);
    expect(store.indexes.openRisks.map((r) => r.id)).toEqual([2, 3, 1, 4]);
    expect(store.indexes.pendingAgendas.map((x) => x.id)).toEqual([2, 1, 3]);
    expect(store.relatedCount('agenda:1')).toBe(1);
    expect(store.indexes.alertItems.length).toBe(1);

    store.toggleExpanded(1);
    await store.load();
    expect(store.expanded.has(1)).toBe(true);
  });

  it('ignores legacy workScope and agendaOrder stored preferences', async () => {
    localStorage.setItem('tm-board-preferences', JSON.stringify({ workScope: 'late', agendaOrder: 'due' }));
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data: sampleBoard(), revision: 5, etag: '"rev-5"', meta: { etag: '"rev-5"', revision: 5, headers: new Headers() } });
    const store = useHomeBoardStore();
    await store.load();

    expect('agendaByDue' in store).toBe(false);
    expect('keyPeriod' in store).toBe(false);
    expect(store.indexes.workTasks.map((t) => t.id)).toEqual([1, 5, 2, 3, 4]);
    expect(store.indexes.openRisks.map((r) => r.id)).toEqual([2, 3, 1, 4]);
    expect(store.indexes.pendingAgendas.map((x) => x.id)).toEqual([2, 1, 3]);
  });
});

describe('v1 markdown helpers', () => {
  it('renders inline/block markdown safely and extracts plain text', () => {
    expect(mdInline('**可能影响：**延期')).toContain('<strong>可能影响：</strong>');
    expect(mdText('**加粗标题**')).toBe('加粗标题');
    const html = mdBlock('第一行\n<script>alert(1)</script>\n\n- a\n- b');
    expect(html).not.toContain('<script>');
    expect(html).toContain('<li>a</li>');
    const link = mdBlock('[点我](javascript:alert(1))');
    expect(link).not.toContain('javascript:');
  });

  it('keeps explicit risk titles plain and strips markdown only in desc fallback', () => {
    expect(riskTitle({ id: 1, title: '  **加粗标题** #重点  ', desc: '正文', status: 'open' })).toBe('**加粗标题** #重点');
    expect(riskTitle({ id: 2, title: '', desc: '**首行**加粗\n第二行', status: 'open' })).toBe('首行加粗');
  });
});
