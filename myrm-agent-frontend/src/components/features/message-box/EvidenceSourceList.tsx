'use client';

/**
 * [INPUT]
 * @/components/features/message-actions/SourceItem::SourceItem (POS: one source as a card)
 * @/lib/citations/groupEvidenceSources::EvidenceRow (POS: sheet rows, one per wiki page or per other source)
 * @/lib/citations/sourceMarkdown::sourceMarkdown (POS: copy text of one source)
 * @/store/chat/types::Source (POS: Chat state and SSE event type definitions, type-only)
 * ./SingleCopyButton::SingleCopyButton (POS: copy one entry as Markdown)
 *
 * [OUTPUT]
 * EvidenceSourceList: The sources section of the evidence sheet. A wiki page is a heading over its entries; every other
 * source is one card. Each card keeps its own `[n]` and copy action.
 *
 * [POS]
 * Sources section of MemoryCitationsButton.
 */

import { useTranslations } from 'next-intl';
import { SourceItem } from '@/components/features/message-actions/SourceItem';
import type { EvidenceRow } from '@/lib/citations/groupEvidenceSources';
import { sourceMarkdown } from '@/lib/citations/sourceMarkdown';
import type { Source } from '@/store/chat/types';
import { SingleCopyButton } from './SingleCopyButton';

function SourceCard({ source }: { source: Source }) {
  const t = useTranslations('memoryCitations');
  return (
    <div className="relative group">
      <SourceItem source={source} />
      <div className="absolute top-2.5 right-2.5 z-10">
        <SingleCopyButton
          text={sourceMarkdown(source)}
          title={t('copyMarkdown')}
          ariaLabel={`${t('copyMarkdown')} [${source.index}]`}
        />
      </div>
    </div>
  );
}

export function EvidenceSourceList({ rows }: { rows: readonly EvidenceRow[] }) {
  return (
    <>
      {rows.map((row) =>
        row.kind === 'source' ? (
          <SourceCard key={row.key} source={row.source} />
        ) : (
          <section key={row.key} data-testid="evidence-page" className="space-y-2">
            {row.title && <h4 className="truncate text-xs font-medium text-muted-foreground">{row.title}</h4>}
            {row.sources.map((source, position) => (
              <SourceCard key={`${source.index}-${position}`} source={source} />
            ))}
          </section>
        ),
      )}
    </>
  );
}
