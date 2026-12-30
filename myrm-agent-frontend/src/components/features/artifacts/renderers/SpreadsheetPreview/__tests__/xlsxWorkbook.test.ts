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

  it('rejects a missing sheet by name', () => {
    const buffer = makeWorkbook({ Only: [['h']] });
    expect(() => readSheetPreview(buffer, 'Missing', 10)).toThrow('Sheet not found: Missing');
  });
});
