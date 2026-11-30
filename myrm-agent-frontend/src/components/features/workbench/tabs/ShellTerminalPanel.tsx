'use client';

/**
 * [INPUT]
 * - @/hooks/terminal/useShellTerminalSession (POS: which shell of the chat is shown, opening and ending it)
 * - @/hooks/terminal/useTerminalConnection::TerminalConnectionState (type only)
 * - @/components/features/terminal/LazyTerminalView, TerminalOverlay (POS: the emulator and the notice over it)
 * - @/hooks/terminal/useTerminalFailureText (POS: the user-language sentence for a failure)
 * - useChatStore from @/store/useChatStore (POS: the composer a selection is handed to)
 * - ./terminalOutput (POS: snippet building)
 * - useTranslations from next-intl (namespace: 'terminal')
 *
 * [OUTPUT]
 * - ShellTerminalPanel: The workbench's real terminal: the chat's own shell, in its workspace
 *
 * [POS]
 * Terminal tab of the auxiliary workbench where the connection is offered a shell. The shell belongs to the chat and
 * outlives the tab: coming back reattaches to it, and only "End terminal" (or the shell exiting) lets it go. Everything it
 * says is in the user's language; the server's own message never reaches the screen.
 */

import { Power, RotateCw, Share2, TerminalSquare } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useCallback, useRef, useState, type ReactNode } from 'react';
import { toast } from 'sonner';
import { LazyTerminalView } from '@/components/features/terminal/LazyTerminalView';
import { TerminalOverlay } from '@/components/features/terminal/TerminalOverlay';
import type { TerminalViewHandle } from '@/components/features/terminal/TerminalView';
import { useShellTerminalSession } from '@/hooks/terminal/useShellTerminalSession';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { useTerminalFailureText } from '@/hooks/terminal/useTerminalFailureText';
import useChatStore from '@/store/useChatStore';
import { appendToComposer, buildSelectionSnippet } from './terminalOutput';

interface ShellTerminalPanelProps {
  chatId: string;
}

interface ToolbarButtonProps {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}

function ToolbarButton({ label, onClick, disabled = false, children }: ToolbarButtonProps) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className="flex size-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
    >
      {children}
    </button>
  );
}

export function ShellTerminalPanel({ chatId }: ShellTerminalPanelProps) {
  const t = useTranslations('terminal');
  const failureText = useTerminalFailureText();
  const { model, reportSize, start, end } = useShellTerminalSession(chatId);
  const viewRef = useRef<TerminalViewHandle>(null);
  const [viewState, setViewState] = useState<TerminalConnectionState>({ phase: 'idle' });
  const [ending, setEnding] = useState(false);

  const sessionId = model.phase === 'attached' ? model.sessionId : null;
  // The shell is over (it exited, or the server no longer has it): the screen stays readable, a new shell is one press away.
  const finished =
    sessionId !== null &&
    (viewState.phase === 'ended' || (viewState.phase === 'closed' && viewState.reason === 'notFound'));

  const insertSelection = useCallback(() => {
    const selection = viewRef.current?.getSelection() ?? '';
    if (!selection.trim()) {
      toast.info(t('nothingSelected'));
      return;
    }
    const snippet = buildSelectionSnippet({ text: selection, omittedMarker: t('insertOmitted') });
    const { inputMessage, setInputMessage } = useChatStore.getState();
    setInputMessage(appendToComposer(inputMessage, snippet));
    toast.success(t('inserted'));
  }, [t]);

  const endTerminal = useCallback(async () => {
    setEnding(true);
    const ended = await end();
    setEnding(false);
    if (!ended) {
      toast.error(t('endFailed'));
    }
  }, [end, t]);

  return (
    <div className="flex h-full flex-col overflow-hidden bg-background text-foreground">
      <div className="flex items-center justify-between gap-2 border-b border-border/60 bg-card/60 px-3 py-1.5 text-xs">
        <div className="flex min-w-0 items-center gap-2">
          <TerminalSquare className="size-4 shrink-0 text-primary" aria-hidden="true" />
          <span className="truncate font-medium">{t('title')}</span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {finished ? (
            <button
              type="button"
              onClick={start}
              className="flex items-center gap-1.5 rounded-full bg-primary px-3 py-1 text-xs font-medium text-primary-foreground transition-colors hover:bg-primary/90"
            >
              <RotateCw className="size-3.5" aria-hidden="true" />
              {t('newAction')}
            </button>
          ) : (
            sessionId !== null && (
              <>
                <ToolbarButton label={t('insertAction')} onClick={insertSelection}>
                  <Share2 className="size-4" aria-hidden="true" />
                </ToolbarButton>
                <ToolbarButton label={t('endAction')} onClick={() => void endTerminal()} disabled={ending}>
                  <Power className="size-4" aria-hidden="true" />
                </ToolbarButton>
              </>
            )
          )}
        </div>
      </div>

      <div className="relative min-h-0 flex-1">
        <LazyTerminalView
          ref={viewRef}
          sessionId={sessionId}
          onSize={reportSize}
          onStateChange={setViewState}
          focusOnMount
        />
        {(model.phase === 'looking' || model.phase === 'opening') && <TerminalOverlay busy title={t('starting')} />}
        {model.phase === 'empty' && (
          <TerminalOverlay
            title={t('emptyTitle')}
            hint={t('emptyHint')}
            action={{ label: t('startAction'), onClick: start }}
          />
        )}
        {model.phase === 'failed' && (
          <TerminalOverlay title={failureText(model.failure)} action={{ label: t('retry'), onClick: start }} />
        )}
      </div>
    </div>
  );
}
