'use client';

/**
 * [INPUT]
 * - ./terminalKeys (POS: the key table)
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - TerminalHelperKeys: The row of keys a touch keyboard lacks (Esc, Tab, Ctrl+C, Ctrl+D, arrows)
 *
 * [POS]
 * Shown on touch devices only. A press must not take focus from the emulator: moving focus would close the soft
 * keyboard the person is typing on.
 */

import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { ReactNode } from 'react';
import { HELPER_KEYS, type HelperKey } from './terminalKeys';

interface TerminalHelperKeysProps {
  onKey: (key: HelperKey) => void;
}

const KEY_FACE: Record<HelperKey, ReactNode> = {
  escape: 'Esc',
  tab: 'Tab',
  interrupt: '^C',
  endOfInput: '^D',
  up: <ArrowUp className="size-4" aria-hidden="true" />,
  down: <ArrowDown className="size-4" aria-hidden="true" />,
  left: <ArrowLeft className="size-4" aria-hidden="true" />,
  right: <ArrowRight className="size-4" aria-hidden="true" />,
};

export function TerminalHelperKeys({ onKey }: TerminalHelperKeysProps) {
  const t = useTranslations('terminal');
  const labels: Record<HelperKey, string> = {
    escape: t('keyEscape'),
    tab: t('keyTab'),
    interrupt: t('keyInterrupt'),
    endOfInput: t('keyEndOfInput'),
    up: t('keyUp'),
    down: t('keyDown'),
    left: t('keyLeft'),
    right: t('keyRight'),
  };

  return (
    <div
      role="toolbar"
      aria-label={t('keysLabel')}
      className="hidden shrink-0 items-center gap-1.5 overflow-x-auto px-2 py-1.5 pointer-coarse:flex"
    >
      {HELPER_KEYS.map((key) => (
        <button
          key={key}
          type="button"
          aria-label={labels[key]}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => onKey(key)}
          className="flex h-9 min-w-11 shrink-0 items-center justify-center rounded-full border border-border bg-card px-3 font-mono text-xs text-foreground transition-colors active:bg-muted"
        >
          {KEY_FACE[key]}
        </button>
      ))}
    </div>
  );
}
