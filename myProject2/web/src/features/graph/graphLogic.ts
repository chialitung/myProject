import type { GraphEdgeData, GraphNodeData } from '../../api/modules';

export interface PositionedGraphNode extends GraphNodeData {
  x: number;
  y: number;
}

export const DEFAULT_EDGE_TYPES = ['depends', 'next', 'progress', 'related'] as const;

export function filterEdgesByTypes<T extends { type: string }>(edges: T[], enabledTypes: ReadonlySet<string>): T[] {
  return edges.filter((e) => enabledTypes.has(e.type));
}

export function computeNeighborSet(
  hoverKey: string | null,
  visibleEdges: ReadonlyArray<{ from?: string; to?: string; source?: string; target?: string }>,
): Set<string> | null {
  if (!hoverKey) return null;
  const set = new Set<string>([hoverKey]);
  for (const e of visibleEdges) {
    const from = e.from ?? e.source ?? '';
    const to = e.to ?? e.target ?? '';
    if (from === hoverKey) set.add(to);
    if (to === hoverKey) set.add(from);
  }
  return set;
}

export function filterGraphData(
  nodes: GraphNodeData[],
  edges: GraphEdgeData[],
  enabledTypes: ReadonlySet<string>,
): { nodes: GraphNodeData[]; edges: GraphEdgeData[] } {
  const visibleEdges = filterEdgesByTypes(edges, enabledTypes);
  return { nodes, edges: visibleEdges };
}

export function useCanvasRenderer(nodeCount: number): boolean {
  return nodeCount > 400;
}

export const graphPositionCache = new Map<string, { x: number; y: number }>();
