<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue';
import { useRoute } from 'vue-router';
import { fetchGraph, fetchNeighborhood, type GraphEdgeData, type GraphNodeData } from '../../api/modules';
import { useToast } from '../../composables/useToast';
import { useDrawerStack } from '../../components/layout/useDrawerStack';
import { UiBadge, UiButton, UiTag } from '../../components/ui';
import { LINK_TYPE_LABELS } from '../records/format';
import {
  computeNeighborSet,
  DEFAULT_EDGE_TYPES,
  filterEdgesByTypes,
  graphPositionCache,
  useCanvasRenderer,
  type PositionedGraphNode,
} from './graphLogic';
import { useWorkspaceStore } from '../../stores/workspace';

const route = useRoute();
const toast = useToast();
const { push } = useDrawerStack();
const ws = useWorkspaceStore();

const rawNodes = ref<GraphNodeData[]>([]);
const rawEdges = ref<GraphEdgeData[]>([]);
const nodes = shallowRef<PositionedGraphNode[]>([]);
const layoutReady = ref(false);
const dataLoading = ref(false);
const truncated = ref(false);
const useCanvas = computed(() => useCanvasRenderer(nodes.value.length));

const enabledTypes = ref<Set<string>>(new Set(DEFAULT_EDGE_TYPES));
const visibleEdges = computed(() => filterEdgesByTypes(rawEdges.value, enabledTypes.value));

const hoverKey = ref<string | null>(null);
const selectedKey = ref<string | null>(null);
const neighborSet = computed(() => computeNeighborSet(hoverKey.value, visibleEdges.value));

const moduleFilter = ref<number | null>(null);
const initialGraphLimit = (() => {
  const raw = Number(route.query.graph_limit);
  return Number.isInteger(raw) && raw > 0 ? Math.min(2000, raw) : 400;
})();
const moduleOptions = ref<Array<{ id: number; name: string }>>(ws.modules.map((m) => ({ id: m.id, name: m.name })));
watch(() => ws.modules, (mods) => { moduleOptions.value = mods.map((m) => ({ id: m.id, name: m.name })); });

const focusInput = ref('');
const focusDepth = ref<1 | 2>(1);
const nodeSearch = ref('');
const activeFocus = ref('');

const stageWrapRef = ref<HTMLElement | null>(null);
const canvasRef = ref<HTMLCanvasElement | null>(null);
const zoom = ref(1);
const pan = reactive({ x: 0, y: 0 });
const stageSize = reactive({ w: 1000, h: 600 });

let worker: Worker | null = null;
let layoutSeq = 0;
let appliedSeq = 0;
let dataArrivedAt = 0;
let initialFitDone = false;
let suppressNextClick = false;

function positionByKey(): Map<string, { x: number; y: number }> {
  const m = new Map<string, { x: number; y: number }>();
  for (const n of nodes.value) m.set(n.key, { x: n.x, y: n.y });
  return m;
}

function applyLayoutCoords(coords: Array<{ key: string; x: number; y: number }>) {
  for (const c of coords) graphPositionCache.set(c.key, { x: c.x, y: c.y });
  const map = new Map(coords.map((c) => [c.key, c]));
  const prevMap = positionByKey();
  nodes.value = rawNodes.value.map((n) => {
    const c = map.get(n.key) ?? prevMap.get(n.key);
    return { ...n, x: c?.x ?? 0, y: c?.y ?? 0 };
  });
}

