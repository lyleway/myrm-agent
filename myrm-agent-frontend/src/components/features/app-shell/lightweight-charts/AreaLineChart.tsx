/**
 * [INPUT] AreaChart/LineChart 子元素配置（Area/Line/坐标轴/网格/Tooltip/Legend/渐变 defs）
 * [OUTPUT] 零依赖 SVG 面积图与折线图（多系列、堆叠、defs 渐变、图例与悬停 Tooltip）
 * [POS] recharts 轻量替代实现；调用方仍从 lazy-recharts 引入。
 */
import React, { useMemo, useState } from 'react';
import type { CSSProperties, ReactElement, ReactNode } from 'react';
import { Area, CartesianGrid, Legend, Line, Tooltip, XAxis, YAxis, childrenOf, findChild, findAll, numeric, plotSize, text, tooltipLabel, valueOf, TooltipCard } from './shared';
import type { ChartProps, SeriesProps, AxisProps, TooltipProps, Datum } from './shared';
import { cssSize } from './shared';

interface PlotSeries {
  kind: 'area' | 'line';
  props: SeriesProps;
  points: Array<{ x: number; y: number; value: number | null; datum: Datum }>;
}

function buildPlotSeries(
  seriesEls: ReactElement<SeriesProps>[],
  kind: 'area' | 'line',
  data: Datum[],
  x: (index: number) => number,
  y: (value: number) => number,
  baseline: number,
): PlotSeries[] {
  const stacks = new Map<string, number[]>();
  return seriesEls.map((element) => {
    const props = element.props;
    const rawValues = data.map((datum, index) => numeric(valueOf(datum, props.dataKey, index)));
    const stackKey = props.stackId;
    const values = rawValues.map((value, index) => {
      if (value === null) {
        return null;
      }
      if (kind === 'area' && stackKey) {
        const stack = stacks.get(stackKey) ?? new Array(data.length).fill(0);
        stack[index] += value;
        stacks.set(stackKey, stack);
        return stack[index];
      }
      return value;
    });
    return {
      kind,
      props,
      points: values.map((value, index) => ({
        x: x(index),
        y: value === null ? baseline : y(value),
        value,
        datum: data[index],
      })),
    };
  });
}

