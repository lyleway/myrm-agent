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
 * 返回单元格总数有硬上限（行 × 列），超出只给前若干行/列并标 truncated；
 * 稠密大表在首次有界读取即可判定截断，稀疏表/起始行偏移表在 !fullref 超出 sheetRows 时按需探测真实非空单元格，
 * 既不把膨胀的空 <dimension> 误报为截断，也不漏报被 sheetRows 截掉的真实后续数据。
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

function isNonEmptyCell(cell: XLSX.CellObject | undefined): boolean {
  if (!cell || cell.t === 'z') {
    return false;
  }
  return cell.v !== undefined && cell.v !== null && cell.v !== '';
}

function hasPopulatedCell(sheet: XLSX.WorkSheet): boolean {
  for (const key of Object.keys(sheet)) {
    if (key.startsWith('!')) {
      continue;
    }
    if (isNonEmptyCell(sheet[key] as XLSX.CellObject | undefined)) {
      return true;
    }
  }
  return false;
}

function readSingleSheet(bytes: Uint8Array, sheetName: string, sheetRows: number): XLSX.WorkSheet {
  const workbook = XLSX.read(bytes, {
    type: 'array',
    sheets: [sheetName],
    sheetRows,
  });
  const sheet = workbook.Sheets[sheetName];
  if (!sheet) {
    throw new Error(`Sheet not found: ${sheetName}`);
  }
  return sheet;
}

/**
 * 仅在首次有界读取未触发行截断、但 !fullref 声明范围超出 sheetRows 时调用：
 * 用轻量 dense 模式只扫目标表的实际单元格（跳过公式/样式/空 stub），
 * 返回 sheetRows 之后是否存在至少一个真实非空单元格，区分“膨胀空维度”与“稀疏真实数据”。
 */
function findFirstPopulatedRowAtOrAfter(
  bytes: Uint8Array,
  sheetName: string,
  minRowIndex: number,
): number | null {
  const workbook = XLSX.read(bytes, {
    type: 'array',
    sheets: [sheetName],
    dense: true,
    cellFormula: false,
    cellHTML: false,
    cellNF: false,
    cellStyles: false,
    sheetStubs: false,
  });
  const denseSheet = workbook.Sheets[sheetName];
  const data = denseSheet?.['!data'] as Array<Array<XLSX.CellObject | undefined> | undefined> | undefined;
  if (!Array.isArray(data) || data.length <= minRowIndex) {
    return null;
  }
  for (let r = minRowIndex; r < data.length; r += 1) {
    const row = data[r];
    if (!row) {
      continue;
    }
    for (let c = 0; c < row.length; c += 1) {
      if (isNonEmptyCell(row[c])) {
        return r;
      }
    }
  }
  return null;
}

/** 只读工作簿目录：bookSheets 不解析工作表内容，返回全部工作表名。 */
export function readWorkbookCatalog(buffer: ArrayBuffer): string[] {
  const workbook = XLSX.read(new Uint8Array(buffer), { type: 'array', bookSheets: true });
  return workbook.SheetNames;
}

/** 只解析指定工作表：sheetRows 先限行，range 再限列并约束返回单元格总数。 */
export function readSheetPreview(buffer: ArrayBuffer, sheetName: string, requestedRows: number): SheetPreviewResult {
  const bytes = new Uint8Array(buffer);
  const maxRows = clampRowBudget(requestedRows);
  // 多读两行（表头 + maxRows 数据行 + 1 行探测）识别“后面还有数据”，只读当前表。
  let readRowLimit = maxRows + 2;
  let sheet = readSingleSheet(bytes, sheetName, readRowLimit);

  const fullRange = sheet['!fullref'] ? XLSX.utils.decode_range(sheet['!fullref']) : null;
  const initialHasCells = hasPopulatedCell(sheet);
  const effectiveStartRow =
    initialHasCells && sheet['!ref']
      ? XLSX.utils.decode_range(sheet['!ref']).s.r
      : (fullRange?.s.r ?? 0);
  // sheetRows 从第 1 行起算：若有效数据从更靠下的行开始且声明范围超出初始上限，把上限平移到真实起始行再有界读取一次。
  if (effectiveStartRow > 0 && fullRange && fullRange.e.r >= readRowLimit) {
    readRowLimit = effectiveStartRow + maxRows + 2;
    sheet = readSingleSheet(bytes, sheetName, readRowLimit);
  }

  // 若前 readRowLimit 行没有任何真实单元格，但 !fullref 声明后面还有行，探测首个真实数据行并从那里有界读取。
  if (!hasPopulatedCell(sheet)) {
    if (!fullRange || fullRange.e.r < readRowLimit) {
      return { headers: [], rows: [], truncated: false };
    }
    const firstLateRow = findFirstPopulatedRowAtOrAfter(bytes, sheetName, readRowLimit);
    if (firstLateRow === null) {
      return { headers: [], rows: [], truncated: false };
    }
    readRowLimit = firstLateRow + maxRows + 2;
    sheet = readSingleSheet(bytes, sheetName, readRowLimit);
    if (!hasPopulatedCell(sheet)) {
      return { headers: [], rows: [], truncated: false };
    }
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

  let truncatedByRows = parsedDataRows > rowBudget;
  // 稀疏表可能在 sheetRows 之前只有少量行、空隔多行后仍有真实数据；仅在 !fullref 超出上限时探测一次。
  if (!truncatedByRows && fullRange && fullRange.e.r >= readRowLimit) {
    truncatedByRows = findFirstPopulatedRowAtOrAfter(bytes, sheetName, readRowLimit) !== null;
  }
  const truncatedByColumns = totalColumns > columns;
  return {
    headers,
    rows,
    truncated: truncatedByRows || truncatedByColumns,
  };
}