function drawCanvas() {
  const canvas = canvasRef.value;
  if (!canvas || !useCanvas.value) return;
  const dpr = window.devicePixelRatio || 1;
  const w = stageSize.w;
  const h = stageSize.h;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.setTransform(dpr * zoom.value, 0, 0, dpr * zoom.value, dpr * pan.x, dpr * pan.y);

  const styles = getComputedStyle(document.documentElement);
  const primary = styles.getPropertyValue('--primary').trim() || '#006D68';
  const danger = styles.getPropertyValue('--danger').trim() || '#B12F39';
  const info = styles.getPropertyValue('--info').trim() || '#1D5FBF';
  const line = styles.getPropertyValue('--secondary').trim() || '#485F69';
  const hl = neighborSet.value;

  const pos = positionByKey();
  ctx.lineWidth = 1;
  for (const e of visibleEdges.value) {
    const a = pos.get(e.from);
    const b = pos.get(e.to);
    if (!a || !b) continue;
    const faded = hl ? !(e.from === hoverKey.value || e.to === hoverKey.value) : false;
    ctx.strokeStyle = line;
    ctx.globalAlpha = faded ? 0.12 : e.type === 'depends' ? 0.55 : 0.3;
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  const rootKey = activeFocus.value;
  for (const n of nodes.value) {
    ctx.globalAlpha = hl ? (hl.has(n.key) ? 1 : 0.25) : 1;
    ctx.fillStyle = n.kind === 'risk' ? danger : n.kind === 'agenda' ? info : primary;
    if (n.kind === 'risk') {
      ctx.beginPath();
      ctx.moveTo(n.x, n.y - 8);
      ctx.lineTo(n.x + 8, n.y);
      ctx.lineTo(n.x, n.y + 8);
      ctx.lineTo(n.x - 8, n.y);
      ctx.closePath();
      ctx.fill();
    } else if (n.kind === 'agenda') {
      ctx.beginPath();
      ctx.arc(n.x, n.y, 7, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.fillRect(n.x - 7, n.y - 7, 14, 14);
    }
    if (n.key === rootKey || n.key === hoverKey.value || n.key === selectedKey.value) {
      ctx.strokeStyle = danger;
      ctx.lineWidth = 2;
      ctx.strokeRect(n.x - 10, n.y - 10, 20, 20);
    }
  }
  ctx.globalAlpha = 1;
}

watch(useCanvas, () => { void nextTick(drawCanvas); });
watch([hoverKey, selectedKey], () => { if (useCanvas.value) drawCanvas(); });

onMounted(() => {
  worker = new Worker(new URL('./force.worker.ts', import.meta.url), { type: 'module' });
  worker.onmessage = (ev: MessageEvent<{ type: string; seq?: number; nodes?: Array<{ key: string; x: number; y: number }> }>) => {
    if (ev.data?.type !== 'layout' || !ev.data.nodes) return;
    if (typeof ev.data.seq === 'number' && ev.data.seq < appliedSeq) return;
    if (typeof ev.data.seq === 'number') appliedSeq = ev.data.seq;
    applyLayoutCoords(ev.data.nodes);
    layoutReady.value = true;
    if (!initialFitDone && nodes.value.length) {
      initialFitDone = true;
      fitToView();
    }
    void nextTick(() => {
      drawCanvas();
      requestAnimationFrame(() => {
        const w = window as unknown as Record<string, unknown>;
        if (dataArrivedAt) w.__lastGraphRenderMs = performance.now() - dataArrivedAt;
        w.__graphRenderCounter = (Number(w.__graphRenderCounter) || 0) + 1;
      });
    });
  };
  measureStage();
  window.addEventListener('resize', onResize);
  void loadInitialGraph();
});

onBeforeUnmount(() => {
  worker?.terminate();
  worker = null;
  window.removeEventListener('pointermove', onPanMove);
  window.removeEventListener('pointermove', onNodeMove);
  window.removeEventListener('resize', onResize);
});

function measureStage() {
  const el = stageWrapRef.value;
  if (!el) return;
  stageSize.w = el.clientWidth || 1000;
  stageSize.h = el.clientHeight || 600;
}

function onResize() {
  measureStage();
  drawCanvas();
}

function sendGraphToWorker(type: 'init' | 'update', warm = false) {
  if (!worker) return;
  const seq = ++layoutSeq;
  worker.postMessage({
    type,
    seq,
    warm,
    nodes: rawNodes.value.map((n) => {
      const cached = warm ? graphPositionCache.get(n.key) : undefined;
      return cached ? { key: n.key, kind: n.kind, x: cached.x, y: cached.y } : { key: n.key, kind: n.kind };
    }),
    edges: rawEdges.value.map((e) => ({ source: e.from, target: e.to, type: e.type })),
  });
}

async function loadInitialGraph() {
  const focusQ = route.query.focus;
  if (typeof focusQ === 'string' && /^(task|risk|agenda):\d+$/.test(focusQ)) {
    focusInput.value = focusQ;
    await loadFocusNeighborhood();
  } else {
    await loadModuleGraph();
  }
}

async function loadModuleGraph() {
  dataLoading.value = true;
  layoutReady.value = false;
  activeFocus.value = '';
  try {
    const res = await fetchGraph({ module_id: moduleFilter.value ?? undefined, limit: initialGraphLimit });
    dataArrivedAt = performance.now();
    rawNodes.value = res.data.nodes ?? [];
    rawEdges.value = res.data.edges ?? [];
    truncated.value = Boolean(res.data.truncated);
    initialFitDone = false;
    sendGraphToWorker('init', graphPositionCache.size > 0);
  } catch (err) {
    toast.error((err as Error)?.message || '关系图加载失败', undefined, () => void loadModuleGraph());
  } finally {
    dataLoading.value = false;
  }
}

async function loadFocusNeighborhood() {
  const root = focusInput.value.trim();
  if (!/^(task|risk|agenda):\d+$/.test(root)) {
    toast.warn('焦点格式应为 task:12、risk:5 或 agenda:3');
    return;
  }
  dataLoading.value = true;
  layoutReady.value = false;
  try {
    const res = await fetchNeighborhood(root, focusDepth.value);
    dataArrivedAt = performance.now();
    rawNodes.value = res.data.nodes ?? [];
    rawEdges.value = res.data.edges ?? [];
    truncated.value = Boolean(res.data.truncated);
    activeFocus.value = root;
    selectedKey.value = root;
    initialFitDone = false;
    sendGraphToWorker('init', graphPositionCache.size > 0);
  } catch (err) {
    toast.error((err as Error)?.message || '邻域查询失败', undefined, () => void loadFocusNeighborhood());
  } finally {
    dataLoading.value = false;
  }
}

function toggleType(t: string) {
  const next = new Set(enabledTypes.value);
  if (next.has(t)) next.delete(t); else next.add(t);
  enabledTypes.value = next;
  drawCanvas();
}

function nodeOpacity(key: string): number {
  const hl = neighborSet.value;
  if (!hl) return 1;
  return hl.has(key) ? 1 : 0.25;
}

const svgEdges = computed(() => {
  const map = positionByKey();
  const hl = neighborSet.value;
  const out: Array<{ key: string; type: string; d: string; opacity: number }> = [];
  for (const e of visibleEdges.value) {
    const a = map.get(e.from);
    const b = map.get(e.to);
    if (!a || !b) continue;
    let opacity = e.type === 'related' ? 0.5 : 0.78;
    if (hl && hoverKey.value) opacity = e.from === hoverKey.value || e.to === hoverKey.value ? 1 : 0.12;
    out.push({
      key: `${e.id}-${e.type}-${e.from}-${e.to}`,
      type: e.type,
      d: `M ${a.x.toFixed(1)} ${a.y.toFixed(1)} L ${b.x.toFixed(1)} ${b.y.toFixed(1)}`,
      opacity,
    });
  }
  return out;
});

function shortTitle(title: string): string {
  return title.length > 12 ? `${title.slice(0, 11)}…` : title;
}

function nodeShapeClass(n: GraphNodeData): string {
  if (n.kind === 'risk') return n.status === 'open' ? 'shape-risk-open' : 'shape-risk-other';
  if (n.kind === 'agenda') return n.status === 'done' ? 'shape-agenda-done' : 'shape-agenda';
  return n.status === 'done' ? 'shape-task-done' : 'shape-task';
}

function showLabel(n: PositionedGraphNode): boolean {
  return nodes.value.length <= 90 || n.key === hoverKey.value || n.key === selectedKey.value || n.key === activeFocus.value;
}

function onNodeClick(n: PositionedGraphNode) {
  selectedKey.value = n.key;
  void push(n.key);
}

function fitToView() {
  if (!nodes.value.length || !stageWrapRef.value) return;
  measureStage();
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const n of nodes.value) {
    minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x);
    minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y);
  }
  const bw = Math.max(140, maxX - minX + 140);
  const bh = Math.max(140, maxY - minY + 140);
  const scale = Math.min(1.15, Math.max(0.2, Math.min(stageSize.w / bw, stageSize.h / bh)));
  zoom.value = scale;
  pan.x = stageSize.w / 2 - ((minX + maxX) / 2) * scale;
  pan.y = stageSize.h / 2 - ((minY + maxY) / 2) * scale;
  drawCanvas();
}

