import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force';

interface WNode extends SimulationNodeDatum {
  key: string;
  kind: string;
}

interface WLink extends SimulationLinkDatum<WNode> {
  type: string;
}

type WorkerRequest =
  | { type: 'init'; seq?: number; warm?: boolean; nodes: Array<{ key: string; kind: string; x?: number; y?: number }>; edges: Array<{ source?: string; target?: string; from?: string; to?: string; type: string; id?: number }> }
  | { type: 'update'; seq?: number; nodes: Array<{ key: string; kind: string; x?: number; y?: number }>; edges: Array<{ source?: string; target?: string; from?: string; to?: string; type: string; id?: number }> }
  | { type: 'pin'; key: string; x: number; y: number };

const ctx = self as unknown as {
  onmessage: ((ev: MessageEvent<WorkerRequest>) => void) | null;
  postMessage: (msg: unknown) => void;
};

let currentNodes: WNode[] = [];
let currentNodeByKey = new Map<string, WNode>();
let positionCache = new Map<string, { x: number; y: number }>();
let simulation: ReturnType<typeof forceSimulation<WNode>> | null = null;

function defaultPos(index: number): { x: number; y: number } {
  const angle = index * 2.39996323;
  const radius = 40 + 12 * Math.sqrt(index + 1) * 6;
  return { x: Math.cos(angle) * radius, y: Math.sin(angle) * radius };
}

function buildSimulation(linksInput: Array<{ source?: string; target?: string; from?: string; to?: string; type: string }>) {
  const links: WLink[] = linksInput
    .map((l) => ({ source: (l.source ?? l.from) as string, target: (l.target ?? l.to) as string, type: l.type }))
    .filter((l) => currentNodeByKey.has(String(l.source)) && currentNodeByKey.has(String(l.target)));

  simulation = forceSimulation<WNode>(currentNodes)
    .force('link', forceLink<WNode, WLink>(links).id((d) => d.key).distance(76).strength(0.3))
    .force('charge', forceManyBody().strength(-150).distanceMax(380).theta(1.2))
    .force('collide', forceCollide<WNode>().radius(20).iterations(1))
    .force('x', forceX<WNode>(0).strength(0.05))
    .force('y', forceY<WNode>(0).strength(0.05))
    .stop();
}

function runTicks(count: number, alpha: number) {
  if (!simulation) return;
  simulation.alpha(alpha);
  for (let i = 0; i < count; i += 1) simulation.tick();
  for (const n of currentNodes) {
    if (n.x !== undefined && n.y !== undefined) positionCache.set(n.key, { x: n.x, y: n.y });
  }
}

function postCoords(seq = 0) {
  const out = currentNodes.map((n) => ({ key: n.key, x: n.x ?? 0, y: n.y ?? 0 }));
  ctx.postMessage({ type: 'layout', seq, nodes: out });
}

ctx.onmessage = (ev) => {
  const msg = ev.data;
  if (msg.type === 'init') {
    positionCache = new Map();
    currentNodes = msg.nodes.map((n, i) => {
      const p = n.x !== undefined && n.y !== undefined ? { x: n.x, y: n.y } : defaultPos(i);
      return { key: n.key, kind: n.kind, x: p.x, y: p.y };
    });
    currentNodeByKey = new Map(currentNodes.map((n) => [n.key, n]));
    buildSimulation(msg.edges);
    runTicks(msg.warm ? 20 : 120, msg.warm ? 0.3 : 0.9);
    postCoords(msg.seq ?? 0);
    return;
  }
  if (msg.type === 'update') {
    let newIndex = currentNodes.length;
    const centroid = currentNodes.length
      ? {
          x: currentNodes.reduce((s, n) => s + (n.x ?? 0), 0) / currentNodes.length,
          y: currentNodes.reduce((s, n) => s + (n.y ?? 0), 0) / currentNodes.length,
        }
      : { x: 0, y: 0 };
    currentNodes = msg.nodes.map((n) => {
      const cached = positionCache.get(n.key);
      if (cached) return { key: n.key, kind: n.kind, x: cached.x, y: cached.y };
      if (n.x !== undefined && n.y !== undefined) return { key: n.key, kind: n.kind, x: n.x, y: n.y };
      const fallback = defaultPos(newIndex++);
      return { key: n.key, kind: n.kind, x: centroid.x + fallback.x * 0.35, y: centroid.y + fallback.y * 0.35 };
    });
    currentNodeByKey = new Map(currentNodes.map((n) => [n.key, n]));
    buildSimulation(msg.edges);
    runTicks(30, 0.35);
    postCoords(msg.seq ?? 0);
    return;
  }
  if (msg.type === 'pin') {
    const target = currentNodeByKey.get(msg.key);
    if (target) {
      target.x = msg.x;
      target.y = msg.y;
      target.fx = msg.x;
      target.fy = msg.y;
      runTicks(8, 0.2);
      target.fx = null;
      target.fy = null;
      positionCache.set(msg.key, { x: msg.x, y: msg.y });
      postCoords();
    }
  }
};
