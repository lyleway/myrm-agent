/**
 * [INPUT] ./lightweight-charts/* 零依赖 SVG 图表实现
 * [OUTPUT] 与既有调用方兼容的图表导出集合（沿用原 lazy-recharts 路径）
 * [POS] 图表消费方统一入口；不再加载 recharts。
 */
export {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  PolarAngleAxis,
  PolarGrid,
  Radar,
  RadarChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from './lightweight-charts';
