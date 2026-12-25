'use client';

/**
 * [INPUT]
 * @/store/chat/types::CitedMemoryReference (POS: Chat state and SSE event type definitions, type-only)
 * @/components/primitives/badge::Badge (POS: status badge primitive)
 * @/components/features/icons/PremiumIcons::IconFolder (POS: namespace icon)
 * ./SingleCopyButton::SingleCopyButton (POS: copy one entry as Markdown)
 *
 * [OUTPUT]
 * MemoryCitationItem: One cited memory as a card, with its type, score, namespace and a link back to its source chat.
 * shortId: An id shortened for display.
 * memoryLine: One memory as a single line of text, the form its card and the copy-all list both copy.
 *
 * [POS]
 * Memory card of the evidence sheet in MemoryCitationsButton.
 */

import { useTranslations } from 'next-intl';
import { MessageSquare } from 'lucide-react';
import { Badge } from '@/components/primitives/badge';
import { IconFolder } from '@/components/features/icons/PremiumIcons';
import type { CitedMemoryReference } from '@/store/chat/types';
import { SingleCopyButton } from './SingleCopyButton';

export const shortId = (id: string): string => (id.length > 8 ? `${id.slice(0, 8)}...` : id);

/** The memory as one line: its content with line breaks flattened, or its id when it has no content. */
export const memoryLine = (reference: CitedMemoryReference): string =>
  (reference.content || reference.id).replace(/\s*\n+\s*/g, ' ').trim();

const MEMORY_TYPE_KEYS = new Set([
  'semantic',
  'episodic',
  'profile',
  'procedural',
  'conversation',
  'claim',
  'task_digest',
]);

export function MemoryCitationItem({
  index,
  reference,
  namespace,
  onNavigate,
}: {
  index: number;
  reference: CitedMemoryReference;
  namespace: string | null;
  onNavigate: (chatId: string, messageId?: string) => void;
}) {
  const t = useTranslations('memoryCitations');
  const score = typeof reference.score === 'number' ? Math.round(reference.score * 100) : null;
  const memoryTypeLabel =
    reference.memoryType && MEMORY_TYPE_KEYS.has(reference.memoryType)
      ? t(`types.${reference.memoryType}`)
      : reference.memoryType;

  return (
    <article className="relative group rounded-2xl border border-border/60 bg-card p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" className="font-mono">
            #{index}
          </Badge>
          {memoryTypeLabel && <Badge variant="outline">{memoryTypeLabel}</Badge>}
          {score !== null && (
            <Badge variant="outline" className="text-emerald-600 dark:text-emerald-300">
              {t('score', { score })}
            </Badge>
          )}
        </div>
        <SingleCopyButton
          text={memoryLine(reference)}
          title={t('copyMarkdown')}
          ariaLabel={`${t('copyMarkdown')} [${index}]`}
        />
      </div>

      <p className="mt-3 text-sm leading-relaxed text-foreground">
        {reference.content?.trim() || t('unavailableContent')}
      </p>

      <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
        {namespace && (
          <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-1">
            <IconFolder className="h-3 w-3" />
            {namespace}
          </span>
        )}
        <span className="inline-flex items-center gap-1 rounded-full bg-muted px-2 py-1 font-mono">
          <span className="text-[11px] font-semibold leading-none">#</span>
          {shortId(reference.id)}
        </span>
      </div>

      {reference.sourceChatId && (
        <div className="mt-3 pt-3 border-t border-border/50">
          <button
            onClick={() => {
              if (reference.sourceChatId) {
                onNavigate(reference.sourceChatId, reference.sourceMessageId);
              }
            }}
            className="flex items-center gap-1.5 text-xs text-primary/70 hover:text-primary transition-colors"
          >
            <MessageSquare size={12} />
            <span>{t('viewSourceChat')}</span>
          </button>
        </div>
      )}
    </article>
  );
}
