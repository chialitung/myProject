<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, useId, watch } from 'vue';
import { effectiveReducedMotion } from '../../composables/useMotion';

withDefaults(defineProps<{
  title?: string;
  description?: string;
  detail?: string;
  elapsedSeconds?: number;
}>(), {
  title: '模型正在处理中',
  description: '',
  detail: '',
  elapsedSeconds: 0,
});

const rootRef = ref<HTMLElement | null>(null);
const svgRef = ref<SVGSVGElement | null>(null);
const titleId = `ai-loading-${useId()}-title`;
const descId = `ai-loading-${useId()}-desc`;

let previousActive: HTMLElement | null = null;
let savedOverflow = '';
const inertedNodes: HTMLElement[] = [];

function syncMotion(reduced: boolean) {
  const svg = svgRef.value as unknown as {
    pauseAnimations?: () => void;
    unpauseAnimations?: () => void;
  } | null;
  if (!svg) return;
  if (reduced) svg.pauseAnimations?.();
  else svg.unpauseAnimations?.();
}

watch(effectiveReducedMotion, (value) => syncMotion(value));

function onWindowKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopImmediatePropagation();
    return;
  }
  if (event.key === 'Tab') {
    event.preventDefault();
    event.stopImmediatePropagation();
    rootRef.value?.focus({ preventScroll: true });
  }
}

onMounted(() => {
  previousActive = (document.activeElement as HTMLElement | null) ?? null;
  savedOverflow = document.body.style.overflow;
  document.body.style.overflow = 'hidden';
  for (const el of Array.from(document.body.children)) {
    if (el === rootRef.value || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') continue;
    if (!el.hasAttribute('inert')) {
      el.setAttribute('inert', '');
      inertedNodes.push(el as HTMLElement);
    }
  }
  window.addEventListener('keydown', onWindowKeydown, true);
  syncMotion(effectiveReducedMotion.value);
  void nextTick(() => rootRef.value?.focus({ preventScroll: true }));
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onWindowKeydown, true);
  if (document.body.style.overflow === 'hidden') document.body.style.overflow = savedOverflow;
  for (const el of inertedNodes) el.removeAttribute('inert');
  inertedNodes.length = 0;
});

onUnmounted(() => {
  const hasOtherModal = Array.from(document.querySelectorAll<HTMLElement>('dialog[open], [aria-modal="true"]'))
    .some((el) => el !== rootRef.value && !el.closest('[inert]'));
  if (!hasOtherModal && previousActive && previousActive.isConnected && !previousActive.closest('[inert]')) {
    previousActive.focus({ preventScroll: true });
  }
  previousActive = null;
});
</script>

