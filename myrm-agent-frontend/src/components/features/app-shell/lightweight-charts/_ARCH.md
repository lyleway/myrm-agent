# lightweight-charts/

零依赖 SVG 图表实现，替代 recharts；`lazy-recharts.tsx` 保留原导出名供既有图表组件按需加载。

| 文件 | 职责 |
|------|------|
| `shared.tsx` | 尺寸测量、坐标/刻度、SVG 容器与颜色读取等共用原语 |
| `BarChart.tsx` | 柱状图（含堆叠、坐标轴与图例） |
| `AreaLineChart.tsx` | 折线与面积图 |
| `PieChart.tsx` | 饼图/环形图与 `Cell` 颜色 |
| `RadarChart.tsx` | 雷达图 |
| `index.ts` | 导出兼容 recharts 的组件与类型入口 |

## 依赖

- React 19（仅 SVG 元素，不引入第三方图表库）
