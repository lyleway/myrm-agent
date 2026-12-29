'use client';

/**
 * [INPUT]
 * - next/dynamic (POS: client-only code splitting)
 * - ./TerminalView (POS: the emulator view, large)
 *
 * [OUTPUT]
 * - LazyTerminalView: TerminalView, fetched when first drawn
 *
 * [POS]
 * The way the app reaches the terminal view. The emulator is a few hundred kilobytes and only a minority of sessions ever
 * open a terminal, so its code stays out of the chunk of the screen that hosts it; it also needs a browser, hence no SSR.
 */

import { Loader2 } from 'lucide-react';
import dynamic from '@/lib/dynamic';

export const LazyTerminalView = dynamic(() => import('./TerminalView').then((module) => module.TerminalView), {
  ssr: false,
  loading: () => (
    <div className="flex h-full items-center justify-center bg-card">
      <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
    </div>
  ),
});
