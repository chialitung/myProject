<script setup lang="ts">
import { onBeforeUnmount, onMounted, onUpdated, ref } from 'vue';

const track = ref<HTMLElement>();
let observer: ResizeObserver | undefined;
let previous: HTMLElement | null = null;

function measure() {
  const root = track.value!;
  const active = root.querySelector<HTMLElement>('button[aria-selected="true"], button[aria-pressed="true"]');
  const bounds = root.getBoundingClientRect();
  const tab = active?.getBoundingClientRect();
  const left = tab ? tab.left - bounds.left : bounds.width;
  const right = tab ? bounds.right - tab.right : 0;
  const style = root.style;
  const switching = previous && active && previous !== active && root.contains(previous);
  const movingRight = left > parseFloat(style.getPropertyValue('--left-width'));
  previous = active;
  // An observer notification after selection must not cancel an in-flight transition.
  if (style.getPropertyValue('--left-width') === `${left}px` &&
      style.getPropertyValue('--right-width') === `${right}px`) return;
  style.setProperty('--left-time', switching ? (movingRight ? '420ms' : '240ms') : '0ms');
  style.setProperty('--right-time', switching ? (movingRight ? '240ms' : '420ms') : '0ms');
  style.setProperty('--left-width', `${left}px`);
  style.setProperty('--right-width', `${right}px`);
}

function refresh() {
  measure();
  track.value!.querySelectorAll('button').forEach(button => observer?.observe(button));
}

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined') {
    observer = new ResizeObserver(measure);
    observer.observe(track.value!);
  }
  refresh();
});
onUpdated(refresh);
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <div ref="track" class="ui-tab-track">
    <i class="tab-left" aria-hidden="true"></i>
    <i class="tab-right" aria-hidden="true"></i>
    <slot />
  </div>
</template>

<style scoped>
.ui-tab-track {
  --curve: var(--radius-sm);
  --tab-fill: var(--tab-bar-fill, var(--primary));
  --tab-label: white;
  position: relative;
  display: flex;
  flex: none;
  width: max-content;
  min-width: 100%;
  box-sizing: border-box;
  padding-inline: var(--curve);
  background: var(--tab-paper, var(--surface));
  border-radius: var(--curve) var(--curve) 0 0;
  overflow: hidden;
}
.ui-tab-bar .ui-tab-track {
  --curve: 12px;
  border-radius: 0;
}
/* Dark themes use a bright primary for text. Keep its hue but darken the fill for white labels. */
:root[data-theme$="-dark"] .ui-tab-track {
  --tab-fill: var(--tab-bar-fill, color-mix(in srgb, var(--primary) 54%, black));
}
.tab-left, .tab-right {
  position: absolute;
  inset-block: 0;
  pointer-events: none;
  background: var(--tab-fill);
  transition: width var(--time) var(--ease-standard);
}
.tab-left {
  left: 0;
  width: var(--left-width);
  --time: var(--left-time);
  border-bottom-right-radius: var(--curve);
}
.tab-right {
  right: 0;
  width: var(--right-width);
  --time: var(--right-time);
  border-bottom-left-radius: var(--curve);
}
/* The cutouts follow the moving edges without moving the labels. */
.tab-left::after, .tab-right::after {
  content: '';
  position: absolute;
  top: 0;
  width: var(--curve);
  height: var(--curve);
  background: radial-gradient(circle at var(--corner) bottom, transparent calc(var(--curve) - .5px), var(--tab-fill) var(--curve));
}
.tab-left::after { left: 100%; --corner: right; }
.tab-right::after { right: 100%; --corner: left; }
.ui-tab-track > :slotted(button) {
  position: relative;
  flex: none;
  white-space: nowrap;
  border-radius: var(--curve) var(--curve) 0 0;
}
.ui-tab-track > :slotted(button:is([aria-selected="true"], [aria-pressed="true"])) {
  --tab-label: var(--primary);
}
.ui-tab-track > :slotted(button:focus-visible) {
  outline-color: currentColor;
}
.ui-tab-track > :slotted(button:hover:not(:disabled)) {
  text-decoration: underline;
  text-underline-offset: .25em;
}
@media (forced-colors: active) {
  .ui-tab-track > :slotted(button:is([aria-selected="true"], [aria-pressed="true"])) {
    border-bottom: 3px solid Highlight;
  }
}
@media (prefers-reduced-motion: reduce) {
  .tab-left, .tab-right { transition: none; }
}
</style>
