import { flushPromises, mount } from '@vue/test-utils';
import { createPinia } from 'pinia';
import { createMemoryHistory, createRouter } from 'vue-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { defineComponent, nextTick } from 'vue';
import { apiClient } from '../../../api/client';
import { vSafeHtml } from '../../../directives/safeHtml';
import DrawerStack from '../DrawerStack.vue';

describe('DrawerStack URL 与键盘栈行为', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('push 更新 query rec，Esc 只关最上层，go back 逐层回退', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(async (path: string) => {
      const [, kind, id] = path.split('/');
      return {
        data: {
          id: Number(id),
          kind,
          title: `${kind}-${id} 标题`,
          status: 'doing',
          progress: [],
          links: [],
          revision: 1,
        },
        revision: 1,
        etag: null,
        meta: { etag: null, revision: 1, headers: new Headers() },
      } as never;
    });

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/', component: { template: '<div>view</div>' } }],
    });
    await router.push('/?view=board');
    await router.isReady();

    const Host = defineComponent({
      components: { DrawerStack },
      template: '<div><DrawerStack /></div>',
    });
    const wrapper = mount(Host, {
      attachTo: document.body,
      global: { plugins: [createPinia(), router], directives: { 'safe-html': vSafeHtml } },
    });

    const stack = wrapper.findComponent(DrawerStack);
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:1');
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1');
    expect(router.currentRoute.value.query.view).toBe('board');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);

    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('risk:2');
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1,risk:2');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:3');
    await flushPromises();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(3);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    await flushPromises();
    await nextTick();
    expect(router.currentRoute.value.query.rec).toBe('task:1,risk:2');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    await router.replace('/?view=board');
    await flushPromises();
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('task:1');
    await flushPromises();
    (stack.vm as unknown as { push: (ref: string) => Promise<unknown> }).push('risk:2');
    await flushPromises();
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(2);

    router.back();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await flushPromises();
    expect(router.currentRoute.value.query.rec).toBe('task:1');
    expect(document.querySelectorAll('.record-drawer')).toHaveLength(1);

    wrapper.unmount();
  });
});
