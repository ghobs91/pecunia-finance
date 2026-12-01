import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight } from "lucide-react";
import * as echarts from "echarts/core";
import { SankeyChart } from "echarts/charts";
import { LegendComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { SankeyGraph, SankeyNode } from "@/lib/sankey";
import { CHART_COLORS } from "@/components/charts";
import { fmtMoney, fmtPct } from "@/lib/format";
import { cn } from "@/lib/utils";

echarts.use([SankeyChart, TooltipComponent, LegendComponent, CanvasRenderer]);

/**
 * Resolve a node's next level of detail. Returning `null` means the node is a
 * leaf — clicking it does nothing. Returning a graph re-roots the chart on the
 * clicked section and shows that breakdown.
 */
export type SankeyDrilldown = (node: SankeyNode) => SankeyGraph | null;

/**
 * One-sentence description of what the chart currently shows, for screen
 * readers: the visible root and its largest branches, with money and shares.
 */
function describeGraph(graph: SankeyGraph, focus: string | null): string {
  const rootNames = graph.nodes.filter((node) => (node.depth ?? 0) === 0).map((n) => n.name);
  const head = focus ? `${focus} breakdown` : rootNames.join(" and ") || "Sankey diagram";
  const shares = new Map(
    graph.nodes.filter((node) => node.share !== undefined).map((n) => [n.name, n.share!]),
  );
  const branches = [...graph.links]
    .sort((a, b) => b.value - a.value)
    .slice(0, 6)
    .map((link) => {
      const share = shares.get(link.target);
      return `${link.target} ${fmtMoney(link.value)}${share === undefined ? "" : ` (${fmtPct(share)})`}`;
    });
  const rest = graph.links.length - branches.length;
  if (branches.length === 0) return `${head}.`;
  return `${head}: ${branches.join(", ")}${rest > 0 ? `, and ${rest} more` : ""}.`;
}

/**
 * ECharts Sankey wrapper. Nodes/links are precomputed deterministically by
 * lib/sankey.ts — this component only renders.
 *
 * With a `drilldown` resolver, clicking a section focuses it: the chart shows
 * that section's subtree, a breadcrumb tracks where you are, and deeper levels
 * (e.g. category → merchants) are resolved by the caller.
 */
export function Sankey({
  graph,
  height = 380,
  drilldown,
  rootLabel = "All",
}: {
  graph: SankeyGraph;
  height?: number;
  drilldown?: SankeyDrilldown;
  rootLabel?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [trail, setTrail] = useState<{ name: string; graph: SankeyGraph }[]>([]);

  // New underlying data (period change, refetch) means the old focus is gone.
  useEffect(() => {
    setTrail([]);
  }, [graph]);

  const visibleGraph = trail.length > 0 ? trail[trail.length - 1].graph : graph;
  // Drill levels can add their own caveats (folded merchants, figures that
  // differ from the parent level). Only show those, not the parent's again.
  const drillCaveats =
    trail.length > 0
      ? visibleGraph.caveats.filter((caveat) => !graph.caveats.includes(caveat))
      : [];

  // Nodes worth a click: they either have children in this view or the caller
  // has a deeper breakdown keyed by the node.
  const focusedName = trail.length > 0 ? trail[trail.length - 1].name : null;

  // Resolve every drill before drawing, so a band only advertises a click
  // (hint, pointer, focus) when there really is a deeper breakdown behind it.
  // Synthetic categories such as "Mortgage interest & escrow" have no rows of
  // their own and must stay inert instead of promising a view they cannot show.
  const drillTargets = useMemo(() => {
    const targets = new Map<string, SankeyGraph>();
    if (!drilldown) return targets;
    for (const node of visibleGraph.nodes) {
      if (node.name === focusedName) continue;
      const next = drilldown(node);
      if (next && next.nodes.length > 0) targets.set(node.name, next);
    }
    return targets;
  }, [visibleGraph, drilldown, focusedName]);

  const drillable = useMemo(() => new Set(drillTargets.keys()), [drillTargets]);

  useEffect(() => {
    if (!ref.current) return;
    // A fresh instance per level: swapping a Sankey option on a live chart
    // under the pointer leaves ECharts' dispatcher holding a hovered element
    // whose layout is gone, and the next mouseout throws. Disposing with the
    // view drops that reference.
    const chart = echarts.init(ref.current);
    const foreground = getComputedStyle(document.documentElement)
      .getPropertyValue("--foreground")
      .trim();
    const labelColor = foreground ? `hsl(${foreground.replace(/\s+/g, ", ")})` : "#334155";
    const nodeColors: Record<string, string> = {};
    const depth0 = new Set(visibleGraph.nodes.filter((n) => n.depth === 0).map((n) => n.name));
    const depth1 = new Set(visibleGraph.nodes.filter((n) => n.depth === 1).map((n) => n.name));
    let i = 0;
    for (const name of depth0) {
      nodeColors[name] = "#0ea5e9"; // sources
      i++;
    }
    for (const name of depth1) {
      nodeColors[name] = CHART_COLORS[i % CHART_COLORS.length];
      i++;
    }
    // Explicit per-node colors from the builder win; fall back to depth colors.
    for (const node of visibleGraph.nodes) {
      if (node.color) nodeColors[node.name] = node.color;
    }
    // Consistent color for shared names.
    for (const name of Object.keys(nodeColors)) {
      if (depth0.has(name) && depth1.has(name)) nodeColors[name] = CHART_COLORS[0];
    }

    const shares: Record<string, number> = {};
    for (const node of visibleGraph.nodes) {
      if (node.share !== undefined) shares[node.name] = node.share;
    }

    const focusedName = trail.length > 0 ? trail[trail.length - 1].name : null;

    chart.setOption({
      tooltip: {
        trigger: "item",
        triggerOn: "mousemove",
        formatter: (params: {
          dataType?: string;
          data?: { name?: string; value?: number; source?: string; target?: string };
        }) => {
          const d = params.data ?? {};
          if (params.dataType === "edge") {
            return `${d.source ?? ""} → ${d.target ?? ""}<br/><b>${fmtMoney(d.value)}</b>`;
          }
          const share = d.name ? shares[d.name] : undefined;
          const shareOf = visibleGraph.shareOf ?? "total";
          const pct =
            share === undefined ? "" : `<br/>${fmtPct(share)} of ${shareOf}`;
          const hint =
            d.name && d.name !== focusedName && drillable.has(d.name)
              ? '<br/><span style="opacity:0.65">Click to break this down</span>'
              : "";
          return `${d.name ?? ""}<br/><b>${fmtMoney(d.value)}</b>${pct}${hint}`;
        },
      },
      series: [
        {
          type: "sankey",
          data: visibleGraph.nodes.map((n) => ({
            name: n.name,
            value: n.value,
            depth: n.depth,
            itemStyle: { color: nodeColors[n.name], borderColor: "transparent" },
          })),
          links: visibleGraph.links,
          emphasis: { focus: "adjacency" },
          lineStyle: { color: "gradient", curveness: 0.5, opacity: 0.35 },
          label: {
            fontSize: 11,
            color: labelColor,
            // "Spending 55%" — the band height already encodes it, the number
            // makes it readable without measuring pixels.
            formatter: (params: { name?: string }) => {
              const name = params.name ?? "";
              const share = shares[name];
              return share === undefined ? name : `${name}  ${fmtPct(share)}`;
            },
          },
          nodeWidth: 14,
          nodeGap: 10,
          draggable: true,
        },
      ],
    });
    const onClick = (params: { dataType?: string; name?: string }) => {
      if (params.dataType !== "node" || !params.name) return;
      // Clicking the band we are already focused on is not a drill-down.
      if (focusedName === params.name) return;
      const next = drillTargets.get(params.name);
      if (!next) return;
      setTrail((prev) => [...prev, { name: params.name as string, graph: next }]);
    };
    chart.on("click", onClick);
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [visibleGraph, height, drillable, trail, drillTargets]);

  return (
    <div>
      {drilldown ? (
        <nav
          aria-label="Sankey breakdown path"
          className="mb-1 flex flex-wrap items-center gap-1 text-xs"
        >
          <button
            type="button"
            className={cn(
              "rounded px-1.5 py-0.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
              trail.length === 0 && "font-medium text-foreground",
            )}
            aria-current={trail.length === 0 ? "page" : undefined}
            onClick={() => setTrail([])}
          >
            {rootLabel}
          </button>
          {trail.map((step, index) => {
            const isCurrent = index === trail.length - 1;
            return (
              <span key={`${step.name}-${index}`} className="flex items-center gap-1">
                <ChevronRight className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                <button
                  type="button"
                  aria-current={isCurrent ? "page" : undefined}
                  className={cn(
                    "rounded px-1.5 py-0.5 transition-colors",
                    isCurrent
                      ? "font-medium text-foreground"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                  )}
                  onClick={() => setTrail((prev) => prev.slice(0, index + 1))}
                >
                  {step.name}
                </button>
              </span>
            );
          })}
          {trail.length === 0 ? (
            <span className="ms-auto text-2xs text-muted-foreground">
              Click a section to break it down
            </span>
          ) : null}
        </nav>
      ) : null}
      <div
        ref={ref}
        role="img"
        aria-label={describeGraph(
          visibleGraph,
          trail.length > 0 ? trail[trail.length - 1].name : null,
        )}
        style={{ width: "100%", height }}
      />
      {drillCaveats.length > 0 ? (
        <ul className="mt-2 space-y-1 text-2xs leading-relaxed text-muted-foreground">
          {drillCaveats.map((caveat) => (
            <li key={caveat}>{caveat}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
