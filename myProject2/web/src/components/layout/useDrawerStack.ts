import { computed } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  buildDrawerQuery,
  closeTopDrawerRef,
  parseDrawerRefs,
  pushDrawerRef,
} from './drawerStackUtils';

export function useDrawerStack() {
  const route = useRoute();
  const router = useRouter();
  const refs = computed(() => parseDrawerRefs(route.query.rec));

  function push(refValue: string) {
    const next = pushDrawerRef(refs.value, refValue);
    if (next.join(',') === refs.value.join(',')) return;
    return router.push({ path: route.path, query: buildDrawerQuery(route.query, next) });
  }

  function closeTop() {
    const next = closeTopDrawerRef(refs.value);
    return router.replace({ path: route.path, query: buildDrawerQuery(route.query, next) });
  }

  function closeAll() {
    return router.replace({ path: route.path, query: buildDrawerQuery(route.query, []) });
  }

  return { refs, push, closeTop, closeAll };
}