function seriesPath(points: Array<{ x: number; y: number }>, closeTo: number | null): string {
  if (points.length === 0) {
    return '';
  }
  const line = points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)},${point.y.toFixed(1)}`).join(' ');
  return closeTo === null ? line : `${line} L${points[points.length - 1].x.toFixed(1)},${closeTo} L${points[0].x.toFixed(1)},${closeTo} Z`;
}

function AreaOrLineChart({
  kind,
  width,
  height,
  data: rawData = [],
  children,
  margin = {},
}: ChartProps & { kind: 'area' | 'line' }) {
  const data = rawData as Datum[];
  const { W, H } = plotSize(width, height, 600, kind === 'line' ? 240 : 220);
  const seriesEls = findAll<SeriesProps>(children, kind === 'area' ? Area : Line);
  const xAxis = findChild<AxisProps>(children, XAxis);
  const yAxis = findChild<AxisProps>(children, YAxis);
  const grid = findChild<{ strokeDasharray?: string; stroke?: string; strokeOpacity?: number; vertical?: boolean }>(children, CartesianGrid);
  const tooltip = findChild<TooltipProps>(children, Tooltip);
  const legend = findChild<{ wrapperStyle?: CSSProperties; iconType?: string }>(children, Legend);
  const left = (margin.left ?? 8) + 34;
  const right = margin.right ?? 10;
  const top = (margin.top ?? 8) + 6;
  const bottom = (margin.bottom ?? 0) + 24;
  const plotW = Math.max(W - left - right, 1);
  const plotH = Math.max(H - top - bottom, 1);
  const allValues = seriesEls.flatMap((el) => data.map((datum, i) => numeric(valueOf(datum, el.props.dataKey, i)) ?? 0));
  const domain = yAxis?.props.domain;
  const maxValue = typeof domain?.[1] === 'number' ? domain[1] : Math.max(...allValues, 1);
  const minValue = typeof domain?.[0] === 'number' ? domain[0] : 0;
  const x = (index: number) => left + (data.length <= 1 ? plotW / 2 : (index / (data.length - 1)) * plotW);
  const y = (value: number) => top + plotH - ((value - minValue) / Math.max(maxValue - minValue, 1)) * plotH;
  const series = useMemo(
    () => buildPlotSeries(seriesEls, kind, data, x, y, top + plotH),
    // Geometry is recomputed each render from current props; this keeps memo dependencies explicit.
    [seriesEls, kind, data, x, y, top, plotH],
  );
  const [active, setActive] = useState<number | null>(null);
  const activeDatum = active === null ? null : data[active];
  const defs = childrenOf(children).filter((child) => typeof child.type === 'string');
  const tickStep = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(plotW / 56))));
  const yTicks = 4;

  return (
    <div className="relative h-full w-full" style={{ width: cssSize(width), height: cssSize(height) }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: '100%', display: 'block' }}>
        {defs}
        {grid
          ? Array.from({ length: yTicks + 1 }, (_, i) => {
              const lineY = top + (i / yTicks) * plotH;
              return (
                <line
                  key={`h-${i}`}
                  x1={left}
                  x2={left + plotW}
                  y1={lineY}
                  y2={lineY}
                  stroke={grid.props.stroke ?? 'var(--border)'}
                  strokeDasharray={grid.props.strokeDasharray}
                  opacity={grid.props.strokeOpacity ?? 0.6}
                />
              );
            })
          : null}
        {grid && grid.props.vertical !== false
          ? Array.from({ length: yTicks + 1 }, (_, i) => (
              <line key={`v-${i}`} x1={left + (i / yTicks) * plotW} x2={left + (i / yTicks) * plotW} y1={top} y2={top + plotH} stroke={grid.props.stroke ?? 'var(--border)'} opacity={grid.props.strokeOpacity ?? 0.4} />
            ))
          : null}
        {series.map((item, index) =>
          kind === 'area' ? (
            <path
              key={index}
              d={seriesPath(item.points, top + plotH)}
              fill={item.props.fill ?? item.props.stroke ?? 'var(--primary)'}
              fillOpacity={item.props.fillOpacity ?? 0.2}
              stroke={item.props.stroke ?? 'var(--primary)'}
              strokeWidth={item.props.strokeWidth ?? 1}
            />
          ) : (
            <g key={index}>
              <path d={seriesPath(item.points, null)} fill="none" stroke={item.props.stroke ?? 'var(--primary)'} strokeWidth={item.props.strokeWidth ?? 1.5} />
              {item.points.map((point, pointIndex) =>
                point.value === null ? null : (
                  <circle
                    key={pointIndex}
                    cx={point.x}
                    cy={point.y}
                    r={active === pointIndex ? (typeof item.props.activeDot === 'object' ? item.props.activeDot.r ?? 5 : 5) : typeof item.props.dot === 'object' ? item.props.dot.r ?? 3 : 3}
                    fill={item.props.stroke ?? 'var(--primary)'}
                  />
                ),
              )}
            </g>
          ),
        )}
        {xAxis && !xAxis.props.hide
          ? data.map((datum, index) => {
              if (index % tickStep !== 0 && index !== data.length - 1) {
                return null;
              }
              const raw = valueOf(datum, xAxis.props.dataKey, index);
              return (
                <text key={index} x={x(index)} y={H - 5} textAnchor="middle" fontSize={xAxis.props.tick?.fontSize ?? xAxis.props.fontSize ?? 10} fill={xAxis.props.tick?.fill ?? 'var(--muted-foreground)'}>
                  {xAxis.props.tickFormatter ? xAxis.props.tickFormatter(raw) : text(raw)}
                </text>
              );
            })
          : null}
        {yAxis && !yAxis.props.hide
          ? Array.from({ length: yTicks + 1 }, (_, i) => {
              const value = minValue + (i / yTicks) * (maxValue - minValue);
              return (
                <text key={i} x={left - 6} y={y(value) + 3} textAnchor="end" fontSize={yAxis.props.tick?.fontSize ?? yAxis.props.fontSize ?? 10} fill={yAxis.props.tick?.fill ?? 'var(--muted-foreground)'}>
                  {yAxis.props.tickFormatter ? yAxis.props.tickFormatter(value) : text(Math.round(value))}
                </text>
              );
            })
          : null}
        {data.length > 0 ? (
          <rect
            x={left}
            y={top}
            width={plotW}
            height={plotH}
            fill="transparent"
            onMouseMove={(event) => {
              const box = event.currentTarget.ownerSVGElement?.getBoundingClientRect();
              if (!box) {
                return;
              }
              const relative = Math.min(Math.max((event.clientX - box.left - left) / plotW, 0), 1);
              setActive(Math.round(relative * (data.length - 1)));
            }}
            onMouseLeave={() => setActive(null)}
          />
        ) : null}
      </svg>
      {legend && seriesEls.length > 0
        ? (() => {
            const style = legend.props.wrapperStyle;
            return (
              <div className="flex flex-wrap items-center justify-center gap-3 pt-1 text-[12px]" style={style}>
                {seriesEls.map((el, index) => (
                  <span key={index} className="inline-flex items-center gap-1.5">
                    <span className="inline-block h-2 w-2 rounded-full" style={{ backgroundColor: el.props.stroke ?? el.props.fill ?? 'var(--primary)' }} />
                    <span>{el.props.name ?? text(el.props.dataKey)}</span>
                  </span>
                ))}
              </div>
            );
          })()
        : null}
      {activeDatum && tooltip && active !== null ? (
        tooltip.props.content ? (
          React.cloneElement(tooltip.props.content, {
            active: true,
            payload: seriesEls.map((el, index) => ({
              payload: activeDatum,
              value: numeric(valueOf(activeDatum, el.props.dataKey, active)) ?? 0,
              name: el.props.name,
              color: el.props.stroke ?? el.props.fill,
              dataKey: el.props.dataKey,
              index: 0,
            })),
          })
        ) : (
          <TooltipCard style={{ backgroundColor: 'var(--popover)', borderColor: 'var(--border)' }}>
            <p className="font-medium">{tooltipLabel(tooltip.props, valueOf(activeDatum, xAxis?.props.dataKey, active))}</p>
            {seriesEls.map((el, index) => {
              const value = numeric(valueOf(activeDatum, el.props.dataKey, active)) ?? 0;
              const pair = tooltip.props.formatter?.(value, el.props.name ?? text(el.props.dataKey), activeDatum);
              return (
                <p key={index} className="text-muted-foreground">
                  {Array.isArray(pair) ? pair.join(' · ') : pair ?? `${el.props.name ?? text(el.props.dataKey)}: ${value.toLocaleString()}`}
                </p>
              );
            })}
          </TooltipCard>
        )
      ) : null}
    </div>
  );
}

export function AreaChart(props: ChartProps) {
  return <AreaOrLineChart {...props} kind="area" />;
}
AreaChart.displayName = 'AreaChart';

export function LineChart(props: ChartProps) {
  return <AreaOrLineChart {...props} kind="line" />;
}
LineChart.displayName = 'LineChart';

