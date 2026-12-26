import { afterEach, describe, expect, it } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, nextTick, ref } from 'vue';
import { UiDialog, UiDrawer } from '../index';

const mounted: VueWrapper[] = [];

function track<T extends VueWrapper>(wrapper: T): T {
  mounted.push(wrapper);
  return wrapper;
}

afterEach(() => {
  while (mounted.length) mounted.pop()?.unmount();
  document.body.innerHTML = '';
  document.body.style.overflow = '';
});

function mountVetoed(comp: typeof UiDialog | typeof UiDrawer) {
  return track(mount(defineComponent({
    components: { Overlay: comp },
    setup() {
      const isOpen = ref(true);
      const counts = ref({ cancel: 0, update: 0, close: 0 });
      return { isOpen, counts };
    },
    template: `
      <Overlay
        :open="isOpen"
        title="受控浮层"
        :close-on-overlay="true"
        @cancel="counts.cancel += 1"
        @update:open="counts.update += 1"
        @close="counts.close += 1"
      >
        <input class="draft-input" value="未保存草稿" />
      </Overlay>
    `,
  }), { attachTo: document.body }));
}

describe('S-03 close contract (S-03a / S-03b / S-03c)', () => {
  it('S-03a UiDialog vetoed close emits cancel and update:open(false) but never close', async () => {
    const wrapper = mountVetoed(UiDialog);
    try {
      await flushPromises();
      const input = document.body.querySelector<HTMLInputElement>('.draft-input')!;
      input.value = '修改后的草稿';
      const closeBtn = document.body.querySelector<HTMLButtonElement>('.ui-dialog-panel .ui-close-btn')!;
      closeBtn.click();
      await flushPromises();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      const overlay = document.body.querySelector<HTMLElement>('.ui-overlay')!;
      overlay.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      await flushPromises();

      const state = wrapper.vm as unknown as { isOpen: boolean; counts: { cancel: number; update: number; close: number } };
      expect(state.isOpen).toBe(true);
      expect(state.counts.update).toBeGreaterThanOrEqual(4);
      expect(state.counts.cancel).toBe(state.counts.update);
      expect(state.counts.close).toBe(0);
      expect(document.body.querySelector('.ui-dialog-panel')).toBeTruthy();
      expect(input.value).toBe('修改后的草稿');
      expect(document.body.style.overflow).toBe('hidden');
    } finally {
      wrapper.unmount();
    }
  });

  it('S-03a UiDrawer vetoed close never emits close across close button, Escape and overlay', async () => {
    const wrapper = track(mount(UiDrawer, {
      props: { open: true, title: '抽屉', closeOnOverlay: true },
      slots: { default: '<input class="drawer-draft" value="草稿A" />' },
      attachTo: document.body,
    }));
    try {
      await flushPromises();
      document.body.querySelector<HTMLButtonElement>('.ui-drawer-close')!.click();
      document.body.querySelector<HTMLButtonElement>('.ui-drawer-close')!.click();
      await flushPromises();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      document.body.querySelector<HTMLElement>('.ui-drawer-root')!.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      await flushPromises();

      expect(wrapper.emitted('update:open')).toHaveLength(3);
      expect(wrapper.emitted('update:open')?.every((args) => args[0] === false)).toBe(true);
      expect(wrapper.emitted('cancel')).toHaveLength(3);
      expect(wrapper.emitted('close') ?? []).toHaveLength(0);
      expect(wrapper.props('open')).toBe(true);
      expect(document.querySelector<HTMLInputElement>('.drawer-draft')?.value).toBe('草稿A');
    } finally {
      wrapper.unmount();
    }
  });

  it('S-03b close fires exactly once after actual close with panel removed and locks released', async () => {
    for (const comp of [UiDialog, UiDrawer]) {
      const panelSelector = comp === UiDialog ? '.ui-dialog-panel' : '.ui-drawer-panel';
      const wrapper = track(mount(defineComponent({
        components: { Overlay: comp },
        setup() {
          const isOpen = ref(true);
          const events = ref<Array<Record<string, unknown>>>([]);
          const appRoot = document.getElementById('app');
          return {
            isOpen,
            events,
            onClose() {
              const panel = document.querySelector(panelSelector);
              events.value.push({
                open: isOpen.value,
                panelConnected: panel ? panel.isConnected : false,
                overflow: document.body.style.overflow,
                appInert: appRoot?.hasAttribute('inert') ?? false,
              });
            },
          };
        },
        template: `
          <Overlay :open="isOpen" title="测试" @update:open="(v) => { isOpen = v; }" @close="onClose">
            <button type="button">内部按钮</button>
          </Overlay>
        `,
      }), { attachTo: document.body }));
      try {
        await flushPromises();
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        await flushPromises();
        await nextTick();
        await flushPromises();

        const vm = wrapper.vm as unknown as { isOpen: boolean; events: Array<Record<string, unknown>> };
        expect(vm.isOpen).toBe(false);
        expect(vm.events).toHaveLength(1);
        expect(vm.events[0]).toEqual({ open: false, panelConnected: false, overflow: '', appInert: false });
        expect(document.querySelector(panelSelector)).toBeNull();
        expect(document.body.style.overflow).toBe('');
      } finally {
        wrapper.unmount();
      }
    }
  });

  it('S-03b external v-model close emits close once without cancel and repeats cleanly per cycle', async () => {
    const wrapper = track(mount(defineComponent({
      components: { UiDialog },
      setup() {
        const open = ref(true);
        return { open };
      },
      template: '<UiDialog v-model:open="open" title="外部控制"><p>内容</p></UiDialog>',
    }), { attachTo: document.body }));
    try {
      await flushPromises();
      const dialog = wrapper.findComponent(UiDialog);
      (wrapper.vm as unknown as { open: boolean }).open = false;
      await flushPromises();
      expect(dialog.emitted('close')).toHaveLength(1);
      expect(dialog.emitted('cancel') ?? []).toHaveLength(0);

      (wrapper.vm as unknown as { open: boolean }).open = true;
      await flushPromises();
      (wrapper.vm as unknown as { open: boolean }).open = false;
      await flushPromises();
      expect(dialog.emitted('close')).toHaveLength(2);
      expect(dialog.emitted('cancel') ?? []).toHaveLength(0);
      expect(document.body.style.overflow).toBe('');
    } finally {
      wrapper.unmount();
    }
  });

  it('S-03c dirty guard Alert over UiDrawer: Escape cancels Alert only, keeps drawer draft and restores focus', async () => {
    const wrapper = track(mount(defineComponent({
      components: { UiDrawer, UiDialog },
      setup() {
        const drawerOpen = ref(true);
        const alertOpen = ref(false);
        const draft = ref('初始内容');
        const drawerCloseCount = ref(0);
        function onDrawerUpdate(value: boolean) {
          if (value) drawerOpen.value = true;
          else if (draft.value !== '初始内容') alertOpen.value = true;
          else drawerOpen.value = false;
        }
        return { drawerOpen, alertOpen, draft, drawerCloseCount, onDrawerUpdate };
      },
      template: `
        <UiDrawer :open="drawerOpen" title="草稿抽屉" @update:open="onDrawerUpdate" @close="drawerCloseCount += 1">
          <input class="dirty-input" v-model="draft" />
          <button type="button" class="drawer-cancel-btn" @click="onDrawerUpdate(false)">取消</button>
        </UiDrawer>
        <UiDialog v-model:open="alertOpen" variant="alert" title="放弃未保存的修改？">
          <p>草稿未保存</p>
          <template #footer><button type="button" class="keep-btn" @click="alertOpen = false">继续编辑</button></template>
        </UiDialog>
      `,
    }), { attachTo: document.body }));
    try {
      await flushPromises();
      const input = document.querySelector<HTMLInputElement>('.dirty-input')!;
      input.value = '已编辑的草稿';
      await input.dispatchEvent(new Event('input'));

      document.querySelector<HTMLButtonElement>('.ui-drawer-close')!.click();
      await flushPromises();
      expect(document.querySelectorAll('[role="alertdialog"]')).toHaveLength(1);
      expect((wrapper.vm as unknown as { drawerOpen: boolean }).drawerOpen).toBe(true);
      expect(document.querySelector('.ui-drawer-panel')?.hasAttribute('inert')).toBe(true);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();

      const vm = wrapper.vm as unknown as { drawerOpen: boolean; alertOpen: boolean; draft: string; drawerCloseCount: number };
      expect(vm.alertOpen).toBe(false);
      expect(vm.drawerOpen).toBe(true);
      expect(vm.drawerCloseCount).toBe(0);
      expect(vm.draft).toBe('已编辑的草稿');
      expect(document.querySelector('.ui-drawer-panel')?.hasAttribute('inert')).toBe(false);
      expect(document.activeElement?.classList.contains('ui-drawer-close')).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });
});
