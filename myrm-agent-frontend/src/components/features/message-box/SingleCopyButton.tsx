'use client';

/**
 * [INPUT]
 * @/lib/utils/classnameUtils::cn (POS: class name merge)
 * @/lib/utils/a11y::REVEAL_ON_HOVER (POS: hover-reveal control classes)
 *
 * [OUTPUT]
 * SingleCopyButton: Copies one entry's text and shows a check mark for two seconds after it lands on the clipboard.
 *
 * [POS]
 * Copy action of one evidence entry (memory or source) in MemoryCitationsButton.
 */

import { useCallback, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Check, Copy } from 'lucide-react';
import { cn } from '@/lib/utils/classnameUtils';
import { REVEAL_ON_HOVER } from '@/lib/utils/a11y';

export function SingleCopyButton({ text, title, ariaLabel }: { text: string; title: string; ariaLabel: string }) {
  const t = useTranslations('memoryCitations');
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(
    async (e: React.MouseEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (!text) {
        return;
      }
      try {
        if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        }
      } catch {
        // ignore
      }
    },
    [text],
  );

  return (
    <button
      type="button"
      onClick={handleCopy}
      className={cn(
        'inline-flex items-center justify-center p-1 rounded-md transition-all',
        REVEAL_ON_HOVER,
        'bg-background/80 hover:bg-muted border border-border/40 text-muted-foreground hover:text-foreground',
        copied && 'opacity-100 text-emerald-600 dark:text-emerald-400 border-emerald-500/30',
      )}
      title={copied ? t('copied') : title}
      aria-label={copied ? t('copied') : ariaLabel}
    >
      {copied ? (
        <Check className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
      ) : (
        <Copy className="h-3.5 w-3.5" />
      )}
    </button>
  );
}
