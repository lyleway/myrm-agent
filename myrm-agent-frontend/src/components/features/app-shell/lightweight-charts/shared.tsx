/**
 * [INPUT] React 子元素配置与图表类型
 * [OUTPUT] 轻量 SVG 图表共享类型、标记组件、取值工具与 ResponsiveContainer
 * [POS] 零依赖图表实现内部共用模块，不依赖 recharts。
 */
import React from 'react';
import type { CSSProperties, ReactElement, ReactNode } from 'react';

export type Datum = Record<string, unknown>;
export type ValueGetter = string | ((datum: Datum, index: number) => unknown);
export type ScaleDomain = readonly [number | string, number | string];

export interface ChartProps {
  width?: number | string;
  height?: number | string;
  data?: readonly object[];
  cx?: string | number;
  cy?: string | number;
  outerRadius?: number | string;
  children?: ReactNode;
  margin?: Partial<Record<'top' | 'right' | 'bottom' | 'left', number>>;
  layout?: 'horizontal' | 'vertical';
  barCategoryGap?: number | string;
}

export interface SeriesProps {
  dataKey: ValueGetter;
  name?: string;
  fill?: string;
  stroke?: string;
  strokeWidth?: number;
  fillOpacity?: number;
  stackId?: string;
  type?: string;
  dot?: { r?: number } | boolean;
  activeDot?: { r?: number } | boolean;
  isAnimationActive?: boolean;
  children?: ReactNode;
  minPointSize?: number;
}

export interface AxisProps {
  dataKey?: ValueGetter;
  tick?: { fill?: string; fontSize?: number };
  tickFormatter?: (value: unknown) => string;
  domain?: ScaleDomain;
  hide?: boolean;
  stroke?: string;
  fontSize?: number;
  tickMargin?: number;
  minTickGap?: number;
  interval?: string;
  type?: 'number' | 'category';
  width?: number;
}

export interface TooltipProps {
  content?: ReactElement<Record<string, unknown>>;
  labelFormatter?: (label: unknown) => string;
  formatter?: (value: number, name?: string, datum?: Datum) => [string, string] | string;
  cursor?: { fill?: string; fillOpacity?: number };
}

export interface PieProps {
  data?: Datum[];
  dataKey?: ValueGetter;
  nameKey?: string;
  cx?: string | number;
  cy?: string | number;
  outerRadius?: number | string;
  innerRadius?: number | string;
  label?: (input: Record<string, unknown>) => string;
  labelLine?: boolean;
  isAnimationActive?: boolean;
  children?: ReactNode;
}

export interface RadarProps extends SeriesProps {
  fillOpacity?: number;
}

function marker(name: string): (props: Record<string, unknown>) => null {
  const Component = (_props: Record<string, unknown>): null => null;
  Component.displayName = name;
  return Component;
}

export const childrenOf = (children: ReactNode): ReactElement[] =>
  React.Children.toArray(children).filter((child): child is ReactElement => React.isValidElement(child));

export const findChild = <P,>(children: ReactNode, type: unknown): ReactElement<P> | undefined =>
  childrenOf(children).find((child) => child.type === type) as ReactElement<P> | undefined;

export const findAll = <P,>(children: ReactNode, type: unknown): ReactElement<P>[] =>
  childrenOf(children).filter((child) => child.type === type) as ReactElement<P>[];

export function valueOf(datum: Datum, key: ValueGetter | undefined, index: number): unknown {
  if (typeof key === 'function') {
    return key(datum, index);
  }
  return key ? datum[key] : undefined;
}

export function numeric(value: unknown): number | null {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

export function text(value: unknown): string {
  return value == null ? '' : String(value);
}

export function resolvePercent(value: string | number | undefined, total: number, fallback: number): number {
  if (typeof value === 'number') {
    return value;
  }
  if (typeof value === 'string' && value.endsWith('%')) {
    return (parseFloat(value) / 100) * total;
  }
  return fallback;
}

export function cssSize(value: number | string | undefined): CSSProperties['width'] {
  if (value === undefined) {
    return undefined;
  }
  return typeof value === 'number' ? `${value}px` : value;
}

export function plotSize(widthProp: number | string | undefined, heightProp: number | string | undefined, fallbackW: number, fallbackH: number) {
  return {
    W: typeof widthProp === 'number' ? widthProp : fallbackW,
    H: typeof heightProp === 'number' ? heightProp : fallbackH,
  };
}

export function tooltipLabel(tooltip: TooltipProps | undefined, label: unknown): string {
  return tooltip?.labelFormatter ? tooltip.labelFormatter(label) : text(label);
}

export function TooltipCard({ children, style }: { children: ReactNode; style?: CSSProperties }) {
  return (
    <div
      className="pointer-events-none absolute z-20 rounded-lg border border-border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-md"
      style={{ top: 8, right: 8, ...style }}
    >
      {children}
    </div>
  );
}

const Bar = marker('Bar');
const CartesianGrid = marker('CartesianGrid');
const Area = marker('Area');
const Line = marker('Line');
const Legend = marker('Legend');
const XAxis = marker('XAxis');
const YAxis = marker('YAxis');
const Pie = marker('Pie');
const PolarAngleAxis = marker('PolarAngleAxis');
const PolarGrid = marker('PolarGrid');
const Radar = marker('Radar');
const ReferenceLine = marker('ReferenceLine');
const Tooltip = marker('Tooltip');

const Cell = (props: { fill?: string; children?: ReactNode }): ReactElement => <>{props.children}</>;
Cell.displayName = 'Cell';

function ResponsiveContainer({
  children,
  width = '100%',
  height = '100%',
}: {
  children: ReactNode;
  width?: number | string;
  height?: number | string;
}) {
  const style: CSSProperties = { width: cssSize(width), height: cssSize(height), minHeight: 0 };
  const chart = childrenOf(children)[0];
  return (
    <div style={style} className="relative w-full">
      {chart ? React.cloneElement(chart as ReactElement<ChartProps>, { width: '100%', height: '100%' }) : children}
    </div>
  );
}
ResponsiveContainer.displayName = 'ResponsiveContainer';

export { Bar, CartesianGrid, Area, Line, Legend, XAxis, YAxis, Pie, PolarAngleAxis, PolarGrid, Radar, ReferenceLine, Tooltip, Cell, ResponsiveContainer };
