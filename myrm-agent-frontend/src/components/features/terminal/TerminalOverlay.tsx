'use client';

/**
 * [INPUT]
 * - lucide-react icons
 *
 * [OUTPUT]
 * - TerminalOverlay: A centred notice over a terminal screen: busy, a message, a hint, one action
 *
 * [POS]
 * What stands over a terminal while there is no shell on it: starting, nothing running, or a failure. The screen under it
 * keeps its size, so the terminal beneath can still be measured and opened to fit.
 */

import { Loader2, TerminalSquare } from 'lucide-react';

interface TerminalOverlayProps {
  title?: string;
  hint?: string;
  busy?: boolean;
  action?: { label: string; onClick: () => void };
}

export function TerminalOverlay({ title, hint, busy = false, action }: TerminalOverlayProps) {
  return (
    <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-card/80 p-6 text-center backdrop-blur-sm">
      {busy ? (
        <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
      ) : (
        <TerminalSquare className="size-8 text-muted-foreground/60" aria-hidden="true" />
      )}
      {title && <p className="text-sm font-medium text-foreground">{title}</p>}
      {hint && <p className="max-w-xs text-xs text-muted-foreground">{hint}</p>}
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="rounded-full bg-primary px-4 py-1.5 text-xs font-medium text-primary-foreground transition-colors hover:bg-primary/90"
        >
          {action.label}
        </button>
      )}
    </div>
  );
}
