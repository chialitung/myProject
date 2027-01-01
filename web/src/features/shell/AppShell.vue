<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import CreateRecordDialog from '../records/CreateRecordDialog.vue';
import { openCreateDialog } from '../records/createBus';
import type { RecordKind } from '../../api/types';
import { getFocusable } from '../../components/ui/shared';
import DrawerStack from './DrawerStack.vue';
import SidebarNav from './SidebarNav.vue';
import TopContextBar from './TopContextBar.vue';

const SIDEBAR_COLLAPSED_STORAGE_KEY = 'tm2.sidebar.collapsed';

const emit = defineEmits<{ 'open-palette': [] }>();
const route = useRoute();
const router = useRouter();

watch(
  () => route.query.create,
  (val) => {
    if (!val) return;
    const raw = Array.isArray(val) ? String(val[0]) : String(val);
    const kind: RecordKind = raw === 'risk' || raw === 'agenda' ? raw : 'task';
    openCreateDialog(kind);
    const next = { ...route.query };
    delete next.create;
    void router.replace({ query: next });
  },
  { immediate: true },
);

function readStoredCollapsed(): boolean | null {
  try {
    const raw = localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY);
    if (raw === '1' || raw === 'true') return true;
    if (raw === '0' || raw === 'false') return false;
  } catch {
    // storage unavailable
  }
  return null;
}

const stored = readStoredCollapsed();
const userToggled = ref(stored !== null);
const collapsed = ref(stored ?? (typeof window !== 'undefined' && window.innerWidth < 1280));
const mobileOpen = ref(false);
const isNarrow = ref(typeof window !== 'undefined' && window.innerWidth < 768);
const shellRef = ref<HTMLElement | null>(null);
const sidebarRef = ref<HTMLElement | null>(null);
const sidebarInert = computed(() => isNarrow.value && !mobileOpen.value);

function closeMobileNav(restoreFocus = false) {
  mobileOpen.value = false;
  if (restoreFocus) {
    void nextTick(() => {
      const btn = shellRef.value?.querySelector<HTMLElement>('.mobile-menu-btn');
      if (btn && !btn.closest('[inert]')) btn.focus();
    });
  }
}

function toggleMobileNav() {
  if (typeof window !== 'undefined' && window.innerWidth >= 768) return;
  mobileOpen.value = !mobileOpen.value;
}

function onMobileNavKeydown(event: KeyboardEvent) {
  if (!mobileOpen.value || !isNarrow.value) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    closeMobileNav(true);
    return;
  }
  if (event.key !== 'Tab') return;
  const sidebar = sidebarRef.value;
  if (!sidebar) return;
  const focusables = getFocusable(sidebar);
  if (!focusables.length) {
    event.preventDefault();
    sidebar.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const current = document.activeElement as HTMLElement | null;
  if (event.shiftKey && (current === first || !sidebar.contains(current))) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (current === last || !sidebar.contains(current))) {
    event.preventDefault();
    first.focus();
  }
}

watch(mobileOpen, (open) => {
  if (!open || !isNarrow.value) return;
  void nextTick(() => {
    const sidebar = sidebarRef.value;
    if (!sidebar) return;
    (getFocusable(sidebar)[0] ?? sidebar).focus();
  });
});

function persistCollapsed(value: boolean) {
  try {
    localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, value ? '1' : '0');
  } catch {
    // storage unavailable
  }
}

function toggleSidebar() {
  if (typeof window !== 'undefined' && window.innerWidth < 768) {
    mobileOpen.value = !mobileOpen.value;
    return;
  }
  collapsed.value = !collapsed.value;
  userToggled.value = true;
  persistCollapsed(collapsed.value);
}

function onResize() {
  if (typeof window === 'undefined') return;
  isNarrow.value = window.innerWidth < 768;
  if (window.innerWidth >= 768) mobileOpen.value = false;
  if (!userToggled.value) collapsed.value = window.innerWidth < 1280;
}

