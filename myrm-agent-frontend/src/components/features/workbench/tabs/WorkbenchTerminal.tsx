'use client';

/**
 * [INPUT]
 * - @/hooks/terminal/useTerminalAvailability (POS: whether this connection is offered a real terminal)
 * - ./ShellTerminalPanel (POS: the chat's own shell)
 * - ./CommandConsole (POS: one command at a time, where no shell is offered)
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - WorkbenchTerminal: The workbench's terminal tab: a real terminal where one is offered, the command console elsewhere
 *
 * [POS]
 * Chooses what the Terminal tab shows. The choice is the server's (its deployment and how this connection reached it), asked
 * once per mount; until it answers the tab shows a spinner rather than the wrong panel.
 */

import { Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useTerminalAvailability } from '@/hooks/terminal/useTerminalAvailability';
import { CommandConsole } from './CommandConsole';
import { ShellTerminalPanel } from './ShellTerminalPanel';

interface WorkbenchTerminalProps {
  chatId: string;
}

export function WorkbenchTerminal({ chatId }: WorkbenchTerminalProps) {
  const t = useTranslations('terminal');
  const availability = useTerminalAvailability();

  if (availability.status === 'loading') {
    return (
      <output aria-label={t('starting')} className="flex h-full items-center justify-center bg-background">
        <Loader2 className="size-5 animate-spin text-muted-foreground" aria-hidden="true" />
      </output>
    );
  }
  return availability.status === 'available' ? (
    <ShellTerminalPanel chatId={chatId} />
  ) : (
    <CommandConsole chatId={chatId} />
  );
}
