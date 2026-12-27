import { describe, expect, it } from 'vitest';

import { groupEvidenceSources, type EvidenceRow } from '../groupEvidenceSources';
import type { Source } from '@/store/chat/types';

const wikiEntry = (index: number, overrides: Partial<Source> = {}): Source => ({
  index,
  type: 'knowledge',
  kb_name: 'LLM-Wiki',
  filename: 'budget',
  path: '/concepts/budget.md',
  level: 'L2',
  ...overrides,
});

/** Each row as the sheet shows it: a page with the indexes of its entries, or one source by its index. */
const shape = (rows: EvidenceRow[]) =>
  rows.map((row) =>
    row.kind === 'page' ? { page: row.title, indexes: row.sources.map((s) => s.index) } : { source: row.source.index },
  );

describe('groupEvidenceSources', () => {
  it('counts a wiki page once however many of its entries are cited', () => {
    const { rows, countedUnits } = groupEvidenceSources([
      wikiEntry(1, { section: 'Budget' }),
      wikiEntry(2, { filename: 'herd', path: '/concepts/herd.md', section: 'Herd' }),
      wikiEntry(3, { section: 'Claim', claim_id: 'claim.budget', claim_text: 'Budget fact' }),
    ]);

    expect(countedUnits).toBe(2);
    expect(shape(rows)).toEqual([
      { page: 'budget', indexes: [1, 3] },
      { page: 'herd', indexes: [2] },
    ]);
  });

  it('keeps the order of first appearance across pages and other sources', () => {
    const { rows, countedUnits } = groupEvidenceSources([
      { index: 1, type: 'web_search', title: 'Doc', url: 'https://example.com' },
      wikiEntry(2),
      wikiEntry(3, { filename: 'herd', path: '/concepts/herd.md' }),
      wikiEntry(4, { section: 'Claim', claim_id: 'claim.budget' }),
    ]);

    expect(countedUnits).toBe(3);
    expect(shape(rows)).toEqual([{ source: 1 }, { page: 'budget', indexes: [2, 4] }, { page: 'herd', indexes: [3] }]);
  });

  it('lists directory summaries, the catalog index and images beside the pages without counting them', () => {
    const { rows, countedUnits } = groupEvidenceSources([
      wikiEntry(1),
      wikiEntry(2, { level: 'L0', section: 'index_routing', path: 'wiki/index.md', filename: 'index' }),
      wikiEntry(3, {
        level: 'L1',
        section: 'Directory Overview',
        path: '/concepts/herds/.overview.md',
        filename: 'herds',
      }),
      wikiEntry(4, { hit_kind: 'asset', asset_filename: 'chart.png', section: 'Image', path: 'wiki/assets/chart.png' }),
    ]);

    expect(countedUnits).toBe(1);
    expect(shape(rows)).toEqual([{ page: 'budget', indexes: [1] }, { source: 2 }, { source: 3 }, { source: 4 }]);
  });

  it('keeps the same page name in two knowledge bases apart', () => {
    const { rows, countedUnits } = groupEvidenceSources([wikiEntry(1, { kb_name: 'Handbook' }), wikiEntry(2)]);

    expect(countedUnits).toBe(2);
    expect(shape(rows)).toEqual([
      { page: 'budget', indexes: [1] },
      { page: 'budget', indexes: [2] },
    ]);
  });

  it('counts a related page that carries no level as a page', () => {
    const { countedUnits } = groupEvidenceSources([
      { index: 1, type: 'knowledge', kb_name: 'LLM-Wiki', filename: 'herd', path: '/concepts/herd.md' },
    ]);

    expect(countedUnits).toBe(1);
  });

  it('gives a wiki source with no path or name a page of its own', () => {
    const { rows, countedUnits } = groupEvidenceSources([
      { index: 1, type: 'knowledge', kb_name: 'LLM-Wiki' },
      { index: 2, type: 'knowledge', kb_name: 'LLM-Wiki' },
    ]);

    expect(countedUnits).toBe(2);
    expect(rows).toHaveLength(2);
  });

  it('counts each past conversation and MCP skill as one source', () => {
    const { rows, countedUnits } = groupEvidenceSources([
      { index: 1, type: 'conversation_history', conversation_id: 'chat-1', title: 'Prior' },
      { index: 2, type: 'mcp', skill_name: 'search' },
    ]);

    expect(countedUnits).toBe(2);
    expect(rows.every((row) => row.kind === 'source')).toBe(true);
  });

  it('has no rows and counts nothing without sources', () => {
    expect(groupEvidenceSources([])).toEqual({ rows: [], countedUnits: 0 });
  });
});
