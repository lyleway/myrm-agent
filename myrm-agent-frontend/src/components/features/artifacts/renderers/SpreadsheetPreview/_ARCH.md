# SpreadsheetPreview/

CSV 解析与虚拟化 DataGrid 表格预览。

| 文件                              | 职责                                                                                                                             |
| --------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `index.tsx`                       | 预览入口与布局；XLSX 走 Web Worker 按工作表取行（上限 10,000 行）                                                                 |
| `xlsx.worker.ts`                  | Worker 消息入口：只保留 ArrayBuffer，先读工作表目录，再按请求解析指定表（经 `xlsxWorkbook.ts`）                                  |
| `xlsxWorkbook.ts`                 | XLSX 有界读取：`bookSheets` 只读目录，`sheets`+`sheetRows` 只解析目标表，行/列/总单元格上限裁剪并标 `truncated`；稠密大表首次有界读取即可判定截断，起始行偏移/稀疏表在 `!fullref` 超出 `sheetRows` 时按需探测真实非空单元格，既不把膨胀空维度误报为截断也不漏报后续真实数据 |
| `CsvParser.ts`                    | CSV → 行列矩阵                                                                                                                   |
| `DataGrid.tsx`                    | 可滚动表格 UI                                                                                                                    |
| `columnLabel.ts`                  | 电子表格列字母（0 → A，25 → Z，26 → AA）：表头缺失时表格与引用到输入框的行用同一个名字称呼该列，不依赖翻译词                     |
| `columnWidths.ts`                 | 列宽：按表头与前 200 行内容量出每列宽度（中日韩宽字符按两倍计，夹在 72–320px），表头与每一行用同一组宽度，列才对得齐             |
| `SpreadsheetSelectionToolbar.tsx` | 选中一行后浮在表格底部的工具栏：把该行（含表头）设为聊天的限定目标，或复制为制表符分隔文本；按钮文案取自 `artifacts.spreadsheet` |
