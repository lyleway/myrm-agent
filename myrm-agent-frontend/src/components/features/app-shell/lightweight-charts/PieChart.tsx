/**
 * [INPUT] PieChart 子元素配置（Pie/Cell/Tooltip）
 * [OUTPUT] 零依赖 SVG 饼图（扇区、逐项颜色、标签与悬停 Tooltip）
 * [POS] recharts 轻量替代实现；调用方仍从 lazy-recharts 引入。
 */
import React, { useState } from 'react';
import { Cell, Pie, Tooltip, childrenOf, findChild, numeric, resolvePercent, text, valueOf, TooltipCard } from './shared';
import type { ChartProps, PieProps, TooltipProps } from './shared';
import { cssSize, plotSize } from './shared';



const PIE_FALLBACK = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#06b6d4', '#ec4899', '#84cc16'];

function describeArc(cx: number, cy: number, radius: number, startAngle: number, endAngle: number): string {
  const start = { x: cx + radius * Math.cos(startAngle), y: cy + radius * Math.sin(startAngle) };
  const end = { x: cx + radius * Math.cos(endAngle), y: cy + radius * Math.sin(endAngle) };
  const largeArc = endAngle - startAngle > Math.PI ? 1 : 0;
  return `M ${cx} ${cy} L ${start.x} ${start.y} A ${radius} ${radius} 0 ${largeArc} 1 ${end.x} ${end.y} Z`;
}

export function PieChart({ width, height, children }: ChartProps) {
  const { W, H } = plotSize(width, height, 300, 200);
  const pie = findChild<PieProps>(children, Pie);
  const tooltip = findChild<TooltipProps>(children, Tooltip);
  const [active, setActive] = useState<number | null>(null);
  const data = pie?.props.data ?? [];
  const values = data.map((datum, index) => numeric(valueOf(datum, pie?.props.dataKey, index)) ?? 0);
  const total = values.reduce((sum, value) => sum + value, 0);
  const cx = resolvePercent(pie?.props.cx, W, W / 2);
  const cy = resolvePercent(pie?.props.cy, H, H / 2);
  const outer = resolvePercent(pie?.props.outerRadius, Math.min(W, H), Math.min(W, H) * 0.35);
  const inner = resolvePercent(pie?.props.innerRadius, Math.min(W, H), 0);
  const cells = childrenOf(pie?.props.children ?? []).filter((child) => child.type === Cell);
  const nameKey = pie?.props.nameKey ?? 'name';
  let angle = -Math.PI / 2;
  const activeDatum = active === null ? null : data[active];
  const activeValue = active === null ? 0 : values[active];

  return (
    <div className="relative h-full w-full" style={{ width: cssSize(width), height: cssSize(height) }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: '100%', display: 'block' }}>
        {data.map((datum, index) => {
          const value = values[index];
          if (value <= 0 || total <= 0) {
            return null;
          }
          const sweep = (value / total) * Math.PI * 2;
          const endAngle = angle + sweep;
          const fill = (cells[index]?.props as { fill?: string } | undefined)?.fill ?? PIE_FALLBACK[index % PIE_FALLBACK.length];
          const mid = angle + sweep / 2;
          const labelRadius = outer + 14;
          const path = describeArc(cx, cy, outer, angle, endAngle);
          const label = pie?.props.label?.({ ...datum, [nameKey]: datum[nameKey], percent: value / total, value });
          angle = endAngle;
          return (
            <g key={index}>
              <path
                className="recharts-sector"
                d={path}
                fill={fill}
                stroke="var(--background)"
                strokeWidth={1}
                onMouseEnter={() => setActive(index)}
                onMouseLeave={() => setActive(null)}
              />
              {label ? (
                <text
                  x={cx + labelRadius * Math.cos(mid)}
                  y={cy + labelRadius * Math.sin(mid) + 3}
                  textAnchor={Math.cos(mid) >= 0 ? 'start' : 'end'}
                  fontSize={10}
                  fill="var(--muted-foreground)"
                >
                  {label}
                </text>
              ) : null}
            </g>
          );
        })}
        {inner > 0 ? <circle cx={cx} cy={cy} r={inner} fill="var(--background)" /> : null}
      </svg>
      {activeDatum && tooltip && active !== null ? (
        <TooltipCard>
          <p className="font-medium">{text(activeDatum[nameKey])}</p>
          <p className="text-muted-foreground">
            {tooltip.props.formatter ? tooltip.props.formatter(activeValue, text(activeDatum[nameKey]), activeDatum) : `${activeValue.toLocaleString()} · ${((activeValue / Math.max(total, 1)) * 100).toFixed(0)}%`}
          </p>
        </TooltipCard>
      ) : null}
    </div>
  );
}
PieChart.displayName = 'PieChart';

