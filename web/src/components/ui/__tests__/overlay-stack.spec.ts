import { afterEach, describe, expect, it } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { defineComponent, nextTick, ref } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { createPinia, setActivePinia } from 'pinia';
import CommandPalette from '../../layout/CommandPalette.vue';
import { UiDialog, UiDrawer } from '../index';
import { managedModalCount } from '../shared';

const mounted: VueWrapper[] = [];

function track<T extends VueWrapper>(wrapper: T): T {
  mounted.push(wrapper);
  return wrapper;
}

function activeModalCount(): number {
  return Array.from(document.querySelectorAll<HTMLElement>('[aria-modal="true"], dialog[open]'))
    .filter((el) => !el.hasAttribute('inert') && !el.closest('[inert]'))
    .filter((el) => getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden')
    .length;
}

afterEach(() => {
  while (mounted.length) mounted.pop()?.unmount();
  document.body.innerHTML = '';
  document.body.style.overflow = '';
});

async function mountWithApp(comp: unknown, template: string, setup: () => Record<string, unknown>) {
  setActivePinia(createPinia());
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  });
  await router.push('/');
  await router.isReady();
  return track(mount(defineComponent({
    components: { CommandPalette, UiDialog, UiDrawer, ...(comp as Record<string, unknown> ?? {}) },
    setup,
    template,
  }), {
    attachTo: document.body,
    global: { plugins: [createPinia(), router] },
  }));
}

describe('S-11 modal whitelist and command palette mutex', () => {
  it('S-11a rejects non-whitelisted second UiDialog or UiDrawer over an open normal UiDialog', async () => {
    const wrapper = await mountWithApp({}, `
      <UiDialog v-model:open="firstOpen" title="第一个普通弹窗"><button type="button">内容</button></UiDialog>
      <UiDialog v-model:open="secondDialog" title="第二个普通弹窗" />
      <UiDrawer v-model:open="secondDrawer" title="第二个抽屉" />
    `, () => {
      const firstOpen = ref(true);
      const secondDialog = ref(false);
      const secondDrawer = ref(false);
      return { firstOpen, secondDialog, secondDrawer };
    });
    try {
      await flushPromises();
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
      expect(activeModalCount()).toBe(1);

      (wrapper.vm as unknown as { secondDialog: boolean }).secondDialog = true;
      await flushPromises();
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
      expect(activeModalCount()).toBe(1);
      expect((wrapper.vm as unknown as { firstOpen: boolean }).firstOpen).toBe(true);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      expect((wrapper.vm as unknown as { secondDialog: boolean }).secondDialog).toBe(false);
      expect((wrapper.vm as unknown as { firstOpen: boolean }).firstOpen).toBe(true);
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);

      (wrapper.vm as unknown as { secondDrawer: boolean }).secondDrawer = true;
      await flushPromises();
      expect(document.querySelectorAll('.ui-drawer-panel')).toHaveLength(0);
      expect(activeModalCount()).toBe(1);
      expect((wrapper.vm as unknown as { firstOpen: boolean }).firstOpen).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it('S-11b whitelisted drawer + Alert pair stacks 2 layers, traps keyboard in Alert and closes top only', async () => {
    const wrapper = await mountWithApp({}, `
      <UiDrawer v-model:open="drawerOpen" title="底层抽屉">
        <button type="button" class="drawer-trigger">抽屉按钮</button>
      </UiDrawer>
      <UiDialog v-model:open="alertOpen" variant="alert" title="未保存确认">
        <button type="button">保留</button>
        <template #footer><button type="button">确认</button></template>
      </UiDialog>
      <UiDialog v-model:open="thirdOpen" title="第三层普通弹窗" />
    `, () => {
      const drawerOpen = ref(true);
      const alertOpen = ref(false);
      const thirdOpen = ref(false);
      return { drawerOpen, alertOpen, thirdOpen };
    });
    try {
      await flushPromises();
      const trigger = document.querySelector<HTMLButtonElement>('.drawer-trigger')!;
      trigger.focus();
      (wrapper.vm as unknown as { alertOpen: boolean }).alertOpen = true;
      await flushPromises();
      await nextTick();

      expect(document.querySelectorAll('[aria-modal="true"]')).toHaveLength(2);
      expect(document.querySelectorAll('[role="alertdialog"]')).toHaveLength(1);
      expect(managedModalCount.value).toBe(2);

      const alertPanel = document.querySelector<HTMLElement>('[role="alertdialog"]')!;
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
      expect(alertPanel.contains(document.activeElement)).toBe(true);

      (wrapper.vm as unknown as { thirdOpen: boolean }).thirdOpen = true;
      await flushPromises();
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
      expect(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).toHaveLength(2);
      (wrapper.vm as unknown as { thirdOpen: boolean }).thirdOpen = false;
      await flushPromises();

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      await flushPromises();
      await nextTick();
      expect((wrapper.vm as unknown as { alertOpen: boolean }).alertOpen).toBe(false);
      expect((wrapper.vm as unknown as { drawerOpen: boolean }).drawerOpen).toBe(true);
      expect(document.querySelector('[role="alertdialog"]')).toBeNull();
      expect(document.activeElement).toBe(trigger);
      expect(document.querySelector('.ui-drawer-panel')?.hasAttribute('inert')).toBe(false);
    } finally {
      wrapper.unmount();
    }
  });

  it('G-11 command palette is mutually exclusive with managed modals in both directions', async () => {
    const wrapper = await mountWithApp({}, `
      <button type="button" data-palette-trigger>命令</button>
      <CommandPalette v-model:open="paletteOpen" />
      <UiDialog v-model:open="dialogOpen" title="互斥弹窗"><p>正文</p></UiDialog>
    `, () => {
      const paletteOpen = ref(false);
      const dialogOpen = ref(false);
      return { paletteOpen, dialogOpen };
    });
    try {
      await flushPromises();
      (wrapper.vm as unknown as { paletteOpen: boolean }).paletteOpen = true;
      await flushPromises();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeTruthy();

      (wrapper.vm as unknown as { dialogOpen: boolean }).dialogOpen = true;
      await flushPromises();
      expect(document.querySelector('.ui-dialog-panel')).toBeTruthy();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeNull();
      expect((wrapper.vm as unknown as { paletteOpen: boolean }).paletteOpen).toBe(false);

      (wrapper.vm as unknown as { dialogOpen: boolean }).dialogOpen = false;
      await flushPromises();
      (wrapper.vm as unknown as { paletteOpen: boolean }).paletteOpen = true;
      await flushPromises();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeTruthy();

      (wrapper.vm as unknown as { dialogOpen: boolean }).dialogOpen = true;
      await flushPromises();
      expect(document.querySelector('[data-testid="command-palette"]')).toBeNull();
      expect(document.querySelectorAll('.ui-dialog-panel')).toHaveLength(1);
      expect(activeModalCount()).toBe(1);
    } finally {
      wrapper.unmount();
    }
  });
});
