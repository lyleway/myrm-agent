'use client';

/**
 * [INPUT]
 * @/store/chat/types::CitedMemoryReference, Source (POS: Chat state and SSE event type definitions)
 * @/services/memory/sharedContexts::listSharedContexts (POS: Frontend Shared Context API client)
 * @/lib/citations/groupEvidenceSources::groupEvidenceSources (POS: sheet rows and the count the button shows)
 * @/lib/citations/sourceMarkdown::sourceMarkdown (POS: copy text of one source)
 * ./EvidenceSourceList::EvidenceSourceList (POS: sources section of the sheet)
 * ./MemoryCitationItem::MemoryCitationItem, memoryLine, shortId (POS: memory cards and the text they copy)
 *
 * [OUTPUT]
 * MemoryCitationsButton: Opens the unified evidence sheet (memories + message sources).
 *
 * [POS]
 * Chat message provenance action. Merges cited memory refs and SSE sources (web/mcp/conversation history/wiki pages) in one
 * sheet. The button counts memories, wiki pages and other sources, and a wiki page counts once.
 */

import { useEffect, useMemo, useState, useCallback, useRef } from 'react';
import { useTranslations } from 'next-intl';
import { useRouter } from 'next/navigation';
import { Copy, Check } from 'lucide-react';
import { Badge } from '@/components/primitives/badge';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/primitives/sheet';
import { cn } from '@/lib/utils/classnameUtils';
import { IconBrain } from '@/components/features/icons/PremiumIcons';
import { listSharedContexts, type SharedContext } from '@/services/memory/sharedContexts';
import { groupEvidenceSources } from '@/lib/citations/groupEvidenceSources';
import { sourceMarkdown } from '@/lib/citations/sourceMarkdown';
import type { CitedMemoryReference, Source } from '@/store/chat/types';
import { EvidenceSourceList } from './EvidenceSourceList';
import { MemoryCitationItem, memoryLine, shortId } from './MemoryCitationItem';

interface MemoryCitationsButtonProps {
  memoryIds?: string[];
  references?: CitedMemoryReference[];
  sources?: Source[];
  degraded?: boolean;
  citationAudit?: { totalMarkers: number; valid: number; unresolved: number };
}

const sharedContextIdFromRef = (ref: CitedMemoryReference): string | null => {
  const namespaces = [ref.primaryNamespace, ...(ref.namespaces ?? [])].filter(
    (namespace): namespace is string => typeof namespace === 'string' && namespace.length > 0,
  );
  const shared = namespaces.find((namespace) => namespace.startsWith('shared:'));
  return shared ? shared.slice('shared:'.length) : null;
};

const namespaceLabel = (ref: CitedMemoryReference, contextsById: Map<string, SharedContext>): string | null => {
  const sharedContextId = sharedContextIdFromRef(ref);
  if (sharedContextId) {
    return contextsById.get(sharedContextId)?.name ?? `shared:${shortId(sharedContextId)}`;
  }
  return ref.primaryNamespace ?? ref.namespaces?.[0] ?? null;
};

const uniqueReferences = (
  memoryIds: string[] | undefined,
  references: CitedMemoryReference[] | undefined,
): CitedMemoryReference[] => {
  const byId = new Map<string, CitedMemoryReference>();
  for (const ref of references ?? []) {
    if (ref.id) {
      byId.set(ref.id, ref);
    }
  }
  for (const id of memoryIds ?? []) {
    if (!byId.has(id)) {
      byId.set(id, { id });
    }
  }
  return [...byId.values()];
};

