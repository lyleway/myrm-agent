'use client';

/**
 * [INPUT]
 * @/services/memory/commandCenter::getMemoryGraph, MemoryCommandGraphResponse (POS: Frontend Personal Brain Command Center client)
 *
 * [OUTPUT]
 * MemoryKnowledgeGraph: Claim graph 2D force-directed visualization with relation coloring, search, legend, focus mode, and fullscreen.
 *
 * [POS]
 * 知识图谱可视化面板。以力导向 2D 图展示 Claim/Evidence 节点及 4 种语义关系，支持搜索过滤、关系类型筛选、节点聚焦、全屏模式与图例。
 */

import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import dynamic from '@/lib/dynamic';
import { useTranslations } from 'use-intl';
import { Maximize2, Minimize2, Search, X } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import {
  getMemoryGraph,
  type MemoryCommandGraphHubItem,
  type MemoryCommandGraphStats,
} from '@/services/memory/commandCenter';
import { GraphEmptyState, type GraphDiagnosisState } from './GraphEmptyState';
import { RankedHubSidebar } from './RankedHubSidebar';
import {
  type ForceGraphData,
  type ForceLink,
  type ForceNode,
  getLinkColor,
  getNodeColor,
  getNodeDisplayName,
  getNodeRadius,
  nodeId,
  toForceGraph,
} from './knowledgeGraphModel';
import { Legend, NodeDetail } from './KnowledgeGraphPanels';

const ForceGraph2D = dynamic(() => import('react-force-graph-2d'), { ssr: false });

const useCanvasLabelColor = () => {
  const [isDark, setIsDark] = useState(true);
  useEffect(() => {
    const update = () => setIsDark(document.documentElement.classList.contains('dark'));
    update();
    const mo = new MutationObserver(update);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    return () => mo.disconnect();
  }, []);
  return {
    fg: isDark ? 'rgba(251,251,248,0.9)' : 'rgba(10,10,10,0.85)',
    fgDim: isDark ? 'rgba(251,251,248,0.25)' : 'rgba(10,10,10,0.2)',
  };
};

interface MemoryKnowledgeGraphProps {
  className?: string;
  initialFocusNodeId?: string;
}