function locateNode() {
  const q = nodeSearch.value.trim().toLowerCase();
  if (!q) return;
  const found = nodes.value.find((n) => n.key.toLowerCase() === q || n.title.toLowerCase().includes(q) || n.label.toLowerCase().includes(q));
  if (!found) {
    toast.info('当前子图中未找到该节点，可先用模块筛选加载');
    return;
  }
  zoom.value = Math.max(zoom.value, 1.15);
  pan.x = stageSize.w / 2 - found.x * zoom.value;
  pan.y = stageSize.h / 2 - found.y * zoom.value;
  selectedKey.value = found.key;
  drawCanvas();
}

function onWheel(event: WheelEvent) {
  const factor = event.deltaY < 0 ? 1.1 : 0.91;
  const nextZoom = Math.min(3, Math.max(0.15, zoom.value * factor));
  const rect = stageWrapRef.value?.getBoundingClientRect();
  const mx = event.clientX - (rect?.left ?? 0);
  const my = event.clientY - (rect?.top ?? 0);
  const ratio = nextZoom / zoom.value;
  pan.x = mx - (mx - pan.x) * ratio;
  pan.y = my - (my - pan.y) * ratio;
  zoom.value = nextZoom;
  drawCanvas();
}

let panDrag: { startX: number; startY: number; basePanX: number; basePanY: number } | null = null;
let nodeDrag: { key: string; startX: number; startY: number; origX: number; origY: number; moved: boolean; raf: number; lastX: number; lastY: number } | null = null;

