'use client';

import { memo, useCallback, useState } from 'react';
import { useTranslations } from 'next-intl';

import { LazyTerminalView } from '@/components/features/terminal/LazyTerminalView';
import { TerminalOverlay } from '@/components/features/terminal/TerminalOverlay';
import { Button } from '@/components/primitives/button';
import { useLoginTerminalSession } from '@/hooks/terminal/useLoginTerminalSession';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import { useTerminalFailureText } from '@/hooks/terminal/useTerminalFailureText';

interface Props {
  backend: string;
  /** The named account to log in to; absent: the login the CLI keeps on this machine. */
  account?: string;
  /** The login program ended, which is the moment to ask what it left behind. */
  onExit: () => void;
}

/**
 * The official login of an agent's CLI, run in a terminal inside the dialog. The program is the CLI's own, so the app
 * still never handles a credential: it carries keystrokes in and the screen out. The terminal lives as long as this
 * view: closing the dialog ends it, and a login that ended without success can be started again.
 */
const ExternalAgentLoginTerminal = memo(({ backend, account, onExit }: Props) => {
  const t = useTranslations('settings.developer.externalAgents');
  const tTerminal = useTranslations('terminal');
  const failureText = useTerminalFailureText();
  const { model, reportSize, restart } = useLoginTerminalSession({ backend, account });
  const [viewState, setViewState] = useState<TerminalConnectionState>({ phase: 'idle' });

  const handleState = useCallback(
    (state: TerminalConnectionState) => {
      setViewState(state);
      if (state.phase === 'ended') {
        onExit();
      }
    },
    [onExit],
  );

  const sessionId = model.phase === 'attached' ? model.sessionId : null;
  const finished =
    sessionId !== null &&
    (viewState.phase === 'ended' || (viewState.phase === 'closed' && viewState.reason === 'notFound'));
  // The exit code says only whether the program finished normally; whether the login took is the dialog's to check.
  const exitCode = viewState.phase === 'ended' ? viewState.exitCode : null;

  return (
    <div className="space-y-2">
      <div className="relative h-72 overflow-hidden rounded-xl border border-border bg-card">
        <LazyTerminalView sessionId={sessionId} onSize={reportSize} onStateChange={handleState} focusOnMount />
        {model.phase === 'opening' && <TerminalOverlay busy title={tTerminal('starting')} />}
        {model.phase === 'failed' && (
          <TerminalOverlay
            title={failureText(model.failure)}
            action={{ label: tTerminal('retry'), onClick: restart }}
          />
        )}
      </div>
      {exitCode === 0 && <p className="text-xs text-muted-foreground">{t('terminalLoginEndedOk')}</p>}
      {exitCode !== null && exitCode !== 0 && (
        <div className="space-y-1">
          <p className="text-xs text-red-600 dark:text-red-400">{t('terminalLoginEndedFailed', { code: exitCode })}</p>
          <p className="text-xs text-muted-foreground">{t('terminalLoginEndedAdvice')}</p>
        </div>
      )}
      {finished && (
        <div className="flex justify-end">
          <Button variant="outline" size="sm" onClick={restart}>
            {t('terminalLoginRestart')}
          </Button>
        </div>
      )}
    </div>
  );
});
ExternalAgentLoginTerminal.displayName = 'ExternalAgentLoginTerminal';

export default ExternalAgentLoginTerminal;