<template>
  <Teleport to="body">
    <div
      ref="rootRef"
      class="ai-loading-overlay"
      data-testid="ai-loading-overlay"
      data-ai-busy-overlay
      role="dialog"
      aria-modal="true"
      aria-busy="true"
      :aria-labelledby="titleId"
      :aria-describedby="description ? descId : undefined"
      tabindex="-1"
    >
      <div class="ai-loading-stage">
        <svg
          ref="svgRef"
          class="ai-loading-svg"
          viewBox="-115 -100 230 200"
          width="230"
          height="200"
          aria-hidden="true"
          focusable="false"
        >
          <ellipse cx="0" cy="0" rx="102" ry="80" fill="var(--primary)" opacity="0.05" />
          <path
            d="M-70-38L0-56M-70-38L0-28M-70-38L0 0M-70-38L0 28M-70-38L0 56M-70 0L0-56M-70 0L0-28M-70 0L0 0M-70 0L0 28M-70 0L0 56M-70 38L0-56M-70 38L0-28M-70 38L0 0M-70 38L0 28M-70 38L0 56M0-56L70-38M0-56L70 0M0-56L70 38M0-28L70-38M0-28L70 0M0-28L70 38M0 0L70-38M0 0L70 0M0 0L70 38M0 28L70-38M0 28L70 0M0 28L70 38M0 56L70-38M0 56L70 0M0 56L70 38"
            fill="none"
            stroke="var(--primary)"
            stroke-width="0.7"
            opacity="0.16"
          />
          <g fill="none" stroke="var(--primary)" stroke-width="1.3" stroke-dasharray="100" stroke-linecap="round" opacity="0.55">
            <line x1="-70" y1="-38" x2="0" y2="-56" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="-38" x2="0" y2="-28" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.1s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="-38" x2="0" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.05s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="-38" x2="0" y2="56" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.2s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="0" x2="0" y2="-56" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.08s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="0" x2="0" y2="-28" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.12s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="0" x2="0" y2="28" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.24s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="38" x2="0" y2="-56" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.18s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="38" x2="0" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.32s" repeatCount="indefinite" /></line>
            <line x1="-70" y1="38" x2="0" y2="56" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.42s" repeatCount="indefinite" /></line>
            <line x1="0" y1="-56" x2="70" y2="-38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.46s" repeatCount="indefinite" /></line>
            <line x1="0" y1="-56" x2="70" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.55s" repeatCount="indefinite" /></line>
            <line x1="0" y1="-56" x2="70" y2="38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.72s" repeatCount="indefinite" /></line>
            <line x1="0" y1="-28" x2="70" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.56s" repeatCount="indefinite" /></line>
            <line x1="0" y1="-28" x2="70" y2="38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.73s" repeatCount="indefinite" /></line>
            <line x1="0" y1="0" x2="70" y2="-38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.64s" repeatCount="indefinite" /></line>
            <line x1="0" y1="0" x2="70" y2="38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.66s" repeatCount="indefinite" /></line>
            <line x1="0" y1="28" x2="70" y2="-38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.62s" repeatCount="indefinite" /></line>
            <line x1="0" y1="28" x2="70" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.81s" repeatCount="indefinite" /></line>
            <line x1="0" y1="56" x2="70" y2="0" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.76s" repeatCount="indefinite" /></line>
            <line x1="0" y1="56" x2="70" y2="38" pathLength="100"><animate attributeName="stroke-dashoffset" values="100;0;0;-100" keyTimes="0;0.3;0.72;1" dur="3.6s" begin="0.9s" repeatCount="indefinite" /></line>
          </g>
          <circle r="3.6" fill="var(--primary)"><animateMotion dur="2.6s" begin="0s" repeatCount="indefinite" path="M -70 -38 L 0 -28 L 70 0" /></circle>
          <circle r="3.6" fill="var(--primary)"><animateMotion dur="2.6s" begin="-0.52s" repeatCount="indefinite" path="M -70 0 L 0 28 L 70 -38" /></circle>
          <circle r="3.6" fill="var(--primary)"><animateMotion dur="2.6s" begin="-1.04s" repeatCount="indefinite" path="M -70 38 L 0 0 L 70 38" /></circle>
          <circle r="3.6" fill="var(--primary)"><animateMotion dur="2.6s" begin="-1.56s" repeatCount="indefinite" path="M -70 0 L 0 -56 L 70 0" /></circle>
          <circle r="3.6" fill="var(--primary)"><animateMotion dur="2.6s" begin="-2.08s" repeatCount="indefinite" path="M -70 -38 L 0 56 L 70 38" /></circle>
          <circle cx="-70" cy="-38" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="0s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
          <circle cx="-70" cy="0" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="-0.2s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
          <circle cx="-70" cy="38" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="-0.4s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
          <circle cx="0" cy="-56" r="6.5" fill="var(--primary)"><animate attributeName="opacity" values="0.45;1;0.45" dur="2.4s" begin="0.3s" repeatCount="indefinite" /></circle>
          <circle cx="0" cy="-28" r="6.5" fill="var(--primary)"><animate attributeName="opacity" values="0.45;1;0.45" dur="2.4s" begin="0.42s" repeatCount="indefinite" /></circle>
          <circle cx="0" cy="0" r="6.5" fill="var(--primary)"><animate attributeName="opacity" values="0.45;1;0.45" dur="2.4s" begin="0.54s" repeatCount="indefinite" /></circle>
          <circle cx="0" cy="28" r="6.5" fill="var(--primary)"><animate attributeName="opacity" values="0.45;1;0.45" dur="2.4s" begin="0.66s" repeatCount="indefinite" /></circle>
          <circle cx="0" cy="56" r="6.5" fill="var(--primary)"><animate attributeName="opacity" values="0.45;1;0.45" dur="2.4s" begin="0.78s" repeatCount="indefinite" /></circle>
          <circle cx="70" cy="-38" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="-0.8s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
          <circle cx="70" cy="0" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="-1s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
          <circle cx="70" cy="38" r="6" fill="var(--surface)" stroke="var(--primary)" stroke-width="1.8">
            <animate attributeName="r" values="5.5;7.5;5.5" dur="2.8s" begin="-1.2s" repeatCount="indefinite" calcMode="spline" keyTimes="0;0.5;1" keySplines="0.42 0 0.58 1;0.42 0 0.58 1" />
          </circle>
        </svg>
        <h2 :id="titleId" class="ai-loading-title">{{ title }}</h2>
        <p v-if="description" :id="descId" class="ai-loading-desc">{{ description }}</p>
        <div class="ai-loading-meta">
          <span v-if="detail" class="ai-loading-detail">{{ detail }}</span>
          <span class="ai-loading-elapsed">已等待 {{ Math.max(0, Math.floor(elapsedSeconds)) }} 秒</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>
