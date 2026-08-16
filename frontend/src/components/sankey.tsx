import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { SankeyChart } from "echarts/charts";
import { LegendComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { SankeyGraph } from "@/lib/sankey";
import { CHART_COLORS } from "@/components/charts";
import { fmtMoney } from "@/lib/format";

echarts.use([SankeyChart, TooltipComponent, LegendComponent, CanvasRenderer]);

/**
 * ECharts Sankey wrapper. Nodes/links are precomputed deterministically by
 * lib/sankey.ts — this component only renders.
 */
export function Sankey({ graph, height = 380 }: { graph: SankeyGraph; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    chartRef.current = chart;
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const nodeColors: Record<string, string> = {};
    const depth0 = new Set(graph.nodes.filter((n) => n.depth === 0).map((n) => n.name));
    const depth1 = new Set(graph.nodes.filter((n) => n.depth === 1).map((n) => n.name));
    let i = 0;
    for (const name of depth0) {
      nodeColors[name] = "#0ea5e9"; // sources
      i++;
    }
    for (const name of depth1) {
      nodeColors[name] = CHART_COLORS[i % CHART_COLORS.length];
      i++;
    }
    // Consistent color for shared names.
    for (const name of Object.keys(nodeColors)) {
      if (depth0.has(name) && depth1.has(name)) nodeColors[name] = CHART_COLORS[0];
    }

    chart.setOption({
      tooltip: {
        trigger: "item",
        triggerOn: "mousemove",
        formatter: (params: { dataType?: string; data?: { name?: string; value?: number; source?: string; target?: string } }) => {
          const d = params.data ?? {};
          if (params.dataType === "edge") {
            return `${d.source ?? ""} → ${d.target ?? ""}<br/><b>${fmtMoney(d.value)}</b>`;
          }
          return `${d.name ?? ""}<br/><b>${fmtMoney(d.value)}</b>`;
        },
      },
      series: [
        {
          type: "sankey",
          data: graph.nodes.map((n) => ({
            name: n.name,
            depth: n.depth,
            itemStyle: { color: nodeColors[n.name], borderColor: "transparent" },
          })),
          links: graph.links,
          emphasis: { focus: "adjacency" },
          lineStyle: { color: "gradient", curveness: 0.5, opacity: 0.35 },
          label: { fontSize: 11, color: "hsl(var(--foreground))" },
          nodeWidth: 14,
          nodeGap: 10,
          draggable: true,
        },
      ],
    });
  }, [graph, height]);

  return <div ref={ref} style={{ width: "100%", height }} />;
}
