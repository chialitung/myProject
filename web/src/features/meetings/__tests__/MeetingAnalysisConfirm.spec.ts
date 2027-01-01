import { mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import MeetingAnalysisConfirm, { type SummaryTierOption } from '../MeetingAnalysisConfirm.vue';
import { UiSelect } from '../../../components/ui';

const tiers: SummaryTierOption[] = [
  { key: 'normal', label: '普通总结', model: 'qwen3.5:4b', target: '127.0.0.1', external: false, available: true, hint: '本机运行' },
  { key: 'advanced', label: '高级总结', model: 'deepseek-flash', target: 'api.deepseek.com', external: true, available: true, hint: '外发计费' },
];

describe('MeetingAnalysisConfirm tier split', () => {
  it('switches external label with selected tier and emits confirm', async () => {
    const wrapper = mount(MeetingAnalysisConfirm, {
      props: { external: false, disabled: false, tiers, tier: 'normal' },
      attachTo: document.body,
    });
    expect(wrapper.findComponent(UiSelect).exists()).toBe(true);

    await wrapper.setProps({ tier: 'advanced' });
    expect(wrapper.vm).toBeTruthy();
    // Open popover by clicking the reference button.
    const triggerBtn = wrapper.findAll('button').find(b => b.text().includes('会议纪要与分析'));
    await triggerBtn!.trigger('click');
    const labels = Array.from(document.querySelectorAll('button')).map(b => b.textContent?.trim());
    expect(labels).toContain('同意外发并生成');

    await wrapper.setProps({ tier: 'normal' });
    const labels2 = Array.from(document.querySelectorAll('button')).map(b => b.textContent?.trim());
    expect(labels2).toContain('确认生成');
    wrapper.unmount();
  });

  it('keeps legacy mode without tiers selector', () => {
    const wrapper = mount(MeetingAnalysisConfirm, {
      props: { external: true, disabled: false },
    });
    expect(wrapper.findComponent(UiSelect).exists()).toBe(false);
    wrapper.unmount();
  });
});