function onStagePointerDown(event: PointerEvent) {
  if (event.button !== 0) return;
  panDrag = { startX: event.clientX, startY: event.clientY, basePanX: pan.x, basePanY: pan.y };
  window.addEventListener('pointermove', onPanMove);
  window.addEventListener('pointerup', onPanUp, { once: true });
}

function onPanMove(event: PointerEvent) {
  if (!panDrag) return;
  pan.x = panDrag.basePanX + (event.clientX - panDrag.startX);
  pan.y = panDrag.basePanY + (event.clientY - panDrag.startY);
  drawCanvas();
}

function onPanUp() {
  window.removeEventListener('pointermove', onPanMove);
  panDrag = null;
}

function onNodePointerDown(event: PointerEvent, n: PositionedGraphNode) {
  event.stopPropagation();
  if (event.button !== 0) return;
  nodeDrag = { key: n.key, startX: event.clientX, startY: event.clientY, origX: n.x, origY: n.y, moved: false, raf: 0, lastX: n.x, lastY: n.y };
  window.addEventListener('pointermove', onNodeMove);
  window.addEventListener('pointerup', onNodeUp, { once: true });
}

function onNodeMove(event: PointerEvent) {
  if (!nodeDrag) return;
  const dx = event.clientX - nodeDrag.startX;
  const dy = event.clientY - nodeDrag.startY;
  if (Math.abs(dx) + Math.abs(dy) > 5) nodeDrag.moved = true;
  if (!nodeDrag.moved) return;
  const gx = nodeDrag.origX + dx / zoom.value;
  const gy = nodeDrag.origY + dy / zoom.value;
  nodeDrag.lastX = gx;
  nodeDrag.lastY = gy;
  nodes.value = nodes.value.map((node) => (node.key === nodeDrag!.key ? { ...node, x: gx, y: gy } : node));
  if (!nodeDrag.raf) {
    nodeDrag.raf = requestAnimationFrame(() => {
      if (nodeDrag) {
        worker?.postMessage({ type: 'pin', key: nodeDrag.key, x: nodeDrag.lastX, y: nodeDrag.lastY });
        nodeDrag.raf = 0;
      }
    });
  }
  drawCanvas();
}

function onNodeUp() {
  window.removeEventListener('pointermove', onNodeMove);
  if (nodeDrag?.moved) suppressNextClick = true;
  nodeDrag = null;
}

function handleNodeClick(e: MouseEvent, n: PositionedGraphNode) {
  e.stopPropagation();
  if (suppressNextClick) {
    suppressNextClick = false;
    return;
  }
  onNodeClick(n);
}

