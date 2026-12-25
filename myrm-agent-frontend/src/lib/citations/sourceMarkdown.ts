/**
 * [INPUT]
 * @/store/chat/types::Source (POS: Chat state and SSE event type definitions, type-only)
 * @/store/chat/types/sources::resolveSourceClickUrl (POS: the clickable URL of a source)
 * @/lib/citations/preprocessCitationMarkers::normalizeCitationTitle (POS: cleans a generic source title)
 *
 * [OUTPUT]
 * sourceMarkdown: One source as the Markdown it copies as, a link when it has a URL and its bare title otherwise.
 *
 * [POS]
 * Copy text of an evidence source. A single entry and the whole list both copy through here, so a source reads the same
 * wherever it is copied.
 */

import type { Source } from '@/store/chat/types';
import { resolveSourceClickUrl } from '@/store/chat/types/sources';
import { normalizeCitationTitle } from '@/lib/citations/preprocessCitationMarkers';

export function sourceMarkdown(source: Source): string {
  const url = resolveSourceClickUrl(source) || source.url || '';
  const rawTitle = source.title || source.filename || source.kb_name || '';
  const title = normalizeCitationTitle(rawTitle, url);
  return url ? `[${title}](${url})` : title;
}
