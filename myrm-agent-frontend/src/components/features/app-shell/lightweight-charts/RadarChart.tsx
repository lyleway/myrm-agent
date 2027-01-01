/**
 * [INPUT] RadarChart 子元素配置（Radar/PolarGrid/PolarAngleAxis）
 * [OUTPUT] 零依赖 SVG 雷达图（网格、轴标签与数据多边形）
 * [POS] recharts 轻量替代实现；调用方仍从 lazy-recharts 引入。
 */
import React from 'react';
import { PolarAngleAxis, PolarGrid, Radar, findChild, numeric, plotSize, text, valueOf } from './shared';
import type { ChartProps, RadarProps, Datum } from './shared';
import { cssSize } from './shared';

const W0 = 220;
const H0 = 220;

export function RadarChart({ width, height, data: rawData = [], children }: ChartProps) {
  const data = rawData as Datum[];
  const { W, H } = plotSize(width, height, W0, H0);
  const radar = findChild<RadarProps>(children, Radar);
  const angleAxis = findChild<{ dataKey?: string; tick?: { fill?: string; fontSize?: number } }>(children, PolarAngleAxis);
  const grid = findChild<{ stroke?: string }>(children, PolarGrid);
  const cx = W / 2;
  const cy = H / 2;
  const outer = Math.min(W, H) * 0.36;
  const labels = data.map((datum) => text(valueOf(datum, angleAxis?.props.dataKey ?? 'label', 0)));
  const values = data.map((datum, index) => numeric(valueOf(datum, radar?.props.dataKey, index)) ?? 0);
  const maxValue = Math.max(...values, 100);
  const count = Math.max(data.length, 3);
  const angleOf = (index: number) => -Math.PI / 2 + (index / count) * Math.PI * 2;
  const point = (index: number, radius: number) => ({
    x: cx + radius * Math.cos(angleOf(index)),
    y: cy + radius * Math.sin(angleOf(index)),
  });
  const radarPoints = values.map((value, index) => point(index, (value / maxValue) * outer));
  return (
    <div className="relative h-full w-full" style={{ width: cssSize(width), height: cssSize(height) }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: '100%', display: 'block' }}>
        {[0.25, 0.5, 0.75, 1].map((ratio) => {
          const pts = Array.from({ length: count }, (_, index) => point(index, outer * ratio));
          return (
            <polygon
              key={ratio}
              points={pts.map((p) => `${p.x},${p.y}`).join(' ')}
              fill="none"
              stroke={grid?.props.stroke ?? 'var(--border)'}
              strokeWidth={1}
            />
          );
        })}
        {labels.map((label, index) => {
          const p = point(index, outer + 16);
          return (
            <text
              key={index}
              x={p.x}
              y={p.y + 4}
              textAnchor={Math.abs(p.x - cx) < 2 ? 'middle' : p.x > cx ? 'start' : 'end'}
              fontSize={angleAxis?.props.tick?.fontSize ?? 11}
              fill={angleAxis?.props.tick?.fill ?? 'var(--muted-foreground)'}
            >
              {label}
            </text>
          );
        })}
        <polygon
          points={radarPoints.map((p) => `${p.x},${p.y}`).join(' ')}
          fill={radar?.props.fill ?? 'var(--primary)'}
          fillOpacity={radar?.props.fillOpacity ?? 0.2}
          stroke={radar?.props.stroke ?? 'var(--primary)'}
          strokeWidth={radar?.props.strokeWidth ?? 2}
        />
      </svg>
    </div>
  );
}