export default function MemoryCitationsButton({
  memoryIds,
  references,
  sources,
  degraded,
  citationAudit,
}: MemoryCitationsButtonProps) {
  const t = useTranslations('memoryCitations');
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [contextsById, setContextsById] = useState<Map<string, SharedContext>>(new Map());
  const lastToggleTimeRef = useRef<number>(0);

  const handleOpenChange = useCallback((nextOpen: boolean) => {
    const now = Date.now();
    // Protect against rapid double clicks during CSS drawer transition (350ms)
    if (now - lastToggleTimeRef.current < 350) {
      return;
    }
    lastToggleTimeRef.current = now;
    setOpen(nextOpen);
  }, []);

  const citationRefs = useMemo(() => uniqueReferences(memoryIds, references), [memoryIds, references]);
  const messageSources = useMemo(() => sources ?? [], [sources]);
  const evidence = useMemo(() => groupEvidenceSources(messageSources), [messageSources]);
  const evidenceCount = citationRefs.length + evidence.countedUnits;
  const hasEvidence = citationRefs.length > 0 || messageSources.length > 0;
  const showUnresolvedBadge = (citationAudit?.unresolved ?? 0) > 0;
  const sharedContextIds = useMemo(
    () => citationRefs.map(sharedContextIdFromRef).filter((id): id is string => id !== null),
    [citationRefs],
  );

  const handleCopyMarkdown = useCallback(async () => {
    const lines: string[] = [];
    if (citationRefs.length > 0) {
      lines.push(`### ${t('sectionMemories')}`);
      citationRefs.forEach((ref, idx) => {
        lines.push(`- [${idx + 1}] ${memoryLine(ref)}`);
      });
    }
    if (messageSources.length > 0) {
      if (lines.length > 0) {
        lines.push('');
      }
      lines.push(`### ${t('sectionSources')}`);
      messageSources.forEach((src) => {
        lines.push(`- [${src.index}] ${sourceMarkdown(src)}`);
      });
    }
    if (lines.length === 0) {
      return;
    }
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(lines.join('\n'));
        setCopied(true);
        setTimeout(() => setCopied(false), 2000);
      }
    } catch {
      // ignore
    }
  }, [citationRefs, messageSources, t]);

  useEffect(() => {
    if (!open || sharedContextIds.length === 0) {
      return;
    }

    let cancelled = false;
    listSharedContexts()
      .then((response) => {
        if (cancelled) {
          return;
        }
        setContextsById(new Map(response.items.map((context) => [context.id, context])));
      })
      .catch(() => {
        if (!cancelled) {
          setContextsById(new Map());
        }
      });

    return () => {
      cancelled = true;
    };
  }, [open, sharedContextIds]);

  if (!hasEvidence) {
    if (!degraded) {
      return null;
    }
    return (
      <span
        className={cn(
          'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-border/30 text-xs',
          'bg-muted/50 text-muted-foreground',
        )}
        title={t('degradedNoticeTitle')}
      >
        <IconBrain className="h-3.5 w-3.5" />
        {t('degradedNotice')}
      </span>
    );
  }

  return (
    <Sheet open={open} onOpenChange={handleOpenChange}>
      <SheetTrigger asChild>
        <button
          className={cn(
            'inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-border/30',
            'bg-amber-50/70 text-amber-700 hover:bg-amber-100',
            'dark:bg-amber-950/25 dark:text-amber-300 dark:hover:bg-amber-900/30',
            'active:scale-95 transition-all duration-200',
          )}
          aria-label={t('buttonAria', { count: evidenceCount })}
          data-evidence-count={evidenceCount}
          data-testid="memory-citations-button"
        >
          <IconBrain className="h-4 w-4" />
          <span className="text-xs font-semibold whitespace-nowrap">{t('button', { count: evidenceCount })}</span>
          {showUnresolvedBadge && (
            <Badge
              variant="outline"
              className="border-amber-500/40 bg-amber-100/80 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
              title={t('unresolvedCitationsTitle', { count: citationAudit?.unresolved ?? 0 })}
            >
              {t('unresolvedCitations', { count: citationAudit?.unresolved ?? 0 })}
            </Badge>
          )}
        </button>
      </SheetTrigger>

      <SheetContent side="right" className="w-full max-w-[400px] overflow-y-auto">
        <SheetHeader>
          <div className="flex items-center justify-between gap-2">
            <SheetTitle className="flex items-center gap-2">
              <IconBrain className="h-5 w-5 text-amber-600 dark:text-amber-300" />
              {t('title')}
            </SheetTitle>
            <button
              type="button"
              onClick={handleCopyMarkdown}
              className={cn(
                'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors',
                'border border-border/40 hover:bg-muted text-muted-foreground hover:text-foreground',
                copied && 'text-emerald-600 dark:text-emerald-400 border-emerald-500/30',
              )}
              title={t('copyMarkdown')}
              aria-label={t('copyMarkdown')}
            >
              {copied ? (
                <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              <span>{copied ? t('copied') : t('copyMarkdown')}</span>
            </button>
          </div>
          <SheetDescription>{t('description')}</SheetDescription>
        </SheetHeader>

        <div className="mt-6 space-y-6">
          {citationRefs.length > 0 && (
            <section className="space-y-3">
              {messageSources.length > 0 && (
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {t('sectionMemories')}
                </h3>
              )}
              {citationRefs.map((ref, index) => (
                <MemoryCitationItem
                  key={ref.id}
                  index={index + 1}
                  reference={ref}
                  namespace={namespaceLabel(ref, contextsById)}
                  onNavigate={(chatId, messageId) => {
                    setOpen(false);
                    const url = messageId ? `/${chatId}?highlight=${messageId}` : `/${chatId}`;
                    router.push(url);
                  }}
                />
              ))}
            </section>
          )}

          {messageSources.length > 0 && (
            <section className="space-y-3">
              {citationRefs.length > 0 && (
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  {t('sectionSources')}
                </h3>
              )}
              <EvidenceSourceList rows={evidence.rows} />
            </section>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
