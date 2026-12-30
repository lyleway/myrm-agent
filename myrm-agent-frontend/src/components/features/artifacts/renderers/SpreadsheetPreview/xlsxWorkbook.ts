/**
 * [INPUT]
 * - xlsx::read / utils::decode_range / utils::sheet_to_json (POS: XLSX 工作簿目录与目标工作表解析)
 *
 * [OUTPUT]
 * - readWorkbookCatalog: 只读工作表目录（不解析任何表的数据）
 * - readSheetPreview: 只解析指定工作表、受行/列/单元格上限约束的预览数据
 *
 * [POS]
 * 把“整本工作簿一次读完再转 JSON 截断”拆成目录读取与单表有界解析：
 * 目录阶段用 bookSheets 只取 SheetNames；点哪张表才用 sheets 只解析那张表，并以 sheetRows 限制解析行数。
 * 返回单元格总数有硬上限（行 × 列），超出只给前若干行/列并标 truncated；截断靠多解析一行实测，不读取 !fullref。
 */
import * as XLSX from 'xlsx';

export const MAX_XLSX_ROWS = 10_000;
export const MAX_XLSX_COLUMNS = 200;
export const MAX_XLSX_CELLS = 250_000;

export interface SheetPreviewResult {
  headers: string[];
  rows: string[][];
  truncated: boolean;
}

function clampRowBudget(requested: number): number {
  if (!Number.isFinite(requested) || requested <= 0) {
    return MAX_XLSX_ROWS;
  }
  return Math.min(Math.floor(requested), MAX_XLSX_ROWS);
}

/** 只读工作簿目录：bookSheets 不解析工作表内容，返回全部工作表名。 */
export function readWorkbookCatalog(buffer: ArrayBuffer): string[] {
  const workbook = XLSX.read(new Uint8Array(buffer), { type: 'array', bookSheets: true });
  return workbook.SheetNames;
}

/** 只解析指定工作表：sheetRows 先限行，range 再限列并约束返回单元格总数。 */
export function readSheetPreview(buffer: ArrayBuffer, sheetName: string, requestedRows: number): SheetPreviewResult {
  const maxRows = clampRowBudget(requestedRows);
  // 多读两行（表头 + maxRows 数据行 + 1 行探测）识别“后面还有数据”，只读当前表。
  const workbook = XLSX.read(new Uint8Array(buffer), {
    type: 'array',
    sheets: [sheetName],
    sheetRows: maxRows + 2,
  });
  const sheet = workbook.Sheets[sheetName];
  if (!sheet) {
    throw new Error(`Sheet not found: ${sheetName}`);
  }
  if (!sheet['!ref']) {
    return { headers: [], rows: [], truncated: false };
  }

  const parsedRange = XLSX.utils.decode_range(sheet['!ref']);
  const parsedRowCount = parsedRange.e.r - parsedRange.s.r + 1;
  const parsedDataRows = Math.max(0, parsedRowCount - 1);
  const totalColumns = parsedRange.e.c - parsedRange.s.c + 1;
  const columns = Math.max(1, Math.min(totalColumns, MAX_XLSX_COLUMNS));

  // 含表头行在内的总单元格不超过 MAX_XLSX_CELLS；宽表按列数自动收紧可返回的行数。
  const maxRowsForCells = Math.max(1, Math.floor(MAX_XLSX_CELLS / columns) - 1);
  const rowBudget = Math.min(maxRows, maxRowsForCells);
  const extractionRows = Math.min(parsedRowCount, rowBudget + 1);
  const cappedRange = {
    s: { r: parsedRange.s.r, c: parsedRange.s.c },
    e: { r: parsedRange.s.r + extractionRows - 1, c: parsedRange.s.c + columns - 1 },
  };
  const json = XLSX.utils.sheet_to_json<string[]>(sheet, {
    header: 1,
    defval: '',
    range: cappedRange,
  }) as string[][];
  const headers = json[0]?.map(String) ?? [];
  const dataRows = json.slice(1);
  const rows = dataRows.slice(0, rowBudget).map((row) => row.map(String));

  // 截断靠实测解析出的数据行是否超出本次行预算，不把任何范围尺寸当成“非空行数”。
  const truncatedByRows = parsedDataRows > rowBudget;
  const truncatedByColumns = totalColumns > columns;
  return {
    headers,
    rows,
    truncated: truncatedByRows || truncatedByColumns,
  };
}
