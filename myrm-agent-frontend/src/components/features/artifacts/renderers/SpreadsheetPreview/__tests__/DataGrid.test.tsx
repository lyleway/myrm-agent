import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useScopedArtifactStore } from '@/store/useScopedArtifactStore';

const stableT = (key: string, values?: Record<string, unknown>) => {
  const map: Record<string, string> = {
    search: 'Search...',
    rows: 'rows',
    of: 'of',
    copy: 'Copy',
    export: 'Export',
    copyAll: 'Copy all to clipboard',
    exportCsv: 'Export as CSV',
    quoteRow: `Quote row ${values?.row ?? ''}`,
    quoteRowTooltip: 'Quote selected row to composer for targeted inquiry or partial edit',
    quote: 'Quote to Composer',
    rowScopeLabel: `Row ${values?.row ?? ''}`,
    previewLimited: `Showing first ${values?.rows} rows and ${values?.columns} columns (preview limit reached)`,
  };
  return map[key] ?? key;
};

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@tanstack/react-virtual', () => ({
  useVirtualizer: ({ count }: { count: number }) => ({
    getVirtualItems: () =>
      Array.from({ length: Math.min(count, 50) }, (_, i) => ({
        index: i,
        start: i * 32,
        size: 32,
        key: `row-${i}`,
      })),
    getTotalSize: () => count * 32,
    measureElement: vi.fn(),
  }),
}));

import DataGrid from '../DataGrid';

const HEADERS = ['Name', 'Age', 'City'];
const ROWS = [
  ['Alice', '30', 'NYC'],
  ['Bob', '25', 'LA'],
  ['Carol', '35', 'SF'],
];

describe('DataGrid', () => {
  it('renders column headers', () => {
    render(<DataGrid headers={HEADERS} rows={ROWS} />);
    expect(screen.getByText('Name')).toBeDefined();
    expect(screen.getByText('Age')).toBeDefined();
    expect(screen.getByText('City')).toBeDefined();
  });

  it('renders all data cells', () => {
    render(<DataGrid headers={HEADERS} rows={ROWS} />);
    expect(screen.getByText('Alice')).toBeDefined();
    expect(screen.getByText('Bob')).toBeDefined();
    expect(screen.getByText('Carol')).toBeDefined();
    expect(screen.getByText('NYC')).toBeDefined();
    expect(screen.getByText('SF')).toBeDefined();
  });

  it('shows toolbar with controls', () => {
    render(<DataGrid headers={HEADERS} rows={ROWS} />);
    expect(screen.getByText('Copy')).toBeDefined();
    expect(screen.getByText('Export')).toBeDefined();
    expect(screen.getByText(/rows/)).toBeDefined();
  });

  it('has a search input', () => {
    render(<DataGrid headers={HEADERS} rows={ROWS} />);
    const input = screen.getByPlaceholderText('Search...');
    expect(input).toBeDefined();
  });

  it('renders with empty rows', () => {
    render(<DataGrid headers={HEADERS} rows={[]} />);
    expect(screen.getByText('Name')).toBeDefined();
  });

  it('renders with single row', () => {
    render(<DataGrid headers={['Col1']} rows={[['Val1']]} />);
    expect(screen.getByText('Col1')).toBeDefined();
    expect(screen.getByText('Val1')).toBeDefined();
  });

  it('renders numeric cells correctly', () => {
    render(<DataGrid headers={['Price', 'Name']} rows={[['99.99', 'Widget']]} />);
    expect(screen.getByText('99.99')).toBeDefined();
    expect(screen.getByText('Widget')).toBeDefined();
  });

  it('renders many columns', () => {
    const headers = Array.from({ length: 20 }, (_, i) => `Col${i}`);
    const rows = [Array.from({ length: 20 }, (_, i) => `V${i}`)];
    render(<DataGrid headers={headers} rows={rows} />);
    expect(screen.getByText('Col0')).toBeDefined();
    expect(screen.getByText('Col19')).toBeDefined();
  });

  it('renders with unicode content', () => {
    render(<DataGrid headers={['\u540d\u524d', '\u90fd\u5e02']} rows={[['\u592a\u90ce', '\u6771\u4eac']]} />);
    expect(screen.getByText('\u540d\u524d')).toBeDefined();
    expect(screen.getByText('\u592a\u90ce')).toBeDefined();
    expect(screen.getByText('\u6771\u4eac')).toBeDefined();
  });

  it('renders cells with special characters', () => {
    render(<DataGrid headers={['Data']} rows={[['<script>alert("xss")</script>'], ['&amp; entities']]} />);
    expect(screen.getByText('<script>alert("xss")</script>')).toBeDefined();
  });

  it('shows totalRows truncation info when provided', () => {
    render(<DataGrid headers={['A']} rows={[['1']]} totalRows={50000} />);
    expect(screen.getByText(/50,000/)).toBeDefined();
  });

  it('describes a preview-limited sheet without inventing a total row count', () => {
    render(<DataGrid headers={['A', 'B']} rows={[['1', '2']]} truncated />);
    expect(
      screen.getByText('Showing first 1 rows and 2 columns (preview limit reached)'),
    ).toBeDefined();
    expect(screen.queryByText(/of/)).toBeNull();
  });

  it('gives a column the same width in the header and in every row, so the columns stay in line', () => {
    const headers = ['Name', 'Amount'];
    const rows = [
      ['Alexander the Great of Macedon', '1'],
      ['Bo', '1,234,567.89'],
      ['', '2'],
    ];
    render(<DataGrid headers={headers} rows={rows} />);

    const widthsOf = (cells: HTMLElement[]) => cells.map((cell) => cell.style.width);
    const headerRow = screen.getByText('Name').closest('[role="button"]')?.parentElement;
    const bodyRows = screen
      .getAllByRole('button')
      .filter((element) => element.className.includes('absolute') && element.parentElement !== headerRow);
    expect(bodyRows).toHaveLength(rows.length);

    const header = widthsOf(Array.from(headerRow?.children ?? []) as HTMLElement[]);
    expect(header.every((width) => /^\d+px$/.test(width))).toBe(true);
    for (const row of bodyRows) {
      expect(widthsOf(Array.from(row.children) as HTMLElement[])).toEqual(header);
    }

    const total = header.reduce((sum, width) => sum + parseInt(width, 10), 0);
    expect(headerRow?.style.minWidth).toBe(`${total}px`);
    for (const row of bodyRows) {
      expect(row.style.minWidth).toBe(`${total}px`);
    }
  });

  it('allows quoting selected row to scoped artifact store', () => {
    useScopedArtifactStore.getState().clearTarget();
    render(<DataGrid headers={HEADERS} rows={ROWS} />);

    const cell = screen.getByText('Alice');
    fireEvent.click(cell);

    const quoteBtn = screen.getByText('Quote row 1');
    expect(quoteBtn).toBeDefined();

    fireEvent.click(quoteBtn);

    const target = useScopedArtifactStore.getState().target;
    expect(target).not.toBeNull();
    expect(target?.scopeLabel).toBe('Row 1');
    expect(target?.kind).toBe('spreadsheet');
    expect(target?.selectedSnippet).toContain('Alice');
  });
});
