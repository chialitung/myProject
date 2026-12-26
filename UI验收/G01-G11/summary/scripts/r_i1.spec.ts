import { mount } from '@vue/test-utils';
import { describe, expect, it } from 'vitest';
import UiInput from '../../web/src/components/ui/UiInput.vue';
import UiTextarea from '../../web/src/components/ui/UiTextarea.vue';
import UiSelect from '../../web/src/components/ui/UiSelect.vue';

describe('R-I1 三共享控件错误关联与清除', () => {
  const cases = [
    { name: 'UiInput', comp: UiInput, control: 'input', extra: {} },
    { name: 'UiTextarea', comp: UiTextarea, control: 'textarea', extra: {} },
    { name: 'UiSelect', comp: UiSelect, control: 'button', extra: { options: [{ value: 'a', label: '选项甲' }] } },
  ];

  for (const c of cases) {
    it(`${c.name} label for/id + aria-invalid + aria-describedby 与清除`, () => {
      const w = mount(c.comp, { props: { modelValue: '', label: '负责人', error: '请填写负责人', ...c.extra }, attachTo: document.body });
      const label = w.find('label');
      const ctrl = w.find(c.control);
      expect(label.exists()).toBe(true);
      expect(ctrl.exists()).toBe(true);
      const id = ctrl.attributes('id');
      expect(id).toBeTruthy();
      expect(label.attributes('for')).toBe(id);
      expect(ctrl.attributes('aria-invalid')).toBe('true');
      const desc = ctrl.attributes('aria-describedby');
      expect(desc).toBeTruthy();
      const errEl = document.getElementById(desc!.split(/\s+/)[0]);
      expect(errEl).not.toBeNull();
      expect(errEl!.textContent).toContain('请填写负责人');
      w.setProps({ error: '' });
      return w.vm.$nextTick().then(() => {
        const ctrl2 = w.find(c.control);
        expect(ctrl2.attributes('aria-invalid') ?? '').not.toBe('true');
        expect(ctrl2.attributes('aria-describedby') ?? '').toBe('');
        w.unmount();
      });
    });
  }
});