function hitTestCanvas(event: MouseEvent): PositionedGraphNode | undefined {
  const rect = stageWrapRef.value?.getBoundingClientRect();
  if (!rect) return undefined;
  const gx = (event.clientX - rect.left - pan.x) / zoom.value;
  const gy = (event.clientY - rect.top - pan.y) / zoom.value;
  let best: PositionedGraphNode | undefined;
  let bestD = 18;
  for (const n of nodes.value) {
    const d = Math.hypot(n.x - gx, n.y - gy);
    if (d < bestD) { bestD = d; best = n; }
  }
  return best;
}

function onCanvasClick(event: MouseEvent) {
  const hit = hitTestCanvas(event);
  if (hit) onNodeClick(hit);
}

function onCanvasMove(event: MouseEvent) {
  const hit = hitTestCanvas(event);
  hoverKey.value = hit ? hit.key : null;
  drawCanvas();
}

const minimapModel = computed(() => {
  const list = nodes.value;
  if (!list.length) return { circles: [] as Array<{ key: string; cx: number; cy: number }>, scale: 1, offX: 0, offY: 0 };
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const n of list) {
    minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x);
    minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y);
  }
  const scale = Math.min(152 / Math.max(60, maxX - minX), 96 / Math.max(60, maxY - minY));
  const offX = 8 + (152 - (maxX - minX) * scale) / 2 - minX * scale;
  const offY = 8 + (96 - (maxY - minY) * scale) / 2 - minY * scale;
  return {
    circles: list.map((n) => ({ key: n.key, cx: n.x * scale + offX, cy: n.y * scale + offY })),
    scale,
    offX,
    offY,
  };
});

const minimapViewport = computed(() => {
  const m = minimapModel.value;
  const w = (stageSize.w / zoom.value) * m.scale;
  const h = (stageSize.h / zoom.value) * m.scale;
  const x = (-pan.x / zoom.value) * m.scale + m.offX;
  const y = (-pan.y / zoom.value) * m.scale + m.offY;
  return { x, y, w, h };
});

function onMinimapClick(event: MouseEvent) {
  const rect = (event.currentTarget as SVGElement).getBoundingClientRect();
  const mx = event.clientX - rect.left;
  const my = event.clientY - rect.top;
  const m = minimapModel.value;
  const worldX = (mx - m.offX) / m.scale;
  const worldY = (my - m.offY) / m.scale;
  pan.x = stageSize.w / 2 - worldX * zoom.value;
  pan.y = stageSize.h / 2 - worldY * zoom.value;
  drawCanvas();
}
</script>

