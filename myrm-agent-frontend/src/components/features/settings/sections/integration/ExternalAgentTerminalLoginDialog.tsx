'use client';

import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { toast } from 'sonner';

import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { IconLoader } from '@/components/features/icons/PremiumIcons';
import { useTerminalAvailability } from '@/hooks/terminal/useTerminalAvailability';
import { cn } from '@/lib/utils/classnameUtils';
import {
  getExternalAgentTerminalLogin,
  type ExternalAgentAuthStatus,
  type ExternalAgentShell,
  type ExternalAgentTerminalLogin,
} from '@/services/external-agents';
import { isBrowserRemoteFromServer } from '@/services/terminal';

import ExternalAgentLoginCommand, { SHELL_ORDER } from './ExternalAgentLoginCommand';
import ExternalAgentLoginTerminal from './ExternalAgentLoginTerminal';

/** How long the dialog waits before asking again whether the login in the terminal has finished. */
const RECHECK_INTERVAL_MS = 4000;
const SUCCESS_CLOSE_DELAY_MS = 1500;

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  status: ExternalAgentAuthStatus;
  /** The named account to log in to; absent: the login the CLI keeps on this machine. */
  account?: string;
  onChanged: () => void;
}

/** The shell whose command is shown: the one the user picked, else the host's own, else the first the server could spell. */
function shellToShow(
  login: ExternalAgentTerminalLogin | null,
  picked: ExternalAgentShell | null,
): ExternalAgentShell | undefined {
  if (!login) {
    return undefined;
  }
  if (picked && login.commands[picked]) {
    return picked;
  }
  return login.commands[login.defaultShell] ? login.defaultShell : SHELL_ORDER.find((shell) => login.commands[shell]);
}

/**
 * The login of an agent whose login is the CLI's own, run in a terminal: one inside this dialog where the connection is
 * offered a terminal, otherwise (or when the user prefers theirs) the official command, spelled for the user's shell and
 * moved into the account's home, to run in a terminal of their own. Either way the app never sees the credential, so it
 * asks the CLI who is logged in, by itself while the dialog is open and on demand.
 */
const ExternalAgentTerminalLoginDialog = memo(({ open, onOpenChange, status, account, onChanged }: Props) => {
  const t = useTranslations('settings.developer.externalAgents');
  const availability = useTerminalAvailability(open);
  const [login, setLogin] = useState<ExternalAgentTerminalLogin | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [checking, setChecking] = useState(false);
  const [picked, setPicked] = useState<ExternalAgentShell | null>(null);
  const [ownTerminal, setOwnTerminal] = useState(false);
  const [round, setRound] = useState(0);
  // The checks outlive a render, so what they call is read from here instead of restarting them when a parent re-renders.
  const latest = useRef({ onChanged, onOpenChange, t });
  const backend = status.backend;

  useEffect(() => {
    latest.current = { onChanged, onOpenChange, t };
  });

  useEffect(() => {
    if (!open) {
      setLogin(null);
      setLoadFailed(false);
      setChecking(false);
      setPicked(null);
      setOwnTerminal(false);
      return undefined;
    }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    // Only a check the user asked for shows as one; the ones the dialog makes by itself stay quiet.
    const check = async (asked: boolean) => {
      if (asked) {
        setChecking(true);
      }
      try {
        const next = await getExternalAgentTerminalLogin(backend, account, isBrowserRemoteFromServer());
        if (stopped) {
          return;
        }
        setLogin(next);
        setLoadFailed(false);
        setChecking(false);
        if (next.authenticated) {
          toast.success(latest.current.t('loginSuccess'));
          latest.current.onChanged();
          timer = setTimeout(() => latest.current.onOpenChange(false), SUCCESS_CLOSE_DELAY_MS);
        } else if (next.authStatus !== 'unknown') {
          // A login the app cannot check never changes by itself: asking again on a timer would find nothing new.
          timer = setTimeout(() => void check(false), RECHECK_INTERVAL_MS);
        }
      } catch {
        if (!stopped) {
          setLoadFailed(true);
          setChecking(false);
        }
      }
    };
    void check(round > 0);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [open, backend, account, round]);

  const recheck = useCallback(() => setRound((value) => value + 1), []);

  const shells = SHELL_ORDER.filter((shell) => login?.commands[shell]);
  const shell = shellToShow(login, picked);
  const command = shell ? login?.commands[shell] : undefined;
  const deciding = availability.status === 'loading';
  const canOfferTerminal = availability.status === 'available';
  const inApp = canOfferTerminal && !ownTerminal;
  // Variables set in PowerShell or cmd stay for the whole window; a POSIX shell sets them for the one command only.
  const windowNote = account !== undefined && shell !== undefined && shell !== 'posix';

  const preparing = (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      <IconLoader className="w-3.5 h-3.5 animate-spin" />
      {t('terminalLoginPreparing')}
    </div>
  );

  // A login the app cannot check never finishes by itself, so the dialog says how to find out instead of waiting.
  const loginUnknown = login?.authStatus === 'unknown';
  const waiting = login?.authenticated ? (
    <p className="text-sm text-green-600 dark:text-green-400">{t('loginSuccess')}</p>
  ) : (
    !loadFailed && (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        {!loginUnknown && <IconLoader className="w-3.5 h-3.5 animate-spin" />}
        {t(loginUnknown ? 'terminalLoginUnknown' : 'terminalLoginWaiting')}
      </div>
    )
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(inApp && 'sm:max-w-2xl')}
        // Escape belongs to the program in the terminal (it dismisses prompts there); the dialog closes by its button.
        onEscapeKeyDown={inApp ? (event) => event.preventDefault() : undefined}
      >
        <DialogHeader>
          <DialogTitle>
            {account ? t('loginTitleAccount', { backend, account }) : t('loginTitle', { backend })}
          </DialogTitle>
          <DialogDescription>
            {inApp ? t('terminalLoginInAppHint', { backend }) : t('terminalLoginHint', { backend })}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {deciding ? (
            preparing
          ) : inApp ? (
            <>
              <ExternalAgentLoginTerminal
                key={`${backend}/${account ?? ''}`}
                backend={backend}
                account={account}
                onExit={recheck}
              />
              {waiting}
            </>
          ) : (
            <>
              {command === undefined && !loadFailed && preparing}

              {command !== undefined && shell !== undefined && (
                <>
                  <ExternalAgentLoginCommand
                    shells={shells}
                    shell={shell}
                    command={command}
                    onPickShell={setPicked}
                    windowNote={windowNote}
                  />
                  {waiting}
                </>
              )}

              {loadFailed && (
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm text-red-600 dark:text-red-400">{t('terminalLoginLoadFailed', { backend })}</p>
                  <Button variant="outline" size="sm" className="h-6 px-2 text-xs" onClick={recheck}>
                    {t('loginRetry')}
                  </Button>
                </div>
              )}
            </>
          )}
        </div>

        <DialogFooter>
          {canOfferTerminal && (
            <Button variant="ghost" size="sm" onClick={() => setOwnTerminal(inApp)}>
              {inApp ? t('terminalLoginOwnTerminal') : t('terminalLoginInApp')}
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={recheck} disabled={checking}>
            {checking && <IconLoader className="w-3.5 h-3.5 mr-1.5 animate-spin" />}
            {t('terminalLoginCheck')}
          </Button>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            {t('loginClose')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
});
ExternalAgentTerminalLoginDialog.displayName = 'ExternalAgentTerminalLoginDialog';

export default ExternalAgentTerminalLoginDialog;
