/**
 * [INPUT]
 * @/store/chat/types::Source (POS: Chat state and SSE event type definitions, type-only)
 * @/lib/citations/sourceName::sourceKind (POS: which kind a source is)
 *
 * [OUTPUT]
 * groupEvidenceSources: The evidence sheet's rows in message order, and the number the evidence button shows.
 * EvidenceRow, EvidencePageRow, EvidenceSourceRow, EvidenceGroups: the shapes of that result.
 *
 * [POS]
 * SSOT for what the evidence button counts. A wiki page counts once however many of its entries (excerpt, claims) the
 * answer cites, so the count matches the unread-pages note. Supporting wiki entries (directory summaries and overview,
 * the catalog index, images) are listed beside the pages and are not counted.
 */

import type { Source } from '@/store/chat/types';
import { sourceKind } from '@/lib/citations/sourceName';

export interface EvidencePageRow {
  kind: 'page';
  key: string;
  title: string;
  sources: Source[];
}

export interface EvidenceSourceRow {
  kind: 'source';
  key: string;
  source: Source;
}

export type EvidenceRow = EvidencePageRow | EvidenceSourceRow;

export interface EvidenceGroups {
  rows: EvidenceRow[];
  /** Wiki pages plus every non-wiki source (web, MCP skill, past chat): the number the evidence button shows. */
  countedUnits: number;
}

/** A directory summary or overview (L0/L1), the catalog index (L0) or an image supports a page and is not a page. */
const isSupportingWikiSource = (source: Source): boolean =>
  source.level === 'L0' || source.level === 'L1' || source.hit_kind === 'asset';

/**
 * A page is one wiki file in one knowledge base; its excerpt and claims all carry its path. A source with no path or
 * name cannot be matched to a page, so it stands alone under its position.
 */
const pageKey = (source: Source, position: number): string => {
  const place = source.path || source.filename;
  return place ? `${source.kb_name ?? ''}\n${place}` : `#${position}`;
};

export function groupEvidenceSources(sources: readonly Source[]): EvidenceGroups {
  const rows: EvidenceRow[] = [];
  const pages = new Map<string, EvidencePageRow>();
  let countedUnits = 0;

  sources.forEach((source, position) => {
    if (sourceKind(source) !== 'knowledge') {
      rows.push({ kind: 'source', key: `#${position}`, source });
      countedUnits += 1;
      return;
    }
    if (isSupportingWikiSource(source)) {
      rows.push({ kind: 'source', key: `#${position}`, source });
      return;
    }
    const key = pageKey(source, position);
    const page = pages.get(key);
    if (page) {
      page.sources.push(source);
      return;
    }
    const row: EvidencePageRow = {
      kind: 'page',
      key,
      title: source.filename || source.kb_name || '',
      sources: [source],
    };
    pages.set(key, row);
    rows.push(row);
    countedUnits += 1;
  });

  return { rows, countedUnits };
}