watch(() => route.fullPath, () => {
  mobileOpen.value = false;
});

function onOpenCreateEvent(event: Event) {
  const detail = (event as CustomEvent<{ kind?: string; prefill?: Record<string, unknown> }>).detail || {};
  const kind: RecordKind = detail.kind === 'risk' || detail.kind === 'agenda' ? detail.kind : 'task';
  openCreateDialog(kind, detail.prefill || {});
}

onMounted(() => {
  onResize();
  window.addEventListener('resize', onResize);
  window.addEventListener('tm2:open-create', onOpenCreateEvent);
  document.addEventListener('keydown', onMobileNavKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize);
  window.removeEventListener('tm2:open-create', onOpenCreateEvent);
  document.removeEventListener('keydown', onMobileNavKeydown);
});

defineExpose({ collapsed, mobileOpen });
</script>

<template>
  <div ref="shellRef" class="app-shell" :class="{ 'is-collapsed': collapsed }">
    <div
      id="shell-sidebar"
      ref="sidebarRef"
      class="shell-sidebar"
      :class="{ 'is-mobile-open': mobileOpen }"
      :inert="sidebarInert"
      tabindex="-1"
    >
      <SidebarNav
        :collapsed="mobileOpen ? false : collapsed"
        :mobile-open="mobileOpen"
        @toggle-collapse="toggleSidebar"
        @navigate="mobileOpen = false"
      />
    </div>
    <div v-if="mobileOpen" class="mobile-nav-backdrop" aria-hidden="true" @click="closeMobileNav(true)" />

    <div class="shell-topbar" :inert="mobileOpen">
      <TopContextBar
        :mobile-open="mobileOpen"
        @open-palette="emit('open-palette')"
        @toggle-mobile-nav="toggleMobileNav"
      />
    </div>

    <main class="app-main" tabindex="-1" :inert="mobileOpen">
      <slot />
    </main>

    <DrawerStack />
    <CreateRecordDialog />
  </div>
</template>

<style scoped>
.app-shell {
  --shell-sidebar-w: 232px;
  display: grid;
  grid-template-columns: var(--shell-sidebar-w) minmax(0, 1fr);
  grid-template-rows: 48px minmax(0, 1fr);
  height: 100vh;
  height: 100dvh;
  width: 100%;
  overflow: hidden;
  background: var(--chrome-base);
}
.app-shell.is-collapsed { --shell-sidebar-w: 56px; }
.shell-sidebar {
  grid-column: 1;
  grid-row: 1 / 3;
  min-height: 0;
  z-index: var(--z-sticky);
}
.shell-topbar {
  grid-column: 2;
  grid-row: 1;
  min-width: 0;
  z-index: var(--z-sticky);
}
.app-main {
  grid-column: 2;
  grid-row: 1 / 3;
  scroll-padding-top: 48px;
  overflow-y: auto;
  min-width: 0;
  min-height: 0;
  outline: none;
  background: linear-gradient(transparent 48px, var(--bg) 48px);
}
.app-main::before { content: ""; display: block; height: 48px; }
.app-main:focus-visible { outline: none; }
.mobile-nav-backdrop { display: none; }
@media (max-width: 767px) {
  .app-shell,
  .app-shell.is-collapsed {
    grid-template-columns: 0px minmax(0, 1fr);
  }
  .shell-sidebar {
    position: fixed;
    top: 0;
    left: 0;
    bottom: 0;
    width: 232px;
    z-index: 1200;
    transform: translateX(-100%);
    transition: transform var(--motion-fast) var(--ease-standard);
  }
  .shell-sidebar.is-mobile-open { transform: translateX(0); }
  .mobile-nav-backdrop {
    display: block;
    position: fixed;
    inset: 0;
    z-index: 1150;
    background-color: var(--overlay-backdrop);
  }
}
</style>