<template>
  <div class="graph-view" data-testid="graph-view" data-view-root="graph" :data-layout-ready="layoutReady ? 'true' : 'false'" :data-node-count="nodes.length">
    <div class="graph-header">
      <div class="graph-title-row">
        <h1 class="view-title">关系图</h1>
        <UiBadge variant="info" class="tabular">{{ nodes.length }} 节点 / {{ visibleEdges.length }} 边</UiBadge>
        <UiTag v-if="useCanvas">Canvas 渲染</UiTag>
        <UiTag v-else>SVG 渲染</UiTag>
        <UiTag v-if="truncated" variant="warn" data-testid="graph-truncated">已截断，建议加筛选</UiTag>
      </div>
      <div class="graph-controls">
        <select v-model="moduleFilter" class="g-select" aria-label="按模块筛选" data-testid="graph-module-select" @change="loadModuleGraph">
          <option :value="null">全部模块</option>
          <option v-for="m in moduleOptions" :key="m.id" :value="m.id">{{ m.name }}</option>
        </select>
        <input v-model="focusInput" class="g-input" type="text" placeholder="焦点如 task:12" aria-label="焦点节点" data-testid="graph-focus-input" @keyup.enter="loadFocusNeighborhood" />
        <select v-model="focusDepth" class="g-select small" aria-label="邻域深度" data-testid="graph-depth-select" @change="() => focusInput.trim() && loadFocusNeighborhood()">
          <option :value="1">1 层</option>
          <option :value="2">2 层</option>
        </select>
        <UiButton size="sm" variant="secondary" data-testid="graph-focus-btn" @click="loadFocusNeighborhood">聚焦</UiButton>
        <UiButton size="sm" variant="ghost" data-testid="graph-reload-subgraph" @click="loadModuleGraph">全图子图</UiButton>
        <input v-model="nodeSearch" class="g-input" type="search" placeholder="定位节点标题" aria-label="定位节点" data-testid="graph-node-search" @keyup.enter="locateNode" />
        <UiButton size="sm" variant="secondary" data-testid="graph-fit-btn" @click="fitToView">适应窗口</UiButton>
        <UiButton size="sm" variant="secondary" data-testid="graph-relayout" @click="() => { initialFitDone = false; graphPositionCache.clear(); sendGraphToWorker('init', false); }">全部重新布局</UiButton>
      </div>
      <div class="graph-legend" aria-label="边类型图例">
        <label v-for="t in DEFAULT_EDGE_TYPES" :key="t" class="legend-item" :data-legend-type="t">
          <input type="checkbox" :checked="enabledTypes.has(t)" :data-testid="`legend-${t}`" @change="toggleType(t)" />
          <span class="legend-swatch" :class="`sw-${t}`" aria-hidden="true" />
          <span>{{ LINK_TYPE_LABELS[t] }}</span>
        </label>
      </div>
    </div>

    <div
      ref="stageWrapRef"
      class="graph-stage surface-card"
      data-testid="graph-stage"
      @wheel.prevent="onWheel"
      @pointerdown="onStagePointerDown"
    >
      <canvas
        v-if="useCanvas"
        ref="canvasRef"
        class="graph-canvas"
        data-testid="graph-canvas"
        @click="onCanvasClick"
        @mousemove="onCanvasMove"
        @mouseleave="hoverKey = null"
      />

      <svg class="graph-svg" :width="stageSize.w" :height="stageSize.h" data-testid="graph-svg" role="img" aria-label="关系网络图">
        <defs>
          <marker id="graph-arrow-depends" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" class="arrow-head" />
          </marker>
        </defs>
        <g :transform="`translate(${pan.x}, ${pan.y}) scale(${zoom})`">
          <g v-if="!useCanvas" class="edges-layer">
            <path
              v-for="e in svgEdges"
              :key="e.key"
              :d="e.d"
              :data-edge-type="e.type"
              :data-edge-key="e.key"
              class="graph-edge-path"
              :class="`edge-${e.type}`"
              :opacity="e.opacity"
            />
          </g>
          <g v-else class="overlay-labels">
            <template v-for="n in nodes" :key="`lbl-${n.key}`">
              <text
                v-if="n.key === hoverKey || n.key === selectedKey || n.key === activeFocus"
                :x="n.x"
                :y="n.y + 22"
                text-anchor="middle"
                class="node-label canvas-node-label"
                :data-canvas-label="n.key"
              >{{ shortTitle(n.title) }}</text>
            </template>
          </g>
          <g v-if="!useCanvas" class="nodes-layer">
            <g
              v-for="n in nodes"
              :key="n.key"
              class="graph-node"
              :data-node-key="n.key"
              :data-node-kind="n.kind"
              :opacity="nodeOpacity(n.key)"
              @mouseenter="hoverKey = n.key"
              @mouseleave="hoverKey = null"
              @pointerdown="onNodePointerDown($event, n)"
              @click="handleNodeClick($event, n)"
            >
              <rect v-if="n.kind === 'task'" :x="n.x - 9" :y="n.y - 9" width="18" height="18" rx="4" class="node-shape" :class="nodeShapeClass(n)" />
              <polygon v-else-if="n.kind === 'risk'" :points="`${n.x},${n.y - 11} ${n.x + 11},${n.y} ${n.x},${n.y + 11} ${n.x - 11},${n.y}`" class="node-shape" :class="nodeShapeClass(n)" />
              <circle v-else :cx="n.x" :cy="n.y" r="9" class="node-shape" :class="nodeShapeClass(n)" />
              <text v-if="showLabel(n)" :x="n.x" :y="n.y + 23" text-anchor="middle" class="node-label">{{ shortTitle(n.title) }}</text>
            </g>
          </g>
        </g>
      </svg>

      <svg class="graph-minimap surface-card" width="168" height="112" viewBox="0 0 168 112" data-testid="graph-minimap" aria-label="小地图" @click.stop="onMinimapClick">
        <rect x="0" y="0" width="168" height="112" class="minimap-bg" />
        <circle v-for="c in minimapModel.circles" :key="c.key" :cx="c.cx" :cy="c.cy" r="1.6" class="minimap-dot" />
        <rect :x="minimapViewport.x" :y="minimapViewport.y" :width="Math.min(168, minimapViewport.w)" :height="Math.min(112, minimapViewport.h)" class="minimap-viewport" />
      </svg>
    </div>
  </div>
