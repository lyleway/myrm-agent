/**
 * [INPUT] BarChart 子元素配置（Bar/XAxis/YAxis/Tooltip/Cell）
 * [OUTPUT] 零依赖 SVG 柱状图（横向与纵向 layout、逐柱颜色、悬停 Tooltip）
 * [POS] recharts 轻量替代实现；调用方仍从 lazy-recharts 引入。
 */
import React, { useState } from 'react';
import { Bar, Cell, Tooltip, XAxis, YAxis, childrenOf, findAll, findChild, numeric, plotSize, text, valueOf, tooltipLabel, TooltipCard } from './shared';
import type { ChartProps, SeriesProps, AxisProps, TooltipProps, Datum } from './shared';
import { cssSize } from './shared';


export function BarChart({
  width,
  height,
  data: rawData = [],
  children,
  margin = {},
  layout = 'horizontal',
}: ChartProps) {
  const data = rawData as Datum[];
  const { W, H } = plotSize(width, height, 600, 200);
  const bars = findAll<SeriesProps>(children, Bar);
  const xAxis = findChild<AxisProps>(children, XAxis);
  const yAxis = findChild<AxisProps>(children, YAxis);
  const tooltip = findChild<TooltipProps>(children, Tooltip);
  const [active, setActive] = useState<number | null>(null);
  const vertical = layout === 'vertical';
  const left = (margin.left ?? 8) + (vertical ? (yAxis?.props.width ?? 55) : yAxis && !yAxis.props.hide ? 34 : 0);
  const right = (margin.right ?? 8) + 6;
  const top = margin.top ?? 8;
  const bottom = (margin.bottom ?? 4) + (xAxis ? 18 : 0);
  const plotW = Math.max(W - left - right, 1);
  const plotH = Math.max(H - top - bottom, 1);
  const barProps = bars.map((bar) => bar.props);
  const primary = barProps[0];
  const values = data.map((datum, index) => numeric(valueOf(datum, primary?.dataKey, index)) ?? 0);
  const domain = yAxis?.props.domain;
  const maxValue = vertical
    ? Math.max(...values, 1)
    : domain?.[1] === 'dataMax'
      ? Math.max(...values, 1)
      : typeof domain?.[1] === 'number'
        ? domain[1]
        : Math.max(...values, 1);
  const cells = primary ? childrenOf(primary.children).filter((child) => child.type === Cell) : [];
  const activeDatum = active === null ? null : data[active];
  const tooltipFormatter = tooltip?.props.formatter;
  const barFill = (datum: Datum, index: number): string =>
    (cells[index]?.props as { fill?: string } | undefined)?.fill ??
    (datum.fill as string | undefined) ??
    primary?.fill ??
    '#2563eb';
  const slot = vertical ? plotH / Math.max(data.length, 1) : plotW / Math.max(data.length, 1);
  const barThickness = Math.min(vertical ? 24 : 28, slot * 0.78);

  return (
    <div className="relative h-full w-full" style={{ width: cssSize(width), height: cssSize(height) }}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: '100%', height: '100%', display: 'block' }}
        onMouseLeave={() => setActive(null)}
      >
        {vertical
          ? values.map((value, index) => {
              const y = top + index * slot + (slot - barThickness) / 2;
              const barW = (value / maxValue) * plotW;
              return (
                <rect
                  key={index}
                  className="recharts-rectangle"
                  x={left}
                  y={y}
                  width={barW}
                  height={barThickness}
                  rx={2}
                  fill={barFill(data[index], index)}
                  onMouseEnter={() => setActive(index)}
                />
              );
            })
          : values.map((value, index) => {
              const x = left + index * slot + (slot - barThickness) / 2;
              const barH = Math.max((value / maxValue) * plotH, value === 0 && primary?.minPointSize ? primary.minPointSize : 0);
              return (
                <rect
                  key={index}
                  className="recharts-rectangle"
                  x={x}
                  y={top + plotH - barH}
                  width={barThickness}
                  height={barH}
                  rx={2}
                  fill={barFill(data[index], index)}
                  onMouseEnter={() => setActive(index)}
                />
              );
            })}
        {vertical && yAxis
          ? data.map((datum, index) => (
              <text
                key={index}
                x={left - 6}
                y={top + index * slot + slot / 2 + 3}
                textAnchor="end"
                fontSize={yAxis.props.tick?.fontSize ?? yAxis.props.fontSize ?? 10}
                fill={yAxis.props.tick?.fill ?? 'var(--muted-foreground)'}
              >
                {text(valueOf(datum, yAxis.props.dataKey, index))}
              </text>
            ))
          : null}
        {!vertical && xAxis && !xAxis.props.hide
          ? data.map((datum, index) => {
              const step = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(plotW / 42))));
              if (index % step !== 0 && index !== data.length - 1) {
                return null;
              }
              const raw = valueOf(datum, xAxis.props.dataKey, index);
              return (
                <text
                  key={index}
                  x={left + index * slot + slot / 2}
                  y={H - 4}
                  textAnchor="middle"
                  fontSize={xAxis.props.tick?.fontSize ?? 10}
                  fill={xAxis.props.tick?.fill ?? 'var(--muted-foreground)'}
                >
                  {xAxis.props.tickFormatter ? xAxis.props.tickFormatter(raw) : text(raw).slice(5)}
                </text>
              );
            })
          : null}
        {vertical && xAxis && !xAxis.props.hide
          ? [0, 0.5, 1].map((fraction, i) => (
              <text
                key={i}
                x={left + fraction * plotW}
                y={H - 4}
                textAnchor="middle"
                fontSize={xAxis.props.tick?.fontSize ?? 10}
                fill={xAxis.props.tick?.fill ?? 'var(--muted-foreground)'}
              >
                {Math.round(fraction * maxValue).toLocaleString()}
              </text>
            ))
          : null}
        {!vertical && yAxis && !yAxis.props.hide
          ? [0, 0.5, 1].map((fraction, i) => (
              <text
                key={i}
                x={left - 6}
                y={top + plotH - fraction * plotH + 3}
                textAnchor="end"
                fontSize={yAxis.props.tick?.fontSize ?? yAxis.props.fontSize ?? 10}
                fill={yAxis.props.tick?.fill ?? 'var(--muted-foreground)'}
              >
                {yAxis.props.tickFormatter ? yAxis.props.tickFormatter(fraction * maxValue) : text(Math.round(fraction * maxValue))}
              </text>
            ))
          : null}
      </svg>
      {activeDatum && tooltip ? (
        tooltip.props.content ? (
          React.cloneElement(tooltip.props.content, {
            active: true,
            payload: [{ payload: activeDatum, value: numeric(valueOf(activeDatum, primary?.dataKey, active ?? 0)) ?? 0 }],
          })
        ) : (
          <TooltipCard>
            <p className="font-medium">{tooltipLabel(tooltip.props, valueOf(activeDatum, xAxis?.props.dataKey, active ?? 0))}</p>
            {barProps.map((bar, barIndex) => {
              const value = numeric(valueOf(activeDatum, bar.dataKey, active ?? 0)) ?? 0;
              const pair = tooltipFormatter?.(value, bar.name ?? text(bar.dataKey), activeDatum);
              return (
                <p key={barIndex} className="text-muted-foreground">
                  {Array.isArray(pair) ? pair.join(' · ') : pair ?? `${bar.name ?? text(bar.dataKey)}: ${value.toLocaleString()}`}
                </p>
              );
            })}
          </TooltipCard>
        )
      ) : null}
    </div>
  );
}
BarChart.displayName = 'BarChart';
