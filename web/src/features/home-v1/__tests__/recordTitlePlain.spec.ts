import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import V1RecordListView from '../V1RecordListView.vue';
import { useHomeBoardStore } from '../../../stores/homeBoard';
import type { HomeBoardData } from '../../../models/home/types';

function boardWithMarkupTitles(): HomeBoardData {
  return {
    today: '2026-12-23',
    project: { id: 1, name: '测试项目' },
    modules: [{ id: 1, name: '模块一', orderNo: 1, archived: false }],
    stages: [{ id: 10, moduleId: 1, seq: 1, stageKey: 'dev', name: '开发', status: 'in_progress', planStart: '2026-12-01', planEnd: '2026-12-30' }],
    tasks: [
      { id: 1, moduleId: 1, stageId: 10, title: '**加粗标题** #重点', status: 'todo', detail: '详情' },
      { id: 2, moduleId: 1, stageId: 10, title: '普通任务', status: 'todo', detail: '详情' },
    ],
    risks: [
      { id: 1, moduleId: 1, title: '**风险标题** *星号*', desc: '正文', status: 'open' },
      { id: 2, moduleId: 1, title: '', desc: '**兜底首行**\n第二行', status: 'open' },
    ],
    agenda: [
      { id: 1, moduleId: 1, title: '`代码`与[链接](https://example.com)', status: 'open', type: 'report' },
    ],
    recordLinks: [],
  };
}

describe('record titles render as plain text', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const store = useHomeBoardStore();
    store.board = boardWithMarkupTitles();
  });

  it('renders task titles literally and keeps markdown symbols searchable', async () => {
    const wrapper = mount(V1RecordListView, { props: { kind: 'task', active: true } });
    const titles = wrapper.findAll('.record-title');
    expect(titles[0].text()).toBe('**加粗标题** #重点');
    expect(titles[0].find('strong').exists()).toBe(false);
    expect(titles.map((t) => t.text())).toContain('普通任务');

    await wrapper.get('[data-list-q]').setValue('#重点');
    expect(wrapper.findAll('.record-title')).toHaveLength(1);
    expect(wrapper.get('.record-title').text()).toBe('**加粗标题** #重点');
    wrapper.unmount();
  });

  it('renders risk and agenda titles without markdown html', async () => {
    const riskWrapper = mount(V1RecordListView, { props: { kind: 'risk', active: true } });
    expect(riskWrapper.findAll('.record-title').map((t) => t.text())).toEqual(['**风险标题** *星号*', '兜底首行']);
    expect(riskWrapper.find('.record-title strong').exists()).toBe(false);
    await riskWrapper.get('[data-list-q]').setValue('*星号*');
    expect(riskWrapper.findAll('.record-title')).toHaveLength(1);
    riskWrapper.unmount();

    const agendaWrapper = mount(V1RecordListView, { props: { kind: 'agenda', active: true } });
    expect(agendaWrapper.get('.record-title').text()).toBe('`代码`与[链接](https://example.com)');
    expect(agendaWrapper.find('.record-title a').exists()).toBe(false);
    agendaWrapper.unmount();
  });
});
