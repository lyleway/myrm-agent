/**
 * [INPUT]
 * lucide-react::Bot 与静态精选图标表 (POS: 内置头像可用的精选题标)
 *
 * [OUTPUT]
 * findLucideIcon: 按名称（kebab-case 或 PascalCase）解析图标组件，未知名称返回 null
 * resolveLucideIcon: 同 findLucideIcon，未知名称回退为 Bot
 *
 * [POS]
 * 智能体头像的 lucide: 名称走静态精选白名单，不引入 lucide-react/dynamic 的全量 2,000+ 碎片。
 * 未列入白名单的自定义图标按 avatarUtils 的其它格式（icon/emoji/图片/首字母）表达。
 */

import type { ComponentType } from 'react';
import {
  Bot,
  Brain,
  Calculator,
  CheckSquare,
  ClipboardCheck,
  Code2,
  Database,
  FileSpreadsheet,
  Heart,
  Headphones,
  Layers,
  Layout,
  LineChart,
  Microscope,
  Package,
  Palette,
  PenTool,
  Rocket,
  ShoppingBag,
  Sparkles,
  Stamp,
  Store,
  Sun,
  Terminal,
  TrendingUp,
  UserCheck,
  } from 'lucide-react';

type LucideComponent = ComponentType<{ size?: number; className?: string }>;

/** 去掉大小写与分隔符，让 CheckSquare、check-square、grid-2x2 落到同一个键。 */
const normalizeIconName = (name: string): string => name.toLowerCase().replace(/[^a-z0-9]/g, '');

/** 静态白名单：覆盖全部内置预置智能体头像与常用通用图标，其余走 fallback。 */
const CURATED_ICONS: Record<string, LucideComponent> = {
  bot: Bot,
  brain: Brain,
  calculator: Calculator,
  checksquare: CheckSquare,
  clipboardcheck: ClipboardCheck,
  code2: Code2,
  database: Database,
  filespreadsheet: FileSpreadsheet,
  heart: Heart,
  headphones: Headphones,
  layers: Layers,
  layout: Layout,
  linechart: LineChart,
  microscope: Microscope,
  package: Package,
  palette: Palette,
  pentool: PenTool,
  rocket: Rocket,
  shoppingbag: ShoppingBag,
  sparkles: Sparkles,
  stamp: Stamp,
  store: Store,
  sun: Sun,
  terminal: Terminal,
  trendingup: TrendingUp,
  usercheck: UserCheck,
};

export function findLucideIcon(iconName: string): LucideComponent | null {
  if (!iconName) {
    return null;
  }
  return CURATED_ICONS[normalizeIconName(iconName)] ?? null;
}

export function resolveLucideIcon(iconName: string): LucideComponent {
  return findLucideIcon(iconName) ?? Bot;
}