</template>

<style scoped>
.graph-view { display: flex; flex-direction: column; padding: var(--space-4) var(--space-6); gap: var(--space-3); height: 100%; }
.graph-header { display: flex; flex-direction: column; gap: var(--space-2); }
.graph-title-row { display: flex; align-items: center; gap: var(--space-3); flex-wrap: wrap; }
.view-title { margin: 0; font-size: var(--fs-xl); color: var(--ink); font-weight: 600; }
.graph-controls { display: flex; align-items: center; gap: var(--space-2); flex-wrap: wrap; }
.g-select, .g-input { height: 30px; padding: 0 var(--space-2); border: 1px solid var(--line-strong); border-radius: var(--radius-sm); background-color: var(--surface); color: var(--text); font-size: var(--fs-xs); }
.g-select.small { width: 66px; }
.g-input { width: 150px; }
.graph-legend { display: flex; align-items: center; gap: var(--space-5); flex-wrap: wrap; }
.legend-item { display: inline-flex; align-items: center; gap: var(--space-2); font-size: var(--fs-xs); color: var(--secondary); cursor: pointer; }
.legend-swatch { display: inline-block; width: 22px; height: 0; border-top: 2px solid var(--secondary); }
.legend-swatch.sw-progress { border-top-style: dashed; }
.legend-swatch.sw-next { border-top: 3px solid var(--primary); }
.legend-swatch.sw-related { border-top: 1px solid var(--muted); }
.graph-stage { position: relative; overflow: hidden; flex: 1; min-height: 500px; cursor: grab; touch-action: none; background-color: var(--surface); }
.graph-stage:active { cursor: grabbing; }
.graph-canvas { position: absolute; inset: 0; width: 100%; height: 100%; z-index: 2; }
.graph-svg { position: absolute; inset: 0; width: 100%; height: 100%; z-index: 3; pointer-events: none; }
.graph-svg .nodes-layer, .graph-svg .graph-node { pointer-events: auto; }
.graph-svg:has(.graph-canvas) { pointer-events: none; }
.graph-canvas { z-index: 3; }
.graph-edge-path { fill: none; stroke: var(--secondary); stroke-width: 1.2; transition: opacity var(--motion-fast) var(--ease-standard); }
.graph-edge-path.edge-depends { stroke: var(--secondary); stroke-width: 1.4; }
.graph-edge-path.edge-next { stroke: var(--primary); stroke-width: 2.2; }
.graph-edge-path.edge-progress { stroke: var(--info); stroke-dasharray: 5 4; }
.graph-edge-path.edge-related { stroke: var(--muted); stroke-width: 1; }
.arrow-head { fill: var(--secondary); }
.graph-node { cursor: pointer; transition: opacity var(--motion-fast) var(--ease-standard); }
.node-shape { stroke: var(--surface); stroke-width: 1.5; }
.shape-task { fill: var(--primary); }
.shape-task-done { fill: var(--ok); }
.shape-risk-open { fill: var(--danger); }
.shape-risk-other { fill: var(--warn); }
.shape-agenda { fill: var(--info); }
.shape-agenda-done { fill: var(--ok); }
.node-label { font-size: 10px; fill: var(--text); paint-order: stroke; stroke: var(--surface); stroke-width: 3px; stroke-linejoin: round; pointer-events: none; }
.graph-minimap { position: absolute; right: 12px; bottom: 12px; z-index: 5; cursor: crosshair; }
.minimap-bg { fill: var(--surface); opacity: 0.92; }
.minimap-dot { fill: var(--primary); }
.minimap-viewport { fill: var(--accent-soft); fill-opacity: 0.35; stroke: var(--primary); stroke-width: 1.5; }
</style>
