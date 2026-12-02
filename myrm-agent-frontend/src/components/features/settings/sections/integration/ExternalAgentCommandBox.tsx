'use client';

import { memo } from 'react';
import { useTranslations } from 'next-intl';
import { Check, Copy } from 'lucide-react';

import { useCopyFeedback } from '@/hooks/shared/useCopyFeedback';

interface Props {
  command: string;
}

/** A command to paste into a terminal, with a button that copies it. */
const ExternalAgentCommandBox = memo(({ command }: Props) => {
  const t = useTranslations('settings.developer.externalAgents');
  const { copied, copy } = useCopyFeedback();
  const copyLabel = copied ? t('terminalLoginCopied') : t('terminalLoginCopy');

  return (
    <div className="relative rounded-xl border border-border bg-muted/40">
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all p-3 pr-11 font-mono text-xs leading-relaxed text-foreground">
        <code>{command}</code>
      </pre>
      <button
        type="button"
        onClick={() => void copy(command)}
        title={copyLabel}
        aria-label={copyLabel}
        className="absolute right-2 top-2 rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
      >
        {copied ? <Check className="h-4 w-4 text-emerald-500" /> : <Copy className="h-4 w-4" />}
      </button>
    </div>
  );
});
ExternalAgentCommandBox.displayName = 'ExternalAgentCommandBox';

export default ExternalAgentCommandBox;
