// @vitest-environment node
import * as XLSX from 'xlsx';
import { describe, expect, it } from 'vitest';
import {
  MAX_XLSX_CELLS,
  MAX_XLSX_COLUMNS,
  readSheetPreview,
  readWorkbookCatalog,
} from '../xlsxWorkbook';

function makeWorkbook(sheets: Record<string, string[][]>): ArrayBuffer {
  const workbook = XLSX.utils.book_new();
  for (const [name, rows] of Object.entries(sheets)) {
    XLSX.utils.book_append_sheet(workbook, XLSX.utils.aoa_to_sheet(rows), name);
  }
  return XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
}

describe('readWorkbookCatalog', () => {
  it('reads every sheet name without requiring a sheet preview', () => {
    const buffer = makeWorkbook({
      First: [['h'], ['one']],
      Second: [['h2'], ['two']],
    });
    expect(readWorkbookCatalog(buffer)).toEqual(['First', 'Second']);
  });
});

describe('readSheetPreview', () => {
  it('parses only the requested sheet and only up to the requested data rows', () => {
    const rows = [['Name', 'Value']];
    for (let i = 0; i < 5000; i += 1) {
      rows.push([`name-${i}`, String(i)]);
    }
    const buffer = makeWorkbook({ Big: rows, Other: [['other'], ['never']] });
    const preview = readSheetPreview(buffer, 'Big', 100);
    expect(preview.headers).toEqual(['Name', 'Value']);
    expect(preview.rows).toHaveLength(100);
    expect(preview.rows[0]).toEqual(['name-0', '0']);
    expect(preview.rows[99]).toEqual(['name-99', '99']);
    expect(preview.truncated).toBe(true);
  });

  it('does not mark a sheet truncated when its data rows fit the request', () => {
    const rows = [['Name', 'Value']];
    for (let i = 0; i < 100; i += 1) {
      rows.push([`name-${i}`, String(i)]);
    }
    const preview = readSheetPreview(makeWorkbook({ Exact: rows }), 'Exact', 100);
    expect(preview.rows).toHaveLength(100);
    expect(preview.truncated).toBe(false);
  });

  it('caps columns at MAX_XLSX_COLUMNS and marks the preview truncated', () => {
    const width = MAX_XLSX_COLUMNS + 5;
    const rows = [
      Array.from({ length: width }, (_, i) => `h${i}`),
      Array.from({ length: width }, (_, i) => `v${i}`),
    ];
    const preview = readSheetPreview(makeWorkbook({ Wide: rows }), 'Wide', 100);
    expect(preview.headers).toHaveLength(MAX_XLSX_COLUMNS);
    expect(preview.rows[0]).toHaveLength(MAX_XLSX_COLUMNS);
    expect(preview.headers[0]).toBe('h0');
    expect(preview.headers[MAX_XLSX_COLUMNS - 1]).toBe(`h${MAX_XLSX_COLUMNS - 1}`);
    expect(preview.truncated).toBe(true);
  });

  it('caps rows by the total cell budget for wide sheets', () => {
    const width = MAX_XLSX_COLUMNS;
    const totalRows = Math.floor(MAX_XLSX_CELLS / width) + 50;
    const rows: string[][] = [Array.from({ length: width }, (_, i) => `h${i}`)];
    for (let r = 1; r < totalRows; r += 1) {
      rows.push(Array.from({ length: width }, (_, c) => `${r}:${c}`));
    }
    const preview = readSheetPreview(makeWorkbook({ Wide: rows }), 'Wide', 10000);
    const expectedDataRows = Math.floor(MAX_XLSX_CELLS / width) - 1;
    expect(preview.rows).toHaveLength(expectedDataRows);
    expect((preview.rows.length + 1) * preview.headers.length).toBeLessThanOrEqual(MAX_XLSX_CELLS);
    expect(preview.truncated).toBe(true);
  });

  it('does not treat a bloated dimension range as extra non-empty rows', () => {
    const sheet = XLSX.utils.aoa_to_sheet([['h'], ['v']]);
    sheet['!ref'] = 'A1:A5001';
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, sheet, 'Sparse');
    const buffer = XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    const preview = readSheetPreview(buffer, 'Sparse', 100);
    expect(preview.headers).toEqual(['h']);
    expect(preview.rows).toEqual([['v']]);
    expect(preview.truncated).toBe(false);
  });

  it('marks a sparse sheet truncated when real data exists beyond the sheetRows cap', () => {
    const sheet = XLSX.utils.aoa_to_sheet([['h'], ['v']]);
    sheet['A50'] = { t: 's', v: 'later' };
    sheet['!ref'] = 'A1:A50';
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, sheet, 'SparseReal');
    const buffer = XLSX.write(workbook, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    const preview = readSheetPreview(buffer, 'SparseReal', 10);
    expect(preview.headers).toEqual(['h']);
    expect(preview.rows).toEqual([['v']]);
    expect(preview.truncated).toBe(true);
  });

  it('treats falsy real values (0 / false) beyond sheetRows as truncated while ignoring styled-empty cells', () => {
    const zeroSheet = XLSX.utils.aoa_to_sheet([['h'], ['v']]);
    zeroSheet['A30'] = { t: 'n', v: 0 };
    zeroSheet['!ref'] = 'A1:A30';
    const zeroWb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(zeroWb, zeroSheet, 'ZeroCell');
    const zeroBuf = XLSX.write(zeroWb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    expect(readSheetPreview(zeroBuf, 'ZeroCell', 10).truncated).toBe(true);

    const falseSheet = XLSX.utils.aoa_to_sheet([['h'], ['v']]);
    falseSheet['A30'] = { t: 'b', v: false };
    falseSheet['!ref'] = 'A1:A30';
    const falseWb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(falseWb, falseSheet, 'FalseCell');
    const falseBuf = XLSX.write(falseWb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    expect(readSheetPreview(falseBuf, 'FalseCell', 10).truncated).toBe(true);

    const stubSheet = XLSX.utils.aoa_to_sheet([['h'], ['v']]);
    stubSheet['A30'] = { t: 'z' };
    stubSheet['!ref'] = 'A1:A30';
    const stubWb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(stubWb, stubSheet, 'StyledEmpty');
    const stubBuf = XLSX.write(stubWb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    expect(readSheetPreview(stubBuf, 'StyledEmpty', 10).truncated).toBe(false);
  });

  it('reads the full row budget and reports truncation for sheets starting below row 1', () => {
    const offsetSheet: XLSX.WorkSheet = {};
    for (let r = 5; r <= 20; r += 1) {
      offsetSheet[`A${r}`] = { t: 's', v: r === 5 ? 'Header' : `row-${r - 5}` };
    }
    offsetSheet['!ref'] = 'A5:A20';
    const offsetWb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(offsetWb, offsetSheet, 'Offset');
    const offsetBuf = XLSX.write(offsetWb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    const offsetPreview = readSheetPreview(offsetBuf, 'Offset', 10);
    expect(offsetPreview.headers).toEqual(['Header']);
    expect(offsetPreview.rows).toHaveLength(10);
    expect(offsetPreview.rows[0]).toEqual(['row-1']);
    expect(offsetPreview.rows[9]).toEqual(['row-10']);
    expect(offsetPreview.truncated).toBe(true);

    const lateSheet: XLSX.WorkSheet = {};
    for (let r = 21; r <= 40; r += 1) {
      lateSheet[`A${r}`] = { t: 's', v: r === 21 ? 'LateHeader' : `late-${r - 21}` };
    }
    lateSheet['!ref'] = 'A21:A40';
    const lateWb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(lateWb, lateSheet, 'LateStart');
    const lateBuf = XLSX.write(lateWb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    const latePreview = readSheetPreview(lateBuf, 'LateStart', 10);
    expect(latePreview.headers).toEqual(['LateHeader']);
    expect(latePreview.rows).toHaveLength(10);
    expect(latePreview.rows[0]).toEqual(['late-1']);
    expect(latePreview.rows[9]).toEqual(['late-10']);
    expect(latePreview.truncated).toBe(true);
  });

  it('rejects a missing sheet by name', () => {
    const buffer = makeWorkbook({ Only: [['h']] });
    expect(() => readSheetPreview(buffer, 'Missing', 10)).toThrow('Sheet not found: Missing');
  });
});