const MemoryKnowledgeGraph = memo<MemoryKnowledgeGraphProps>(({ className, initialFocusNodeId }) => {
  const t = useTranslations('memory');
  const themeColors = useCanvasLabelColor();
  const containerRef = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<ForceGraphData | null>(null);
  const [stats, setStats] = useState<MemoryCommandGraphStats | null>(null);
  const [rankedHubs, setRankedHubs] = useState<MemoryCommandGraphHubItem[]>([]);
  const [graphState, setGraphState] = useState<GraphDiagnosisState>('ready');
  const [hasGraph, setHasGraph] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dimensions, setDimensions] = useState({ width: 600, height: 400 });
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedNode, setSelectedNode] = useState<ForceNode | null>(null);
  const [hoveredNode, setHoveredNode] = useState<string | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [hiddenRelTypes, setHiddenRelTypes] = useState<Set<string>>(new Set());

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const resp = await getMemoryGraph(200, 0);
      setHasGraph(resp.has_graph);
      setStats(resp.stats);
      setRankedHubs(resp.ranked_hubs ?? []);
      setGraphState((resp.graph_state as GraphDiagnosisState) ?? (resp.has_graph ? 'ready' : 'storage_disabled'));
      if (resp.has_graph && resp.nodes.length > 0) {
        const fgData = toForceGraph(resp);
        setData(fgData);
        if (initialFocusNodeId) {
          const match = fgData.nodes.find(
            (n) => n.id === initialFocusNodeId || (n.properties?.id as string) === initialFocusNodeId,
          );
          if (match) {
            setSelectedNode(match);
          }
        }
      } else {
        setData(null);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unknown error');
    } finally {
      setLoading(false);
    }
  }, [initialFocusNodeId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!fullscreen) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setFullscreen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [fullscreen]);

  useEffect(() => {
    const container = fullscreen ? document.body : containerRef.current;
    if (!container) {
      return;
    }
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) {
        const fullW = entry.contentRect.width;
        // In dual-view (when ranked hubs exist and screen is wide enough), allocate canvas width
        const showSidebar = rankedHubs.length > 0 && fullW >= 768;
        const canvasW = showSidebar ? Math.max(300, fullW - 280) : fullW;
        setDimensions({
          width: canvasW,
          height: fullscreen ? window.innerHeight : Math.max(entry.contentRect.height, 460),
        });
      }
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, [fullscreen, rankedHubs.length]);

  const filteredData = useMemo<ForceGraphData | null>(() => {
    if (!data) {
      return null;
    }
    const q = searchQuery.toLowerCase().trim();
    const visibleNodes = q
      ? data.nodes.filter(
          (n) =>
            n.id.toLowerCase().includes(q) ||
            n.labels.some((l) => l.toLowerCase().includes(q)) ||
            getNodeDisplayName(n).toLowerCase().includes(q),
        )
      : data.nodes;
    const visibleIds = new Set(visibleNodes.map((n) => n.id));
    const visibleLinks = data.links.filter(
      (l) => !hiddenRelTypes.has(l.rel_type) && visibleIds.has(nodeId(l.source)) && visibleIds.has(nodeId(l.target)),
    );
    return { nodes: visibleNodes, links: visibleLinks };
  }, [data, searchQuery, hiddenRelTypes]);

  const neighbors = useMemo<Set<string>>(() => {
    if (!selectedNode || !data) {
      return new Set();
    }
    const set = new Set<string>();
    for (const l of data.links) {
      const src = nodeId(l.source);
      const tgt = nodeId(l.target);
      if (src === selectedNode.id) {
        set.add(tgt);
      }
      if (tgt === selectedNode.id) {
        set.add(src);
      }
    }
    return set;
  }, [selectedNode, data]);

  const nodeCanvasObject = useCallback(
    (node: unknown, ctx: CanvasRenderingContext2D, globalScale: number) => {
      const graphNode = node as ForceNode;
      const x = graphNode.x ?? 0;
      const y = graphNode.y ?? 0;
      const r = getNodeRadius(graphNode.labels);
      const color = getNodeColor(graphNode.labels);
      const isFocused = selectedNode?.id === graphNode.id;
      const isNeighbor = neighbors.has(graphNode.id);
      const isHovered = hoveredNode === graphNode.id;
      const dimmed = selectedNode && !isFocused && !isNeighbor;

      ctx.globalAlpha = dimmed ? 0.15 : 1;

      if (graphNode.labels.includes('Evidence')) {
        ctx.fillStyle = color;
        ctx.fillRect(x - r, y - r, r * 2, r * 2);
        if (isFocused || isHovered) {
          ctx.strokeStyle = isFocused ? '#fff' : '#e2e8f0';
          ctx.lineWidth = 1.5 / globalScale;
          ctx.strokeRect(x - r, y - r, r * 2, r * 2);
        }
      } else {
        ctx.beginPath();
        ctx.arc(x, y, r, 0, 2 * Math.PI);
        ctx.fillStyle = color;
        ctx.fill();
        if (isFocused || isHovered) {
          ctx.strokeStyle = isFocused ? '#fff' : '#e2e8f0';
          ctx.lineWidth = 1.5 / globalScale;
          ctx.stroke();
        }
      }

      if (globalScale > 1.8 || isFocused) {
        const label = getNodeDisplayName(graphNode);
        const fontSize = Math.min(12 / globalScale, 3.5);
        ctx.font = `${fontSize}px sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        ctx.fillStyle = dimmed ? themeColors.fgDim : themeColors.fg;
        ctx.fillText(label.slice(0, 24), x, y + r + 2);
      }
      ctx.globalAlpha = 1;
    },
    [selectedNode, neighbors, hoveredNode, themeColors],
  );

  const linkColor = useCallback(
    (link: unknown) => {
      const graphLink = link as ForceLink;
      const c = getLinkColor(graphLink.rel_type);
      if (!selectedNode) {
        return c;
      }
      const src = nodeId(graphLink.source);
      const tgt = nodeId(graphLink.target);
      if (src === selectedNode.id || tgt === selectedNode.id) {
        return c;
      }
      return 'rgba(100,100,100,0.08)';
    },
    [selectedNode],
  );

  const toggleRelType = useCallback((relType: string) => {
    setHiddenRelTypes((prev) => {
      const next = new Set(prev);
      if (next.has(relType)) {
        next.delete(relType);
      } else {
        next.add(relType);
      }
      return next;
    });
  }, []);

  if (loading) {
    return (
      <div
        className={cn(
          'flex items-center justify-center rounded-lg border border-dashed border-border/70 p-12',
          className,
        )}
      >
        <div className="h-5 w-5 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className={cn('rounded-lg border border-destructive/20 bg-destructive/5 p-4', className)}>
        <p className="text-sm text-destructive-text">{error}</p>
        <button type="button" onClick={load} className="mt-2 rounded-lg border border-border px-3 py-1.5 text-xs">
          {t('commandCenter.graph.retry')}
        </button>
      </div>
    );
  }

  if (!hasGraph || !data || data.nodes.length === 0 || graphState !== 'ready') {
    const effectiveState = !hasGraph ? 'storage_disabled' : graphState !== 'ready' ? graphState : 'empty_knowledge';
    return <GraphEmptyState state={effectiveState} onRetry={load} className={className} />;
  }

  const wrapperCls = fullscreen
    ? 'fixed inset-0 z-50 bg-background'
    : cn('relative rounded-lg border border-border/50 bg-accent/10 overflow-hidden', className);

  return (
    <div ref={containerRef} className={wrapperCls} style={fullscreen ? undefined : { minHeight: 400 }}>
      <div className="absolute left-3 top-3 z-10 flex items-center gap-2">
        <div className="flex items-center rounded-lg border border-border/60 bg-background/90 backdrop-blur-sm">
          <Search className="ml-2 h-3.5 w-3.5 text-muted-foreground" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t('commandCenter.graph.searchPlaceholder')}
            className="w-32 bg-transparent px-2 py-1.5 text-xs outline-none placeholder:text-muted-foreground/60 sm:w-44"
          />
          {searchQuery && (
            <button type="button" onClick={() => setSearchQuery('')} className="mr-1.5">
              <X className="h-3 w-3 text-muted-foreground" />
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => setFullscreen((v) => !v)}
          className="rounded-lg border border-border/60 bg-background/90 p-1.5 backdrop-blur-sm"
        >
          {fullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
        </button>
      </div>

      {stats && (
        <div className="absolute right-3 top-3 z-10 flex gap-3 rounded-lg border border-border/60 bg-background/90 px-3 py-1.5 text-[11px] text-muted-foreground backdrop-blur-sm">
          <span>{t('commandCenter.graph.nodeCount', { count: stats.node_count })}</span>
          <span>{t('commandCenter.graph.edgeCount', { count: stats.relationship_count })}</span>
        </div>
      )}

      {filteredData && (
        <div className="flex h-full w-full">
          <div className="relative flex-1 overflow-hidden">
            <ForceGraph2D
              graphData={filteredData}
              width={dimensions.width}
              height={dimensions.height}
              d3VelocityDecay={0.55}
              d3AlphaDecay={0.028}
              d3AlphaMin={0.001}
              warmupTicks={60}
              nodeCanvasObject={nodeCanvasObject}
              nodePointerAreaPaint={(node: unknown, color: string, ctx: CanvasRenderingContext2D) => {
                const graphNode = node as ForceNode;
                const r = getNodeRadius(graphNode.labels) + 2;
                ctx.fillStyle = color;
                ctx.beginPath();
                ctx.arc(graphNode.x ?? 0, graphNode.y ?? 0, r, 0, 2 * Math.PI);
                ctx.fill();
              }}
              linkColor={linkColor}
              linkWidth={(link: unknown) => {
                const graphLink = link as ForceLink;
                return selectedNode &&
                  (nodeId(graphLink.source) === selectedNode.id || nodeId(graphLink.target) === selectedNode.id)
                  ? 2
                  : 0.8;
              }}
              linkDirectionalArrowLength={3}
              linkDirectionalArrowRelPos={1}
              backgroundColor="rgba(0,0,0,0)"
              onNodeClick={(node: unknown) => {
                const graphNode = node as ForceNode;
                setSelectedNode((prev) => (prev?.id === graphNode.id ? null : graphNode));
              }}
              onNodeHover={(node: unknown) => setHoveredNode((node as ForceNode | null)?.id ?? null)}
              onBackgroundClick={() => setSelectedNode(null)}
            />
          </div>

          {rankedHubs.length > 0 && (
            <RankedHubSidebar
              hubs={rankedHubs}
              selectedHubId={selectedNode?.id}
              hoveredHubId={hoveredNode}
              onSelectHub={(hub) => {
                const match = data?.nodes.find((n) => n.id === hub.id);
                if (match) {
                  setSelectedNode((prev) => (prev?.id === match.id ? null : match));
                }
              }}
              onHoverHub={(hubId) => setHoveredNode(hubId)}
              className="hidden md:flex w-72 shrink-0 h-full border-l border-border/50"
            />
          )}
        </div>
      )}

      <Legend hiddenRelTypes={hiddenRelTypes} onToggle={toggleRelType} t={t} />

      {selectedNode && <NodeDetail node={selectedNode} data={data} onClose={() => setSelectedNode(null)} t={t} />}
    </div>
  );
});

MemoryKnowledgeGraph.displayName = 'MemoryKnowledgeGraph';

export default MemoryKnowledgeGraph;
